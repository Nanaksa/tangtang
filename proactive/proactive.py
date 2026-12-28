"""One recipient, one private outreach round. Wait for a real response before the next."""

from __future__ import annotations

import argparse
import time, base64, subprocess, io, wave, sqlite3
import asyncio
import json
import logging
import os
import random
import unicodedata
from difflib import SequenceMatcher
import re
import sys
from contextlib import closing
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

import aiohttp

BASE_DIR = Path(__file__).resolve().parent
ROOT_DIR = BASE_DIR.parent
sys.path.insert(0,str(ROOT_DIR/'relay'))
import outreach
from qq_chat_peer import BOT, USER, chat_config, require_pair
import ame_stickers
import followups
import chat_metrics
from ame_state import TOKYO
from qq_media import text_only, choose_voice
from media_service import reap
from memory import DiaryMemory, private_turn
from tang_photo import web_segment
from continuity import voice_options

CONFIG_PATH = BASE_DIR / "config.json"
TRIGGER_PATH = BASE_DIR / "trigger.txt"
# Keep breaths and mid-thought ellipses inside one bubble.
SENTENCE_RE = re.compile(r"[^\n。？！~]+(?:[。？！~]+)?")
_NUDGE = re.compile(r"(?:阿?p(?:ちゃん)?)?(?:在吗|人呢|在干(?:嘛|吗)|在忙吗|怎么(?:还)?不(?:理|回)我|"
                    r"回我(?:一下)?|いる|何してる(?:の)?|返事(?:して|は))")


