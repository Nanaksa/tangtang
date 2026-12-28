"""ASR and voice activity detection for the selected Windows process tree."""
from collections import deque
import os,re,time,ctypes,subprocess,threading
from pathlib import Path
import numpy as np
import psutil,soxr

BASE=Path(__file__).resolve().parent

def root_qq(pid):
    p=psutil.Process(pid)
    if p.name().lower()!='qq.exe':raise ValueError('请选中已接通的电脑版 QQ 通话窗口')
    while True:
        parent=p.parent()
        if not parent or parent.name().lower()!='qq.exe':break
        p=parent
    return p

def focused():
    user=ctypes.windll.user32
    handle=user.GetForegroundWindow()
    pid=ctypes.c_ulong()
    user.GetWindowThreadProcessId(handle,ctypes.byref(pid))
    if not pid.value:raise ValueError('未找到前台窗口')
    root=root_qq(pid.value)
    return root.pid,root.create_time(),handle

def still_valid(selection):
    if not selection:return False
    pid,started,handle=selection
    try:
        owner=ctypes.c_ulong()
        ctypes.windll.user32.GetWindowThreadProcessId(handle,ctypes.byref(owner))
        if not owner.value:return False
        p=root_qq(owner.value)
        return p.pid==pid and p.create_time()==started
    except (psutil.Error,ValueError):return False

def speech_detector(silence=None):
    import sherpa_onnx
    cfg=sherpa_onnx.VadModelConfig()
    cfg.silero_vad.model=str(BASE/'asr/silero_vad.onnx')
    cfg.silero_vad.threshold=.36
    cfg.silero_vad.min_speech_duration=.128
    if silence is not None:cfg.silero_vad.min_silence_duration=silence
    return sherpa_onnx.VoiceActivityDetector(cfg,buffer_size_in_seconds=25)

class InterruptDetector:
    """Independent VAD for 20 ms QQ receive blocks. Local playback is never a source."""
    def __init__(self):
        self.vad=speech_detector()
        self.notified=False
    def check(self,segment):
        if not segment.frames:
            self.notified=False
            return False
        # Never raise a barge-in for fewer frames than Segmenter can hand to ASR.
        if self.notified or segment.active<MIN_VOICE_FRAMES or segment.silence or (segment.active-MIN_VOICE_FRAMES)%4:return False
        audio=soxr.resample(np.concatenate(segment.frames[-30:]),48000,16000)
        self.vad.reset()
        for i in range(0,len(audio)-511,512):
            self.vad.accept_waveform(audio[i:i+512])
            if self.vad.is_speech_detected() or not self.vad.empty():
                self.notified=True
                return True
        return False

_NON_SPEECH=re.compile(r'<\|(?:nospeech|bgm|music|noise|applause|laughter|cry)\|>',re.I)

def _noise(result):
    # sherpa-onnx 2 returns the event separately; older builds embed tags.
    return _NON_SPEECH.search(result.text) or _NON_SPEECH.search(getattr(result,'event','') or '')

def _confirm_noisy_request(result,x,decode):
    """Only a clean second reading may rescue a short BGM-labelled request.

    This is a narrow ASR exception, not an intent router. Keep the original
    text. The session still decides what, if anything, should be translated.
    """
    if len(x)>40000:return False
    events=_NON_SPEECH.findall(result.text+' '+(getattr(result,'event','') or ''))
    if not events or any(e.lower() not in ('<|noise|>','<|bgm|>','<|music|>') for e in events):
        return False
    def compact(r):
        plain=re.sub(r'<\|.*?\|>','',r.text)
        return re.sub(r'[\s，,。.!！?？、]+','',plain).replace('聽','听').replace('沒','没')
    key=compact(result)
    if key not in ('听不懂','没听懂','我听不懂','我没听懂'):return False
    try:
        alt=decode(np.pad(x,(480,960)))
        lang=getattr(alt,'lang','')
        return (not _noise(alt) and (lang in ('zh','<|zh|>') or (not lang and '<|zh|>' in alt.text))
                and compact(alt)==key)
    except (ValueError,RuntimeError,TypeError,AttributeError):
        return False

