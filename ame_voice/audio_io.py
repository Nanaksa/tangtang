"""Two WASAPI sinks, independent clocks, streaming sample-rate conversion."""
import threading,queue,time
import logging
import numpy as np
import sounddevice as sd
import soxr

# 3 ms at the original 24 kHz. Only intervene on hard edges. Natural
# cadence, packet length and the original cached voice samples are untouched.
_JOIN = np.linspace(0.,1.,72,dtype=np.float32)

def is_cable(name):
    return 'vb-audio cable a' in name.casefold()

def wasapi():
    api=next((a for a in sd.query_hostapis() if a['name']=='Windows WASAPI'),None)
    if api is None:raise RuntimeError('没有可用的 WASAPI 音频设备')
    return api,{i:sd.query_devices(i) for i in api['devices']}

def outputs():
    api,devices=wasapi()
    dest={i:d for i,d in devices.items() if d['max_output_channels']>=2}
    cables=[i for i,d in dest.items() if is_cable(d['name'])]
    cable=cables[0] if len(cables)==1 else None
    local=[i for i in dest if i!=cable and 'vb-audio' not in dest[i]['name'].lower()]
    local.sort(key=lambda i:(i!=api['default_output_device'],'realtek' not in dest[i]['name'].lower()))
    return [(i,dest[i]['name']) for i in local],cable

def check_cable():
    """Probe only the explicit VB-A endpoints. Do not open or set the system mic."""
    _,devices=wasapi()
    for direction,check in [('input',sd.check_input_settings),('output',sd.check_output_settings)]:
        candidates=[(i,d) for i,d in devices.items()
                    if is_cable(d['name']) and d['max_'+direction+'_channels']>=2]
        if len(candidates)!=1:
            return '缺少或无法区分 Cable A 的'+('虚拟麦克风' if direction=='input' else '虚拟扬声器')
        i,device=candidates[0]
        try:
            check(device=i,channels=2,dtype='float32',samplerate=device['default_samplerate'])
        except (sd.PortAudioError,ValueError):
            return 'Cable A 的音频格式不可用，请检查虚拟声卡'
    return ''

def remaining_pause(signal,total,target,tail,head):
    """Top up only the part of a punctuation pause that has not played yet."""
    quiet=tail
    wire_at=getattr(signal,'wire_at',None)
    if wire_at is not None and signal.wire_sample>=total-tail-1:
        quiet=max(quiet,round(24000*(time.monotonic()-wire_at)))
    # A delayed HQ resampler can keep the last voice marker behind the
    # phrase boundary. Count actual silence on the wire, never the monitor
    # or a cumulative counter from a previous phrase.
    end,filled=getattr(signal,'_wire_padding',(-1,0))
    if end==total:
        quiet=max(quiet,tail+filled)
    return max(0,round(target*24000)-quiet-head)


class _DeviceBudget:
    """Estimate safe queue wait from successful writes on this device only.

    Device latency is a ceiling, not a promise. No slack is assumed before
    the first writes. An underrun spends all slack and raises the reserve.
    """
    def __init__(self,stream):
        try:self.capacity=max(0.,min(.100,float(stream.latency)))
        except (AttributeError,TypeError,ValueError):self.capacity=0.
        self.until=0.
        self.reserve=.055

    def wrote(self,start,end,duration,underrun):
        if underrun:
            self.until=end
            self.reserve=self.capacity
        else:
            self.until=min(end+self.capacity,max(start,self.until)+duration)
            # Leave at least 55 ms for WASAPI and scheduler jitter. Grow
            # this margin on a slow write, release it gradually afterwards.
            self.reserve=min(self.capacity,max(.055,self.reserve-.001,
                                                .04+max(0.,end-start-duration)))

    def allowance(self,now):
        return max(0.,min(.006,self.until-now-self.reserve))