def load_config() -> dict[str, Any]:
    return chat_config(json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig")))


def setup_logging(cfg: dict[str, Any]) -> logging.Logger:
    log_file = Path(cfg.get("log_file", str(ROOT_DIR / "logs" / "proactive.log")))
    log_file.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("proactive")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    handler = RotatingFileHandler(
        log_file, maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    handler.setFormatter(formatter)
    logger.addHandler(handler)
    stream = logging.StreamHandler(sys.stderr)
    stream.setFormatter(formatter)
    logger.addHandler(stream)
    logger.propagate = False
    return logger


def read_secret(path: str) -> str:
    return Path(path).read_text(encoding="utf-8-sig").strip()


def metric(code):
    # Reporting must never affect the result of an already attempted send.
    try:
        chat_metrics.record('proactive', code)
    except Exception:
        logging.getLogger('proactive').debug('local counters unavailable')


def check_delay(cfg, now, path):
    """Move an existing random check later to catch a newly eligible follow-up.

    Never add a timer, wake more often or turn a plan into a guaranteed send.
    Resolve the actual topic again at trigger time so edits or quiet mode win.
    """
    low=max(0.,float(cfg.get('min_interval_minutes',15)))
    high=max(low,float(cfg.get('max_interval_minutes',60)))
    delay=random.uniform(low,high)*60
    ceiling=high*60
    if delay>=ceiling:return delay
    try:
        if (outreach.paused(path) or outreach.call_active(path) or outreach.waiting(path)
                or outreach.quiet_until(path,now)):return delay
        dt=lambda t: datetime.fromtimestamp(t).astimezone()
        ledger=followups.timeline(Path(cfg['memory_dir'])/'daily',dt(now))
        if not ledger.plans or ledger.due(dt(now+delay)):return delay
        # The existing ledger owns prior questions, cancellations, due dates,
        # late evenings and the 4-hour grace period. Only consult it for a
        # dated plan, never create deadlines from an undated or private topic.
        times={max(plan.due,plan.time+4*3600) for topic,plan in ledger.plans.items()
               if plan.due and topic!=followups.DRINK and topic not in ledger.asked}
        for at in sorted(times):
            if delay<at-now<=ceiling and ledger.due(dt(at)):
                return min(ceiling,at-now+random.uniform(0,90))
    except (KeyError,OSError,TypeError,ValueError,OverflowError,sqlite3.Error):
        pass  # Timing hints are optional. Normal eligibility checks still apply.
    return delay


def spent_opportunity(cfg,path,now,history):
    """Skip a spent life slot before paying for a draft if nothing is due."""
    if 'memory_dir' not in cfg or not Path(path).is_file():return False
    last=next((item['content'] for item in reversed(history) if item['role']=='user'),'')
    # New conversational material can still seed an independent share in this slot.
    if last and not re.fullmatch(r'(?:嗯+|哦+|好[哒的吧]?|收到|知道了|了解|うん|はい|ok)[！!。，.～~\s]*',last.strip(),re.I):
        return False
    local=datetime.fromtimestamp(now,TOKYO)
    key=f'{local.date()}/{0 if local.hour<11 else 1 if local.hour<18 else 2}'
    with closing(sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True,timeout=.5)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='life'").fetchone():
            return False
        row=db.execute('SELECT shared FROM life WHERE slot=?',(key,)).fetchone()
    if not row or not row[0]:return False
    dt=datetime.fromtimestamp(now).astimezone()
    ledger=followups.timeline(Path(cfg['memory_dir'])/'daily',dt)
    # Preserve the relay's existing opportunity to recall a shared experience.
    return not (ledger.due(dt) or ledger.association('',dt,proactive=True))


def recent_messages(cfg: dict[str, Any]) -> list[dict[str, str]]:
    from memory import history
    return history(Path(cfg["memory_dir"]) / "daily",int(cfg.get("history_limit",8)))


def split_messages(text: str) -> list[str]:
    out: list[str] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        line = re.sub(r"^(?:糖糖|糖糖酱|アメちゃん)\s*[：:]\s*", "", line)
        for segment in SENTENCE_RE.findall(line):
            segment = segment.strip()
            if segment:
                out.append(segment)
    return out


def prefer_text(history):
    """A temporary listening constraint can veto, never force, a voice note."""
    last=next((item['content'] for item in reversed(history) if item['role']=='user'),'')
    # Reuse QQ's listening constraints for an already selected voice candidate.
    return not choose_voice(last,record=True,recent=0)


def stale_share(parts,history):
    """Drop generic nudges and repeats without extra model requests or state."""
    def compact(line):
        return re.sub(r'\W+','',unicodedata.normalize('NFKC',line).casefold())
    parts=[compact(line) for line in parts]
    if any(_NUDGE.fullmatch(line) for line in parts):return True
    if re.search(r'怎么(?:又|还)?不(?:理我|回我|回消息)|你(?:倒是|赶紧|快点)回|快回我|'
                 r'(?:まだ|早く|ちゃんと)返事(?:は|して)|なんで返信(?:してくれない|しない)',''.join(parts)):return True
    draft=''.join(parts)
    if not draft:return True
    old=[compact(item['content']) for item in history if item['role']=='assistant']
    for prior in old+[''.join(pair) for pair in zip(old,old[1:])]:
        if draft==prior:return True
        if len(prior)>=10 and any(prior==part for part in parts):return True
        if len(draft)>=12 and .9*len(draft)<=len(prior)<=1.1*len(draft):
            if SequenceMatcher(None,draft,prior,autojunk=False).ratio()>=.92:return True
    return False


class IllustratedParts(list):
    """Keep the normal draft tuple and its text-only history. Never persist the preview."""
    def __init__(self, parts, photo=None, *, sticker=''):
        super().__init__(parts)
        self.photo = photo
        self.sticker = sticker


async def generate_once(
    session: aiohttp.ClientSession,
    cfg: dict[str, Any],
    logger: logging.Logger,
    voice: bool,
    history: list[dict[str,str]] | None = None,
) -> tuple[list[str],str] | tuple[list[str],str,str] | None:
    trigger = TRIGGER_PATH.read_text(encoding="utf-8-sig").strip()
    trigger += "只聊一个有依据的缘由。优先接给出的近况或到期的小事，不重复、不催促，不编造P的近况。"
    if voice:
        trigger += "本次为语音。用自然日语说一件适合用语气表达的小事，不念表情或网址，不加旁白或音效。只给一条完整短语音。"
    if history is None:history=recent_messages(cfg)
    messages = [*history, {"role": "user", "content": trigger}]
    relay_key = read_secret(cfg["relay_api_key_file"])
    payload = {
        "model": cfg.get("relay_model", "dual-chat"),
        "messages": messages,
        "stream": False,
        "proactive": True,
        "ame_language": "japanese" if voice else "chinese",
    }
    if not voice and not cfg.get('_no_web_images'):
        payload['ame_web_images']=True
        last=next((item['content'] for item in reversed(history) if item['role']=='user'),'')
        if cfg.get('_allow_stickers') is True and not private_turn(last) and ame_stickers.eligible(last):
            payload['ame_stickers']=True
    timeout = aiohttp.ClientTimeout(total=int(cfg.get("relay_timeout_seconds", 240)))
    async with session.post(
        cfg["relay_url"],
        headers={
            "Authorization": f"Bearer {relay_key}",
            "Content-Type": "application/json",
        },
        json=payload,
        timeout=timeout,
        allow_redirects=False,
    ) as resp:
        body = await resp.text()
        if resp.status != 200:
            raise RuntimeError(f"relay HTTP {resp.status}")
        data = json.loads(body)
        reply = str(data["choices"][0]["message"]["content"] or "").strip()
    # Interest prompts are conversation starters, never unverified links or QQ instructions.
    if not reply or re.search(r'LITE_SKIP|https?://|www\.|\[CQ:',reply,re.I):
        logger.info("model chose not to send")
        return None
    parts=split_messages(reply)
    if stale_share(parts,history):
        logger.info("skipping redundant proactive draft")
        return None
    slot=str(data.get("outreach_slot",""))
    if voice:
        if not re.search('[ぁ-ヿ]',reply) or len(reply)>148 or re.search('[<>]',reply):
            logger.info("skipping unspeakable voice draft")
            return None
        return [reply],slot,voice_options(data.get('tone')).get('tone','neutral')
    limit=max(1,min(2,int(cfg.get("max_text_parts",2))))
    # Preserve punctuation and avoid cutting a thought into a flood of separate bubbles.
    if len(parts)>limit:parts[limit-1:]=[''.join(parts[limit-1:])]
    if payload.get('ame_web_images') and not private_turn(reply):
        photo=web_segment(data)
        if photo:parts=IllustratedParts(parts,photo)
        elif (payload.get('ame_stickers') and data.get('online') is True and not data.get('web_jpeg')
              and isinstance(data.get('sticker'),str) and data['sticker'] in ame_stickers.DIGESTS
              and not any(data.get(k) for k in ('quiz_id','quiz_mode','web_ref','life_id','sources'))):
            key,_=ame_stickers.proposal(last,reply,data['sticker'],False,proactive=True)
            if key:parts=IllustratedParts(parts,sticker=key)
    return parts,slot


async def translate_note(text: str) -> str:
    """Translate the exact TTS script, using the phone's isolated translation mode."""
    voice=ROOT_DIR/'ame_voice'
    req={'language':'chinese','translate_ja':text,'defer_log':True}
    proc=await asyncio.create_subprocess_exec(
        sys.executable,'-B','-X','utf8',str(voice/'agent.py'),cwd=voice,
        env=dict(os.environ,AME_RELAY=str(ROOT_DIR/'relay')),
        creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),
        stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL)
    try:
        data,_=await asyncio.wait_for(proc.communicate(json.dumps(req).encode('utf8')),timeout=15)
    finally:
        await reap(proc)
    if proc.returncode:raise RuntimeError('translation unavailable')
    result=json.loads(data)
    return result.get('reply','')


def chinese_caption(value: str) -> str:
    if not isinstance(value,str):raise ValueError('missing translation')
    value=re.sub(r'^(?:中文翻译|中文|译文|翻译)\s*[：:]\s*','',value.strip())
    value=' '.join(value.split())
    if (not 1<=len(value)<=148 or not re.search('[一-鿿]',value)
            or re.search(r'[ぁ-ヿ<>]|https?://|\[CQ:|LITE_SKIP',value,re.I)):
        raise ValueError('invalid translation')
    return '中文：'+value


async def prepare_note(text: str, *, caption_on_error=False, tone=None):
    # Use the same Japanese detection rule as voice_engine.language. Prepare
    # both halves before sending anything so there is no model delay after audio.
    if not re.search('[ぁ-ヿ]',text):
        return await render_voice(text),None
    # Never put delivery hints into the script, diary or translation request.
    audio=asyncio.create_task(render_voice(text,**voice_options(tone)))
    translation=asyncio.create_task(translate_note(text))
    try:
        caption=chinese_caption(await translation)
        try:
            return await audio,caption
        except Exception:
            if not caption_on_error:raise
            return None,caption
    finally:
        for task in (audio,translation):
            if not task.done():task.cancel()
        await asyncio.gather(audio,translation,return_exceptions=True)


async def render_voice(text: str, *, tone=None) -> bytes:
    v=ROOT_DIR/'ame_voice'
    proc=await asyncio.create_subprocess_exec(
        str(v/'.venv/Scripts/python.exe'),'-B','-X','utf8',str(v/'voice_note.py'),cwd=v,
        env=dict(os.environ,AME_NOTE_TONE=voice_options(tone).get('tone','neutral')),
        creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),
        stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL)
    try:
        wav,_=await asyncio.wait_for(proc.communicate(text.encode('utf8')),timeout=75)
    finally:
        await reap(proc)
    if proc.returncode or not wav.startswith(b'RIFF'):
        raise RuntimeError('local voice synthesis failed')
    with wave.open(io.BytesIO(wav)) as sound:
        if (sound.getnchannels(),sound.getsampwidth(),sound.getframerate())!=(1,2,24000):
            raise RuntimeError('wrong audio format')
        if not .6 < sound.getnframes()/24000 < 48:
            raise RuntimeError('wrong audio duration')
    return wav


