import asyncio
import json
import sys
from pathlib import Path

import aiohttp


async def main():
    import os
    if os.environ.get('TANG_MANUAL_DIAGNOSTICS')!='yes':
        raise SystemExit('仅限独立测试环境。请先阅读部署说明。')
    key = (Path(__file__).resolve().parents[1]/'secrets/relay_api_key.txt').read_text().strip()
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    base = "http://127.0.0.1:6198/v1"
    messages = [
        {"role": "user", "content": "在吗"},
        {"role": "assistant", "content": "在呀，怎么啦"},
        {"role": "user", "content": "今天有点累，不太想说话，陪我待会"},
    ]
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=180)) as session:
        async with session.post(
            base + "/chat/completions",
            headers=headers,
            json={"model": "dual-chat", "messages": messages, "stream": False},
        ) as resp:
            body = await resp.text()
            print("NONSTREAM", resp.status, json.dumps(json.loads(body), ensure_ascii=True)[:1200])

        async with session.post(
            base + "/chat/completions",
            headers=headers,
            json={"model": "dual-chat", "messages": messages, "stream": True},
        ) as resp:
            print("STREAM STATUS", resp.status)
            parts = []
            async for line in resp.content:
                text = line.decode("utf-8", "replace").strip()
                if not text.startswith("data:"):
                    continue
                data = text[5:].strip()
                if data == "[DONE]":
                    print("STREAM DONE")
                    break
                try:
                    chunk = json.loads(data)
                except Exception:
                    continue
                delta = (chunk.get("choices") or [{}])[0].get("delta") or {}
                if delta.get("content"):
                    parts.append(delta["content"])
            print("STREAM REPLY", json.dumps("".join(parts), ensure_ascii=True))


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    asyncio.run(main())
