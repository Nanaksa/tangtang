"""Bilingual delivery. Calls stream the first take; notes can audition alternatives."""
from dataclasses import dataclass
from collections import deque
import re
import unicodedata
import difflib
import numpy as np

RATE=24000

_LATIN=r'A-Za-z0-9_Ａ-Ｚａ-ｚ０-９'
_ADDRESS=re.compile(rf'(?<![{_LATIN}])(?:阿)?[PpＰｐ](?![{_LATIN}])')

def spoken_name(line):
    """Only on the Japanese synthesis copy. Preserve PC, ＰＳ５, VIP, etc."""
    return _ADDRESS.sub('ピー',line)

class Pacing:
    """Relative to this call only. Return delivery cues, never a mood label."""
    def __init__(self):
        self.baseline=deque(maxlen=8)
        self.kana=deque(maxlen=8)
        self.breaks=(deque(maxlen=8),deque(maxlen=8))
        self.register=(deque(maxlen=8),deque(maxlen=8))

    def observe(self,clip,text):
        # 20 ms frames from 16 kHz mono, before ASR auto gain. Ignore short
        # checks, leading/trailing VAD padding, clipping and near-silence.
        if not isinstance(clip,np.ndarray) or clip.ndim!=1 or not 16000<=len(clip)<=272000:return
        units=len(re.findall('[ぁ-ゖァ-ヺ一-鿿]',text))
        if units<5 or not np.isfinite(clip).all() or np.max(np.abs(clip))>=.99:return
        blocks=clip[:len(clip)//320*320].reshape(-1,320)
        rms=np.sqrt(np.mean(blocks*blocks,axis=1))
        level=float(np.percentile(rms,80))
        if level<.005:return
        voiced=np.flatnonzero(rms>level*.25)
        if len(voiced)<25:return
        duration=(voiced[-1]+1-voiced[0])*.02
        if duration<1. or not 1.5<=units/duration<=12:return
        current=(20*np.log10(level),units/duration)
        # Chinese characters and kana represent different amounts of speech.
        # Switching languages alone must not affect the relative pace.
        kana=bool(re.search('[ぁ-ゖァ-ヺ]',text))
        baseline=self.kana if kana else self.baseline
        gaps=self.breaks[kana]
        # Sample at most 18 short windows. Only a local median is retained,
        # never a waveform, a speaker identity or an emotion classification.
        pitches=pitch_track(clip,rate=16000,max_frames=18)
        reliable=pitches[np.isfinite(pitches)]
        register=self.register[kana]
        offset=0.
        if len(reliable)>=8:
            centre=float(np.median(reliable))
            if len(register)>=3:
                delta=12*np.log2(centre/np.median(register))
                if abs(delta)<8:offset=delta  # reject octave jumps
            register.append(centre)
        # Count only internal gaps flanked by sustained sound. Neither VAD
        # padding nor a click after a quiet tail is a hesitation.
        jumps=np.diff(voiced)-1
        cuts=np.flatnonzero(jumps>=8)
        sizes=np.diff(np.r_[-1,cuts,len(voiced)-1])
        pauses=jumps[cuts[(sizes[:-1]>=6)&(sizes[1:]>=6)]]
        quiet=float(pauses.sum()*.02/duration)
        typical=float(np.median(gaps)) if gaps else 0.
        gaps.append(quiet)
        previous=list(baseline)
        baseline.append(current)
        if len(previous)<3:return
        db,rate=np.median(previous,axis=0)
        # Do not interpret a sudden change in mic gain alone as emphasis.
        pause=bool(np.any(pauses>=12))
        if current[0]<db-6 and (current[1]<rate*.8 or pause):return 'gentle'
        # A new pattern of pauses needs independent support. Discount the
        # pauses themselves when comparing articulation speed.
        if (quiet>=typical+.09 and (pause or len(pauses)>=2)
                and (current[0]<db-3 or current[1]/(1-quiet)<rate*.8)):
            return 'gentle'
        if offset<-3 and current[0]<db-3 and current[1]<rate*.93:return 'gentle'
        if current[0]>db+4 and current[1]>rate*1.35 and not pause:return 'brief'
        if offset>3 and current[0]>db+3 and current[1]>rate*1.15 and not pause:return 'brief'

# (duration multiplier, amplitude multiplier, extra space between phrases)
SHAPES={'soft':(1.045,.92,.048),'bright':(.965,1.035,-.024),'dry':(.978,.965,-.014)}
SHAPES.update({'sleepy':(1.05,.91,.080),'shy':(1.028,.945,.095),'irritated':(.968,1.014,-.018)})
SHAPES.update({'sulky':(1.023,.985,.078),'teasing':(.986,1.,.018),
               'firm':(1.012,1.,.032),'stern':(.988,1.02,.010),
               'tired':(1.052,.945,.085),'waking':(1.046,.94,.096),
               'night':(1.028,.91,.059)})
VOICE_TONES=frozenset(SHAPES)|{'neutral'}
# Internal delivery only. This is not a new model tag or a new voice.
SHAPES['wistful']=(1.043,.94,.069)
# Keep emotional differences within the lower-energy Mandarin delivery.
SHAPES.update({'low':(1.057,.94,.074),'low_soft':(1.064,.88,.105),
               'low_bright':(1.023,.98,.025),'low_dry':(1.036,.91,.045)})

def subdued(tone):
    if tone in ('tired','waking','night','wistful'):return 'low_soft'
    if tone in ('sulky','stern'):return 'low_dry'
    return {'soft':'low_soft','bright':'low_bright','dry':'low_dry',
            'sleepy':'low_soft','shy':'low_soft','irritated':'low_dry'}.get(tone,'low')

# 別に can be dismissive on its own. Do not confuse it with 色別に, 特別に, 個別に.
DISMISSIVE=re.compile(r'(?<![一-鿿々])別に|あっそ|ふーん|しつこい')
DELIGHT=re.compile(r'(?<![一-鿿ぁ-ヿ])やった(?=[！!、。ー]|$)|(?:うれし|嬉し)い(?!って言われ)|よっしゃ|見つけた[！!]|太好了|过关了|好开心|找到了！')
# Only the speaker's admission, not a question about P or a quotation.
_ADMISSION=re.compile(
    r'(?:^|[。…、！？!?\s])(?:(?:あたし|私)(?:は|も)?|ほんとは|本当は|ただ|(?:少し|ちょっと)(?:だけ)?|なんか|やっぱり|ほんの|、){0,4}'
    r'(?:寂し|さびし|淋し|悲し|心細)(?:かった|い)(?:だけ)?(?:んだ(?:けど)?|かも|ってば|の)?[よなねし]?[。…\s]*$')
_SULK=re.compile(
    r'ずいぶん(?:と)?[、… ]*早い(?:ね|じゃん)|(?<![一-鿿々])別に[、… ]*(?:待って(?:たわけじゃ|ない)|怒って(?:なんか)?ない(?:し|けど|って))|'
    r'待ちくたびれ|やっと[、… ]*(?:あたし|私)(?:のこと)?(?:を)?思い出し(?:たんだ|てくれた)')

def expression(text,carried='neutral'):
    if not isinstance(carried,str) or carried not in VOICE_TONES:carried='neutral'
    if carried=='soft' or re.search('ごめん|おやすみ|無理し|大丈夫|しんどい|お疲れ|そばに|对不起|别硬撑|慢慢说|辛苦了|晚安|我在听|别着急',text):
        return 'soft'
    if re.search('(?:あたし|今|さっき|いま)(?:は|、)?(?:やっと)?(?:起きたばかり|起きたとこ|目が覚めた)|まだ寝ぼけて',text) and not text.endswith(('?','？')):return 'waking'
    if re.search('寝起き|起きたばっか|起きたところ|まだ眠い|眠くなって|眠くて|寝ぼけ|声小さめ|もう眠い',text):return 'sleepy'
    if re.search('もうへとへと|くたくた|体が重い|頭がぼんやり|あたし(?:も|は)?疲れた|今日はもう疲れた',text) and not text.endswith(('?','？')):return 'tired'
    if re.search('照れ(?:る|て|ちゃ)|恥ずかし|そんなこと言われたら|見ないでよ',text):return 'shy'
    if re.search('いい加減にして|むかつく|腹立つ|イラッとする|しつこいって',text):return 'irritated'
    if _SULK.search(text):return 'sulky'
    if _ADMISSION.search(text):return 'wistful'
    if re.search('本気でやめて|二度と言わないで|もう言わないでってば|それ以上はやめて',text):return 'stern'
    if not text.rstrip('。…').endswith(('?','？')) and re.search(
            'あたしが決めた|もう決めた|譲れない|そこは譲らない|ちゃんと約束する|自分で決める|気持ちは変わらない',text):return 'firm'
    if carried in ('sulky','teasing','firm','stern','irritated','shy'):return carried
    if re.search('からかっただけ|冗談だよ|変なところで真面目|なかなかやるじゃん',text):return 'teasing'
    if DELIGHT.search(text):return 'bright'
    if DISMISSIVE.search(text) or re.search('少来|才没有|懒得理|烦死了',text):return 'dry'
    return carried

# A gentle phrase-level envelope over the voiced region. Preserve pitch, timing,
# breaths and stop consonants. Never normalize each packet independently.
_CURVES={
    'sulky':(1.,1.046,.975,1.025,.885), 'teasing':(.98,1.03,1.,1.045,.99),
    'wistful':(.945,.965,.998,.946,.90), 'dry':(.995,1.012,.99,.965,.94),
    'irritated':(1.018,1.028,1.,.963,.932),
    'firm':(.98,1.,1.018,1.022,1.), 'stern':(1.04,1.02,1.,.98,.945),
    'tired':(1.,.98,.96,.925,.89), 'sleepy':(.97,.98,.96,.94,.90),
    'waking':(.86,.92,.985,1.,.97), 'night':(.97,.99,.975,.96,.935),
    'shy':(.94,1.,.99,.94,.905), 'soft':(.96,1.,1.,.98,.955)}

# A real break already present in the synthesized take is the only place
# where we vary the restart. Never insert breath samples, music or silence.
_RESTART={'shy':(.94,.975),'soft':(.97,.98),'night':(.955,.975),
          'sleepy':(.94,.96),'tired':(.93,.96),'wistful':(.93,.98),
          'waking':(.96,1.),'sulky':(.95,1.028),'teasing':(.99,1.04),
          'firm':(.99,1.025),'stern':(.97,1.015),'irritated':(.99,1.025)}

def _onsets(x,levels,tone):
    """Subtle phrase-level accents around up to two genuine internal pauses."""
    if tone not in _RESTART or len(x)<RATE*.75:return
    hop=RATE//100
    blocks=x[:len(x)//hop*hop].reshape(-1,hop)
    energy=np.sqrt(np.mean(np.square(blocks),axis=1))
    reference=float(np.percentile(energy,80))
    if reference<.012:return
    active=np.flatnonzero(energy>max(.004,.14*reference))
    if active.size<30:return
    left,right=_RESTART[tone]
    ends=np.flatnonzero(np.diff(active)>=10)
    previous=-100
    for i in ends:
        a,b=int(active[i]),int(active[i+1])
        if a-previous<25 or b-a>75:continue
        if i<7 or i+8>=len(active) or active[i-7]<a-13 or active[i+8]>b+13:continue
        lo=max(0,(a-11)*hop)
        hi=min(len(x),(b+17)*hop)
        # Keep the actual gap and any quiet phonemes intact. Blend the gain
        # in and out away from the edges, even at a codec block boundary.
        pts=np.array([lo,(a-3)*hop,(a+1)*hop,b*hop,(b+4)*hop,hi-1])
        if np.any(np.diff(pts)<=0):continue
        levels[lo:hi]*=np.interp(np.arange(lo,hi),pts,[1.,left,1.,1.,right,1.])
        if previous>=0:break
        previous=b

def contour(x,tone):
    points=_CURVES.get(tone)
    if not points or len(x)<RATE//4:return x
    voiced=np.flatnonzero(np.abs(x)>.009)
    if len(voiced)<2:return x
    levels=np.interp(np.arange(len(x)),np.linspace(voiced[0],voiced[-1],len(points)),points)
    _onsets(x,levels,tone)
    return np.clip(x*levels,-.98,.98).astype(np.float32)

def pause(base,tone):
    return max(.08,min(.4,base+SHAPES.get(tone,(1,1,0))[2]))

def shape(x,tone,*,slow=False,nuance=0):
    """Pitch-preserving overlap-add on a single 24 kHz packet, without buffering turns."""
    if not len(x) or (not slow and tone not in SHAPES and not nuance):return x
    # Explicit slow replay is independent of the small emotional adjustments.
    scale,gain,_=(1.21,1.,0.) if slow else SHAPES.get(tone,(1.,1.,0.))
    if nuance and not slow:
        shift=max(-1.,min(1.,nuance))
        scale+=.012*shift
        gain*=1.-.022*shift
    # Find a similar neighbouring period every ~180 ms. Copy packet edges intact
    # and avoid splicing weak matches (noise, plosives and unvoiced consonants).
    pieces=[]
    start=0
    n=len(x)
    width=360
    blocks=max(1,round(n/4320))
    if n>=2160 or (slow and n>=1920):
        window=np.linspace(0.,1.,width,dtype=np.float32)
        step=round(abs(scale-1)*n/blocks)
        for block in range(blocks if step>=3 else 0):
            pos=round((block+.5)*n/blocks)-width//2
            shift=-step if scale>1 else step
            radius=min(76,round(.45*step))
            lo=pos+shift-radius
            anchor=x[pos:pos+width]
            region=x[lo:lo+width+2*radius]
            power=np.cumsum(np.r_[0.,region*region],dtype=np.float64)
            dots=np.correlate(region,anchor,'valid')
            energy=(power[width:]-power[:-width])*np.dot(anchor,anchor)
            scores=dots/np.sqrt(energy+1e-10)
            index=int(np.argmax(scores-.07*np.abs(np.arange(len(scores))-radius)/radius))
            if scores[index]<.48:continue
            match=lo+index
            pieces.extend((x[start:pos],anchor*(1-window)+x[match:match+width]*window))
            start=match+width
    y=np.concatenate([*pieces,x[start:]]) if pieces else x
    return np.clip(y*gain,-.98,.98).astype(np.float32,copy=False)

@dataclass(frozen=True)
class Take:
    voice: str
    seed: int
    temp: float

IDLE=Take('idle',187,.78)
DRY=Take('wry',87,.78)
LOW=Take('close',187,.79)
SOFT=Take('calm',187,.74)
LIGHT=Take('reply',87,.78)

def varied_take(session,line,tone,take):
    """A short, volatile history per call. No words or timing data written to disk."""
    history=getattr(session,'_delivery_history',None)
    if history is None:history=session._delivery_history=deque(maxlen=10)
    key=hash((normalize(line),tone,take.voice))
    previous=next((i for k,i in reversed(history) if k==key),-1)
    idx=(previous+1)%3
    history.append((key,idx))
    if idx==0:return take.seed,take.temp
    # Keep the same reference and decoding limits. Never randomize a replay.
    pool=[s for s in (87,187,1024) if s!=take.seed]
    return pool[idx-1],round(take.temp-(.015 if idx==1 else .028),3)

def delivery(text,tone=None):
    # Several presets share the same OmniVoice prompt. Avoid duplicate takes.
    mode,takes=_delivery(text,tone)
    used=set()
    unique=[]
    for take in takes:
        seed=take.seed
        if seed in used:seed=next(s for s in (87,187,17) if s not in used)
        used.add(seed)
        unique.append(Take(take.voice,seed,take.temp))
    return mode,tuple(unique)

def _delivery(text,tone=None):
    t=text.strip()
    if tone is None:tone=expression(t)
    if re.match(r'^(?:うん、?)?(?:ちゃんと)?(?:聞こえてる|聞こえてるよ|聞いてる)(?:から|よ|[。！、]|$)',t):
        return 'gentle',(SOFT,LOW,IDLE)
    if tone=='sulky':return 'dry',(DRY,SOFT,IDLE)
    if tone=='teasing':return 'pleased',(DRY,LIGHT,IDLE)
    if tone=='firm':return 'casual',(SOFT,IDLE,LOW)
    if tone in ('stern','irritated'):return 'dry',(IDLE,DRY,SOFT)
    if tone=='waking':return 'gentle',(Take('calm',187,.73),IDLE,LOW)
    if tone=='tired':return 'gentle',(LOW,SOFT,IDLE)
    if tone=='night':return 'gentle',(SOFT,LOW,IDLE)
    if tone=='sleepy':return 'gentle',(Take('calm',17,.74),IDLE,LOW)
    if tone in ('soft','shy','wistful'):return 'gentle',(SOFT,IDLE,LOW)
    if tone=='bright':return 'pleased',(LIGHT,DRY,IDLE)
    if tone=='dry':return 'dry',((IDLE,DRY,SOFT) if 'だけ' in t else (DRY,IDLE,SOFT))
    if expression(t) in ('shy','sleepy') or re.search(r'ごめん|寂し|さびし|つらい|無理し|おやすみ|そばに|大丈夫|お疲れ|泣い|眠れ|しんど|心配',t):
        return 'gentle',(SOFT,IDLE,LOW)
    if DISMISSIVE.search(t) or re.search(r'誰と|へえ|ずるい|むかつ|イラッ|なんで|腹立|しつこ|いい加減|怒って',t):
        return 'dry',((IDLE,DRY,SOFT) if 'だけ' in t else (DRY,IDLE,SOFT))
    if DELIGHT.search(t) or re.search(r'できたよ|すごい[！!]|最高[！!]|見てよ|勝った[！!]',t):
        return 'pleased',(LIGHT,DRY,IDLE)
    if re.search(r'[？?]|かな[。…]*$|もしもし',t):
        return 'question',(IDLE,DRY,SOFT)
    if len(t)<12:return 'short',(SOFT,DRY,IDLE)
    return 'casual',(IDLE,DRY,SOFT)

def turns(text,limit=76):
    """Retain ellipses and sentence context. Only split long turns at phrase boundaries."""
    text=re.sub(r'https?://\S+|[【\[].*?[\]】]|[*#_\x60<>]|[\U00010000-\U0010ffff]','',text)
    lines=[]
    for line in text.splitlines():
        line=re.sub(r'[\t ]+',' ',line.strip().replace('，','、'))
        line=re.sub(r'…+|\.{2,}','…',line)
        line=re.sub(r'([！？?!。、])\1+',r'\1',line)
        line=re.sub(r'[〜～~]+$',r'。',line)
        if not re.search(r'\w',line):continue
        if line[-1] not in '！？?!。…、.':line+='。'
        lines.append(line)
    text=''.join(lines)
    while len(text)>limit:
        hits=[m.end() for m in re.finditer(r'[。！？!?]',text[:limit]) if m.end()>12]
        if not hits:hits=[m.end() for m in re.finditer(r'[、… ]',text[:limit]) if m.end()>12]
        end=hits[-1] if hits else limit
        if len(text)-end<6 and len(hits)>1:end=hits[-2]
        part=text[:end].strip()
        if re.search(r'\w',part):yield part
        text=text[end:].strip()
    if re.search(r'\w',text):yield text

_PAIR={'「':'」','『':'』','“':'”','"':'"','（':'）','(':')'}

def _call_blocks(text,limit=36):
    """Split only outside quotes where possible, with room for a spoken tail."""
    for line in turns(text,limit=max(limit,len(text)*2+8)):
        while len(line)>limit:
            stack=[]
            outer=[]
            stops=[]
            soft=[]
            for i,ch in enumerate(line[:limit],1):
                if stack and stack[-1]==ch:stack.pop()
                elif ch in _PAIR:stack.append(_PAIR[ch])
                if stack or i<8 or len(line)-i<7:continue
                if line[i] in '、。！？!?…」』”）)':continue
                outer.append(i)
                if ch in '。！？!?':stops.append(i)
                elif ch in '、… ':soft.append(i)
            # Prefer complete thoughts, then a comma, then a safe hard
            # boundary. Never feed a one-character remainder to the codec.
            choices=stops or soft or outer
            index=choices[-1] if choices else min(limit,len(line)-7)
            part=line[:index].strip()
            if re.search(r'\w',part):yield part
            line=line[index:].strip()
        if re.search(r'\w',line):yield line

def call_turns(text):
    """Get a complete thought playing while the next one is being checked.

    Avoid tiny isolated fillers, quoted clauses and splitting a name from
    its sentence. Keep the existing cap for long runs with no punctuation.
    """
    for line in _call_blocks(text):
        if len(line)>=18 and not re.search(r'[「」『』“”"（）()]',line):
            for m in re.finditer('[。！？!?…]',line):
                lead,tail=line[:m.end()].strip(),line[m.end():].strip()
                if (len(lead)>=8 and len(tail)>=7 and re.match(r'\w',tail)
                        and re.search('[ぁ-ゖァ-ヺ]',lead) and re.search('[ぁ-ゖァ-ヺ]',tail)):
                    yield lead
                    line=tail
                    break
            else:
                # A long single sentence can begin playing at a genuine
                # clause boundary. Short interjections stay with their reply.
                if len(line)>=28:
                    m=re.match(r'^([^。！？!?…、]{7,15}(?:けれど|だけど|だし|だから|から|けど|のに|たら|なくて)、)(.{9,})$',line)
                    if m and all(re.search('[ぁ-ゖァ-ヺ]',v) for v in m.groups()):
                        yield m[1]
                        line=m[2]
        yield line

def gap(previous,following):
    # Read sentence boundaries, never rewrite the line or retune the model.
    if previous.endswith(('あのね、','えっと、','そのね、','ほんとは、','本当は、')):
        return .155
    if previous.endswith(('けど、','のに、','けれど、','なくて、')):return .16
    if previous.endswith(('、',',','，')):return .095
    if previous.endswith('…') or following.startswith('…'):return .39
    if previous.endswith(('？','?')):return .31
    if following.startswith(('いや、','ううん、','っていうか、','違う、','や、やっぱり')):return .265
    if following.startswith(('ほんとはね','本当はね','やっぱり、','なんてね','嘘だよ')):
        return .3
    return .18 if following.startswith(('でも','だけど','で、','だから','それで、','あとね、')) else .245

def tidy(x):
    if not np.isfinite(x).all() or not len(x) or np.max(abs(x))<.01:raise ValueError('empty speech')
    # Preserve breaths and quiet consonants at either edge.
    pos=np.flatnonzero(abs(x)>max(.0025,np.max(abs(x))*.005))
    x=x[max(0,pos[0]-2400):pos[-1]+4100].copy()
    if len(x)<RATE*.19:raise ValueError('clipped speech')
    x[:120]*=np.linspace(0.,1.,120)
    x[-180:]*=np.linspace(1.,0.,180)
    return x

def pitch_track(x,*,rate=RATE,max_frames=None):
    """Pitch in voiced frames, with a robust short-window normalized autocorrelation."""
    step=240
    if len(x)<960:return np.zeros(0)
    frames=np.lib.stride_tricks.sliding_window_view(x,960)[::step]
    if max_frames and len(frames)>max_frames:
        frames=frames[np.linspace(0,len(frames)-1,max_frames,dtype=int)]
    frames=frames.astype('float64')
    frames-=frames.mean(axis=1,keepdims=True)
    energy=np.mean(frames**2,axis=1)
    indices=np.flatnonzero(energy>max(.000035,energy.max()*.002))
    track=np.full(len(frames),np.nan)
    for start in range(0,len(indices),160):
        idx=indices[start:start+160]
        f=frames[idx]
        c=np.fft.irfft(abs(np.fft.rfft(f,2048))**2,2048)[:,:241]
        u=np.cumsum(f*f,1)[:,-241:][:,::-1]
        v=np.cumsum(f[:,::-1]**2,1)[:,-241:][:,::-1]
        d=2*c/(u+v+1.e-12)
        local=(d[:,1:-1]>d[:,:-2]) & (d[:,1:-1]>d[:,2:])
        local[:,:int(56*rate/RATE)]=False
        peaks=np.where(local,d[:,1:-1],0)
        ok=(peaks>=.64)&(peaks>=.935*peaks.max(1,keepdims=True))
        valid=ok.any(1)
        track[idx[valid]]=rate/(1+np.argmax(ok[valid],axis=1))
    return track

def normalize(text):
    text=re.sub(r'[\W_]+','',unicodedata.normalize('NFKC',text)).lower()
    for x,y in [('あたし','私'),('わたし','私'),('ねー','ねえ'),('ねぇ','ねえ'),('ばっかり','ばかり'),('いう','言う'),('いい','良い'),('だいじょうぶ','大丈夫'),('おこって','怒って')]:
        text=text.replace(x,y)
    return text

def evaluate(audio,expected,heard,lang,mode,order):
    source,target=normalize(expected),normalize(heard)
    match=difflib.SequenceMatcher(None,source,target,autojunk=False).ratio()
    pitch=pitch_track(audio)
    voiced=pitch[np.isfinite(pitch)]
    if len(voiced)<6 or not target:return None
    low,mid,high=np.percentile(voiced,[10,50,90])
    span=12*np.log2(high/low)
    # Reward local movement rather than one pitch jump across a whole line.
    contours=[]
    for j in range(0,len(pitch),30):
        notes=pitch[j:j+48]
        notes=notes[np.isfinite(notes)]
        if len(notes)>=12:
            q1,q2=np.percentile(notes,[15,85])
            contours.append(12*np.log2(q2/q1))
    movement=float(np.median(contours)) if contours else 0.
    tail=voiced[-min(39,len(voiced)):]
    rise=12*np.log2(np.median(tail[-7:])/np.median(tail[:7]))
    duration=len(audio)/RATE
    rate=len(source)/duration
    goal={'gentle':4.6,'dry':5.5,'question':6.2,'pleased':6.0,'short':4.8}.get(mode,5.8)
    # Rank the original takes before applying small changes to timing and gain.
    score=6*match-.22*abs(span-goal)-.045*abs(mid-224)-.52*order
    score+=.72*min(movement,3.15)
    score-=.07*max(0,high-300)+.08*max(0,155-low)
    score-=.42*max(0,3.25-rate,rate-7.8)
    if expected.endswith(('？','?')):score+=.36*np.clip(rise,-1.,1.6)
    elif mode in ('gentle','dry'):score-=.15*np.clip(rise,-1.,2.)
    if lang!='japanese':score-=1.0
    if mid<165 or mid>282 or match<.5:score-=8
    return dict(score=round(float(score),3),match=round(match,3),f0=[round(float(y),1) for y in (low,mid,high)],
                span=round(float(span),2),local=round(movement,2),tail=round(float(rise),2),seconds=round(duration,2))
