"""Local, non-sensitive status shared by the phone worker and desktop launcher."""
import json
import os
import time
from pathlib import Path

STATUS=Path(__file__).resolve().with_name('call-status.json')
INTERVAL=4.0
MAX_AGE=12.0
RUNNING={'ready','connecting','active','paused','quiet','manual'}

class PhoneStatus:
    def __init__(self,log,path=STATUS):
        self.log=log
        self.path=path
        self.last=None
        self.updated=0.
        self.metrics={'replies':0,'errors':0,'timeouts':0,'backup':0,'audio_retries':0,'discarded':0}
        self._elapsed=0.

    def observe(self,detail):
        # Counters only, no user input, conversation, contact or generated text.
        m=self.metrics
        if detail.startswith('已生成回答 '):
            try:elapsed=float(detail.split()[-2])
            except (IndexError,ValueError):return
            if not 0<=elapsed<=60:return
            self._elapsed+=elapsed
            m['replies']+=1
            m['mean_s']=round(self._elapsed/m['replies'],2)
            m['backup']+=int('gemini-backup' in detail or 'gemini-fallback' in detail)
        elif detail.startswith('通话生成失败 '):
            m['errors']+=1
            m['timeouts']+=int('Timeout' in detail)
        elif detail.startswith('语音片段重试 '):m['audio_retries']+=1
        elif detail.startswith('语音片段丢弃 '):m['discarded']+=1

    def publish(self,phase,detail):
        stamp=time.monotonic()
        changed=(phase,detail)!=self.last
        if not changed and stamp-self.updated<INTERVAL:return
        payload=dict(pid=os.getpid(),updated=time.time(),phase=phase,detail=detail,metrics=self.metrics.copy())
        tmp=self.path.with_suffix('.tmp')
        try:
            tmp.write_text(json.dumps(payload,ensure_ascii=False),encoding='utf8')
            os.replace(tmp,self.path)
        except OSError:
            if changed:self.log('未能写入通话自检状态')
            return
        if changed:self.log(detail)
        self.last=(phase,detail)
        self.updated=stamp

def read_status(pid,path=STATUS):
    try:
        row=json.loads(path.read_text(encoding='utf8'))
        if (not isinstance(row,dict) or row.get('pid')!=pid
                or not 0<=time.time()-float(row['updated'])<=MAX_AGE
                or not isinstance(row['phase'],str) or not isinstance(row['detail'],str)):
            return None
        return row
    except (KeyError,TypeError,ValueError,OSError):
        return None
