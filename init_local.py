"""Initialize a new, isolated installation. No login, messages or remote requests."""
from __future__ import annotations

import json
from pathlib import Path
import re
import secrets

ROOT = Path(__file__).resolve().parent


def read(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8-sig"))


def encoded(data):
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def create(bot, chat_user, call_owner=None, *, qq_exe=None, astrbot_exe=None):
    call_owner = call_owner or chat_user
    ids = bot, chat_user, call_owner
    if not all(isinstance(x, str) and re.fullmatch(r"[1-9][0-9]{4,11}", x) for x in ids):
        raise ValueError("账号应为 5 至 12 位数字，首位不能是零。")
    if bot in ids[1:]:
        raise ValueError("机器人不能作为自己的私聊或电话联系人。")

    settings = read("settings.example.json")
    settings.update(bot=bot, chat_user=chat_user, call_owner=call_owner, install_root=str(ROOT),
                    qq_exe=qq_exe or str(Path("C:/Program Files/Tencent/QQNT/QQ.exe")),
                    astrbot_exe=astrbot_exe or str(Path.home() / ".local/bin/astrbot.exe"))
    relay = read("relay/config.example.json")
    proactive = read("proactive/config.example.json")
    proactive.update(bot_self_id=int(bot), owner_user_id=int(call_owner),
                     owner_umo="qq:FriendMessage:" + call_owner)
    for obj, keys in ((relay, ("memory_dir", "log_file")),
                      (proactive, ("memory_dir", "log_file", "pid_file", "relay_api_key_file",
                                   "snowluma_http_token_file"))):
        for key in keys:
            path = (ROOT / obj[key]).resolve()
            if not path.is_relative_to(ROOT):
                raise ValueError("模板路径不属于当前安装目录。")
            obj[key] = str(path)
    secret = secrets.token_urlsafe(40)
    env = (ROOT / "relay/.env.example").read_text("utf8")
    if env.splitlines().count("RELAY_API_KEY=") != 1:
        raise ValueError("中继凭据模板错误。")
    files = {
        "relay/config.json": encoded(relay),
        "relay/trio.json": encoded(read("relay/trio.example.json")),
        "relay/.env": env.replace("RELAY_API_KEY=", "RELAY_API_KEY=" + secret),
        "relay/prompts/persona.txt": (ROOT / "relay/prompts/persona.example.txt").read_text("utf8"),
        "proactive/config.json": encoded(proactive),
        "secrets/relay_api_key.txt": secret + "\n",
        "secrets/onebot_ws_token.txt": secrets.token_urlsafe(40) + "\n",
        "secrets/snowluma_http_token.txt": secrets.token_urlsafe(40) + "\n",
        "ame_voice/omni/local.key": secrets.token_bytes(32),
        "settings.local.json": encoded(settings),
    }
    folders = ("memory", "logs", "secrets", "astrbot/data", "ame_voice/omni", "proactive",
               "relay", "relay/prompts")
    for name in (*folders, *files):
        path = ROOT / name
        if path.resolve() != path or path.is_symlink() or path.is_junction():
            raise ValueError("初始化不跟随目录联接或符号链接。")
        if name in files and path.exists():
            raise FileExistsError(f"已有 {name}，未覆盖。请使用全新目录。")
    for folder in folders:
        (ROOT / folder).mkdir(parents=True, exist_ok=True)
    # Keep the binding marker last. An incomplete installation cannot start.
    for name, data in files.items():
        with (ROOT / name).open("xb") as handle:
            handle.write(data if isinstance(data, bytes) else data.encode("utf-8"))


def main():
    print("为此目录创建独立配置。全程离线，不修改已初始化的文件。")
    bot = input("机器人 QQ 号 > ").strip()
    peer = input("唯一聊天联系人 QQ 号 > ").strip()
    owner = input("电话联系人 QQ 号，回车沿用聊天号 > ").strip()
    try:
        create(bot, peer, owner)
    except (FileExistsError, ValueError) as exc:
        raise SystemExit(str(exc)) from None
    print("已创建独立配置。下一步请阅读 docs/deploy.md 并填写 relay/.env。")


if __name__ == "__main__":
    main()
