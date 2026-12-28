"""Bounded diagnostic ring shared by call, chat and dashboard. No text or account fields."""
from contextlib import closing
from pathlib import Path
from statistics import median
import math
import re
import sqlite3
import time

PATH = Path(__file__).resolve().parents[1]/'memory'/'turns.sqlite'
LIMIT = 512
RETENTION = 7*86400
MODELS = ('gpt','deepseek','gemini')
CHANNELS = ('chat','note','call_model','call')
RESULTS = ('complete','partial','unavailable','failed','cancelled','content_filter','silent','interrupted')
TIMES = ('total_ms','asr_ms','tts_ms','first_audio_ms')


PHONE_MODELS={'gemini-4-hydrogen':'Hydrogen','gemini-3.8-flash':'Flash'}
PHASES=('vad_ms','queue_ms','prepare_ms','connection_ms','visible_ms','complete_ms','wire_gap_ms')

# Disjoint wall times. TTS and model work can overlap.
EDGES=('before_request_ms','response_ms','after_response_ms','output_ms')
PREVIEW=('none','short','used','stopped','different','skipped')

def edges(start,request,answer,packet,wire):
    result={}
    previous=None
    for i,value in enumerate((start,request,answer,packet,wire)):
        if type(value) not in (int,float) or not math.isfinite(value):break
        if previous is not None:
            if value<previous:break
            result[EDGES[i-1]]=_ms(1000*(value-previous))
        previous=value
    return result

def _ms(n):
    return round(n) if type(n) in (float,int) and 0 <= n <= 600000 else None


def record_turn(channel, *, outcome, stages=None, interrupted=False, path=None, **fields):
    """Best effort only. Never wait on another worker beyond a short lock timeout."""
    if channel not in CHANNELS or outcome not in RESULTS:
        return False
    try:
        path=path or PATH
        now=int(time.time())
        row=[now,channel,outcome,int(interrupted is True)]
        row.extend(_ms(fields.get(k)) for k in TIMES)
        for model in MODELS:
            info=(stages or {}).get(model) or {}
            code=info.get('outcome','')
            if not re.fullmatch(r'ok|timeout|connect_timeout|proxy|connect|tls|deadline|unavailable|blocked|invalid|cancelled|http_[1-5]\d\d|',code):
                code='unavailable'
            seconds=info.get('seconds')
            row.extend([code,_ms(seconds*1000) if type(seconds) in (float,int) else None])
        path.parent.mkdir(exist_ok=True)
        with closing(sqlite3.connect(path,timeout=.025)) as db,db:
            db.execute("""CREATE TABLE IF NOT EXISTS turns (
                id INTEGER PRIMARY KEY, stamp INTEGER, channel TEXT, outcome TEXT, interrupted INTEGER,
                total_ms INTEGER, asr_ms INTEGER, tts_ms INTEGER, first_audio_ms INTEGER,
                gpt TEXT, gpt_ms INTEGER, deepseek TEXT, deepseek_ms INTEGER, gemini TEXT, gemini_ms INTEGER)""")
            turn=db.execute('INSERT INTO turns VALUES(NULL,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',row).lastrowid
            # Keep the existing table readable even by older installations.
            run=fields.get('run_ms')
            if channel=='call' and type(run) is int and 0<run<10**14:
                db.execute("""CREATE TABLE IF NOT EXISTS call_detail (
                    turn_id INTEGER PRIMARY KEY, run_ms INTEGER, served_model TEXT, gpu_busy INTEGER, underruns INTEGER,
                    vad_ms INTEGER, queue_ms INTEGER, prepare_ms INTEGER, connection_ms INTEGER, visible_ms INTEGER,
                    complete_ms INTEGER, wire_gap_ms INTEGER)""")
                db.execute("""CREATE TRIGGER IF NOT EXISTS trim_call_detail AFTER DELETE ON turns
                    BEGIN DELETE FROM call_detail WHERE turn_id=OLD.id; END""")
                busy=fields.get('gpu_busy')
                model=fields.get('served_model')
                db.execute('INSERT INTO call_detail VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                     (turn,run,model if isinstance(model,str) and model in PHONE_MODELS else '',
                      int(busy) if type(busy) is bool else None,_ms(fields.get('underruns')),
                      *(_ms(fields.get(k)) for k in PHASES)))
                # Optional side table keeps old databases and old readers usable.
                if any(fields.get(k) is not None for k in EDGES):
                    db.execute("""CREATE TABLE IF NOT EXISTS call_path (
                        path_id INTEGER PRIMARY KEY, before_request_ms INTEGER, response_ms INTEGER,
                        after_response_ms INTEGER, output_ms INTEGER, preview TEXT)""")
                    db.execute("""CREATE TRIGGER IF NOT EXISTS trim_call_path AFTER DELETE ON turns
                        BEGIN DELETE FROM call_path WHERE path_id=OLD.id; END""")
                    preview=fields.get('preview')
                    db.execute('INSERT INTO call_path VALUES(?,?,?,?,?,?)',
                        (turn,*(_ms(fields.get(k)) for k in EDGES),
                         preview if isinstance(preview,str) and preview in PREVIEW else 'none'))
            db.execute('DELETE FROM turns WHERE stamp<? OR id<=(SELECT MAX(id) FROM turns)-?',
                       (now-RETENTION,LIMIT))
        return True
    except (OSError,sqlite3.Error,ValueError,TypeError,OverflowError,AttributeError):
        return False


