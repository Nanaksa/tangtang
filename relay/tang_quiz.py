"""Whitelisted, read-only quiz cards for P. No history or URLs supplied by the model."""
import re
import unicodedata
from dataclasses import dataclass
from urllib.parse import quote

@dataclass(frozen=True)
class Page:
    title: str
    url: str
    heading: str
    markers: tuple[str,...]

# Only a fixed identifier crosses the draft boundary. The model never chooses the URL.
PAGES = {
    'tsundere': Page('傲娇指数测试（8 题）','https://ez-quiz.com/zh-cn/tsundere-test',
                     '傲娇测试',('8 道题','开始傲娇测试')),
    'tsundere_tw': Page('傲嬌測驗（繁體，35 題）','https://www.idrlabs.com/tw/tsundere/test.php',
                        '傲嬌測驗',('第 1 題','35 題','下一題')),
    'traits': Page('16Personalities 中文人格测试','https://www.16personalities.com/ch/'+quote('人格测试'),
                   '免费人格测试',('人格类型','16Personalities')),
    'career': Page('职业性格测试','https://www.arealme.com/16types/cn/',
                   '免费职业性格测试',('开始测试','职业性格测试')),
}
CANDIDATES={'tsun':('tsundere','tsundere_tw'), 'traits':('traits','career'), 'career':('career',)}
_TEST=re.compile(r'测试|測試|测验|測驗|小测|诊断题|診断|テスト|クイズ|quiz|mbti|16personalities',re.I)
_TSUN=re.compile(r'嘴硬|心软|口是心非|好哄|难哄|傲[娇嬌]|ツンデレ')
_PERSONALITY=re.compile(r'性格|人格|mbti|16personalities|十六型|16型|パーソナリティ',re.I)
_NOLINK=re.compile(r'(?:别|不要|不想|不用|无需|不必|不准|不许|别再|停止|取消).{0,8}(?:[找发给测传贴看搜查]|链接|网址|联网)|不测|别了|算了|只[要想].{0,4}原(?:版|址|链|网|来|本)|不要替代|送らない|送らなく|いらない|不聊|换个话题')
_LINK=re.compile(r'链接|連結|链接地址|网址|地址发|入口|网页|网站|どこで|リンク|url',re.I)
_WANT=re.compile(r'想要|想测|测一测|能测|想做|查一?下|查[个查]|搜一?[个下搜]|搜索|推荐|来一个|在哪测|在哪做|发[个给下过来我]|给个|来个|给我|分享|丢个|甩个|求个|找[下一个份来]|哪[里儿]测|怎么测|我也.{0,5}(?:[想要来做玩试测]|试试)|让我.{0,6}[测来做玩试]|想.{0,3}(?:测测|做个|试试)|测测看|やりたい|送って|教えて|試したい|私も')
_WHAT=re.compile(r'(?:什么|哪[个种份]|啥|怎样的|どんな|何の).{0,10}(?:测试|测验|小测|診断|テスト)|(?:测试|测验|診断).{0,5}(?:叫啥|叫什么|是哪个|是啥)')
_PIVOT=re.compile(r'电影|游戏|音乐|歌单|听歌|歌曲|网易云|论文|喝了|饮料|零食|好喝|好吃|奶茶|红茶|咖啡|麒麟|可乐|汽水|饼干|安装|下载|药物|药品|抑郁|焦虑|自残|自伤|疾病|诊断书|病情|健康|血压|网速|测速|代码|软件|硬件|成绩|考试|链接安全|解读|链接失效|转账|支付|登录|password|验证码|https?[:：]|\[CQ:',re.I)
_SOURCE=re.compile(r'刷到|推特|刚看|我.{0,8}(?:做过|做了|测了|测出|玩了|刚测|刚做)|刚.{0,6}(?:做了|测了)|结果说|结果是|测试结果|测出来|刚玩|测试说|測った|診断結果|やってみた|流れてきた|見つけた|Twitter',re.I)
_DEFLECT=re.compile(r'自己.{0,3}(?:搜|找|查)|关掉|关了|不发|不想给|懒得|不给|自己去|你配吗|刚才.{0,5}(?:忘|关)|才不要|谁要发|丢了|已经删')
_ONLY_ORIGINAL=re.compile(r'只[要想].{0,4}原(?:版|址|链|网|来|本)|不要替代|不要同类|别发别[的家]')
_BANTER=re.compile(r'^(?:笨蛋|阿呆|呆子|小气鬼|好吧|好啦|嗯|哦|哈哈+|笑死|www+|哼|真是的)[啊嘛呀啦~!！。？?]*$',re.I)

_REFERENCE=re.compile(
    r'糖糖|你|我|也|她|想|要|试试|刚刚|刚才|前面|上面|之前|说|提到|那|这|个|一|份|性格|测试|测验|'
    r'来|再|一下|刚|链接|网址|网站|地址|入口|网页|给|发|过|丢|甩|点|下|让|也|做|玩|测|看|试|'
    r'分享|求|可以|能|把|的|有|找|吗|呢|啊|呀|哇|嘛|呗|吧|快|在哪|怎么|哪儿|哪里|是|叫|啥|什么|哪个|请|麻烦|帮|'
    r'种|在哪|哪做|能做|テスト|診断|の|を|送って|リンク|それ|その|私も|やりたい|試したい|どこで|教えて|url|[?!，。,.~～\s]',re.I)

