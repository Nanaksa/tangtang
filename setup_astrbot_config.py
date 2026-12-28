#!/usr/bin/env python3
"""Apply the fresh QQ dual-model configuration to AstrBot data/cmd_config.json."""

from __future__ import annotations

import argparse
import json
import shutil
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent
CONFIG_PATH = BASE / "astrbot" / "data" / "cmd_config.json"
ENV_PATH = BASE / "relay" / ".env"
def load_env() -> dict[str, str]:
    values: dict[str, str] = {}
    for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()
    return values


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--owner-qq", help="你的 QQ 号（白名单只放行这个号）")
    parser.add_argument("--platform-id", default="qq")
    args = parser.parse_args()

    env = load_env()
    relay_key = env["RELAY_API_KEY"]

    import sys
    sys.path.insert(0,str(BASE/'relay'))
    from qq_chat_peer import USER
    owner_qq = USER if args.owner_qq is None else str(args.owner_qq).strip()
    if owner_qq!=USER or args.platform_id!='qq':
        raise SystemExit('与本机私聊绑定不一致')
    ws_token=(BASE/'secrets'/'onebot_ws_token.txt').read_text('utf8').strip()
    if len(ws_token)<32 or not relay_key:raise SystemExit('请先初始化本地凭据')
    if not owner_qq.isdigit():
        raise SystemExit("owner-qq must be digits")

    raw = CONFIG_PATH.read_text(encoding="utf-8-sig")
    cfg = json.loads(raw)
    backup = CONFIG_PATH.with_name(
        f"cmd_config.json.before-qq-dual-{time.strftime('%Y%m%d-%H%M%S')}"
    )
    backup.write_text(raw, encoding="utf-8")

    platform_id = args.platform_id
    cfg["platform"] = [
        {
            "id": platform_id,
            "type": "aiocqhttp",
            "enable": True,
            "ws_reverse_host": "127.0.0.1",
            "ws_reverse_port": 6199,
            "ws_reverse_token": ws_token,
        }
    ]

    relay_source = {
        "id": "dual_relay",
        "provider": "openai",
        "type": "openai_chat_completion",
        "provider_type": "chat_completion",
        "key": [relay_key],
        "api_base": "http://127.0.0.1:6198/v1",
        "timeout": 120,
        "proxy": "",
        "custom_headers": {},
        "enable": True,
    }
    cfg["provider_sources"] = [relay_source]
    cfg["provider"] = [
        {
            "id": "dual_relay/dual-chat",
            "enable": True,
            "provider_source_id": "dual_relay",
            "model": "dual-chat",
            "modalities": ["text"],
            "custom_extra_body": {},
            "max_context_tokens": 64000,
        },
    ]

    ps = cfg.setdefault("provider_settings",{})
    ps.update(
        {
            "enable": True,
            "default_image_caption_provider_id": "aihubmix/gemini-4-hydrogen",
            "image_caption_prompt": "请用中文客观、简洁地描述这张图片的内容；如果图中包含文字，请一并转述。保持画面原有细节和程度，不要省略关键信息，不要添加提醒或解释。",
            "wake_prefix": "",
            "web_search": False,
            "display_reasoning_text": False,
            "identifier": False,
            "group_name_display": False,
            "datetime_system_prompt": False,
            "persona_pool": ["*"],
            "prompt_prefix": "{{prompt}}",
            "streaming_response": True,
            "show_tool_use_status": False,
            "show_tool_call_result": False,
            "buffer_intermediate_messages": False,
            "unsupported_streaming_strategy": "turn_off",
            "provider_pool": ["*"],
        }
    )

    agent = cfg.setdefault("agent", {})
    agent["runtime"] = "astrbot"
    ac = agent.setdefault("config", {})
    ac.setdefault("model", {}).update(
        {
            "provider_id": "dual_relay/dual-chat",
            "fallback_provider_ids": [],
            "request_max_retries": 2,
        }
    )
    ac.setdefault("compression", {}).update(
        {
            "max_turns": 6,
            "trim_turns": 2,
            "overflow_strategy": "truncate_by_turns",
        }
    )
    ac.setdefault("persona", {}).update(
        {
            "persona_id": "default",
            "safety_mode": False,
        }
    )

    pl = cfg.setdefault("platform_settings",{})
    pl.update(
        {
            "unique_session": False,
            "enable_id_white_list": True,
            "id_whitelist": [f"{platform_id}:FriendMessage:{owner_qq}"],
            "id_whitelist_log": True,
            "wl_ignore_admin_on_group": False,
            "wl_ignore_admin_on_friend": False,
            "reply_with_mention": False,
            "reply_with_quote": False,
            "no_permission_reply": False,
            "empty_mention_waiting": False,
            "empty_mention_waiting_need_reply": False,
            "friend_message_needs_wake_prefix": False,
            "ignore_bot_self_message": True,
            "ignore_at_all": True,
            "rate_limit": {"time": 60, "count": 30, "strategy": "stall"},
        }
    )
    pl.setdefault("segmented_reply",{}).update(
        {
            "enable": True,
            "only_llm_result": True,
            "interval_method": "random",
            "interval": "1.0,2.5",
            "log_base": 2.6,
            "words_count_threshold": 500,
            "split_mode": "regex",
            "regex": r"[^\n。？！~…]+(?:[。？！~…]+)?",
            "split_words": ["。", "？", "！", "~", "…"],
            "content_cleanup_rule": "[。.]+(?=\\s*\\Z)",
        }
    )

    cfg["admins_id"] = ["astrbot"]
    cfg["wake_prefix"] = ["/"]
    cfg.setdefault("dashboard",{})["host"] = "127.0.0.1"
    cfg["dashboard"]["port"] = 6185
    cfg["timezone"] = "Asia/Shanghai"
    cfg["log_level"] = "INFO"
    cfg["http_proxy"] = ""

    # The private plugin owns dispatch. Keep upstream credentials in the relay.
    ps["default_image_caption_provider_id"] = ""
    ps["enable"] = False
    ps["streaming_response"] = False
    pl["id_whitelist_log"] = False
    pl["segmented_reply"].update(enable=True,interval="0.4,0.8",words_count_threshold=16000)
    CONFIG_PATH.write_text(
        json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"wrote {CONFIG_PATH}")
    print(f"backup {backup}")
    print("Private whitelist configured for one contact.")


if __name__ == "__main__":
    main()
