"""Check local QQ login + AstrBot adapter. Never send an IM for a connection event."""
import asyncio, time, json, ctypes
from pathlib import Path
import aiohttp
import outreach

class Probe:
    def __init__(self,session,cfg):
        self.session,self.cfg,self.ticket=session,cfg,''
    async def fetch(self,route,data=None,token=''):
        url='http://127.0.0.1:'+route
        async with self.session.request('GET' if data is None else 'POST',url,json=data,
                headers={'Authorization':'Bearer '+token} if token else {},
                timeout=aiohttp.ClientTimeout(total=3),allow_redirects=False) as resp:
            if resp.status!=200:raise ConnectionError()
            return await resp.json(content_type=None)
    async def check(self):
        uid=int(self.cfg['bot_self_id'])
        from qq_chat_peer import BOT
        if str(uid)!=BOT:return False
        key=Path(self.cfg['snowluma_http_token_file']).read_text(encoding='utf-8-sig').strip()
        login=await self.fetch('3000/get_login_info',{'self_id':uid},key)
        if login.get('status')!='ok' or str((login.get('data') or {}).get('user_id'))!=str(uid):
            return False
        if not self.ticket:
            file=Path(self.cfg['snowluma_http_token_file']).with_name('snowluma_webui.txt')
            pwd=next(line.split('=',1)[1] for line in file.read_text(encoding='utf-8-sig').splitlines()
                     if line.startswith('password='))
            self.ticket=(await self.fetch('5099/api/login',{'password':pwd}))['token']
        try:
            peers=(await self.fetch('5099/api/connections',token=self.ticket))['list']
        except Exception:
            self.ticket=''
            raise
        return any(str(row.get('uin'))==str(uid) and any(
            item.get('name')=='astrbot' and item.get('status')=='ok' for item in row.get('adapters',[]))
            for row in peers)

class Monitor:
    def __init__(self,db):
        self.db,self.failures=db,0
    def sample(self,online,now):
        self.failures=0 if online else self.failures+1
        if self.failures in (1,2):return ''
        return outreach.link_state(self.db,online,now)

def notice(change):
    text=('QQ 已重新连接。' if change=='up' else '糖糖暂时离线。请检查 QQ 登录和本机消息服务，或双击「启动糖糖」。')
    # Local, timed notification. No focus-stealing flags, no private data.
    ctypes.windll.user32.MessageBoxTimeoutW(None,text,'糖糖 · QQ 连接',0x40,0,6500)

async def watch(session,cfg,logger,db):
    monitor=Monitor(db)
    probe=Probe(session,cfg)
    while True:
        try:
            try:ok=await probe.check()
            except Exception:ok=False
            change=await asyncio.to_thread(monitor.sample,ok,time.time())
            if change:
                logger.info("local QQ link %s",change)
                if not await asyncio.to_thread(outreach.quiet_until,db):
                    await asyncio.to_thread(notice,change)
        except Exception as exc:logger.warning("local link monitor %s",type(exc).__name__)
        await asyncio.sleep(10)
