"""Local dashboard. Only an explicit desktop open or button click can start services."""
from contextlib import closing
from datetime import datetime, timezone, timedelta
import json
import os
from pathlib import Path
import queue
import runpy
import sqlite3
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

import psutil

ROOT=Path(__file__).resolve().parent
VOICE=ROOT/'ame_voice'
RELAY=ROOT/'relay'
sys.path[:0]=[str(RELAY),str(ROOT)]
from ame_voice.phone_status import read_status
import memory, outreach, qq_media, usage_meter, followups, turn_metrics, tang_trio
from ame_voice.lesson import PhraseBook

DB=outreach.DATABASE
LAUNCH=runpy.run_path(str(ROOT/'start-tang.pyw'))
PY=VOICE/'.venv/Scripts/pythonw.exe'
FONT='Microsoft YaHei UI'
BG='#F6F3FA'
INK='#30253F'
SOFT='#696078'
ACCENT='#9D3266'
TINT='#FAE8F1'


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def state(path):
    mood,life='暂无近期变化','暂无当前活动记录'
    if path.is_file():
        dt=datetime.now(timezone(timedelta(hours=9)))
        slot=f'{dt:%Y-%m-%d}/{0 if dt.hour<11 else (1 if dt.hour<18 else 2)}'
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=.35)) as db:
            tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if 'mood' in tables:
                row=db.execute('SELECT feeling,until FROM mood WHERE id=1').fetchone()
                if row and row[0] and row[1]>time.time():mood=row[0].split('，')[0]
            if 'life' in tables:
                row=db.execute('SELECT detail FROM life WHERE slot=?',(slot,)).fetchone()
                if row and row[0]:life=row[0]
    return mood,life


def recover(root,chosen=None):
    """Only restore a missing file on explicit confirmation, never overwrite edits."""
    with memory.exclusive(root):
        result=[]
        for kind,ext in (('daily','.jsonl'),('diary','.md'),('summary','.md')):
            for file in (root/'.recovery'/kind).glob('????-??-??'+ext):
                dest=root/kind/file.name
                if dest.exists() or (root/'diary'/(file.stem+'.edited')).exists():continue
                try:
                    if file!=memory.mirror_path(dest):continue
                    datetime.strptime(file.stem,'%Y-%m-%d')
                    value=file.read_text(encoding='utf-8-sig')
                    if not value.strip():continue
                    if kind=='daily':
                        for line in value.splitlines():
                            row=json.loads(line)
                            if (not isinstance(row,dict) or row.get('role') not in ('user','assistant')
                                    or not isinstance(row.get('content'),str)):raise ValueError()
                except (ValueError,OSError):continue
                token=(f'{kind}/{file.name}',memory.revision(file))
                if chosen==token:
                    dest.parent.mkdir(exist_ok=True)
                    memory.replace_file(dest,file.read_bytes())
                    return True
                result.append(token)
        return sorted(result) if chosen is None else False


def summary(rows):
    if not rows:return '今日暂无接口记录','从本次更新起统计，未返回用量的请求单独列出。'
    total=lambda k:sum(r[k] for r in rows)
    line=f"今日 {total('calls')} 次调用    ·    {total('total'):,} tokens    ·    每次平均 {total('ms')/1000/max(1,total('calls')):.2f} 秒"
    detail=f"输入 {total('input'):,}    输出 {total('output'):,}    缓存命中 {total('cached'):,}    用量未知 {total('unknown')} 次"
    return line,detail


def response_window(stats):
    n=stats.get('recent_n',0)
    if not n:return '等待新的私聊生成记录'
    line=f"近 {n} 次私聊    中位 {stats['recent_median_s']:.2f} 秒"
    if n>=10:line+=f"    P90 {stats['recent_p90_s']:.2f} 秒"
    return line


def gpu_line():
    tool=Path(os.environ.get('SystemRoot',r'C:\Windows'))/'System32'/'nvidia-smi.exe'
    if tool.is_file():
        try:
            result=subprocess.run([str(tool),'--query-gpu=utilization.gpu,memory.used,memory.total',
                        '--format=csv,noheader,nounits'],capture_output=True,text=True,
                        timeout=2,check=True,creationflags=subprocess.CREATE_NO_WINDOW)
            pct,used,total=map(int,result.stdout.splitlines()[0].split(','))
            return f'整卡占用 {pct}%     显存 {used:,} / {total:,} MiB（含其他程序）'
        except (IndexError,OSError,ValueError,subprocess.SubprocessError):pass
    return '显卡数据暂时不可用'


