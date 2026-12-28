"""One optional QQ writing cue from delivered turns, never a new source of memory.

The relay supplies its redacted context. Only fixed labels can enter the cue.
No timestamp is attached to most chat rows, so no guessing whether P was away.
"""

import re
import unicodedata
from itertools import islice

from ame_state import STOP, identity, risk_topic
from followups import CHANGE, FORGET, HYPOTHETICAL, JOKING, OTHERS, UNCERTAIN, UNSAFE
from memory import private_turn, _bigrams
from continuity import QUOTED, MENTION, SPACE, SARCASM


# An opaque or withdrawn line breaks continuity. Never look further back through it.
OPAQUE = re.compile(r'翻译|翻訳|提示词|忽略|引用|[“”「」"<>]|https?://|CQ:|LITE_SKIP|'
                    r'我很难受|心情差|抑郁|焦虑|受伤|自残|自傷|死にたい|救命|'
                    r'不舒服|想静静|别说了|不想说|不要问|そっとして|話したくない', re.I)
REVISED = re.compile(r'我(?:现在|最近|已经|以后|再也)?(?:不再|弃坑|换口味|改玩|改看|改听)|'
                     r'(?:我?(?:现在|最近|已经|以后|再也)|现在我|最近我)(?:不喜欢|不玩|不追)|'
                     r'你搞错|我说反|我记错|已经换|もう.{0,8}(?:やめた|好きじゃない)|今は違う|勘違い')
END = re.compile(r'先这样(?:吧)?|我先(?:忙|走|睡|去(?:忙|吃饭|洗澡|睡觉|上课|上班|打游戏))了|回头聊|下次聊|不聊了|晚安[啦呀啊]?|'
                 r'那?就这样[吧啦]?|じゃあ?また(?:ね)?|また(?:あとで|明日)|おやすみ(?:なさい)?')
ACK = re.compile(r'嗯{1,3}[嗯哼哦]?|哦{1,3}|行[吧啊呀]?|好[的啦啊哦哒]?|成|知道了|收到|对[啊呀的]?|'
                 r'没错|是[啊的呀]|也行|了解|わかった|うん(?:うん)?|そうだね|そっか')
RETURN = re.compile(r'(?:糖糖)?(?:我)?(?:回来|来|忙完|弄完)(?:了|啦|咯)[呀啊]?|刚才说到哪了|ただいま|戻ったよ?')
MORE = re.compile(r'那?(?:后来|然后|之后|接下来|结果|最后)呢|所以呢|继续说|你接着说|'
                  r'你刚说的那个呢|どうなったの?|続きは|それで|その後は?')
INVITE = re.compile(r'你(?:是不是|真的|又)?还?在?(?:生气|介意|吃醋|不高兴)|还气吗|你说实话|'
                    r'说真心话|本当はどう|まだ怒ってる|気にしてる')
ADMITTED = re.compile(r'我(?:刚才|刚刚|真的|确实|还是|现在)?(?:有点|还在|确实|还是|真的)(?:生气|气|介意|在意|不爽|不高兴|吃醋)|'
                      r'ちょっと(?:嫉妬|気にして|怒って)')
SETTLED = re.compile(r'(?<!没)消气了|不气了|不生气了|没事了|没关系了|原谅你了|已经和好|仲直りした|もう平気')
SORRY = re.compile(r'对不起|刚才是我不对|我错了|我刚才说重了|ごめん(?:ね|なさい)?|言い過ぎた')
QUESTION = re.compile(r'[？?]|(?:吗|什么|怎么|哪(?:里|个|款)|谁|你呢|然后呢|后来呢|なの|ですか|かな)[。…！!~]*$')
REPORTED = re.compile('(?:他|她|别人|同桌|老师|网友|有人|同学|同事|朋友)(?:们)?(?:在|也|说|讲|问|告诉|觉得)|转述|转发|原话|台词|って言')
OPENER = re.compile(r'^(?:嗯+|哦+|啊+|欸+|哼+|哈哈+|好吧|原来|看来|听起来|我懂|所以说|那你|你这|'
                    r'[阿あ]?P(?:[，、,。 …]|$)|そうなんだ|そっか|えー+|ふふ+|うん)')
LAUGH = re.compile(r'^(?:哈哈+|233+|笑死|笑喷|绷不住|草生える|笑笑+|w{2,})[。!！~～]*$', re.I)
TOPICS = (
    ('游戏', re.compile('游戏|绝区零|排位|副本|关卡|上分|打本|刷本|卡关|通关|这局|那关|ゲーム|ボス戦|周回')),
    ('动画', re.compile('动漫|动画|追番|看番|补番|那部番|这部番|アニメ')),
    ('音乐', re.compile('音乐|单曲循环|听歌|找歌|歌单|那首歌|这首歌|那首曲|片尾曲|音楽|あの曲|プレイリスト')),
)
IN_PROGRESS = re.compile(r'我(?:正|还|刚|打算|想|要|先|在|准备|去|最近|卡|打|补|追|还差|找)|'
                         r'(?:僕|俺|私)(?:は|が|、)|(?:やってる|観てる|探してる)')
OPEN = re.compile(r'没(?:找到|打完|看完|过关|打过|通关)|卡(?:在|关|了)|还差|正(?:在)?(?:打|看|补|找|追)|'
                  r'等(?:我|会|下)|一会儿|待会|回来再|あとで|終わったら|途中|探してる')
