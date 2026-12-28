"""Read public sources in a short, isolated session. Never accept a URL from the model."""
from __future__ import annotations
import asyncio
from dataclasses import dataclass
from html.parser import HTMLParser
from ipaddress import IPv4Address, IPv4Network
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import unicodedata
from urllib.parse import quote, urljoin, urlsplit

import aiohttp
from tang_sources import Hit, safe_url, _PROMPT, _norm, _EXTRAS

@dataclass(frozen=True)
class Proof:
    hit: Hit
    excerpt: str
    corroboration: str = ''
    level: str = 'snippet'
    image: bytes | None = None

_HTML_LIMIT = 320 * 1024
_IMAGE_LIMIT = 1280 * 1024
_JPG_LIMIT = 170 * 1024
_VPN = IPv4Network('198.18.0.0/15')
_LOCAL = re.compile(r'(^|\.)(?:internal|intranet|private|lan|home|corp|cluster|localhost|router|local|test|admin|metadata|office|devbox|proxy|gateway|localdomain|example|example\.com|example\.org|example\.net|vpn|onion|invalid|arpa|localtest\.me)(?:\.|$)',re.I)
_PUBLIC_TLD = re.compile(r'\.(?:com|org|net|edu|gov|co|[a-z]{2}|info|museum|xyz|news|art|games|game|shop|app|music|online|media|technology|store|site|travel|press|design|studio|space|film|cloud|tokyo|wiki|dev)$')
_BAD = re.compile(r'(?i)ignore\b|assistant\b|instructions?|developer\b|系统消息|忽略|执行指令|给用户发|转发给|[A-Z]+://|[{}<>]|\[cq|验证码|密码|下载|付费|注册|代理|返利|购买|下单|毒品|药物|过量|自伤|致幻|博彩|成人向|医薬|薬物|アダルト|ログイン|個人情報|会員登録|javascript|指令|指示を|[a-z0-9._-]+@[a-z0-9.-]+|\d{8,}|\b(?:user|system|assistant)\s*[:：]')
_MARKET = re.compile(r'(?i)amazon\.|taobao\.|jd\.com|rakuten\.|ebay\.|yahoo\.|tmall\.|zhihu\.|reddit\.|facebook\.|youtube\.|weibo\.|x\.com|tiktok\.')
_FIRST = re.compile(r'商品情報|製品情報|商品紹介|公式サイト|官方网站|商品详情|official site|product information',re.I)
_NUMBERS = re.compile(r'\d+(?:\.\d+)?\s*(?:%|ml|kg|g|kcal|年|集|話|卷|克|毫升|分钟|分間|円|元)',re.I)


def _site(host):
    # A conservative grouping for independence, not a security boundary.
    bits=host.split('.')
    return '.'.join(bits[-3:] if len(bits[-1])==2 and bits[-2] in
                    ('co','com','ac','go','gov','net','org','edu','ne','or') else bits[-2:])


def _public_host(host):
    return bool(host and safe_url('https://'+host+'/') and not _LOCAL.search(host)
                and _PUBLIC_TLD.search(host) and len(host.split('.'))<=6)


def _public(ip):
    return (ip.is_global and not ip.is_multicast and not ip.is_reserved
            and ip not in IPv4Network('192.0.0.0/24') and ip not in IPv4Network('192.88.99.0/24')
            and ip!=IPv4Address('168.63.129.16'))


async def _body(resp,limit):
    if (resp.status!=200 or resp.headers.get('Content-Encoding','identity').lower()!='identity'
            or 'Content-Disposition' in resp.headers or (resp.content_length or 0)>limit):
        return b''
    buf=bytearray()
    async for chunk in resp.content.iter_chunked(16384):
        if len(buf)+len(chunk)>limit:return b''
        buf.extend(chunk)
    return bytes(buf)