def model_lines(cfg,flags):
    ds=cfg.get('deepseek',{})
    diary=ds.get('diary_model') or ds.get('model') or '未配置'
    gm=cfg['google_gemini']['model']
    if not isinstance(flags,dict) or type(flags.get('enabled')) is not bool:
        rows=['暂时无法读取路由设置，请核对服务状态']
    else:
        enabled,direct=tang_trio.dialogue_mode(flags)
        if direct or not ds.get('model'):
            from gemini_turn import DAILY_PHONE
            daily=DAILY_PHONE if enabled and flags.get('daily_phone_model')==DAILY_PHONE else gm
            rows=[f'QQ 私聊、语音文案和主动消息    {gm}（复杂图片可由 Carbon 辅助）',
                  f'普通电话    {daily}     复杂话题和翻译    {gm}']
        elif enabled and cfg.get('gpt',{}).get('model'):
            rows=[f"私聊    {cfg['gpt']['model']}  →  {ds['model']}  →  {gm}",f'电话    {gm}']
        else:
            rows=[f"日常构思    {ds['model']}",f"通话、情绪    {gm}"]
    return rows+[f"后台日记    {diary}     语音    本地 OmniVoice"]

def database_state(path):
    """Read-only, bounded checks. A busy database is not evidence of damage."""
    try:
        if not path.is_file():return '暂无文件'
        end=time.monotonic()+.35
        with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=.12)) as db:
            db.set_progress_handler(lambda:int(time.monotonic()>end),1000)
            result=db.execute('PRAGMA quick_check(1)').fetchone()
        return '正常' if result==('ok',) else '请检查'
    except sqlite3.OperationalError:return '稍后重试'
    except (OSError,sqlite3.DatabaseError):return '未通过检查'

def local_checks():
    lines=[]
    try:
        rows=turn_metrics.recent()
        latency=turn_metrics.describe(rows)
    except (OSError,sqlite3.Error,ValueError,KeyError,TypeError):
        rows=[]
        latency=['诊断记录暂时无法读取']
    try:
        pid=int((VOICE/'daemon.pid').read_text('utf-8-sig'))
        row=read_status(pid,VOICE/'call-status.json') if LAUNCH['registered'](VOICE/'daemon.pid',VOICE/'calls.py') else None
    except (OSError,ValueError,psutil.Error):row=None
    phase=(row or {}).get('phase')
    lines.append('电话   '+(row or {}).get('detail','无近期心跳，检查启动状态'))
    omni='服务已就绪' if phase in ('ready','active') else '暂未确认就绪'
    lines.append('OmniVoice   '+omni+'，仅反映服务自检，未试播')
    asr=all((VOICE/'asr'/x).is_file() for x in ('model.int8.onnx','tokens.txt','silero_vad.onnx'))
    observed=any(r['channel']=='call' and r['asr_ms'] is not None for r in rows)
    lines.append('识别   '+('缺少本地文件' if not asr else ('近期有识别耗时记录' if observed else '文件齐全，等待实际识别')))
    ok=False
    try:
        root=Path(read(RELAY/'config.json')['memory_dir'])
        ok=all((root/x).is_dir() for x in ('daily','diary','summary'))
        lines.append('记忆   '+('目录可见，未写入测试数据' if ok else '请检查记忆目录和 E 盘连接'))
    except (KeyError,ValueError,OSError):lines.append('记忆   路径暂不可用')
    lines.append('本地数据库    状态库 '+database_state(DB)+'    计时库 '+database_state(turn_metrics.PATH))
    try:
        location=root.resolve() if ok else None
        if location:
            free=psutil.disk_usage(str(location)).free/1024**3
            lines.append(f'记忆所在磁盘 {location.drive}    可用 {free:.1f} GB'+('    空间偏低' if free<5 else ''))
    except (OSError,ValueError):pass
    attempts=[r for r in rows if r['channel']!='call' and r.get('gemini') and r['gemini']!='cancelled'][:8]
    if attempts:
        ok_n=sum(r['gemini']=='ok' for r in attempts)
        lines.append(f"最近 {len(attempts)} 次 Gemini 调用有 {ok_n} 次成功"+
                     ('    连续失败，请检查接口与网络' if len(attempts)>=3 and all(x['gemini']!='ok' for x in attempts[:3]) else ''))
    last=turn_metrics.call_summary(rows) or ['还没有按通话分组的样本，旧记录仍可在近七天查看。']
    return lines+[gpu_line(),'']+latency+['']+last


