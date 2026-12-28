"""Local Windows control panel for the Ame voice module."""
import tkinter as tk
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText
from tkinter import messagebox
import queue,threading,os,sys,ctypes,subprocess,psutil
from voice_engine import HOME,VOICES
from session import Session
from audio_io import outputs
from hearing import focused
from phone_status import read_status
BG='#FFF6F8'
PAPER='#FFFFFF'
INK='#352B43'
DIM='#70677D'
PINK='#BC3468'
ROSE='#FBE4ED'
SOFT='#F1ECFA'
FONT='Microsoft YaHei UI'
EXAMPLES=['今天也辛苦啦。要不要再陪我聊一会儿？','ねえ、今ちょっといい？　…終わったよ。さっきより、自然に聞こえるかな？']

def label(parent,text,fg=INK,size=10,bold=False,**kw):
    return tk.Label(parent,text=text,fg=fg,bg=parent['bg'],font=(FONT,size,'bold' if bold else 'normal'),**kw)
def row(parent,pady=0,padx=0):
    p=tk.Frame(parent,bg=parent['bg'])
    p.pack(fill='x',padx=padx,pady=pady)
    return p
def button(p,name,cmd,main=False,**kw):
    return tk.Button(p,text=name,command=cmd,font=(FONT,10,'bold'),cursor='hand2',
        fg='white' if main else PINK,bg=PINK if main else ROSE,activeforeground='white',
        activebackground='#9D2657',borderwidth=0,padx=17,pady=7,relief='flat',**kw)
def combo(p,values,width):
    field=ttk.Combobox(p,values=values,state='readonly',width=width,font=(FONT,10))
    if values:field.current(0)
    field.pack(side='left',padx=(5,14),ipady=4)
    return field

