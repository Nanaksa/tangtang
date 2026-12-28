"""Local editor. No network, no chat commands, no remote access to the files."""
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from contextlib import closing
import sqlite3, json, time, re
import memory, outreach, followups

@dataclass(frozen=True)
class Entry:
    day: str
    kind: str
    label: str
    value: str
    token: str
    index: int = -1
    topic: str = ''
    event_date: str = ''

class Conflict(ValueError):
    pass

class Editor:
    def __init__(self,mem,db):
        self.mem,self.db=mem,Path(db)

    def scan(self,term='',kind='全部'):
        if kind=='时间轴':
            # Snapshot the editor and the parsed source together. Display the
            # event date, but corrections always target the original record.
            with memory.exclusive(self.mem.base_dir):
                ledger=followups.timeline(self.mem.daily_dir,datetime.now().astimezone(),calls=True)
                items={e.origin:e for e in ledger.milestones()}
                for e in self.scan(kind='对话'):
                    fact=items.get((e.day,e.index))
                    if fact and e.label.endswith(' 阿P'):
                        label=f'阿P · {fact.topic} · {e.day[5:]}记'
                        yield Entry(e.day,kind,label,e.value,e.token,e.index,fact.topic,fact.day or e.day)
                for topic,day in ledger.evidence.items():
                    source='对话记录' if topic==followups.FIRST[0] else '接通日志（无年份）'
                    yield Entry(day,'只读',source,'最早可核实的'+topic[3:]+'记录，不能证明实际首次。',topic)
            return
        for folder,typ,ext in ((self.mem.daily_dir,'对话','jsonl'),(self.mem.diary_dir,'日记','md'),
                                (self.mem.summary_dir,'重点','md')):
            if kind not in ('全部',typ):continue
            for file in sorted(folder.glob('????-??-??.'+ext),reverse=True):
                day=file.stem
                if not re.fullmatch(r'\d{4}-\d{2}-\d{2}',day):continue
                raw=file.read_bytes()
                token=memory.hashlib.sha256(raw).hexdigest()
                if typ!='对话':
                    yield Entry(day,typ,'',raw.decode('utf-8-sig').rstrip('\r\n'),token)
                    continue
                for i,line in enumerate(raw.splitlines()):
                    try:row=json.loads(line.decode('utf-8-sig'))
                    except (ValueError,UnicodeError):continue
                    if not isinstance(row,dict) or not isinstance(row.get('content'),str):continue
                    who={'user':'阿P','assistant':'糖糖'}.get(row.get('role'))
                    if who:
                        label=str(row.get('ts',''))[11:19]+' '+who
                        yield Entry(day,typ,label,row['content'],token,i)
        if kind in ('全部','生活') and self.db.exists():
            with closing(sqlite3.connect(self.db.as_uri()+'?mode=ro',uri=True)) as db:
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='life'").fetchone():
                    for key,theme,text in db.execute("SELECT slot,theme,detail FROM life WHERE detail<>''"):
                        yield Entry(key[:10],'生活',theme+' '+key[11:],text,key)

    def list(self,term='',kind='全部'):
        term=term.strip().casefold()
        return sorted((e for e in self.scan(kind=kind)
                       if term in ' '.join((e.day,e.label,e.event_date,e.value)).casefold()),
                       key=lambda e:(e.event_date or e.day,e.index,e.label),reverse=True)

    def change(self,e,value):
        if e.kind=='只读':raise ValueError('记录索引只读。可在聊天中说明正确的首次日期，或说“忘掉第一次通话”。')
        if value is not None:
            value=value.strip()
            if not value:raise ValueError('内容为空，请使用删除按钮。')
        msg='内容已被其他进程更新，请刷新后重新核对。'
        if e.kind=='生活':
            # A blank slot is an intentional deletion, not a missing slot to re-create.
            with closing(sqlite3.connect(self.db,timeout=4)) as db,db:
                change=db.execute("UPDATE life SET detail=?,theme=CASE WHEN ? THEN '' ELSE theme END WHERE slot=? AND detail=?",
                                  (value or '',int(value is None),e.token,e.value))
                if not change.rowcount:raise Conflict(msg)
            return
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}',e.day):raise ValueError('日期无效')
        m=self.mem
        path={'对话':m._daily_path,'时间轴':m._daily_path,'日记':m._diary_path,'重点':m._summary_path}[e.kind](e.day)
        with memory.exclusive(m.base_dir) as lock:
            if path.is_symlink() or memory.revision(path)!=e.token:raise Conflict(msg)
            if e.kind in ('对话','时间轴'):
                lines=path.read_bytes().splitlines(keepends=True)
                if not 0<=e.index<len(lines):raise Conflict(msg)
                row=json.loads(lines[e.index].decode('utf-8-sig'))
                if row['content']!=e.value:raise Conflict(msg)
                followups.mark_edit(lock,row,value,e.topic)
                if value is None:del lines[e.index]
                else:
                    row['content']=value
                    lines[e.index]=(json.dumps(row,ensure_ascii=False)+'\n').encode('utf8')
                updated=b''.join(lines)
            else:
                updated=None if value is None else (value+'\n').encode('utf8')
            # Only retire the old copy once all validation has succeeded.
            dest=memory.mirror_path(path)
            had_copy=dest.exists()
            marker=m._blocked(e.day)
            new_marker=updated is None and not marker.exists()
            dest.unlink(missing_ok=True)
            try:
                if updated is None:
                    if new_marker:memory.replace_file(marker,b'manual\n')
                    path.unlink()
                else:
                    memory.replace_file(path,updated)
            except OSError:
                if memory.revision(path)==e.token:
                    if had_copy and not dest.exists():memory.sync_mirror(path)
                    if new_marker and marker.is_file() and marker.read_bytes()==b'manual\n':
                        marker.unlink()
                raise
            memory.sync_mirror(path,lock)
            memory._terms.cache_clear()
            followups.events.cache_clear()