class Rejected(RuntimeError):
    """Explicit rejection; unlike a transport timeout this can be retried later."""


async def onebot(session,cfg,action,**args):
    if action == 'send_private_msg':
        require_pair(cfg)
        if str(args.get('user_id')) != USER or 'self_id' in args or 'group_id' in args:
            raise ValueError('unexpected private destination')
    key=read_secret(cfg["snowluma_http_token_file"])
    url=cfg["snowluma_http_base"].rstrip("/")+"/"+action
    async with session.post(url,headers={"Authorization":"Bearer "+key},
                            json={"self_id":int(cfg["bot_self_id"]),**args},
                            timeout=aiohttp.ClientTimeout(total=45),allow_redirects=False) as resp:
        if resp.status!=200:
            raise RuntimeError(f"{action} HTTP {resp.status}")
        result=json.loads(await resp.text())
        if result.get("status")!="ok" or result.get("retcode") not in (0,None):
            raise Rejected(f"{action} rejected ({result.get('retcode')})")
        return result.get("data")


async def verify_target(session,cfg,voice):
    require_pair(cfg)
    login=await onebot(session,cfg,'get_login_info')
    if str(login.get('user_id'))!=str(cfg['bot_self_id']):
        raise ValueError('account mismatch')
    friends=await onebot(session,cfg,'get_friend_list')
    # The original friend retains the P remark for calls. Match the verified account ID.
    same=[f for f in friends if str(f.get('user_id'))==USER]
    if len(same)!=1:
        raise ValueError('ambiguous contact')
    if voice and not (await onebot(session,cfg,'can_send_record')).get('yes'):
        raise ValueError('adapter has no voice support')


