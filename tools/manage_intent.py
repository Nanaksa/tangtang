"""Manage only this installation's optional GPT classifier. Windows DPAPI."""
import argparse
import getpass
import json
from pathlib import Path
import sys
import warnings

root = Path(__file__).resolve().parents[1]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=["install", "enable", "disable", "status"])
    action = p.parse_args().action
    if sys.platform != "win32":
        raise SystemExit("需要 Windows 用户凭据保护。")
    sys.path.insert(0, str(root / "relay"))
    import qq_chat_peer  # validates binding and install root
    import intent_secret as store
    if action == "install":
        if not sys.stdin.isatty():
            raise SystemExit("请在本机交互终端中运行。")
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            secret = getpass.getpass("仅用于分类的受限项目密钥（输入不显示） > ")
        store._store(secret.strip().encode("ascii"), enable=False)
        print("凭据已在当前 Windows 用户下加密。尚未开启。")
    elif action == "enable":
        if not store.load():
            store._set_enabled(True)
    elif action == "disable" and (store._ROOT / store._FLAG_FILE).exists():
        store._set_enabled(False)
    enabled = json.loads((root / "relay/config.json").read_text("utf-8-sig")).get("official_intent_enabled")
    print("配置开关", enabled is True, "本机开关及凭据可用", bool(store.load()))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        raise SystemExit(f"未完成，请检查本地配置及凭据状态（{type(exc).__name__}）。") from None
