"""Inspect one generated phrase before releasing it to the phone. Never persist PCM."""
import numpy as np
from prosody import contour

RATE=24000

def defect(chunks,text):
    if not chunks:return 'silent'
    x=np.concatenate(chunks)
    if not np.isfinite(x).all():return 'invalid'
    # Retain the phone duration budget to reject looping or incomplete takes.
    limit=min(420,max(84,len(text)*7+36))*1920
    if len(x)>=limit-96:return 'limit'
    active=np.flatnonzero(np.abs(x)>.008)
    if len(active)<160:return 'silent'
    if active[-1]-active[0]<RATE*.095:return 'short'
    if len(x)>RATE*2 and np.max(np.diff(active))>RATE*1.65:return 'gap'
    if len(x)>RATE*2 and (active[0]>RATE*1.4 or len(x)-active[-1]>RATE*1.8):return 'gap'
    return ''

def packets(chunks,tone='neutral'):
    """Shape short codec frames together after validation, at no extra wait.

    Bound only digital padding. Keep natural pauses inside the phrase,
    breath and quiet consonants. Output still checks cancellation per block.
    """
    x=contour(np.concatenate(chunks),tone)
    active=np.flatnonzero(np.abs(x)>.0001)
    if not len(active):return
    start=max(0,active[0]-round(.075*RATE))
    end=min(len(x),active[-1]+1+round(.12*RATE))
    # Single 80 ms codec frames are too short for pitch-preserving pacing.
    width=len(x) if len(chunks)==1 else 5760
    for pos in range(start,end,width):
        yield x[pos:min(end,pos+width)]


def play_checked(engine,spoken,emit,voice,lang,interrupt,seed,temp,icl,post,tone='neutral'):
    for attempt in range(2):
        if interrupt.is_set():return False
        chunks=[]
        try:
            engine.say(spoken,chunks.append,voice,lang=lang,stop=interrupt,
                       seed=seed if not attempt else seed+997,
                       temp=temp if not attempt else min(.65,temp),icl=icl,tone=tone)
            if interrupt.is_set():return False
            issue=defect(chunks,spoken)
        except (OSError,EOFError,RuntimeError) as exc:
            # A failed synthesis must not tear down a healthy audio device.
            if not interrupt.is_set():post('status','本轮合成不可用 '+type(exc).__name__)
            return False
        except ValueError as exc:
            if '非有限' not in str(exc):raise
            issue='invalid'
        if issue:
            if interrupt.is_set():return False
            post('status',('语音片段重试 ' if not attempt else '语音片段丢弃 ')+issue)
            continue
        for block in packets(chunks,tone):
            if interrupt.is_set():return False
            emit(block)
        return True
    return False
