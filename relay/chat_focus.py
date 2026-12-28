"""Read-only prompt selection for self-contained, low-stakes typed QQ turns."""
import re
from memory import private_turn
import tang_trio
import chat_nuance as cue
from memory import scene_tags, _bigrams
from followups import RECALL, FORGET, CHANGE, OTHERS, HYPOTHETICAL, UNCERTAIN, JOKING, UNSAFE

_SOCIAL = re.compile(
    r'(?:糖糖|あめちゃん|アメちゃん|喂|嘿)?(?:在[吗嘛不]|在不在|你好呀?|嗨+|哈[啰喽]|'
    r'早[安上]?好?|午安|晚安|睡了[么吗]?|我(?:刚)?(?:下班了|放学了|到家了|起床了|睡醒了|去睡觉了)|'
    r'(?:现在|你|你现在)?(?:在干[嘛吗啥]|在做什么|干嘛呢)|おはよ[うー]?|おやすみ(?:なさい)?|ただいま|何してる)'
    r'[呀啊啦呢嘛~～。！？!?…]*',re.I)
# Clear new activities and everyday choices can use a topic-ranked window.
_PRESENT=re.compile(
    r'(?:(?:今天|现在|今晚|中午|刚才)?我(?:今天|刚才|今晚|刚刚?|正[在想]|现在|准备|打算|下班了|在路上|出门|吃了|去买).{1,32}'
    r'|(?:今晚|今天|现在|中午|下午|晚上)(?:想|要|去|吃|看|听|玩|打).{1,22}|'
    r'你(?:想|要|今天想|今晚想)(?:吃|看|听|玩|打).{1,22})')
_PROTECT=re.compile(r'说过|我们|还没|这个|那个|第一|第几|接着|继续|呢$|前几|为什么|如果|你说|她说|他说|不对|记错|改了|换了|'
                    r'习惯|喜欢|讨厌|以前|还是老|最近|一直|曾经|从来|一起|应该|刚才说|叫什么|的名字|不是|不再|'
                    r'翻译|去世|死|药|难过|孤独|受伤|痛|钱|病|秘密|住址|密码|[“”「」]|https?:')
_KEEP = re.compile(
    r'约[好定]|答应|改[成期]|别再|以后|下次|说好|刚刚|取消|不喜欢|记住|忘[了记]|'
    r'难受|失眠|吵架|不开心|生气|对不起|和好|不舒服|抱歉|讨厌|分手|害怕|担心|想死|自残|别问|'
    r'約束|ごめん|つらい|不安|怒って|心配|やめて')
_DATE = re.compile(r'【\d{4}-\d\d-\d\d(?: 阿P说过的话，仅作备忘)?】')
_HEADER = '【糖糖的长期记忆】'

def simple(text,prior,frame):
    return (frame.route=='daily' and not any(getattr(frame,k,False) for k in (
        'feeling','stop','tease','returning')) and len(text)<=32 and not private_turn(text)
        and '\n' not in text and not _PROTECT.search(text)
        and not any(rule.search(text) for rule in (RECALL,FORGET,CHANGE,OTHERS,HYPOTHETICAL,UNCERTAIN,JOKING,UNSAFE))
        and not tang_trio.complex_turn(text,frame.route)
        and bool(_SOCIAL.fullmatch(re.sub(r'\s+','',text)) or _PRESENT.fullmatch(text))
        and not _KEEP.search(text)
        and not tang_trio.needs_history(text)
        and not any(_KEEP.search(row['content']) for row in prior))

def focus(text,context,prior,frame):
    """Keep all recent messages. Only prune labelled diary sections, never explicit recall.
    The read-only ledger, relationship, selected hints and new instructions are kept.
    """
    if len(context)<850 or not context.startswith(_HEADER) or not simple(text,prior,frame):
        return context
    lines=context.splitlines()
    if len(lines)<3 or not _DATE.fullmatch(lines[1]):return context
    records=[]
    title=None
    query=_bigrams(text)-{'今天','现在','刚才','我在','今晚','什么','在干','想要','准备','我要','下班'}
    labels=set(scene_tags(text))
    for line in lines[1:]:
        if _DATE.fullmatch(line):
            title=line
        elif line and title:
            related=bool(labels.intersection(scene_tags(line)) or len(query.intersection(_bigrams(line)))>=2)
            protected=bool(_KEEP.search(line) or line.startswith(('阿P亲口确认','阿P说过的约定')))
            records.append((title,line,protected,related))
    # Read relevance newest-first and send in chronological order. Important
    # corrections and related details are never truncated to fit the small window.
    budget=720
    selected=[]
    for title,line,protected,related in reversed(records):
        if protected or related or len(line)<=budget:
            selected.append((title,line))
            budget-=len(line)
    out=[lines[0]]
    prev=None
    for title,line in reversed(selected):
        if title!=prev:
            if prev:out.append('')
            out.append(title)
            prev=title
        out.append(line)
    return '\n'.join(out) if len(out)>1 else ''

def unresolved(text,prior,context):
    """Return a fixed cue only for one unfinished subject in confirmed redacted rows.
    Never scan raw files; edits and forget masks are applied before this function.
    """
    plain=text.strip().rstrip("。.!！?？～~ ")
    if not (cue.RETURN.fullmatch(plain) or re.fullmatch(
            r'我(?:上次|之前|刚才)?(?:说到哪了|有什么事没说完|说的游戏|说的动漫|说的那首歌)(?:来着)?',plain)):
        return ''
    if private_turn(text):return ''
    rows=[]
    for message in reversed(prior):
        if message['role']!='user':continue
        rows.append(message['content'])
    # Only user-attributed dated memos are eligible; never mine prose from a diary.
    memo=False
    for line in reversed(context.splitlines()):
        if _DATE.fullmatch(line):
            memo='阿P说过的话' in line
            break
    if memo:
        tail=context.rsplit('阿P说过的话，仅作备忘】',1)[-1]
        rows.extend(m[1] for row in reversed(tail.splitlines()) if (m:=re.fullmatch(r'\[\d\d:\d\d\] (.+)',row)))
    subjects=set()
    asked=cue._topic(plain)
    for body in list(dict.fromkeys(rows))[:14]:
        if len(body)>240 or '\n' in body or cue._sensitive(body) or any(
            r.search(body) for r in (cue.REVISED,CHANGE,FORGET,OTHERS,cue.REPORTED,HYPOTHETICAL,JOKING,UNCERTAIN)):
            return ''
        if cue.DONE.search(body) or re.search(r'过了|扯平|解决了|不提了|不用了|结束了|不(?:想|再)?(?:打|玩|听|看|追|找|继续)了|やめた|もういい|弃坑|放弃了',body):break
        if cue.OPEN.search(body) and not cue._topic(body):return ''
        subject=cue._topic(body)
        if not subject or (asked and subject!=asked):continue
        if cue.QUESTION.search(body) or not (cue.IN_PROGRESS.search(body) and cue.OPEN.search(body)):break
        subjects.add(subject)
    if len(subjects)!=1:return ''
    return f'P提过{subjects.pop()}有件事还没说完。只有他愿意接着聊时再顺口提，不猜进度、结果或时间。'
