"""Separate the only private chat peer from the original, unchanged call binding."""
from pathlib import Path
import json
import re

def _accounts():
    root=Path(__file__).resolve().parents[1]
    try:
        cfg=json.loads((root/'settings.local.json').read_text(encoding='utf-8-sig'))
        pair=tuple(cfg[k] for k in ('bot','call_owner','chat_user'))
        if (Path(cfg['install_root']).resolve() == root
                and all(isinstance(x,str) and re.fullmatch(r'[1-9][0-9]{4,11}',x) for x in pair)
                and pair[0] not in pair[1:]):
            return pair
    except (OSError,ValueError,TypeError,KeyError):
        pass
    raise RuntimeError('请先在本安装目录运行 init_local.py，核对三个账号。')

BOT,CALL_OWNER,USER=_accounts()
UMO = 'qq:FriendMessage:' + USER


def chat_config(base):
    # The launcher and phone still use the original file. Never mutate it, even in memory.
    if (str(base.get("bot_self_id")) != BOT or str(base.get("owner_user_id")) != CALL_OWNER
            or base.get("owner_umo") != "qq:FriendMessage:" + CALL_OWNER):
        raise ValueError("unexpected original QQ pair")
    return dict(base, owner_user_id=int(USER), owner_umo=UMO)


def require_pair(cfg):
    if (str(cfg.get("bot_self_id")) != BOT or str(cfg.get("owner_user_id")) != USER
            or cfg.get("owner_umo", UMO) != UMO):
        raise ValueError("recipient configuration changed")


def check_whitelist(settings):
    if (settings.get("enable_id_white_list") is not True or settings.get("id_whitelist") != [UMO]
            or settings.get("wl_ignore_admin_on_friend",False) is not False
            or UMO in settings.get("id_blacklist", [])):
        raise ValueError("unexpected private whitelist")