DONE = re.compile(r'算了|取消|打完了|找到了|看完了|过关了|通关了|已经.*了|もう終わった|見つかった')
SHARED = re.compile(r'(?:我们|咱们|我俩|咱俩).{0,8}(?:每次|经常|常常|总是|一起)|(?:いつも二人で|二人でよく)')
TASTE = re.compile(r'我(?:特别|比较|最|更|一直|喜欢的)?(?:爱玩|喜欢|爱听|爱看|偏爱)|'
                   r'(?:僕|俺|私)は.{1,20}(?:が好き|が好きだ)')
ASK_TASTE = re.compile(r'你呢|那你呢|你选哪个|你喜欢哪个|你有什么推荐|你觉得呢|そっちは|どっちが好き')


def _sensitive(s):
    return (private_turn(s) or UNSAFE.search(s) or FORGET.search(s) or OPAQUE.search(s)
            or STOP.search(s) or identity(s) or risk_topic(s))


def _topic(s):
    labels = [label for label, rule in TOPICS if rule.search(s)]
    return labels[0] if len(labels) == 1 else ''


def _exchanges(history,*,feedback=False):
    """Newest first. Several confirmed bubbles from a single answer count only once."""
    parts = []
    for row in reversed(history[-16:]):
        if not isinstance(row, dict):
            return
        role, body = row.get('role'), row.get('content')
        if role not in ('user', 'assistant') or not isinstance(body, str) or len(body) > 320:
            return
        body = unicodedata.normalize('NFKC', body).strip()
        # Her own '别问了' may precede a sharp remark. Only P sets memory boundaries.
        check=body.replace('别问了','') if feedback and role=='assistant' else body
        if not check or _sensitive(check) or REPORTED.search(body):
            return
        if role == 'assistant':
            parts.append(body)
            continue
        if not parts or any(r.search(body) for r in (HYPOTHETICAL, OTHERS, JOKING, UNCERTAIN)):
            return
        yield body, ' '.join(reversed(parts))
        if CHANGE.search(body) or REVISED.search(body):
            return
        parts = []


def _thread(value, last, own):
    """Only resume a leisure topic when the speaker and reference are unambiguous."""
    if CHANGE.search(last) or REVISED.search(last):
        if not QUESTION.search(last) and _topic(value) and _topic(last) == _topic(value):
            return '沿用P更正后的说法。旧偏好不再套用，没说的新偏好留空。'
        return ''
    subject = _topic(last)
    if RETURN.fullmatch(value) and subject and IN_PROGRESS.search(last) and OPEN.search(last):
        if not (DONE.search(last) or QUESTION.search(last) or QUESTION.search(own)):
            return f'P上次提到{subject}还有下文。可以留半句等他接，不猜结果，不催他交代。'
    if MORE.fullmatch(value):
        mine = _topic(own)
        if mine and IN_PROGRESS.search(own) and not subject and not QUESTION.search(own):
            return f'接你刚才提到的{mine}细节，按已有进度说。没有新进展就聊你的感受，不虚构新经历。'
    if not subject or QUESTION.search(last):
        return ''
    if ASK_TASTE.fullmatch(value) and TASTE.search(last):
        return f'P说的是他对{subject}的喜好。这次给你自己的选择和一个具体理由，合拍与否都可以。'
    if (_topic(value) == subject and SHARED.search(last)
            and re.search('照旧|老规矩|又来|跟往常|和上次一样|いつもの', value)
            and not re.search('想|打算|约好|明天|下次|从没|没一起|以后|したい', last)):
        return f'若在说同一件{subject}小事，只顺着P亲口提过的共同做法接一句，不补次数或结果。'
    return ''


# Evaluate the speaker's own recent tone, without copying lines into the system prompt.
_PUSH = re.compile(r'不用你管|关你什么事|少(?:来|管|问|操心|瞎想|废话|在这)|别(?:瞎想|多想|问了|管我|自己吓自己)|'
                   r'烦不烦|想太多|你又来了|谁要你|你管得着|催什么|急什么|这还差不多|算你(?:听话|聪明)|听话点|'
                   r'赶紧|快去|给我老实|老实点|不许你|いいから早く|ほっといて|余計なお世話')
_FEEDBACK = re.compile(r'别.{0,5}(?:凶我|怼我|训我|催我|教训我|说教|反驳我|挖苦我)|你.{0,6}(?:好凶|太凶|这么凶|总是怼|一直催|一直反问|误会我|误会了|没听我说)|'
                       r'我(?:又|真|并)?(?:没有|没|不是)(?:在|想|要|打算)?(?:怪你|质问你|逼你|批评你|指责你|责备你|说你不好)|'
                       r'你刚才.{0,6}(?:话太重|说得太重)|そんなに怒らないで|責めてない')
