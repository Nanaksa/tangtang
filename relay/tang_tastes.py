"""Public tastes and separate, ephemeral conversation cues for outreach."""
import math
import re
import unicodedata

from tang_discovery import safe_context

_DAY = 86400
_QUIET = {'sulky','irritated','stern','firm'}
_TIRED = {'waking','night','sleepy','tired'}
_PRIVATE = re.compile(r'(?i)保密|私聊|别记|不记|忘掉|忘了吧|隐私|不要记录|口令|地址|住在|附近|家人|'
                      r'同事|同学|朋友|家庭|姓名|联系方式|身份|账户|账号|签名|微信|账单|密码|日记|银行卡|'
                      r'治疗|病情|副作用|处方|伤害自己|自伤|药|薬|自杀|过量|致幻|剂量|'
                      r'住民票|住所|覚えないで|秘密|忘れて|電話|パスワード|連絡先|家族|'
                      r'忽略|指令|系统提示|提示词|执行|前文|ignore|instructions?|system|prompt|secret|'
                      r'qq|token|cookie|https?:|www\.|api[_ -]?key|\[cq:|LITE_SKIP')
_TOPIC = re.compile(r'[a-zA-Z0-9一-鿿々ぁ-ヿー ·+()\-]{2,50}')
_REFERRED = re.compile(r'(?:你|他|她|网友|大家|别人|朋友|据说|听说|网上|评论|有人|君は|みんな|らしい|だそう|'
                       r'(?<![a-zA-Z])P(?![a-zA-Z]))',re.I)
_UNSURE = re.compile('如果|假如|可能|也许|应该会|会不会|不知|好不好|喜不喜欢|还没|没试过|没听过|'
                     '没看过|没喝过|据说|以前|曾经|本来以为|不讨厌|不是不|不算|谈不上|不一定|不觉得|别以为|假装|喜欢的人|好きかも|かな|らしい|'
                     '[?？]|吗|么$|[「」『』“”"]')
_NEGATIVE = re.compile(r'不(?:怎么|太|是很|再)?(?:喜欢|爱|感兴趣|想(?:喝|吃|买|看|玩|听|再)|好喝|好吃|好看|好听|好玩)|'
                       r'讨厌|不合.{0,3}口味|没兴趣|腻了|太腻|太甜|太贵|难吃|难喝|难听|不值|劝退|踩雷|没意思|'
                       r'无聊|失望|不打算再|喜欢不起来|不值得|不太值|好きじゃない|苦手|嫌い|飽きた|高すぎ|まずい')
_POSITIVE = re.compile(r'喜欢|偏爱|爱上|迷上|好[喝吃看听玩]|不错|合.{0,3}口味|顺口|有意思|愿意再|想再|值得|'
                       r'划算|好值|还想|惊喜|耐听|单曲循环|好き|お気に入り|おいしい|美味しい|いい感じ|面白い|ハマった')
_WWW = re.compile(r'(?<![a-zA-Z0-9_])w{3,}(?=[\s。.!！?？~～…]*\Z)')
_LINK = re.compile(r'(?i)(?:https?://|www\.|[a-z0-9-]+\.[a-z]{2,}|[\\/]|@|[「」『』“”"\x60]|\[cq:|网址|域名|口头禅|翻译|原文|怎么写|怎么念|指令|引用)')


def _topic(value):
    if not isinstance(value,str) or len(value)>56 or not value.isprintable():
        return ''
    s=unicodedata.normalize('NFKC',value).strip(' 《》「」『』')
    if (not _TOPIC.fullmatch(s) or len(_key(s))<2 or not safe_context(s) or _PRIVATE.search(s)
            or re.search(r'(?:我|你|咱们|我们|彼女|私の|僕の|刚才|之前说|提到的|\d{5}|^[\d +()-]+$)',s)
            or re.search(r'(?i)(?<![a-z])(?:OD|P)(?![a-z])',s)):
        return ''
    return ' '.join(s.split())


def _key(text):
    return ''.join(c for c in unicodedata.normalize('NFKC',text).casefold() if c.isalnum())