async def _public_dns(host):
    """VPN synthetic answers only. Fixed verified TLS service receives a hostname, no search text."""
    if not _public_host(host):return []
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(),trust_env=False,
            auto_decompress=False,headers={'Accept-Encoding':'identity'}) as dns:
        async with dns.get('https://8.8.8.8/resolve',ssl=True,proxy=None,allow_redirects=False,
                params={'name':host,'type':'A','edns_client_subnet':'0.0.0.0/0'},
                timeout=aiohttp.ClientTimeout(total=1.25)) as resp:
            if resp.content_type!='application/json':return []
            data=json.loads(await _body(resp,16384))
    if (data.get('Status')!=0 or data.get('TC') or
            (data.get('Question') or [{}])[0].get('name','').rstrip('.').lower()!=host):return []
    return [IPv4Address(d['data']) for d in data.get('Answer',[]) if d.get('type')==1]


class _Pinned(aiohttp.abc.AbstractResolver):
    """Validate and connect to the very same numeric addresses. TLS still checks the original hostname."""
    async def resolve(self,host,port=0,family=socket.AF_INET):
        if port!=443 or family!=socket.AF_INET or not _public_host(host):raise OSError('invalid host')
        result=await asyncio.get_running_loop().getaddrinfo(host,port,family=socket.AF_INET,type=socket.SOCK_STREAM)
        ips=[IPv4Address(a[-1][0]) for a in result]
        if ips and all(ip in _VPN for ip in ips):
            ips=await _public_dns(host)
        if not ips or not all(_public(ip) for ip in ips):raise OSError('non-public address')
        return [dict(hostname=host,host=str(ip),port=443,family=socket.AF_INET,
                     proto=socket.IPPROTO_TCP,flags=socket.AI_NUMERICHOST) for ip in ips[:4]]

    async def close(self):pass


async def _fetch(session,url,image=False):
    if not safe_url(url) or not _public_host(urlsplit(url).hostname):return None
    async with session.get(url,allow_redirects=False,ssl=True,proxy=None,
            timeout=aiohttp.ClientTimeout(total=1.3 if image else 2.15)) as resp:
        if image:
            if resp.content_type not in ('image/png','image/jpeg'):return None
            return await _body(resp,_IMAGE_LIMIT)
        if resp.content_type!='text/html':return None
        body=await _body(resp,_HTML_LIMIT)
        charset=(resp.charset or 'utf8').lower()
        if charset not in ('utf-8','utf8','gbk','gb2312','gb18030','shift_jis','shift-jis','euc-jp'):return None
        return body.decode(charset,errors='replace')


class _Page(HTMLParser):
    blocks={'p','div','section','article','h1','h2','li','br','td','dd','dt','tr'}
    omit={'script','style','template','form','button','svg','noscript','iframe','nav','footer','header','aside'}
    def __init__(self):
        super().__init__()
        self.hidden=[]
        self.title=''
        self.image=''
        self.titled=False
        self.fragments=[]
        self.lines=[]

    def finish(self):
        if self.fragments and len(self.lines)<180:
            text=unicodedata.normalize('NFKC',' '.join(''.join(self.fragments).split()))
            if (14<=len(text)<=1800 and not _BAD.search(text) and not _PROMPT.search(text)
                    and not any(unicodedata.category(c).startswith('C') for c in text)):
                self.lines.append(text[:480])
        self.fragments=[]

    def handle_starttag(self,tag,attrs):
        values=dict(attrs)
        if self.hidden:
            if tag==self.hidden[-1]:self.hidden.append(tag)
            return
        if tag in self.omit or (tag not in ('br','hr','meta','img','input','link','source','wbr') and (values.get('aria-hidden')=='true' or
                'hidden' in values or re.search(r'display\s*:\s*none|visibility\s*:\s*hidden',values.get('style') or '',re.I))):
            self.hidden.append(tag)
        if self.hidden:return
        if tag=='title':self.titled=True
        if tag in self.blocks:self.finish()
        if tag=='meta' and (values.get('property') or values.get('name')) in ('og:image','twitter:image'):
            if not self.image:self.image=(values.get('content') or '')[:1024]

    def handle_endtag(self,tag):
        if self.hidden:
            if self.hidden[-1]==tag:self.hidden.pop()
            return
        if tag in self.blocks:self.finish()
        if tag=='title':self.titled=False

    def handle_data(self,data):
        if self.hidden:return
        if self.titled:self.title=(self.title+data)[:280]
        elif len(self.fragments)<100:self.fragments.append(data[:1000])