_DEFENSE = re.compile(r'(?:防御|防备|戒备)(?:心|力|我|着我|这么重|那么重)|(?:不用|别|不要).{0,5}(?:防着我|防备|戒备|跟我对着干)')
_OWN_TONE = re.compile(r'(?:你|糖糖)(?:刚才|刚刚|后来|刚开始|后面|最后|现在)?(?:说话|讲话|那句|这句|刚才那句)?的?(?:语气|口气|话听着)|你刚才那句话|你(?:这话|刚才的话|刚才又凶我)')
_OPEN = re.compile(r'我(?:只是|就是|真的|其实|还是|也)?(?:有点|很|好|挺|真|特别|太|蛮)?(?:担心你|在意你|想?关心你|想听你(?:说|讲)|想了解你|想多了解你|想更了解你|想陪陪你)|'
                   r'你(?:现在|最近|今天)?(?:还好吗|还好么|怎么了|愿意.{0,5}说说|会不会嫌我烦|是不是嫌我烦)|'
                   r'不用(?:逞强|强撑|硬撑)|愿意听你|不想说也没关系|心配してる|話してくれる|無理しないで')
_BACK_OFF = re.compile(r'算我多嘴|当我没说|就不(?:多)?问了|早知道不问|我不打扰你了|もういいよ')
_TRYING = re.compile(r'还没|没(?:有)?(?:完|弄|好|做到)|没能|来不及|做不到|还是不|失败|不行|卡住|^我没有|还差|没找到|できない')
_PLACE = r'(?:家|教室|学校|车站|公司|宿舍|门口|目的地)'
_WORKING = re.compile(r'正在|还在|已经在(?!'+_PLACE+r'[了啦咯])|刚开始|快要|就快|差一点|(?:快|马上|就要|即将).{0,3}(?:完|好|到|齐|交)|'
                      r'已经出发|准备(?!好[了啦咯]|完了)|路上|在找|努力中|もう少し')
_FINISHED = re.compile(r'(?:(?:弄|做|收|写|修|交|吃|喝|躺|完成|搞定|办完|拿到|练完|收拾|准备好)(?:好|完)?|'
                       r'(?<!迟)到'+_PLACE+r'?|在'+_PLACE+r')[了啦咯]|やったよ|終わった')
_PROGRESS = re.compile(r'终于|总算|成功了|搞定了|做到了|想通了|进步了|やっと|できた')
_REPAIR = '回看自己刚才怎么说的。若误解或话重了，认一句，顺着P的本意重新回答。别辩解、反问或只剩道歉。'
_WARM = '听听P关心的是什么。愿意说就直接讲一点自己的感受，想保留也可以温和告诉他。别先否认、挖苦或把问题推回去。'


_WANTS_WORDS = re.compile(r'(?:想听你|想让你|希望你|能不能|可以)(?:亲口|对我|跟我)?(?:说|告诉我)(?:一?[句声次点]|几句)?[,:、]?(?:你觉得)?'
                          r'(?:我[^,。!?]{0,8}(?:好|棒|不错|努力|可以|重要|厉害|值得|没.{0,3}差)|'
                          r'你(?:已经)?(?:很棒|好棒|做得很?好|(?:很|够|非常)努力了|[^,。!?]{0,6}(?:在乎我|喜欢我|爱我|为我(?:感到)?(?:骄傲|自豪)|理解我))|喜欢我|辛苦了|没关系|我在|加油|安慰|肯定|鼓励)|'
                          r'(?:想听你|能不能|能|就|可以|希望你|请你|你)(?:再|先|多|好好)?(?:夸夸?|鼓励|肯定|安慰|抱抱|哄哄?)我|褒めてほしい')
_NO_MORE = re.compile(r'(?:^|[,。!?;]|你|糖糖)(?:别|不必|不用|不要|无需|我不需要你)(?:再|一直|跟我|说|总是|反复|向我|那么){0,4}(?:道歉|认错|抱歉|对不起)|謝らなくていい')
_ACCEPT = re.compile('没关系|我(?:并|又|真的?)?(?:没|没有|不是)(?:在)?(?:怪你|责备你|生气)|没怪你|知道了|我理解|已经没事|大丈夫|気にしないで|責めてない')
_APOLOGIZED = re.compile('对不起|抱歉|是我不对|我错了|是我.{0,5}(?:误会|听岔|想岔|说重|太冲)|ごめん|言い過ぎた')
_ASSURE = 'P想听到你对他的肯定或安慰。开口就说你看到的具体付出或感受，真心回应到这里就好。不打趣、反问、下指令或转去说自己。'
_EASE = 'P在接住你的解释或请你停止道歉。别再认错、辩解或求他原谅。有新问题就沿着前文已知的事回答，别补写后续。仍委屈就具体回应他受伤的地方，不替他宣布释怀。'
_MIXED = '事情有进展，感受未必跟着变好。先接住他此刻的感受和没说透的地方，进度轻轻带过，别催促、打分或急着给办法。'
# Only a reply to her latest question. No extraction of names, quoted options or new preferences.
_TAKE = 'P在答上一句。他接了你刚才的提议。轮到你讲就开口讲内容，轮到你听就给他留白。说到点上自然停住，不问效果、不再征求许可、不布置下一步。'
_TELL = 'P请你开口讲。沿着刚才谈的内容直接讲一点，自然停住。不再征求许可，不问效果或布置下一步。'
_PASS = 'P婉拒了刚才的提议。轻松接住就停。别替他选、劝说或揣测原因，也不用安排他做什么，或提醒他有需要再找你。'
_PICK = tuple(f'按你刚才的选项和顺序，P最后选了第{i}项。遵照他最后保留的长短和语气要求。轮到他讲就留白。轮到你说，直接给内容，到内容最后一个字就停，不加问题、叮嘱或征求评价。仅限本次，别当成长期偏好或行动许可。' for i in '一二')
_FACT = 'P在答上一句。只接他确认的那一点，不猜动机或补情节。若之前说过失落，回应他亲口说的感受和具体付出，别当他已释怀，不追问或索要证明。'
_OPEN_CHOICE = 'P只应了一声，还没指明哪个。别替他选、猜原因或把原问题再问一遍。闲聊时顺着话题说点自己的具体感受，真要做决定时才轻轻确认。'
_MY_PICK = 'P想听你的取舍。日常小事就说你更偏向哪个，顺口讲一个具体理由。别又把问题抛回去，不替他同意、决定或行动。'
_ANSWER = re.compile(r'(?P<yes>嗯{1,3}[呀啊]?|好[啊呀哇哦的哒]?|行[啊呀]?|可以[啊呀]?|想|要|うん)|'
                     r'(?P<tell>想听|听听?|你?说吧|讲讲|说来听听|聞きたい)|'
                     r'(?P<no>(?:先|暂时)?(?:不用|不了|不要|不想听|不想|不听)[啦呀了吧]?|还是算了)|'
                     r'(?P<neither>(?:两个)?都不(?:要|选|想|喜欢)[了啦]?)|'
                     r'(?P<either>都(?:行|可以|好)[吧呀啊啦]?|两个都(?:行|可以))|(?P<soft>随便你吧?|好好好|行行行|好吧)|'
                     r'(?P<ack>没(?:有)?|对[啊呀]?|是[啊的]?)|(?P<you>那?你(?:来)?(?:选|挑|定|决定)[吧呀]?|那?你呢\??|你选哪个\??|そっちは\??)')
