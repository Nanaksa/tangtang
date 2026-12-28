"""Local voice client. All channels share one GPU worker. No audio in command lines."""
from pathlib import Path
from multiprocessing.connection import Client
import hashlib
import json
import os
import subprocess
import sys
import threading
import time

HOME=Path(__file__).resolve().parent
ASSETS=HOME/'omni'
CONFIG=json.loads((ASSETS/'runtime.json').read_text(encoding='utf8'))
PYTHON=Path(CONFIG['python'])
REFS=json.loads((ASSETS/'refs.json').read_text(encoding='utf8'))
PIPE=r'\\.\pipe\AmeOmni-'+hashlib.sha256(str(HOME).casefold().encode()).hexdigest()[:22]
_lock=threading.Lock()
_host=None

def required_voice_files():
    return [PYTHON,HOME/'omni_link.py',HOME/'omni_worker.py',HOME/'voice_engine.py',HOME/'omni_contour.py',
            ASSETS/'runtime.json',ASSETS/'refs.json',ASSETS/'local.key',
            ASSETS/'lora/adapter_config.json',ASSETS/'lora/adapter_model.safetensors',
            *(ASSETS/'model'/f for f in ('config.json','model.safetensors','tokenizer.json',
                'tokenizer_config.json','audio_tokenizer/model.safetensors',
                'audio_tokenizer/config.json','audio_tokenizer/preprocessor_config.json')),
            *(ASSETS/'refs'/(k+'.wav') for k in REFS),
            HOME/'voice/hello_ja_p.wav',HOME/'voice/weary.wav',HOME/'voice/voices.json',
            *(HOME/'voice/quick'/(k+'.wav') for k in ('check-ja','check-zh','listen-ja',
                'listen-zh','wait-ja','wait-zh','sleep-ja','awake-ja'))]

def secret():
    key=(ASSETS/'local.key').read_bytes()
    if len(key)!=32:raise ValueError('语音服务本机凭据无效')
    return key

def _launch(owner):
    global _host
    with _lock:
        if _host and _host.poll() is None:return False
        env=dict(os.environ,HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',
                 HF_HUB_DISABLE_TELEMETRY='1',HF_HUB_DISABLE_PROGRESS_BARS='1',
                 TORCHDYNAMO_DISABLE='1',TORCH_COMPILE_DISABLE='1',WANDB_MODE='disabled',
                 TOKENIZERS_PARALLELISM='false',OMP_NUM_THREADS='3',CUDA_VISIBLE_DEVICES='0',
                 CUDNN_CONV_WSCAP_DBG='96',PYTHONDONTWRITEBYTECODE='1',PYTHONUTF8='1')
        env['PATH']=str(PYTHON.parent)+os.pathsep+env['PATH']
        _host=subprocess.Popen([str(PYTHON),'-B','-s','-X','utf8',str(HOME/'omni_worker.py'),str(owner)],
            env=env,cwd=HOME,creationflags=subprocess.CREATE_NO_WINDOW,
            stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        return True

def start_host():
    """Import the inference libraries while idle. No GPU weights until requested."""
    try:_launch(os.getpid())
    except OSError:return False
    return True

_peer=None
def host_ready():
    """Verify the authenticated worker completed imports. No GPU allocation."""
    global _peer
    import psutil
    try:
        if _peer is not None and _peer.is_running():return True
        data=json.loads(exchange({'op':'info'},launch=False,timeout=1.2))
        if data.get('engine')!='OmniVoice' or data.get('step')!=CONFIG['step']:return False
        _peer=psutil.Process(data['pid'])
        return _peer.is_running()
    except (OSError,EOFError,ValueError,RuntimeError,KeyError,TypeError,psutil.Error):
        _peer=None
        return False

def exchange(payload,stop=None,*,launch=True,timeout=36):
    deadline=time.monotonic()+timeout
    stop=stop or threading.Event()
    if stop.is_set():return None
    key=secret()
    attempts=0
    next_try=0.
    while not stop.is_set():
        try:
            conn=Client(PIPE,family='AF_PIPE',authkey=key)
        except (FileNotFoundError,ConnectionResetError,EOFError,BrokenPipeError):
            if not launch:raise
            now=time.monotonic()
            if now>=deadline:raise TimeoutError('OmniVoice 启动超时')
            # The old process may outlive its pipe briefly. A still-live
            # handle does not count as a restart attempt.
            if attempts<2 and now>=next_try:
                next_try=now+.32
                if _launch(os.getpid() if Path(sys.argv[0]).name=='calls.py' else 0):
                    attempts+=1
            if stop.wait(.045):return None
            continue
        with conn:
            if stop.is_set():return None
            conn.send_bytes(json.dumps(payload,ensure_ascii=False).encode('utf8'))
            while not stop.is_set():
                if conn.poll(.025):
                    raw=conn.recv_bytes(24000*4*49+256)
                    if stop.is_set():return None
                    if not raw or raw[:1]!=b'+':
                        raise RuntimeError('OmniVoice '+raw[1:70].decode('ascii','replace'))
                    return raw[1:]
                if time.monotonic()>deadline:raise TimeoutError('OmniVoice 生成超时')
            # Closing this end also cancels queued and running requests. No
            # buffered audio from a cancelled request can enter the next one.
            return None
    return None
