"""Local-only, value-redacting deployment checks. Does not start services."""
import argparse
import hmac
import importlib.util
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
failures = []


def check(name, ok):
    if not ok:
        failures.append(name)
    print("[OK]" if ok else "[待配置]", name)


def read(path):
    return json.loads((ROOT / path).read_text("utf-8-sig"))


def bound(p):
    return Path(p).is_absolute() and Path(p).resolve().is_relative_to(ROOT)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--ready", action="store_true", help="核对模型、QQ 及 AstrBot 上线所需配置")
    parser.add_argument("--voice", action="store_true", help="核对独立语音资源")
    args = parser.parse_args()
    check("Python 3.12 及以上", sys.version_info >= (3, 12))
    check("aiohttp", importlib.util.find_spec("aiohttp") is not None)
    if not (ROOT / "settings.local.json").exists():
        raise SystemExit("请先运行 init_local.py。")
    sys.path.insert(0, str(ROOT / "relay"))
    import qq_chat_peer as peers
    cfg = read("settings.local.json")
    relay = read("relay/config.json")
    base = read("proactive/config.json")
    private = peers.chat_config(base)
    peers.require_pair(private)
    check("私聊目标与电话绑定各自匹配", True)
    check("中继仅限回环地址", relay["host"] == "127.0.0.1" and relay["port"] == 6198)
    check("记忆、日志和本地凭据路径", all(bound(row[k]) for row in (relay, base)
          for k in ("memory_dir", "log_file", "relay_api_key_file", "snowluma_http_token_file", "pid_file") if k in row))
    env = dict(line.split("=", 1) for line in (ROOT / "relay/.env").read_text("utf-8-sig").splitlines()
               if "=" in line and not line.startswith("#"))
    key = (ROOT / "secrets/relay_api_key.txt").read_text("utf8").strip()
    check("中继凭据成对", len(key) >= 32 and hmac.compare_digest(key, env.get("RELAY_API_KEY", "")))
    check("聊天模型设置", read("relay/trio.json").get("hydrogen_only") is True and
          relay["google_gemini"]["model"] == relay["gemini"]["model"] == "gemini-4-hydrogen")
    check("本地人设", bool((ROOT / "relay/prompts/persona.txt").read_text("utf8").strip()))
    if relay.get("official_intent_enabled") is True:
        import intent_secret
        check("本机分类开关及已加密凭据", bool(intent_secret.load()))
    if args.ready:
        for k in ("GOOGLE_AI_API_KEY", "AIHUBMIX_API_KEY", "DEEPSEEK_API_KEY"):
            check(k + " 已填写", bool(env.get(k, "").strip()))
        for k in ("qq_exe", "astrbot_exe"):
            check(k, Path(cfg[k]).is_file())
        for n in ("snowluma/node.exe", "snowluma/index.mjs", "relay/.venv/Scripts/python.exe",
                  "secrets/onebot_ws_token.txt", "secrets/snowluma_http_token.txt"):
            check(n, (ROOT / n).is_file())
        settings = ROOT / "astrbot/data/cmd_config.json"
        check("AstrBot 已配置", settings.is_file())
        if settings.is_file():
            data = read(settings)
            peers.check_whitelist(data["platform_settings"])
            check("单一白名单", True)
            platforms = data.get("platform", [])
            ws = (ROOT / "secrets/onebot_ws_token.txt").read_text("utf8").strip()
            check("OneBot 本机反向连接与凭据", len(platforms) == 1 and
                  platforms[0].get("ws_reverse_host") == "127.0.0.1" and
                  platforms[0].get("ws_reverse_port") == 6199 and len(ws) >= 32 and
                  hmac.compare_digest(ws, platforms[0].get("ws_reverse_token", "")))
        if base.get("enabled"):
            check("主动联系需要网关状态凭据", (ROOT / "secrets/snowluma_webui.txt").is_file())
    if cfg.get("phone_enabled"):
        check("指定机器人昵称", bool(cfg.get("bot_nickname", "").strip()))
    if args.voice or cfg.get("phone_enabled") or base.get("voice_enabled"):
        sys.path.insert(0, str(ROOT / "ame_voice"))
        import omni_link
        files = list(omni_link.required_voice_files())
        if cfg.get("phone_enabled") or args.voice:
            files += [ROOT / "ame_voice" / x for x in ["loopback.exe", ".venv/Scripts/pythonw.exe",
                      "asr/model.int8.onnx", "asr/tokens.txt", "asr/silero_vad.onnx"]]
        for f in files:
            label = str(f.relative_to(ROOT)) if f.is_relative_to(ROOT) else "外部语音解释器"
            check(label, f.is_file())
        check("语音进程本地凭据长度", len(omni_link.secret()) == 32)
    print("仅检查本机配置，未验证外部服务或 QQ 实际收发。")
    return int(bool(failures))


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        raise SystemExit("检查中断，请核对本机配置、依赖及文件是否齐全（" + type(error).__name__ + "）。") from None