def recent(path=None):
    path=path or PATH
    if not path.is_file():return []
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=.2)) as db:
        db.row_factory=sqlite3.Row
        join=''
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='call_detail'").fetchone():
            join=' LEFT JOIN call_detail c ON c.turn_id=t.id'
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='call_path'").fetchone():
            join+=' LEFT JOIN call_path p ON p.path_id=t.id'
        rows=db.execute('SELECT * FROM turns t'+join+' WHERE t.stamp>=? ORDER BY t.id DESC LIMIT ?',
                        (time.time()-RETENTION,LIMIT))
        return [dict(r) for r in rows]


def latency(rows,key):
    values=sorted(r[key] for r in rows if r.get(key) is not None)
    if not values:return '暂无'
    n=len(values)
    p90=f' / P90 {values[math.ceil(.9*n)-1]/1000:.2f}s' if n>=10 else ''
    return f'{median(values)/1000:.2f}s{p90}（{n} 次）'


def describe(rows):
    """Separate pipeline timing from playback. Never double-count phone model calls."""
    if not rows:return ['等待更新后的对话记录，暂无样本']
    lines=[]
    models=[r for r in rows if r['channel']!='call']
    for key,title in zip(MODELS,('GPT','DeepSeek','Gemini')):
        attempts=[r for r in models if r[key] and r[key]!='cancelled']
        ok=[r for r in attempts if r[key]=='ok']
        if attempts:
            lines.append(f"{title}   成功 {len(ok)}/{len(attempts)}    成功耗时 {latency(ok,key+'_ms')}")
    for tag,title in (('chat','文字'),('note','语音消息'),('call_model','电话生成')):
        group=[r for r in models if r['channel']==tag]
        if group:
            ok=[r for r in group if r['outcome']=='complete']
            part=sum(r['outcome']=='partial' for r in group)
            fail=sum(r['outcome'] in ('failed','unavailable') for r in group)
            direct=[r for r in ok if r.get('gemini')=='ok' and not r.get('gpt') and not r.get('deepseek')]
            if tag=='call_model':
                lines.append(f'{title}   Gemini 直答 {len(direct)}，历史协作 {len(ok)-len(direct)+part}，失败 {fail}    直答 '+latency(direct,'total_ms'))
            else:
                lines.append(f'{title}   Gemini 直答 {len(direct)}，历史协作 {len(ok)-len(direct)}，部分完成 {part}，失败 {fail}    '+latency(ok,'total_ms'))
    calls=[r for r in rows if r['channel']=='call']
    if calls:
        lines+=['识别   '+latency(calls,'asr_ms'),'语音合成   '+latency(calls,'tts_ms'),
                '停口到本机首段正文（含打断）   '+latency(calls,'first_audio_ms'),
                f"电话打断 {sum(r['interrupted'] for r in calls)} 次，无有效声音 {sum(r['outcome']=='silent' for r in calls)} 次，异常 {sum(r['outcome'] in ('unavailable','failed') for r in calls)} 次"]
    latest=next((r for r in rows if r['outcome'] in ('partial','unavailable','failed','silent')),None)
    if latest:
        bad=[f'{k} {latest[k]}' for k in MODELS if latest[k] and latest[k]!='ok']
        label=dict(chat='文字',note='语音消息',call_model='电话生成',call='电话')
        lines.append('最近异常   '+time.strftime('%m-%d %H:%M',time.localtime(latest['stamp']))+'   '+
                     label[latest['channel']]+'   '+(' / '.join(bad) or ('未播放正文' if latest['outcome']=='silent' else '未完成')))
    return lines or ['暂无可统计的记录']