class Players:
    def __init__(self,devices,stop,volume=.82,prebuffer=.46):
        if not devices or None in devices or len(devices)!=len(set(devices)):
            raise RuntimeError('请检查本机播放设备和 VB-Audio Cable A')
        self.stop=stop
        self.gain=volume
        self.min_frames=int(24000*prebuffer)
        self.total=0
        self._edge=0.
        self._source_end=0.
        self._join_offset=len(_JOIN)
        self._join_from=0.
        self._tail=np.zeros(600,np.float32)
        self._source_limited=0
        self.report=hasattr(stop,'wire_underruns')
        if self.report:
            for key in ('wire_interval_ms','wire_gap_ms','wire_edge_fixes','wire_limited'):
                if not hasattr(stop,key):setattr(stop,key,0)
        self.start=threading.Event()
        self.failed=threading.Event()
        self.queues=[queue.Queue() for i in devices]
        self.threads=[]
        self.errors=[]
        # Session always puts the QQ wire last. A disappearing local monitor
        # must not take the phone output down with it. A single sink is required.
        for index,(device,q) in enumerate(zip(devices,self.queues)):
            t=threading.Thread(target=self.output,args=(device,q,index==len(devices)-1),daemon=True)
            self.threads.append(t)
            t.start()
    def output(self,device,q,required):
        try:
            rate=int(sd.query_devices(device,'output')['default_samplerate'])
            conv=soxr.ResampleStream(24000,rate,1,dtype='float32',quality='HQ')
            # Do not start a live WASAPI stream while cold synthesis is still silent.
            while not self.start.wait(.04):
                if self.stop.is_set() or self.failed.is_set():return
            if self.stop.is_set() or self.failed.is_set() or not self.total:return
            hold=getattr(self.stop,'hold',None)
            audible=getattr(self.stop,'audible',None) if required else None
            delivered=0
            source_end=source_base=0
            pending=False
            # The blocking stream is clocked by the device. Never wait on
            # recognition or synthesis while a live stream needs more samples.
            frames=max(1,rate//50)
            quiet=np.zeros((frames,2),np.float32)
            ramp=np.linspace(0.,1.,max(2,rate//300),dtype=np.float32)
            edge=0.
            resume_at=len(ramp)
            report=required and self.report
            waiting_ms=0
            previous=None
            def stopped():
                return self.stop.is_set() or self.failed.is_set()
            def send(block):
                nonlocal previous
                before=time.monotonic()
                missed=st.write(block)
                now=time.monotonic()
                budget.wrote(before,now,len(block)/rate,missed)
                if report:
                    if missed:self.stop.wire_underruns+=1
                    if previous is not None:
                        self.stop.wire_interval_ms=max(self.stop.wire_interval_ms,
                                                       round(1000*(now-previous)))
                    previous=now
            def bridge(paused):
                nonlocal edge,resume_at,waiting_ms
                block=quiet
                if edge:
                    block=quiet.copy()
                    block[:len(ramp)]=(edge*(1.-ramp))[:,None]
                edge=0.
                resume_at=0
                send(block)
                if report:
                    if paused:
                        waiting_ms=0
                        self.stop.wire_hold_ms+=20
                    else:
                        waiting_ms+=20
                        self.stop.wire_wait_ms+=20
                        self.stop.wire_gap_ms=max(self.stop.wire_gap_ms,waiting_ms)
                        self.stop._wire_padding=(source_end,waiting_ms*24)
            with sd.OutputStream(device=device,samplerate=rate,channels=2,dtype='float32',latency=.10) as st:
                budget=_DeviceBudget(st)
                while True:
                    if stopped():
                        st.abort()
                        return
                    flush=False
                    try:x=q.get_nowait()
                    except queue.Empty:
                        paused=hold is not None and hold.is_set()
                        slack=0. if paused else budget.allowance(time.monotonic())
                        if slack>0:
                            # Spend only excess device lead, in short cancellable
                            # waits. Never delay the first block or an interruption.
                            try:x=q.get(timeout=slack)
                            except queue.Empty:continue
                        elif pending and not paused:
                            # Drain converter lookahead before bridging a real
                            # gap. Otherwise the previous syllable can appear on
                            # the wrong side of the pause when data resumes.
                            flush=True
                            x=np.empty(0,dtype=np.float32)
                        else:
                            bridge(paused)
                            continue
                    last=x is None
                    if last:x=self._tail
                    elif not flush:
                        source_end+=len(x)
                        pending=True
                    y=conv.resample_chunk(x,last=last or flush)
                    # Band-limited interpolation can overshoot even a bounded
                    # input. Check the actual device-rate samples before stereo.
                    if not np.isfinite(y).all():raise ValueError('重采样后出现非有限采样')
                    limited=int(np.count_nonzero(np.abs(y)>.98))
                    if limited:
                        if report:self.stop.wire_limited+=limited
                        y=np.clip(y,-.98,.98)
                    out=np.repeat(y[:,None],2,axis=1)
                    for j in range(0,len(y),frames):
                        while hold is not None and hold.is_set() and not stopped():
                            bridge(True)
                        if stopped():
                            st.abort()
                            return
                        block=out[j:j+frames]
                        if resume_at<len(ramp):
                            size=min(len(block),len(ramp)-resume_at)
                            block[:size]*=ramp[resume_at:resume_at+size,None]
                            resume_at+=size
                        waiting_ms=0
                        edge=float(block[-1,0])
                        send(block)
                        if audible is not None:
                            # Count the required wire, never the optional monitor.
                            # Map its last written non-silent frame back to the
                            # 24 kHz timeline, including intervening pauses.
                            active=np.flatnonzero(np.abs(block[:,0])>.0001)
                            if len(active):
                                sample=source_base+(delivered+int(active[-1]))*24000//rate
                                if last and self._tail[0]:sample=min(sample,self.total-1)
                                self.stop.wire_sample=sample
                                audible.set()
                            delivered+=len(block)
                    if last:break
                    if flush:
                        conv.clear()
                        source_base=source_end
                        delivered=0
                        pending=False
        except Exception as e:
            if not required:
                logging.getLogger(__name__).warning('本机监听不可用，保留 QQ 输出 (%s)',type(e).__name__)
                return
            self.errors.append(e)
            self.failed.set()
    def write(self,chunk):
        if self.errors:raise self.errors[0]
        if self.stop.is_set():return
        x=np.multiply(np.asarray(chunk,dtype=np.float32),self.gain,dtype=np.float32)
        if x.ndim!=1:raise ValueError('播放需要单声道音频')
        if not len(x):return
        if not np.isfinite(x).all():raise ValueError('播放数据包含非有限采样')
        if self.report:self._source_limited+=int(np.count_nonzero(np.abs(x)>.98))
        np.clip(x,-.98,.98,out=x)
        if abs(float(x[0])-self._source_end)>(.42 if self.total else .08):
            self._join_offset=0
            self._join_from=self._edge
            if self.report:self.stop.wire_edge_fixes+=1
        self._source_end=float(x[-1])
        if self._join_offset<len(_JOIN):
            fade=_JOIN[self._join_offset:self._join_offset+len(x)]
            x[:len(fade)]=self._join_from*(1.-fade)+x[:len(fade)]*fade
            self._join_offset+=len(fade)
        self._edge=float(x[-1])
        self.total+=len(x)
        for q in self.queues:q.put(x)
        if self.total>=self.min_frames:self.start.set()
    def __enter__(self):return self
    def __exit__(self,kind,value,tb):
        if kind:self.failed.set()
        if not kind and not self.stop.is_set() and abs(self._edge)>.08:
            self._tail[:len(_JOIN)]=self._edge*(1.-_JOIN)
            if self.report:self.stop.wire_edge_fixes+=1
        for q in self.queues:q.put(None)
        self.start.set()
        for t in self.threads:t.join()
        # Only merge after the device thread has finished its own counter.
        if self.report:self.stop.wire_limited+=self._source_limited
        if not kind and self.errors:raise self.errors[0]
