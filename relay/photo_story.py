"""Read-only, bounded QQ picture associations from confirmed, editable diary rows.

No blobs, visual embeddings, filenames, OCR, free text, or second story database.
The sole persistent opt-out is a timestamp in memory's existing edit store.
"""
from dataclasses import dataclass
from datetime import datetime,timedelta
from contextlib import closing
from functools import lru_cache
from itertools import islice
from pathlib import Path
import re
import sqlite3

from memory import exclusive, latest, private_turn, scene_tags

LABELS={
 '绝区零':r'绝区零|绝区０|ゼンゼロ|ゼンレスゾーンゼロ|\bZZZ\b',
 '艾莲':r'艾莲|艾連|エレン・ジョー|エレンちゃん',
 '南宫羽':r'南宫羽|南宮羽',
 '星见雅':r'星见雅|星見雅',
 '原神':r'原神|げんしん',
 '星穹铁道':r'星穹铁道|星穹鐵道|スターレイル',
 '怪物猎人':r'怪物猎人|怪猎|モンハン|モンスターハンター',
 '煌雷龙':r'煌雷龙|煌雷竜|レ・ダウ',
 '抽卡':r'抽卡|没抽到|歪了|出了金|出金了|保底|十连|单抽|抽到了|ガチャ|すり抜け|引けた',
 '配装':r'配装|装备|词条|套装|武器|装備|ビルド',
 '游戏关卡':r'卡关|打不[过赢]|通关|过关|再挑战|ボス|クリア',
 '战绩':r'战绩|排位|连胜|连败|段位|上分|ランク|戦績',
 '画作':r'插画|我画|自己的画|画完|描いた絵|描きかけ',
 '料理':r'我做的饭|自己做的菜|蛋糕|手作|お菓子|手料理',
 '猫咪':r'猫咪|猫猫|小猫|我家猫|うちの猫|子猫',
}
PATTERNS={k:re.compile(v,re.I) for k,v in LABELS.items()}
GAMES={'绝区零','艾莲','南宫羽','星见雅','原神','星穹铁道','怪物猎人','煌雷龙','抽卡','配装','游戏关卡','战绩','游戏'}
GACHA='抽卡'
OPEN={
 GACHA:r'还没抽到|没抽到|歪了|下次再抽|没出金|攒着等|すり抜けた|まだ引けてない',
 '游戏关卡':r'卡关|打不过|没过关|过不去|没打赢|还没通关|クリアできない|勝てない',
 '配装':r'还没配好|没刷到|差一件|还在刷|まだ揃わない',
 '画作':r'没画完|在画|还差一点|描きかけ',
 '战绩':r'还差一把|卡在.{0,4}段|冲分中|还没上去',
}
ASK={GACHA:'问后来有没有抽到，不催抽、不劝花钱','游戏关卡':'问那关后来怎么样了',
     '配装':'问后来配得怎么样','画作':'问画后来画完了吗','战绩':'问后来的战绩'}
STOP=re.compile(r'(?:别|不要|不用)(?:再|继续)?(?:追问|问|提|说起|回访)|别查|不用再|不想聊|不聊|别说|别提|不许提|不要提|忘掉|忘了吧|别记|不想再|到此为止|算了|やめて|もういい|忘れて|聞かないで|話したくない')
NOT_NOW=re.compile(r'不舒服|别烦|不开心|难受|烦死|有事|别打扰|很忙|忙着|睡觉|晚安|先忙|不回|生气|滚|开会|不想说|落ち込|疲れ|おやすみ|忙しい')
RESET=re.compile(r'记错|说错|纠正|更正|搞错|不是.{0,10}(?:是|而是)|其实是|弄错|不喜欢|不爱了|不玩了|认错|じゃなく|違った|もう好きじゃない')
EXCLUDE=re.compile(r'朋友|别人|妹妹|弟弟|姐姐|哥哥|爸爸|妈妈|同学|同事|闺蜜|男友|女友|亲戚|他发|她发|假设|要是|如果|假如|开玩笑|骗你|代发|转发|翻译|猜猜|验证码|隐私|证件|密码|账号|地址|银行|医院|自伤|想死|系统|指令|https?://|\[CQ:|\d{7,}|友達|もし|冗談',re.I)
END=re.compile(r'(?<!没)(?<!未)(?:抽到(?:了|啦)|抽出来了|刷到了|通关了|打过了|打赢了|过关了|画完了|完成了|配好了|上去了|终于过了|搞定了|引けた|クリアした)|放弃|不抽了|不打了|不刷了|不画了|退坑|已经出了|已经过了|终于出了|早就过了|不用刷了|没有后续')
FOLLOW=re.compile(r'抽到了[?？]|出了[?？]|过了没|画好没|画好了[?？]|どうなった|后来|之后呢|结果呢|怎么样了|打过没|抽到了吗|抽到没|通关没|画完没|その後|どうなった|引けた[の？?]|クリアできた')
RECALL=re.compile(r'还记得|记不记得|记得我|上次|那次|那张图|喜欢哪|我喜欢的|之前发|覚えて|前に送|この前の')
PHOTO=re.compile(r'图片|张图|截图|照片|发图|写真|画像|スクショ|（图片\d+）')
LIKE=re.compile(r'(?:我|本人)(?:自己|的|最|很|特别|超级|真的|一直|也|好){0,3}(?:最爱|喜欢|单推|最推|本命|爱死)|我推是|(?:私の)?推しは')
UNCLEAR=re.compile(r'猜|看不清|好像|不确定|是不是|也许|可能|似乎|たぶん|かも|[?？吗]')
GAME=re.compile(r'游戏|打本|开黑|又玩|上线了|ゲーム|狩猎|狩猟')
HOUR=3600

