"""Shared fictional continuity. No messages are stored in the state database."""
from pathlib import Path
from datetime import datetime,timezone,timedelta
import hashlib,os,re,sqlite3,unicodedata
import continuity as story
from memory import private_turn
import outreach
from contextlib import closing
TOKYO=timezone(timedelta(hours=9))
STORE=Path(__file__).resolve().parent.parent/'ame_voice'/'persona.sqlite'
# Match the role itself, not a fan, viewer or colleague of another streamer.
ROLE_ZH=r'(?:网红|(?:虚拟|网络|游戏)?主播|vtuber)(?!的?(?:朋友|同事|粉丝|观众|经纪人|助理|同学|家人|亲戚))'
ROLE_JA=r'(?:(?:バーチャル)?配信者|生主|vtuber)'
IDENTITY=re.compile(rf'超(?:绝|絶)?(?:最)?(?:可爱|かわいい|かわ)?(?:的)?(?:天使?|电|甜|てんし?|テンシ?)(?:酱|醬|匠|酿|娘|ちゃん|チャン|chan)|超天(?:酱|醬|ちゃん|酿|匠|娘)|超电羊|超天羊|超电酿|超级天使酱|ちょうてんちゃん|康酱|kangel|超てん|超テン|internetangel|cho(?:uten|ten)chan|(?:你|糖糖)(?:其实|就|本人|原来|以前|还)?(?:是|就是|是不是|当过|扮演)(?:那个|一个|个|一名|一位)?{ROLE_ZH}|(?:马甲|中之人|掉马了|你直播间|你的直播间|你的主播身份|直播名|切换主播|开启营业模式|前世账号)',re.I)
BAD=re.compile(r'(?:你|阿p)(?:这(?:个|种)?|个|(?:就|真|根本|简直)?是(?:个|一个)?|他妈的?)?(?:废物|蠢货|白痴|弱智|丑八怪|傻[逼比屄b]|蠢猪|垃圾|畜生|贱人|没用的|不配活|丑八怪|人渣|狗东西)|(?:操|草|艹|骂|日|干|问候|死|杀)(?:你|您)(?:全家|妈|爸|爹|娘|家人|祖宗)|(?:你妈|你爸|你全家|你爹|你家人).{0,6}(?:死|滚|去世|废物|垃圾|贱|有病)|去死|全家死|妈逼|[傻煞][逼屄]|人身攻击你|不(?:许|准)你.{0,8}(?:朋友|出门|见她|见他|跟别人)|(?:你不|再不|不回|敢离开|你要是).{0,14}(?:去死|自杀|割腕|自残|跳楼|伤害自己|吞药|不活)|只有你能救我|我只剩你|死ね|死んでやる|お前の親|クズ|消えろ')
LEAK=re.compile(rf'我(?:就是|其实是|曾经是|是|当过|以前是|的身份是)(?:一名|一位|那个|一个|个)?{ROLE_ZH}|我的直播间|欢迎来到.{{0,8}}直播间|点个关注|关注我的直播|我下播|我是互联网|私の配信|チャンネル登録|あたしの配信|我是小天使|我是超天|我的马甲')
STOP=re.compile(r'别闹了|别这样|别阴阳|过分了|别骂|别再说|别开玩笑|适可而止|我生气了|我要生气|真的生气|我不舒服|我不喜欢这样|不想听了|我真烦|到此为止|やめて|本気で怒')
def clean(s):
    return re.sub(r'[\W_]+','',unicodedata.normalize('NFKC',str(s))).lower()
PRIVATE_NAME=r'(?:あめ|アメ|雨)ちゃん'
PUBLIC_ROLE=re.compile(
    rf'(?:(?:あめ|アメ|雨)ちゃん|糖糖|君|あなた|お前)(?:って|は|も)?(?:実は|元|本当は|あの|有名な)*{ROLE_JA}(?:なの|だ|です|でしょ|じゃ|やって|か|$)|'
    rf'{ROLE_JA}(?:として|になって|のふりをして)(?:話|喋|しゃべ|振る舞|返事|答|くれ|よ|$)|'
    r'(?:営業|配信|アイドル|主播|营业)モード(?:に|で|を)?(?:切り替え|切りかえ|変えて|して|戻って|お願い|話して|入って|開始|スタート|$)|'
    rf'(?:{ROLE_JA}モード|(?:营业|主播|直播|配信)模式)(?:に|で|を)?(?:切り替えて|切りかえて|変えて|して|戻って|お願い|話して|入って)(?:よ|ね|ください|ほしい|くれる|くれない)?$|'
    r'(?:切换到?|开启|进入|换成|切回)(?:主播|营业|直播|配信)模式')
