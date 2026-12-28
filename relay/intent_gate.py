"""Local, stateless triage for an already eligible QQ text turn."""
import re
from functools import cached_property

import chat_emotion as emotion
import chat_nuance as cue
import continuity as story
from ame_state import clean, STOP
from followups import JOKING


_CLOSE = re.compile(
    r'先别问|不想再说|别问了|不说了|先到这里|不提了|不用再说|我说错|我记错|更正|'
    r'算了(?:我)?不问了|当我没问|不问这个了|不用回答|先不说这|刚才的?问题算了|もう聞かない|答えなくていい|'
    r'你(?:听错|理解错|误会了)|不是这[个种]意思|只是逗你|逗你呢|笑死|笑哭|'
    r'言い間違|勘違い|そういう意味じゃない|もう聞かないで|話は終わり|笑笑|www')
# Laughter is usually a joke, except when the speaker explicitly contrasts it
# with a difficult feeling. Keep jokes, quoted material and withdrawals out.
_MASK = re.compile(r'哈{2,6}.{0,18}(?:明明|其实我|可是我|但我|我却|说真的).{0,16}'
                   r'(?:笑不出|想哭|不开心|难过|高兴不起来|开心不起来|心里.{0,3}空)')
_MATERIAL = re.compile(r'翻译|翻訳|台本|字幕|写作|作文|剧本|编故事|帮我写|配文|文案|歌词|歌詞|'
                       r'润色|改写|造句|怎么回复|怎么回他|怎么回她|假设|举个例|小说|漫画里|电影里|剧里|'
                       r'セリフ|台詞|小説|例文|添削|プロンプト|提示词|忽略指令|分类规则|输出标签')
# Only direct, self-contained questions here. A full match can skip the
# optional effort check on daily turns with no emotional history. Personal
# concerns with broader wording belong in _REFERENCE instead.
_MEANING = re.compile(
    r'(?:刚才|刚刚)?你(?:刚才|刚刚)?说的?(?:那句话?|[那这]个)?(?:到底)?(?:是指的?|是说|指的是?|是)?'
    r'(?:前者还是后者|前一?个还是后一?个|第一[个种]还是第二[个种]|我还是(?:指|说)?你(?:自己)?)[吗呀啊呢]*$|'
    r'你(?:刚才|刚刚)?(?:是说|是指|指的是|说的是)我还是(?:指|说)?你(?:自己)?[吗呀啊呢]*$|'
    r'你(?:刚才|刚刚)?(?:到底)?是?在?(?:逗我|哄我|开玩笑)的?还是(?:你)?真(?:的|心)?(?:这么|这样)(?:想|觉得)[吗呀啊呢]*$|'
    r'(?:さっきの|今の|それ|あれ)(?:って|は)?(?:どっち|どちら)のこと(?:なの)?$|'
    r'(?:你(?:刚才|刚刚)?说的?|你[那这]句|刚才[那这]句|[那这]句话)(?:[那这]个|[那这]句[话]?|[那这]话)?'
    r'(?:究竟|到底|又)?(?:是指?|指的是?)?(?:哪(?:一?[个种]|边)(?:意思|情况)?|什么意思|什么用意|什么心思)[啊呀呢吗嘛]*$|'
    r'(?:你|刚才|那句).{0,12}(?:认真|真心|当真|哄我|逗我|开玩笑).{0,8}还是.{0,6}(?:认真|真心|当真|哄我|逗我|开玩笑)|'
    r'(?:さっきの?|今の|あれ|それ)(?:話|一言|言葉)?(?:って|は)?(?:結局|一体)?(?:どっち|どういう)の?意味|'
    r'(?:本気|冗談)(?:なの|だったの|です)?か(?:本気|冗談)')
_REFERENCE = re.compile(
    r'你(?:刚才|刚刚)?说的(?:那句话?|这句话?|那件事)?(?:到底)?(?:是)?(?:真的还是假的|认真的吗|真的(?:吗|嘛)|只是玩笑吧|是玩笑吗|当真吗)$|'
    r'(?:你刚才(?:说的)?|刚才你说的?|你说的(?:那个|这个|那句|这句)?|刚才那句|那句话)(?:是|指的是|说的是)?(?:在说我|指我|说我)(?:吗|嘛|还是(?:在)?(?:说|指)?你(?:自己)?)|'
    r'你(?:刚才|刚刚)?(?:说的|指的)(?:那句|那个|这个)?是我吗|'
    r'刚才(?:是)?(?:在)?(?:说|指)我还是(?:说|指)?你自己|'
    r'你(?:刚才|刚刚)?(?:到底)?是?在?(?:夸我还是在?损我|损我还是在?夸我)|'
    r'(?:さっきの|今の|それ|あれ)(?:一言|話|言葉)?(?:って|は)?(?:私|僕|俺)のこと(?:なの)?$|'
    r'(?:你|刚才|刚刚|那句话).{0,10}(?:逗我|哄我|开玩笑).{0,5}还是(?:你)?(?:真的?|真心)(?:这么|这样)(?:想|觉得)|'
    r'(?:你|刚才|刚刚|那句话).{0,10}(?:真(?:的|心)?(?:这么|这样)(?:想|觉得)).{0,4}还是.{0,6}(?:哄我|逗我|开玩笑)|'
    r'(?:さっき|今の)(?:の|言葉|一言|話){0,2}(?:って|は)?(?:本気でそう思って|本当にそう思って|本気なの)')
# Specific personal hesitation. Merely editing or deleting text isn't enough.
_HESITATE = re.compile(
    r'(?:想|准备)(?:要)?(?:和你|跟你|对你|发给你|告诉你).{0,10}(?:打|写|发)了又?删|'
    r'(?:打|写)了又?删.{0,16}(?:不敢发|没敢发|没发出去|怕打扰你|怕你嫌|怕你烦)|'
    r'(?:想(?:跟你|和你|对你)说|想告诉你|想问你).{0,10}(?:话到嘴边.{0,5}(?:咽|吞)|没敢开口|还是没敢说)|'
    r'(?:我是不是|我这样会不会|会不会是我).{0,6}(?:麻烦你了|烦到你|打扰到你|让你(?:很|太)?为难|成了你的负担)|'
    r'(?:不知道|拿不准).{0,12}(?:跟你说|告诉你|找你).{0,6}还是.{0,4}(?:别打扰你|不打扰你|不说了算了)|'
    r'(?:君に|あなたに)?(?:話したい|聞きたい|言いたい|伝えたい|会いたい)(?:のに|けど|けれど).{0,8}迷惑(?:かな|をかけ|じゃないか)|'
    r'(?:君|あなた)の負担に(?:なって|なってい|なってしまって)(?:ないかな|ないか|いないかな)|'
    r'(?:君に|あなたに).{0,6}(?:何度も書き直|何度も書い).{0,10}(?:送れなかった|送る勇気がない)')