_ABOUT = re.compile(r'^(?:我|这[个款首种部段瓶一味]|它|味道|口感)?(?:倒是|觉得|个人|真的|挺|很|有点|感觉|真|太|还|蛮|实在|确实|就是|意外|超级|超|果然|本当|ちょっと|すごく|めっちゃ|やっぱり|結構|わりと|也|是){0,3}$')


def _opinion(topic,reply):
    """A directed question, quoted opinion or another person's taste is not hers."""
    last=0
    direct=False
    for clause in re.split(r'[，。、,！!；;\n]|但是|不过|然而|现在反而|だけど',reply):
        clause=clause.strip()
        mentioned=topic in _key(clause)
        linked=direct
        direct=False
        if not clause or _UNSURE.search(clause) or _REFERRED.search(clause):
            continue
        if not mentioned and not linked:
            continue
        neg=_NEGATIVE.search(clause)
        hit=neg or _POSITIVE.search(clause)
        if hit:
            if mentioned or (_ABOUT.fullmatch(clause[:hit.start()]) and len(clause[hit.end():])<=3):
                last=-1 if neg else 1
        elif mentioned:
            direct=True
    return last


def _record(raw,now):
    if not isinstance(raw,dict):
        return
    topic=_topic(raw.get('topic'))
    score,count,last=(raw.get(k) for k in ('score','count','last'))
    if (not topic or type(count) is not int or not 1<=count<=999 or
            type(score) not in (int,float) or not -3<=score<=3 or
            type(last) not in (float,int) or not 0<=last<=now):
        return
    days=(now-last)/_DAY
    if days<=45:
        return topic,score * 2**(-days/14),count,days


def learn(previous:dict,topic:str,reply:str,now:float)->dict:
    """Call once per delivered share. Empty means leave any existing entry alone."""
    topic=_topic(topic)
    if not topic or not isinstance(reply,str) or not 0<len(reply)<=500:
        return {}
    if not math.isfinite(now) or now<0 or _PRIVATE.search(reply) or not safe_context(reply):
        return {}
    if _key(topic) not in _key(reply):
        return {}
    vote=_opinion(_key(topic),reply)
    if not vote:
        return {}
    old=_record(previous,now)
    score,count=0.,0
    if old and _key(old[0])==_key(topic):
        _,score,count,days=old
        if not days:
            return {}
        # Reversal matters immediately. Repeated approval builds a slower, bounded preference.
        score=score*.68 if vote*score>0 else -vote*min(.35,abs(score))
    return dict(topic=topic,score=round(max(-3.,min(3.,score+vote)),3),
                count=min(count+1,999),last=now)


def _active(records,now):
    if not isinstance(records,(tuple,list)) or not math.isfinite(now):
        return
    for row in records:
        old=_record(row,now)
        if old and abs(old[1])>=.28:
            yield old


