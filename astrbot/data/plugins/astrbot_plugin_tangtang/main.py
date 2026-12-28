"""Only handles the configured private QQ pair. Other adapters keep their pipeline."""
from pathlib import Path
import json,sys
from astrbot.api.event import filter, AstrMessageEvent
from astrbot.api.star import Star,Context

ROOT=Path(__file__).resolve().parents[4]
sys.path.insert(0,str(ROOT/'relay'))
try:
    from tang_inbox import Inbox,BOT,USER
    from qq_chat_peer import CALL_OWNER, chat_config, check_whitelist
finally:
    sys.path.pop(0)

class TangTang(Star):
    def __init__(self,context:Context):
        super().__init__(context)
        def load(name):return json.loads((ROOT/name).read_text('utf-8-sig'))
        cfg=chat_config(load('proactive/config.json'))
        if (str(cfg['bot_self_id']),str(cfg['owner_user_id']))!=(BOT,USER):
            raise ValueError('QQ pair mismatch')
        settings=load('astrbot/data/cmd_config.json')['platform_settings']
        check_whitelist(settings)
        self.inbox=Inbox(ROOT/'ame_voice/persona.sqlite',cfg,settings,self.logger)

    @filter.event_message_type(filter.EventMessageType.PRIVATE_MESSAGE,priority=10000)
    async def tang_receive(self,event:AstrMessageEvent):
        # Never hand the paused account to another handler if a stale event appears.
        if (USER != CALL_OWNER and event.get_platform_name() == 'aiocqhttp'
                and event.get_platform_id() == 'qq' and event.is_private_chat()
                and str(event.get_self_id()) == BOT and str(event.get_sender_id()) == CALL_OWNER):
            event.stop_event()
            return
        await self.inbox.handle(event)

    async def terminate(self):
        self.inbox.close()