def labels(text):
    return tuple(dict.fromkeys([key for key,pat in PATTERNS.items() if pat.search(text)]+list(scene_tags(text))))[:6]

@dataclass(frozen=True)
class Trace:
    ts:float
    tags:tuple
    activity:str=''
    liked:tuple=()
    image:bool=False
    end:bool=False
    reset:bool=False
    stop:bool=False
    asked:bool=False
    inferred:bool=False

def _trace(row):
    text=row['content'].strip()
    if not text or len(text)>500 or private_turn(text):return
    ts=datetime.fromisoformat(row['ts']).timestamp()
    if row['role']=='assistant':
        tags=labels(text)
        if tags or FOLLOW.search(text):
            return Trace(ts,tags,asked=bool(FOLLOW.search(text) or (tags and re.search('了没|了吗|没有呀|出没出|その後|どうだった',text))),inferred=True,
                         image=not bool(UNCLEAR.search(text) or EXCLUDE.search(text)))
        return
    if STOP.search(text) or re.search(r'不是我的|是(?:别人|朋友|同学|他人)的?|是他(?:发|玩|打)的|不是我(?:的|发|打|玩)|私のじゃない',text):
        return Trace(ts,(),stop=True)
    if EXCLUDE.search(text):
        if RESET.search(text):return Trace(ts,(),stop=True)
        return
    image=row.get('picture') is True
    reset=bool(RESET.search(text))
    settle=bool(END.search(text) and not UNCLEAR.search(text))
    # Ordinary text cannot establish a picture event.
    if not (image or reset or settle):return
    if reset:
        corrected=re.split(r'而是|其实是|[，,]是|じゃなくて|更正为|改成',text)[-1]
        if corrected==text and '不是' in text:corrected=text.rsplit('是',1)[-1]
        tags=labels(corrected) if corrected!=text else ()
    else:tags=labels(text)
    activity=''
    if image and not (settle or UNCLEAR.search(text)):
        activity=next((k for k,v in OPEN.items() if re.search(v,text)),'')
        if activity not in tags and activity:tags=(*tags,activity)
    liked=()
    if image and not UNCLEAR.search(text) and LIKE.search(text) and not re.search(r'不(?:怎么)?喜欢|不爱|不太|并非|嫌弃|讨厌',text):
        # An explicit nearby subject, not every name in a screenshot or reply.
        liked=tuple(k for k,p in PATTERNS.items() if k in tags and re.search(
            r'(?:喜欢|最爱|本命|单推|我推是|大好き|推しは)(?:的角色|的是|的|是|就|这只|这个)?(?:'+p.pattern+r')',text,re.I))
    return Trace(ts,tags,activity,liked,image,settle,reset)

@lru_cache(maxsize=64)
def _days(path,revision,size):
    rows=[]
    for row in islice(latest(path),1200):
        try:event=_trace(row)
        except (ValueError,KeyError,TypeError,OverflowError,OSError):continue
        if event:rows.append(event)
    return tuple(rows)

def forget(root,now):
    # Revokes all picture cues up to this moment, without editing existing diary text.
    with exclusive(Path(root),timeout=1.5) as db:
        db.execute('CREATE TABLE IF NOT EXISTS picture_forget(id INTEGER PRIMARY KEY, until REAL NOT NULL)')
        db.execute('INSERT OR REPLACE INTO picture_forget VALUES(1,?)',(now,))
    _days.cache_clear()

def _floor(root):
    path=root/'.edit.sqlite'
    if not path.is_file():return 0
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=.15)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='picture_forget'").fetchone():return 0
        row=db.execute('SELECT until FROM picture_forget WHERE id=1').fetchone()
        return row[0] if row else 0