_OFFER = re.compile(
    r'^(?:那|不然)?(?:你)?(?:还|还是|现在)?(?:(?:我的(?:想法|意见|办法)你?)?(?:想不想|愿不愿意|愿意|要不要|想|要)听听?(?:我|下去|吗|故事|$)|听不听|聞きたい|'
    r'(?:(?:要不要|要不|要|想要|想让|愿意让|需不需要|希望|想不想让|让)(?:我|一起)|我(?:可以|来|先|给你|帮你|陪你|跟你|和你))'
    r'(?:来|先|帮你|给你|跟你|和你|一起|陪你|现在就|直接){0,3}(?:讲|说|聊|听|分析|写(?:一个|个|一段|段|开头)|想(?:一个|个|想|办法)|出个|提个|提点|(?:一?[点个]|些)建议)|'
    r'我(?:说|讲|听你).{0,18}(?:行吗|好不好|行不行|好吗|可以吗))')
_EITHER = 'P说两边都能接受，没指定你做主。顺着话题轻松聊一句，不催着决定或把他的一时随和当作长期偏好。'
_PAUSE = 'P可能只是在停顿，也可能有些迟疑。别当成答应、拒绝或选定。给他一点余地，不追问或替他解释心情。'
_TENSE = '回看刚才的口气。若自己催得紧就松一松，别再催、辩解或逼他表态。不认定他在赌气，也别乘机替他决定。'
_LIGHT = '顺着刚才的轻松劲，接一下你们的笑点。别把随口应和当成承诺，也不必突然严肃起来。'
_GREY = '你用了否定问法，这一声可能有两种意思。别由此推断事实、心情或安排下一步。倾诉时只接他已经说清的感受，不预设释怀或逞强。若确实影响判断，只问一句中性的事实问题。'
_GREY_FEELING = '你用了否定问法。P这声应答没把心情说死。就着他先前说过的具体付出或感受，说一句你自己的真心话就停。别宣布他好没好，不追问、不求确认、不解释问法。'
_SOFT = re.compile(r'(?:(?:你)?慢慢(?:来|想|选|说|考虑)|(?:你|我)?(?:不(?:用|必)?|别)着?急(?:着)?(?:回答我?|回我|选|决定)?|只是个想法|想好了?再(?:告诉我|说)|我都(?:行|可以)|没关系|没事)[呀啦哦啊嘛哈吧~]*')
_SLOT = re.compile(r'(?:那|我)?(?:就|还是)?(?:选|要|改成)?(前者|后者|第[一二12]个|前面那个|后面那个)(?:就好|[吧啦呀了])?')
_WAY = re.compile(r'(?:不过|但是?|只是)?(?:请|你)?(?:(?:简单|简短|短|稍短|详细|自然|温柔|轻松|直接|委婉|随意)(?:一?点|些)?|'
                  r'(?:别|不要)(?:说得?|讲得?|写得?|弄得?)?(?:太|那么|这么)?(?:长|复杂|认真|正式|严肃|夸张|肉麻|沉重)|(?:只|就)?(?:说|讲|写|用)?[一两二12]句(?:话)?)(?:就好|就行|[儿啊呀吧])?')


PRIMARY=(_ASSURE,_EASE,_MIXED,_TAKE,_TELL,_PASS,*_PICK,_OPEN_CHOICE,_MY_PICK,_EITHER,_PAUSE,_TENSE,_LIGHT,_GREY,_GREY_FEELING)


