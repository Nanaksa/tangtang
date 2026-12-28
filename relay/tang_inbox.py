"""One private user. Durable receipt IDs, transient text and cancellable reply drafts."""
import asyncio, contextlib, json, re, time, random, hashlib, sqlite3
from pathlib import Path
from datetime import datetime
import aiohttp
from memory import DiaryMemory, private_turn
import outreach
from notice_gate import NoticeGate
import qq_media as qq
import picture_context as pictures
import photo_story
import picture_verify
import ame_stickers
# AstrBot only adds the relay directory to sys.path at plugin import time.
import chat_metrics
import intent_gate
import tang_health
from tang_trio import DRAFT_TIMEOUT
import tang_quiz
import tang_life
import tang_discovery
from tang_photo import web_segment
from continuity import voice_options

from qq_chat_peer import BOT, USER
OUTAGE='这边的对话服务暂时连不上。恢复后我再接话。'
MAX_DRAFT_CHARS=16000
MAX_PACKET_CHARS=1800
TOO_LONG='这次发来的内容太长了，分几次发给我吧'

class ReactionText(str):
    """A per-draft decision, including an explicit decision to send no sticker."""
    sticker = ''
    sticker_only = False

class ReferenceText(ReactionText):
    """A single text-only draft. Verified cards never enter memory or speech."""
    def __new__(cls, text, names, *, page_id=None, mode=None, life_id=None, web_ref=None, photo=None):
        obj = super().__new__(cls, text)
        obj.photo = photo
        obj.card = tang_quiz.card(page_id,mode)
        obj.title_only = bool(obj.card and text==tang_quiz.PAGES[page_id].title)
        if not obj.card:obj.card=tang_life.card(life_id)
        # Keep the verified address itself, without a search-result footer.
        if not obj.card and tang_discovery.card(web_ref):obj.card=web_ref
        obj.labels = tuple(n for n in names[:2] if isinstance(n,str) and
                           re.fullmatch(r'[a-zA-Z0-9一-鿿ぁ-ヿー· -]{2,65}',n)) if isinstance(names,list) else ()
        return obj

class RelayDenied(Exception):
    """No fallback send is allowed without a valid local gateway."""

def parse(chain):
    lines=[]
    quote=''
    media=False
    for part in chain:
        name=type(part).__name__
        if name=='Plain':
            lines.append(part.text)
        elif name=='Reply':
            author={BOT:'糖糖',USER:'阿P'}.get(str(part.sender_id))
            body=' '.join(str(c.text) for c in (part.chain or []) if type(c).__name__=='Plain')
            body=' '.join((body or part.message_str or part.text or '').split())[:260]
            if author and body:
                quote=f'引用{author}的原话「{body}」'
            else:
                quote='有一条引用，原文不可用，不要猜测。'
        elif name=='At' and str(part.qq)==BOT:continue
        else:media=True
    return ''.join(lines).strip(),quote,media

def connection(event):
    # aiocqhttp maps each bot to the actual reverse WebSocket. A short reconnect
    # can happen between monitor samples; never transfer an old reply across it.
    clients=getattr(event.bot,'_wsr_api_clients',None)
    if isinstance(clients,dict):return clients.get(BOT) or clients.get('*')
    return event.bot