def begin_caption(path,ticket,started,generation):
    """Allow one companion only for this confirmed voice packet.

    Normal sends use the existing lease. On interruption accept only fresh
    private P events on an uninterrupted, online QQ channel. Never consume
    the newer conversation's lease, pending flag, or delivery receipt.
    """
    now=time.time()
    with outreach.tx(path) as db:
        if (outreach.paused(path) or outreach.call_active(path) or outreach.blocked(db,now)):
            return False
        row=db.execute('''SELECT generation,link,checked,epoch,lease,uncertain,pending,kind
                          FROM tang_control JOIN outreach USING(id) WHERE id=1''').fetchone()
        current,link,checked,epoch,lease,uncertain,pending,kind=row
        if uncertain or link==0 or (link==1 and not -5<=now-checked<=60):return False
        if current==generation:
            # Same lease as start_part, with channel generation and voice
            # receipt checked inside the same transaction as the reservation.
            if epoch!=ticket.epoch or lease<=now or kind!='voice' or pending<started:return False
            db.execute('UPDATE outreach SET uncertain=? WHERE id=1',(now,))
            return True
        if (link!=1 or not 0<=now-started<=10 or current<generation or lease
                or (pending and (kind!='voice' or pending<started))):return False
        # Each accepted inbound contributes one generation and one epoch.
        # Consuming the inbound in mood preparation may also advance its epoch.
        count=db.execute('''SELECT count(*) FROM tang_seen
                            WHERE created BETWEEN ? AND ? AND key LIKE ? ''',
                         (started,now,f'{BOT}/{USER}/%')).fetchone()[0]
        return count==current-generation and count<=epoch-ticket.epoch<=2*count