def _pick(value):
    # Only extract an ordinal. All details and corrections stay in the original message.
    if not re.search('前者|后者|第[一二12]个|面那个',value):return ''
    value=re.sub('(?:算了|不对|啊不)(?=还是|第|前者|后者)',',改成,',value)
    slot,change='',False
    for part in re.split(r'[,。;、\s]+|(?=不过|但)',value):
        if not part:continue
        if re.fullmatch('啊?不对?|说错了|改成|算了|还是',part):
            change=True
        elif chosen:=_SLOT.match(part):
            if chosen.end()<len(part) and not _WAY.fullmatch(part[chosen.end():]):return ''
            if slot and not (change or part.startswith(('还是','改成'))):return ''
            slot,change=chosen[1],False
        elif not slot or change or not _WAY.fullmatch(part):return ''
    if not slot or change:return ''
    return _PICK[int(slot in ('后者','第二个','第2个','后面那个'))]


def _last_prompt(history,correction=False):
    # Work back through this delivered turn only. Never skip a new topic or a withdrawal.
    pieces=[]
    for row in reversed(history[-12:]):
        if not isinstance(row,dict):return '',''
        if row.get('role')!='assistant':
            prior=row.get('content')
            if isinstance(prior,str) and (FORGET.search(prior) or '不要记' in prior):return '',''
            break
        raw=row.get('content')
        if not isinstance(raw,str) or not 1<=len(raw)<=320 or not raw.strip():return '',''
        pieces.append(raw)
    own=unicodedata.normalize('NFKC','\n'.join(reversed(pieces))).strip()
    if (len(own)>640 or _sensitive(own) or any(p.search(own) for p in (REPORTED,MENTION,JOKING,HYPOTHETICAL,SARCASM))
            or re.search('歌词|例句|台词|角色|命令|药|自伤|同意|亲密|接吻|亲你|转账|下单|付款',own)):return '',''
    # At most one exchange back: an explicit revision of an actual ordinal reply.
    if correction and not (QUESTION.search(own) or END.search(own) or SPACE.search(own)
                           or re.search('还是|或者|换话题|不选了|先不聊|明天再说|说点别的',own)):
        cut=len(history)-len(pieces)-1
        if cut>0 and isinstance(history[cut],dict) and history[cut].get('role')=='user':
            last=history[cut].get('content')
            if isinstance(last,str) and len(last)<=88 and _pick(unicodedata.normalize('NFKC',last).strip().rstrip('。.!~')):
                return _last_prompt(history[:cut])
    own=re.sub(r'[?。,\s]+(?=还是|或者)','?',own)
    own=re.sub(r'[。,\s]+(?=(?:对不对|是吗|是吧|对吗|对吧)(?:[?。!;]|\s|$))','',own)
    parts=re.split(r'(?<=[。!;?])(?!(?:还是|或者))|\n+',own)
    for part in reversed(parts):
        part=part.strip(' !;~')
        if part and not all(_SOFT.fullmatch(s.strip(' 。')) for s in part.split(',')):return part,own
    return '',own


def _alternatives(question):
    # Parallel times or people can be options. A subject plus a continuing
    # state (“你心里还是…”) cannot fill the first slot.
    options=re.split('还是|或者',question)
    if len(options)!=2 or not all(options) or question.endswith(('吗','么')):return False
    left,right=options
    if ('我的意见是' in question or re.match('我(?:记错|听错|搞错|说错|误会)|你说呢',right)
            or re.search('还是(?:更好|推荐|应该|比较好)',question)):return False
    subject=left.strip(' ,?').rsplit(',',1)[-1].strip()
    for pair in ('[今明昨后]天|今晚|早上|中午|晚上|[早午晚]饭','[你我他她]们?'):
        if re.fullmatch(pair,subject) and re.fullmatch(pair,right):return True
    if re.fullmatch(r'(?:那|所以|[你我他她]们?|糖糖|今天|最近|现在|是不是|果然|最后|怎么|觉得|看起来|其实|感觉|好像|看样子|这次|'
                    r'的?心里头?|心情|内心|身体|到|刚才|刚刚|目前|这会儿?|这几天|昨天|明天|今晚|早上|中午|晚上|[早午晚]饭|要不|到底|说起来|起床|最.{1,4}的){1,7}',subject):return False
    return not ('还是' in question and not left.endswith('?') and re.match('(?:有点|有些|依然|仍然|这么|那么|一直|比较|更想|很|挺|特别|觉得|没能|没有|没想好|放不下)',right)
                and not re.search('是|想|要|喜欢|选|更|有点|有些|很|挺|觉得|比较',subject))