def call_summary(rows,run=None):
    """Newest call from the bounded ring. Never infer phone reception from a local sink."""
    if run is None:
        run=next((x.get('run_ms') for x in rows if x.get('run_ms') and x['channel']=='call'),None)
    group=[x for x in rows if run and x.get('run_ms')==run and x['channel']=='call']
    if not group:return []
    heard=[x for x in group if x['outcome']=='complete' and not x['interrupted']
           and x.get('served_model') in PHONE_MODELS and (x.get('first_audio_ms') or 0)>0]
    missed=sum(x['outcome'] in ('silent','failed','unavailable') for x in group)
    lines=[time.strftime('%m-%d %H:%M',time.localtime(run/1000))+
           f"    采样 {len(group)} 轮    打断 {sum(x['interrupted'] for x in group)}    异常 {missed}",
           '停口至虚拟麦克风首段正文    '+latency(heard,'first_audio_ms')]
    if heard:
        lines.append(f"5 秒内 {sum(x['first_audio_ms']<=5000 for x in heard)}/{len(heard)}    仅统计完整模型回答")
        for model,label in PHONE_MODELS.items():
            subset=[x for x in heard if x.get('served_model')==model]
            if subset:lines.append(label+'    '+latency(subset,'first_audio_ms'))
        for key,label in zip(('vad_ms','queue_ms','asr_ms','prepare_ms','connection_ms','visible_ms','complete_ms','tts_ms'),
                             ('等停顿','识别排队','语音识别','准备上下文','模型连接','模型首段文字','模型全文','首次合成')):
            if any(x.get(key) is not None for x in heard):lines.append(label+'    '+latency(heard,key))
    measured=[x for x in heard if all(x.get(k) is not None for k in EDGES)]
    if measured:
        values='    '.join(name+f" {median(x[key] for x in measured)/1000:.2f}s"
                       for name,key in zip(('请求前','等待答复','答复至音频就绪','输出等待'),EDGES))
        lines.append(f"首声分段中位数（{len(measured)} 轮）    "+values)
    previews=[x.get('preview') for x in group if x.get('preview') in ('used','stopped','different')]
    if previews:lines.append(f"首句预合成    复用 {previews.count('used')}    停止或未采用 {len(previews)-previews.count('used')}")
    interrupted=[x for x in group if x['interrupted']]
    if interrupted:
        audible=sum((x.get('first_audio_ms') or 0)>0 for x in interrupted)
        lines.append(f"打断时已记录首声 {audible} 次    未记录首声 {len(interrupted)-audible} 次")
        waiting=[x for x in interrupted if not x.get('first_audio_ms') and x.get(EDGES[0]) is not None]
        if waiting:
            split=[sum(x.get(a) is not None and x.get(b) is None for x in waiting)
                   for a,b in zip(EDGES,EDGES[1:])]
            lines.append(f"首声前打断    等答复 {split[0]}    等合成 {split[1]}    等输出 {split[2]}")
    busy=[x for x in group if x.get('gpu_busy') is not None]
    for flag,tag in ((True,'高负载'),(False,'一般负载')):
        subset=[x for x in heard if x.get('gpu_busy')==int(flag)]
        if len(subset)>=3:lines.append(tag+'首声    '+latency(subset,'first_audio_ms'))
    if busy:lines.append(f"检测到显卡高负载 {sum(x['gpu_busy'] for x in busy)}/{len(busy)} 轮")
    lines.append(f"本地输出欠载 {sum(x.get('underruns') or 0 for x in group)} 次    最长等音 {max(x.get('wire_gap_ms') or 0 for x in group)} ms")
    return lines