def _japanese(result):
    return getattr(result,'lang','') in ('ja','<|ja|>')

# A kana character next to kanji is normal. Only flag specific discontinuities
# and never relabel a Mandarin clause, a name in Latin letters or a command.
_KANA=re.compile('[ぁ-ゖァ-ヺ]')
_MANDARIN=re.compile('[你您吗呢啊吧呀们这说么听请别还让为给]')
_PROTECTED=re.compile(
    '翻[訳译譯]|意思|听|聽|中文|普通话|日[本语]|中国[語语]|陪|睡|醒|模式|结束|继续|换|切[り替]|'
    'おはよう|おやすみ|起き|寝|眠|やめ|やって|もう一|意味|[A-Za-z0-9０-９]')
_POLARITY=re.compile('ない|なく|ぬ|ません|だめ|嫌|違|禁止|やだ|なかった|ずに|無|[不没別别否]')

def _changed_intent(line,retry):
    return (_POLARITY.findall(line)!=_POLARITY.findall(retry)
            or _PROTECTED.findall(line)!=_PROTECTED.findall(retry)
            or bool(re.search('[?？]',line))!=bool(re.search('[?？]',retry)))

def _suspect(line):
    """This is a retry trigger, not a transcript confidence score."""
    if not _KANA.search(line) or _PROTECTED.search(line):return False
    return bool(re.search('[가-힣�]|[ァ-ヺ][一-鿿]{2,3}[ぁ-ゖ]',line)
                or _MANDARIN.search(line))

def _verify_japanese(result,line,x,decode):
    """Shift the feature window on a copy, without a second ASR model.

    A script mismatch alone cannot distinguish intentional bilingual speech
    from ASR corruption. Require agreement on the Japanese context and reject
    changes to commands, questions, polarity and plausible Chinese clauses.
    """
    from difflib import SequenceMatcher
    try:
        alt=decode(np.pad(x,(480,960)))
        if _noise(alt) or not _japanese(alt):return line
        retry=re.sub(r'<\|.*?\|>','',alt.text).strip()
        before,after=(re.sub(r'[\W_]+','',s) for s in (line,retry))
        if (not re.fullmatch('[ぁ-ゖァ-ヺー一-鿿々]+',after)
                or _PROTECTED.search(retry) or _suspect(retry)
                or before==after or abs(len(before)-len(after))>2
                or len(_KANA.findall(after))<3 or len(_KANA.findall(before))<2
                or _changed_intent(line,retry)):return line
        # No overwriting code-switches. In particular do not erase a caller's
        # clear Chinese words just because a second pass returned Japanese.
        if _MANDARIN.search(before):
            if not _japanese(result) or len(_MANDARIN.findall(before))>1:return line
            pos=_MANDARIN.search(line).start()
            if pos==0 or not _KANA.match(line,pos-1) or not _KANA.match(line,pos+1):return line
        match=SequenceMatcher(None,before,after,autojunk=False)
        if sum(b.size for b in match.get_matching_blocks())<max(3,len(before)-2,len(after)-2):return line
        if len([op for op in match.get_opcodes() if op[0]!='equal'])!=1:return line
        # Prefer restored kana to a foreign token, not one arbitrary kanji to
        # another. Keep both end anchors for ambiguous all-Japanese fragments.
        if not re.search('[가-힣�]',line) and not _MANDARIN.search(before):
            if before[0]!=after[0] or before[-1]!=after[-1]:return line
            if len(_KANA.findall(after))<=len(_KANA.findall(before)):return line
        return retry
    except (ValueError,RuntimeError,TypeError,AttributeError):
        return line

