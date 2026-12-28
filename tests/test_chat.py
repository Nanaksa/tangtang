"""Child of test_offline.py, with an isolated tree and fictitious identities only."""
import asyncio
import json
import logging
import os
from pathlib import Path
import sys
import tempfile
import unittest


def prohibit_outbound(event, args):
    if event == "socket.connect" and args[1][0] != "127.0.0.1":
        raise AssertionError("The offline suite may use loopback only")
    if event in {"socket.getaddrinfo", "socket.gethostbyname"} and args[0] not in {"127.0.0.1", None}:
        raise AssertionError("DNS is disabled")


class Chat(unittest.IsolatedAsyncioTestCase):
    def test_peer(self):
        base = json.loads((ROOT / "proactive/config.json").read_text("utf8"))
        self.assertEqual((peer.USER, peer.CALL_OWNER, peer.BOT), ("10002", "10003", "10001"))
        cfg = peer.chat_config(base)
        peer.require_pair(cfg)
        self.assertEqual(base["owner_user_id"], 10003)
        self.assertEqual(cfg["owner_user_id"], 10002)
        with self.assertRaises(ValueError):
            peer.require_pair(base)
        with self.assertRaises(ValueError):
            peer.check_whitelist({"enable_id_white_list": True, "id_whitelist": [peer.UMO, base["owner_umo"]]})

    def test_turns(self):
        self.assertEqual(inbox.split("你说吧。我在听。\n后来呢？", {"enable": True}),
                         ["你说吧。", "我在听。", "后来呢？"])
        text = "他听了很委屈。我明明也盼着散场，可看到空着的座位却特别难过。" * 8
        self.assertTrue(trio.long_turn(text))
        self.assertEqual(inbox.merge_delay([(text, "", None)], .56), 0)
        self.assertEqual(intent._prepare(text + "这是我的银行卡"), "")
        self.assertLessEqual(len(intent._prepare(text)), 160)
        self.assertFalse(intent._key())

    def test_multiple_questions_and_withdrawal(self):
        import intent_gate as gate

        mood = "今天得奖我明明挺高兴，可想到海报少了她的名字我心里却特别难受。"
        pair = "我该先私下问她吗？要怎么开口才不会让她为难？"
        pause = mood + pair + "……"
        self.assertTrue(gate.at_receipt(pause))
        self.assertEqual(gate.decision_focus(gate.Reading(pause, "")), "wording")
        self.assertFalse(gate.at_receipt(mood + pair + "我还没讲完……"))
        story = "我们把小镇的演出画成了海报，画室里贴满了草图。" * 10 + mood
        many = "我应该先联系主办方吗？我该先把照片发出去吗？"
        self.assertEqual(gate.decision_focus(gate.Reading(story + many, "")), "order")
        for tail in ("算了不用回答。", "我自己想。", "只是举个例子。"):
            self.assertFalse(gate.decision_focus(gate.Reading(story + many + tail, "")))
        self.assertFalse(intent._prepare("这是我的银行卡。" + pause))

    def test_recall_only_specific_user_evidence(self):
        from datetime import datetime, timedelta
        import chat_emotion as emotion
        from followups import timeline
        from memory import DiaryMemory

        with tempfile.TemporaryDirectory() as tmp:
            now = datetime.now().astimezone()
            memory = DiaryMemory(Path(tmp), logging.getLogger("fiction"))
            def put(days, line):
                memory.record_exchange(line, "嗯", now - timedelta(days=days))

            def earlier(question):
                ledger = timeline(memory.daily_dir, now, chat=True)
                return emotion.past_match(emotion.past_query(question), question, [], "",
                                          memory.daily_dir, ledger)[1]

            put(40, "我给《海边的风》打了六分。")
            put(36, "我在山谷书屋选了《青叶》。")
            for n in range(12, 0, -1):
                put(n, "我今天出门散了步。")
            put(1, "我给《湖边的风》打了八分。")
            put(1, "我在山谷书屋选了一把伞。")
            title = "《海边的风》我给了多少分来着？"
            shop = "还记得我在山谷书屋选的书叫什么吗？"
            self.assertIn("六分", earlier(title))
            self.assertNotIn("八分", earlier(title))
            self.assertIn("青叶", earlier(shop))
            put(0, "关于山谷书屋的事别再提了。")
            self.assertFalse(earlier(shop))

    async def test_loopback(self):
        from aiohttp.test_utils import TestClient, TestServer
        relay.load_env(ROOT / "relay/.env")
        app = relay.RelayApp(relay.load_config(), logging.getLogger("test"))
        app.enable_life()
        self.assertTrue(app.hydrogen_only)
        self.assertFalse(intent.enabled(app.cfg))
        async with TestClient(TestServer(app.build_app(), host="127.0.0.1")) as client:
            async with client.get("/health") as resp:
                self.assertEqual(resp.status, 200)
                summary = await resp.json()
                self.assertTrue(summary["ok"])
                self.assertEqual(summary["version"], relay.VERSION)
                self.assertNotIn(os.environ["RELAY_API_KEY"], str(summary))
            for route in ("/tang/draft", "/tang/render-note", "/v1/chat/completions"):
                async with client.post(route, json={}) as resp:
                    self.assertIn(resp.status, (401, 403))


if __name__ == "__main__":
    ROOT = Path(__file__).resolve().parents[1]
    if not (ROOT.parent.parent == Path(tempfile.gettempdir()).resolve()
            and ROOT.parent.name.startswith("tang-test-") and ROOT.name == "测试 项目"
            and sys.flags.isolated and not os.environ.get("GOOGLE_AI_API_KEY")):
        raise SystemExit("Run tests/test_offline.py")
    sys.addaudithook(prohibit_outbound)
    sys.path.insert(0, str(ROOT / "relay"))
    import qq_chat_peer as peer
    import tang_inbox as inbox
    import tang_trio as trio
    import official_intent as intent
    import relay
    unittest.main(verbosity=2)
