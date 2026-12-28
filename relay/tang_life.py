"""Short, public reference cards for Ame's fictional day. Only fixed official pages."""
from dataclasses import dataclass
from datetime import datetime,timezone,timedelta
import re

@dataclass(frozen=True)
class Item:
    name: str
    jp: str
    url: str
    heading: str
    match: tuple
    detail: str
    tag: str
    flavor: str

def kirin(id):
    return 'https://products.kirin.co.jp/softdrink/softdrink/detail.html?id='+str(id)

# The note is allowed only when the official entry still matches BOTH the product and its features.
ITEMS={
 'lemon':Item('麒麟午后红茶柠檬茶','午後の紅茶 レモンティー',kirin(8813),'午後の紅茶 レモンティー',
     ('紅茶の香り','レモンの甘酸っぱさ'),'红茶香配柠檬的酸甜','柠檬茶|柠檬红茶|柠檬味|檸檬茶|レモンティー','酸|茶香|茶味|甘|香り'),
 'milk':Item('麒麟午后红茶奶茶','午後の紅茶 ミルクティー',kirin(8816),'午後の紅茶 ミルクティー',
     ('紅茶の豊かな香り','ミルクの濃厚な味わい'),'茶香明显、奶味浓郁，没有甜度结论','奶茶|ミルクティー','奶味|奶香|乳香|香|浓|濃厚|ミルク感|コク'),
 'green':Item('麒麟生茶','キリン生茶',kirin(8685),'キリン 生茶',
     ('茶葉の自然なあまみ','さわやかな香り'),'清爽茶香和茶叶自然的甘味','绿茶|生茶|緑茶','清|甘|香|爽|さわやか|すっきり'),
 'black':Item('麒麟 FIRE One Day 黑咖啡','ファイア ワンデイ ブラック',kirin(8036),'ファイア ワンデイ ブラック',
     ('直火焙煎豆抽出物','香ばしさ'),'烘焙的焦香、香气突出','黑咖啡|ブラックコーヒー|ワンデイ|FIRE','烘|焙|香'),
 'red':Item('麒麟午后红茶原味','午後の紅茶 ストレートティー',kirin(8810),'午後の紅茶 ストレートティー',
     ('華やかな香り','心地よい渋み'),'茶香明亮、略有涩感','原味红茶|午后红茶原味|ストレートティー','香|涩|澀|渋'),
 'soda':Item('麒麟柠檬汽水','キリンレモン',kirin(6890),'キリンレモン 500ml',
     ('切りたてのレモン','さわやかですっきり'),'像刚切开的柠檬，清新爽口','柠檬汽水|汽水|キリンレモン','清|香|爽|さわやか|すっきり'),
 'pocky':Item('格力高百奇巧克力棒','ポッキーチョコレート','https://www.glico.com/jp/product/chocolate/pocky/47776/','ポッキーチョコレート',
     ('香ばしいプレッツェル','香りとコクのあるチョコレート'),'烤香的饼干棒裹浓郁巧克力','百奇|pocky|ポッキー|巧克力棒','香|浓|烤|饼干|コク|プレッツェル'),
 'chips':Item('卡乐比沙拉味薯条棒','じゃがりこ サラダ','https://www.calbee.co.jp/jagarico/products/detail/sarad','サラダ',
     ('にんじんとパセリ','あっさりサラダ味'),'有胡萝卜和欧芹，清淡的沙拉味','沙拉味薯条|じゃがりこ|薯条棒','清|淡|胡萝卜|欧芹|パセリ|あっさり|にんじん'),
 'shrimp':Item('卡乐比虾条','かっぱえびせん','https://www.calbee.co.jp/kappaebisen/products/popup01.php','かっぱえびせん',
     ('天然えび','香ばしくサクサク'),'有虾香、口感松脆','虾条|かっぱえびせん','香|脆|サクサク'),
 'hike':Item('《A Short Hike》','A Short Hike','https://ashorthike.com/','a short hike',
     ('hawk peak','climb'),'在山间散步攀岩，也能滑翔','a short hike|短途徒步','山|滑翔|爬|攀|登|飛'),
 'baba':Item('《Baba Is You》','Baba Is You','https://www.hempuli.com/baba/','Baba Is You',
     ('puzzle game','manipulating the rules'),'推着规则本身来改变解谜方式','baba is you','规则|规则块|ルール'),
 'bocchi':Item('《孤独摇滚！》','ぼっち・ざ・ろっく！','https://bocchi.rocks/tv/introduction/','ぼっち・ざ・ろっく',
     ('ひとり','ギター','結束'),'后藤一里一个人练吉他，后来有人邀她加入乐队','孤独摇滚|ぼっち・ざ・ろっく','吉他|乐队|ギター|バンド'),
}
DRINK=('lemon','green','milk','black','red','soda')
SNACK=('pocky','chips','shrimp')
_AVOID=re.compile(r'让你|(?<!要)不要|别再|不想|别喝|别吃|不喝|不吃|没(?:有)?(?:喝|吃|买|玩|看)|别发|不发|不需要|不用|不许|算了|不准|别给|不必|忘了|禁止|记忆|日记|转发|引用|密码|http|自伤|过量|酒|生病|难受|过敏|药|慢性病|抑郁|怀孕|失眠|血糖|治疗|咖啡因|多少钱|价格|熱量|卡路里|ブランドを変え|いらない|飲まない|食べない|(?<![a-z])od(?![a-z])',re.I)
_ASK=re.compile(r'什么牌|啥牌|喝(?:了|的|的是)?(?:啥|什么)|饮料是|哪[个款种家瓶罐杯]|好喝|好吃|味道|味儿|口感|什么味|啥味|甜不甜|苦不苦|酸不酸|好玩|哪里[能可以买]|链接|官网|发我|网址|地址|怎么样|好看|是什么|叫啥|叫什么|推荐|[?？]|何味|どんな|美味|おいし|リンク|何飲|何食')
_LINK=re.compile(r'链接|网址|官网|地址|入口|网站|リンク|url',re.I)
_ME=re.compile(r'我|刚|正在|手[边里]|今天|拧开|打开|开了|开了?一?[瓶罐包]|买了|拿了|泡了|点了|灌了|嘬了|尝了|拆开|捧着|抱着|啃着|啃了|翻出|冰箱里|倒了|冲了|开封|喝了|喝着|拆了|吃了|吃着|在喝|在吃|在玩|在看|さっき|いま|今|飲ん|食べ|開け|買っ|やって|見て|飲み|一本|一杯')
_ABOUT=re.compile(r'你|糖糖|あめちゃん|君は|何飲|何食|おやつ|推荐|给我挑|来一款')
_FOLLOW=re.compile(r'(?:你|这|那|刚才|喝的|到底|网站|能不能|看看|也想|再|刚说|下单|包装|有点|有没有|求|URL|url|了|还|咋|个啥|是啥|喝过|喝着|吃着|那瓶|过|直接|发给|让我|也要|试试|尝尝|尝|能发|发个|能把|想要|麻烦|可以|可以吗|啦|吧|分享|哦|啊|下|[~～]|刚才那|多少|饮品|你说|刚|刚刚|才|儿|好不好|牌子|牌|多|少|第|什么牌子的|刚刚|说的|一|瓶|款|个|杯|种|部|罐|饮料|零食|游戏|片子|动画|具体|是|的|给我|把|她|它|也|想|啥|什么|叫|味道|味|口感|呢|发|来|我|好|喝|吃|玩|看|买|甜|酸|苦|不|吗|啊|哪个|哪|样|么|怎|如|何|能|链接|官网|网址|页|面|入口|给|有|没|地址|下|呀|呗|吧|在哪|名|字|品牌|分享|得|更|讲|点|详细|それ|どう|どんな|味|おいしい|美味しい|リンク|送って|[?!，,。.！ ？])')
_OTHER=re.compile(r'拿铁|卡布奇诺|美式|抹茶|可乐|芬达|雪碧|果汁|波霸|珍珠|星巴克|酒|牛奶|豆浆|酸奶|椰汁|麦茶|乌龙|奶盖|ラテ|抹茶|コーラ|ビール|ほうじ茶|ほうじ|ウーロン')
_SHARED=re.compile(r'你喝|你吃|你要不要|给你|你有|你想|你在|你玩|你看|你刚|P[，、 ]?你|君は|飲んでね|食べてね|建议|不妨|多喝|快去|该喝|记得喝|记得吃')

