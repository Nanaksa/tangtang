"""QQ desktop call controller for the two configured accounts only."""
from pathlib import Path
from datetime import datetime,timedelta
from contextlib import closing
import ctypes as C,os,json,time,threading,sys,re,sqlite3,random
import urllib.request as http
import psutil
from pycaw.pycaw import AudioUtilities as AU,IAudioSessionControl2,AudioSession
import uiautomation as ui
from session import Session,HOME,JA_HELLO
from audio_io import outputs,check_cable,is_cable
from hearing import root_qq,still_valid,Recognizer
from voice_engine import required_voice_files
from phone_status import PhoneStatus

REMARK='P'
ROOT=HOME.parent
sys.path.insert(0,str(ROOT/"relay"))
import outreach
from qq_chat_peer import BOT, CALL_OWNER as USER
STATE=HOME/'calls.db'
PAUSE=HOME/'pause.flag'
SUSPEND=HOME/'interaction.pause'
EXIT=HOME/'exit.flag'
GUARD=HOME/'manual.flag'
LOG=HOME/'calls.log'
INTERVAL=72*3600
_LOG_LOCK=threading.Lock()
_LOG_LIMIT=4*1024*1024
def log(line):
    # Called by both the controller and the live session. Rotate only the
    # daemon's own diagnostics, never any audio, memory or diary files.
    try:
        with _LOG_LOCK:
            if LOG.is_file() and LOG.stat().st_size>=_LOG_LIMIT:
                try:
                    for i in (2,1,0):
                        src=LOG.with_name(f'{LOG.name}.{i}') if i else LOG
                        if src.is_file():src.replace(LOG.with_name(f'{LOG.name}.{i+1}'))
                except OSError:pass
            with LOG.open('a',encoding='utf8') as f:f.write(datetime.now().strftime('%m-%d %H:%M:%S ')+line+'\n')
    except OSError:pass
def api(port,path,body=None,token=None):
    headers={'Content-Type':'application/json'}
    if token:headers['Authorization']='Bearer '+token
    req=http.Request('http://127.0.0.1:'+str(port)+path,data=None if body is None else json.dumps(body).encode(),headers=headers)
    with http.build_opener(http.ProxyHandler({})).open(req,timeout=4) as r:return json.load(r)
def accounts():
    cfg=json.loads((ROOT/'proactive/config.json').read_text(encoding='utf-8-sig'))
    if str(cfg['owner_user_id'])!=USER or str(cfg['bot_self_id'])!=BOT:raise ValueError('configuration mismatch')
    token=Path(cfg['snowluma_http_token_file']).read_text(encoding='utf-8-sig').strip()
    data=api(3000,'/get_login_info',{'self_id':int(BOT)},token)['data']
    nickname=json.loads((ROOT/'settings.local.json').read_text('utf-8-sig')).get('bot_nickname')
    if not nickname or str(data['user_id'])!=BOT or data.get('nickname')!=nickname:raise ValueError('bot mismatch')
    friends=api(3000,'/get_friend_list',{'self_id':int(BOT)},token)['data']
    match=[f for f in friends if (f.get('remark') or f.get('nickname'))==REMARK]
    if len(match)!=1 or match[0].get('remark')!=REMARK or str(match[0]['user_id'])!=USER:
        raise ValueError('ambiguous contact')
    pw=next(x.split('=',1)[1] for x in (ROOT/'secrets/snowluma_webui.txt').read_text(encoding='utf-8-sig').splitlines() if x.startswith('password='))
    login=api(5099,'/api/login',{'password':pw})
    procs=api(5099,'/api/processes',token=login['token'])['list']
    bot=[int(p['pid']) for p in procs if p.get('loggedIn') and str(p.get('uin'))==BOT and p['name'].lower()=='qq.exe']
    if len(bot)!=1:raise ValueError('bot unavailable')
    pid=bot[0]
    if root_qq(pid).pid!=pid:raise ValueError('unexpected process')
    return pid

