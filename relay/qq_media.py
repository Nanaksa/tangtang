"""OneBot private attachments. No forwarded resources, filesystem reads or media cache."""
import image_views
import time, asyncio, base64, io, re, sqlite3, unicodedata, wave
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

MB = 1024 * 1024
QQ_CDN = {'multimedia.nt.qq.com.cn', 'gchat.qpic.cn',
          'gdynamic.qpic.cn', 'c2cpicdw.qpic.cn', 'gxh.vip.qq.com', 'p.qpic.cn'}

def text_only(path):
    if not Path(path).is_file():return False
    with closing(sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True,timeout=.4)) as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tang_qq_media'").fetchone():
            row=db.execute("SELECT text_only FROM tang_qq_media WHERE id=1").fetchone()
            if row and row[0]:return True
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tang_qq_until'").fetchone():
            row=db.execute('SELECT until FROM tang_qq_until WHERE id=1').fetchone()
            return bool(row and row[0]>time.time())
    return False

def set_text_only(path,enabled,minutes=None):
    with closing(sqlite3.connect(str(path),timeout=2)) as db,db:
        db.execute('CREATE TABLE IF NOT EXISTS tang_qq_media(id INTEGER PRIMARY KEY CHECK(id=1), text_only INTEGER NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS tang_qq_until(id INTEGER PRIMARY KEY CHECK(id=1), until REAL NOT NULL)')
        if minutes is not None:
            if not enabled or type(minutes) is not int or not 1<=minutes<=1440:raise ValueError('invalid duration')
            # Timed settings never override a persistent opt-out.
            db.execute('INSERT OR REPLACE INTO tang_qq_until VALUES(1,?)',(time.time()+minutes*60,))
        else:
            db.execute('DELETE FROM tang_qq_until')
            db.execute('INSERT OR REPLACE INTO tang_qq_media VALUES(1,?)',(int(bool(enabled)),))

def _compact(text):
    return re.sub(r'[\s。、,.!?~…]+','',unicodedata.normalize('NFKC',text))

def temporary_minutes(text):
    # Do not persist a guess about the end of a meeting, or a quoted instruction.
    if re.search(r'[0-9０-９][.．,，][0-9０-９]',text):return None
    value=_compact(text)
    mode=r'(?:(?:先)?(?:只(?:发|用|回)?文字(?:回复)?|(?:别|不要)发语音|文字だけにして|(?:ボイス|音声)を?送らないで))'
    duration=r'(?:半小时|[0-9]{1,4}(?:分钟|小时|分間?|時間))'
    match=re.fullmatch(r'(?:糖糖|あめちゃん|アメちゃん)?(?:接下来|未来|今から)?(?:('+duration+r')(?:内|里)?'+mode+
                       r'|'+mode+'('+duration+r'))',value)
    if not match:return None
    token=match[1] or match[2]
    if token=='半小时':return 30
    minutes=int(re.match(r'[0-9]+',token)[0])*(60 if token.endswith(('小时','時間')) else 1)
    return minutes if 1<=minutes<=1440 else None

def preference(text):
    # Persist only a standalone preference. A reason like "on the train" applies to this turn.
    value=re.sub(r'^(?:ね[えぇー]|喂)?[あア][めメ](?:ちゃん|チャン)','',_compact(text),count=1)
    if re.fullmatch(r'(?:糖糖)?(?:以后|今后|今後は?)?(?:请)?(?:(?:别|不要)再?发语音了?|只(?:发|用|回)?文字(?:回复)?|关闭语音(?:回复)?|(?:ボイス|音声)を?送らないで|文字だけにして)',value):
        return True
    if re.fullmatch(r'(?:糖糖)?(?:现在|以后)?(?:请)?(?:恢复语音(?:回复)?|可以发语音了|开启语音(?:回复)?|(?:ボイス|音声)を?再開して)',value):
        return False
    return None