def fabricated(text):
    """Check the whole proactive draft before split/delivery, never scan the diary."""
    return bool(_TEST.search(text) and _SOURCE.search(text))

def _topic(s):
    if _TSUN.search(s):return 'tsun'
    if '职业性格' in s:return 'career'
    if _PERSONALITY.search(s):return 'traits'
    return ''

def followup(text, rows, blocked):
    """Return (fixed topic ID, mode). Never forward a historical turn as a query."""
    if len(text)>160 or _PIVOT.search(text) or re.search(r'我(?:刚|来|先|可以|要)?(?:发|给|分享)(?:个|你|条|一条|了)|我有个链接|我把.{0,6}发你',text):return None
    ask=bool(_LINK.search(text) or _WANT.search(text))
    what=bool(_WHAT.search(text))
    if not (ask or what):return None
    only=bool(_ONLY_ORIGINAL.search(text))
    if _NOLINK.search(text) and not only:return None
    explicit=bool(_TEST.search(text))
    topic=_topic(text)
    if topic and (explicit or _LINK.search(text) or re.search('想测|测测|测一测',text)):
        return topic, ('original' if only else 'direct' if ask else 'describe')
    if not only and not topic and _REFERENCE.sub('',text):
        return None
    if not explicit and not _LINK.search(text) and not re.search(r'测|試したい|やりたい|我也想试试|也想玩|也想做|发我|发来|发下|给个|送って|私も',text):
        return None
    # Consecutive confirmed bubbles form a single turn. Do not skip over a new topic.
    turns=[]
    for item in reversed(rows[-12:]):
        role=item.get('role')
        value=unicodedata.normalize('NFKC',str(item.get('content') or ''))[:650].strip()
        if role not in ('assistant','user') or not value or blocked(value) or _PIVOT.search(value):break
        if turns and turns[-1][0]==role:
            if turns[-1][2]>=3:break
            turns[-1]=(role,value+' '+turns[-1][1],turns[-1][2]+1)
        elif len(turns)>=7:break
        else:turns.append((role,value,1))
    anchor=False
    for i,(role,value,_) in enumerate(turns):
        if role=='user':
            if _NOLINK.search(value) or not (_TEST.search(value) or _LINK.search(value)
                    or _BANTER.fullmatch(value) or _WANT.search(value) and '测' in value):
                break
        elif not (_TEST.search(value) or _TSUN.search(value) or _LINK.search(value) or _DEFLECT.search(value)):
            if not (i==0 and len(turns)>1 and _BANTER.fullmatch(turns[1][1])):break
        anchor=anchor or bool(_TEST.search(value))
        topic=topic or _topic(value)
        if anchor and topic=='tsun':break
    if anchor and topic:
        return topic, ('original' if only else 'related' if ask else 'describe')
    if (_LINK.search(text) and (explicit or '测' in text)) or (explicit and what):
        return '', 'clarify'
    return None

def guidance(mode,page_id):
    common=('P在接着聊趣味性格测试。自然接话，别把它说成专业评估。没有证据证明之前亲测过或有原链接，'
            '不要声称在推特或别处刷到过、刚关掉、已做完或知道结果。不要杜撰题目和出处，不要推给P自己找。')
    if mode=='clarify':return 'P想找一份测试，但具体主题不明。只问想测哪个方面，别编造测试、网址或经历。'
    if mode=='original':return common+'只想要原版，坦白没有核实到原链接，不用别的冒充。'
    if mode=='describe':return common+'解释刚才说的是哪类测试。坦白没有能确认的原版，不编具体来源。'
    if not page_id:return common+'这次没有验证到可用页面。直接说明，可提议自己出一道小题，不说已经发了链接。'
    return (common+'系统已核对并会在这一条文字末尾附上「'+PAGES[page_id].title+'」的真实入口。'
            '你只写一两句聊天正文，别写网址、链接占位符或编号，不必问要不要链接。'
            +('提醒这是新找到的同类测试，不能说是最初那份。' if mode=='related' else '可以邀请P做完聊聊结果。'))

def card(page_id,mode):
    if not isinstance(page_id,str) or page_id not in PAGES or mode not in ('related','direct'):return ''
    page=PAGES[page_id]
    return ('同类测试 · ' if mode=='related' else '趣味测试 · ')+page.title+'\n'+page.url

def clean_reply(answer,mode,page_id):
    # A generated link or first-person browsing claim never substitutes for the checked page.
    if (not answer or _DEFLECT.search(answer) or _SOURCE.search(answer)
            or re.search(r'(?:这|那|就|正|还)是.{0,6}(?:原版|原链接|刚才那|之前那)|原链接是|原版找到了|一模一样|自分で探|\\[nrt]|\[.*?(?:链接|网址|测试).*?\]',answer)
            or page_id and re.search(r'(?:发不了|没法发|无法发|不能发|不给你|链接呢|要不要.{0,3}发|要我发)',answer)
            or not page_id and re.search('给你发|链接在|发你了|点这里|发过去|发给你|看下面|我找了',answer)):
        if page_id:return PAGES[page_id].title
        return '你想测哪一类？' if mode=='clarify' else '之前那份没有能确认的原链接。'
    return answer