def _repair_gap(result,line,x,decode):
    """One bounded second read only when Japanese tokens look incomplete."""
    if len(x)>96000 or not _japanese(result) or not re.search('[ぁ-ゖァ-ヺ]',line):return line
    # A kana address can make the ASR label a Mandarin control as Japanese.
    # Even one syllable added after the request can break full-line routing.
    if re.search(r'[A-Za-z0-9０-９听聽]|意思|翻[译譯訳]',line):return line
    stamps=getattr(result,'timestamps',())
    if len(stamps)<4:return line
    index=int(np.argmax(np.diff(stamps)))
    start,end=stamps[index:index+2]
    gap=end-start
    clipped=line.startswith(('？','、','。','！','?','!'))
    if not clipped:
        if not (.55<=gap and 0<=start<end<=len(x)/16000):return line
        # A natural silence between words is not a missing token. After
        # excluding their edges require at least 40 ms of acoustic evidence.
        middle=x[round(start*16000)+2880:round(end*16000)-960]
        frames=middle[:len(middle)//320*320].reshape(-1,320)
        if np.count_nonzero(np.mean(frames*frames,axis=1)>.02**2)<2:return line
    # Shift acoustic frame alignment on the ASR copy, never on played audio.
    # A very long gap may conceal a short syllable. Give it slightly more frames.
    rate=17000 if gap>.80 and not clipped else 14400
    try:
        alt=decode(soxr.resample(x,16000,rate))
        if _noise(alt) or not _japanese(alt):return line
        retry=re.sub(r'<\|.*?\|>','',alt.text).strip()
        before,after=(re.sub(r'[\W_]+','',s) for s in (line,retry))
        if not (len(before)>=5 and len(before)<len(after)<=len(before)+2):return line
        if not re.fullmatch('[ぁ-ゖァ-ヺー一-鿿々]+',after):return line
        if _changed_intent(line,retry):return line
        # Require almost the entire original utterance, in order. Do not
        # manufacture words, transliterate names, or rewrite a shorter reading.
        from difflib import SequenceMatcher
        match=SequenceMatcher(None,before,after,autojunk=False)
        if (sum(block.size for block in match.get_matching_blocks())>=len(before)-1
                and sum(op[0]!='equal' for op in match.get_opcodes())==1):
            return retry
    except (ValueError,RuntimeError,TypeError,AttributeError):
        pass
    return line

def recover_term(result,line,x,decode):
    """Try the term alone when a Chinese question ending biases the ASR language."""
    tail=re.search(r'(?:是)?(?:什[么麼]|啥)意思[呀啊呢吗嗎？?。！! ]*$',line)
    if not tail or not 0<tail.start()<=64:return line
    prefix=line[:tail.start()].strip(' ，,。！？!?、：「」“”')
    if not prefix or re.search(r'你|他|她|这|那|听|聽|翻译|说|刚才|我想',prefix):return line
    # An ordinary Chinese definition question is not a signal to relabel
    # the caller's speech. Require evidence of mixed scripts or broken syllables.
    mixed=re.search('[ぁ-ゖァ-ヺ가-힣]',prefix) or (
            re.search('[A-Za-z]',prefix) and (re.search('[一-鿿]',prefix) or len(prefix.split())>=3))
    try:
        # SenseVoice exposes per-token start times. Never guess a cut by duration.
        tokens=result.tokens
        start='是' if tail[0].startswith('是') else tail[0][0]
        idx=next(i for i in reversed(range(len(tokens))) if tokens[i].strip()==start)
        if not mixed:
            # A stand-alone quoted phrase may have been rendered entirely in
            # kanji by the Mandarin tail. Require both a clear gap and fresh
            # Japanese evidence in the isolated automatic decode.
            if (idx<3 or not re.fullmatch('[一-鿿]{3,12}',prefix)
                    or result.timestamps[idx]-result.timestamps[idx-1]<.65):return line
        pos=round(16000*result.timestamps[idx])
        if not 4800<=pos<min(len(x),16000*6):return line
        isolated=decode(x[:pos])
        raw=isolated.text
        if not isinstance(raw,str) or _noise(isolated):return line
        if not mixed and (not _japanese(isolated) or len(re.findall('[ぁ-ゖァ-ヺ]',raw))<3):return line
        term=re.sub(r'<\|.*?\|>','',raw).strip(' ，,。！？!?、：「」“”')
        term=re.sub(r'\s+','',term)
        if (not re.fullmatch('[ぁ-ゖァ-ヺー一-鿿々]{2,48}',term)
                or not re.search('[ぁ-ゖァ-ヺ]',term)
                or re.search('你|吗|们|听|说|这|什么|意思|翻译',term)):return line
        # Never replace a clear Japanese reading with a conflicting re-decode.
        kana=re.findall('[ぁ-ゖァ-ヺ]',prefix)
        if kana and not term.startswith(prefix):
            # The mixed pass may truncate a kana reading while the isolated
            # pass uses kanji. Require a shared ending, allowing a lost ん.
            ending=prefix.replace('ん','')[-2:]
            if not (len(term)>len(prefix) and len(ending)==2 and ending in term.replace('ん','')):return line
        return term+tail[0]
    except (AttributeError,IndexError,StopIteration,ValueError,TypeError,RuntimeError,OverflowError):
        return line

class Recognizer:
    last_call_check=''
    def __init__(self):
        import sherpa_onnx
        self.vad=speech_detector()
        self.engine=sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=str(BASE/'asr/model.int8.onnx'),tokens=str(BASE/'asr/tokens.txt'),
            language='auto',use_itn=True,num_threads=4)
    def _decode(self,x):
        stream=self.engine.create_stream()
        stream.accept_waveform(16000,x)
        self.engine.decode_stream(stream)
        return stream.result
    def transcribe_call(self,x):
        self.last_call_check=''
        return self.transcribe(x,recover=True)
    def transcribe(self,x,sr=16000,*,recover=False):
        x=np.asarray(x,dtype=np.float32)
        if x.ndim!=1 or len(x)<.24*sr:return '',''
        if sr!=16000:x=soxr.resample(x,sr,16000)
        peak=float(np.max(abs(x)))
        if peak<.002:return '',''
        x=x*min(10.,.88/peak)
        self.vad.reset()
        for i in range(0,len(x),512):
            self.vad.accept_waveform(x[i:i+512])
            if self.vad.is_speech_detected() or not self.vad.empty():break
        else:
            self.vad.flush()
            if self.vad.empty():return '',''
        result=self._decode(x)
        tags=re.findall(r'<\|([^|]+)\|>',result.text)
        if _noise(result):
            if not recover or not _confirm_noisy_request(result,x,self._decode):return '',''
            self.last_call_check='recovered'
            return re.sub(r'<\|.*?\|>','',result.text).strip(),'chinese'
        line=re.sub(r'<\|.*?\|>','',result.text).strip()
        if not re.search(r'[\wぁ-ヿ]',line):return '',''
        if recover:
            initial=line
            def retry(samples):
                self.last_call_check='kept'
                return self._decode(samples)
            if re.search(r'(?:什[么麼]|啥)意思',line):line=recover_term(result,line,x,retry)
            elif len(x)<=96000 and _suspect(line):
                line=_verify_japanese(result,line,x,retry)
                if initial==line:self.last_call_check='uncertain'
            else:line=_repair_gap(result,line,x,retry)
            if initial!=line:self.last_call_check='recovered'
        lang='japanese' if _japanese(result) or 'ja' in tags or re.search('[ぁ-ヿ]',line) else 'chinese'
        return line,lang