def habits(root,now):
    """Calculated on demand from the same ledger as chat. Never show raw messages."""
    with memory.exclusive(root):
        ledger=followups.timeline(root/'daily',now)
        manner=ledger.manner(now) or '沿用最初的说话习惯'
        familiarity=ledger.familiarity(now) or '按现有熟悉程度自然相处'
        relationship=ledger.relationship(now)
        if relationship:familiarity+='\n'+relationship
        return manner,familiarity,len({e.origin for e in ledger.milestones()})


def outreach_status(path,calls_db,now=None):
    now=now or datetime.now()
    msg='等待下次检查'
    dial='尚无计划'
    try:
        if path.is_file():
            with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=.25)) as db:
                row=db.execute('SELECT pending,kind,lease,uncertain FROM outreach WHERE id=1').fetchone()
            if row:
                sent,kind,lease,unknown=row
                if unknown:msg='等待回执，暂不重发'
                elif lease>now.timestamp():msg='准备中'
                elif sent:
                    msg=datetime.fromtimestamp(sent).strftime('%m/%d %H:%M')+(' 语音' if kind=='voice' else ' 文字')+'已发，等你回复'
    except (ValueError,sqlite3.Error,OSError,OverflowError):msg='状态未确认'
    try:
        if calls_db.is_file():
            with closing(sqlite3.connect(calls_db.resolve().as_uri()+'?mode=ro',uri=True,timeout=.25)) as db:
                row=db.execute('SELECT last,due FROM schedule WHERE rowid=1').fetchone()
            if row:
                when=datetime.fromtimestamp(max(now.timestamp(),row[0]+72*3600,row[1]))
                if when.hour>=18:when=(when+timedelta(days=1)).replace(hour=15,minute=0,second=0)
                elif when.hour<15:when=when.replace(hour=15,minute=0,second=0)
                dial='最早 '+when.strftime('%m/%d %H:%M')+'  ·  18 点前'
    except (ValueError,sqlite3.Error,OSError,OverflowError):dial='时间未确认'
    return '主动消息   '+msg+'     |     来电   '+dial

def pending_update(workers):
    """File age is a hint, never force-kill or restart running QQ services."""
    stale=[]
    for label,pid,paths in workers:
        if not pid:continue
        try:
            started=psutil.Process(pid).create_time()
            if any(f.is_file() and f.stat().st_mtime>started+1 for f in paths):
                stale.append(label)
        except (OSError,psutil.Error):continue
    if stale:return '以下服务早于文件更新启动，重启服务后再验证新功能    '+'、'.join(stale)
    return ''


def snapshot():
    ports=LAUNCH['ports']()
    def worker(file,script):
        if not LAUNCH['registered'](file,script):return 0
        return int(file.read_text(encoding='utf-8-sig'))
    phone=worker(VOICE/'daemon.pid',VOICE/'calls.py')
    scheduler=worker(ROOT/'logs/proactive.pid',ROOT/'proactive/proactive.py')
    row=read_status(phone,VOICE/'call-status.json') if phone else None
    relay=ports.get(6198)
    if relay and LAUNCH['matches'](psutil.Process(relay),RELAY/'relay.py'):
        data=LAUNCH['api'](6198,'/health')
    else:relay,data=0,{}
    resident=0
    # Count only descendants with our exact worker script, not unrelated
    # Python processes, applications or shared GPU memory.
    pids={relay,phone,scheduler}-{0,None}
    if phone:
        try:
            for child in psutil.Process(phone).children(recursive=True):
                if LAUNCH['matches'](child,VOICE/'omni_worker.py'):pids.add(child.pid)
        except (psutil.Error,OSError):pass
    for pid in pids:
        try:resident+=psutil.Process(pid).memory_info().rss
        except psutil.Error:pass
    connected=outreach.link_label(DB)
    until=outreach.quiet_until(DB)
    quiet='持续安静' if until<0 else (datetime.fromtimestamp(until).strftime('安静至 %m/%d %H:%M') if until else '正常')
    paused=outreach.paused(DB)
    first,second=summary(usage_meter.today())
    mood,life=state(DB)
    stats=data.get('responses',{})
    calls=(row or {}).get('metrics',{})
    update=pending_update((
        ('对话',relay,tuple(RELAY/f for f in ('relay.py','prompts/persona.txt','continuity.py',
                'tang_trio.py','followups.py','memory.py','chat_nuance.py','chat_focus.py','chat_metrics.py','ame_state.py','turn_metrics.py','trio.json','config.json'))),
        ('私聊',ports.get(6199),(RELAY/'tang_inbox.py',RELAY/'qq_media.py',RELAY/'chat_metrics.py')),
        ('通话',phone,tuple(VOICE/f for f in ('session.py','audio_io.py','prosody.py','calls.py',
             'agent.py','lesson.py','companion.py','omni_link.py','omni_worker.py','omni_contour.py','voice_engine.py'))),
        ('主动',scheduler,(ROOT/'proactive/proactive.py',RELAY/'chat_metrics.py')),
    ))
    def avg(d):return str(d['mean_s'])+' 秒' if d.get('mean_s') else '暂无'
    return dict(link=('互动已暂停' if paused else connected),
        mood=mood,life=life,phone=(row or {}).get('detail','无近期通话服务心跳'),
        jobs=('对话在线' if data.get('ok') else '对话未就绪')+'   ·   '+('主动服务在线' if scheduler else '主动服务未运行'),
        quiet=quiet,voice='互动暂停中' if paused else ('安静中 · 仅文字' if until else ('只回文字' if qq_media.text_only(DB) else '自动选择')),
        outreach_state=outreach_status(DB,VOICE/'calls.db'),
        latency=update or response_window(stats),
        usage=first,tokens=second,
        timing=f"本次启动后    私聊生成 {avg(stats)}    电话生成 {avg(calls)}    服务内存约 {resident/1048576:.0f} MB",
        error=f"私聊失败 {stats.get('failed',0)} 次    通话生成失败 {calls.get('errors',0)} 次    语音重试 {calls.get('audio_retries',0)} 次")