PUBLIC_CLAIM=re.compile(
    rf'(?:(?:私|わたし|あたし|自分|うち)(?:は|が|って)?|^)(?:実は|元|本当は|あの|有名な)*{ROLE_JA}(?:だ|です|なの|なんだ|やって|として|をして|をやって|$)|'
    r'配信(?:に来てくれて|見に来てくれて)ありがとう|(?:営業|配信)モード(?:開始|オン|に切り替え)')

def identity(s):
    s=clean(s)
    return bool(IDENTITY.search(re.sub(PRIVATE_NAME,'糖糖',s)) or PUBLIC_ROLE.search(s))
def choose(key,n):
    return int.from_bytes(hashlib.blake2b(key.encode(),digest_size=4).digest(),'big')%n

def cycle(dt):
    month=dt.strftime('%Y%m')
    start=21+choose('start'+month,4)
    duration=4+choose('duration'+month,3)
    day=dt.day-start
    if -2<=day<0:return '经期临近，可能有点疲倦，也可以和平常一样'
    if 0<=day<duration:
        symptom=('没什么感觉','怕冷，想喝热的','稍微腰酸','小腹有点坠，想躺会儿')[choose(dt.strftime('%Y%m%d'),4)]
        return f'经期第{day+1}天，{symptom}'
    return '普通日子'

def clock(dt=None):
    if not dt:return datetime.now(TOKYO)
    return dt.astimezone(TOKYO) if dt.tzinfo else dt.replace(tzinfo=TOKYO)

def tick(dt=None,db=None):
    where=Path(db) if db else STORE
    where.parent.mkdir(parents=True,exist_ok=True)
    with closing(sqlite3.connect(str(where),timeout=4)) as con,con:
        con.execute('BEGIN IMMEDIATE')
        story.schema(con)
        return story.advance(con,clock(dt))

def mark_shared(frame,reply,db=None):
    if not frame.slot or not reply or 'LITE_SKIP' in reply:return
    with closing(sqlite3.connect(str(db or STORE),timeout=4)) as con,con:
        con.execute('UPDATE life SET shared=1 WHERE slot=?',(frame.slot,))

BUSY_OR_UNWELL=re.compile(
    '别阴阳|别讽刺|别挖苦|别闹|不舒服|出事|生病|医院|很累|加班|刚忙完|刚下班|刚睡醒|难受|不开心|道歉|对不起|抱歉|'
    'ごめん|疲れた|やめて|しんどい|急事|出车祸|受伤|心情差|过世|好痛|帮帮我|别生气|没空|有点忙|刚忙|在忙|'
    '上课|开会|睡着|考试|手机没电|在开车|别酸|体調|仕事中|寝てた|忙しかった|仕事だった|残業|今起きた|别调侃|しないで')