def stickers_allowed(path,*,draft=False):
    try:
        if not Path(path).is_file() or outreach.quiet_until(path) or outreach.call_active(path):return False
        return ame_stickers.available(path,requested=False) if draft else ame_stickers.enabled(path)
    except (OSError,sqlite3.Error):return False


def reserve_sticker(path,ticket,key):
    # Read the same generation as the inbox, never the outreach lease epoch.
    with closing(sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True,timeout=.2)) as db:
        row=db.execute('''SELECT generation FROM tang_control JOIN outreach USING(id)
                          WHERE id=1 AND epoch=? AND lease>? AND uncertain=0''',(ticket.epoch,time.time())).fetchone()
    if not row:return None,None
    return row[0],ame_stickers.reserve(path,row[0],key,selected=True)


async def note_sticker(path,generation,key,success,logger):
    try:await asyncio.to_thread(ame_stickers.receipt,path,generation,key,success=success)
    except Exception as exc:logger.warning('sticker receipt unavailable (%s)',type(exc).__name__)


async def deliver(session,cfg,logger,ticket,parts,slot,voice,path,*,tone=None):
    if not parts or not all(p.strip() for p in parts) or outreach.call_active(path):return []
    grace=float(cfg.get('tease_after_minutes',30))*60
    memory=DiaryMemory(cfg['memory_dir'],logger)
    dest=int(cfg['owner_user_id'])
    await verify_target(session,cfg,voice)
    caption=None
    if voice:
        if text_only(path) or outreach.call_active(path):return []
        parts=['\n'.join(parts)]
        wav,caption=await prepare_note(parts[0],caption_on_error=True,**voice_options(tone))
        if wav is None:
            # Only a local synthesis failure before dispatch can change delivery.
            # Keep the same ticket and use the already validated translation once.
            if not caption or not caption.startswith('中文：') or re.search(r'www\.',caption,re.I):
                raise ValueError('no usable translation for text delivery')
            parts=[chinese_caption(caption)[3:]]
            voice=False
            caption=None
            logger.info('local speech unavailable; using translated text draft')
        else:
            record='base64://'+base64.b64encode(wav).decode('ascii')
        # Synthesis can take several seconds. Recheck the active account and P.
        if outreach.call_active(path):return []
        await verify_target(session,cfg,voice)
        if text_only(path):return []
    kind='voice' if voice else 'text'
    ids=[]
    photo=None
    sticker=''
    if isinstance(parts,IllustratedParts) and not voice and not text_only(path):
        photo=parts.photo
        if not photo and parts.sticker and stickers_allowed(path):
            try:
                generation,packet=await asyncio.to_thread(reserve_sticker,path,ticket,parts.sticker)
                if packet:
                    if not text_only(path) and stickers_allowed(path) and outreach.current(path,generation):
                        sticker,photo=parts.sticker,packet
                    else:await note_sticker(path,generation,parts.sticker,False,logger)
            except Exception as exc:
                logger.warning('optional sticker skipped (%s)',type(exc).__name__)
        if photo:parts=['\n'.join(parts)]
    for i,text in enumerate(parts[:2]):
        payload=({'type':'record','data':{'file':record}} if voice
                 else {'type':'text','data':{'text':text}})
        if caption:
            with outreach.tx(path) as db:
                generation=db.execute('SELECT generation FROM tang_control WHERE id=1').fetchone()[0]
        started=time.time()
        if not outreach.start_part(path,ticket,started):
            if sticker:await note_sticker(path,generation,sticker,False,logger)
            logger.info('stale proactive draft discarded')
            break
        confirmed=False
        try:
            receipt=await onebot(session,cfg,'send_private_msg',user_id=dest,
                                 message=[payload,photo] if photo else [payload])
            if not isinstance(receipt,dict) or receipt.get('message_id') in (None,0,'0',''):
                raise RuntimeError('missing message receipt, no automatic resend')
            confirmed=True
        except Rejected:
            outreach.release(path,ticket,rejected=True)
            raise
        finally:
            if sticker:await note_sticker(path,generation,sticker,confirmed,logger)
        ids.append(receipt['message_id'])
        current=outreach.accepted(path,ticket,time.time(),kind,grace,slot,first=i==0)
        confirmed_at=datetime.now().astimezone()
        try:
            if caption:
                # A caption belongs to the same voice note. No extra diary row,
                # outreach count, cooldown reset, speech synthesis or automatic retry.
                await asyncio.wait_for(verify_target(session,cfg,False),timeout=4)
                if not begin_caption(path,ticket,started,generation):
                    logger.info('voice confirmed; stale translation discarded')
                    break
                try:
                    confirmed=await onebot(session,cfg,'send_private_msg',user_id=dest,
                                           message=[{'type':'text','data':{'text':caption}}])
                except Rejected:
                    outreach.release(path,ticket,rejected=True)
                    raise
                if not isinstance(confirmed,dict) or confirmed.get('message_id') in (None,0,'0',''):
                    raise RuntimeError('missing translation receipt, no automatic resend')
                ids.append(confirmed['message_id'])
                outreach.caption_accepted(path,ticket)
                break
            if not current:break
        finally:
            # Only the confirmed script is diary material. Do not let a file lock
            # postpone its caption, and never retry an already confirmed send.
            try:
                await asyncio.to_thread(memory.record_message,'assistant',text,confirmed_at)
            except (OSError,sqlite3.Error) as exc:
                logger.warning('proactive confirmed, memory unavailable (%s)',type(exc).__name__)
        if i+1<len(parts):await asyncio.sleep(float(cfg.get("message_delay_seconds",.8)))
    logger.info("confirmed %d private %s part(s)",len(ids),kind)
    if ids:
        if caption:metric('caption_sent' if len(ids)==2 else 'caption_skipped')
        else:metric('voice_sent' if voice else 'text_sent')
    return ids