def launch(script,*args,python=PY):
    if not script.is_file() or not python.is_file():raise FileNotFoundError()
    return subprocess.Popen([str(python),'-B','-X','utf8',str(script),*args],cwd=script.parent,
                     creationflags=subprocess.CREATE_NO_WINDOW)


def services_running():
    """Process ownership, not transient login, voice or quiet status, determines startup."""
    ports=LAUNCH['ports']()
    # A foreign listener is a conflict, never a reason to start a second copy.
    if 6198 in ports and not LAUNCH['matches'](psutil.Process(ports[6198]),RELAY/'relay.py'):
        raise LAUNCH['StartupError']('聊天中转端口已被占用。')
    for pid in {ports[p] for p in (6185,6199) if p in ports}:
        astr=psutil.Process(pid)
        if Path(astr.cwd())!=ROOT/'astrbot' or not any('astrbot' in arg.lower() for arg in astr.cmdline()):
            raise LAUNCH['StartupError']('消息服务端口已被占用。')
    if any(Path(psutil.Process(ports[p]).exe())!=LAUNCH['NODE'] for p in (3000,5099) if p in ports):
        raise LAUNCH['StartupError']('QQ 连接端口已被占用。')
    if not {6198,6185,6199,3000,5099} <= ports.keys():return False
    if ports[6185]!=ports[6199]:raise LAUNCH['StartupError']('消息服务进程不一致。')
    if not any((p.info['name'] or '').lower()=='qq.exe' for p in psutil.process_iter(['name'])):return False
    if not LAUNCH['registered'](VOICE/'daemon.pid',VOICE/'calls.py'):return False
    cfg=read(ROOT/'proactive/config.json')
    return not cfg.get('enabled',True) or LAUNCH['registered'](
        Path(cfg['pid_file']),ROOT/'proactive/proactive.py')


def start_if_needed():
    """Use the existing short-lived launcher, which owns the startup mutex."""
    script=ROOT/'start-tang.pyw'
    if services_running():return None
    if LAUNCH['running'](script):return None
    if (VOICE/'exit.flag').exists() and LAUNCH['running'](VOICE/'calls.py'):
        raise LAUNCH['StartupError']('正在退出，请稍后重试。')
    return launch(script)


