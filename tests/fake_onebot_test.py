"""Simulate a OneBot v11 reverse-WebSocket client against AstrBot's aiocqhttp adapter.

Usage:
  python fake_onebot_test.py help
  python fake_onebot_test.py chat
  python fake_onebot_test.py image
  python fake_onebot_test.py all
"""

import asyncio
import base64
import json
import sys
import time
from pathlib import Path

import aiohttp
from aiohttp import web

BOT_QQ = 10001
OWNER_QQ = 10002
WS_URL = "ws://127.0.0.1:16199/ws"
HTTP_PORT = 6197
IMAGE_PATH = (Path(__file__).resolve().parents[1]/'tests/test_image.png')


class FakeBot:
    def __init__(self, session: aiohttp.ClientSession):
        self.session = session
        self.ws = None
        self.collected: list[str] = []
        self.event = asyncio.Event()
        self.message_id = 1000
        self.reader_task = None

    async def connect(self):
        self.ws = await self.session.ws_connect(
            WS_URL,
            headers={
                "X-Self-ID": str(BOT_QQ),
                "X-Client-Role": "Universal",
                "User-Agent": "OneBot/11 fake-test",
            },
        )
        self.reader_task = asyncio.create_task(self.reader())
        await self.send(
            {
                "post_type": "meta_event",
                "meta_event_type": "lifecycle",
                "sub_type": "connect",
                "self_id": BOT_QQ,
                "time": int(time.time()),
            }
        )

    async def send(self, data):
        await self.ws.send_str(json.dumps(data, ensure_ascii=False))

    async def respond(self, echo, data):
        await self.send(
            {"status": "ok", "retcode": 0, "data": data, "echo": echo}
        )

    async def reader(self):
        try:
            async for msg in self.ws:
                if msg.type == aiohttp.WSMsgType.TEXT:
                    payload = json.loads(msg.data)
                    action = payload.get("action")
                    echo = payload.get("echo")
                    params = payload.get("params") or {}
                    if action in {"send_private_msg", "send_msg", "send_group_msg"}:
                        message = params.get("message")
                        if isinstance(message, list):
                            text = "".join(
                                str(seg.get("data", {}).get("text", ""))
                                for seg in message
                                if isinstance(seg, dict) and seg.get("type") == "text"
                            )
                            if not text:
                                text = json.dumps(message, ensure_ascii=False)
                        else:
                            text = str(message)
                        print(f"<<< ACTION {action}: {text!r}", flush=True)
                        self.collected.append(text)
                        self.event.set()
                        await self.respond(
                            echo,
                            {"message_id": int(time.time() * 1000) % 100000000},
                        )
                    elif action == "get_login_info":
                        await self.respond(
                            echo,
                            {"user_id": BOT_QQ, "nickname": "FakeBot"},
                        )
                    elif action == "get_status":
                        await self.respond(echo, {"online": True, "good": True})
                    elif action == "get_version_info":
                        await self.respond(
                            echo,
                            {
                                "app_name": "fake-onebot",
                                "app_version": "1.0",
                                "protocol_version": "v11",
                            },
                        )
                    elif action:
                        print(f"<<< ACTION {action} {params}", flush=True)
                        if action in {"get_friend_list", "get_group_list"}:
                            await self.respond(echo, [])
                        elif action == "get_group_info":
                            await self.respond(
                                echo,
                                {"group_id": params.get("group_id", 0), "group_name": "test"},
                            )
                        elif action == "get_stranger_info":
                            await self.respond(
                                echo,
                                {
                                    "user_id": params.get("user_id", 0),
                                    "nickname": "Tester",
                                    "sex": "unknown",
                                    "age": 0,
                                },
                            )
                        else:
                            await self.respond(echo, None)
                elif msg.type == aiohttp.WSMsgType.ERROR:
                    print("ws error", self.ws.exception(), flush=True)
                    break
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            print(f"reader error: {exc!r}", flush=True)

    async def send_text(self, text, user_id=OWNER_QQ):
        self.message_id += 1
        now = int(time.time())
        await self.send(
            {
                "time": now,
                "self_id": BOT_QQ,
                "post_type": "message",
                "message_type": "private",
                "sub_type": "friend",
                "message_id": self.message_id,
                "user_id": user_id,
                "message": [{"type": "text", "data": {"text": text}}],
                "raw_message": text,
                "font": 0,
                "sender": {
                    "user_id": user_id,
                    "nickname": "Tester",
                    "sex": "unknown",
                    "age": 0,
                },
            }
        )
        print(f">>> SENT: {text!r}", flush=True)

    async def send_image(self, url, text):
        self.message_id += 1
        now = int(time.time())
        await self.send(
            {
                "time": now,
                "self_id": BOT_QQ,
                "post_type": "message",
                "message_type": "private",
                "sub_type": "friend",
                "message_id": self.message_id,
                "user_id": OWNER_QQ,
                "message": [
                    {"type": "text", "data": {"text": text}},
                    {
                        "type": "image",
                        "data": {
                            "file": "test_image.png",
                            "url": url,
                            "sub_type": 0,
                            "file_size": IMAGE_PATH.stat().st_size if IMAGE_PATH.exists() else 0,
                        },
                    },
                ],
                "raw_message": f"{text}[CQ:image,file=test_image.png,url={url}]",
                "font": 0,
                "sender": {
                    "user_id": OWNER_QQ,
                    "nickname": "Tester",
                    "sex": "unknown",
                    "age": 0,
                },
            }
        )
        print(f">>> SENT image: {text!r} url={url}", flush=True)

    async def wait_for_replies(self, timeout: float, min_messages: int = 1):
        deadline = time.monotonic() + timeout
        last_activity = time.monotonic()
        while time.monotonic() < deadline:
            self.event.clear()
            try:
                await asyncio.wait_for(self.event.wait(), timeout=0.5)
                last_activity = time.monotonic()
            except asyncio.TimeoutError:
                if len(self.collected) >= min_messages and time.monotonic() - last_activity >= 4.0:
                    break
        return list(self.collected)

    async def close(self):
        if self.reader_task:
            self.reader_task.cancel()
            try:
                await self.reader_task
            except BaseException:
                pass
        if self.ws:
            await self.ws.close()