def audio_problem():
    """QQ can select Cable A while Windows and other apps keep a physical mic."""
    for flow,label in ((1,'虚拟麦克风'),(0,'虚拟扬声器')):
        devices=AU.GetAllDevices(flow,1)
        if flow==0:
            # QQ's downlink must use a separate virtual output. Sending it to
            # Cable A would feed P's own speech back through QQ's microphone.
            receive=[d for d in devices if 'steam streaming speakers' in d.FriendlyName.casefold()]
            if len(receive)!=1:return '请检查 QQ 通话专用的 Steam Streaming Speakers，已暂停自动通话'
            volume=receive[0].EndpointVolume
            if volume.GetMute() or volume.GetMasterVolumeLevelScalar()<=.001:
                return 'QQ 虚拟扬声器处于静音或零音量，请检查 Steam Streaming Speakers'
        endpoints=[d for d in devices if is_cable(d.FriendlyName)]
        if len(endpoints)!=1:return '请检查 Cable A 的'+label+'是否已启用'
        volume=endpoints[0].EndpointVolume
        if volume.GetMute() or volume.GetMasterVolumeLevelScalar()<=.001:
            return 'Cable A 的'+label+'已静音或音量为零'
    return check_cable()

def required_files():
    files=[HOME/'loopback.exe',HOME/'agent.py',ROOT/'relay/.venv/Scripts/python.exe',
           HOME/'.venv/Scripts/python.exe',HOME/'asr/model.int8.onnx',
           HOME/'asr/tokens.txt',HOME/'asr/silero_vad.onnx']
    files.extend(HOME/name for name in ('lesson.py','voice_engine.py','voice_note.py','voice_quality.py','session.py','prosody.py'))
    files.extend(ROOT/'relay'/name for name in ('config.json','gemini_turn.py','memory.py','followups.py'))
    files.extend(required_voice_files())
    for path in dict.fromkeys(files):
        if not path.is_file() or not path.stat().st_size:return '缺少语音文件 '+path.name
    return ''

def mic_state(pid):
    family={pid}|{p.pid for p in psutil.Process(pid).children(recursive=True)}
    own=False
    for d in AU.GetAllDevices(1,1):
        cable=is_cable(d.FriendlyName)
        m=d.AudioSessionManager.GetSessionEnumerator()
        for i in range(m.GetCount()):
            channel=AudioSession(m.GetSession(i).QueryInterface(IAudioSessionControl2))
            if channel.State!=1:continue
            if channel.ProcessId in family:
                if not cable:return 'physical'
                own=True
            elif cable:return 'shared'
    return 'active' if own else 'idle'

def call_window(now):
    return 15<=now.hour<18
def can_call(now,last):
    return call_window(now) and now.timestamp()-last>=INTERVAL
def schedule(now,reserve=False,manual=False,db=STATE):
    with closing(sqlite3.connect(str(db),timeout=3)) as c,c:
        c.execute('CREATE TABLE IF NOT EXISTS schedule (rowid INTEGER PRIMARY KEY,last REAL,due REAL)')
        c.execute('BEGIN IMMEDIATE')
        data=c.execute('SELECT last,due FROM schedule WHERE rowid=1').fetchone()
        if not data:
            first=now.replace(hour=15,minute=0,second=0,microsecond=0)+timedelta(minutes=random.randrange(0,150))
            if now>=first:first+=timedelta(days=1)
            data=(0,first.timestamp())
            c.execute('INSERT INTO schedule VALUES(1,?,?)',data)
        last,due=data
        allowed=can_call(now,last) and now.timestamp()>=due
        if manual:allowed=now.timestamp()-last>=INTERVAL
        if allowed and reserve:
            c.execute('UPDATE schedule SET last=?,due=? WHERE rowid=1',(now.timestamp(),now.timestamp()+INTERVAL))
        return allowed