class Console:
    def __init__(self,ui,live=True):
        self.ui=ui
        self.values={}
        self.live=live
        self.start_job=None
        self.launcher=None
        self.mail=queue.SimpleQueue()
        self.busy=False
        self.next=0
        ui.title('糖糖控制台  ·  あめちゃん')
        ui.minsize(580,1)
        ui.configure(bg=BG)
        if (ROOT/'tang.ico').exists():ui.iconbitmap(str(ROOT/'tang.ico'))
        outer=tk.Frame(ui,bg=BG)
        outer.pack(fill='both',expand=True,padx=20,pady=14)
        def row(parent=outer,bg='white',space=3):
            frame=tk.Frame(parent,bg=bg)
            frame.pack(fill='x',pady=space)
            return frame
        def label(p,text='',key='',size=10,color=INK,bold=False,side='left',**opt):
            if key:
                self.values[key]=tk.StringVar(ui,'检测中…')
                opt['textvariable']=self.values[key]
            widget=tk.Label(p,text=text,font=(FONT,size,'bold' if bold else 'normal'),
                            anchor='w',fg=color,bg=p['bg'],**opt)
            widget.pack(side=side,padx=6,pady=2)
        def card(title):
            box=row()
            head=row(box)
            label(head,title,color=ACCENT,bold=True)
            return box,head
        def buttons(p,*actions):
            for caption,callback in actions:
                tk.Button(p,text=caption,font=(FONT,10),fg=ACCENT,bg=TINT,relief='flat',cursor='hand2',
                          activebackground='#F5CCDF',activeforeground=INK,padx=8,pady=5,bd=0,
                          command=lambda fn=callback:self.action(fn)).pack(side='left',fill='x',expand=True,padx=4)
        top=row(bg=BG)
        label(top,'あめちゃん',size=17,bold=True)
        label(top,'糖糖控制台',color=SOFT)
        label(top,key='link',color=ACCENT,side='right',bold=True)
        box,head=card('现在')
        label(head,key='jobs',color=SOFT,side='right')
        line=row(box)
        label(line,'心情',color=SOFT)
        label(line,key='mood')
        label(line,'角色日常',color=SOFT)
        label(line,key='life',wraplength=320,justify='left')
        line=row(box)
        label(line,'电话',color=SOFT)
        label(line,key='phone',wraplength=520,justify='left')
        buttons(row(outer,BG),('一键启动',self.ensure_started),
                ('暂停互动',lambda:self.pause(True)),('恢复互动',lambda:self.pause(False)),
                ('重新检测',self.refresh))
        box,head=card('主动消息与来电')
        label(head,key='quiet',side='right')
        label(row(box,space=0),key='outreach_state',color=SOFT,size=9)
        buttons(row(box),('安静 1 小时',lambda:self.quiet(3600)),('安静 8 小时',lambda:self.quiet(28800)),
                ('持续安静',lambda:self.quiet(-1)),('解除安静',lambda:self.quiet(0)))
        line=row(box)
        label(line,'私聊语音',color=SOFT)
        label(line,key='voice')
        buttons(line,('仅文字',lambda:qq_media.set_text_only(DB,True)),
                ('自动语音',lambda:qq_media.set_text_only(DB,False)),('语音面板',lambda:launch(VOICE/'panel.py')))
        box,head=card('相处记录')
        label(head,'只在本机查看和管理',side='right',color=SOFT)
        buttons(row(box),('记忆管理',self.editor),('时间轴',lambda:self.editor('--timeline')),
                ('日记',lambda:self.editor('--diary')),('相处与日常',self.relationship),('恢复副本',self.recovery))
        box,head=card('用量与响应')
        label(head,key='usage',side='right',bold=True)
        for key in ('tokens','latency','timing','error'):
            label(row(box,space=0),key=key,color=SOFT)
        buttons(row(outer,BG),('模型与用量',self.models),('本机诊断',self.diagnostics),
                ('日语收藏',self.bookmarks),('通话口令',self.guide),('日志',lambda:os.startfile(ROOT/'logs')))
        label(row(outer,BG),key='note',size=9,color=SOFT)
        self.values['note'].set('安静时暂停主动联系和自动接听。暂停互动还会暂停私聊回复。')
        if live:self.poll()

    def ensure_started(self,automatic=False):
        if self.start_job is not None and self.start_job.is_alive():return
        if self.launcher is not None and self.launcher.poll() is None:return
        def check():
            try:
                self.launcher=start_if_needed()
                if self.launcher is None and not automatic:
                    self.mail.put('糖糖已在运行或正在启动。')
            except LAUNCH['StartupError'] as exc:
                self.mail.put(str(exc))
            except Exception:
                self.mail.put('暂时无法启动，请稍后点“一键启动”重试，或查看本机诊断。')
        self.start_job=threading.Thread(target=check,name='console-start')
        self.start_job.start()

    def action(self,fn):
        try:
            fn()
            self.next=0
        except Exception as exc:
            messagebox.showerror('糖糖控制台','本次操作没有完成，请稍后重试。错误类型 '+type(exc).__name__,parent=self.ui)

    def apply(self,values):
        for key,value in values.items():self.values[key].set(value)

    def refresh(self):
        if self.busy:return
        self.busy=True
        def collect():
            try:self.mail.put(snapshot())
            except Exception as exc:self.mail.put({'link':'状态未知','note':'本轮检测未完成，将重试。'+type(exc).__name__})
        threading.Thread(target=collect,daemon=True).start()

    def poll(self):
        while not self.mail.empty():
            data=self.mail.get()
            if isinstance(data,str):
                self.values['note'].set(data)
                continue
            if 'note' not in data and self.values['link'].get()=='状态未知':data['note']='检测恢复正常。'
            self.apply(data)
            self.busy=False
            self.next=time.monotonic()+6
        if self.ui.state()=='iconic':
            self.ui.after(2000,self.poll)
            return
        if time.monotonic()>=self.next:self.refresh()
        self.ui.after(400 if self.busy else 1100,self.poll)

    def pause(self,enabled):
        outreach.pause(DB,enabled)
        self.values['note'].set('已暂停新互动，QQ 与后台检测保留。' if enabled else '已允许新互动，原有安静时间和联系限额保留。')

    def quiet(self,seconds):
        outreach.set_quiet(DB,time.time()+seconds if seconds>0 else seconds)
        self.values['note'].set('安静时不主动联系、不自动接听，私聊只回文字。' if seconds else '已解除安静，独立的暂停与语音偏好保持不变。')

    def editor(self,*args):
        launch(RELAY/'tang_manage.py',*args,python=RELAY/'.venv/Scripts/pythonw.exe')

    def relationship(self):
        root=Path(read(RELAY/'config.json')['memory_dir'])
        if not root.is_dir():raise FileNotFoundError()
        dlg=tk.Toplevel(self.ui,bg=BG)
        dlg.title('相处与日常  ·  あめちゃん')
        dlg.resizable(False,False)
        def line(text,fg=INK,bold=False):
            w=tk.Label(dlg,text=text,bg=BG,fg=fg,font=(FONT,10,'bold' if bold else 'normal'),
                       wraplength=456,anchor='w',justify='left')
            w.pack(fill='x',padx=18,pady=5)
            return w
        line('糖糖和 P',ACCENT,True)
        personal=line('正在读取确认过的偏好…')
        line('说「恢复原来的语气」可重置长期说话偏好，保留共同经历。',SOFT)
        line('她的日常  ·  东京时间',ACCENT,True)
        line(self.values['life'].get())
        line('生活记录是角色设定里的日常，和你告诉她的事分开保存。',SOFT)
        controls=tk.Frame(dlg,bg=BG)
        controls.pack(fill='x',padx=16,pady=14)
        for title,key in [('关系时间轴','--timeline'),('生活记录','--life'),('她的日记','--diary')]:
            ttk.Button(controls,text=title,command=lambda k=key:self.action(lambda:self.editor(k))).pack(side='left',padx=3)
        box=queue.SimpleQueue()
        def worker():
            try:
                manner,familiar,count=habits(root,datetime.now().astimezone())
                box.put(f'{manner}\n{familiar}\n时间轴有 {count} 条确认记录，最早留存索引另计。')
            except Exception:box.put('暂时无法读取，请稍后重新打开。')
        def check():
            if box.empty():dlg.after(100,check)
            else:personal.config(text=box.get())
        threading.Thread(target=worker,daemon=True).start()
        check()

    def models(self):
        cfg=read(RELAY/'config.json')
        try:flags=read(RELAY/'trio.json')
        except (OSError,ValueError):flags=None
        rows=model_lines(cfg,flags)+['','今天有返回结果的模型调用']
        for r in usage_meter.today():
            rows.append(f"{r['model']}    {r['calls']} 次    {r['total']:,} tokens")
        counts=usage_meter.gemini_today()
        rows.append(f"今日新增线路记录    Google 官方 {counts.get('google_gemini',0)} 次    AIHubMix {counts.get('gemini',0)} 次")
        rows.append("按本机日期统计接口返回。更新前的记录未分线路。")
        rows+=['','本月至今（仅本机已有记录）']
        for r in usage_meter.by_month():
            rows.append(f"{r['model']}    {r['calls']} 次    {r['total']:,} tokens    用量未知 {r['unknown']} 次")
        win=tk.Toplevel(self.ui,bg=BG)
        win.title('模型与用量')
        tk.Label(win,text='\n'.join(rows),font=(FONT,10),bg=BG,fg=INK,justify='left').pack(anchor='w',padx=18,pady=12)
        week=usage_meter.week()
        plots=tk.Canvas(win,bg='white',width=540,height=202,highlightthickness=0)
        plots.pack(padx=15)
        plots.create_text(14,15,anchor='w',text='近七天  ·  tokens',font=(FONT,10,'bold'),fill=INK)
        top=max([1]+[d['total'] for d in week.values() if d])
        for i,(day,d) in enumerate(week.items()):
            x=49+i*74
            value=d['total'] if d else 0
            height=102*value/top
            plots.create_rectangle(x-16,158-height,x+16,159,fill=ACCENT if i==6 else '#C390BA',outline='')
            plots.create_text(x,145-height,text=f'{value:,}' if d else '—',font=(FONT,8),fill=INK)
            plots.create_text(x,179,text=day[5:].replace('-','/'),font=(FONT,9),fill=SOFT)
        foot=('按电脑本地日期统计，横线表示没有记录，未配置费率，不估算账单。\n'
              'P90 表示约九成生成在该时长内完成，不包含 QQ 传输和手机播放。\n'
              '服务内存含对话、主动、通话主进程及通话启动的 OmniVoice 子进程，不含 QQ 和显存。')
        tk.Label(win,text=foot,font=(FONT,9),bg=BG,fg=SOFT,justify='left').pack(anchor='w',padx=18,pady=13)

    def diagnostics(self):
        win=tk.Toplevel(self.ui,bg=BG)
        win.title('本机诊断')
        tk.Label(win,text=self.values['link'].get()+'    '+self.values['jobs'].get(),
                 bg=BG,fg=ACCENT,font=(FONT,10,'bold')).pack(anchor='w',padx=18,pady=12)
        book=ttk.Notebook(win)
        book.pack(padx=14,fill='both',expand=True)
        panels=[]
        for title in ('服务与资源','近七天','最近通话','QQ 私聊'):
            pane=tk.Frame(book,bg='white')
            book.add(pane,text='  '+title+'  ')
            scroll=ttk.Scrollbar(pane)
            text=tk.Text(pane,width=72,height=17,font=(FONT,10),fg=INK,bg='white',padx=13,pady=12,
                         wrap='char',spacing3=5,relief='flat',yscrollcommand=scroll.set)
            scroll.config(command=text.yview)
            scroll.pack(side='right',fill='y')
            text.pack(side='left',fill='both',expand=True)
            text.insert('1.0','正在读取本机记录…')
            text.config(state='disabled')
            panels.append(text)
        foot=('近七天最多 512 条记录，耗时取中位数，10 次起显示 P90。各阶段可能重叠。\n'
              '首段正文不含短应声、QQ 网络和手机播放。诊断不存对话或音频，不试播、不拨号。')
        tk.Label(win,text=foot,font=(FONT,9),bg=BG,fg=SOFT,justify='left').pack(anchor='w',padx=18,pady=12)
        result=queue.Queue()
        def collect():
            try:lines=local_checks()
            except Exception:lines=['本机状态读取失败','','请稍后重新检测','','请稍后重新检测']
            try:
                import chat_metrics
                lines+=['']+chat_metrics.describe()
            except Exception:lines+=['','私聊统计暂时无法读取']
            result.put(lines)
        def check():
            try:lines=result.get_nowait()
            except queue.Empty:
                win.after(90,check)
                return
            parts=[[]]
            for line in lines:
                if not line:parts.append([])
                else:parts[-1].append(line)
            for box,part in zip(panels,parts):
                box.config(state='normal')
                box.delete('1.0','end')
                box.insert('1.0','\n'.join(part))
                box.config(state='disabled')
        threading.Thread(target=collect,daemon=True).start()
        win.after(90,check)

    def bookmarks(self):
        book=PhraseBook(verified=True)
        win=tk.Toplevel(self.ui,bg=BG)
        win.title('日语收藏 · 仅保存在本机')
        tk.Label(win,text='通话中说「这句帮我记一下」，只收藏完整播完的日语和已有译文。',font=(FONT,10),
                 bg=BG,fg=INK).pack(anchor='w',padx=16,pady=10)
        bar=tk.Frame(win,bg=BG)
        bar.pack(fill='x',padx=16)
        query=ttk.Entry(bar,width=36)
        query.pack(side='left',fill='x',expand=True)
        listing=tk.Listbox(win,font=(FONT,10),width=70,height=10,exportselection=False)
        listing.pack(fill='both',expand=True,padx=16,pady=8)
        detail=tk.Label(win,text='',bg=BG,fg=INK,font=(FONT,11),wraplength=550,justify='left',anchor='w')
        detail.pack(fill='x',padx=16,pady=10)
        items=[]
        def selected(*_):
            pos=listing.curselection()
            if pos:
                item=items[pos[0]]
                detail.config(text=item['ja']+'\n'+(item['zh'] or '这句还没有配对的译文'))
        def find(*_):
            items.clear()
            listing.delete(0,'end')
            try:items.extend(book.recent(100,query.get()))
            except (OSError,sqlite3.Error):
                detail.config(text='暂时无法读取，请检查记忆目录。')
                return
            for item in items:listing.insert('end',item['saved_at']+'    '+item['ja'][:32])
            detail.config(text='只显示最近 100 条匹配结果' if items else '没有匹配的收藏')
            if items:
                listing.selection_set(0)
                selected()
        def remove():
            pos=listing.curselection()
            if not pos:return
            item=items[pos[0]]
            if messagebox.askyesno('删除收藏','删除这条本地收藏？\n'+item['ja'],parent=win,default='no'):
                try:book.delete(item['id'])
                except (OSError,sqlite3.Error):
                    detail.config(text='暂时无法删除，请稍后重试。')
                    return
                find()
        ttk.Button(bar,text='查找',command=find).pack(side='left',padx=6)
        ttk.Button(bar,text='删除所选',command=remove).pack(side='left')
        listing.bind('<<ListboxSelect>>',selected)
        query.bind('<Return>',find)
        find()

    def guide(self):
        messagebox.showinfo('和糖糖聊天','电话里说「陪我打游戏」进入安静陪伴，叫「あめちゃん」唤回注意。\n'
            '说「偶尔跟我说说话」允许安静几分钟后搭一次话。\n「继续正常聊天」退出陪伴。没有屏幕采集。\n\n'
            '说「听不懂」用中文翻译刚播完的日语，然后继续说日语。\n「这段别记」跳过这轮对话记忆。\n'
            '「这句帮我记一下」收藏日语，「读一下最近一条日语收藏」回听。\n'
            '「陪我睡吧」进入陪睡，「糖糖我醒了」恢复。\n'
            '「陪我睡吧，叫你名字就醒」允许本次仅喊名字唤醒。\n\n'
            '私聊说「别发语音」「恢复语音」切换偏好。日语语音附中文。\n'
            '仅处理 P 私聊的单个附件。语音在本机转写，文字和压缩后的图片\n'
            '会交给已配置的模型服务。小动图从前几帧中只选一张。',parent=self.ui)

    def recovery(self):
        root=Path(read(RELAY/'config.json')['memory_dir'])
        options=recover(root)
        if not options:
            messagebox.showinfo('恢复副本','写入记忆时自动同步本地副本。\n没有可安全补回的缺失文件。不会覆盖现有记录或撤销手工删除。',parent=self.ui)
            return
        dlg=tk.Toplevel(self.ui)
        dlg.title('补回缺失文件')
        choice=ttk.Combobox(dlg,values=[x[0] for x in options],state='readonly',width=42)
        choice.current(0)
        choice.pack(padx=20,pady=18)
        def confirm():
            token=options[choice.current()]
            if messagebox.askyesno('确认恢复','从本机副本补回 '+token[0]+'？',parent=dlg,default='no'):
                if not recover(root,token):raise ValueError()
                dlg.destroy()
                self.values['note'].set('已从本机副本补回 '+token[0])
        ttk.Button(dlg,text='恢复所选文件',command=lambda:self.action(confirm)).pack(pady=12)