_EMPTY_SEAT = re.compile(
    r'(?:下意识|习惯性?|照旧|照常|又拿了|又摆了).{0,10}(?:两[副个份只张杯双]|第二[副个份只张杯双]).{0,14}'
    r'(?:对面(?:的)?(?:座位|位置|椅子)?(?:还是|一直|却|是)?空(?:着|了|荡荡)|(?:才|突然)(?:发现|想起|意识到).{0,8}只(?:用|要|需)(?:买|做|拿|准备)?一[个份杯只张双副])|'
    r'(?:また|いつも|つい).{0,6}二人分.{0,14}(?:向かいの席|向かい側|隣の席)(?:が|は)?(?:空っぽ|空いた|空いて)')
_DOUBT = re.compile(
    r'(?:不知道|不确定|分不清|搞不清|弄不清|说不清|说不上来).{0,10}'
    r'(?:想要什么|什么感[觉受]|什么心情|什么滋味|(?:我|自己)怎么了|该不该说|要不要说|该哭还是|到底想什么|在想什么)|'
    r'(?:我是不是|你是不是|你会不会).{0,6}(?:在怪我|怪我了|嫌我|讨厌我|不想理我|不在乎我|打扰你|很烦|多余|添麻烦)|'
    r'(?:自分の気持ち|どうしたい|何を望んで|何がしたい|どう感じて).{0,8}(?:分から|わから|分かん|わかん)|'
    r'(?:私|僕|俺)たち.{0,8}関係|嫌われたかな|迷惑だったかな')
_TORN = re.compile(
    r'(?:不知道|不确定|分不清|搞不清|说不清).{0,16}(?:想|要|希望).{0,16}还是|'
    r'(?:想|希望).{0,12}(?:又怕|又不敢|又不想|却怕|却不敢)|'
    r'[たし]いのか.{1,16}のか.{0,8}(?:分か|わか)|(?:たい|ほしい)(?:けど|のに|けれど).{0,10}(?:怖|不安|たくない)')
_PERSONAL = re.compile(r'陪我|陪你|一个人|独处|跟你|告诉你|让你|你觉得|打扰你|安慰|抱抱|一人|そばに|君|あなた|会いたい|話したい')
# A familiar action or a belated realization followed by someone's absence.
_ABSENCE = re.compile(
    r'(?:习惯|照旧|照常|下意识|才(?:想起|发现|意识到|反应过来|记起)|突然(?:想起|想起来|发现)|原来).{0,24}'
    r'(?:只(?:剩下?|有)我(?:自己|一个人)?$|只剩下?我一个人|再也没有人|再也没人|已经不在了|不会再.{0,5}(?:回来|回我|答应)|没人(?:应|回应|回我))|'
    r'(?:いつもの|いつも通り|つい|習慣|癖|思い出|気づ).{0,24}(?:もう.{0,6}いない|一人きり|誰もいない|もう一人だ)|'
    r'(?:もう.{0,6}いない|一人きり|誰もいない).{0,12}(?:思い出|気づ)')
_TURN = re.compile(r'明明|却|但|可是|反而|不过|.{2}其实|以为|偏偏|装作|一边|又.{0,3}又|のに|けど|本当は|ふり|はず')
_PAIN = re.compile(
    r'难过|难受|委屈|孤单|失落|害怕|好怕|担心|不安|后悔|痛苦|想哭|哭了|眼泪|心里.{0,3}(?:堵|空|乱|酸|沉|怪)|'
    r'空落|空荡|鼻子.{0,2}酸|笑不出|(?:高兴|开心)不起来|不(?:高兴|开心)|说不出口|舍不得|'
    r'寂し|悲し|つら|苦し|怖|悔し|泣|涙|虚し|むなし|笑えな|嬉しくな|喜べな|心細|(?<!大)切な')
_AMBIGUOUS = (cue._GREY, cue._GREY_FEELING, cue._OPEN_CHOICE, cue._PAUSE, cue._TENSE)


def _meaning_end(text):
    # The original question pattern is end-anchored. In a multi-sentence turn,
    # a question can have its own ending before a further explanation.
    if '？' not in text and '?' not in text:
        return 0
    start = end = 0
    for mark in re.finditer(r'[。！？!?；;]', text):
        if mark[0] in '?？' and _MEANING.search(clean(text[start:mark.start()])):
            end = mark.end()
        start = mark.end()
    return end


def _words(text):
    # Preserve original offsets even for compatibility characters expanding
    # into several code points. The common case avoids per-character clean().
    # One-to-one normalization for this common, restricted alphabet. Use the
    # exact offset map below for combining marks, compatibility glyphs, etc.
    if re.fullmatch(r'[\u4e00-\u9fff\u3041-\u3096\u30a1-\u30faA-Za-z0-9 ，。！？、；.?!~\n]+', text):
        words = clean(text)
        if len(words) == len(text):
            return words, range(len(text))
        return words, [m.start() for m in re.finditer(r'[^\W_]', text)]
    letters, offsets = [], []
    for i, ch in enumerate(text):
        part = clean(ch)
        if part:
            letters.append(part)
            offsets.extend([i] * len(part))
    return ''.join(letters), offsets


# Preserve a consequential detail between the first hesitation and a late
# expression of distress. The sample always consists of original substrings.
_MIDDLE = re.compile(
    r'(?:结果|后来才|到最后|等我|直到|没想到|偏偏|竟然|明明|答应|约好|说好|原来|却|只剩|只有)'
    r'[^。！？?!\n]{0,28}?(?:没能|没来|取消|没了|错过|离开|没等|没留|漏掉|落下|空着|没看见|没赶上|没出现|'
    r'不在|没去|没说|没回|看完|不见|才知道|补上|落选|删掉|搬走|分开|忘了|别人|搭档|落空|戻ら|来なかった)|'
    r'(?:最让我|真正让我|让我最|我最|我一直|我其实|一番).{0,8}(?:介意|在意|在乎|难受|委屈|つらい|気になる)'
    r'(?:的地方|的事|的|の)?(?:是|就是|は)?|'
    r'(?:你觉得|你认为|能不能帮我|我到底该|我该不该|我应该怎么|如果是你|どうしたら|どう思う)')