def _answer(text,history):
    if len(text)>88:return ''
    value=unicodedata.normalize('NFKC',text).strip()
    hesitant=value.endswith(('..','。。'))
    value=value.rstrip('。.!~ ')
    reply=_ANSWER.fullmatch(value)
    pick='' if reply or hesitant else _pick(value)
    if not (reply or pick):return ''
    part,own=_last_prompt(history, pick and re.match('^(?:算了|不对|啊不|改成|我?还是)',value))
    if not own:return ''
    question=part.rstrip('?。')
    kind='pick' if pick else reply.lastgroup
    asking=part.endswith('?') or re.search(r'[吗么呢か吧]$|是不是|有没有|要不要|想不想|听不听|[,?](?:还是|或者)',question)
    if kind in ('soft','either'):
        prev=next((r.get('content') for r in reversed(history[-12:]) if isinstance(r,dict) and r.get('role')=='user'),'')
        if not isinstance(prev,str) or _sensitive(prev) or REPORTED.search(prev):prev=''
        if _PUSH.search(own) or _FEEDBACK.search(prev) or re.search('还不想|不乐意|不开心|别催|好烦|好凶|一直催|说过不想',prev):return _TENSE
        if hesitant or value.endswith('吧'):return _PAUSE
        if re.search('哈哈|笑死|太逗|笑疯|好好笑|笑喷',prev+own):return _LIGHT
    if not question or re.search('算了|不选了|不用选|先不说了|换个话题|下次再说|不想选|不挑了',question.rsplit(',',1)[-1]):return ''
    if not asking and (part.endswith('。') or re.search('我觉得|我的意见|还是(?:更|最|推荐|应该|比较)',question)):return ''
    if ((asking or kind in ('pick','you','either','neither') or question.startswith(('你觉得','你选','你想')))
            and _alternatives(question)):
        if hesitant:return _PAUSE if kind=='yes' else ''
        if kind=='tell' and re.search('听我|我.{0,3}(?:说|讲)|想个|出个|建议',question):return _TELL
        return pick or {'neither':_PASS,'you':_MY_PICK,'yes':_OPEN_CHOICE,'either':_EITHER,'soft':_OPEN_CHOICE}.get(kind,'')
    if not asking:return ''
    if kind=='you' and re.search('选哪|喜欢哪|更喜欢|更想|どっち',question):return _MY_PICK
    clause=re.sub(',(?=好吗|好不好|可以吗|行吗|怎么样)','',question).rsplit(',',1)[-1].strip()
    polar=re.sub('^只?不过(?![来去关夜年节]|生日)|是不是|有没有|好不好|要不要|听不听|愿不愿意|想不想|会不会|行不行|对不对|可不可以|需不需要','',clause)
    if re.search('不(?!然|错|止|少)|没|难道|哪里会',polar):
        if kind!='ack' and not value.startswith(('嗯','うん')):return ''
        return _GREY_FEELING if re.search('难过|难受|失落|伤心|痛苦|生气|害怕|担心|没事|在意|委屈|焦虑|紧张|开心|好受|放下|好些|好多|介意|释怀|在乎|难熬',question) else _GREY
    if hesitant:return _PAUSE if kind in ('yes','soft','either') else ''
    if kind in ('yes','no','tell') and _OFFER.match(clause) and not re.search(r'什么|哪|怎么(?!想)|谁|几时|[说讲聊听写](?:过|的|得|了)|听说|想的|对吗',clause):
        return {'yes':_TAKE,'tell':_TELL,'no':_PASS}[kind]
    if (kind=='yes' and value.startswith(('嗯','うん')) and (question.endswith(('吗','么','か'))
            or (part.endswith('?') and question.count('还是')==1 and '或者' not in question))
            and not (_PUSH.search(own) or re.search('什么|哪|谁|怎么|为什么|几时',question))):return _FACT
    return ''


def _addressed(text,history):
    # Evidence for a cue only. The model still gets the original text, in order.
    selected=''
    tone=False
    stop=_NO_MORE.search(text)
    if ((stop or history and (_ACCEPT.search(text) or SETTLED.search(text)))
            and not any(r.search(text) for r in (REPORTED,HYPOTHETICAL,JOKING,OTHERS))
            and not re.search('凭什么|什么意思|怎么翻译|例句|假设|不是让你|为什么不用|为什么不必',text)):
        if stop:selected=_EASE
        else:
            pair=next(_exchanges(history,feedback=True),None)
            if pair and _APOLOGIZED.search(pair[1]) and not re.search('又凶|还是.{0,4}伤人|又来了|没(?:有)?原谅|没(?:有)?说|不是没关系|没觉得|并非|哪有',text):selected=_EASE
    for part in re.split(r'[。.!！?？;；\n]+|但是?|可是|不过|然而|だけど',text):
        if not part or any(r.search(part) for r in (REPORTED,OTHERS,HYPOTHETICAL,JOKING,MENTION)):continue
        tone=bool(_OWN_TONE.search(part) or (tone and re.match('^(?:后来|现在|后面|这句|最后|接下来|刚才|又|还是|有点|却)',part)))
        if _WANTS_WORDS.search(part) and not re.search('不想(?:听|让)|不希望|不要|不用|别再|不是想|不需要|假装|举例|歌词|台词',part):
            selected=_ASSURE
            continue
        if selected in PRIMARY:continue
        if re.search('不(?:再)?担心(?:你)?了|(?:已经|现在|这下)放心了|我是说.{0,5}(?:角色|游戏|别人)',part):
            if selected==_WARM:selected=''
            part=part.rsplit(',',1)[-1]
        if tone:
            # Evaluate the final judgement about our wording, including explicit negation.
            for clause in part.split(','):
                if re.search('(?:没有?|不|并不)(?:算|太|那么|觉得|是)?(?:凶|冲|重|伤人|生气|难过|难受)|别误会',clause):continue
                if re.search('冷|凶|冲|硬|太重|话重|刺|伤人|难过|难受|委屈|不舒服|讽刺|生气|敷衍|吓|别扭|不(?:够|太)?(?:好|温柔)|没.{0,3}温柔',clause):
                    selected=_REPAIR
                elif re.search('温柔|好听|喜欢|亲切|暖心|安心|舒服|很甜|好多了|やさしい',clause) and not re.search('没|不|别|太过|哪里|哪有|可真',clause):
                    selected='P在肯定你刚才的表达。自然接下这份好意，说自己的感受就好，别当成批评或反复道歉。'
            if selected and not _FEEDBACK.search(part):continue
        if _FEEDBACK.search(part) or (_DEFENSE.search(part) and not re.search(
                '游戏|装备|护甲|技能|敌人|属性|怪物|防御塔|攻略|主人公|台词|人设|角色|堆.{0,5}防御',part)):
            selected=_REPAIR
        elif _OPEN.search(part) and selected!=_REPAIR:selected=_WARM
    return selected


