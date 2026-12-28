"""Windows desktop entry for the existing private QQ services."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import http.client
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time

import psutil

ROOT = Path(__file__).resolve().parent
LOG = ROOT / 'logs'
VOICE = ROOT / 'ame_voice'
PY = ROOT / 'relay/.venv/Scripts/python.exe'
sys.path.insert(0,str(ROOT/'relay'))
from qq_chat_peer import BOT as SELF_ID, CALL_OWNER
LOCAL = json.loads((ROOT/'settings.local.json').read_text(encoding='utf-8-sig'))
ASTR = Path(LOCAL['astrbot_exe'])
NODE = ROOT / 'snowluma/node.exe'
QQ = Path(LOCAL['qq_exe'])
CLASH = Path(LOCAL['proxy_exe']) if LOCAL.get('proxy_exe') else None
BOT,OWNER = int(SELF_ID),int(CALL_OWNER)
PHONE = LOCAL.get('phone_enabled') is True
log = logging.getLogger('start')
events = queue.SimpleQueue()


class StartupError(Exception):
    """Only user-facing text, never API responses."""


def report(text, step):
    log.info('%s', text)
    events.put((text, step))


def once():
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    mutex = kernel.CreateMutexW
    mutex.restype = wintypes.HANDLE
    mutex.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
    # Windows releases the handle on exit, even if startup is interrupted.
    handle = mutex(None, False, r'Local\TangTangDesktop'+str(BOT))
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    return ctypes.get_last_error() != 183


def spawn(name, exe, args, cwd, desktop=False):
    if not exe.is_file():
        raise StartupError(f'找不到 {name} 的启动程序，请检查 {exe.name}。')
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = subprocess.SW_HIDE
    env = dict(os.environ, PYTHONUTF8='1', PYTHONIOENCODING='utf-8')
    with (LOG / f'{name}.out.log').open('ab') as out, (LOG / f'{name}.err.log').open('ab') as err:
        proc = subprocess.Popen([str(exe), *map(str, args)], cwd=cwd,
            stdin=subprocess.DEVNULL, stdout=out, stderr=err, startupinfo=si,
            creationflags=0 if desktop else subprocess.CREATE_NO_WINDOW, env=env)
    log.info('started %s pid=%s', name, proc.pid)
    return proc


def matches(process, script):
    try:
        if process.name().lower() not in ('python.exe', 'pythonw.exe'):
            return False
        for arg in process.cmdline()[1:]:
            if Path(arg).name.lower() == script.name.lower():
                return (Path(process.cwd()) / arg).resolve() == script
    except (psutil.Error, OSError, ValueError):
        pass
    return False


def registered(pidfile, script):
    try:
        return matches(psutil.Process(int(pidfile.read_text(encoding='utf-8-sig'))), script)
    except (ValueError, OSError, psutil.Error):
        return False


def running(script):
    return any(matches(p, script) for p in psutil.process_iter())


def until(check, seconds):
    end = time.monotonic() + seconds
    while True:
        if check():
            return True
        if time.monotonic() >= end:
            return False
        time.sleep(.45)


def sockets():
    return [(c.laddr.port, c.status, c.pid) for c in psutil.net_connections('tcp')
            if c.status in ('LISTEN','ESTABLISHED') and c.laddr.port in (3000,5099,6185,6198,6199,7897)]


def ports():
    return {port: pid for port, state, pid in sockets() if state == 'LISTEN'}


def api(port, endpoint, payload=None, token=None):
    # Direct loopback connection only. No proxies or redirects.
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=2)
    try:
        headers = {'Content-Type':'application/json'}
        if token:
            headers['Authorization'] = 'Bearer ' + token
        body = json.dumps(payload).encode() if payload is not None else None
        conn.request('POST' if body is not None else 'GET', endpoint, body, headers)
        res = conn.getresponse()
        if res.status == 200:
            data = json.loads(res.read())
            if isinstance(data, dict):
                return data
    except (OSError, http.client.HTTPException, ValueError):
        pass
    finally:
        conn.close()
    return {}


def preflight():
    cfg = json.loads((ROOT / 'proactive/config.json').read_text(encoding='utf-8-sig'))
    if (int(cfg['bot_self_id']), int(cfg['owner_user_id'])) != (BOT, OWNER):
        raise StartupError('糖糖的账号或联系人配置有变化，请先检查。')
    for file in (PY, ASTR, NODE, ROOT/'relay/relay.py', ROOT/'snowluma/index.mjs',
                 ROOT/'proactive/proactive.py', *((VOICE/'calls.py', VOICE/'.venv/Scripts/pythonw.exe') if PHONE else ())):
        if not file.is_file():
            raise StartupError(f'缺少 {file.name}，请检查糖糖的安装目录。')
    token = Path(cfg['snowluma_http_token_file']).read_text(encoding='utf-8-sig').strip()
    if not token:
        raise StartupError('QQ 连接凭据为空，请检查本机配置。')
    return cfg, token


def link_ready(token):
    listeners = ports()
    if not listeners.get(3000):
        return False
    # Never give the local API credential to another port owner.
    try:
        if Path(psutil.Process(listeners[3000]).exe()) != NODE:
            raise StartupError('本机 3000 端口被其他程序占用，请检查后重试。')
    except psutil.NoSuchProcess:
        return False
    login = api(3000, '/get_login_info', {'self_id':BOT}, token)
    uid = (login.get('data') or {}).get('user_id')
    if uid and str(uid) != str(BOT):
        raise StartupError(f'当前不是糖糖的账号。请登录 QQ {BOT} 后再双击。')
    return (str(uid) == str(BOT) and login.get('status') == 'ok'
            and any(port == 6199 and state == 'ESTABLISHED' and pid == listeners.get(6199)
                    for port, state, pid in sockets()))


def worker(label, script, pidfile, exe):
    if registered(pidfile, script):
        return
    if not running(script):
        spawn(label, exe, ['-B', '-X', 'utf8', script], script.parent)
    if not until(lambda: registered(pidfile, script), 15):
        raise StartupError(f'{label} 未能启动，请查看 logs 文件夹。')

def phone_notice():
    """A live pid only proves the process exists. Wait for its audio and account checks."""
    from ame_voice.phone_status import read_status, RUNNING
    started = time.monotonic()
    end = started + 16
    while time.monotonic() < end:
        try:
            pid = int((VOICE/'daemon.pid').read_text(encoding='utf-8-sig'))
        except (ValueError, OSError):
            pid = 0
        status = read_status(pid, VOICE/'call-status.json') if pid else None
        # Extend only for a live, still-importing model host, not a missing service.
        if status and status['phase']=='starting':end = started + 35
        if status and status['phase'] != 'starting':
            if status['phase'] not in RUNNING:
                raise StartupError('聊天已连接。通话未就绪，' + status['detail'])
            return status['detail']
        time.sleep(.25)
    raise StartupError('聊天已连接。未收到通话自检结果，请查看 ame_voice 下的 calls.log。')


def start():
    report('检查本机设置', 1)
    cfg, token = preflight()
    apps = {p.info['name'].lower() for p in psutil.process_iter(['name']) if p.info['name']}
    if CLASH and 7897 not in ports() and 'clash-verge.exe' not in apps and CLASH.is_file():
        spawn('clash', CLASH, [], CLASH.parent, True)
    if 'qq.exe' not in apps:
        spawn('QQ', QQ, [], QQ.parent, True)
    report('连接聊天和记忆服务', 2)
    script = ROOT / 'relay/relay.py'
    if 6198 not in ports() and not running(script):
        spawn('relay', PY, [script], script.parent)
    if not until(lambda: api(6198, '/health').get('continuity') is True, 25):
        raise StartupError('聊天服务无响应，请查看 logs 里的 relay.err.log。')
    report('启动 QQ 消息服务', 3)
    if not ({6185, 6199} & ports().keys()) and 'astrbot.exe' not in apps:
        spawn('astrbot', ASTR, ['run'], ROOT/'astrbot')
    if not until(lambda: {6185,6199} <= ports().keys(), 55):
        raise StartupError('QQ 消息服务没能就绪，请查看 astrbot.err.log。')
    report('等待糖糖的 QQ 登录', 4)
    if not ({5099, 3000} & ports().keys()):
        if not any(p.info['exe'] and Path(p.info['exe']) == NODE for p in psutil.process_iter(['exe'])):
            spawn('snowluma', NODE, ['./index.mjs'], NODE.parent)
    if not until(lambda: 5099 in ports(), 30):
        raise StartupError('本机 QQ 连接服务无响应，请查看 snowluma.err.log。')
    if not until(lambda: link_ready(token), 12):
        report(f'请确认 QQ 已登录 {BOT}', 4)
        if not until(lambda: link_ready(token), 48):
            raise StartupError(f'未连上糖糖，请在电脑版 QQ 登录 {BOT} 后再双击。')
    report('检查主动消息和语音通话', 5)
    scheduler = ROOT / 'proactive/proactive.py'
    pidfile = Path(cfg['pid_file'])
    if cfg.get('enabled', True):
        worker('proactive', scheduler, pidfile, PY)
    phone='通话未开启'
    if PHONE:
        (VOICE/'exit.flag').unlink(missing_ok=True)
        worker('calls', VOICE/'calls.py', VOICE/'daemon.pid', VOICE/'.venv/Scripts/pythonw.exe')
        report('核对糖糖账号、虚拟麦克风和语音服务', 5)
        phone = phone_notice()
    if (PHONE and not registered(VOICE/'daemon.pid', VOICE/'calls.py')) or (
            cfg.get('enabled', True) and not registered(pidfile, scheduler)):
        raise StartupError('后台服务意外退出，请查看 logs 文件夹。')
    if not link_ready(token) or not api(6198,'/health').get('ok'):
        raise StartupError('连接刚刚中断，请稍候再双击。')
    notes = ['QQ 聊天已连接', phone]
    if not cfg.get('enabled', True):
        notes.append('主动消息已关闭')
    if CLASH and 7897 not in ports():
        notes.append('本机代理未连接，部分模型可能受限')
    report('，'.join(notes), 6)


def run():
    try:
        start()
        return 0
    except StartupError as exc:
        report(str(exc), -1)
    except Exception as exc:
        # Log the failing source line, not request data or secrets.
        import traceback
        log.error('%s at %s', type(exc).__name__,
                  [(Path(x.filename).name, x.lineno) for x in traceback.extract_tb(exc.__traceback__)])
        report('启动中断，请查看 logs\\start-tang.log。', -1)
    return 1


def show_status():
    import tkinter as tk
    from tkinter import font
    window = tk.Tk()
    window.withdraw()
    window.title('启动糖糖')
    window.resizable(False, False)
    window.configure(bg='#fff8fb')
    icon = ROOT / 'tang.ico'
    if icon.is_file():
        window.iconbitmap(str(icon))
    heading = font.Font(family='Microsoft YaHei UI', size=15, weight='bold')
    body = font.Font(family='Microsoft YaHei UI', size=10)
    width = max(350, body.measure('消息') * 13)
    title = tk.Label(window, text='糖糖正在上线', bg='#fff8fb', fg='#4a2946', font=heading)
    title.pack(anchor='w', padx=22, pady=(18, 5))
    detail = tk.Label(window, text='正在准备…', bg='#fff8fb', fg='#71586f', font=body,
                      wraplength=width, justify='left')
    detail.pack(anchor='w', padx=22)
    bar = tk.Canvas(window, bg='#f1ddea', width=width, height=5, highlightthickness=0)
    bar.pack(padx=24, pady=(16, 22))
    fill = bar.create_rectangle(0, 0, 0, 6, fill='#dd659c', width=0)
    # Closing the status window leaves the startup job running.
    window.protocol('WM_DELETE_WINDOW', window.withdraw)
    window.update_idletasks()
    area = wintypes.RECT()
    ctypes.windll.user32.SystemParametersInfoW(48, 0, ctypes.byref(area), 0)
    x = max(0, area.right - window.winfo_reqwidth() - 36)
    y = max(0, area.bottom - window.winfo_reqheight() - 100)
    window.geometry(f'+{x}+{y}')
    window.deiconify()
    code = [1]
    def refresh():
        while not events.empty():
            text, step = events.get_nowait()
            detail.configure(text=text)
            bar.coords(fill, 0, 0, width*(step/6 if step > 0 else 1), 6)
            if step in (6, -1):
                code[0] = int(step < 0)
                title.configure(text='糖糖已上线' if step == 6 else '还差一步')
                bar.itemconfigure(fill, fill='#41ad93' if step == 6 else '#d78b40')
                window.protocol('WM_DELETE_WINDOW', window.destroy)
                window.after(3100 if step == 6 else 25000, window.destroy)
                return
        window.after(110, refresh)
    threading.Thread(target=run, name='startup', daemon=True).start()
    refresh()
    window.mainloop()
    return code[0]


def main():
    if not once():
        return 0
    LOG.mkdir(exist_ok=True)
    handler = RotatingFileHandler(LOG/'start-tang.log', maxBytes=256000, backupCount=1, encoding='utf8')
    handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
    log.setLevel(logging.INFO)
    log.addHandler(handler)
    if '--quiet' in sys.argv:
        return run()
    try:
        return show_status()
    except (ImportError, OSError, RuntimeError) as exc:
        log.warning('status display unavailable: %s', type(exc).__name__)
        return run()


if __name__ == '__main__':
    sys.exit(main())