def choose_voice(text,record,recent):
    value=_compact(text)
    if re.search(r'不方便|听不了|听不清|听不到|没法听|不能听|不想听|(?:别|不要|不用|不想|(?<!能)不能|无法|没法).{0,8}(?:语音|声音)|'
                 r'(?:只|用|回|发|要)文字|文字(?:版|回|就好|就行)|打字|开会|上课|在开车|图书馆|没(?:带|戴|有)?耳机|别吵|别打扰|'
                 r'(?:ボイス|音声).{0,8}(?:やめ|不要|なし|いらない|送らない|控え)|文字(?:で|だけ|にして)|テキストで|'
                 r'(?:聞|聴|き)けない|聞こえない|会議中|授業中|今電車|電車[内中に]|運転中|イヤホン.{0,5}(?:ない|忘れ)|'
                 r'救命|自杀|自残|想死|不想活|伤害自己|助けて|死にたい|自傷',value):
        return False
    if record or re.search(r'(?:来|用|发|回)(?:我|给我)?(?:一?[个条段句])?(?:日语)?语音|想听(?:你|糖糖)的?声音|'
                           r'声[がを]?(?:聞きたい|聞かせて|聴きたい)|(?:ボイス|音声)(?:で|を|送って|ちょうだい)',value):
        return True
    return (recent>=4 and len(value)<=32 and not re.search(r'不|别|没|谁|他说|她说|ない|やめ|って言',value)
            and bool(re.search(r'晚安|早安|想你了|抱抱|哄哄我|おやすみ|おはよう|会いたい',value)))

# Native QQ faces are tiny fixed symbols, not downloadable pictures. Ignore arbitrary labels.
FACES={'0':'惊讶','1':'撇嘴','2':'色','3':'发呆','4':'得意','5':'流泪','6':'害羞','7':'闭嘴','8':'睡',
       '9':'大哭','10':'尴尬','11':'发怒','12':'调皮','13':'呲牙','14':'微笑','15':'难过','16':'酷',
       '18':'抓狂','19':'吐','20':'偷笑','21':'可爱','22':'白眼','23':'傲慢','24':'饥饿','25':'困',
       '26':'惊恐','27':'流汗','28':'憨笑','29':'悠闲','30':'奋斗','31':'咒骂','32':'疑问','33':'嘘',
       '34':'晕','37':'骷髅','38':'敲打','39':'再见','66':'爱心','67':'心碎','74':'太阳','75':'月亮',
       '76':'赞','77':'踩','78':'握手','79':'胜利','96':'冷汗','97':'擦汗','98':'抠鼻','99':'鼓掌',
       '100':'糗大了','101':'坏笑','102':'左哼哼','103':'右哼哼','104':'哈欠','105':'鄙视',
       '106':'委屈','107':'快哭了','108':'阴险','109':'亲亲','110':'吓','111':'可怜','116':'示爱',
       '118':'抱拳','120':'拳头','124':'OK','144':'喝彩','146':'爆筋','147':'棒棒糖','178':'斜眼笑',
       '179':'doge','182':'笑哭','212':'托腮'}

def unpack(item):
    if not item:return ()
    return item[1] if item[0]=='bundle' else (item,)

def attachment(raw):
    # Only top-level segments of the actual inbound event. Never follow quoted media.
    if raw.get('message_type')!='private' or not isinstance(raw.get('message'),list):return None
    parts=[]
    faces=0
    for seg in raw['message']:
        if not isinstance(seg,dict):continue
        kind=seg.get('type')
        data=seg.get('data') or {}
        if kind=='face':
            if faces>=5:continue
            label=FACES.get(str(data.get('id'))) if isinstance(data,dict) else None
            parts.append(('face',label or '具体图案不清楚，别猜'))
            faces+=1
        elif kind in ('image','mface','record'):
            if len(parts)-faces>=3:return ('multiple',{})
            parts.append(('record' if kind=='record' else 'image',data))
    if not parts:return None
    if len(parts)==1:return parts[0]
    return 'bundle',tuple(parts)