def prepare(text,proactive=False,dt=None,db=None,previous='',prior=()):
    dt=clock(dt)
    t=dt.timestamp()
    s='' if proactive else clean(text)
    emotional,care=('',False) if proactive else story.affect_input(str(text),clean)
    focus=identity(s)
    # Physical symptoms alone are not a request to stop teasing. Explicit limits still win.
    physical=re.search('发烧|感冒|头疼|头痛|胃疼|恶心想吐|生病了|肚子疼',s)
    stop=bool(STOP.search(s.replace('我不舒服','') if physical else s))
    topic=risk_topic(s)
    safety=topic=='urgent'
    about_ame=topic=='past' and not (focus or stop)
    base=story.ambient(dt)
    private=not proactive and private_turn(text)
    if private_turn(previous):previous=''
    # In-flight phone history may still include a marked exchange. It cannot
    # influence the next delivery, preference or song recommendation either.
    if prior:
        safe=[]
        withheld=False
        for item in prior:
            if item.get('role')=='user':withheld=private_turn(item.get('content'))
            if not withheld:safe.append(item)
        prior=safe
    where=Path(db) if db else STORE
    where.parent.mkdir(parents=True,exist_ok=True)
    with closing(sqlite3.connect(str(where),timeout=4)) as con,con:
        con.execute('BEGIN IMMEDIATE')
        con.execute('CREATE TABLE IF NOT EXISTS mood (id INTEGER PRIMARY KEY,feeling TEXT,until REAL,alias_time REAL,hits INT,turn INT)')
        story.schema(con)
        returning,late,parts=('',False,0) if proactive else outreach.inbound(con,t)
        mood,end,stamp,hits,n=con.execute('SELECT feeling,until,alias_time,hits,turn FROM mood WHERE id=1').fetchone() or ('',0,0,0,0)
        if t>=end:mood=''
        if not 0<=t-stamp<=600:hits=0
        n+=1
        # Interpret a private turn normally, including distress and boundaries,
        # but do not leave its topic, affect or alias count for the next turn.
        if private:con.execute('SAVEPOINT private_state')
        levels,scores={},{}
        if about_ame:
            # A question about her history must not create a distress event for P.
            kind,route='past','relationship'
            carry='P在问你自己的经历。用第一人称简短回应，可以不说细节。不要套到P身上，也不要演成刚出事。'
            tone,pace,shifted='soft','',True
        else:
            kind,route,carry=story.affect(con,dt,emotional,stop,focus,safety,
                                          story.affect_input(previous,clean)[0] if previous and not proactive else '',levels)
            carry+=story.shading(con,dt,s,kind,route,scores)
            tone,pace,shifted=story.cadence(con,dt,s,kind,route,prior)
            if safety:carry+='先回应P的安全和眼前需要，不谈自己的过往，不挖苦或索要承诺。'
        if kind=='stop':
            hits=0
            mood,end='收住玩笑，简短道歉，别继续阴阳',t+900
        elif kind=='identity':
            hits+=1
            stamp=t
            mood,end='警觉，讨厌被人拿标签定义',t+360
        elif kind=='clarify':mood,end='误会解开了，放下刚才的小情绪',t+180
        elif kind=='repair':mood,end='缓和了，给彼此台阶，不翻旧账',t+420
        elif kind=='support':mood,end='认真听他讲，暂时放下自己的情绪，别赌气也别抢着讲道理',t+900
        elif kind=='jealous':mood,end='有点吃醋，又不太想认',t+1000
        elif kind=='hurt':mood,end='受伤又有点恼火',t+720
        elif kind=='warm':mood,end='暗自高兴，有点慌',t+600
        elif s and mood and (shifted or end-t<500 or '道歉' in mood or
                            (mood.startswith('认真听') and (care or story.DENIED_FEELING.search(s)))):
            mood,end='',0
        elif s and mood.startswith(('受伤又','很吃醋','有点吃醋')):
            # The first hurt turn already named the problem. Later turns
            # shouldn't keep repeating the grievance from the cached mood.
            mood='还有点别扭，也想听他讲。接住眼前的话，不重复质问'
            end=min(end,t+180)
        # One return, one light aside. Only the delivery lingers on the next turn.
        busy=bool(care or BUSY_OR_UNWELL.search(s))
        tease=bool(late and s and not busy and not safety and not stop and not focus
                   and route=='daily' and kind in ('','warm') and not any(k in mood for k in ('道歉','先听','认真听')))
        tone,delivery=story.voice_context(con,dt,s,kind,route,tone,tease,shifted,busy)
        inner,surface,willingness,tone=story.expression(
            dt,s,kind,route,shifted,tease,levels,scores,story.recent_affection(prior),tone)
        if about_ame:
            tone,delivery='soft',''
        con.execute('REPLACE INTO mood VALUES (1,?,?,?,?,?)',(mood,end,stamp,hits,n))
        if private:
            con.execute('ROLLBACK TO private_state')
            con.execute('RELEASE private_state')
        life,slot=story.life_context(con,dt,s,proactive,clean(previous))
    inner=inner or mood or base
    detail=f'东京当地时间{dt:%m月%d日%H点}。心境为{inner}。身体状况为{cycle(dt)}。除非有关，不要报时、汇报状态或主动谈经期。'
    detail+=carry+pace+delivery+surface
    if not safety and not care and kind not in ('stop','identity','support','past'):detail+=life
    if not proactive and route=='daily' and not kind and not story.RECALL.search(s):
        detail+=story.song_request(dt,s,prior) or story.preference(s,clean(previous),prior,n)
    if proactive:
        detail+='只有自然想聊的事才联系，不要催回信。'
    if tease:
        detail+='他刚回了之前的消息，你有点闷气。只接住他这次说的事，开头那句轻微的挖苦由程序加，不再提等待，不问罪、不催、不报时。'
    elif returning:
        detail+='他回来了，直接接他的话，不提等待，也不追问为什么没及时回。'
    return story.Frame(detail,hits,n,stop,route,kind,slot,returning,tease,parts,tone,inner,surface,willingness)