@dataclass(frozen=True)
class Request:
    choices: tuple[str,...]
    follow: bool=False
    link: bool=False

def known(text):
    # For a follow-up we require a concrete brand/title, not just a flavour.
    for key,item in ITEMS.items():
        if not re.search(item.tag,text,re.I):continue
        if key in DRINK and not re.search('麒麟|午后红茶|午後の紅茶|キリン|FIRE|ワンデイ',text,re.I):continue
        if key in SNACK and not re.search('卡乐比|格力高|百奇|pocky|ポッキー|かっぱえびせん|じゃがりこ',text,re.I):continue
        return key
    return ''

def choices(text):
    if _OTHER.search(text):return ()
    key=next((k for k,v in ITEMS.items() if re.search(v.tag,text,re.I)),None)
    if key:return (key,)
    if re.search('咖啡|コーヒー',text):return ('black',)
    if re.search('红茶|紅茶',text):return ('red',)
    ids=DRINK if re.search('饮料|饮品|喝(?:了|的|的是)?(?:什么|啥)|何飲|飲み物|ドリンク',text) else SNACK if re.search('零食|小吃|お菓子|おやつ',text) else ()
    if not ids and re.search('玩了?个?游戏|玩(?:的|了)?什么游戏|刚在玩游戏|最近在玩游戏|玩了?款游戏|游戏推荐',text):
        ids=('hike','baba')
    if not ids and re.search('在看番|看了?部番|什么动漫|哪部动漫|什么动画|什么番|看动画|看动漫|追番',text):
        return ('bocchi',)
    if not ids:return ()
    day=datetime.now(timezone(timedelta(hours=9)))
    index=(day.toordinal()*4+day.hour//6)%len(ids)
    return (ids[index],ids[(index+1)%len(ids)])

_TOPIC_CHANGE=re.compile(r'换个话题|测试|测验|网页截图|微信|新电影|工作|游戏攻略|天气|身体|上班|下班|睡觉|晚安|别提了|不聊了')
_NAMED=re.compile('|'.join('(?:'+item.tag+')' for item in ITEMS.values()),re.I)
_INVENTED=re.compile(r'(?i)\d+(?:[.,]\d+)?\s*(?:元|块|円|日元|美元|卡|kcal|mg|毫克)|半价|打折|收据|订单号|买给你|助眠|提神醒脑|有疗效|保证|绝对无糖|官方认证|我(?:在|从).{0,14}(?:刷到|看到|搜到)')
def reference(line):
    if re.search(r'给你|我在|我的|(?<!给)(?<!让)(?<!发)我(?:刚|刚才|刚刚|今天|也|还)?(?:喝|吃|玩|看)',line):return False
    return not _FOLLOW.sub('',_NAMED.sub('',line))

def nearby(turns,blocked):
    # Preserve the full last reply when QQ delivered its punchline separately.
    grouped=[]
    for row in reversed(turns[-12:]):
        line=str(row.get('content','')).strip()[:650]
        role=row.get('role')
        if role not in ('assistant','user') or not line or blocked(line) or _TOPIC_CHANGE.search(line):break
        if _AVOID.search(line) and (role=='user' or re.search('日记|记忆|密码|http|自伤|过量|生病|过敏|药|饮酒|治疗|隐私|引用|转发',line)):break
        if grouped and grouped[-1][0]==role:
            if len(grouped[-1][1])>=3:break
            grouped[-1][1].insert(0,line)
        elif len(grouped)>=6:break
        else:grouped.append((role,[line]))
    for i,(role,parts) in enumerate(grouped):
        line=' '.join(parts)
        if role=='user':
            if not reference(line):break
            continue
        key=known(line)
        if key and not conflict(line,key):return key
        if _NAMED.search(line) or _OTHER.search(line):break
        # A short subjective reply can contain no product terms ("你猜，我都喝完了").
        # Its direct parent question must itself reference the active topic.
        if i+1<len(grouped) and grouped[i+1][0]=='user' and len(line)<=145:
            parent=' '.join(grouped[i+1][1])
            if _ASK.search(parent) and reference(parent):continue
        if not re.search('味|香|酸|甜|口感|脆|苦|涩|茶|顺口|清爽|好吃|好喝|好玩|吉他|滑翔|规则|挺喜欢|还行|不腻|奶|好看',line):break
    return ''

def request(text,turns,blocked):
    if len(text)>120 or _AVOID.search(text):return
    if (_ASK.search(text) or _LINK.search(text)) and reference(text):
        key=nearby(turns,blocked)
        if key and not conflict(text,key):
            same=(not re.search('喝|饮料|饮品',text) or key in DRINK) and (
                not re.search('吃|零食',text) or key in SNACK) and (
                not re.search('好玩|游戏',text) or key in ('baba','hike')) and (
                not re.search('好看|动画|片子',text) or key=='bocchi')
            if same:return Request((key,),True,bool(_LINK.search(text)))
    ids=choices(text)
    if not ids:return
    if (known(text) and (_ASK.search(text) or _LINK.search(text))) or (_ABOUT.search(text) and
            re.search('喝|饮料|吃|零食|饮品|推荐|在看|在玩|最近玩|想玩|游戏|动漫|动画|追番|什么番|何飲|何食|飲ん',text)):
        return Request(ids,False,bool(_LINK.search(text)))

def sensitive(text):
    return bool(_AVOID.search(text))

def spontaneous(reply):
    """Lookup after an unplanned first-person draft only, never a suggestion for P."""
    if not reply or _AVOID.search(reply) or reply=='LITE_SKIP':return
    for part in re.split('[。！？!?\\n]',reply):
        if not _ME.search(part) or re.search('我(?:也|还)?(?:想|要|打算|准备|没|不敢|决定|不能|不想|不喜欢|想要)(?:去|再)?(?:吃|喝|买|玩|看)|你.{0,5}喝的|你.{0,5}吃的',part):continue
        if _SHARED.search(part) and not re.search('我(?:刚刚|刚才|今天|刚|还|在|正在|又|也)?(?:喝|吃|买|开|拆|在玩|在看)',part):continue
        if (not re.search(r'喝|吃|买|开了|拆|拧开|打开|[一了这那]?[瓶罐杯包]|手[边里]|拿了|泡了|点了|灌了|嘬了|尝了|捧着|抱着|啃|翻出|倒了|冲了|开封|在玩|刚玩|刚看|在看|飲ん|飲み|開け|買っ|食べ|やって|見て',part)
                or re.search(r'(?:想|打算|准备|不打算|要不要|想不想|如果|等下|待会|一会儿|明天|打算去|想去).{0,5}(?:开|喝|吃|买|点|尝|拿|看|玩|来一)(?=.{0,12}(?:饮料|咖啡|柠檬|零食|汽水|茶|游戏|动画|一瓶|一罐|一包|一杯))|你.{0,6}(?:瓶|杯|罐|包).{0,8}(?:哪|什么)',part)):continue
        ids=choices(part)
        if ids:return Request(ids)
        if _OTHER.search(part) and re.search('喝|飲ん|拧开|开了|一[杯罐瓶]',part):
            # A named out-of-catalogue drink is not interchangeable with a random bottle.
            return Request(())

def conflict(text,key):
    return bool(_INVENTED.search(text) or _OTHER.search(text.replace('牛奶','奶') if key=='milk' else text) or any(k!=key and re.search(v.tag,text,re.I) for k,v in ITEMS.items()))

def matches(text,key,*,detail=True):
    item=ITEMS[key]
    if known(text)!=key or conflict(text,key):return False
    return not detail or bool(re.search(item.flavor,text,re.I))

def card(key):
    if not isinstance(key,str) or key not in ITEMS:return ''
    return '官方介绍 · '+ITEMS[key].name+'\n'+ITEMS[key].url

def guidance(req,key,voice=False):
    if key not in ITEMS:
        return '这次没有核实到相关介绍，不编品牌、具体风味、链接或亲历。自然说清不确定，别让P自己去搜。'
    item=ITEMS[key]
    topic=item.jp if voice else item.name
    if req.link:
        return ('已经核过官网，系统会附上'+topic+'的链接。只说一句自然的递链接短话，不重复介绍，不写网址、编号，不说是购买链接。')
    if req.follow:
        return ('刚才谈的是'+topic+'，官网特征为'+item.detail+'。跟着对方问的点答一句，'
                '问感受就用自己的语气只说一个感受，别再重复全名和整段风味介绍；问名字就给准确名称。不要加网址、疗效、价格或编造新细节。')
    rule='可以用糖糖日常的第一人称聊，像发给熟人的随口分享。'
    return (rule+'本轮官网刚核对过的素材是 '+topic+'。特征为'+item.detail+'。'
            '用上面给的完整名称和其中一个具体细节，连到自己的好恶，别念广告词，不照抄说明，不凭空加价格、产地、亲测功效或真实购买证明。'
            '感受是角色的主观描写。别编P的喜好。不写网址和编号，别堆问题。'
            '不主动发链接。')