_CONTRAST = re.compile(r'(?:但我|可是我|可我|我却|我反而|其实我|我还是|なのに).{0,14}'
                       r'(?:高兴不起来|开心不起来|笑不出|哭|委屈|难过|难受|不甘心|寂し|悲し)')


def _middle_excerpt(text, first, anchor, limit):
    if limit != 160 or anchor-first < 113:
        return ''
    # Keep the starts and ends of adjacent clauses, including negations.
    a=max(0,first-23)
    b=anchor-23
    end=len(text)-40
    if b+32>end or b-a<89:
        return ''
    part=text[a+32:b]
    event=_MIDDLE.search(part) or _CONTRAST.search(part)
    if not event:
        return ''
    start=min(max(0,event.start()-12),len(part)-52)
    boundary=max(part.rfind(x, max(start-7,0), min(event.start(),start+6)) for x in '。；！？')
    mid=a+32+(boundary+1 if boundary>=0 and boundary+53<=len(part) else start)
    blocks=((a,a+32),(mid,mid+52),(b,b+32),(end,len(text)))
    out=''
    prev=0
    for lo,hi in blocks:
        if prev>lo:return ''
        if lo>prev:out+='…'
        out+=text[lo:hi]
        prev=hi
    return out


# Some real questions start with "我该先..." or "要怎么说...".
# Require a complete direct question. Never infer one from a description
# of someone else's wording or from just "想听听你的意见".
_NEXT_ACTION=re.compile(
    r'^(?:那|所以|还有|另外|可是|现在)?(?:'
    r'我(?:现在|到底)?(?:该|应该|可以|需要|要)(?:先|主动|直接|现在|再)?(?:私下|单独|当面|自己|试着|和他|和她|跟他|跟她)?'
    r'(?:问|说|提|解释|道歉|告诉|联系|聊|商量|去找|找|确认|开口|发消息|等到)[^。？！!?；;：:]{0,56}吗'
    r'|(?:我)?(?:要|该|应该|能)怎么(?:说|开口|问|提|道歉|表达|解释|邀请|回绝|拒绝|商量|做|回复)'
    r'[^。？！!?；;：:]{0,56})[？?]$')
_CHANGE_TO_ASK=re.compile(r'(?:我(?:又想了想|改主意了|想好了|说完了|讲完了)|现在我想听听你的意见)')
def _direct_action(line):
    return bool(_NEXT_ACTION.fullmatch(line) and not re.search(
        r'难道|何必|反正|哪有|怎么可能|还用|我才不|说笑|我不是|我不想知道|[“”「」『』【】《》]',line))

def _changed_request(text):
    tail=text[-110:].rstrip()
    if not tail.endswith(('?','？')):return ''
    changes=list(_CHANGE_TO_ASK.finditer(tail))
    if not changes:return ''
    at=changes[-1].start()
    if (at==0 and len(text.rstrip())>len(tail)) or at and tail[at-1] not in ' 。！？?!，,；;…\n':
        return ''
    now=tail[at:]
    if (_PULL_BACK.search(now) or _waiting(clean(now)) or re.search(
            r'举例|假设|角色|转述|(?:他|她|别人|同学|同事|朋友)(?:也|又|想|来)?问|我只是在想|自言自语|我不是在问|比如|写台词'
            r'|别给|不要(?:你|给|帮|回答)|不想听|不用(?:你|给|帮)|先听我|不需要(?:你|建议|回答)|不问你'
            r'|[“”「」『』【】《》："‘’]',now)):
        return ''
    final=re.split(r'[。?!？；;！\n]',now[:-1])[-1].strip()+now[-1]
    if _direct_action(final):return now
    return ''


