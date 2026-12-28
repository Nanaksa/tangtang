import asyncio
import json
import os
import time
from pathlib import Path

import aiohttp


def load_env():
    env_path = Path(__file__).with_name(".env")
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())


async def probe(name, url, api_key, model, extra=None, max_tokens=256):
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": "只回复：测试成功"}],
        "stream": True,
        "max_tokens": max_tokens,
    }
    if extra:
        payload.update(extra)
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    started = time.time()
    content_parts = []
    reasoning_parts = []
    finish = None
    usage = None
    async with aiohttp.ClientSession(
        timeout=aiohttp.ClientTimeout(total=120, connect=15)
    ) as session:
        async with session.post(url, headers=headers, json=payload) as resp:
            if resp.status != 200:
                body = await resp.text()
                print(f"[{name}] HTTP {resp.status}: {body[:1500]}")
                return False
            async for raw in resp.content:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                except Exception:
                    continue
                choices = chunk.get("choices") or []
                if choices:
                    delta = choices[0].get("delta") or {}
                    if delta.get("content"):
                        content_parts.append(str(delta["content"]))
                    if delta.get("reasoning_content"):
                        reasoning_parts.append(str(delta["reasoning_content"]))
                    if choices[0].get("finish_reason"):
                        finish = choices[0]["finish_reason"]
                if chunk.get("usage"):
                    usage = chunk["usage"]
    elapsed = time.time() - started
    print(
        f"[{name}] ok in {elapsed:.1f}s finish={finish} content={''.join(content_parts)!r} "
        f"reasoning_chars={sum(len(x) for x in reasoning_parts)} usage={usage}"
    )
    return True


async def main():
    import os
    if os.environ.get('TANG_MANUAL_DIAGNOSTICS')!='yes':
        raise SystemExit('仅限独立测试环境。请先阅读部署说明。')
    load_env()
    await probe(
        "deepseek",
        "https://api.deepseek.com/chat/completions",
        os.environ["DEEPSEEK_API_KEY"],
        "deepseek-v4-pro",
    )
    await probe(
        "aihubmix-gemini",
        "https://aihubmix.com/v1/chat/completions",
        os.environ["AIHUBMIX_API_KEY"],
        "gemini-4-hydrogen",
        {"thinking_level": "low"},
    )


if __name__ == "__main__":
    asyncio.run(main())