MIN_VOICE_FRAMES=10

class Segmenter:
    """Input blocks are 20 ms each. Retain consonants before threshold crossing."""
    def __init__(self,threshold=-43,gap=.62,live=False):
        # In a live call the far end may be soft or have continuous background
        # sound. A speech endpoint can close a clip even without RMS silence.
        # In continuous noise allow a brief pause after a filler inside a sentence.
        self.endpoint=speech_detector(min(gap+.064,.5)) if live else None
        self.cut=10**((max(-56,threshold-10) if live else threshold)/20)
        self.gap=round(gap/.02)
        # Only the default live call learns cadence. No voice or text retained.
        self.cadence=deque(maxlen=3) if live and self.gap==21 else None
        self.voice_end_at=None
        self.reset()
    def reset(self):
        self.head=deque(maxlen=13)
        self.frames=[]
        self.silence=0
        self.active=0
        self.attack=0
        self.voiced=False
        self.notified=False
        self.voiced_at=0
        self.finish_by=0
        self.inner_pause=self.pending_pause=self.resumed=0
        if self.endpoint is not None:self.endpoint.reset()
    def pause_frames(self):
        if self.cadence is None or not self.voiced:return self.gap
        if self.inner_pause>=10 or (self.cadence and max(self.cadence)>=10):
            return self.gap+3
        if (self.active>=45 and self.inner_pause<5 and len(self.cadence)>=2
                and max(self.cadence)<5):
            return self.gap-3
        return self.gap
    def remaining_gap(self):
        return max(1,self.pause_frames()-self.silence)*.02
    def add(self,samples):
        rms=float(np.sqrt(np.mean(samples*samples)))
        if not self.frames:
            self.head.append(samples)
            self.attack=self.attack+1 if rms>=self.cut else max(0,self.attack-1)
            if self.attack>=3:
                self.frames=list(self.head)
                self.active=3
            return None
        self.frames.append(samples)
        if rms >= self.cut*.7:
            self.active+=1
            if self.cadence is not None and self.voiced:
                if self.silence:
                    self.pending_pause=self.silence
                    self.resumed=0
                self.resumed+=1
                if self.resumed==3:
                    self.inner_pause=max(self.inner_pause,self.pending_pause)
            self.silence=0
        else:self.silence+=1
        ended=False
        if self.endpoint is not None:
            # 48 kHz mono, one 20 ms block. Boost only the VAD copy, never
            # the recording, voice reference or speaker volume.
            frame=soxr.resample(samples,48000,16000,quality='LQ')
            self.endpoint.accept_waveform(np.clip(frame*4.,-1.,1.))
            if not self.voiced and self.endpoint.is_speech_detected():
                self.voiced=True
                self.frames=self.frames[-42:]
                self.voiced_at=len(self.frames)
            if not self.endpoint.empty():
                self.endpoint.pop()
                # A single filler can precede the actual question. In steady
                # noise allow one bounded lookahead only for such short sounds.
                if self.voiced and len(self.frames)-self.voiced_at<38:
                    self.finish_by=len(self.frames)+11
                    tail=np.concatenate(self.frames[-5:])
                    self.floor=max(self.cut,float(np.sqrt(np.mean(tail*tail))))
                else:ended=True
            if self.finish_by:
                if self.endpoint.is_speech_detected():
                    self.finish_by=0
                elif rms>2*self.floor:
                    # A single click must not cancel the deadline indefinitely.
                    self.floor=float('inf')
                    self.finish_by+=24
                elif len(self.frames)>=self.finish_by:ended=True
        if ended or self.silence>=self.pause_frames() or len(self.frames)>=840:
            return self.finish()
        return None
    def finish(self,stalled=False):
        part=None
        if self.active>=MIN_VOICE_FRAMES:
            # The stall timer waits only for the missing silent frames.
            self.voice_end_at=time.monotonic()-(self.pause_frames() if stalled else self.silence)*.02
            if self.cadence is not None and self.voiced and self.active>=45:
                self.cadence.append(self.inner_pause)
            part=np.concatenate(self.frames[:len(self.frames)-max(0,self.silence-9)])
            if stalled and self.silence<9:
                part=np.pad(part,(0,(9-self.silence)*960))
        self.reset()
        return part