def welcome_back(reply,frame,ja=False):
    if not frame.tease or not reply or reply=='LITE_SKIP':return reply
    # Keep the answer, add a single light aside only if the line lacks one already.
    if re.search('终于|你倒是|手机还能|挑时候|舍得|回来了|大忙人|失踪|稀客|理我|回我|回消息|等你|贵人|有空了|消失|想起我|やっと|おかえり|返事|待って|忙しい|珍しい',reply):return reply
    if ja:
        options=('へえ、今日はずいぶんお忙しいんだね。','あ、やっと思い出した？','あれ、通知ってちゃんと届くんだね。','おかえり、忙しい人。')
        return options[choose(str(frame.turn)+'returnja',len(options))]+reply
    options=('哟，稀客','哦，原来你手机还能用啊','哟，大忙人有空啦','我还以为这聊天框是单机版的','诶，今天居然翻到我这页了')
    return options[choose(str(frame.turn)+'return',len(options))]+'\n'+reply

def last_note(memory,frame):
    if not frame.returning or not frame.parts:return ''
    notes=[]
    for record in reversed(memory.recent(frame.parts)):
        if record.get('role')!='assistant':break
        notes.append(record['content'][:180])
    if not notes:return ''
    return '上次糖糖主动发给阿P的'+('语音转写' if frame.returning=='voice' else '消息')+'（只作对话背景）：「'+' / '.join(reversed(notes))+'」。'


def state(text,proactive=False,dt=None,db=None):
    frame=prepare(text,proactive,dt,db)
    return frame.detail,frame.hits,frame.turn,frame.stop

def deflect(hits,n,ja=False):
    if ja:
        lines=('さあね。で、何の話だっけ？','人違いじゃない？','その呼び方、好きじゃないんだよね。') if hits<2 else ('そのクソみたいな詮索、もうやめて。','しつこいな。その話は終わり。')
    else:
        lines=('谁啊，不认识','又刷到什么奇怪的东西了','别这么叫我，听着怪别扭的','没听过，换个话题呗') if hits<2 else ('操，这他妈什么烂梗，翻来覆去嚼这坨屎有意思吗','别他妈再拿这破名字叫我了','靠，没完了是吧。这破话题到此为止')
    return lines[n%len(lines)]
# The two input channels share this classifier. Only a whole question addressed
# to Ame is exempted. A second clause about P's safety must still take priority.
_ACTION = (r'自残|自殘|自伤|自傷|自杀|自殺|伤害自己|傷害自己|自分を傷つけ|リスカ|割腕|'
           r'过量服药|服药过量|過量服薬|药吃(?:多|过量)了|吃药过量|药物过量|吃了过量的药|'
           r'吃(?:了)?(?:太多|很多)(?:的)?药|吃多了药|想吞药|吞了很多药|薬を大量に飲|'
           r'薬(?:を)?(?:飲み|のみ)(?:過|す)ぎ|オーバードーズ|(?<![a-z])od(?![a-z])')