def main():
    # An auto-reset event gives the existing window each new desktop request.
    # Windows releases the handle on process exit, including a crash.
    import ctypes
    from ctypes import wintypes
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    create=kernel.CreateEventW
    create.argtypes=(ctypes.c_void_p,wintypes.BOOL,wintypes.BOOL,wintypes.LPCWSTR)
    create.restype=wintypes.HANDLE
    name='Local\\TangConsole-'+str(ROOT).lower().replace('\\','/')
    ctypes.set_last_error(0)
    event=wintypes.HANDLE(create(None,False,False,name))
    error=ctypes.get_last_error()
    if not event:raise ctypes.WinError(error)
    try:
        if error==183:
            if not kernel.SetEvent(event):raise ctypes.WinError(ctypes.get_last_error())
            return
        window=tk.Tk()
        panel=Console(window)
        def activate():
            if kernel.WaitForSingleObject(event,0)==0:
                if window.state() in ('withdrawn','iconic'):window.deiconify()
                window.lift()
                window.focus_force()
                panel.ensure_started(automatic=True)
            window.after(250,activate)
        window.after_idle(lambda:panel.ensure_started(automatic=True))
        window.after(250,activate)
        window.mainloop()
    finally:
        kernel.CloseHandle(event)


if __name__=='__main__':
    main()