class GpuPressure:
    """Optional local hint. Never block the audio or dialogue path on a driver."""
    def __init__(self):
        self._next=0.
        self._sample=None
        self._lock=threading.Lock()
    def busy(self):
        sample=self._sample
        if sample and time.monotonic()-sample[0]<15:return sample[1]
        return None
    def refresh(self):
        now=time.monotonic()
        if now<self._next or not self._lock.acquire(False):return
        try:
            if now<self._next:
                self._lock.release()
                return
            self._next=now+10.
            threading.Thread(target=self._read,name='call-gpu-load',daemon=True).start()
        except RuntimeError:
            self._lock.release()
    def _read(self):
        try:
            tool=Path(os.environ.get('SystemRoot',r'C:\Windows'))/'System32'/'nvidia-smi.exe'
            if not tool.is_file():return
            result=subprocess.run([str(tool),'--query-gpu=utilization.gpu,memory.used,memory.total',
                '--format=csv,noheader,nounits'],capture_output=True,text=True,timeout=1,
                check=True,creationflags=subprocess.CREATE_NO_WINDOW)
            pct,used,total=map(int,result.stdout.splitlines()[0].split(','))
            if 0<=pct<=100 and 0<=used<=total and total>0:
                self._sample=(time.monotonic(),pct>=92 or used>=.90*total)
        except (OSError,ValueError,IndexError,subprocess.SubprocessError):pass
        finally:self._lock.release()