def checked_url(value):
    if not isinstance(value,str) or len(value)>8192 or re.search(r'[\x00-\x20\\]',value):
        raise ValueError('invalid URL')
    u=urlsplit(value)
    if u.scheme=='http' and u.netloc.lower()=='gchat.qpic.cn' and u.path.startswith('/gchatpic_new/'):
        u=u._replace(scheme='https')
        value=u.geturl()
    if u.scheme!='https' or u.netloc.lower() not in QQ_CDN or u.fragment:
        raise ValueError('not QQ CDN')
    return value

class Expired(ValueError):
    """A stale URL can be refreshed once by OneBot using the original attachment ID."""

async def download(url,limit):
    import aiohttp
    url=checked_url(url)
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=6),auto_decompress=False) as session:
        async with session.get(url,allow_redirects=False,headers={'Accept-Encoding':'identity'}) as resp:
            if resp.status in (401,403,404,410):raise Expired('expired QQ resource')
            if resp.status!=200 or (resp.content_length or 0)>limit:raise ValueError('QQ resource unavailable')
            buf=bytearray()
            async for chunk in resp.content.iter_chunked(65536):
                if len(buf)+len(chunk)>limit:raise ValueError('oversize resource')
                buf.extend(chunk)
            return bytes(buf)

def jpeg(raw):
    """Single sanitized view for consumers outside the conversational inbox."""
    return image_views.render(raw,'',1)[0][0]

def validate_wav(data):
    if not isinstance(data,str) or not data or len(data)>7*MB:raise ValueError('invalid audio')
    raw=base64.b64decode(data,validate=True)
    if len(raw)>5*MB:raise ValueError('oversize audio')
    with wave.open(io.BytesIO(raw)) as w:
        count=w.getnframes()
        if not 0<count<=w.getframerate()*90 or w.getnchannels()>2:raise ValueError('invalid duration')
        if len(w.readframes(count))!=count*w.getnchannels()*w.getsampwidth():raise ValueError('short audio')
    return data

def ephemeral(data):
    if not isinstance(data,dict):return True
    flag=str(data.get('flash','')).strip().casefold()
    return str(data.get('type','')).strip().casefold()=='flash' or flag not in ('','0','false')

async def read_attachment(bot,self_id,kind,data):
    if kind not in ('record','image') or ephemeral(data):
        raise ValueError('unsupported attachment')
    sound=kind=='record'
    limit=(5 if sound else 10)*MB
    if int(data.get('file_size') or 0)>limit:raise ValueError('oversize')
    file=str(data.get('file') or '')
    url=data.get('url') or (file if file.startswith('https:') else '')
    if url:url=checked_url(url)
    # SnowLuma uses an opaque fileId / hash or the voice fileName for cache lookup.
    can_lookup=bool(re.fullmatch(r'[A-Za-z0-9_+=.-]{1,1024}',file) and '..' not in file and file!='.')
    async def lookup():
        extra={'out_format':'wav'} if sound else {}
        meta=await asyncio.wait_for(bot.call_action(action='get_'+kind,self_id=int(self_id),file=file,**extra),7)
        if not isinstance(meta,dict) or int(meta.get('file_size') or 0)>limit:raise ValueError('bad resource')
        return meta
    refresh=not sound and url and can_lookup
    if can_lookup and (sound or not url):
        try:
            meta=await lookup()
        except Exception:
            if not url:raise
        else:
            if sound and meta.get('base64'):return validate_wav(meta['base64'])
            url=checked_url(meta.get('url') or url)
    if not url:raise ValueError('no trusted media URL')
    try:
        raw=await download(url,limit)
    except Expired:
        if not refresh:raise
        updated=checked_url((await lookup()).get('url'))
        if updated==url:raise
        raw=await download(updated,limit)
    if sound:
        if not (raw.startswith((b'RIFF',b'fLaC',b'OggS',b'ID3')) or
                (len(raw)>1 and raw[0]==255 and raw[1]&224==224)):
            raise ValueError('requires OneBot transcoding')
        return base64.b64encode(raw).decode('ascii')
    # The inbox renders after all captions and voice segments have arrived.
    # These bytes stay internal. Only validated, re-encoded views reach the relay.
    return raw