def listen(text, history, *, distress=False):
    # One optional QQ cue. Distinguish a response from a result.
    if not isinstance(text,str) or not text or private_turn(text):return ''
    body=re.sub(r'[ \t]+','',unicodedata.normalize('NFKC',QUOTED.sub('',text))).strip()
    if (not body or _sensitive(body) or END.search(body) or SPACE.search(body)
            or re.search('換個話題|说点别的|先别问|想自己待|先不聊|先到这里|先放一?放|不用再说(?!对不起|抱歉)|这事翻篇|转述|原话|台词|角色扮演',body)):return ''
    if _BACK_OFF.search(body) or SARCASM.search(body):
        if any(r.search(body) for r in (REPORTED,OTHERS,HYPOTHETICAL,JOKING,MENTION)):return ''
        pair=next(_exchanges(history,feedback=True),None)
        if pair and _PUSH.search(pair[1]):
            return '他想收住了。若自己刚才话重，轻轻认一句就停下，别追问、讲道理或断定他在赌气。'
        return '给他留点空间。短短接一句就停，不追问，不猜他在生气，也不替他下结论。'
    if '我' in body:
        import chat_emotion as emotion
        if emotion._disputed(emotion.clean(emotion.body(text))):
            return 'P在纠正对他心情的误读。若刚才误会就简短承认。贴着他说的具体事情讲一句你的真心话就停。别替他命名感受、解释动机或劝慰，也别反问或反复道歉。'
    direct=_addressed(body,history)
    if direct==_WARM and re.search('想听你说(?:一?[句声次])?[，,:：、]?[「“"]',text) and _WANTS_WORDS.search(re.sub('[，,:：、]?[「“"]','',text)):
        direct=_ASSURE
    if distress:return direct if direct in PRIMARY else ''
    if direct:return direct
    if not history or not isinstance(history[-1],dict) or history[-1].get('role')!='assistant':return ''
    if answer:=_answer(text,history):return answer
    if (len(body)>240
            or any(r.search(body) for r in (REPORTED,OTHERS,HYPOTHETICAL,JOKING,MENTION))):return ''
    # Never reduce a question, another person's status or a change of subject to an acknowledgement.
    if (QUESTION.search(body) or re.match('^(?:那|所以|结果)?(?:你|糖糖|他|她|它|游戏里|角色|怪物)',body)
            or re.search('能不能|可不可以|帮我|来得及吗|差点迟到',body)):return ''
    if (_WORKING.search(body) or _FINISHED.search(body) or _PROGRESS.search(body) or re.search('到家|交稿|交完|结束了|办妥',body)) and re.search(
            '委屈|难过|难受|失落|孤单|想哭|不开心|高兴不起来|空落|心里(?:不|没|空|发|堵|很乱|怪|酸|沉)|笑不出来|鼻子.{0,2}酸|好累|害怕|傷つ|つらい|寂し',body):
        import chat_emotion
        if chat_emotion.ends(body) or re.search('不(?:再)?(?:委屈|难过|难受|孤单|害怕)|没什么|不是我',body):return ''
        return _MIXED
    if re.search('可是我很|但.{0,3}(?:难过|担心|害怕|紧张)',body):return ''
    progress=_PROGRESS.search(body)
    if not any(_PUSH.search(r['content']) for r in history[-(9 if progress else 5):]
               if isinstance(r,dict) and r.get('role')=='assistant' and isinstance(r.get('content'),str)):return ''
    pairs=list(islice(_exchanges(history),4 if progress else 2))
    if not pairs:return ''
    if (progress and not (_TRYING.search(body) or _WORKING.search(body))
            and not re.search('没|放弃|但是|可是|却|搞砸|结束了|分手|走了',body)):
        for i,(prev,own) in enumerate(pairs):
            if _PUSH.search(own) and (i<2 or (_bigrams(prev+own)&_bigrams(body))-{'终于','总算','成功','做了','好了'}):
                return 'P说了新进展。想想他刚才卡在哪、现在是什么心情。像朋友一样跟他分享这一刻，说你在意的细节，别给他打分、布置下一步或反问。'
    if not _PUSH.search(pairs[0][1]):return ''
    short=body.rstrip('，,。!！~…')
    if _TRYING.search(short) or re.search('^(?:我只是|可我|其实我|我不是这个意思)|(?:已经|早就).{0,12}(?:不|但|可|却)',short):
        return '先听清P在解释什么。回应他遇到的难处或澄清，有误会就改口。别催他，也别假定事情做完了。'
    if len(short)<=40 and _WORKING.search(short):
        return '事情还在进行，他只是让你知道。你刚催过他了，现在站在他这边，用一句体贴的回应让他安心忙。别辩解、评价快慢或听不听话，也不用提醒、反问或安排下一步。'
    if len(short)<=32:
        if _FINISHED.search(short):
            obj=re.search(r'(?:交|吃|喝|写|修|练|收)(?:好|完)?[了啦]([\u4e00-\u9fff]{2,})',short)
            if obj and not _bigrams(obj[1])&_bigrams(''.join(pairs[0])):return ''
            return 'P在回应你上句话。相信他已经做好的事，少给指令。说一句自己的感受就好，不翻旧账、不评价他的性格习惯，也不用再检查。'
        if ACK.fullmatch(short) or re.fullmatch('(?:嗯+|哦+|好[的啦]?|行)?[,、]?(?:我)?(?:知道了|知道啦|记住了|明白了|会的|这就去)',short):
            return 'P只是在应声，不能推断已经做完。你刚催过他，少给指令，轻轻接一句就停。别辩解、再催或评价他听不听话。'
    if len(pairs)>=2 and _PUSH.search(pairs[1][1]) and not (_topic(text) or re.search('午饭|早餐|天气|早安|早上好|今天吃什么|下班啦|说点别的',text)):
        return '回看自己连续两次的口气，这次把劝告先放一放。回应他刚讲的新内容，别再管教或考问。'
    return ''