class Capture:
    def __init__(self,pid):
        self.pressure=GpuPressure()
        self.p=subprocess.Popen([str(BASE/'loopback.exe'),str(int(pid))],stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,creationflags=subprocess.CREATE_NO_WINDOW,bufsize=3840)
        status=self.p.stderr.readline().strip()
        if status!=b'ready':
            self.close()
            raise RuntimeError('QQ 取声失败 '+status.decode('ascii','replace'))
    def close(self):
        if self.p.poll() is None:self.p.terminate()
        try:self.p.wait(timeout=1)
        except subprocess.TimeoutExpired:self.p.kill()
    def listen(self,stop,muted,send,level,threshold=-43,gap=.62,on_voice=None):
        vad=Segmenter(threshold,gap,live=bool(on_voice))
        block=0
        # A process-loopback pipe can go quiet without sending silent frames.
        # Bound the pending turn by the same gap used for real silence. The
        # reader and the timer serialize both segmentation and handoff.
        cond=threading.Condition()
        closing=False
        deadline=None
        def deliver(clip):
            if clip is not None and (on_voice or not muted.is_set()) and not stop.is_set():
                if not on_voice:muted.set()
                self.last_voice_at=vad.voice_end_at
                send(soxr.resample(clip,48000,16000))
        def end_on_stall():
            nonlocal deadline
            with cond:
                while not closing and not stop.is_set():
                    if deadline is None:
                        cond.wait()
                        continue
                    left=deadline-time.monotonic()
                    if left>0:
                        cond.wait(left)
                        continue
                    deadline=None
                    if vad.frames:deliver(vad.finish(stalled=True))
        timer=None
        if on_voice:
            timer=threading.Thread(target=end_on_stall,name='call-silence',daemon=True)
            timer.start()
        try:
            while not stop.is_set():
                buf=self.p.stdout.read(1920)
                if len(buf)<1920:
                    if not stop.is_set():raise RuntimeError('QQ 音频进程已关闭')
                    break
                if not on_voice and muted.is_set():
                    vad.reset()
                    continue
                x=np.frombuffer(buf,dtype='<i2').astype(np.float32)/32768
                block+=1
                if block%5==0:level(float(20*np.log10(max(1e-6,np.sqrt(np.mean(x*x))))))
                with cond:
                    clip=vad.add(x)
                    if on_voice and vad.voiced and not vad.notified and vad.active>=MIN_VOICE_FRAMES:
                        vad.notified=True
                        on_voice()
                    deliver(clip)
                    if timer:
                        prior=deadline
                        deadline=time.monotonic()+vad.remaining_gap() if vad.frames else None
                        if deadline is not None and (prior is None or deadline<prior-.005):cond.notify()
        finally:
            if timer:
                with cond:
                    closing=True
                    cond.notify()
                timer.join(.4)
            self.close()