ACCEPT={'接听','接听语音','同意','接听语音通话','接受','接通','接听电话'}
DECLINE={'拒绝','挂断','拒接','拒绝接听','拒绝邀请'}
WAIT=re.compile(r'等待对方|正在呼叫|呼叫中|拨号中|等待接听|正在邀请|连接中|正在连接|响铃中')
ENDED=re.compile(r'通话已结束|已取消|已挂断|对方忙|已拒绝|未接听|无人接听|通话结束')
ELAPSED=re.compile(r'(?:(?:通话中|通话时长|已接通)[：:\s]*)?(?:\d{1,2}:)?\d{1,2}:\d{2}')
def matches(name):
    name=name.strip()
    return name==REMARK or name==USER or bool(re.fullmatch(rf'P\s*[（(]\s*{re.escape(USER)}\s*[）)]',name))

def direct_voice(names):
    if any(re.search(r'视频通话|群通话|群语音|多人通话|多人语音|群聊通话|语音群聊',n) for n in names):
        return False
    return any('语音通话' in n or '语音邀请' in n for n in names)

def incoming(names,buttons):
    invites=[n for n in names if re.search(r'邀请[你您]|请求与[你您]|向[你您]发起',n)]
    if invites:
        who=all(re.fullmatch(rf'(?:P|{re.escape(USER)})?\s*(?:正在)?(?:邀请[你您]|请求与[你您]|向[你您]发起).{{0,8}}语音通话[。！]?',x)
                for x in invites)
        who=who and (any(matches(n) for n in names) or any(re.match(rf'^(?:P|{re.escape(USER)})',n) for n in invites))
    else:who=any(matches(n) for n in names)
    return bool(who and direct_voice(names) and set(buttons)&ACCEPT and set(buttons)&DECLINE)

def connected(names,buttons):
    """A mic can be open while ringing, in settings or on unrelated calls."""
    if not direct_voice(names) or not any(matches(n) for n in names):return False
    if set(buttons)&ACCEPT or any(WAIT.search(n) or ENDED.search(n) for n in names):return False
    return any(ELAPSED.fullmatch(n) or n in ('通话中','已接通','语音通话中') for n in names)

def voice_windows(wins):
    return [w for w in wins if '语音通话' in w.Name or w.Name in ('QQ通话','语音邀请')]
def all_windows(pid):
    result=[]
    for w in ui.GetRootControl().GetChildren():
        try:
            if not w.NativeWindowHandle or not w.ClassName.startswith('Chrome_WidgetWin'):continue
            if w.ProcessId==pid:result.append(w)
            elif '语音通话' in w.Name and root_qq(w.ProcessId).pid==pid:result.append(w)
        except Exception:pass
    return result
def inspect_window(win):
    names=[win.Name]
    buttons=[]
    for i,(node,_) in enumerate(ui.WalkControl(win,maxDepth=23)):
        if i>540:break
        typ=node.ControlTypeName
        if typ in ('ButtonControl','TextControl','WindowControl','DocumentControl','GroupControl','CheckBoxControl'):
            name=node.Name.strip()
            if name and len(name)<63:names.append(name)
            if typ=='ButtonControl' and name and node.IsEnabled and not node.IsOffscreen:buttons.append((name,node))
    return names,buttons
def dial_target(win):
    names,buttons=inspect_window(win)
    if len([1 for n,_ in buttons if matches(n)])!=1:return None
    dial=[b for n,b in buttons if n=='语音通话']
    if len(dial)!=1 or not any(n=='视频通话' for n,_ in buttons):return None
    # The active conversation header has P immediately before the call controls.
    idx=buttons.index(('语音通话',dial[0]))
    if not any(matches(n) for n,_ in buttons[max(0,idx-3):idx]):return None
    return dial[0]

def fresh_dial_button(pid,handle):
    current=all_windows(pid)
    if voice_windows(current):return None
    buttons=[(w.NativeWindowHandle,b) for w in current if w.Name=='QQ'
             and (b:=dial_target(w)) is not None]
    return buttons[0][1] if len(buttons)==1 and buttons[0][0]==handle else None