def transport_parts(text,limit=MAX_PACKET_CHARS):
    """The QQ transport bound applies even when natural message splitting is off."""
    if limit<1:raise ValueError('no room in QQ packet')
    packets=[]
    while len(text)>limit:
        cut=max(text.rfind(ch,limit//2,limit) for ch in '。！？；，、 \n')+1
        cut=cut or limit
        packets.append(text[:cut])
        text=text[cut:]
    if text:packets.append(text)
    return packets

_INLINE = re.compile(r'(?i)(?:https?://|www\.)[^\s。！？；，、…「」『』“”【】《》<>]+|`[^`\n]+`')
_PAIRS = dict(('“”','‘’','「」','『』','（）','()','《》','【】','[]','""'))
_PAUSE = re.compile(r'(?:嗯|唔|呃|那个|えっと|あの)?[…~]+')
_SOURCE_ASK = re.compile(
    r'(?:(?:给|附|看|发|标|写|列|带|放|想要|需要|提供|请问|注明|说明|告诉我|查到的).{0,6}|(?:^|[，,。！？!?\s]))'
    r'(?:出处|(?:信息|消息|数据|资料|新闻)?来源|参考资料|参考文献|引用的资料|情報源|出典)')
_SOURCE_NO = re.compile(r'不用|无需|不必|不要|(?<!分)别|不想|不需要|省略|去掉|要らない|いらない')


def _sentences(line,pattern):
    # Keep the offsets of the configured separators, masking URLs and inline code.
    masked = _INLINE.sub(lambda m:'x'*len(m[0]),line)
    cuts = {m.end() for m in re.finditer(pattern,masked)}
    cuts.update(m.end() for m in re.finditer(r'[!?]+|(?<!\.)\.(?=\s|$)',masked))
    stack=[]
    start=0
    for i,ch in enumerate(masked,1):
        if stack and ch==stack[-1]:
            stack.pop()
        elif ch in _PAIRS:
            stack.append(_PAIRS[ch])
        if stack or (i not in cuts and ch not in '；;，,'):
            continue
        if i not in cuts:
            # Break only extended clauses, never decimals or a small afterthought.
            if (i-start < (30 if ch in '；;' else 48) or len(line)-i<12
                    or (ch==',' and i>1 and line[i-2].isdigit() and line[i].isdigit())):
                continue
        if i<len(line) and masked[i] in '。！？!?~…，、；)]”’」』）】》':
            continue
        part=line[start:i].strip()
        if not part or _PAUSE.fullmatch(part) or re.fullmatch(r'[。!?！？；…~]+',part):
            continue
        yield part
        start=i
    tail=line[start:].strip()
    if tail:yield tail


def split(text,settings,*,limit=MAX_PACKET_CHARS):
    if not settings.get('enable',False) or len(text)>int(settings.get('words_count_threshold',100000)):
        return transport_parts(text,limit)
    pattern=settings.get('regex',r'[^\n。？！~…]+[。？！~…]*')
    pieces=[]
    for line in text.splitlines():
        sentences=list(_sentences(line,pattern))
        # Keep deliberate line breaks. Bound notification count for a single
        # pathological paragraph, without losing words or inner punctuation.
        size=max(1,(len(sentences)+11)//12)
        for i in range(0,len(sentences),size):
            piece=''.join(sentences[i:i+size])
            if pieces and (any(pieces[-1].count(a)>pieces[-1].count(b) for a,b in _PAIRS.items())
                    or piece.startswith(('”','’','」','』','）',')','》','】',']')) or _PAUSE.fullmatch(pieces[-1])):
                pieces[-1]+=piece
            else:
                pieces.append(piece)
    rule=settings.get('content_cleanup_rule','')
    parts=[(re.sub(rule,'',x).strip() or x) if rule else x for x in pieces]
    return [packet for part in (parts or [text]) for packet in transport_parts(part,limit)]


def _reference_parts(reply,user,settings):
    # Ordinary lookups are regular conversation. Names remain available to an
    # explicit source request, and are never appended to every lookup.
    tail=''
    if reply.card and not reply.title_only:
        tail='\n'+reply.card
    elif reply.labels and not reply.card and _SOURCE_ASK.search(user) and not _SOURCE_NO.search(user):
        tail='\n'+'、'.join(reply.labels)
    limit=MAX_PACKET_CHARS-len(tail)
    # A short hand-off and its verified link or image are one transaction.
    if reply.title_only or ((reply.card or reply.photo) and len(reply)<=36):
        return transport_parts(str(reply),limit),tail
    return split(str(reply).strip(),settings,limit=limit),tail


def next_pause(bounds,part,user):
    """Pace the next bubble inside the existing interval, never delay the first."""
    low,high=sorted(bounds)
    if low==high:return max(0,low)
    if re.search('急|快点|救命|出事|来不及|助けて|急いで',user):return max(0,low)
    weight=min(1.,len(part.strip())/25)
    if part.lstrip().startswith(('…','其实','算了','やっぱり','本当は')):weight=max(.85,weight)
    return max(0,low+(high-low)*(.8*weight+.2*random.random()))

def merge_delay(batch,base):
    """Bounded debounce. A new event still cancels a draft after this timer."""
    text,quote,media=batch[-1]
    line=text.strip()
    if base<=0 or len(line)>90:return 0.
    if re.search('救命|自杀|自残|想死|不想活|伤害自己|死にたい|自傷|助けて|别闹了|别阴阳',line):return 0.
    if qq.preference(line) is not None or qq.temporary_minutes(line):return 0.
    if re.search(r'(?:我跟你说|我和你说|我想说|跟你讲|听我说|刚才我|然后|结果|但是|因为|就是说|其实|'
                 r'あのね|聞いて|だけど|だから|それで|けど|[，、,:：+…])$',line):
        return min(1.20,base*2.1)
    if re.search(r'[?？!！。]$|(?:在吗|在干嘛|干嘛呢|怎么了|おやすみ|おはよう|ありがとう|晚安|早安|谢谢|回来了|いるの)$',line):
        return min(.16,base*.25)
    if media:return min(.52,base*.9)
    if quote or len(line)>24:return min(.26,base*.4)
    if len(batch)>1 and len(line)<8:return min(.75,base*1.25)
    return min(.55,base*.7)

def ms(start):
    return max(0,round(1000*(time.monotonic()-start)))

async def metric(kind,outcome,**fields):
    try:
        await asyncio.to_thread(chat_metrics.record,kind,outcome,**fields)
    except Exception:
        # Telemetry must never change the outcome of a delivery.
        pass

def photo_id(data):
    """No URLs, media or message text persist in the short quote index."""
    if qq.ephemeral(data):return
    url=data.get('url')
    try:url=qq.checked_url(url)
    except (TypeError,ValueError):return
    return hashlib.sha256(url.encode()).digest()

def resolve_quote(raw,chain,index,started):
    # A reply cannot supply a new URL. Only re-read an identical QQ CDN URL
    # recently received as the one top-level picture from this private connection.
    replies=[s for s in raw.get('message') or () if isinstance(s,dict) and s.get('type')=='reply']
    quoted=[x for x in chain if type(x).__name__=='Reply']
    if len(replies)!=1 or len(quoted)!=1 or str(quoted[0].sender_id)!=USER:return
    data=replies[0].get('data')
    if not isinstance(data,dict):return
    key=str(data.get('id'))
    if key not in index or str(getattr(quoted[0],'id',key))!=key:return
    sent,digest=index[key]
    if not 0<=started-sent<=900:return
    images=[x for x in quoted[0].chain or [] if type(x).__name__=='Image']
    if len(images)!=1:return
    pic={'url':getattr(images[0],'url',None)}
    if digest and photo_id(pic)==digest:return ('image',pic)

class _Receipt(dict):
    """One loopback POST. The last byte commits the still-current draft."""
    def __init__(self,text):
        super().__init__(text=text,quote='',ame_web_images=True)
        self.ready=asyncio.Event()
        self.stickers=False
        self.job=None

    async def chunks(self):
        # A JSON line, then one whitespace byte. Even an older relay reading
        # this as plain JSON will wait for the complete request body.
        yield json.dumps(self,ensure_ascii=False,separators=(',',':')).encode('utf-8')+b'\n'
        await self.ready.wait()
        yield b'\t' if self.stickers else b' '

    async def finish(self,payload):
        self.stickers=payload.get('ame_stickers') is True
        self.ready.set()
        return await self.job

    async def close(self):
        if not self.job.done():self.job.cancel()
        await asyncio.gather(self.job,return_exceptions=True)


class Inbox:
    def __init__(self,db,cfg,settings,logger,delay=.56,ttl=DRAFT_TIMEOUT+2):
        self.db=Path(db)
        self.cfg=cfg
        self.log=logger
        self.style=settings.get('segmented_reply',{})
        self.pause=tuple(map(float,self.style.get('interval','0.35,0.65').split(',')))
        self.memory=DiaryMemory(cfg['memory_dir'],logger)
        self.pending=[]
        self.prepared={}
        self.recent_photos={}
        self.album=pictures.Album()
        self.photo_optout=None
        self.album_receipt=None
        self.next_album=None
        self.photo_candidates={}
        self.continuity=0
        self.online_gen=None
        self.pending_channel=None
        self.last_channel=None
        self.job=None
        self.delay,self.ttl=delay,ttl
        self.serial=asyncio.Lock()
        self.last_at=0
        self.gen=0
        self.closed=False
        self.text_turns=0
        self.last_voice=None
        self.notices=NoticeGate("chat",self.db)

    def use_voice(self,text,record=False):
        if self.cfg.get("voice_enabled") is not True:return False
        # Explicit requests still respect every opt-out. A received voice
        # message can be answered in text, even several times in a row.
        if ame_stickers.REQUEST.search(text):
            # Keep an explicit voice request, suppress only incidental voice.
            return qq.choose_voice(text,False,0)
        minimum=max(0,int(self.cfg.get('reply_voice_min_text_rounds',0)))
        cooldown=max(0,float(self.cfg.get('reply_voice_cooldown_minutes',10)))*60
        cooling=self.last_voice is not None and time.monotonic()-self.last_voice<cooldown
        ready=self.text_turns>=minimum and not cooling
        return qq.choose_voice(text,record and (not minimum or ready),self.text_turns if ready else 0)

    async def post(self,route,payload):
        try:key=Path(self.cfg['relay_api_key_file']).read_text('utf-8-sig').strip()
        except (OSError,KeyError,ValueError):raise RelayDenied() from None
        if not key:raise RelayDenied()
        limit={'draft':self.ttl,'render-note':80,'transcribe':24}[route]
        headers={'Authorization':'Bearer '+key}
        if route=='draft' and isinstance(payload,_Receipt):
            headers.update({'X-Tang-Receipt':'1','Content-Type':'application/json'})
            body={'data':payload.chunks()}
        else:body={'json':payload}
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=limit)) as session:
            async with session.post('http://127.0.0.1:6198/tang/'+route,
                    headers=headers,allow_redirects=False,**body) as resp:
                if resp.status==503:raise RuntimeError('relay unavailable')
                if resp.status!=200:raise RelayDenied()
                return await resp.json()

    async def receipt_current(self,gen):
        # A worker can commit the next generation before the loop observes
        # its result. Don't discard the older part of a still-mergeable turn.
        # Join the FIFO even when locked() is false. A waiter may already
        # have been woken but not yet have re-acquired the registration lock.
        async with self.serial:
            return not self.closed and self.gen==gen

    async def draft(self,text,quote,*,delivery=None,allow_photo=True,receipt=None,**extra):
        gen=self.gen
        public_text=not quote and not private_turn(text) and not extra.get('image')
        want_photo=(allow_photo and public_text and not extra.get('voice_mode')
                    and not self.muted() and not outreach.call_active(self.db))
        payload=dict(text=text,quote=quote,**extra)
        if want_photo:
            payload['ame_web_images']=True
            if ame_stickers.eligible(text) and ame_stickers.available(
                    self.db,requested=bool(ame_stickers.REQUEST.search(text))):
                payload['ame_stickers']=True
        if want_photo:
            if receipt is None and 90<len(text)<180 and self.pending and not intent_gate.may_continue(text):
                payload['ame_inbox_text']=True
            # A brief, unfinished opening may now skip the model's H/L check.
            # Spend the first part of its existing merge window in the inbox,
            # where the next event is visible even while SQLite validates its ID.
            if 90 < len(text) < 180 and self.delay > 0:
                if (intent_gate.may_continue(text) and not intent_gate.phrase_request(text)
                        and tang_health.classify(text) is None):
                    # Only a registered batch has an actual arrival time and
                    # can share the 250 ms merge window with the relay. Keep
                    # unregistered drafts and short custom delays independent.
                    registered=bool(self.pending and self.delay>=.22 and self.gen==gen)
                    remaining = min(.22 if registered else .10, self.delay) - (time.monotonic() - self.last_at)
                    if remaining > 0:
                        await asyncio.sleep(remaining)
                    if registered:
                        # Let already scheduled arrivals join before checking
                        # receipt_current. Do not cancel on an unverified ID.
                        await asyncio.sleep(0)
                        payload['ame_receipt_window']=True
            # Never preempt on an unverified duplicate. A genuine new event
            # cancels this job under serial. A rejected event simply releases it.
            if not await self.receipt_current(gen):
                return ''
        if (receipt is not None and want_photo and not extra and text==receipt['text']
                and not quote and not self.muted() and not outreach.call_active(self.db)):
            result=await receipt.finish(payload)
        else:
            if receipt is not None:
                await receipt.close()
                if not await self.receipt_current(gen):return ''
                if self.muted() or outreach.call_active(self.db):
                    payload.pop('ame_web_images',None)
                    payload.pop('ame_stickers',None)
            result=await self.post('draft',payload)
        reply=result.get('reply')
        if (gen==self.gen and not self.closed and result.get('online') is True
                and isinstance(reply,str) and reply.strip() not in ('','LITE_SKIP')):
            self.online_gen=gen
            self.notices.recovered()
        if result.get('text_only') is True and isinstance(reply,str) and not extra.get('image'):
            if public_text and result.get('online') is True:
                reply=ReferenceText(reply,result.get('sources'),page_id=result.get('quiz_id'),
                    mode=result.get('quiz_mode'),life_id=result.get('life_id'),web_ref=result.get('web_ref'),
                    photo=web_segment(result) if want_photo else None)
            else:return ReferenceText(reply,None)
        else:
            if delivery is not None:delivery.update(voice_options(result.get('tone')))
            if not isinstance(reply,str):return result['reply']
            # Preserve legacy plain-text replies when the relay predates selection.
            if payload.get('ame_stickers') and 'sticker' not in result:return reply
            reply=ReactionText(reply)
        if (payload.get('ame_stickers') and result.get('online') is True and 'sticker' in result and not private_turn(reply)
                and not any(result.get(k) for k in ('web_jpeg','quiz_id','quiz_mode','web_ref','life_id','sources'))):
            tag=result.get('sticker')
            # The relay already handles explicit requests. An empty decision
            # can be a safety veto and must never be filled in a second time.
            if isinstance(tag,str) and tag in ame_stickers.DIGESTS:
                reply.sticker,reply.sticker_only=ame_stickers.proposal(
                    text,reply,tag,result.get('sticker_only') is True)
        return reply

    def muted(self):
        return bool(outreach.quiet_until(self.db) or qq.text_only(self.db))

    def valid(self,gen,started,ttl=None):
        return (not self.closed and gen==self.gen and time.monotonic()-started < (ttl or self.ttl)
                and outreach.current(self.db,gen))

    def forget_photos(self):
        self.recent_photos.clear()
        self.photo_candidates.clear()
        self.album.clear()
        self.next_album=None

    def clear_pending(self):
        self.next_album=None
        self.pending.clear()
        self.prepared.clear()
        self.photo_candidates.clear()

    def close(self):
        self.forget_photos()
        self.closed=True
        self.pending_channel=self.last_channel=None
        self.clear_pending()
        if self.job and not self.job.done():self.job.cancel()

    async def handle(self,event):
        if (event.get_platform_name()!='aiocqhttp' or event.get_platform_id()!='qq'
                or not event.is_private_chat() or str(event.get_self_id())!=BOT
                or str(event.get_sender_id())!=USER):
            return
        try:
            await self.receive(event)
        except Exception as exc:
            event.stop_event()
            self.log.warning('tang inbox stopped safely (%s)',type(exc).__name__)

    async def receive(self,event):
        stats={}
        try:
            await self._receive(event,stats)
        except asyncio.CancelledError:
            stats.setdefault('outcome','cancelled')
            raise
        finally:
            if 'start' in stats:
                start=stats.pop('start')
                stats.setdefault('total_ms',ms(start))
                await metric(stats.pop('kind'),stats.pop('outcome','failed'),**stats)

    async def _receive(self,event,stats):
        raw=event.message_obj.raw_message
        if not hasattr(raw,'get') or raw.get('post_type')!='message':return
        if raw.get('message_type','private')!='private' or raw.get('group_id'):return
        if str(raw.get('self_id'))!=BOT or str(raw.get('user_id'))!=USER:return
        chain=list(event.get_messages())
        text,quote,media=parse(chain)
        item=qq.attachment(raw)
        if not (text or quote or media or item):return
        mid=raw.get('message_id')
        channel=connection(event)
        now=time.time()
        started=time.monotonic()
        stamp=int(raw.get('time') or 0)
        if stamp>now+60:stamp=0
        if mid in (None,0,'','0'):
            # Missing IDs only: scope the fingerprint to this timestamp, never dedup real IDs by text.
            seed=str(stamp or int(now//3))+json.dumps(raw.get('message',text),sort_keys=True,default=str)
            mid='no-id-'+hashlib.sha256(seed.encode()).hexdigest()
        key=f'{BOT}/{USER}/{mid}'
        async with self.serial:
            # A disconnected event must not consume its durable ID. QQ can
            # then redeliver it once the reverse socket is available again.
            if self.closed or channel is None or connection(event) is not channel:
                event.stop_event()
                return
            # A new picture question can arrive while QQ confirms the previous send.
            # Only such a question waits, and a deletion or safety request never does.
            if (self.album_receipt and not quote and not private_turn(text)
                    and not pictures.FORGET.search(text)
                    and not re.search('救命|自杀|自残|想死|伤害自己|助けて|死にたい|自傷',text)
                    and ((not item and pictures.reference(text,3) is not None) or
                         (item and item[0]=='image' and pictures.compare_request(text)))):
                try:await asyncio.wait_for(self.album_receipt.wait(),1.5)
                except asyncio.TimeoutError:self.album.clear()
                if self.closed or connection(event) is not channel:
                    event.stop_event()
                    return
            gen=await asyncio.to_thread(outreach.received,self.db,key,stamp,now)
            if gen is None or self.closed or connection(event) is not channel:
                event.stop_event()
                return
            # A later, accepted event supersedes the current draft and its remaining segments.
            if self.job and not self.job.done():self.job.cancel()
            # Do not fold an unfinished batch into a message on a new socket,
            # even if the disconnect was shorter than one monitor sample.
            socket=channel if isinstance(getattr(event.bot,'_wsr_api_clients',None),dict) else None
            if gen!=self.gen+1 or self.pending_channel is not socket:
                self.clear_pending()
                self.forget_photos()
                self.continuity+=1
            elif started-self.last_at>self.ttl:self.clear_pending()
            self.recent_photos={k:v for k,v in self.recent_photos.items() if started-v[0]<=900}
            continuity=self.continuity
            self.pending_channel=socket
            self.last_channel=channel
            self.gen=gen
            if started-self.last_at>900:self.text_turns=0
            self.last_at=started
            erase=bool(pictures.FORGET.search(text))
            if erase:
                if re.search(r'忘掉|忘记|别再提|别再问|不要再提|不要再问|别追问|忘れて',text):
                    try:
                        await asyncio.to_thread(photo_story.forget,self.memory.base_dir,now)
                        self.photo_optout=gen
                    except (OSError,sqlite3.Error):
                        self.log.warning('picture history opt-out unavailable')
                self.clear_pending()
                self.forget_photos()
                item=None
                quote=''
                media=False
            # Resolve only explicit replies to a previously accepted private photo.
            if (socket is not None and item and item[0]=='image' and raw.get('message_id') not in (None,0,'0','')
                    and not private_turn(text) and not any(private_turn(t) for t,_,_ in self.pending)):
                digest=photo_id(item[1])
                if digest:
                    self.photo_candidates[id(item[1])]=(str(mid),started,digest)
            elif socket is not None and quote and not item and text and not text.startswith('/') and not media:
                item=resolve_quote(raw,chain,self.recent_photos,started)
                if item:
                    if '原文不可用' in quote:quote=''
                    quote='引用阿P刚才发来的图片。'+quote
            self.next_album=None
            if private_turn(text):self.forget_photos()
            if not item and (media or text.startswith('/') or not text):
                self.clear_pending()
                self.forget_photos()
                self.continuity+=1
                # Keep commands and other unsupported components in AstrBot.
                original=event.send
                async def guarded(*args,**kwargs):
                    if self.valid(gen,started) and connection(event) is channel:return await original(*args,**kwargs)
                event.send=guarded
                return
            event.stop_event()
            sticker_setting=ame_stickers.command(text) if not item and not quote else None
            if sticker_setting is not None:
                self.clear_pending()
                try:await asyncio.to_thread(ame_stickers.change,self.db,sticker_setting)
                except sqlite3.Error:
                    self.log.warning('sticker preference not saved')
            pref=qq.preference(text)
            minutes=qq.temporary_minutes(text)
            if pref is not None or minutes:
                qq.set_text_only(self.db,True if minutes else pref,minutes)
                if not item:self.clear_pending()
            self.pending.append((text,quote,item))
            batch=list(self.pending)
            # Long Hydrogen replies may use more time. New arrivals still cancel immediately.
            ttl=self.ttl
            media_kinds=[k for _,_,a in batch for k,_ in qq.unpack(a)]
            has_record='record' in media_kinds
            if media_kinds:ttl+=32 if has_record else 8
            stats.update(kind='voice' if has_record else ('photo' if 'image' in media_kinds else 'reply'),
                         start=started,merged=len(batch),wait_ms=0)
            if has_record or self.use_voice('\n'.join(t for t,_,_ in batch)):
                ttl+=82
            self.job=asyncio.create_task(self.compose(batch,event,gen,started,channel,ttl,stats))
            job=self.job
        try:
            reply,user,note=await job
        except asyncio.CancelledError:
            stats['outcome']='cancelled'
            if job.cancelled() and gen!=self.gen:return
            raise
        except Exception as exc:
            self.log.warning('QQ draft failed (%s)',type(exc).__name__)
            if await self.receipt_current(gen):self.clear_pending()
            return
        finally:
            # A finished task would otherwise retain the transcript and audio until the next turn.
            if self.job is job:self.job=None
        if not await self.receipt_current(gen):
            stats['outcome']='cancelled'
            return
        if not reply or reply.strip()=='LITE_SKIP':
            stats['outcome']='skipped'
            self.clear_pending()
            return
        if note and self.muted():
            reply=note[1][3:]
            note=None
        async def send(segment,photo=None,*,sticker=''):
            # Never retry a timed-out send. QQ may already have accepted it.
            confirmed=False
            try:
                result=await asyncio.wait_for(event.bot.send_private_msg(self_id=int(BOT),user_id=int(USER),
                    message=[segment,photo] if photo else [segment]),timeout=10)
                if not isinstance(result,dict) or result.get('message_id') in (None,0,'0',''):
                    raise RuntimeError('unconfirmed send')
                confirmed=True
            finally:
                if sticker:await record_sticker(sticker,confirmed)

        async def record_sticker(key,confirmed):
            try:await asyncio.to_thread(ame_stickers.receipt,self.db,gen,key,success=confirmed)
            except Exception as exc:
                self.log.warning('sticker receipt unavailable (%s)',type(exc).__name__)

        notice=not user and reply==OUTAGE
        if notice:stats['outcome']='failed'
        elif not user or self.online_gen!=gen:stats['kind']='local'
        elif note:stats['kind']='voice'
        referenced=isinstance(reply,ReferenceText)
        tail=''
        if note or notice:parts=[str(reply)]
        elif referenced:parts,tail=_reference_parts(reply,user or '',self.style)
        else:parts=split(reply.strip(),self.style)
        # Generation has a fixed deadline. Only progress confirmed by QQ grants
        # time for the next bubble; never renew a stale generation or reconnect.
        delivery_since=started
        private=not user or private_turn(user)
        eligible=(not private and not note and not notice and self.online_gen==gen
                  and not pictures.FORGET.search(user) and not any(q or item for _,q,item in batch)
                  and not self.next_album and len(parts)<=2 and not has_record)
        key=reply.sticker if eligible and isinstance(reply,ReactionText) else ''
        def current():
            return (self.valid(gen,delivery_since,ttl) and connection(event) is channel
                    and not self.muted() and not outreach.call_active(self.db) and ame_stickers.enabled(self.db))

        for i,part in enumerate(parts):
            if i:await asyncio.sleep(next_pause(self.pause,part,user or ""))
            packet=None
            only=False
            if key and i==len(parts)-1 and current():
                only=bool(reply.sticker_only and len(parts)==1 and not referenced)
                try:
                    packet=await asyncio.to_thread(ame_stickers.reserve,self.db,gen,key,
                        requested=bool(ame_stickers.REQUEST.search(user)),selected=True,only=only)
                except Exception as exc:
                    self.log.warning('optional sticker skipped (%s)',type(exc).__name__)
                if packet and not current():
                    await record_sticker(key,False)
                    packet=None
            if ((not i and self.serial.locked() and not await self.receipt_current(gen))
                    or not self.valid(gen,delivery_since,ttl) or connection(event) is not channel):
                stats['outcome']='cancelled'
                if packet:await record_sticker(key,False)
                if self.gen==gen:self.clear_pending()
                return
            if not i:
                candidate=self.next_album
                # Keep the old confirmed album while a draft can still be merged.
                # Retire it at dispatch even if the new image receipt fails.
                if candidate and candidate.originals is not None:self.album.clear()
                self.clear_pending()
            # Mark only a current, deliverable notice. Never replay an ambiguous send.
            if notice:
                if not self.notices.reserve():return
                if not self.valid(gen,started,ttl) or connection(event) is not channel:return
            sending=time.monotonic()
            receipt=asyncio.Event() if not i and candidate else None
            if receipt:self.album_receipt=receipt
            try:
                display=part
                photo=None
                if referenced and i==len(parts)-1 and self.online_gen==gen and not (private or note or notice):
                    display=reply.card if reply.title_only else part+tail
                    if (reply.photo and not any(q or item for _,q,item in batch)
                            and not self.muted() and not outreach.call_active(self.db)):
                        photo=reply.photo
                if packet and only:
                    await send(packet,sticker=key)
                    part=ame_stickers.caption(key)
                else:
                    await send({'type':'record','data':{'file':'base64://'+note[0]}} if note
                               else {'type':'text','data':{'text':display}},photo or packet,
                               sticker=key if packet else '')
                if (not i and not private and not notice and candidate and self.gen==gen
                        and self.online_gen==gen and not self.closed and connection(event) is channel):
                    self.album.confirm(candidate,gen)
            finally:
                if receipt:
                    receipt.set()
                    if self.album_receipt is receipt:self.album_receipt=None
            if not note and not notice:delivery_since=time.monotonic()
            # Keep first-ack latency, but don't mark a burst confirmed until all
            # required packets have receipts. An exception defaults to failed.
            if not i and not notice:stats.update(total_ms=ms(started),qq_ms=ms(sending))
            if notice:
                await metric('local','confirmed',total_ms=ms(started),qq_ms=ms(sending))
                return
            if not i:
                self.text_turns=0 if note else self.text_turns+1
                if note:self.last_voice=time.monotonic()
            # A slow diary lock must never come between audio and caption. Record the
            # confirmed original exactly once even if the caption is stale or cancelled.
            confirmed_at=datetime.now().astimezone()
            try:
                if note:
                    # Only a positive record receipt grants this one translation.
                    # A newer text may supersede a draft, but not the attached caption.
                    async with self.serial:
                        allowed=(continuity==self.continuity and connection(event) is channel is self.last_channel
                                 and self.valid(self.gen,started,ttl) and not self.muted()
                                 and not outreach.call_active(self.db))
                    if not allowed:
                        stats['outcome']='cancelled'
                        return
                    await send({'type':'text','data':{'text':note[1]}})
            finally:
                if not private:
                    saved=[('assistant',part)]
                    if not i:saved.insert(0,('user',user))
                    flags={}
                    if (not i and candidate and self.online_gen==gen and self.gen==gen
                            and not any(q for _,q,_ in batch)):
                        flags['shared_image']=True
                    try:await asyncio.to_thread(self.memory.append,saved,confirmed_at,**flags)
                    except (OSError,sqlite3.Error) as exc:
                        self.log.warning('QQ confirmed, memory unavailable (%s)',type(exc).__name__)

        stats['outcome']='confirmed'
        # Only supplement a completed Hydrogen text reply to P. Never replace it
        # or attach a second payload to audio, quoted text, or a local notice.
        if eligible and not isinstance(reply,ReactionText):
            mood=ame_stickers.mood(user,reply)
            if mood:
                try:
                    if not current():return
                    packet=await asyncio.to_thread(ame_stickers.reserve,self.db,gen,mood,
                             requested=bool(ame_stickers.REQUEST.search(user)))
                    if packet and current():
                        await send(packet,sticker=mood)
                except Exception as exc:
                    # No retry or replay after a lost image receipt.
                    self.log.warning('optional sticker skipped (%s)',type(exc).__name__)

    async def timed_post(self,route,payload):
        started=time.monotonic()
        result=await self.post(route,payload)
        await metric('media','render' if route=='render-note' else 'transcribe',total_ms=ms(started))
        return result

    async def media_item(self,event,kind,data,active,stats):
        # Never fetch a previous draft's ready attachments twice in a single burst.
        # IDs only refer to objects in the pending list and are discarded together.
        key=(kind,id(data))
        if key in self.prepared:return self.prepared[key]
        fetching=time.monotonic()
        value=await qq.read_attachment(event.bot,BOT,kind,data)
        if kind=='image' and stats is not None:stats.setdefault('image_samples',[]).append(('download',ms(fetching)))
        if not active():return None
        if kind=='record':
            value=(await self.timed_post('transcribe',{'audio':value}))['text'].strip()
            if not active():return None
            if not value or len(value)>2000:raise ValueError('invalid transcript')
        if kind=='record' and (private_turn(value) or pictures.FORGET.search(value)):
            self.forget_photos()
        self.prepared[key]=value
        return value

    async def compose(self,batch,event,gen,started,channel,ttl,stats=None):
        async with contextlib.AsyncExitStack() as stack:
            return await self._compose(batch,event,gen,started,channel,ttl,stats,stack)

    async def _compose(self,batch,event,gen,started,channel,ttl,stats,stack):
        def active():return self.valid(gen,started,ttl) and connection(event) is channel
        skip=('', '', None)
        lines=[t for t,_,_ in batch]
        text='\n'.join(lines)
        # Reject the complete batch, including its delimiters. Silently
        # dropping earlier messages would let the model answer only the tail.
        if len(batch)>20 or len(text)>MAX_DRAFT_CHARS:return TOO_LONG,'',None
        quotes='\n'.join(f'第{i}条{q}' for i,(_,q,_) in enumerate(batch,1) if q)
        urgent=bool(re.search('救命|自杀|自残|想死|不想活|伤害自己|死にたい|自傷|助けて',text))
        fast=urgent or re.search('别闹了|别阴阳',text)
        pause=0 if fast else merge_delay(batch,self.delay)
        # Begin only after durable ID registration. Never start a second
        # generation or store a second copy of the turn in a global cache.
        receipt=None
        window_start=time.monotonic()
        if (not fast and not quotes and self.pending and self.cfg.get('relay_api_key_file')
                and not any(item for _,_,item in batch) and not self.album.live()
                and (pause>=.10 or (90<len(text)<180 and self.delay>=.22 and intent_gate.may_continue(text)))):
            try:
                if (intent_gate.at_receipt(text) and not private_turn(text) and not pictures.FORGET.search(text)
                        and not self.use_voice(text) and ame_stickers.command(text) is None
                        and qq.preference(lines[-1]) is None and not qq.temporary_minutes(lines[-1])
                        and tang_health.classify(text) is None and not self.muted() and not outreach.call_active(self.db)
                        and await self.receipt_current(gen) and active()):
                    receipt=_Receipt(text)
                    receipt.job=asyncio.create_task(self.post('draft',receipt),name='private-receipt')
                    stack.push_async_callback(receipt.close)
            except Exception:
                receipt=None
        if pause:
            remaining=pause-(time.monotonic()-window_start)
            if remaining>0:await asyncio.sleep(remaining)
        if stats is not None:stats['wait_ms']=ms(started)
        if not active():return skip
        if len(batch)==1 and not quotes and not batch[0][2]:
            allow=ame_stickers.command(text)
            if allow is not None:
                try:
                    if await asyncio.to_thread(ame_stickers.enabled,self.db)!=allow:return '表情包设置没保存上。','',None
                except sqlite3.Error:return '表情包设置没保存上。','',None
                return ('嗯，偶尔发。' if allow else '好，先不发表情包了。'),'',None
        extra={}
        record=False
        media=[] if urgent else [(i,k,d) for i,(_,_,item) in enumerate(batch) for k,d in qq.unpack(item)]
        count=sum(k=='image' for _,k,_ in media)
        if any(k=='multiple' for _,k,_ in media) or sum(k!='face' for _,k,_ in media)>3:
            self.album.clear()
            return '图片和语音合起来一次最多三份，分开发给我吧。','',None
        if count>1 and len(batch)==1 and not text.strip() and all(k=='image' for _,k,_ in media):
            if all(d==media[0][2] for _,k,d in media):
                self.album.clear()
                return '这几张像是同一张图。再发一下另一张？','',None
        photos=[]
        for i,kind,data in media:
            if kind=='face':
                lines[i]+=f'（QQ表情：{data}）'
                continue
            # Already checked before the loop and after each awaited attachment.
            remaining=ttl-(time.monotonic()-started)-.5
            try:
                value=await asyncio.wait_for(self.media_item(event,kind,data,active,stats),max(.01,remaining))
            except RelayDenied:raise
            except Exception as exc:
                if not active():return skip
                if count:self.album.clear()
                self.log.warning('QQ attachment unavailable (%s)',type(exc).__name__)
                return ('语音没听清，打字告诉我吧。' if kind=='record' else '图片没看清，换一张试试？'),'',None
            if not active() or not value:return skip
            if kind=='record':
                record=True
                lines[i]=(lines[i]+'\n'+value).strip()
                if re.search('救命|自杀|自残|想死|不想活|伤害自己|死にたい|自傷|助けて',value):
                    fast=urgent=True
                    photos.clear()
                    break
            else:
                photos.append(value)
                if count>1:lines[i]+=f'（图片{len(photos)}）'
                else:lines[i]=lines[i] or '（发来一张图片）'
        text='\n'.join(lines)
        # A voice transcript, face labels and image markers also enter the
        # relay's 16,000-character request limit.
        if len(text)>MAX_DRAFT_CHARS:return TOO_LONG,'',None
        private=private_turn(text) or pictures.FORGET.search(text)
        socket=isinstance(getattr(event.bot,'_wsr_api_clients',None),dict)
        if private or fast:
            self.forget_photos()
            if not urgent and pictures.FORGET.search(text):
                if re.search(r'忘掉|忘记|别再提|别再问|不要再提|不要再问|别追问|忘れて',text):
                    try:
                        if self.photo_optout!=gen:
                            await asyncio.to_thread(photo_story.forget,self.memory.base_dir,time.time())
                    except (OSError,sqlite3.Error):
                        return '临时图清了，之前的看图回忆没能关掉。','',None
                    return '好，临时图清了，之前的图也不再拿来回访。','',None
                return '好，刚才临时留的图已经清掉了。','',None
        follow=None
        if not photos and not quotes and not private and not fast and socket:
            follow=self.album.follow(text,gen)
            if follow==():
                return f'刚才只有{len(self.album.raw)}张。你指哪张？','',None
            if follow:photos=[self.album.raw[n-1] for n in follow]
        if photos:
            indices=follow or tuple(range(1,len(photos)+1))
            repeated=(not follow and not private and not fast and socket and not quotes
                      and self.album.last_gen==gen-1 and self.album.same(photos)
                      and all(not t.strip() and m and m[0]=='image' for t,_,m in batch))
            valid_cache=socket and not private and not fast
            if repeated:
                # No new visual question. Send no binary, and do not replay a stale answer.
                quotes='P又发了与上轮完全相同的图片。根据上轮接话，不新增画面细节。'
                self.next_album=pictures.PendingAlbum(None,indices,{},started)
            else:
                earlier=()
                since=started
                if valid_cache and not follow and not quotes:
                    earlier=self.album.preceding(photos,text,gen-len(batch)+1)
                originals=None if follow else earlier+tuple(photos)
                focus=indices
                if earlier:
                    since=self.album.deadline-pictures.TTL
                    focus=(len(originals),)
                    if pictures.compare_request(text):
                        photos=originals
                        indices=tuple(range(1,len(photos)+1))
                    else:
                        indices=focus
                cache=self.album.views.copy() if valid_cache and self.album.live() else {}
                try:
                    rendering=time.monotonic()
                    images,layout,prepared=await asyncio.to_thread(
                        pictures.prepare,photos,text,indices,cache)
                    gif=any('GIF' in label or '动图' in label for _,label in layout)
                    if (len(photos)==1 and not gif and not private and not quotes
                            and picture_verify.wants_hud(text) and active()):
                        # Only reuse counts for the exact confirmed original, never on a new upload.
                        counts=self.album.hud.get(indices[0]) if follow and self.album.live() else None
                        if not counts:
                            tick=time.monotonic()
                            try:counts=await asyncio.to_thread(picture_verify.hud_values,photos[0],text)
                            except Exception as exc:
                                self.log.debug('optional HUD unavailable (%s)',type(exc).__name__)
                            if not counts:extra['hud_ms']=min(2500,ms(tick))
                        if counts:extra['hud']=counts
                    if stats is not None:stats.setdefault('image_samples',[]).append(('prepare',ms(rendering)))
                except Exception as exc:
                    if not active():return skip
                    self.log.warning('QQ image preparation failed (%s)',type(exc).__name__)
                    self.album.clear()
                    return '图片没看清，换一张试试？','',None
                if not active():return skip
                if (follow or earlier) and not self.album.live():return '刚才的图过期了，再发我一下？','',None
                extra['image']=images[0] if len(images)==1 else images
                if len(images)>1 or gif or follow or earlier or 'hud' in extra or 'hud_ms' in extra:extra['views']=layout
                if stats is not None and not record:stats['kind']='photo'
                if valid_cache:
                    self.next_album=pictures.PendingAlbum(originals,focus,prepared,since,extra.get('hud'))
                if not follow:
                    for _,kind,data in media:
                        if kind=='image' and id(data) in self.photo_candidates:
                            mid,stamp,digest=self.photo_candidates.pop(id(data))
                            if len(self.recent_photos)>=16:self.recent_photos.pop(next(iter(self.recent_photos)))
                            self.recent_photos[mid]=(stamp,digest)
        elif not fast and not private and not quotes and self.album.live():
            # A vague "how about this?" must never revive an unrelated old photo.
            self.album.focus=()
        preference=qq.preference(lines[-1])
        minutes=qq.temporary_minutes(lines[-1])
        if preference is not None or minutes:
            if record and not fast:qq.set_text_only(self.db,True if minutes else preference,minutes)
            if len(lines)==1 and not extra:
                outreach.preference_received(self.db,gen)
                if minutes:return f'好，接下来{minutes}分钟只回文字。','',None
                return ('好，先只回文字。' if preference else '嗯，可以发语音了。'),'',None
        # Carry only this draft's fixed delivery hint, even if two tasks overlap.
        delivery={}
        if not fast and self.use_voice(text,record) and not self.muted():
            extra.update(voice_mode=True,delivery=delivery)
        if fast or media:extra['allow_photo']=False
        if receipt is not None:extra['receipt']=receipt
        try:
            reply=await asyncio.wait_for(self.draft(text,quotes,**extra),max(.01,min(self.ttl,ttl-(time.monotonic()-started))))
        except (RuntimeError,asyncio.TimeoutError,aiohttp.ClientError):
            if not active():return skip
            return OUTAGE,'',None
        if not active() or not reply or reply.strip()=='LITE_SKIP':return skip
        note=None
        if extra.get('voice_mode') and not isinstance(reply,ReferenceText) and re.search('[ぁ-ヿ]',reply) and not self.muted():
            fallback=reply
            try:
                remaining=ttl-(time.monotonic()-started)-.5
                result=await asyncio.wait_for(self.timed_post('render-note',{'text':reply,**delivery}),max(.01,remaining))
                caption=result['caption']
                if (not caption.startswith('中文：') or not re.search('[一-鿿]',caption[3:])
                        or len(caption)>180 or re.search(r'[ぁ-ヿ<>]|\[CQ:|LITE_SKIP|https?://',caption,re.I)):
                    raise ValueError('invalid caption')
                # A good translation can still be used if the returned WAV is incomplete.
                fallback=caption[3:]
                if result.get('audio'):note=(qq.validate_wav(result['audio']),caption)
                else:reply=fallback
            except RelayDenied:raise
            except Exception as exc:
                reply=fallback
                self.log.warning('QQ note unavailable; text only (%s)',type(exc).__name__)
        return reply,text,note
