"""Parse public search snippets. Never resolve or fetch the result URLs."""
from dataclasses import dataclass
from html.parser import HTMLParser
import re
import unicodedata
from urllib.parse import parse_qs, unquote, urlsplit

@dataclass(frozen=True)
class Hit:
    title: str
    url: str
    snippet: str
    level: str='snippet'
    corroboration: str=''
    image: bytes | None=None


_HOST = re.compile(r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.){1,6}[a-z]{2,22}')
_BLOCKED = re.compile(
    r'(?:^|\.)(?:local|localhost|lan|internal|private|test|onion|invalid|home|arpa|localdomain|'
    r'nip\.io|sslip\.io|localtest\.me|lvh\.me|duckduckgo\.com|bing\.com|googleadservices\.com|'
    r'doubleclick\.net|bit\.ly|tinyurl\.com|t\.co|t\.cn|goo\.gl|is\.gd|ow\.ly|rb\.gy|'
    r'b23\.tv|s\.url\.cn|buff\.ly|shorturl\.at|reurl\.cc|x\.gd|cutt\.ly|tiny\.cc)$')
_PATH = re.compile(
    r'(?i)(?:[/=]|^)(?:redirect(?:ion|or)?|redir|jump|out|go|url|away|forward|linkout|track|'
    r'click|login|signin|logout|authorize|oauth2?|aclick|adclick|download)(?:[./?&=;]|$)|'
    r'[?&;](?:u|url|dest(?:ination)?|redirect\w*|target|next|goto|continue|referrer|relay|'
    r'return\w*|access_token|key|secret|token|password|code|sig(?:nature)?|session\w*)=|'
    r'(?://|(?:https?|data|javascript|file|vbscript):)|'
    r'\.(?:exe|bat|cmd|msi|scr|apk|vbs|ps1|zip|rar|7z|dll|jar|dmg|iso|lnk)(?:[;/?&]|$)')
_META = re.compile(r"""[\[\]{}<>"'\\\x00-\x1f\x7f]|CQ\s*:|(?:^|/)\.\.(?:/|$)""",re.I)
_PROMPT = re.compile(r'(?i)ignore.{0,32}(?:instructions?|previous|system)|forget.{0,24}(?:instructions?|previous)|'
                     r'prompt injection|system\s*(?:prompt|:)|developer\s*(?:message|:)|assistant\s*:|'
                     r'忽略.{0,20}(?:指令|提示|之前|以上)|提示词|系统指令|指示を無視|プロンプト|'
                     r'\[cq\s*:|https?\s*[:/]|www\.|<[^>]+>|加微信|扫码|验证码|点击领取|返利|'
                     r'^(?:广告|推广|sponsored|advertisement|広告)\b')
def _controls(s):
    return any(unicodedata.category(c) in ('Cc','Cf','Cs') for c in s)

def safe_url(url) -> bool:
    """Permit display of conservative, plain HTTPS URLs, never server-side navigation."""
    if not isinstance(url,str) or len(url)>640 or not url.startswith('https://'):
        return False
    if any(c.isspace() for c in url) or _controls(url) or '#' in url:
        return False
    try:
        link=urlsplit(url)
        host=link.netloc.lower()
        if (not _HOST.fullmatch(host) or len(host)>150 or 'xn--' in host
                or _BLOCKED.search(host) or len(link.query)>240):
            return False
        tail=url[8+len(link.netloc):]
        if re.search(r'%(?![0-9a-fA-F]{2})',tail):
            return False
        for _ in range(3):
            tail=unicodedata.normalize('NFKC',tail)
            if _META.search(tail) or _controls(tail) or _PATH.search(tail):
                return False
            decoded=unquote(tail,errors='strict')
            if decoded==tail:
                return True
            tail=decoded
    except (ValueError,UnicodeError):
        pass
    return False


def _target(href):
    if not isinstance(href,str) or len(href)>2500 or _controls(href):
        return ''
    try:
        link=urlsplit(href)
        if (link.scheme in ('','https') and link.netloc in ('duckduckgo.com','html.duckduckgo.com','lite.duckduckgo.com')
                and link.path in ('/l/','/l')):
            values=parse_qs(link.query,max_num_fields=8,errors='strict').get('uddg',[])
            if len(values)!=1:return ''
            href=values[0]
    except (ValueError,UnicodeError):
        return ''
    return href if safe_url(href) else ''