class Panel:
    def __init__(self,w):
        self.w=w
        w.title('糖糖  /  OmniVoice 语音面板')
        w.configure(bg=BG)
        w.resizable(False,False)
        self.events=queue.Queue()
        self.session=Session(lambda k,v:self.events.put((k,v)))
        self.active=self.closing=False
        self.selection=None
        self.controls=[]
        self.tick_id=None
        s=ttk.Style(w)
        s.theme_use('clam')
        s.configure('TCombobox',fieldbackground=PAPER,background=SOFT,bordercolor='#DDD4E4',arrowcolor=PINK)
        s.map('TCombobox',fieldbackground=[('readonly',PAPER)],foreground=[('readonly',INK)])
        s.configure('Meter.Horizontal.TProgressbar',background=PINK,troughcolor=ROSE,borderwidth=0,lightcolor=PINK,darkcolor=PINK)
        top=row(w,(16,10),24)
        wave=tk.Canvas(top,width=42,height=40,highlightthickness=0,bg=BG)
        wave.pack(side='left',padx=(0,10))
        for j,h in enumerate([6,20,30,14,24,8]):
            wave.create_line(4+j*7,20-h/2,4+j*7,20+h/2,fill=PINK,width=4,capstyle='round')
        label(top,'糖糖',size=20,bold=True).pack(side='left')
        label(top,'语音面板',DIM,12).pack(side='left',padx=(10,0),pady=(6,0))
        self.status=label(top,'本机就绪',PINK,10,True,anchor='e')
        self.status.pack(side='right',padx=4)
        self.auto=button(top,'自动通话',self.toggle_auto)
        self.auto.pack(side='right',padx=8)
        self.auto_label()
        ctr=self.card()
        p=row(ctr,(0,9))
        label(p,'语气',bold=True).pack(side='left')
        self.voices=['best']+list(VOICES)
        self.voice=combo(p,['OmniVoice · 自动']+[d['label'] for d in VOICES.values()],16)
        label(p,'回复语言',bold=True).pack(side='left')
        label(p,'日语 · 听不懂时译中文',DIM,9).pack(side='left',padx=(6,12))
        label(p,'音量',bold=True).pack(side='left')
        self.gain=tk.Scale(p,from_=0,to=100,orient='horizontal',showvalue=0,bg=PAPER,fg=INK,
            highlightthickness=0,bd=0,troughcolor=ROSE,activebackground=PINK,length=148,sliderlength=16)
        self.gain.set(78)
        self.gain.pack(side='left',padx=(8,0))
        p=row(ctr)
        label(p,'本机播放',bold=True).pack(side='left')
        self.devices,self.cable=outputs()
        self.monitor=combo(p,[d[1] for d in self.devices],34)
        label(p,'●  虚拟声卡已连接' if self.cable is not None else '未找到虚拟声卡',
              '#217B69' if self.cable is not None else PINK,9).pack(side='left')
        trial=self.card()
        p=row(trial)
        label(p,'本机试音',size=12,bold=True).pack(side='left')
        label(p,'只在本机播放 · 日语私下声线，中文沉声①',DIM,9).pack(side='left',padx=10)
        for i,title in [(1,'日语示例'),(0,'中文示例')]:
            button(p,title,lambda i=i:self.example(i)).pack(side='right',padx=3)
        self.entry=tk.Text(trial,font=(FONT,11),height=2,width=57,relief='flat',fg=INK,
            bg='#FCF8FC',insertbackground=PINK,padx=10,pady=9,wrap='char',undo=True)
        self.entry.pack(fill='x',pady=10)
        self.example(1)
        p=row(trial)
        self.add(p,'合成试听',lambda:self.go('preview'),True)
        self.add(p,'听参考片段',lambda:self.go('ref'))
        self.end=button(p,'停止',self.cancel)
        self.end.pack(side='right')
        call=self.card()
        p=row(call)
        label(p,'QQ 通话',size=12,bold=True).pack(side='left')
        self.phone_hint=label(p,'QQ 输入使用 Cable A，Windows 默认麦克风保持原样',DIM,9)
        self.phone_hint.pack(side='left',padx=10)
        p=row(call,(10,4))
        self.add(p,'选择窗口',self.select)
        self.target=label(p,'点选后，在 3 秒内切到已接通的 QQ 通话窗口。',DIM,10)
        self.target.pack(side='left')
        p=row(call,(7,4))
        self.add(p,'开始对话',lambda:self.go('live'),True)
        self.add(p,'只听测试',lambda:self.go('listen'))
        label(p,'触发音量',DIM,9).pack(side='left')
        self.threshold=combo(p,['标准','低声','较响'],6)
        self.level=ttk.Progressbar(p,maximum=60,length=96,style='Meter.Horizontal.TProgressbar')
        self.level.pack(side='right',padx=4)
        label(call,'仅在对方知情同意后开启。所选 QQ 进程的其他声音也可能被听到。',DIM,9).pack(anchor='w',pady=(6,0))
        label(call,'开始对话后，识别文字会交给现有机器人处理并写入其记忆。挂断请点停止。',DIM,9).pack(anchor='w')
        self.log=ScrolledText(call,height=4,width=56,font=(FONT,10),relief='flat',padx=10,pady=8,
            state='disabled',bg='#F8F6FC',fg=INK,wrap='char',spacing2=2,spacing3=4)
        self.log.pack(fill='x',pady=(8,0))
        self.log.tag_configure('who',foreground=PINK,font=(FONT,10,'bold'))
        self.message('提示','自动接听只认 P。下方手动模式用于测试或自动接听不可用时。')
        self.fields=(self.monitor,self.voice,self.threshold)
        self.enable(True)
        w.protocol('WM_DELETE_WINDOW',self.close)
        w.bind('<Escape>',lambda e:self.cancel())
        w.bind('<Control-Return>',lambda e:self.go('preview') if not self.active else None)
        w.after(70,self.update)
        self.refresh_phone()
        w.update_idletasks()
        if w.winfo_reqheight()>w.winfo_screenheight()-65:
            w.tk.call('tk','scaling',1.08)
            self.log.configure(height=2)
    def card(self):
        f=tk.Frame(self.w,bg=PAPER,padx=18,pady=13,highlightbackground='#F0DFEA',highlightthickness=1)
        f.pack(fill='x',padx=22,pady=(0,11))
        return f
    def running(self):
        try:
            p=psutil.Process(int((HOME/'daemon.pid').read_text()))
            return any(x.endswith('calls.py') for x in p.cmdline())
        except Exception:return False
    def auto_label(self):
        on=self.running() and not (HOME/'pause.flag').exists() and not (HOME/'exit.flag').exists()
        self.auto.configure(text='暂停自动通话' if on else '开启自动通话')
        return on
    def refresh_phone(self):
        on=self.auto_label()
        try:health=read_status(int((HOME/'daemon.pid').read_text().strip()),HOME/'call-status.json') if on else None
        except (OSError,ValueError):health=None
        text='自动通话已暂停或未启动'
        if on:text=health['detail'] if health else '等待语音自检，请确认已一键启动糖糖'
        self.phone_hint.configure(text=text,fg=PINK if health and health['phase']=='error' else DIM)
        self.w.after(1800,self.refresh_phone)
    def toggle_auto(self):
        pause=HOME/'pause.flag'
        if self.auto_label():
            pause.write_text('paused')
            self.message('提示','已暂停自动接听和拨号。当前 QQ 通话需手动挂断。')
        else:
            pause.unlink(missing_ok=True)
            (HOME/'exit.flag').unlink(missing_ok=True)
            if not self.running():
                subprocess.Popen([str(HOME/'.venv/Scripts/pythonw.exe'),'-X','utf8','calls.py'],
                    cwd=HOME,creationflags=subprocess.CREATE_NO_WINDOW)
            self.message('提示','正在检查自动通话。请保持糖糖 QQ 在线，并确认 QQ 输入使用 Cable A。')
        self.auto_label()
    def add(self,p,text,fn,main=False):
        btn=button(p,text,fn,main)
        btn.pack(side='left',padx=(0,9))
        self.controls.append(btn)
    def example(self,i):
        self.entry.delete('1.0','end')
        self.entry.insert('1.0',EXAMPLES[i])
    def message(self,label,text):
        self.log.configure(state='normal')
        self.log.insert('end',label+'   ','who')
        self.log.insert('end',text+'\n')
        self.log.see('end')
        self.log.configure(state='disabled')
    def enable(self,idle):
        for b in self.controls:b.configure(state='normal' if idle else 'disabled')
        for b in self.fields:b.configure(state='readonly' if idle else 'disabled')
        self.gain.configure(state='normal' if idle else 'disabled')
        self.end.configure(state='disabled' if idle else 'normal',bg=ROSE if idle else '#FFCCD8')
        self.active=not idle
    def select(self):
        self.enable(False)
        self.selection=None
        def tick(n):
            self.tick_id=None
            if n:
                self.target.configure(text='请切到 QQ 通话窗口  ·  '+str(n),fg=PINK)
                self.tick_id=self.w.after(1000,lambda:tick(n-1))
                return
            try:
                self.selection=focused()
                self.target.configure(text='已选中 QQ 进程  '+str(self.selection[0]),fg='#217B69')
            except Exception:
                self.target.configure(text='没有选中 QQ，请再试一次。',fg=PINK)
            self.enable(True)
            self.w.lift()
        tick(3)
    def go(self,kind):
        if self.active:return
        if kind in ('listen','live') and not self.selection:
            self.message('提示','先点选择窗口，再切换至已经接通的 QQ 通话。')
            return
        idx=self.monitor.current()
        if idx<0 and kind!='listen':
            self.message('提示','请连接扬声器或耳机后重新打开面板。')
            return
        opts=dict(voice=self.voices[self.voice.current()],lang='japanese',
                  gain=self.gain.get()/100,threshold=[-43,-50,-36][self.threshold.current()],
                  monitor=self.devices[idx][0] if idx>=0 else None,text=self.entry.get('1.0','end').strip())
        if kind=='preview' and not 1<=len(opts['text'])<=500:
            self.message('提示','请输入 1 到 500 字的台词。')
            return
        self.enable(False)
        self.session.stop.clear()
        (HOME/'manual.flag').write_text(str(os.getpid()))
        self.status.configure(text='准备中…')
        def worker():
            try:
                if kind in ('listen','live'):self.session.run(self.selection,opts,kind=='listen')
                else:self.session.preview(opts,kind=='ref')
            except Exception as e:self.events.put(('error',str(e)))
            finally:
                (HOME/'manual.flag').unlink(missing_ok=True)
                self.events.put(('done',kind))
        threading.Thread(target=worker,daemon=True).start()
    def cancel(self):
        if self.tick_id:
            self.w.after_cancel(self.tick_id)
            self.tick_id=None
            self.target.configure(text='已取消选择',fg=DIM)
            self.enable(True)
        elif self.active:
            self.status.configure(text='停止中…')
            self.session.cancel()
    def close(self):
        if self.active:
            self.closing=True
            self.cancel()
        if not self.active:
            self.w.withdraw()
            if self.session.engine:self.session.engine.close()
            self.w.destroy()
    def update(self):
        while not self.events.empty():
            k,v=self.events.get_nowait()
            if k=='message':self.message(*v)
            elif k=='status':self.status.configure(text=v)
            elif k=='level':self.level.configure(value=max(0,min(60,60+v)))
            elif k=='error':self.message('提示',v[:230])
            elif k=='done':
                self.status.configure(text='本机就绪')
                self.enable(True)
                if self.closing:
                    self.close()
                    return
        self.w.after(70,self.update)

if __name__=='__main__':
    window=tk.Tk()
    panel=Panel(window)
    window.mainloop()