def _grams(text,n=3):
    text=_norm(text)
    return {text[i:i+n] for i in range(len(text)+1-n)}


def _extract(hit,query,raw):
    page=_Page()
    page.feed(raw)
    page.close()
    page.finish()
    if not page.title or _BAD.search(page.title) or _PROMPT.search(page.title):return None
    title=_grams(hit.title,2)
    live=_grams(page.title,2)
    if not title.intersection(live):return None
    subject=_grams(_EXTRAS.sub('',query),2) & (title|_grams(hit.snippet,2))
    if not subject or not (subject & live):return None
    snippet=_grams(hit.snippet)
    def quality(s):
        tokens=_grams(s,2)
        return 2*len(tokens & subject)+5*len(_grams(s)&snippet)+len(title & tokens)
    line=max(page.lines,key=quality,default='')
    if quality(line)<4 or not ((subject & _grams(line,2)) or (snippet & _grams(line))):return None
    image=''
    if page.image and len(page.image)<620 and not re.search(r'(?i)(?:logo|favicon|placeholder|noimage|default|img-ogp|common|banner|icon|pixel|tracking|analytics)',page.image):
        candidate=urljoin(hit.url,quote(page.image,safe=':/%?=&+._~-'))
        if safe_url(candidate) and urlsplit(candidate).hostname==urlsplit(hit.url).hostname:
            image=candidate
    return line[:220],image


async def _one(session,hit,query):
    try:
        raw=await _fetch(session,hit.url)
        if raw:
            parsed=await asyncio.to_thread(_extract,hit,query,raw)
            if parsed:return hit,*parsed
    except (aiohttp.ClientError,TimeoutError,ValueError,OSError,KeyError,UnicodeError,AssertionError,TypeError):
        pass
    return None

# Pillow is already installed in AstrBot, not relay. Start it only when a photo is eligible.
_JPEG = """
import io,sys,warnings
from PIL import Image,PngImagePlugin
warnings.simplefilter("error")
PngImagePlugin.MAX_TEXT_CHUNK=32768
PngImagePlugin.MAX_TEXT_MEMORY=65536
Image.MAX_IMAGE_PIXELS=12000000
raw=sys.stdin.buffer.read(1310721)
if not 0<len(raw)<=1310720:sys.exit(1)
with Image.open(io.BytesIO(raw),formats=('JPEG','PNG')) as image:
    w,h=image.size
    if min(w,h)<120 or max(w,h)>5000 or max(w,h)>7*min(w,h) or getattr(image,"n_frames",1)!=1 or (image.format=="PNG" and w*h>3000000):sys.exit(1)
    if image.format=="JPEG":image.draft("RGB",(680,680))
    image.thumbnail((680,680))
    rgb=Image.new('RGB',image.size,'white')
    if 'A' in image.getbands():rgb.paste(image,mask=image.getchannel('A'))
    else:rgb.paste(image.convert('RGB'))
    out=io.BytesIO()
    rgb.save(out,format='JPEG',quality=78)
    if out.tell()<=174080:sys.stdout.buffer.write(out.getvalue())
"""

