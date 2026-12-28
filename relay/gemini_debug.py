import asyncio
import json
import os
from pathlib import Path

import aiohttp


def env(key):
    for line in (Path(__file__).resolve().parents[1]/'relay/.env').read_text().splitlines():
        if line.startswith(key + "="):
            return line.split("=", 1)[1]
    raise KeyError(key)


async def call(session, label, payload):
    headers = {
        "Authorization": f"Bearer {env('AIHUBMIX_API_KEY')}",
        "Content-Type": "application/json",
    }
    async with session.post("https://aihubmix.com/v1/chat/completions", headers=headers, json=payload) as resp:
        print(f"--- {label}: HTTP {resp.status}, content-type={resp.headers.get('Content-Type')}")
        if resp.status != 200:
            print((await resp.text())[:1000])
            return
        content = []
        reasoning = []
        finish = None
        usage = None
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
            if chunk.get("error"):
                print("ERROR", json.dumps(chunk["error"], ensure_ascii=False)[:800])
            for choice in chunk.get("choices") or []:
                delta = choice.get("delta") or {}
                if delta.get("content"):
                    content.append(str(delta["content"]))
                if delta.get("reasoning_content"):
                    reasoning.append(str(delta["reasoning_content"]))
                if choice.get("finish_reason"):
                    finish = choice["finish_reason"]
            if chunk.get("usage"):
                usage = chunk["usage"]
        print("content=", json.dumps("".join(content), ensure_ascii=True)[:500])
        print("reasoning_len=", sum(len(x) for x in reasoning), "finish=", finish)
        print("usage=", json.dumps(usage, ensure_ascii=True))


async def main():
    import os
    if os.environ.get('TANG_MANUAL_DIAGNOSTICS')!='yes':
        raise SystemExit('仅限独立测试环境。请先阅读部署说明。')
    system = (Path(__file__).resolve().parents[1]/'relay/prompts/polish_system.txt').read_text(encoding="utf-8").strip()
    user = """最近对话（只用于把握语气，不要复述）：
用户：在吗
你：在呀，怎么啦

本轮用户消息：
今天有点累，不太想说话，陪我待会

思考要点：
- 用户今天比较累，不想多说话
- 先顺着陪一下，不用追问太多
- 语气放轻，表达我在

请直接输出最终要发给用户的回复。"""
    base = {
        "model": "gemini-4-hydrogen",
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "stream": True,
    }
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=120)) as session:
        await call(session, "full max400 both", {**base, "max_tokens": 400, "temperature": 0.95, "thinking_level": "low", "reasoning_effort": "low"})
        await call(session, "full max1500 both", {**base, "max_tokens": 1500, "temperature": 0.95, "thinking_level": "low", "reasoning_effort": "low"})
        await call(session, "full max1500 thinking only", {**base, "max_tokens": 1500, "thinking_level": "low"})
        await call(session, "full max1500 effort only", {**base, "max_tokens": 1500, "reasoning_effort": "low"})


if __name__ == "__main__":
    asyncio.run(main())