def deferred_reason(path,now,min_gap):
    """Best-effort snapshot after claim declined. Never log message data or retry."""
    try:
        if outreach.paused(path):return 'interaction paused'
        if outreach.call_active(path):return 'call active'
        uri=Path(path).resolve().as_uri()+'?mode=ro'
        with closing(sqlite3.connect(uri,uri=True,timeout=.3)) as db:
            row=db.execute('''SELECT quiet, link, checked, last_user, pending, lease, uncertain
                              FROM outreach JOIN tang_control USING(id) WHERE id=1''').fetchone()
        if not row:return 'status unavailable'
        quiet,link,checked,last,pending,lease,uncertain=row
        if quiet<0 or quiet>now:return 'quiet mode'
        if link==0 and now-checked<60:return 'QQ offline'
        if uncertain:return 'unconfirmed delivery'
        if lease>now:return 'delivery in progress'
        if pending:return 'awaiting reply'
        if last and now-last<min_gap:return 'conversation cooldown'
        return 'state changed'
    except (OSError,sqlite3.Error,TypeError,ValueError):
        return 'status unavailable'


DEFERRED_CODES={
    'interaction paused':'paused','call active':'call','quiet mode':'quiet',
    'QQ offline':'offline','unconfirmed delivery':'uncertain','delivery in progress':'sending',
    'awaiting reply':'await_reply','conversation cooldown':'cooldown',
}