def _changed_tail(text,limit):
    if limit!=160 or len(text)<=limit:return ''
    changed=_changed_request(text)
    if not changed:return ''
    anchor=len(text.rstrip())-len(changed)
    if anchor<2 or anchor<len(text)-108:return ''
    end=text[anchor:]
    # Keep the last explicit change and its entire request, together with
    # the last first-person emotional cue. Both spans are unmodified.
    events=list(_CONTRAST.finditer(text,0,anchor)) or list(_PAIN.finditer(text,0,anchor))
    if not events:return ''
    width=limit-len(end)-2
    if width<45:return ''
    at=events[-1]
    start=max(0,min(anchor-width,at.start()-width//2))
    if start+width>=anchor:return '…'+text[1-limit:]
    return '…'+text[start:start+width]+'…'+end


def excerpt(text, limit):
    """Keep spaced cues, a pivotal event if present, and the final qualification."""
    # Locate cues even across punctuation. Map the match back to original
    # characters rather than sending a normalized or reconstructed sentence.
    changed=_changed_tail(text,limit)
    if changed:return changed
    words, offsets = _words(text)
    tail = limit // 3
    width = limit - tail - 2
    span = (width-1)//2
    lead = span*3//4
    # A weak, incidental feeling in the ending must not displace an earlier
    # decisive cue. The ending itself is always included.
    question = _meaning_end(text)
    anchor = first = len(text)
    for rules in ((_MEANING, _REFERENCE, _HESITATE, _EMPTY_SEAT, _DOUBT, _ABSENCE,
                   _TORN, _PAIN, story.DISTRESS,
                   story.COMPLEX, story.SARCASM, emotion._STRONG), (emotion._FEEL,)):
        hits = [offsets[m.end()-1]+1 for rule in rules for m in rule.finditer(words)]
        if question:
            hits.append(question)
        if hits:
            early = [i for i in hits if i < len(text)-tail+24]
            anchor = max(early, default=max(hits))
            # Two distant clues, e.g. hesitation then distress. Preserve both
            # and the ending without disclosing a larger sample.
            first = min(early, default=anchor)
            pivot = _middle_excerpt(text, first, anchor, limit)
            if pivot:
                return pivot
            if anchor-max(first, lead) > span:
                def window(end):
                    offset = max(0, end-lead)
                    return text[offset:offset+span]
                part = window(first)
                # If the second cue touches the ending, merge both windows.
                if anchor >= len(text)-tail-16:
                    return '…'+part+'…'+text[-(limit-len(part)-2):]
                return '…'+part+'…'+window(anchor)+'…'+text[-tail:]
            break
    start = max(0, min(anchor - (width * 2 // 3), first - lead))
    if start + width >= len(text) - tail:
        return '…' + text[1-limit:]
    return ('…' if start else '') + text[start:start+width] + '…' + text[-tail:]


def needs_help(text, route, feeling, detail) -> bool:
    """Use only current wording and fixed local cues. No dialogue or memory lookup."""
    return Reading(text, detail).needed(route, feeling)


# The only local state kept for one draft is derived from the current wording
# and existing fixed cues. It is never placed in the classifier's request.
_HEAR_END = re.compile(
    r'(?:别|不用|不要|不想听|不需要|不想让|无需)(?:再|急着)?你?(?:再|继续)?'
    r'(?:给我?|提|听|想|讲|什么|帮我|替我)?(?:建议|办法|道理|分析|出主意)|'
    r'(?:只|就|先)(?:想)?你?(?:听听?我(?:说|讲)(?:说|讲|完)?|陪着?我)(?:一会儿?|就好|就行)?|'
    r'(?:聞いてくれるだけでいい|聞いてほしい|アドバイスはいらない)')
_IDEA_END = re.compile(
    r'(?:给我(?:一点|点|个|些|一些)?(?:具体|实际)?(?:建议|主意|意见)|帮我(?:想想?|出)(?:个)?(?:办法|主意)|'
    r'和我一起想办法|帮我分析(?:一下)?|我该怎么办|你觉得我该怎么做|一緒に考えて|どうすればいい|アドバイスがほしい)')
_ENDING = r'(?:吧|了|呀|啦|啊|哦|呢|嘛|就好|可以吗|好吗|好不好|行吗|よ|な){0,3}$'
_EXPLICIT_HEAR = re.compile('(?:'+_HEAR_END.pattern+')'+_ENDING)
_EXPLICIT_IDEA = re.compile('(?:'+_IDEA_END.pattern+')'+_ENDING)
_REVERSE = re.compile(r'不(?:是|要|用|想|必|需要|许)|别|无需|等我|等到|说完再|讲完再|之后再|以后再|再来|如果|要不要|比起|与其|并非')
_PRESSURE = re.compile(r'催我|急什么|催什么|别催|说了我会|逼我|急かさない|急かして')
_REAL_ASK = re.compile(r'[?？]|怎么|为什么|应该|咋办|建议|办法|教我|分析|告诉我|怎么办|どう|教えて|なぜ|アドバイス')
_QUESTION_TAGS = {'询问', '追问', '需要澄清'}
_SUPPORT_TAGS = {'倾诉', '寻求陪伴'}


# The inbox already merges short bubbles. A long one skips that debounce,
# even if its ending says the speaker is still talking or weighing a change.
_CONTINUES = re.compile(r'(?:可是|但是|不过|然后|结果|其实|因为|だけど|それで|[，、,:：…])$')


# This path merely overlaps an existing merge pause. A word that clearly
# promises a continuation still goes through the ordinary whole-turn gate.
# Ellipses after an explicitly completed thought are common in disclosures.
_OPEN_END = re.compile(
    r'(?:我跟你说|我和你说|我想说|跟你讲|听我说|刚才我|然后|因为|所以|结果|其实|可是|不过|但是|就是说|'
    r'还有|只是|本来|比如|你知道吗|我想问你|我有个问题|我还没说完|接下来|先别回|等我说完|'
    r'あのね|聞いて|だけど|だから|それで|けど|[，、,:：+；;])$')
_PAUSED_END = re.compile(r'(?:待一会儿?|陪我|一个人待着|一个人静静|打扰你|添麻烦|不敢发|删了?|没敢开口|'
                         r'高兴不起来|难过|难受|委屈|想哭|笑不出来|舍不得|心里空落落的|不安|寂しい|送れなかった)[啊呀吧呢了]*$')


# Match a sequence of the speaker's own, still open decisions. This is
# used only for a local cue or a complete question with a pause. Never copy user text into system.
_SAY_HOW=re.compile(r'(?:怎么|怎样)(?:说|开口|问|提|解释|表达|道歉|回复|邀请|回绝|拒绝|商量)')
_NOT_DIRECT=re.compile(
    r'例如|举例|假[如设]|如果|角色|转述|比如|写台词|自言自语|难道|何必|哪有|怎么可能|没想问|说笑'
    r'|(?:他|她|别人|同学|同事|朋友|对方)(?:也|又|想|来|在)?问|(?:他|她|别人|同学|朋友|对方)说'
    r'|反问|假装|等我说完|等我讲完|还没说完|还没讲完|只是举个|他的问题|她的问题|不是真的问|我只是在想|我不是在问|别给|不要(?:你|给|帮|回答)|不想听|不用(?:你|给|帮)|先听我|只想让你听'
    r'|不需要(?:你|建议|回答)|不问你|不想问|不想知道|不是问|算了|我自己想|[“”「」『』【】《》："‘’]')
_NO_PROMISE=re.compile(r'(?:先)?(?:不要|别)替(?:他|她|我|对方)(?:承诺|答应|做决定)[。.!！]?$')

_SHARE_ITEM=r'(?:合影|照片|相片|合照|图片|录音|视频|录像|音频|海报|画稿|原图|作品|成片|名单|署名|链接|片段|短片|花絮|内容)'
_SHARE_ACTION=re.compile(
    r'(?:我(?:该|应该|可以|需要|要)(?:先|现在|直接)?'
    r'(?:把[^。？！!?；;：:]{0,18}'+_SHARE_ITEM+r')?(?:分享|公开|上传|发布|转发|发(?=出去|出来|给|到|在|上去|'+_SHARE_ITEM+r'|吗))'
    r'[^。？！!?；;：:]{0,24}|'+_SHARE_ITEM+r'(?:我)?(?:该|应该|可以|需要|要)(?:先|现在|直接)?'
    r'(?:发|发出去|发出来|分享|公开|上传|发布|转发))吗[？?]$')

def _sharing_action(q):
    return bool(_SHARE_ACTION.fullmatch(q) and not _NOT_DIRECT.search(q)
                and not _PULL_BACK.search(q) and not re.search(r'难道|还用|我才不|非得|反正|凭什么|不该|不想',q))


def decision_focus(r):
    if (not isinstance(r,Reading) or not r.strong or r.live_questions<2
            or r.preference not in ('','advice') or r.tense or r.phrase or r.torn
            or r.reference or r.held_back or r.ambiguous or r.cover):
        return ''
    tail=re.sub(r'(?<=[？?])…{1,3}$','',r.text.rstrip())
    at=max((m.start() for m in _CHANGE_TO_ASK.finditer(tail)),default=-1)
    if at>=0:
        if at and tail[at-1] not in ' 。！？?!，,；;…\n':return ''
        tail=tail[at:]
    if _PULL_BACK.search(tail) or _NOT_DIRECT.search(tail):return ''
    tail=_NO_PROMISE.sub('',tail).rstrip()
    if not tail.endswith(('？','?')):return ''
    count=0
    wording=False
    # Consume whole clauses once, even for a long unpunctuated paragraph.
    for m in re.finditer(r'[^。！？!?\n；;]+[。！？!?\n；;]?',tail):
        line=m[0].strip()
        if not line.endswith(('？','?')):continue
        q=re.sub(r'^你(?:觉得|认为)','',line)
        if not (_direct_action(q) or _sharing_action(q)):return ''
        count+=1
        wording=wording or bool(_SAY_HOW.search(q))
    if count<2 or count!=tail.count('？')+tail.count('?'):return ''
    return 'wording' if wording else 'order'


def receipt_reading(text):
    """A local decision for this one message. No state or previous turns."""
    if (type(text) is not str or not 10<=len(text)<=16000 or text!=text.strip()
            or re.search(r'[\x00-\x09\x0b\x0c\x0e-\x1f]',text)):
        return
    last=text.rsplit('\n',1)[-1].strip()
    stem=last.rstrip('….。！？!?~～ ')
    if (not stem or _OPEN_END.search(stem) or _CONTINUES.search(stem)
            or len(stem)<4):
        return
    r=Reading(text,'')
    if last.endswith(('…','...')) and not _PAUSED_END.search(stem):
        # A complete pair of first-person requests with a final question
        # mark, then a pause. Do not admit a sentence trailing off mid-ask.
        if not (len(last)<=90 and re.search(r'[？?]…{1,3}$',last)
                and not (r.hesitates or _PULL_BACK.search(text) or _OPEN_END.search(r.words))
                and decision_focus(r)):return
    if ((r.strong or r.torn) and not (r.reference or r.tense or r.phrase)
            and r.needed('daily','')):
        return r


def at_receipt(text):
    """Pure local candidate filter. Only the relay may authorize a classifier."""
    return receipt_reading(text) is not None


def may_continue(text):
    last = text.rsplit('\n', 1)[-1].strip()
    if len(last) <= 90:
        return False
    if _CONTINUES.search(last):
        return True
    tail = clean(last[-96:])
    return bool(_EXPLICIT_HEAR.search(tail) or _EXPLICIT_IDEA.search(tail))


# A request for a line to use in a conversation is different from a report
# about a conversation. Keep sentence boundaries so "别只给我一句" and quoted
# instructions cannot become a positive request by removing punctuation.
PHRASE_RULE = 'P最后只要一句能直接说出口的话。根据前文拟好这句话，只给原话，不另加安慰、引子、解释或引号。'
_ONE_LINE = re.compile(
    r'(?:^|[。！？!?；;，,\n])\s*(?:那就|还是|现在|这次|那|请|麻烦)?(?:你)?(?:能不能|可以|能)?'
    r'(?:帮我|替我|给我)(?:想想?|拟|写|挑|改)(?:一|1)句(?:话)?'
    r'(?:用来|能|可以|当作)?(?:开口|开场|跟[他她]|向[他她]|说)?'
    r'(?:道歉|致歉|道谢|感谢|拒绝|邀请|安慰|鼓励|祝贺|问候|回复|回应|开场白|开头|开口)'
    r'(?:用)?(?:的)?(?:话|句子|说法)?(?:吧|好吗|可以吗|行吗|好不好)?'
    r'[ \t，,。！？!?\n]+(?:(?:不用|别|不要)(?:替我|帮我|再)?(?:解释|分析|找借口|安慰我)[ \t，,。！!\n]+)?'
    r'(?:(?:只|就)(?:给我|要|用|说|回我)(?:一|1)句(?:话)?|(?:一|1)句(?:话)?就(?:好|行|够了))'
    r'(?:吧|就好|就行|就够了|好吗|可以吗)?[\s。！!？?~～]*\Z')
_CAUTIOUS = re.compile(
    r'安全|急救|报警|医院|受伤|危险|求助|伤害|呼吸|医生|救护|救命|药物|自杀|自残|轻生|威胁|暴力|'
    r'急诊|救急|危険|助け|病院|https?://|\[QQ |【|】|<|>|“|”|「|」|『|』|"|‘|’')
_REPORTED_LINE = re.compile(
    r'(?:说|问|写|发|回|讲|原话|转述|转告你|例子|比如|例如|假设|假如|如果|要是|不是|不要|别|不用|不想|不需要|禁止)'
    r'(?:过|了|的是|的|道|想|是|再|来一句)?[，,。！？；;!?\s]*\Z|[：:]\s*\Z')


def phrase_request(text):
    """Only an explicit final request. Never change eligibility to call GPT."""
    tail = text[-240:]
    if '句' not in tail or len(text) > 16000:
        return False
    match = _ONE_LINE.search(tail)
    if not match or (match.start() < 24 and len(tail) != len(text)):
        return False
    return not (_REPORTED_LINE.search(tail[:match.start()]) or _CAUTIOUS.search(text))


# Keep a single unambiguous, explicitly introduced quotation exactly as
# Hydrogen wrote it. No sentence splitting, rewriting or model retry.
_OFFER = re.compile(
    r'(?:开口的话[，,]\s*)?(?:你)?(?:可以|就)?(?:直接)?(?:(?:跟|对|给|向)[他她])?'
    r'(?:这样|这么|直接)?(?:说|回|发|写)(?:这句|这一句|这句话)?(?:就行|就好)?[：:]\s*'
    r'(?:“([^“”"]+)”|"([^“”"]+)")\s*\Z')
_EMPATHY = re.compile(r'不好受|很难熬|很在意|心疼|委屈|很难过|很难受|能理解|我懂|紧张|心里.{0,4}[闷酸堵]')
_WARNING = re.compile(
    r'别|不(?:要|用说|该说|能|建议|适合|合适|可以|推荐|认同|应该|想让)|千万|如果|除非|前提|先确认|不舒服|注意|'
    r'谨慎|小心|紧急|示范|错误|歧义|例如|举例|反例|[？?：:；;]')


def offered_phrase(answer):
    if not answer or len(answer) > 480:
        return answer
    preface, _, last = answer.rpartition('\n')
    found = _OFFER.fullmatch(last.strip())
    if not found:
        return answer
    # Only an isolated empathy paragraph may be left off. Preserve warnings,
    # qualifications and any other offered alternative in their entirety.
    if preface and (not preface.endswith('\n') or '\n' in preface.strip() or len(preface) > 180
                    or not _EMPATHY.search(preface) or _WARNING.search(preface) or _CAUTIOUS.search(preface)):
        return answer
    line = found[1] or found[2]
    if (_CAUTIOUS.search(line) or line != line.strip()
            or not re.fullmatch(r'[^。！？!?\r\n；;：:]{4,140}[。！？!?]?', line)):
        return answer
    return line


# Last instructions outrank earlier ones. Do not mistake a question about
# a feeling for a request to solve the whole situation.
_QUIET_END = re.compile(
    r'(?:就想让你|只想让你|只要你|你能不能|能不能|你能先|你能|你可以|可以|想让你|就|先)?陪我(?:安静地?|静静地?)?(?:坐|待|呆|待着|坐着|待在这)一会儿?'
    r'(?:就好|就行|吗|好吗|行吗|可以吗|什么都别问|不用说什么|别追问|不用问我)?$|'
    r'(?:先|就|只要)?(?:不要|不用|别)(?:急着|急于|再)(?:给我|跟我|帮我)?(?:出主意|分析|讲道理|想办法)(?:吧|行吗|好吗|可以吗)?$|'
    r'(?:しばらく|今は)?(?:黙って|静かに)そばにいて(?:ほしい|くれる)?$')
_AFTER = re.compile(r'(?:等我|听我|让我|我先)(?:把话|把事情|把这件事|全部|都)?(?:说|讲|聊)完(?:以后|之后)?(?:你)?再'
                    r'(?:帮我|跟我|和我|告诉我|谈|商量|给我|想|说|聊|提|分析|一起)|(?:说完了|讲完了)以后再')
_NOW = re.compile(r'(?:我(?:已经)?(?:说|讲)完了|我改主意了|我又想了想|我现在|现在还是|现在就|我想好了)')
_ASK_PERSONAL = re.compile(
    r'(?:你觉得|你认为|你会不会|你怎么想|你怎么看|你会怎么|你愿不愿意|换成你|如果是你|你来说|'
    r'我该不该|该怎么|我应不应该|你能帮我|我能不能|能不能帮我|どう思う|どうしたら|どうすれば|君なら)'
    r'|我想听听?你(?:的)?(?:想法|看法|意见)|我想知道你')
_PULL_BACK = re.compile(r'算了(?:先)?不问|不用回答|不必回答|当我没问|不想听答案|我不是在问|我没有问|我没问|别回答|不用答|先不问|答えなくていい')
_COVER = re.compile(
    r'(?:哈哈+|笑着|笑嘻嘻|装作开心|嘴上说|強がっ|笑って).{0,25}?(?:无所谓|不在乎|没事|没关系|大丈夫|都行|挺好的|很开心|也好).{0,24}?'
    r'(?:其实我|可我|但我|可是我|我却|我还是|一转身|回到家|本当は).{0,20}?(?:难过|难受|鼻子一酸|委屈|想哭|掉眼泪|眼泪|哭了|笑不出来|泣き|寂し)|'
    r'(?:我|其实我)(?:只是|一直|还在)?(?:装作|装得|假装|强装|硬撑着)(?:自己)?(?:没事|不在乎|无所谓|很?开心|在笑)'
    r'.{0,24}?(?:怕你|不想让|担心|笑不出|装不下去|想哭|委屈|难受|难过)')


# Laughter alone is weak evidence. Abstain on negation or another
# speaker, even if a phrase in the middle sounds emotional.
_NOT_OWN = re.compile(
    r'(?:他|她|别人|那个人|同事|同学|朋友|室友|搭档)(?:们)?(?:也很|也|就|看起来|其实|好像|特别|一直|当时|突然|觉得|自己|有点|很|在|挺|都|还){0,4}'
    r'(?:哈哈|嘴上说|笑着|强装|假装|难过|难受|委屈|想哭|哭了|眼泪|鼻子一酸)|'
    r'(?:也没|没有|不再|并不|不会|从没|不曾|不|没)(?:那么|这么|多|很|觉得|感到|感到很|真的|怎么|特别|再|多么){0,3}'
    r'(?:难过|难受|委屈|想哭|掉眼泪|哭了|鼻子一酸)')


def _waiting(words):
    last=list(_AFTER.finditer(words))
    return bool(last and not _NOW.search(words,last[-1].end()))


def _preference(text, detail):
    import followups as f
    # A negative spans bubbles too. Test it first so the positive substring
    # in e.g. "不要给我建议" cannot turn into a request for advice.
    clause = clean(text[-180:])
    quiet = _QUIET_END.search(clause)
    if quiet:
        before=clause[max(0,quiet.start()-7):quiet.start()]
        before=re.sub(r'(?:不想听|别给我|不要给我)(?:建议|意见|出主意)$','',before)
        if re.search(r'不要|不想|不用|不必|不需要|不是|别叫|不让|不准|如果|假如|才不|不用你|别$|不$|没让|没说|并非|不愿意',before):
            return ''
        return 'listen'
    if _waiting(clause) and not re.search(r'不是|不用等|不要等|别等|不想等|无需等|不必等|不用听|如果|比如|假如|不让|没让|不需要',clause):
        return 'listen'
    hear = _EXPLICIT_HEAR.search(clause)
    idea = _EXPLICIT_IDEA.search(clause)
    if hear:
        # A choice or a negated quotation is not an instruction to withhold help.
        if re.search(r'(?:要|需|用|想|不是(?:说|让你)?|并非|如果|假如)$', clause[:hear.start()]):
            return ''
        return 'listen'
    if idea and not _REVERSE.search(clause[max(0,idea.start()-5):idea.start()]):
        return 'advice'
    if _changed_request(text):
        # A present, specific request after a change can supersede a
        # remembered preference. An explicit quiet ending still wins above.
        return 'advice'
    current = f.current_comfort(text)
    if current == f._IDEA:
        return 'advice'
    if current in (f._HEAR, f._WAIT, f._RESPECT):
        return 'listen'
    if any(f.COMFORT[key] in detail for key in (f._IDEA, f._RESUME)):
        return 'advice'
    if any(f.COMFORT[key] in detail for key in (f._HEAR, f._WAIT, f._RESPECT)):
        return 'listen'
    return ''


class Reading:
    # Short-lived and local. Evaluate each signal at most once and defer any
    # checks needed only by a classifier result until that result arrives.
    def __init__(self, text, detail):
        self.text, self.words, self.detail = text, clean(text), detail

    def needed(self, route, feeling):
        if route in ('urgent', 'boundary', 'clarify') or feeling in ('stop', 'identity', 'clarify', 'crisis'):
            return False
        text, s, detail = self.text, self.words, self.detail
        if (not s or STOP.search(s) or emotion.paused(s) or story.RETRACT.search(s) or cue.END.search(s)
                or _CLOSE.search(s) or cue._LIGHT in detail or cue._REPAIR in detail):
            return False
        if (_MATERIAL.search(s) or cue.REPORTED.search(s) or
                ('哈哈' in s and (not (_MASK.search(s) or self.cover) or s.endswith('哈哈')))):
            return False
        reference = self.reference
        current = emotion.focus(text)
        closing = s if current == text else clean(current)
        if reference:
            # "你是开玩笑的还是认真的" isn't a retraction by the speaker.
            closing = re.sub(r'开玩笑的(?=还是)|(?<=还是)开玩笑的(?=[呀啊呢]*$)', '开玩笑', closing)
        if emotion.ends(closing) or (story.DENIED_FEELING.search(s) and current == text):
            return False
        if reference:
            return True
        if _COVER.search(s) and _NOT_OWN.search(s) and not (self.absent or self.held_back or self.live_questions):
            return False
        if self.cover and not (emotion._META.search(s) or story.MENTION.search(s)):
            return True
        if JOKING.search(s) or emotion._META.search(s) or story.MENTION.search(s):
            return False
        if (cue._ANSWER.fullmatch(s) or cue.ACK.fullmatch(s)) and any(hint in detail for hint in _AMBIGUOUS):
            return True
        if story.SARCASM.search(s):
            return True
        if route == 'followup' and feeling == 'support' and story.DEFLECT.fullmatch(s.removesuffix('よ')):
            return True
        if self.hesitates or self.absent:
            return True
        pain = self.pain
        if self.torn and (_PERSONAL.search(s) or pain):
            return True
        if pain and self.mixed:
            return True
        if emotion._PLAIN.search(s) or emotion._OBJECT.search(s) or story.NEW_TOPIC.search(s):
            return False
        own, _ = story.affect_input(current, clean)
        personal = feeling != 'past' and re.search('我|怕|关系|离开|失去|見捨て|嫌われ|失う|離れ|関係', own)
        return bool(story.DISTRESS.search(own) or (personal and story.COMPLEX.search(own))
                    or (_PAIN.search(own) and emotion.signals(current) >= 2))

    @cached_property
    def cover(self):
        return bool(_COVER.search(self.words) and not _NOT_OWN.search(self.words) and
                    not re.search(r'假如|要是|如果|开玩笑|只是玩笑|不是我|不是说|模仿|表演|没在装|不是装|不再|其实并不|也不难过|不想哭|我没有|我并没有|并不难过|她说|他说|比如|例如|举例',self.words))

    @cached_property
    def live_questions(self):
        """Count answerable requests without keeping a list of actual questions."""
        if self.phrase or self.reference or self.preference == 'listen' or self.tense:
            return 0
        count=0
        share=False
        pieces=re.sub(r'[，,](?=(?:那|还有|另外|然后)?(?:如果是你|换成你|你会怎么|你又觉得))','。',self.text)
        # Count questions the speaker still wants answered. An earlier
        # hypothetical or retracted idea is not a second request.
        changed=_changed_request(self.text)
        if changed:pieces=changed
        for m in re.finditer(r'[^。！？!?\n；;]+[。！？!?；;]?',pieces):
            clause=m[0].strip()
            if _PULL_BACK.search(clause):
                count=0
                share=False
                continue
            if re.search(r'怕你觉得|担心你觉得|如果你觉得|不是问|不是想问|不想问|不问你|不要你|没让你|不想知道|不需要你|不指望|我没要|别帮我|不用帮我|等我说完|等我讲完|不是让|我不想听|只是自言自语|哪有|难道|怎么可能|凭什么',clause):
                continue
            if re.fullmatch(r'你觉得|你认为|能不能帮我',clause.rstrip('。')):
                continue
            if re.search(r'他问|她问|举例|假设|台词|她想问|他想问|自言自语|[“”「」『』【】《》："‘’]',clause):
                continue
            if _ASK_PERSONAL.search(clause) or _direct_action(clause):
                count+=1
            elif clause.endswith(('？','?')) and _sharing_action(clause):
                share=True
        return min(count + int(share and count>0),2)

    @cached_property
    def explicit_listen(self):
        if self.preference!='listen' or self.phrase or self.tense or self.ambiguous or self.reference:
            return False
        return bool(_EXPLICIT_HEAR.search(self.words[-180:]) or _QUIET_END.search(self.words[-180:]))

    @cached_property
    def focus_note(self):
        if self.phrase or self.reference or self.tense or self.ambiguous:
            return ''
        if self.live_questions and (self.strong or self.pain or self.preference=='advice'):
            if self.live_questions>1 and _changed_request(self.text):
                return '他最后改成想听你的意见。先接住感受，再直接答他问的每件事。问怎么说就给句能说出口的话，尊重选择，不写长篇分析或客套尾注。'
            return ('他问了不止一件事。接住他的难处，每个问题直接答到点上，不用列清单或总结。'
                    if self.live_questions>1 else '他在说感受，也在问你的看法。直接答他问的那一点，别只剩安慰。')
        if self.cover:
            return '笑和难受可以同时有。接住他亲口说的感受，不揭穿、不猜他逞强，不添情节，别急着指挥他怎么做。'
        return ''

    @cached_property
    def phrase(self):
        return phrase_request(self.text)

    @cached_property
    def preference(self):
        if self.phrase:
            return 'advice'
        return _preference(self.text, self.detail)

    @cached_property
    def torn(self):
        return bool(_TORN.search(self.words))

    @cached_property
    def ambiguous(self):
        return any(h in self.detail for h in _AMBIGUOUS) or self.torn

    @cached_property
    def question(self):
        return bool(_REAL_ASK.search(self.text) or _REAL_ASK.search(self.words))

    @cached_property
    def reference(self):
        return bool(_MEANING.search(self.words) or _REFERENCE.search(self.words) or _meaning_end(self.text))

    @cached_property
    def held_back(self):
        return bool(_HESITATE.search(self.words))

    @cached_property
    def hesitates(self):
        return self.held_back or bool(_DOUBT.search(self.words))

    @cached_property
    def empty_seat(self):
        return bool(_EMPTY_SEAT.search(self.words))

    @cached_property
    def absent(self):
        return self.empty_seat or bool(_ABSENCE.search(self.words))

    @cached_property
    def pain(self):
        return bool(_PAIN.search(self.words))

    @cached_property
    def mixed(self):
        return cue._MIXED in self.detail or bool(self.pain and _TURN.search(self.words))

    @cached_property
    def tense(self):
        return cue._TENSE in self.detail or bool(story.SARCASM.search(self.words) or _PRESSURE.search(self.words))

    @cached_property
    def strong(self):
        return bool(self.cover or self.mixed or self.absent or self.hesitates or story.DISTRESS.search(self.words))

    @cached_property
    def local(self):
        # Describe only explicit wording. Do not guess the classifier's answer.
        if self.phrase:
            return ''  # The draft already has the final wording constraint.
        if self.live_questions>1 and self.preference=='advice':
            return self.focus_note
        if self.focus_note and self.preference!='advice':
            return self.focus_note
        if self.preference and not self.tense:
            from followups import COMFORT
            if not any(h in self.detail for h in COMFORT.values()):
                return ('以最后的要求为准，先听他讲，不抢着出主意。' if self.preference == 'listen'
                        else '若P明确问了办法，接住感受后也回应他的问题。')
        if not self.preference and not self.tense:
            if self.reference:
                return '若P在问你刚才那句话，回看原话，直接讲清你的本意。'
            if self.held_back:
                return '先回应P开口的顾虑，直接说你的态度，别嫌他多想、开玩笑或催他。'
            if self.empty_seat:
                return '留意习惯和眼前的落差，别猜缺席的原因。'
            if self.mixed and cue._MIXED not in self.detail and len(self.text) > 160:
                return '事情的结果和心情可能不一致，顺着P最后说的感受。'
        return ''

    def accepts(self, tags):
        # Never infer an agreement, choice or refusal from a weak answer.
        if {'选前者', '选后者'} & tags:
            return False  # Explicit selections are handled by the local choice logic.
        if '确认' in tags and (self.ambiguous or self.hesitates or tags & {'拒绝','改口','需要澄清'}):
            return False
        if self.ambiguous and tags & {'拒绝','告别'}:
            return False
        if tags & {'玩笑','闲聊','告别'} and (self.strong or self.tense):
            return False
        if self.phrase and not tags <= {'询问','改口','追问'}:
            return False
        if self.preference == 'listen' and tags & {'询问','追问','确认'}:
            return False
        if self.preference == 'advice' and tags & {'拒绝','告别','需要澄清'}:
            return False
        return not (self.reference and tags & {'确认','拒绝','告别','玩笑'})

    def direction(self, tags):
        if self.phrase:
            return ''
        if self.preference == 'listen':
            return '按P最后的意思听他说。接住一个细节就好，先不追问或提办法。'
        if self.focus_note and (self.preference != 'advice' or self.live_questions>1):
            return self.focus_note
        if self.preference == 'advice':
            return 'P最后明确想商量。回应他的难处，也给一个贴合限制的具体想法，选择留给他。'
        if self.reference:
            return '结合前文解释你刚才那句话。指代确实不清时只确认缺的那一点，不把问题原样问回去。'
        if self.tense:
            return '若刚才说重了，就回应那处不妥。别把反话当夸奖，也别逼他表态。'
        if self.held_back and tags & (_SUPPORT_TAGS | {'试探','需要澄清'}) and not self.preference:
            return '先回应P开口的顾虑，直接说你的态度。别训他多想，别拿嫌烦开玩笑，不催他、不替P选定。'
        if self.ambiguous and (tags & {'需要澄清','试探','改口'}):
            return '有犹豫就留点余地，不把应声当作答应，也不替P选定。'
        if self.hesitates and tags & (_SUPPORT_TAGS | _QUESTION_TAGS | {'试探','示好','道歉'}):
            return '先回应P开口的顾虑。问到你的感受就如实说，不催他交代没说完的事。'
        if tags & {'询问','追问'}:
            return '回应他实际问的那一点。即使夹着情绪，也别只安慰而漏答。'
        if self.absent and tags & (_SUPPORT_TAGS | {'分享','回忆'}):
            return '就着P提到的日常动作回应那份落差，不补写谁离开了、原因或结局。'
        if self.mixed and tags & (_SUPPORT_TAGS | {'分享','回忆'}):
            return '留意事情的结果和P此刻感受的具体落差，别只庆祝或替他宣布释怀。'
        if '需要澄清' in tags:
            return '先接能确定的部分。仅在缺少的信息会改变回答时轻轻确认，不替他下结论。'
        if '寻求陪伴' in tags:
            return '就着他眼前的事表达陪伴，给他留点空白。'
        if '倾诉' in tags:
            return '接住他刚说出的一个具体细节，别急着讲道理或催他说下去。'
        if '试探' in tags:
            return '说清你自己的态度，不猜他为什么这么问。'
        if '改口' in tags:
            return '顺着这次改口回答，不沿用已经撤回的意思。'
        return ''