def invoke(btn):
    pat=btn.GetInvokePattern()
    if not pat:return False
    return bool(pat.Invoke())
def is_manual():
    try:
        p=psutil.Process(int(GUARD.read_text().strip()))
        return any('panel.py' in a for a in p.cmdline())
    except Exception:return False
def may_start(path=None,now=None):
    try:return not outreach.quiet_until(path or outreach.DATABASE,now)
    except (OSError,sqlite3.Error):return False

def eligible():
    return not PAUSE.exists() and not EXIT.exists() and not SUSPEND.exists() and not is_manual()

def invite_button(win):
    names,buttons=inspect_window(win)
    if not incoming(names,[n for n,_ in buttons]):return None
    answers=[b for n,b in buttons if n in ACCEPT]
    return answers[0] if len(answers)==1 else None

def poll_incoming(wins,pid,handled,now):
    for key in list(handled):
        if handled[key]<=now:handled.pop(key,None)
    if not eligible() or not may_start():return False
    prompts=voice_windows(wins)
    if len(prompts)!=1:return False
    handle=prompts[0].NativeWindowHandle
    if not handle or handle in handled or invite_button(prompts[0]) is None:return False
    if not may_start() or pid!=accounts() or not eligible() or not may_start():return False
    # QQ can replace the caller, timer or button during account verification.
    # Read live controls again and never invoke the button from the first scan.
    current=voice_windows(all_windows(pid))
    if len(current)!=1 or current[0].NativeWindowHandle!=handle:return False
    answer=invite_button(current[0])
    if answer is None or mic_state(pid)!='idle' or not may_start() or not eligible():return False
    if not invoke(answer):return False
    handled[handle]=now+12
    return True

def diagnostic():
    pid=accounts()
    print('verified',pid,'cable',audio_problem() or 'ok','mic',mic_state(pid),
          'files',required_files() or 'ok','eligible',eligible(),'quiet',not may_start())
    for win in all_windows(pid):
        if win.Name=='QQ':
            print('QQ',win.NativeWindowHandle,'voice target',bool(dial_target(win)))
        elif voice_windows([win]):
            names,buttons=inspect_window(win)
            print('call',win.NativeWindowHandle,'P',any(matches(n) for n in names),
                  'joined',connected(names,[n for n,_ in buttons]),'timer',any(ELAPSED.fullmatch(n) for n in names))

def active_target(pid,windows):
    """Attach on evidence from QQ, including when a person answered before the poll."""
    candidates=voice_windows(windows)
    if len(candidates)!=1:return None
    w=candidates[0]
    sel=(pid,psutil.Process(pid).create_time(),w.NativeWindowHandle)
    names,buttons=inspect_window(w)
    if not connected(names,[n for n,_ in buttons]):return None
    if pid!=accounts() or not eligible() or not may_start():return None
    # The lookup can take time. Verify the live prompt and cable again before recording.
    if not still_valid(sel) or mic_state(pid)!='active':return None
    names,buttons=inspect_window(w)
    if not connected(names,[n for n,_ in buttons]):return None
    return sel

ROUTE_ERRORS={
    'physical':'QQ 实际使用了其他麦克风，请在 QQ 音视频通话里选择 Cable A',
    'shared':'Cable A 被其他程序占用，未接入语音',
}