async def trigger_once(session,cfg,logger,*,path=None):
    try:
        return await _trigger_once(session,cfg,logger,path=path)
    except Exception:
        metric('failed')
        raise


async def _trigger_once(session,cfg,logger,*,path):
    path=path or outreach.DATABASE
    now=time.time()
    min_gap=float(cfg.get('min_interval_minutes',15))*60
    ticket=outreach.claim(path,now,min_gap)
    if not ticket:
        reason=deferred_reason(path,now,min_gap)
        metric(DEFERRED_CODES.get(reason,'stale'))
        logger.info('proactive deferred: %s',reason)
        return []
    try:
        # A cooldown is a minimum, never a deadline to force a voice note.
        plain=text_only(path)
        voice=(not plain
               and ticket.text_runs>=max(0,int(cfg.get('voice_min_text_rounds',0)))
               and random.random()<float(cfg.get('voice_probability',.15)))
        if outreach.call_active(path):
            metric('call')
            return []
        # The medium and prompt must use the same single history snapshot.
        history=recent_messages(cfg)
        if await asyncio.to_thread(spent_opportunity,cfg,path,now,history):
            metric('no_topic')
            return []
        if voice and history and prefer_text(history):
            voice=False
        request_cfg=dict(cfg,_no_web_images=plain,
                         _allow_stickers=not plain and not voice and stickers_allowed(path,draft=True))
        draft=await generate_once(session,request_cfg,logger,voice,history)
        if not draft:
            metric('no_topic')
            return []
        parts,slot=draft[:2]
        tone=draft[2] if voice and len(draft)==3 else None
        ids=await deliver(session,cfg,logger,ticket,parts,slot,voice,path,**voice_options(tone))
        if not ids:
            reason=deferred_reason(path,time.time(),min_gap)
            # This trigger can still own its own lease until the finally block.
            metric('stale' if reason=='delivery in progress' else DEFERRED_CODES.get(reason,'stale'))
        return ids
    finally:
        outreach.release(path,ticket)


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    cfg = load_config()
    logger = setup_logging(cfg)
    pid_file = Path(cfg.get("pid_file", str(ROOT_DIR / "logs" / "proactive.pid")))
    pid_file.parent.mkdir(parents=True, exist_ok=True)
    if not args.once:pid_file.write_text(str(os.getpid()), encoding="utf-8")

    monitor=None
    try:
        async with aiohttp.ClientSession() as session:
            if args.once:
                logger.info("single proactive trigger")
                if cfg.get("enabled", True) or args.force:
                    await trigger_once(session, cfg, logger)
                return

            from tang_link import watch
            monitor=asyncio.create_task(watch(session,cfg,logger,outreach.DATABASE))
            await asyncio.sleep(int(cfg.get("startup_delay_seconds", 20)))
            while True:
                cfg = load_config()
                if not cfg.get("enabled", True):
                    await asyncio.sleep(60)
                    continue
                wait_s = await asyncio.to_thread(check_delay,cfg,time.time(),outreach.DATABASE)
                logger.info("next proactive trigger in %.1f minutes", wait_s / 60)
                await asyncio.sleep(wait_s)
                cfg=load_config()
                if not cfg.get('enabled',True):continue
                try:
                    await trigger_once(session, cfg, logger)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.exception("proactive trigger failed")
                    await asyncio.sleep(int(cfg.get("retry_delay_seconds", 60)))
    finally:
        if monitor:
            monitor.cancel()
            await asyncio.gather(monitor,return_exceptions=True)
        try:
            if not args.once and pid_file.exists() and pid_file.read_text(encoding="utf-8-sig").strip() == str(os.getpid()):
                pid_file.unlink()
        except Exception:
            pass


if __name__ == "__main__":
    asyncio.run(main())
