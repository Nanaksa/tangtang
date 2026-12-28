"""An offline, single-owner OmniVoice runtime with one request per private pipe.
Audio and text live in memory only. Never accept pickle objects or remote paths.
"""
import gc
import hashlib
import math
import ctypes
import itertools
import json
import os
import queue
import random
import sys
import threading
import time
from multiprocessing.connection import Listener
from multiprocessing import AuthenticationError
from omni_link import PIPE,ASSETS,REFS,secret

class Cancelled(Exception):pass

def cached_prompt(key):
    """Optional offline cache of the six fixed reference clips, never caller audio.
    Changed references, codec or damaged entries fall back to ordinary encoding.
    """
    try:
        cache=ASSETS/'refs'/'prompt-v1'
        index=json.loads((cache/'index.json').read_text('utf8'))
        codec=ASSETS/'model'/'audio_tokenizer'
        stat=(codec/'model.safetensors').stat()
        if [stat.st_size,stat.st_mtime_ns]!=index['encoder']:return None
        if hashlib.sha256((codec/'config.json').read_bytes()).hexdigest()!=index['config']:return None
        source=ASSETS/'refs'/(key+'.wav')
        target=cache/(key+'.pt')
        if target.stat().st_size>262144:return None
        digest=hashlib.sha256(source.read_bytes()).hexdigest()
        if digest!=REFS[key]['sha'] or index['entries'][key]!=[digest,hashlib.sha256(target.read_bytes()).hexdigest()]:
            return None
        from omnivoice.models.omnivoice import VoiceClonePrompt
        prompt=VoiceClonePrompt.load(str(target),map_location='cpu')
        codes=prompt.ref_audio_tokens
        if (prompt.ref_text!=REFS[key]['text'] or not math.isfinite(prompt.ref_rms)
                or not 0<prompt.ref_rms<=1 or codes.ndim!=2 or codes.shape[0]!=8
                or not 1<=codes.shape[1]<=300 or codes.dtype not in (torch.int32,torch.int64)
                or codes.min().item()<0 or codes.max().item()>=1024):
            return None
        return prompt
    except Exception:
        return None

def disconnected(conn):
    try:return conn.closed or conn.poll(0.)
    except (OSError,EOFError):return True

def receive(listener,jobs):
    counter=itertools.count()
    while True:
        try:
            conn=listener.accept()
        except (OSError,EOFError,AuthenticationError):
            continue
        try:
            if not conn.poll(2.):raise ValueError()
            msg=json.loads(conn.recv_bytes(4096))
            if not isinstance(msg,dict):raise ValueError()
            priority=1 if msg.get('note') else 0
            jobs.put_nowait((priority,next(counter),conn,msg))
            del msg,conn
        except (TypeError,ValueError,OSError,EOFError,queue.Full):
            conn.close()