class PhoneWorker:
    def __init__(self):
        self.status=PhoneStatus(log)
        self.session=Session(self.event)
        self.pid=0
        self.refresh=self.next_dial=self.check_due=0
        self.pending=0
        self.handled={}
        self.had_prompt=False
        self.route_due=0
        self.route='idle'
        self.last_seen=0
        self.verify_due=0
        self.idle_since=time.monotonic()
        self.thread=None
        self.selection=None
        self.greeted=None
        self.failed=None
        self.ready=threading.Event()
        self.sleeping=threading.Event()
        self.problem=''
        self.last_trace=0
        self.last_dial_notice=0
        self.retry_at=None
        self.retry_used=False

    def event(self,key,value):
        # Never log dialogue text, tokens, audio samples or contacts.
        if key=='status':
            self.status.observe(value)
            if value.startswith('睡眠陪伴中'):
                self.sleeping.set()
            elif value=='通话中 · 正在听' or value.startswith('陪伴通话中'):
                self.sleeping.clear()
                self.ready.set()
            log(str(value))
        elif key=='message' and value[0]=='提示':
            log('通话服务提示 '+str(value[1])[:72])
        elif key=='message' and value[0]=='对方':
            log('收到通话语音并完成识别')

    def run_session(self,selection,opts):
        try:self.session.run(selection,opts)
        except Exception as exc:
            if not self.session.stop.is_set() or still_valid(selection):
                cause=exc.__cause__ or exc
                self.failed=type(cause).__name__
                log('语音会话异常 '+self.failed)
        finally:self.session.cancel()

    def release(self):
        self.session.release_engine()

    def attach(self,selection):
        _,wire=outputs()
        if wire is None:raise RuntimeError('missing cable')
        if not eligible() or not may_start() or not still_valid(selection):return
        self.selection=selection
        # Owner calls are private on the phone. Never play a second local copy.
        opts=dict(monitor=None,gain=.84,voice='best',lang='japanese',
                  threshold=-46,greeting='' if self.greeted==selection else JA_HELLO,cached=True,
                  _reattaching=self.greeted==selection,_owner_verified=True)
        self.ready.clear()
        self.sleeping.clear()
        self.failed=None
        self.session.stop.clear()
        self.last_seen=time.monotonic()
        self.verify_due=self.last_seen+1.5
        self.thread=threading.Thread(target=self.run_session,args=(selection,opts),daemon=True)
        self.thread.start()
        self.greeted=selection
        log('已核实 P 的通话和独占虚拟输入，'+('接入程序接听或拨出的电话' if self.pending else '接管已手动接通的电话'))
        self.pending=0
        self.status.publish('connecting','已接通 P，正在连接语音')

    def scheduled(self,wins,now):
        if now<self.next_dial:return
        self.next_dial=now+45
        if self.pending or self.thread or voice_windows(wins) or not eligible() or not may_start():return
        if outreach.waiting(for_call=True) or not schedule(datetime.now()):return
        targets=[w.NativeWindowHandle for w in wins if w.Name=='QQ' and dial_target(w) is not None]
        if len(targets)!=1:
            if now-self.last_dial_notice>180:
                log('未找到 P 的专属语音通话按钮，暂停本次检查')
                self.last_dial_notice=now
            return
        if not targets[0] or mic_state(self.pid)!='idle' or self.pid!=accounts():return
        # The selected chat can change during account verification. Acquire a
        # fresh button from the same QQ window. Never reuse the first control.
        if fresh_dial_button(self.pid,targets[0]) is None:return
        if not eligible() or not may_start() or mic_state(self.pid)!='idle':return
        # Prevent a proactive sender from starting between the last eligibility
        # check and Invoke. An ambiguous click still consumes the 72-hour slot.
        self.status.publish('connecting','正在复核 P 的定时来电')
        if outreach.waiting(for_call=True,starting=True):return
        reserved_at=datetime.now()
        if not schedule(reserved_at,reserve=True):return
        log('本次定时拨号已占用 72 小时名额')
        button=fresh_dial_button(self.pid,targets[0])
        if (button is not None and eligible() and may_start() and not outreach.waiting(for_call=True,starting=True)
                and mic_state(self.pid)=='idle'
                and call_window(datetime.now()) and invoke(button)):
            self.pending=time.monotonic()+65
            self.status.publish('connecting','正在等待 P 接听')
            self.session.prewarm()
        else:
            log('未能确认本次定时拨号，保留名额记录，不重拨')

    def tick(self):
        now=time.monotonic()
        # A dashboard pause blocks new calls without interrupting a live conversation.
        suspended=SUSPEND.exists()
        if not eligible() and not (suspended and self.thread and self.thread.is_alive()
                                    and not PAUSE.exists() and not EXIT.exists() and not is_manual()):
            self.pending=0
            self.check_due=self.route_due=0
            if self.thread and self.thread.is_alive():self.session.cancel()
            else:self.release()
            if PAUSE.exists() or suspended:self.status.publish('paused','自动通话已暂停')
            else:self.status.publish('manual','语音面板正在手动操作')
            return
        if self.thread and self.thread.is_alive():
            state=mic_state(self.pid)
            if state=='active':self.last_seen=now
            if state in ROUTE_ERRORS or now-self.last_seen>1.8 or not still_valid(self.selection):
                self.session.cancel()
                if state in ROUTE_ERRORS:self.status.publish('error',ROUTE_ERRORS[state])
            else:
                if now>=self.verify_due:
                    self.verify_due=now+1.5
                    windows=voice_windows(all_windows(self.pid))
                    if len(windows)==1 and windows[0].NativeWindowHandle==self.selection[2]:
                        names,buttons=inspect_window(windows[0])
                        verified=connected(names,[n for n,_ in buttons])
                    else:verified=False
                    if not verified:
                        self.session.cancel()
                        self.status.publish('connecting','通话窗口变化，暂停输出并重新核实 P')
                        return
                if self.sleeping.is_set():self.status.publish('active','陪睡中 · 仅本机识别，喊「糖糖，我醒了」恢复')
                elif self.ready.is_set():self.status.publish('active','P 通话中，QQ 正在使用 Cable A')
                else:self.status.publish('connecting','正在连接通话音频')
            return
        if self.thread:
            self.thread=None
            self.idle_since=now
            self.check_due=self.route_due=0
            if self.failed in ('OSError','PortAudioError','TimeoutError') and not self.retry_used:
                self.retry_at=now+1.8
            log('本轮语音会话已结束')
        if self.session.engine and not self.pending and now-self.idle_since>75:self.release()
        if not may_start():
            self.pending=0
            self.status.publish('quiet','安静模式中，自动通话已暂停')
            return
        if now>=self.refresh or not self.pid or not psutil.pid_exists(self.pid):
            self.pid=accounts()
            self.refresh=now+150
            self.check_due=self.route_due=0
        wins=all_windows(self.pid)
        prompts=voice_windows(wins)
        if len(prompts)>1:
            self.status.publish('error','同时出现多个通话窗口，已停止自动操作')
            return
        if now>=self.check_due or (prompts and not self.had_prompt):
            self.problem=required_files() or audio_problem()
            self.check_due=now+(3 if self.problem else 12)
            if not self.problem and self.session.asr is None:self.session.asr=Recognizer()
        self.had_prompt=bool(prompts)
        if self.problem:
            self.status.publish('error',self.problem)
            return
        if self.pending and now>=self.pending:self.pending=0
        if not prompts and not self.pending:
            self.greeted=None
            self.failed=None
            self.retry_at=None
            self.retry_used=False
            self.handled.clear()
        # A fresh read is mandatory for every prompt. Outside a call, avoid a full
        # WASAPI session enumeration on every window poll.
        if prompts or self.pending or self.route!='idle' or now>=self.route_due:
            self.route=mic_state(self.pid)
            self.route_due=now+4
        route=self.route
        if route in ROUTE_ERRORS:
            self.status.publish('error',ROUTE_ERRORS[route])
            return
        if route=='active':
            if prompts:
                if self.failed and self.selection and self.selection[2]==prompts[0].NativeWindowHandle:
                    # Only reconnect audio on a still-connected, reverified call.
                    # Never press a button, redial, or start a new session for another window.
                    if self.retry_at is not None and not self.retry_used and now>=self.retry_at:
                        self.retry_used=True
                        self.retry_at=None
                        target=active_target(self.pid,prompts)
                        if (target==self.selection and self.pid==accounts() and
                                not audio_problem() and mic_state(self.pid)=='active'):
                            self.release()
                            self.session.asr=None
                            self.attach(target)
                            return
                    self.status.publish('error','通话音频异常 '+self.failed+'，请查看 calls.log')
                    return
                target=active_target(self.pid,prompts)
                if target:
                    self.attach(target)
                    return
            self.status.publish('connecting','QQ 正在用 Cable A，等待确认 P 的已接通窗口')
            return
        if prompts and poll_incoming(prompts,self.pid,self.handled,now):
            log('已接听 P 的语音来电')
            self.pending=now+45
            self.session.prewarm()
        if prompts or self.pending:
            self.status.publish('connecting','等待 QQ 接通并核验实际麦克风')
            return
        self.status.publish('ready','语音待命，Cable A 自检通过，接通时核验 QQ 输入')
        self.scheduled(wins,now)

    def close(self):
        self.session.cancel()
        if self.thread:self.thread.join(3)
        if not self.thread or not self.thread.is_alive():self.release()
        self.status.publish('stopped','语音服务已停止')