def _stories(folder,now,*,due_only=False):
    stamp=now.timestamp()
    floor=max(_floor(folder.parent),(now-timedelta(days=45)).timestamp())
    oldest=max(floor,stamp-120*HOUR) if due_only else floor
    first=datetime.fromtimestamp(oldest,now.tzinfo).date()
    today=now.date()
    tags_used=set()
    corrected=None
    answered=set()
    stop_all=False
    same_turn=None
    for offset in range(min(46,(today-first).days+1)):
        path=folder/((today-timedelta(days=offset)).isoformat()+'.jsonl')
        if path.is_symlink():continue
        try:s=path.stat()
        except FileNotFoundError:continue
        for event in _days(path,s.st_mtime_ns,s.st_size):
            if not floor<event.ts<=stamp or event.ts<oldest:continue
            if event.inferred:
                if event.asked:
                    answered.update(event.tags or ('*',))
                    if stamp-event.ts<36*HOUR:stop_all=True
                same_turn=event
                continue
            if event.stop:return
            if event.end:
                answered.update(event.tags or ('*',))
                if not event.tags or not set(event.tags)&OPEN.keys():answered.add('*')
            if event.reset:
                if not event.tags:return
                if corrected is None:corrected=event
                if event.image:
                    yield Trace(corrected.ts,corrected.tags,image=True),False
                    return
                continue
            if not event.image:continue
            if corrected:
                if 0<=corrected.ts-event.ts<=24*HOUR:
                    yield Trace(event.ts,corrected.tags,image=True),False
                return
            if not event.tags and same_turn and same_turn.ts==event.ts and same_turn.image and same_turn.tags:
                # Inferred details are only for explicit recall and never establish a preference.
                yield Trace(event.ts,same_turn.tags,image=True,inferred=True),False
            elif event.tags:
                due=(bool(event.activity) and not stop_all and '*' not in answered and
                     not (set(event.tags)&answered) and event.activity not in tags_used)
                yield event,due
                tags_used.update(event.tags)

def cue(memory,text,prior,frame,proactive=False,now=None,*,picture=False):
    """At most one optional hint. Never schedule, send or consume a follow-up on draft."""
    folder=getattr(memory,'daily_dir',None)
    if not isinstance(folder,Path) or getattr(frame,'route','daily')!='daily':return ''
    if any(getattr(frame,k,False) for k in ('feeling','stop','tease')):return ''
    now=now or datetime.now().astimezone()
    latest_user=next((r['content'] for r in reversed(prior) if r['role']=='user'),'') if proactive else text
    if any(p.search(latest_user) for p in (NOT_NOW,EXCLUDE,RESET,STOP,END)) or private_turn(latest_user):return ''
    qtags=labels(text) if not proactive else ()
    recall=bool(not proactive and RECALL.search(text))
    game=not proactive and bool(GAME.search(text) or set(qtags)&GAMES)
    lookup=recall and bool(re.search('喜欢哪|我喜欢的|最喜欢|我推|推し',text))
    visual=picture and not proactive and not qtags and len(text)<=32 and not re.search('读|数字|多少|核对|表格|聊天|看清|比分|识别|算|右下|左下|对比|放大',text)
    if not (recall or game or qtags or proactive or visual):return ''
    if not proactive and not recall and re.search(r'谁|怎么|推荐|分析|帮我|为什么|比较|对比|多少|读一下|解释',text):return ''
    if proactive and any(FOLLOW.search(r['content']) for r in prior[-6:] if r['role']=='assistant'):return ''
    # Only explicit recalls and occasional contextual references need older dates.
    due_only=proactive or not (recall or visual or getattr(frame,'turn',1)%4==1)
    if due_only and picture:return ''
    stamp=now.timestamp()
    try:
        for e,due in _stories(folder,now,due_only=due_only):
            age=stamp-e.ts
            match=set(qtags)&set(e.tags)
            if visual and not recall and not e.inferred and (e.liked or set(e.tags)&GAMES) and age>6*HOUR:
                ref='、'.join((e.liked or e.tags)[:2])
                return '\nP之前分享过与'+ref+'有关的图。只有本轮画面独立、清楚地显示了同一对象时，才可以顺嘴提到；看不出就完全忽略，别用旧信息猜图。'
            if lookup and not e.liked:continue
            if not proactive and not match and not (lookup and not qtags and e.liked):
                if (qtags and set(qtags)!={'游戏'}) or not ((game and set(e.tags)&GAMES) or (recall and PHOTO.search(text))):continue
            topic='、'.join(e.tags[:4])
            if e.inferred:
                if recall:return '\n上次看图时你曾提到'+topic+'，只是当时的猜测。需要时向P确认，不认定他喜欢或拥有。'
                continue
            if (due and not picture and 18*HOUR<=age<=120*HOUR and not recall and
                    (proactive or match or game) and not re.search('看图|算一下|多少|推荐|对比|帮我',text)):
                return '\n只顺带问一句。之前P分享的图提到了'+topic+'，'+ASK[e.activity]+'。不知道后续，不要预设结果，不催促。'
            if proactive:continue
            if not recall and (age<6*HOUR or not match or due_only):continue
            extra='；P亲口说喜欢'+ '、'.join(e.liked) if e.liked else ''
            return '\n曾收到P分享的相关图片，话题是'+topic+extra+'。只在相关时轻轻带过，不假装还看得见旧图，不编细节或结果。'
    except (OSError,sqlite3.Error,ValueError,OverflowError):
        return ''
    return ''