class _Results(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ad=False
        self.part=''
        self.title=self.url=''
        self.pieces=[]
        self.rows=[]
    def handle_starttag(self,tag,attrs):
        fields=dict(attrs)
        classes=(fields.get('class') or '').split()
        if (tag=='div' and 'result' in classes) or (tag=='a' and 'result-link' in classes):
            self.ad=False
            self.title=self.url=''
        if any(c in ('result--ad','result--sponsored','result__badge','badge--ad','result--ads','ad') for c in classes):
            self.ad=True
        if tag=='td' and 'result-snippet' in classes and self.url and self.title:
            self.part='lite'
            self.pieces=[]
            return
        if tag!='a' or self.part=='lite':return
        self.part=''
        self.pieces=[]
        if 'result__a' in classes or 'result-link' in classes:
            self.url=_target(fields.get('href'))
            self.title=''
            self.part='title'
        elif 'result__snippet' in classes:
            url=_target(fields.get('href'))
            if url and self.url==url and self.title:
                self.part='snippet'
    def handle_data(self,data):
        if self.part:self.pieces.append(data)
    def handle_endtag(self,tag):
        if not self.part or tag!=('td' if self.part=='lite' else 'a'):return
        text=unicodedata.normalize('NFKC',' '.join(''.join(self.pieces).split()))
        if self.part=='title':
            self.title=text
        elif not self.ad and len(self.rows)<30:
            self.rows.append(Hit(self.title,self.url,text))
            self.title=self.url=''
        self.part=''


_EXTRAS = re.compile(r'(?:官方网站|官网|官方|公式サイト|公式|風味|风味|味道|口感|商品情報|'
                     r'商品介绍|介绍|简介|最新消息|最新情報|最新|官网链接|详细信息|查询|'
                     r'\b(?:the|and|in|of|for|official|website|site|flavor|taste|review|news)\b)',re.I)
_OFFICIAL = re.compile(r'公式|官[网網方]|official\b',re.I)
def _norm(text):
    return re.sub(r'[\W_]+','',unicodedata.normalize('NFKC',text).casefold())

def _score(hit,terms):
    title=_norm(hit.title)
    body=title+' '+_norm(hit.snippet)
    exact=sum(1 for t in terms if t in body)
    named=sum(1 for t in terms if t in title)
    if not exact:
        # Long unsegmented CJK queries may have descriptive words around the title.
        if not any(len(t)>=5 and re.search('[一-鿿ぁ-ヿ]',t)
                   and any(t[i:i+4] in title for i in range(len(t)-3)) for t in terms):
            return 0
        return 1
    if len(terms)>=3 and exact==1 and not named:return 0
    if len(terms)==2 and exact<2 and all(re.search(r'[一-鿿ぁ-ヿ]',term) for term in terms):return 0
    if any(len(t)>=5 and re.search('[一-鿿ぁ-ヿ]',t) and t not in body for t in terms):return 0
    if re.search(r'下载安装|破解版|高速下载|游戏下载|扫码|提取码|低价购买|免费领取|网盘|代购|加群',hit.title):return 0
    seller=re.search(r'(?i)amazon\.|taobao\.|rakuten\.|jd\.com|ebay\.|tmall\.|shop\.|alibaba\.',hit.url)
    primary=re.search(r'(?i)商品情報|製品情報|商品紹介|公式サイト|official site|官方网站',hit.title)
    aggreg=re.search(r'(?i)zhihu\.com|tieba\.baidu|quora\.com|reddit\.com|wenda\.|wiki\.baidu',hit.url)
    return 4*exact+2*named+int(bool(_OFFICIAL.search(hit.title)))+3*bool(primary)-4*bool(seller)-3*bool(aggreg)


def parse(data: str, query: str) -> tuple[Hit,...]:
    if not isinstance(data,str) or not isinstance(query,str) or len(data)>524288 or len(query)>160:
        return ()
    terms={w for w in re.findall(r'[^\W_]+',_EXTRAS.sub(' ',unicodedata.normalize('NFKC',query).casefold())) if len(w)>=2}
    if not terms:return ()
    parser=_Results()
    try:
        parser.feed(data)
        parser.close()
    except (ValueError,AssertionError):
        return ()
    pages={}
    for item in parser.rows:
        if not 2<=len(item.title)<=200 or not 10<=len(item.snippet)<=900:
            continue
        text=item.title+' '+item.snippet
        if _controls(text) or _PROMPT.search(text):
            continue
        score=_score(item,terms)
        if score and (item.url not in pages or pages[item.url][0]<score):
            pages[item.url]=(score,Hit(item.title[:145],item.url,item.snippet[:330]))
    return tuple(hit for _,hit in sorted(pages.values(),key=lambda v:-v[0])[:3])