class Engine:
    def __init__(self):
        self.model=None
        self.prompts={}
        self.n=0
        self.cancels=0
        self.cache_hits=0
        self.last=0.
    def load(self):
        if self.model is not None:return
        if not torch.cuda.is_available():raise RuntimeError('CUDA unavailable')
        # Keep the tokenizer out of PEFT when merging the private step-30 adapter.
        base=OmniVoice.from_pretrained(str(ASSETS/'model'),device_map='cuda',dtype=torch.float16).eval()
        codec=base.audio_tokenizer
        base.audio_tokenizer=None
        m=load_lora_adapter(base,str(ASSETS/'lora'))
        m.audio_tokenizer=codec
        m.llm.config.use_cache=False
        self.model=m.eval()
        # Release temporary codec tensors from loading and adapter merging
        # before the first generation, including after an idle reload.
        del base,codec,m
        gc.collect()
        torch.cuda.empty_cache()
        self.last=time.monotonic()
    def release(self):
        self.prompts.clear()
        # The codec can survive its parent via library caches. Only dispose
        # live tensor storage of this private, retiring instance. Never save it.
        if self.model is not None:
            codec=self.model.audio_tokenizer
            if codec is not None:
                codec.to('meta')
                self.model.audio_tokenizer=None
                del codec
        self.model=None
        gc.collect()
        # The installed Torch build also retains a per-stream BLAS workspace.
        # This worker is single-threaded and has no concurrent inference.
        clear=getattr(torch._C,'_cuda_clearCublasWorkspaces',None)
        if clear is not None:clear()
        torch.cuda.empty_cache()
    def info(self):
        return dict(engine='OmniVoice',step=30,pid=os.getpid(),loaded=self.model is not None,
                    completed=self.n,cancelled=self.cancels,refs=sorted(self.prompts),cache_hits=self.cache_hits,
                    gpu_mib=round(torch.cuda.memory_allocated()/1048576) if torch.cuda.is_initialized() else 0)
    def run(self,conn,msg):
        if msg.get('op')=='info':return json.dumps(self.info()).encode('ascii')
        if msg.get('op')!='say':raise ValueError()
        lang,key,text=msg['lang'],msg['ref'],msg['text']
        if (not isinstance(text,str) or not 1<=len(text)<=180 or not text.strip()
                or lang not in ('ja','zh') or key not in REFS or (lang=='zh')!=(key=='mandarin')):
            raise ValueError()
        def check(*_):
            if disconnected(conn):raise Cancelled()
        check()
        self.load()
        check()
        m=self.model
        if key not in self.prompts:
            prompt=cached_prompt(key)
            if prompt is None:
                prompt=m.create_voice_clone_prompt(str(ASSETS/'refs'/(key+'.wav')),
                    REFS[key]['text'],preprocess_prompt=False)
            else:self.cache_hits+=1
            self.prompts[key]=prompt
        check()
        seed=int(msg['seed'])%2**32
        random.seed(seed)
        np.random.seed(seed)
        torch.manual_seed(seed)
        duration=msg.get('duration')
        speed={'normal':.94,'casual':.84,'lingering':.77}.get(msg.get('pace'),1.)
        if duration is not None and not .5<=float(duration)<=20:raise ValueError()
        hook=m.register_forward_pre_hook(check)
        try:
            with torch.inference_mode():
                raw=m.generate(text=text,language=lang,voice_clone_prompt=self.prompts[key],
                    duration=duration,speed=speed,num_step=32,guidance_scale=2.,denoise=bool(msg['denoise']))[0]
        finally:hook.remove()
        check()
        x=np.asarray(raw,dtype='float32').reshape(-1)
        if not 3000<len(x)<48*24000 or not np.isfinite(x).all():raise ValueError()
        if lang=='ja':
            from omni_contour import fadeShape
            x=fadeShape(x)
            check()
            if not np.isfinite(x).all():raise ValueError()
        peak=float(np.max(np.abs(x)))
        if peak<.005:raise ValueError()
        # Bound loudness before the ordinary phone gain and expression curve.
        rms=float(np.sqrt(np.mean(x*x)))
        x*=min(.88/peak,.108/max(.003,rms))
        self.n+=1
        return x.astype('<f4',copy=False).tobytes()
    def handle(self,conn,msg):
        with conn:
            try:
                audio=self.run(conn,msg)
                conn.send_bytes(b'+'+audio)
            except Cancelled:
                self.cancels+=1
            except (BrokenPipeError,EOFError,ConnectionResetError):
                if msg.get('op')=='say':self.cancels+=1
            except Exception as exc:
                if isinstance(exc,torch.cuda.OutOfMemoryError):self.release()
                try:conn.send_bytes(b'-'+type(exc).__name__.encode('ascii','replace'))
                except (OSError,EOFError):pass
            finally:
                if msg.get('op')=='say':
                    self.last=time.monotonic()
                    # Release unused workspace after interrupted utterances too.
                    if torch.cuda.memory_reserved()-torch.cuda.memory_allocated()>256*1048576:
                        torch.cuda.empty_cache()

def main(owner):
    global np,torch,OmniVoice,load_lora_adapter
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    mutex=kernel.CreateMutexW
    mutex.restype=ctypes.c_void_p
    mutex.argtypes=(ctypes.c_void_p,ctypes.c_int,ctypes.c_wchar_p)
    guard=mutex(None,False,'Local\\'+PIPE.rsplit('\\',1)[1])
    if not guard or ctypes.get_last_error()==183:return
    import psutil
    parent=psutil.Process(owner) if owner else None
    # If native inference hangs past the client's timeout, relinquish *this*
    # worker's mutex so the next request can launch a fresh host.
    # Importing from a cold drive can exceed 48s after a Windows reboot.
    # This grace period is for imports only. Inference retains its own timer.
    deadline=time.monotonic()+150
    def watchdog():
        while True:
            time.sleep(1)
            limit=deadline
            if (parent and not parent.is_running()) or (limit and time.monotonic()>limit):
                os._exit(1)
    threading.Thread(target=watchdog,daemon=True).start()
    jobs=queue.PriorityQueue(maxsize=8)
    listener=Listener(PIPE,family='AF_PIPE',authkey=secret())
    threading.Thread(target=receive,args=(listener,jobs),daemon=True).start()
    import numpy as np
    import torch
    from omnivoice.models.omnivoice import OmniVoice
    from omnivoice.utils.lora import load_lora_adapter
    engine=Engine()
    deadline=0.
    last=time.monotonic()
    while parent is None or parent.is_running():
        try:_,_,conn,msg=jobs.get(timeout=.5)
        except queue.Empty:
            if not parent and time.monotonic()-last>18:break
            if engine.model is not None and time.monotonic()-engine.last>58:
                engine.release()
            continue
        deadline=time.monotonic()+40
        try:engine.handle(conn,msg)
        except (EOFError,OSError):conn.close()
        finally:
            del msg,conn
            deadline=0.
            last=time.monotonic()
    if engine.model is not None:engine.release()

if __name__=='__main__':main(int(sys.argv[1]))