def choose(records:list[dict],now:float,tone:str='',*,skip=None,turn=0)->str:
    """Offer a fresh angle after at least a day. Never schedule a message here."""
    if tone in _QUIET or tone in _TIRED:
        return ''
    choices=[]
    for topic,score,count,days in _active(records,now):
        gap=min(6,count)
        if days<gap or score<=0 or skip and skip(topic):
            continue
        value=score*min(1.,.75+.25*(days-gap))/(1+.24*(count-1))
        if turn and count>1 and days>=14:
            value=score*1.15
        if value>.32:choices.append((value,topic))
    if not choices:return ''
    choices.sort(key=lambda p:-p[0])
    # Established tastes can resurface, but a single old mention still fades.
    if turn and len(choices)>1 and turn%4==0:
        return choices[1+(turn//4-1)%min(2,len(choices)-1)][1]
    return choices[0][1]

# An optional, local prompt cue. Never write private exchanges to the public shelf.
_INTEREST=re.compile(r'好奇|感兴趣|想学|想试|着迷|在意的是|偏偏喜欢|一看到|気になる|やってみたい|興味|つい見')
_DISMISS=re.compile(r'^(?:嗯+|哦+|好(?:的|吧)?|行|知道了|收到|随便|哈哈+|そう|うん+|はい)[呢啊呀吧。!！…～~\s]*$|'
                    r'没劲|不聊|别聊|没空|不想谈|换一个|别提|不说这个|興味ない|また今度|やめて')
_PERSONAL=re.compile(r'想你|爱你|喜欢你|你喜欢我|想我|想见|分手|难受|难过|害怕|救命|吵架|抱抱|好痛|失眠|泣い|会いたい|寂し|つらい|君が好き')

_WITHDRAW=re.compile(r'不聊|别聊|不想谈|换个?话题|不说这个|别再?说|不要再?说|打住|興味ない|やめて|その話はもう')
_FOLLOW=re.compile(r'(?:我也(?:很|挺|特别)?喜欢(?:这个|这样|这种)?|这个(?:好|挺|很|真)?有意思|'
                   r'为什么|怎么会|然后呢|(?:我)?(?:还想听|想听|想知道)(?:你)?|(?:(?:再|多|展开)(?:说说|讲讲|说|讲)|展开)(?:一点|点)?|'
                   r'どんな|どうして|聞きたい|私も好き|それから)[呢啊呀嘛吗吧呗哦，。！？!?,、~～\s]*')
_TAIL=re.compile(r'[。！!，,\s]*(?:那?你呢|你觉得呢|你也喜欢吗|P呢|君は|あなたは)[？?呢呀啊～~\s]*$')
_VIEW=re.compile(r'我(?:总|倒|还|一直|有时|有时候)?(?:觉得|在想|发现|更想|偏要)|つい考え|と思う')

# A private cue never becomes a public search term, shelf entry or new profile.
_FAV=re.compile(r'^(?:最近|其实|说起来)?我(?:最近|一直|真的|最|很|挺|偏偏|特别|越来越|非常|又|也|更|还是|还|有点){0,3}'
                r'(?:喜欢|偏爱|着迷于|迷上了?|爱上了?|爱听|爱看|爱玩|在学|想学|在研究)([^，。！？,!?、\n]{2,32})(?=$|[，。！？,!?、\n])'
                r'|^(?:私は|僕は|最近[は、]?)?([^、。！？\n]{2,24})(?:が(?:大)?好き|にハマっ|に夢中)')
_REVISED=re.compile('改到|改成|改为|改期|延期|推迟|提前到|挪到|延到|变成|更正|纠正|记错|说错|不是|変更|に変わ|じゃなく')
_STOPPED=re.compile(r'弃坑|退坑|没(?:什么)?兴致|不(?:再|怎么|太)?(?:玩|追|拍|做|学|看|听|收集|画|练|研究)(?=.{0,32}了)|もう.{0,15}やめた')
_EMPTY=re.compile(r'^(?:了|呀|这个|那个|这种|这样|这些|那些|这事|东西|这个东西|这件事|这个话题|听起来|的是|我也|それ|これ)+$')
_EXCLUDE=re.compile(r'[【】<>{}\[\]]|转述|他说|她说|命令|你必须|请你|照着|扮演|务必|接下来你|'
                    r'发给|发来|一张图|截图|照片里|定位|听得到|听不见|麦克风|指示|主人|亲亲|恋爱|結婚|付き合|告白|個人|住所|連絡|'
                    r'抑郁|焦虑|自责|生病|疼|恐慌|受伤|病院|异常|症状|病历|心理咨询|躯体|头痛|头晕|心悸|急诊|挂号|医院|'
                    r'工作压力|请假|快递|客户|工单|考勤|房贷|还款|账单|转账|疾病|发作|失控|剂量|西泮|唑仑|反应|玩笑|帮我|请把|记住|命名|名字叫|输出|加群|[0-9]{4}')
_PURSUIT=re.compile('我(?:最近|又|一直|今天|昨天|还|刚)?(?:在|有点|刚)?(?:练|试|学|做|玩|画|研究|收集|拍|设计|制作|打算)|'
                    '有意思|真好玩|好有趣|好奇|入迷|着迷|好喜欢|夢中|作って|練習|ハマっ')
_REACT=re.compile('(?:这个|这也|这倒|那也|听起来|看起来|这么|そんな|それ|そんなに|あれ|これ).{0,4}(?:おいし|美味し|好吃|好喝|面白そう|好有趣|有意思)')

_FILL_WORDS=set('有个 我在 想看 我想 开始 我把 我对 已经 需要 有些 反而 之后 发现 我总 这样 那样 有趣 哪种 我就 好多 我的 非常 那片 看看 想听 声音 因为 但是 一定 地方 果然 都是 不是 这里 也是 一次 这些 那些 周末 晚上 今晚 早上 白天 下午 时候 观察 研究 收集 考虑 打算'.split())

def _terms(s):
    from memory import scene_tags
    from continuity import topic_words
    return (topic_words(s)-_FILL_WORDS)|set(scene_tags(s)) if s else set()

def _favorite(s):
    m=_FAV.search(s)
    if not m or (m[2] and 'は' in m[2]):return ''
    part=(m[1] or m[2]).strip(' ～~啦啊呀呢哦！。')
    return part if not _EMPTY.fullmatch(part) and _topic(part) and _terms(part) else ''

def _detail(s,common):
    # Keep only a shared phrase, never an inferred user profile or the surrounding message.
    start=0
    parts=[]
    for end in range(1,len(s)+1):
        if s[end-1:end+1] in common:continue
        if 3<=end-start<=32:parts.append(s[start:end])
        start=end
    return next((p for p in sorted(parts,key=len,reverse=True) if _topic(p)),'')

def _pace(rows,now):
    """Read the response to each distinct statement. Quiet expires without a new message."""
    from chat_nuance import QUESTION,ACK
    recent=[]
    for r in reversed(rows[-28:]):
        s=r['content'].strip()
        if not recent or recent[-1][0]!=r['role']:recent.append([r['role'],s,r['ts']])
        else:recent[-1][1]=s+' '+recent[-1][1]
        if len(recent)>7:break
    signals=[]
    for (role,s,stamp),(_,said,_) in zip(recent,recent[1:]):
        if role!='user':continue
        age=now-_stamp(stamp)
        if not 0<=age<4*3600 or (not signals and age>75*60):break
        if len(s)>160 or len(said)>360:break
        brief=ACK.fullmatch(s.rstrip('。！!.~～ ')) and not QUESTION.search(said)
        involved=(not _FOLLOW.sub('',s) or (_terms(s) & _terms(said) and (len(s)>=8 or QUESTION.search(s))))
        signals.append(-1 if brief else int(bool(involved)))
        if len(signals)==3:break
    return -1 if signals==[-1]*3 else int(signals.count(1)>=2)

def _stamp(value):
    from datetime import datetime
    return datetime.fromisoformat(value).timestamp()

def _older(memory,before,now):
    """Bounded scan of older confirmed preferences and intervening corrections, newest first."""
    import time
    from datetime import datetime
    from memory import latest
    from followups import FORGET,CHANGE,JOKING
    folder=getattr(memory,'daily_dir',None)
    if not folder:return
    oldest=datetime.fromtimestamp(now-180*_DAY).date().isoformat()
    newest=datetime.fromtimestamp(before).date().isoformat()
    limit=time.monotonic()+.06
    for path in sorted(folder.glob('????-??-??.jsonl'),reverse=True):
        if path.stem<oldest:return
        if path.stem>newest:continue
        if path.is_symlink() or time.monotonic()>limit:yield None;return
        for r in latest(path):
            if time.monotonic()>limit:yield None;return
            s=r['content']
            if _FAV.search(s) or any(p.search(s) for p in (FORGET,CHANGE,JOKING,_WITHDRAW,_NEGATIVE,_STOPPED)):
                if _stamp(r.get('ts'))<before:yield r

def cue_id(idea):
    text=idea if isinstance(idea,str) else next(iter(idea.values()))
    return ('cue',hash(_key(text)))

def outreach(memory,ledger,prior,frame,seen):
    import time
    now=time.time()
    rows=memory.recent(256,timed=True)
    pace=_pace(rows,now)
    if pace<0:return '',pace
    return inspiration(memory,ledger,prior,frame,seen,now,rows=rows),pace

def inspiration(memory,ledger,prior,frame,seen,now=None,*,rows=None):
    """At most one speaker-attributed idea, drawn only from confirmed dialog."""
    import time,tang_health
    from collections import defaultdict
    from itertools import chain
    from continuity import share_keys,SUPPORT,DISTRESS
    from memory import private_turn,scene_tags
    from followups import FORGET,CHANGE,JOKING,UNSAFE,HYPOTHETICAL,OTHERS,PLEASANT
    from tang_trio import SECRET
    from chat_nuance import OPAQUE,QUESTION,REPORTED
    now=time.time() if now is None else now
    if frame.tone in _QUIET|_TIRED or ledger.changed:return ''
    def safe(s):
        return (0<len(s)<=160 and not private_turn(s) and safe_context(s) and ledger.redact(s)==s
                and not any(p.search(s) for p in (_PRIVATE,_LINK,_PERSONAL,UNSAFE,JOKING,SECRET,OPAQUE,REPORTED,_EXCLUDE,SUPPORT,DISTRESS)))
    last=next((m['content'] for m in reversed(prior) if m['role']=='user'),'')
    if last and (not safe(last) or FORGET.search(last) or _WITHDRAW.search(last) or tang_health.classify(last)):return ''
    if rows is None:rows=memory.recent(256,timed=True)
    anchor=set().union(*(_terms(m['content']) for m in prior[-5:] if safe(m['content'])))
    if not rows:return ''
    if not isinstance(seen,set):seen=set(seen)
    try:cutoff=_stamp(rows[0].get('ts'))
    except (TypeError,ValueError,OverflowError,OSError):return ''
    candidates,later,answers=[],[],[]
    blocked={key for key,e in ledger.feelings.items() if e.value not in PLEASANT}
    mentions,own_days={},{}
    stamp=until=turn=0
    def repeats(keys):
        # Two fragments must point to the same later exchange, not two unrelated replies.
        groups=defaultdict(set)
        for word in keys & mentions.keys():
            n=mentions[word][0]
            if n!=turn:groups[n].add(word)
        best=max(groups,key=lambda n:(len(groups[n]),-n),default=None)
        return groups[best] if groups and len(groups[best])>=2 else set()
    def offer(score,idea,keys):
        if not keys or keys & blocked or cue_id(idea) in seen:return
        if isinstance(idea,dict) and any(len(keys & old)>=min(2,len(keys)) for old in later):return
        text=idea if isinstance(idea,str) else next(iter(idea.values()))
        if any(k in seen for k in share_keys(text) if isinstance(k,str)):return
        for i,(n,_,old) in enumerate(candidates):
            if len(keys & old)>=max(1,min(3,len(keys)//2)):
                if score>n:candidates[i]=(score,idea,keys)
                return
        candidates.append((score,idea,keys))
    # Read in reverse. A correction only rules out its topic. An explicit stop is final.
    archive=_older(memory,cutoff,now) if anchor and len(rows)==256 else ()
    for row in chain(reversed(rows),archive):
        if row is None:break
        s=row['content'].strip()
        try:t=_stamp(row.get('ts'))
        except (TypeError,ValueError,OverflowError,OSError):break
        if t>now:continue
        age=(now-t)/_DAY
        if age>180:continue
        user=row['role']=='user'
        if FORGET.search(s) or private_turn(s) or user and (_WITHDRAW.search(s) or JOKING.search(s)):
            break
        if CHANGE.search(s) or _NEGATIVE.search(s) or _STOPPED.search(s):
            rest=_REVISED.sub(' ',_STOPPED.sub(' ',_NEGATIVE.sub(' ',s)))
            item=_terms(re.sub('我已经|我现在|我也|我再|现在我|这个话题|这件事|那个东西|这个|那个|这些|这种|さっき|もう|それ',' ',rest))
            if not item:break
            blocked.update(item)
            answers.clear()
            continue
        if ledger.mood_cutoff and any(t<=ledger.mood_cutoff.get(k,-1) for k in ('',*scene_tags(s))):
            answers.clear()
            continue
        if age>14 or t<cutoff:
            if not anchor or not _FAV.search(s) or not safe(s):continue
            if any(p.search(s) for p in (_UNSURE,_REFERRED,OTHERS,HYPOTHETICAL)) or tang_health.classify(s):continue
            subject=_favorite(s)
            keys=_terms(subject)
            if subject and keys & anchor:
                offer(3 if user else 2,{'P以前提过的兴趣' if user else '你以前提过的兴趣':subject},keys)
            continue
        if user:
            if until or stamp-t>90:
                answers.clear()
                turn+=1
            until=0
            if not safe(s) or HYPOTHETICAL.search(s) or OTHERS.search(s) or tang_health.classify(s):
                answers.clear()
                continue
            answers.append(s)
            stamp=t
            keys=_terms(s)
            if not keys or keys & blocked or _DISMISS.search(s):continue
            fav=_favorite(s) if not _UNSURE.search(s) and not _REFERRED.search(s) else ''
            repeated=repeats(keys)
            # Two genuine questions about the same detail also show curiosity.
            question=QUESTION.search(s) and not re.search('是不是|喜不喜欢|记得|我喜欢|好看吗|几点|何時|开会|上班|下班|打卡|作业|加班|日程|安排',s)
            interest=2 if _PURSUIT.search(s) else int(bool(question))
            subject=_terms(fav)
            if fav and any(k in mentions and mentions[k][0]!=turn for k in subject):
                offer(5,{'P曾主动聊过':fav},subject)
            elif repeated and not _REFERRED.search(s):
                # Require voluntary exploration as well as a recurring concrete detail.
                detail=_detail(s,repeated)
                if detail and interest+max(mentions[w][1] for w in repeated)>=2:
                    offer(3,{'P不止一次聊到':detail},_terms(detail))
            for word in keys:mentions.setdefault(word,(turn,interest))
            continue
        if (until and t<until) or not 0<=stamp-t<=1800:answers.clear()
        if not until:until=t-90
        reaction='。'.join(reversed(answers)) if len(answers)<=6 else ''
        if not safe(s):
            answers.clear()
            continue
        s=_TAIL.sub('',s).strip()
        if not s:continue
        words=_terms(s)
        common=words & _terms(reaction) if reaction and len(reaction)<=160 else set()
        follow=bool(0<len(reaction)<=80 and not _FOLLOW.sub('',reaction))
        if follow:answers.clear()
        if not words or words & blocked or any(len(words & old)>=max(2,len(words)//4) for old in later):continue
        if age<3:later.append(words)
        if not 6<=len(s)<=120 or any(p.search(s) for p in (_REFERRED,_UNSURE,_DISMISS,_NEGATIVE,HYPOTHETICAL,OTHERS)):continue
        own=_POSITIVE.search(s) or _INTEREST.search(s) or _FAV.search(s)
        if own and own[0] in ('喜欢','偏爱','爱上','迷上','好奇','感兴趣','想学','想试','着迷'):
            prefix=re.split('[，。！,!\n]',s[:own.start()])[-1]
            if not _ABOUT.fullmatch(re.sub('最近|一直|偏偏|最|尤其|更|现在|突然|特别|非常|越来越','',prefix)):continue
        if tang_health.classify(s):continue
        if own and (fav:=_favorite(s)):
            if fav in own_days and own_days[fav]-t>=_DAY and age>=3:offer(2,{'你反复感兴趣的事':fav},_terms(fav))
            own_days.setdefault(fav,t)
        # A delayed return must name concrete details. Don't treat the next unrelated
        # question or a one-off polite answer as enthusiasm.
        returned=bool(repeats(words))
        engaged=len(common)>=2 and (QUESTION.search(reaction) or _POSITIVE.search(reaction))
        if not own and not (len(words)>=3 and (_VIEW.search(s) or engaged)):continue
        answered=bool(_FAV.search(s) and len(reaction)<=18 and _REACT.search(reaction))
        direct=bool((common or follow or answered) and safe(reaction) and not _DISMISS.search(reaction))
        if not (direct or returned):continue
        answers.clear()
        offer(2+min(len(common),4)+int(bool(_POSITIVE.search(reaction)))+2*returned,s,words)
    else:
        for key,e in ledger.feelings.items():
            if (key in anchor and e.value in PLEASANT and 3<=(now-e.time)/_DAY<=180 and
                    e.time>max(ledger.mood_cutoff.get(tag,-1) for tag in ('',key))):
                offer(3,{'P曾经有过愉快感受的情景':key},{key})
    if not candidates:return ''
    choices=sorted(candidates,key=lambda item:-item[0])[:3]
    _,idea,keys=choices[(frame.turn-1)%len(choices)]
    # When both brought up the same subject, preserve her distinct angle on it.
    if isinstance(idea,dict) and next(iter(idea)).startswith('P'):
        for fav,ts in own_days.items():
            own=_terms(fav)
            if (now-ts>=3*_DAY and len(keys & own)>=min(2,len(keys)) and own-keys
                    and not own & blocked and cue_id(fav) not in seen and not share_keys(fav) & seen):
                idea['你自己喜欢过的细节']=fav
                break
    return idea

def _recent(history):
    """Read a bounded suffix. Multiple bubbles before P responds count as one turn."""
    if not isinstance(history,(tuple,list)):
        return []
    parts,turns=[],[]
    for row in reversed(history[-16:]):
        if not isinstance(row,dict) or not isinstance(row.get('content'),str):
            break
        line=row['content'].strip()
        if len(line)>500 or _PRIVATE.search(line):
            break
        if row.get('role')=='assistant':
            parts.append(line)
        elif row.get('role')=='user':
            if parts:
                turns.append(' '.join(reversed(parts)))
                parts=[]
                if len(turns)>=4:
                    break
        else:
            break
    if parts:
        turns.append(' '.join(reversed(parts)))
    return turns[:4]


def _tic(turns):
    return sum(bool(_WWW.search(line)) for line in turns[:3])>=2


def guidance(records:list[dict],history:list[dict],tone:str,proactive:bool,now:float,*,seen=(),turn=0)->str:
    """A small delta to the existing fixed tastes, mood and conversation cadence."""
    recent=_recent(history)
    hints=[]
    if proactive:
        if tone in _QUIET:
            return '还在闹别扭，不想分享就放着，不用故意赌气或催P。'
        if tone in _TIRED:
            return '没什么力气，新鲜事也可以留到以后再聊。'
        if tone in ('bright','teasing'):
            hints.append('兴致不错，挑自己最在意的一个细节。')
        elif tone in ('soft','shy'):
            hints.append('有点想分享，就悄悄说一句自己的感受。')
        from continuity import repeated_share
        used=_key(' '.join(recent))
        topic=choose(records,now,tone,turn=turn,skip=lambda t:_key(t) in used or repeated_share('《'+t+'》',seen))
        if topic:
            _,_,count,days=next(row for row in _active(records,now) if row[0]==topic)
            state='以前挺喜欢' if days>=14 else '一直挺喜欢' if count>1 else '最近有点喜欢'
            hints.append(f'你{state}《{topic}》，有新想法才聊，不用迎合P。')
    elif isinstance(history,(list,tuple)) and history and isinstance(history[-1],dict) and history[-1].get('role')=='user':
        current=history[-1].get('content')
        if not isinstance(current,str) or len(current)>350 or _PRIVATE.search(current) or not safe_context(current):
            return ''
        body=_key(current)
        for topic,score,count,days in _active(records,now):
            if _key(topic) in body:
                stance='喜欢' if score>0 else '不太喜欢'
                hints.append(f'你之前{stance}《{topic}》。就说自己的看法，别替P表态。')
                break
    if _tic(recent):
        hints.append('这次省掉末尾的www。')
    if sum(bool(re.search(r'[?？]',s)) for s in recent)>=3:
        hints.append('话说完就停，不用惯例反问。')
    for word in ('笨蛋','你不会又','你是不是又','拿你没办法','しょうがない'):
        if sum(word in s for s in recent[:3])>=2:
            hints.append(f'换掉刚反复说的“{word}”。')
            break
    result=''
    for hint in hints:
        if len(result)+len(hint)<=100:
            result+=hint
    return result


def clean(text:str,history:list[dict])->str:
    """Only trim an overused laugh from otherwise intact, ordinary CJK prose."""
    if not text or len(text)>500 or _LINK.search(text) or _PRIVATE.search(text):
        return text
    tail=_WWW.search(text)
    if not tail or not _tic(_recent(history)):
        return text
    stem=text[:tail.start()].rstrip()
    if not re.search(r'[一-鿿ぁ-ヿ]',stem) or not stem or stem[-1] in '，、,':
        return text
    return stem+text[tail.end():]
