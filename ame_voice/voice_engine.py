"""Local OmniVoice synthesis. All application modes use the same inference host."""
import json,re,threading,time
import numpy as np
import soundfile as sf
from omni_link import ASSETS,HOME,REFS,exchange,required_voice_files,start_host,host_ready
VOICES=json.loads((HOME/'voice'/'voices.json').read_text(encoding='utf-8'))
ZH_DEFAULT='weary'
def chosen_sample(text):
    """Only the complete line may use the local Omni recording."""
    return text.strip()==VOICES[ZH_DEFAULT]['text']

def read_clip(path):
    data,sr=sf.read(path,dtype='float32')
    if (sr!=24000 or data.ndim!=1 or not 4800<=len(data)<=24000*30
            or not np.isfinite(data).all() or np.max(np.abs(data))<.01):
        raise ValueError('无效的语音片段：'+path.name)
    return data

def reference_path(voice):
    return ASSETS/'refs'/(VOICES[voice]['ref']+'.wav')

def request(payload,stop):
    until=payload.pop('_deadline',None)
    timeout=36 if until is None else min(36,until-time.monotonic())
    if timeout<=0:raise TimeoutError('本条语音已超时')
    raw=exchange(payload,stop,timeout=timeout)
    return np.frombuffer(raw,dtype='<f4') if raw is not None else None

def language(text):
    return 'japanese' if re.search('[ぁ-ヿ]',text) else 'chinese'

def phrases(text):
    text=re.sub(r'https?://\S+|[【\[].*?[\]】]|[*#_\x60<>]|[\U00010000-\U0010ffff]', '', text)
    text=text.replace('～','。').replace('~','。')
    for line in re.split(r'[\r\n]+',text):
        line=re.sub(r'\s+',' ',line).strip()
        if language(line)=='japanese':
            line=re.sub(r'[，、…]+','、',line).strip('、')
            line=re.sub(r'、([。！？?!])',r'\1',line)
        else:
            line=re.sub(r'[，…]+','，',line).strip('，')
            line=re.sub(r'，([。！？?!])',r'\1',line)
        while len(line)>46:
            pos=max([m.end() for m in re.finditer('[。？！?!，、；]',line[:46]) if m.end()>8] or [40])
            if re.search(r'\w',line[:pos]):yield line[:pos]
            line=line[pos:].strip()
        if re.search(r'\w',line):yield line if line[-1] in '。！？!?～.' else line+'。'



# Only references from the private anime selections. A Mandarin line, including
# a call translation, always uses the selected Mandarin reference.
_MOOD={'tired':'work+noel','sleepy':'work+noel','waking':'noel',
       'night':'noel+work','sulky':'shy+work','shy':'shy+work',
       'teasing':'noel+try','bright':'noel+try','soft':'noel+work','wistful':'noel+work',
       'firm':'noel+work','irritated':'work+noel','stern':'work+noel'}
class VoiceEngine:
    def __init__(self,device=None):
        if device not in (None,'cuda','cuda:0'):raise ValueError('OmniVoice 使用本机显卡')
        self.closed=False
        self.note=False
        self._last_audio=None
        self._phrase_deadline=None
    def reference(self,name):
        return REFS[VOICES[name]['ref']]
    def checked_phrase(self,*args):
        from voice_quality import play_checked
        # Limit checked phone speech, including any quality retry. A worker
        # unloads its weights after 58s idle and needs a longer cold start.
        now=time.monotonic()
        last=getattr(self,'_last_audio',None)
        warm=last is not None and now-last<50
        self._phrase_deadline=now+(10. if warm else 22.)
        try:return play_checked(self,*args)
        finally:self._phrase_deadline=None
    def say(self,text,emit,voice='close',lang='auto',stop=None,seed=187,temp=.62,icl=None,*,tone=None):
        # Preserve the panel and note interfaces. OmniVoice controls timbre via
        # voice prompts, seed and denoising, not autoregressive sampling knobs.
        if self.closed:raise RuntimeError('closed voice engine')
        stop=stop or threading.Event()
        if stop.is_set():return
        if lang=='auto':lang=language(text)
        code={'chinese':'zh','japanese':'ja'}[lang]
        if voice not in VOICES:raise ValueError('unknown voice')
        if code=='zh':
            ref='mandarin'
            denoise=True
        else:
            ref=_MOOD.get(tone,VOICES[voice]['ref'])
            if ref=='mandarin':ref='noel+work'
            denoise=tone not in ('soft','night','teasing','bright','wistful')
        payload=dict(op='say',text=text,ref=ref,lang=code,seed=int(seed),note=self.note,
                     denoise=denoise,pace=('normal' if code=='zh' else
                     'lingering' if tone in ('sleepy','tired','sulky','night') else 'casual'))
        if self.note:payload['_deadline']=getattr(self,'note_deadline',None)
        elif self._phrase_deadline is not None:
            cap=getattr(stop,'preview_deadline',None)
            payload['_deadline']=min(self._phrase_deadline,cap) if type(cap) in (float,int) else self._phrase_deadline
        x=request(payload,stop)
        if stop.is_set() or x is None:return
        if x.ndim!=1 or not 3000<len(x)<48*24000 or not np.isfinite(x).all():
            raise ValueError('语音合成出现非有限值或无效音频')
        self._last_audio=time.monotonic()
        for pos in range(0,len(x),5760):
            if stop.is_set():return
            emit(x[pos:pos+5760])
    def close(self):
        # This client does not own the shared GPU. Its host handles idle unloading.
        self.closed=True

if __name__=='__main__':
    import argparse
    arg=argparse.ArgumentParser()
    arg.add_argument('text')
    arg.add_argument('wav')
    arg.add_argument('--voice',choices=VOICES)
    arg.add_argument('--seed',type=int,default=187)
    arg.add_argument('--device')
    args=arg.parse_args()
    voice=VoiceEngine(args.device)
    try:
        chunks=[]
        for phrase in phrases(args.text):
            key=args.voice or (ZH_DEFAULT if language(phrase)=='chinese' else 'close')
            voice.say(phrase,chunks.append,key,seed=args.seed,temp=.63 if key==ZH_DEFAULT else .62)
            chunks.append(np.zeros(5200,dtype='float32'))
        x=np.concatenate(chunks)
        sf.write(args.wav,x*(.89/max(.01,np.max(abs(x)))),24000)
    finally:voice.close()