async def serve_image():
    app = web.Application()

    async def handler(request):
        if not IMAGE_PATH.exists():
            return web.Response(status=404, text="missing")
        return web.FileResponse(IMAGE_PATH)

    app.router.add_get("/test_image.png", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", HTTP_PORT)
    await site.start()
    return runner


async def main():
    import os
    if os.environ.get('TANG_MANUAL_DIAGNOSTICS')!='yes':
        raise SystemExit('仅限独立测试环境。请先阅读部署说明。')
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    scenarios = sys.argv[1:] or ["all"]
    if "all" in scenarios:
        scenarios = ["help", "chat", "image"]
    runner = await serve_image()
    timeout = aiohttp.ClientTimeout(total=None)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        bot = FakeBot(session)
        await bot.connect()
        await asyncio.sleep(2)
        try:
            for scenario in scenarios:
                bot.collected.clear()
                if scenario == "help":
                    await bot.send_text("/help")
                    replies = await bot.wait_for_replies(20, 1)
                    print("HELP REPLIES:", json.dumps(replies, ensure_ascii=True), flush=True)
                elif scenario == "reset":
                    await bot.send_text("/reset")
                    replies = await bot.wait_for_replies(20, 1)
                    print("RESET REPLIES:", json.dumps(replies, ensure_ascii=True), flush=True)
                elif scenario == "chat":
                    await bot.send_text("你好，用一两句话介绍下你自己，随便聊聊")
                    replies = await bot.wait_for_replies(60, 1)
                    print("CHAT REPLIES:", json.dumps(replies, ensure_ascii=True), flush=True)
                elif scenario == "image":
                    await bot.send_image(
                        f"http://127.0.0.1:{HTTP_PORT}/test_image.png",
                        "看看这张图里写了什么",
                    )
                    replies = await bot.wait_for_replies(90, 1)
                    print("IMAGE REPLIES:", json.dumps(replies, ensure_ascii=True), flush=True)
                await asyncio.sleep(1)
        finally:
            await bot.close()
            await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
