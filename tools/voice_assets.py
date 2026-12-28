"""Create deployment-local voice indexes from recordings supplied by the operator."""
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "ame_voice"


def read(name):
    return json.loads((ROOT / name).read_text("utf-8-sig"))


def main():
    refs = read("omni/refs.example.json")
    source = read("omni/transcripts.local.json")
    voices = read("voice/voices.example.json")
    if set(refs) != set(source):
        raise ValueError("请按 refs.example.json 中的六个名称提供录音文本。")
    for key in refs:
        wav = ROOT / "omni/refs" / (key + ".wav")
        text = source[key]
        if not isinstance(text, str) or not text.strip() or not wav.is_file():
            raise ValueError("缺少参考录音或文字 " + key)
        data = wav.read_bytes()
        if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
            raise ValueError("不支持的 WAV 文件 " + key)
        refs[key] = {"text": text.strip(), "sha": hashlib.sha256(data).hexdigest()}
    for v in voices.values():
        v["text"] = refs[v["ref"]]["text"]
    runtime = read("omni/runtime.example.json")
    runtime["python"] = str(ROOT / "omni/runtime/Scripts/python.exe")
    items = [("omni/refs.json", refs), ("voice/voices.json", voices), ("omni/runtime.json", runtime)]
    if any((ROOT / n).exists() for n, _ in items):
        raise SystemExit("已有语音索引。请先单独备份，避免覆盖。")
    for name, obj in items:
        with (ROOT / name).open("x", encoding="utf8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
    print("已生成本机语音索引。未启动语音进程。")


if __name__ == "__main__":
    main()