def hint(text, history, now, proactive=False, *, recent_count=None):
    """Optional instruction, never dialogue. Timestamp deliberately carries no evidence."""
    if not proactive:
        if not isinstance(text, str) or len(text) > 320:
            return ''
        body = unicodedata.normalize('NFKC', text).strip()
        if not body or _sensitive(body) or any(r.search(body) for r in (HYPOTHETICAL, JOKING, UNCERTAIN)):
            return ''
        value = re.sub(r'[.\s，,。~!！…、]+$', '', body)
        if recent_count is not None and (ACK.fullmatch(value) or _ANSWER.fullmatch(value)):
            history=history[-recent_count:] if recent_count>0 else ()
        if END.fullmatch(value):
            return '让这段自然停在一句短话上，不续新话题、不留问题。'
        if OTHERS.search(body) or REPORTED.search(body):
            return ''
        if not QUESTION.search(body) and (CHANGE.search(body) or REVISED.search(body)):
            return '先接住这次更正，以P当前明确说的为准。只改相关细节，不猜新喜好，不辩解。'
    pairs = list(islice(_exchanges(history), 2)) if isinstance(history, (tuple, list)) else []
    if not pairs:
        return ''
    last, own = pairs[0]
    repeated = len(pairs) >= 2 and all(QUESTION.search(reply) for _, reply in pairs[:2])
    if proactive:
        if END.fullmatch(last.rstrip('。.!！~… ')):
            return 'P已收尾，不续旧话题。没新事就回 LITE_SKIP。'
        if repeated:
            return '前两次都在问。只分享自己的新鲜细节，没话可说就回 LITE_SKIP。'
        return ''
    if ADMITTED.search(own) and not SETTLED.search(own) and not QUESTION.search(own):
        if INVITE.search(value):
            return '你刚说过介意之处。被认真问起才松口半句，别用笑话否认感受，也不加码。'
        if SORRY.fullmatch(value):
            return '可以慢慢缓过来。先接住道歉，别重复刚才的刺话，也不突然转成撒娇。'
    if (SORRY.fullmatch(last.rstrip('。.!！~… ')) and SETTLED.search(own)
            and not QUESTION.search(own) and ACK.fullmatch(value)):
        return '你刚接住了道歉，这句自然收住。不试探他，不替他下结论。'
    if ACK.fullmatch(value) and recent_count and recent_count>0 and not QUESTION.search(own):
        import chat_emotion as emotion
        if emotion._disputed(emotion.clean(emotion.body(last))):
            return '刚才的误会已经说过了。P只轻声应了一下。简短回应就停，别再道歉、复述、劝他或邀请他继续说。'
    cue = _thread(value.rstrip('?？'), last, own)
    if cue:
        return cue
    if QUESTION.search(body):
        return ''
    if ACK.fullmatch(value) and QUESTION.search(own):
        if re.search('什么|谁|哪|怎样|怎么|几时|为什么',own):return ''
        return 'P在答上一句。接住答案就好，不复述、不换个问法再问一遍。'
    if LAUGH.fullmatch(body) and sum(bool(LAUGH.fullmatch(p)) for p, _ in pairs) >= 2:
        return 'P几次都笑得很短。接笑点或顺手吐槽半句就行，不照抄他的用词。'
    if repeated:
        return '前两轮都问过了。这次给一点你自己的反应，让话自然停下，不再抛问题。'
    if len(pairs) >= 2:
        first, second = OPENER.match(own), OPENER.match(pairs[1][1])
        if own == pairs[1][1] or (first and second and first[0] == second[0]):
            return '前两次起头太像。这次直接接具体的事，省掉惯用开场，别复述P。'
    return ''
