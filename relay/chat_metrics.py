"""QQ-only, bounded local observations. Never log text, file names, IDs or audio."""
from contextlib import closing
from pathlib import Path
from statistics import median
from collections import Counter
import sqlite3
import time

PATH = Path(__file__).resolve().parents[1]/'memory'/'qq_timing.sqlite'
TTL = 7*86400
LIMIT = 512
REASONS = {
    'paused':'互动暂停','call':'通话中','quiet':'安静时段','offline':'QQ 未就绪',
    'uncertain':'上次发送待核实','sending':'已有发送任务','await_reply':'已发过，等 P 回复',
    'cooldown':'间隔未到','stale':'有新消息或任务已失效','no_topic':'没有合适话题',
    'text_sent':'已发文字','voice_sent':'已发语音','caption_sent':'语音和译文已确认',
    'caption_skipped':'语音已发，译文未确认','failed':'未成功，检查服务或连接'
}
DELIVERY = ('confirmed','cancelled','failed','skipped')
ALLOWED = dict.fromkeys(('reply','photo','voice','local'), DELIVERY)
ALLOWED.update(proactive=tuple(REASONS), media=('transcribe','render','download','prepare','verify'),
               model=('text','voice','image','outreach','unavailable','blocked'))
COLUMNS = ('total_ms','wait_ms','merged','qq_ms','before_ms','connection_ms',
           'reused','input_count','chars_saved','thinking_count','backup')

def record(kind, result, *, image_samples=(), **fields):
    """Low contention between scheduler, relay and inbox. Drop samples on DB errors."""
    if kind not in ALLOWED or result not in ALLOWED[kind]:
        return False
    def safe(k):
        x=fields.get(k)
        maximum=1 if k in ('backup','reused') else (20 if k=='merged' else 600000)
        if type(x) is int and 0<=x<=maximum:return x
    row=(int(time.time()),kind,result,*(safe(k) for k in COLUMNS))
    # Commit observations together after the reply. Only bounded numeric durations enter storage.
    rows=[]
    for entry in image_samples[:4] if isinstance(image_samples,(list,tuple)) else ():
        if not isinstance(entry,tuple) or len(entry)!=2:continue
        phase,duration=entry
        if phase in ('download','prepare','verify') and type(duration) is int and 0<=duration<=600000:
            rows.append((row[0],'media',phase,duration)+(None,)*(len(COLUMNS)-1))
    rows.append(row)
    try:
        PATH.parent.mkdir(exist_ok=True)
        with closing(sqlite3.connect(PATH,timeout=.015)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, stamp INTEGER, kind TEXT, outcome TEXT, '
                       + ', '.join(c+' INTEGER' for c in COLUMNS)+')')
            db.executemany('INSERT INTO events VALUES(NULL,'+','.join('?'*len(row))+')',rows)
            db.execute('DELETE FROM events WHERE stamp<? OR id<=(SELECT MAX(id) FROM events)-?',(row[0]-TTL,LIMIT))
        return True
    except (OSError,sqlite3.Error):
        return False

def recent():
    if not PATH.is_file():return []
    with closing(sqlite3.connect(PATH.as_uri()+'?mode=ro',uri=True,timeout=.05)) as db:
        db.row_factory=sqlite3.Row
        return [dict(row) for row in db.execute(
            'SELECT * FROM events WHERE stamp>=? ORDER BY id DESC LIMIT ?', (int(time.time())-TTL,LIMIT))]

def describe():
    try:rows=recent()
    except (OSError,sqlite3.Error):return ['私聊计时库暂时不可用，不影响发送。']
    def series(kind, code, col='total_ms'):
        return sorted(r[col] for r in rows if r['kind']==kind and r['outcome']==code and r[col] is not None)
    def stats(data):
        if not data:return '暂无样本'
        n=len(data)
        tail=f'   P90 {data[(9*n-1)//10]/1000:.2f} 秒' if n>=10 else ''
        return f'{n} 次   中位 {median(data)/1000:.2f} 秒'+tail
    a=series('reply','confirmed')
    out=['文字首条回执    '+stats(a)]
    if a:
        hits=sum(x<=5000 for x in a)
        out.append(f'5 秒内 {hits}/{len(a)}    从该轮最后一条来信算到 QQ 确认，非手机已读。')
    for label,k,o,col in [('等连发','reply','confirmed','wait_ms'),('模型前处理','model','text','before_ms'),
                           ('Hydrogen 生成含网络','model','text','total_ms'),
                           ('QQ 发送','reply','confirmed','qq_ms'),
                           ('语音识别','media','transcribe','total_ms'),('合成及翻译','media','render','total_ms'),
                           ('语音首条回执','voice','confirmed','total_ms')]:
        data=series(k,o,col)
        if data:out.append(label+'    '+stats(data))
    reuse=series('model','text','reused')
    tokens=series('model','text','input_count')
    if reuse:out.append(f'复用连接 {sum(reuse)}/{len(reuse)}    同模型备用线路 {sum(series("model","text","backup"))} 次')
    if tokens:out.append(f'文字输入中位 {median(tokens):.0f} token    本地筛选少传约 {sum(series("model","text","chars_saved"))} 字符')
    # Keep independent samples. A cached follow-up can skip the download,
    # and one model call can cover several images or a prepared batch.
    out.append('图片分项（回执指 QQ 确认发送，非手机已读）')
    for label,k,o,col in [('图片下载（每张）','media','download','total_ms'),
                           ('图片处理（每批）','media','prepare','total_ms'),
                           ('小字复核（按需）','media','verify','total_ms'),
                           ('模型分析和生成（含网络）','model','image','total_ms'),
                           ('看图文字发送至 QQ 确认','photo','confirmed','qq_ms'),
                           ('看图回复总耗时（末条来信至首条回执）','photo','confirmed','total_ms')]:
        out.append(label+'    '+stats(series(k,o,col)))
    c=Counter(r['outcome'] for r in rows if r['kind'] in ('reply','voice','photo'))
    out.append(f'取消旧草稿 {c["cancelled"]} 次    发送或生成失败 {c["failed"]} 次')
    pro=[r for r in rows if r['kind']=='proactive' and r['outcome'] in REASONS]
    out.append('最近主动消息检查')
    for r in pro[:5]:
        out.append(time.strftime('%m-%d %H:%M',time.localtime(r['stamp']))+'    '+REASONS[r['outcome']])
    if not pro:out.append('等待下次检查')
    out.append('分项各自统计，样本可能不同，不要相加。仅保留最近七天内最多 512 个事件。')
    return out