def main():
    if json.loads((ROOT/'settings.local.json').read_text('utf-8-sig')).get('phone_enabled') is not True:
        raise SystemExit('语音电话未在本机启用。')
    kernel=C.WinDLL('kernel32',use_last_error=True)
    mutex=kernel.CreateMutexW
    mutex.argtypes=[C.c_void_p,C.c_int,C.c_wchar_p]
    mutex.restype=C.c_void_p
    handle=mutex(None,False,'Local\\AmeQQBotVoice'+BOT)
    if not handle or C.get_last_error()==183:return
    (HOME/'daemon.pid').write_text(str(os.getpid()))
    worker=PhoneWorker()
    worker.status.publish('starting','语音服务启动，正在检查 QQ 和音频设备')
    try:
        # Only the active call daemon starts the shared background loader.
        # Diagnostics and duplicate launchers must not reserve a GPU.
        from voice_engine import start_host,host_ready
        available=False
        first_check=time.monotonic()
        recheck=0.
        while not EXIT.exists():
            try:
                now=time.monotonic()
                # Keep an active call responsive. Its synthesis path handles a
                # dropped worker independently and may already be recovering.
                if not worker.thread and (not available or now>=recheck):
                    if not available and not start_host():
                        worker.status.publish('error','语音引擎未能启动，稍后自动重试')
                        time.sleep(2)
                        continue
                    available=host_ready()
                    if not available:
                        waiting=now-first_check<26
                        worker.status.publish('starting' if waiting else 'error',
                                '正在等待语音引擎就绪' if waiting else '语音引擎尚未就绪，正在重试')
                        time.sleep(.45 if waiting else 2.)
                        continue
                    recheck=now+4.
                if EXIT.exists():break
                worker.tick()
                time.sleep(.32 if worker.pending or worker.thread else .55)
            except Exception as exc:
                if worker.thread and worker.thread.is_alive():worker.session.cancel()
                worker.refresh=worker.check_due=0
                msg='等待 QQ 或音频环境恢复'
                if isinstance(exc,ValueError) and str(exc) in ('configuration mismatch','bot mismatch','ambiguous contact','bot unavailable','unexpected process'):
                    msg='请核对糖糖登录账号和 P 的唯一备注'
                worker.status.publish('error',msg+' ('+type(exc).__name__+')')
                if time.monotonic()-worker.last_trace>15:
                    import traceback
                    frames=traceback.extract_tb(exc.__traceback__)
                    log('诊断 '+', '.join(Path(f.filename).name+':'+str(f.lineno) for f in frames[-4:]))
                    worker.last_trace=time.monotonic()
                time.sleep(1.5)
    finally:worker.close()

if __name__=='__main__':
    if '--check' in sys.argv:diagnostic()
    else:main()