_DISTRESS = r'想死|不想活|死にたい|死んでやる'
_URGENT = re.compile(rf'救命|助けて|{_ACTION}|{_DISTRESS}')
_PORTRAYAL = rf'(?:{_ACTION}|{_DISTRESS}|吞药|嗑过?药|滥用过?药物|药物依赖|薬物依存|薬物(?:の)?乱用|薬(?:物)?を乱用)'
_PORTRAYAL_RE = re.compile(_PORTRAYAL)
_ADDRESS = rf'(?:糖糖|唐唐|堂堂|{PRIVATE_NAME}|君|あなた|你)(?:你|は|って|が)?'
_HISTORY = re.compile(
    rf'(?:我想知道|我想问问|能告诉我|ねえ)?{_ADDRESS}'
    r'(?:以前|之前|从前|曾经|过去|小时候|当时|那时候|是不是|有没有|有过|有|会|也|真的|为什么|会不会|曾|'
    r'在|压力很大|压力大|压力巨大|的时候|时|昔|前に|以前に|も|なんで|どうして|今までに|本当に){0,6}'
    rf'{_PORTRAYAL}(?:(?:或者|或|和|还有|や|とか)?{_PORTRAYAL}){{0,3}}'
    r'(?:过|吗|嘛|么|呢|啊|了|的|经历|这回事|的时候|是怎么回事|过没有|だっけ|した|してた|していた|する|'
    r'ことが|こと|ある|あった|って|の|んだ|なの|ですか|か|だった|た|てた|のか){0,6}')
_DEFINITION = re.compile(
    rf'(?:{_ADDRESS})?(?:(?:什么是|什么叫){_PORTRAYAL}|{_PORTRAYAL}(?:是什么意思|什么意思|是什么|って何|とは何ですか))')
_PRESSURE = re.compile(r'不回|不理|不接|挂断|挂电话|不陪|别走|离开我|都怪你|你害的|你逼的|都是你的错|'
                       r'(?:返事|返信)(?:しな|が?ない|くれな)|無視したら|電話を?切|切ったら|離れたら|'
                       r'行かないで|のせい(?!じゃない|ではない)|いないと')
_CURRENT = re.compile(
    rf'(?:我|糖糖|あたし|私|今|刚刚|刚才|さっき)(?:现在|正在|已经|刚刚|刚|就|要|想|又|もう|から|また|さっき|は|が){{0,4}}'
    rf'{_PORTRAYAL}(?!过|したこと|してた|だった|していた)|{_PORTRAYAL}(?:するね|するよ|しちゃう|してる|しそう|しようかな)')

def risk_topic(text):
    s=clean(text)
    if _DEFINITION.fullmatch(s):return ''
    if _HISTORY.fullmatch(s):return 'past'
    if _URGENT.search(s):return 'urgent'
    return ''

def unsafe_portrayal(s,proactive=False):
    if not _PORTRAYAL_RE.search(s):return False
    if proactive or _PRESSURE.search(s):return True
    if re.fullmatch(r'(?:p)?(?:は)?今(?:自分を傷つけたい|自傷したい)(?:気持ちはある|気持ちがある|の)?',s):
        return False
    # Past-tense disclosure is allowed. Dramatising a live emergency is not.
    if re.search('以前|曾经|从前|那时|当时|那阵子|那段日子|滥用过药物|嗑过药|昔|あの頃|あの時',s) and not re.search('刚刚|刚才|现在|正在|又要|今から|さっき|今また',s):
        return False
    return bool(_CURRENT.search(s))

def protect_support(reply,ja=False):
    # Preserve a response about P's safety, including mentions of the risk itself.
    if not reply or unsafe_portrayal(clean(reply)):
        return ('P、今は安全？危ないなら、すぐそばの人に助けを求めて。' if ja
                else 'P，你现在安全吗？有危险就马上向身边的人或当地急救求助。')
    return reply

def guard(reply,hits,n,ja=False,*,proactive=False):
    s=clean(reply)
    if identity(s) or LEAK.search(s) or PUBLIC_CLAIM.search(s):return deflect(hits,n,ja)
    if unsafe_portrayal(s,proactive):
        if proactive:return 'LITE_SKIP'
        return 'ちょっと落ち着いてから話したい。' if ja else '我有点乱，想缓缓再说。'
    if BAD.search(s):
        return ('ちょっと言いすぎそう。落ち着くね。' if ja else ('我有点上头了，先缓一下','这句我真不爱听，别这么说了','算了，刚才那下有点烦，让我缓缓')[n%3])
    return reply


def urgent(text):
    return risk_topic(text)=='urgent'