def window(editor,initial='全部'):
    import tkinter as tk
    from tkinter import ttk, messagebox
    ui=tk.Tk()
    ui.title('糖糖管理  ·  本机')
    ui.geometry('920x656')
    ui.minsize(750,560)
    ui.option_add('*Font',('Microsoft YaHei UI',10))
    style=ttk.Style()
    style.configure('Treeview',rowheight=26)
    top=ttk.Frame(ui,padding=14)
    top.pack(fill='both',expand=True)
    status=tk.StringVar()
    connection=tk.StringVar()
    def refresh_status():
        try:
            until=outreach.quiet_until(editor.db)
            label=('持续安静' if until<0 else '安静至 '+datetime.fromtimestamp(until).strftime('%m-%d %H:%M:%S')) if until else '正常'
            status.set(label+'  ·  安静时暂停主动消息、拨号及自动接听，私聊照常。')
            connection.set(outreach.link_label(editor.db))
        except Exception:status.set('状态暂时不可读')
        ui.after(2200,refresh_status)
    def quiet(mode):
        try:
            until=mode
            if mode==1:
                mins=int(duration.get())
                if not 1<=mins<=525600:raise ValueError()
                until=time.time()+mins*60
            outreach.set_quiet(editor.db,until)
            status.set('已保存，状态将在两秒内更新。')
        except ValueError:messagebox.showerror('时长','请填 1 到 525600 之间的整数分钟。')
        except OSError:messagebox.showerror('未保存','无法写入状态。')
        except sqlite3.Error:messagebox.showerror('未保存','状态库正忙，请稍后重试。')
    ttk.Label(top,textvariable=status).pack(anchor='w')
    controls=ttk.Frame(top)
    controls.pack(fill='x',pady=6)
    duration=ttk.Spinbox(controls,width=8,from_=1,to=525600)
    duration.set('60')
    duration.pack(side='left')
    ttk.Label(controls,text=' 分钟  ').pack(side='left')
    for label,mode in [('定时安静',1),('持续安静',-1),('恢复',0)]:
        ttk.Button(controls,text=label,command=lambda m=mode:quiet(m)).pack(side='left',padx=4)
    ttk.Label(controls,textvariable=connection).pack(side='right')
    ttk.Separator(top).pack(fill='x',pady=6)
    bar=ttk.Frame(top)
    bar.pack(fill='x')
    term=ttk.Entry(bar,width=36)
    kind=ttk.Combobox(bar,values=('全部','时间轴','对话','日记','重点','生活'),state='readonly',width=8)
    kind.set(initial)
    kind.pack(side='left')
    term.pack(side='left',padx=6)
    listing=ttk.Frame(top)
    listing.pack(fill='both',expand=True,pady=6)
    tree=ttk.Treeview(listing,show='headings',columns=('day','kind','who','summary'),selectmode='browse',height=8)
    for name,title,width in zip(tree['columns'],('日期','分类','来源 / 时段','内容'),(100,65,195,350)):
        tree.heading(name,text=title)
        tree.column(name,width=width,stretch=name=='summary')
    sc=ttk.Scrollbar(listing,command=tree.yview)
    sc.pack(side='right',fill='y')
    tree.configure(yscrollcommand=sc.set)
    tree.pack(fill='both',expand=True)
    tip=tk.StringVar()
    ttk.Label(top,textvariable=tip).pack(anchor='w')
    edit=tk.Text(top,height=7,wrap='word',undo=True)
    edit.pack(fill='both',expand=True,pady=5)
    details=ttk.Frame(top)
    details.pack(fill='x')
    rows=[]
    count=tk.StringVar()
    def select(_=None):
        edit.configure(state='normal')
        edit.delete('1.0','end')
        if tree.selection():
            e=rows[int(tree.selection()[0])]
            edit.insert('1.0',e.value)
            if e.kind=='只读':edit.configure(state='disabled')
        edit.edit_reset()
    def reload(_=None):
        try:result=editor.list(term.get(),kind.get())
        except Exception:
            messagebox.showerror('读取失败','文件正在更新或内容损坏，未写入，请稍后刷新。')
            return
        tree.delete(*tree.get_children())
        rows[:]=result
        tip.set('时间轴显示确认过的经历和约定，缺日期时显示记录日。编辑或删除会修改阿P原话，最早记录索引只读。'
                if kind.get()=='时间轴' else '只修改所选记录。相同内容可能还出现在当天日记、重点或其他对话，请按关键词分别核对。')
        for i,row in enumerate(rows):
            tree.insert('','end',iid=str(i),values=(row.event_date or row.day,row.kind,row.label,row.value[:80].replace('\n',' ')))
        count.set(f'{len(rows)} 条 · 日期或关键词搜索')
        select()
    def save(delete=False):
        if not tree.selection():return
        item=rows[int(tree.selection()[0])]
        if item.kind=='只读':
            messagebox.showinfo('只读记录','可在聊天中说明正确的日期，或说“忘掉'+item.token+'”。')
            return
        action='永久删除' if delete else '修改'
        target='对话原文' if item.kind=='时间轴' else item.kind
        if not messagebox.askyesno('再确认一次',f'{action}这条{target}？\n{item.day} {item.label}\n{item.value[:72]}',default='no'):return
        try:editor.change(item,None if delete else edit.get('1.0','end-1c'))
        except ValueError as e:messagebox.showerror('未保存',str(e));return
        except Exception:messagebox.showerror('未保存','写入失败，请重新读取后核对。');return
        reload()
    ttk.Button(bar,text='搜索 / 刷新',command=reload).pack(side='left')
    ttk.Label(bar,textvariable=count).pack(side='right')
    ttk.Button(details,text='保存纠错',command=save).pack(side='left')
    ttk.Button(details,text='删除选中项',command=lambda:save(True)).pack(side='left',padx=10)
    ttk.Label(details,text='原有的手动暂停开关优先，恢复不会重置 72 小时计时。').pack(side='right')
    tree.bind('<<TreeviewSelect>>',select)
    term.bind('<Return>',reload)
    kind.bind('<<ComboboxSelected>>',reload)
    refresh_status()
    reload()
    ui.mainloop()

if __name__=='__main__':
    import logging,sys
    cfg=json.loads(Path(__file__).with_name('config.json').read_text(encoding='utf-8-sig'))
    initial='时间轴' if '--timeline' in sys.argv else '日记' if '--diary' in sys.argv else '生活' if '--life' in sys.argv else '全部'
    window(Editor(memory.DiaryMemory(cfg['memory_dir'],logging.getLogger('local')),outreach.DATABASE),initial)
