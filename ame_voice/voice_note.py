"""One complete Mandarin or Japanese note, entirely local. No audio devices."""
import difflib
import io
import os
import re
import secrets
import time
import sys
import numpy as np
import soundfile as sf
from voice_engine import VoiceEngine, HOME, ZH_DEFAULT, chosen_sample, language, phrases, read_clip
from hearing import Recognizer
from prosody import RATE, turns, gap, delivery, evaluate, tidy, expression, pause, shape
from prosody import Take, normalize, pitch_track, subdued, spoken_name, contour, VOICE_TONES

def _enough(engine,ranked):
    deadline=getattr(engine,'note_deadline',None)
    return bool(ranked and isinstance(deadline,(int,float)) and time.monotonic()+12>=deadline)

def mandarin_take(engine,asr,text,report=None):
    """Prefer a complete reading, then pick the one closest to the chosen register."""
    expected=normalize(text)
    ranked=[]
    for seed in (187,87,78,1024):
        if _enough(engine,ranked):break
        take=Take(ZH_DEFAULT,seed,.63)
        parts=[]
        engine.say(text,parts.append,take.voice,lang='chinese',seed=seed,temp=take.temp,icl=False)
        if not parts:continue
        try:x=tidy(np.concatenate(parts))
        except ValueError:continue
        heard,lang=asr.transcribe(x,RATE)
        actual=normalize(heard)
        if not actual or lang!='chinese':continue
        match=difflib.SequenceMatcher(None,expected,actual,autojunk=False).ratio()
        if match<.72:continue
        pitch=pitch_track(x)
        voiced=pitch[np.isfinite(pitch)]
        if len(voiced)<6:continue
        mid=float(np.median(voiced))
        meta=dict(match=round(match,3),median_hz=round(mid,1),seconds=round(len(x)/RATE,2))
        if report:report(take,meta,heard,x)
        ranked.append(((match,-abs(mid-167)),x,meta,take))
        if match==1 and abs(mid-167)<=9:break
    if not ranked:raise ValueError('Mandarin transcript mismatch')
    _,x,meta,take=max(ranked,key=lambda item:item[0])
    if report:report(take,meta,None,x)
    return x

def best_take(engine,asr,text,report=None,*,tone=None):
    mode,candidates=delivery(text,tone)
    text=spoken_name(text)
    ranked=[]
    for order,take in enumerate(candidates):
        if _enough(engine,ranked):break
        raw=[]
        engine.say(text,raw.append,take.voice,lang='japanese',seed=take.seed,temp=take.temp,icl=True,tone=tone)
        if not raw:continue
        try:x=tidy(np.concatenate(raw))
        except ValueError:continue
        heard,lang=asr.transcribe(x,RATE)
        # Reject mismatched speech before ranking. Even the best-scoring
        # take may be unrelated when all three candidates fail.
        if lang!='japanese':continue
        meta=evaluate(x,text,heard,lang,mode,order)
        if not meta or meta['match']<.47:continue
        if report:report(take,meta,heard,x)
        ranked.append((meta['score'],x,meta,take))
        # A clear reading in the accepted register can skip optional retakes.
        if (meta['match']==1 and {'f0','span','local'}<=meta.keys()
                and 204<=meta['f0'][1]<=246 and
                2.5<=meta['span']<=8.5 and meta['local']>.9):break
    if not ranked:raise ValueError('unintelligible voice note')
    _,x,meta,take=max(ranked,key=lambda item:item[0])
    if report:report(take,meta,None,x)
    return x

def _unfilled_pause(before,after,target):
    """Count quiet edges once, without trimming breaths or modifying either take."""
    left=np.flatnonzero(np.abs(before[-target:])>.0001)
    right=np.flatnonzero(np.abs(after[:target])>.0001)
    tail=min(len(before),target)-int(left[-1])-1 if len(left) else min(len(before),target)
    head=int(right[0]) if len(right) else min(len(after),target)
    return max(0,target-tail-head)


def assemble(engine,asr,text,report=None,lang='japanese',*,tone='neutral',nuance=0,for_qq=False):
    parts=[]
    last=''
    chinese=lang=='chinese'
    if chinese:nuance=0
    for line in (phrases(text) if chinese else turns(text)):
        style=expression(line,'neutral' if chinese else tone)
        if chinese:style=subdued(style)
        raw=(mandarin_take(engine,asr,line,report) if chinese else
             best_take(engine,asr,line,report,tone=style))
        if last:
            space=round(RATE*pause(gap(last,line)+.017*nuance,style))
            if not chinese:space=_unfilled_pause(parts[-1][0],raw,space)
            if space:parts.append((np.zeros(space,np.float32),None))
        parts.append((raw,style))
        last=line
    if not parts:raise ValueError('empty voice note')
    x=np.concatenate([raw for raw,_ in parts])
    # Normalize before expression so that the common gain doesn't erase it.
    gain=min(.87/np.max(np.abs(x)),.122/np.sqrt(np.mean(x*x)))
    x=np.concatenate([shape(contour(raw*gain,style),style,nuance=nuance)
                      if style else raw for raw,style in parts])
    return _note_wav(x,for_qq)

def _note_wav(x,for_qq):
    # Validate the speech itself before adding any transport padding.
    if not .6*RATE<len(x)<48*RATE:raise ValueError('invalid duration')
    if for_qq:
        # Protect the first and last syllables once per note. Count only
        # existing zeros so even a faint breath stays inside the margins.
        def missing(edge):
            pos=np.flatnonzero(edge)
            return len(edge)-int(pos[0]) if pos.size else 0
        head=missing(x[:round(.15*RATE)])
        tail=missing(x[::-1][:round(.25*RATE)])
        # QQ's sender requires <48 s. Shorten only the extra silence.
        room=48*RATE-1-len(x)
        if head+tail>room:
            head=round(room*head/(head+tail))
            tail=room-head
        if head or tail:x=np.pad(x,(head,tail))
    buf=io.BytesIO()
    sf.write(buf,x,RATE,format='WAV',subtype='PCM_16')
    return buf.getvalue()

def render(text,lang='auto',*,for_qq=False):
    text=text.strip()
    if lang=='auto':lang=language(text)
    if lang not in ('japanese','chinese') or not 2<=len(text)<=148 or not re.search('[ぁ-ヿ一-鿿]',text):
        raise ValueError('expected short Chinese or Japanese speech')
    if re.search(r'LITE_SKIP|https?://|\[CQ:|[<>]',text,re.I):
        raise ValueError('not a spoken message')
    if lang=='chinese' and chosen_sample(text):
        path=HOME/'voice'/(ZH_DEFAULT+'.wav')
        clip=read_clip(path)
        return _note_wav(clip,for_qq) if for_qq else path.read_bytes()
    tone=os.environ.get('AME_NOTE_TONE','neutral')
    if tone not in VOICE_TONES:tone='neutral'
    # Notes are separate processes. Vary timing of verified Japanese takes,
    # never randomize the transcript filter or disturb the Mandarin preset.
    nuance=(secrets.randbelow(161)-80)/80 if lang=='japanese' else 0
    engine=VoiceEngine()
    engine.note=True
    engine.note_deadline=time.monotonic()+64
    try:return assemble(engine,Recognizer(),text,lang=lang,tone=tone,nuance=nuance,for_qq=for_qq)
    finally:engine.close()

if __name__=='__main__':
    sys.stdout.buffer.write(render(sys.stdin.buffer.read().decode('utf8'),for_qq=True))