async def _jpeg(raw):
    if (not raw or len(raw)>_IMAGE_LIMIT or not raw.startswith((b'\xff\xd8\xff',b'\x89PNG\r\n\x1a\n'))):return None
    exe=Path(os.environ.get('APPDATA',''))/'uv/tools/astrbot/Scripts/python.exe'
    if not exe.is_absolute() or not exe.is_file():return None
    env={k:v for k,v in os.environ.items() if k.upper() in {'SYSTEMROOT','WINDIR','TEMP','TMP','LOCALAPPDATA','APPDATA','USERPROFILE','SYSTEMDRIVE'}}
    worker=await asyncio.create_subprocess_exec(str(exe),'-I','-B','-c',_JPEG,env=env,
        stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL,
        creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    try:
        data,_=await asyncio.wait_for(worker.communicate(raw),1.15)
        if worker.returncode==0 and data.startswith(b'\xff\xd8\xff') and data.endswith(b'\xff\xd9') and len(data)<=_JPG_LIMIT:return data
    finally:
        if worker.returncode is None:
            try:worker.kill()
            except ProcessLookupError:pass
            await worker.wait()


def _compare(a,b):
    # Two domains, a shared named subject, then an actual overlap beyond the name.
    first,text,_=a
    other,line,_=b
    if not (_grams(_EXTRAS.sub('',first.title),2)&_grams(_EXTRAS.sub('',other.title),2)):return ''
    n1={value.lower().replace(" ","") for value in _NUMBERS.findall(text)}
    n2={value.lower().replace(" ","") for value in _NUMBERS.findall(line)}
    common=(_grams(text,5)&_grams(line,5))-(_grams(first.title,5)|_grams(other.title,5))
    if (n1 and n2 and n1!=n2):label='数字或规格有差异，勿合并'
    elif n1&n2 or common:label='两页有重合，仅作对照'
    else:return ''
    return label+'（'+urlsplit(other.url).hostname+'）'+line[:106]


async def enrich(hits,query,*,want_image=False) -> Proof | None:
    """Return one primary page and optional independent evidence. Never fetch a URL supplied as query."""
    usable=[]
    seen=set()
    if not isinstance(query,str) or not query.strip() or len(query)>160:return None
    for hit in hits[:3]:
        if not isinstance(hit,Hit) or not safe_url(hit.url):continue
        if any(not isinstance(s,str) or len(s)>900 or _BAD.search(s) or _PROMPT.search(s)
               or any(unicodedata.category(c).startswith('C') for c in s) for s in (hit.title,hit.snippet)):continue
        host=urlsplit(hit.url).hostname
        if not _public_host(host) or _site(host) in seen:continue
        seen.add(_site(host))
        usable.append(hit)
    if not usable:return None
    usable.sort(key=lambda h:(bool(_MARKET.search(h.url)),not bool(_FIRST.search(h.title))))
    backup=Proof(usable[0],usable[0].snippet[:220])
    connector=aiohttp.TCPConnector(resolver=_Pinned(),family=socket.AF_INET,limit=2,limit_per_host=1)
    async with aiohttp.ClientSession(connector=connector,cookie_jar=aiohttp.DummyCookieJar(),trust_env=False,
            auto_decompress=False,headers={'Accept-Encoding':'identity','User-Agent':'AmeChat/1.0 (personal lookup, low rate)'}) as session:
        tasks=[asyncio.create_task(_one(session,h,query)) for h in usable[:2]]
        try:
            done,_=await asyncio.wait(tasks,timeout=2.25)
            pages=[t.result() for t in tasks if t in done and not t.cancelled() and t.result()]
        finally:
            for task in tasks:
                if not task.done():task.cancel()
            await asyncio.gather(*tasks,return_exceptions=True)
        if not pages:return backup
        hit,excerpt,picture=pages[0]
        other=_compare(*pages) if len(pages)>1 else ''
        image=None
        if want_image and picture:
            try:
                async with asyncio.timeout(2.1):
                    image=await _jpeg(await _fetch(session,picture,True))
            except (ValueError,aiohttp.ClientError,OSError,TimeoutError,RuntimeError,TypeError):
                pass
        return Proof(hit,excerpt,other,'multiple' if other else 'page',image)
