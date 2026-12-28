"""Run from a clean copy. Do not import live identity, keys or runtime state."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


def tracked():
    return [p[2:] for p in (ROOT / ".gitignore").read_text("utf8").splitlines()
            if p.startswith("!/")]


class Installation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="tang-test-")
        cls.work = Path(cls.tmp.name) / "测试 项目"
        cls.paths = tracked()
        for name in cls.paths:
            src = ROOT / name
            if not src.is_file() or src.is_symlink() or not src.resolve().is_relative_to(ROOT):
                raise ValueError("Unexpected source file")
            dest = cls.work / name
            dest.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(src, dest)
        cls.env = {k: v for k, v in os.environ.items() if k.upper() in {
            "SYSTEMROOT", "SYSTEMDRIVE", "USERPROFILE", "WINDIR", "PATH", "TEMP", "TMP",
            "APPDATA", "LOCALAPPDATA", "PROGRAMFILES", "PROGRAMDATA", "COMSPEC"}}
        cls.env["PYTHONDONTWRITEBYTECODE"] = "1"
        cls.result = subprocess.run([sys.executable, "-B", "-X", "utf8", "init_local.py"],
                                    input="10001\n10002\n10003\n", capture_output=True,
                                    text=True, encoding="utf8", cwd=cls.work, env=cls.env, timeout=30)
        if cls.result.returncode:
            raise AssertionError(cls.result.stderr)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def read(self, name):
        return json.loads((self.work / name).read_text("utf-8-sig"))

    def run_child(self, *args, fail=False):
        proc = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", *args], cwd=self.work,
                              env=self.env, capture_output=True, encoding="utf-8", timeout=45)
        self.assertEqual(proc.returncode != 0, fail, proc.stderr[-1200:])

    def test_code(self):
        self.assertEqual(len(self.paths), len(set(self.paths)))
        for name in self.paths:
            if name.endswith((".py", ".pyw")):
                compile((self.work / name).read_text("utf-8-sig"), name, "exec")

    def test_defensive_defaults(self):
        s = self.read("settings.local.json")
        self.assertFalse(s["phone_enabled"])
        self.assertFalse(self.read("proactive/config.json")["enabled"])
        self.assertFalse(self.read("proactive/config.json")["voice_enabled"])
        cfg = self.read("relay/config.json")
        self.assertFalse(cfg["official_intent_enabled"])
        self.assertEqual(cfg["host"], "127.0.0.1")
        self.assertEqual(cfg["google_gemini"]["max_tokens"], 8192)
        self.assertTrue(self.read("relay/trio.json")["hydrogen_only"])
        self.assertEqual(Path(cfg["memory_dir"]), self.work.resolve() / "memory")

    def test_new_local_credentials(self):
        secrets = [(self.work / f"secrets/{n}.txt").read_text("utf-8").strip()
                   for n in ("relay_api_key", "onebot_ws_token", "snowluma_http_token")]
        self.assertTrue(all(len(x) >= 40 for x in secrets) and len(set(secrets)) == 3)
        env = (self.work / "relay/.env").read_text("utf-8")
        self.assertTrue("RELAY_API_KEY=" + secrets[0] in env.splitlines())
        self.assertTrue("GOOGLE_AI_API_KEY=" in env.splitlines())
        self.assertEqual((self.work / "ame_voice/omni/local.key").stat().st_size, 32)

    def test_reinit_does_not_overwrite(self):
        path = self.work / "secrets/relay_api_key.txt"
        before = path.read_bytes()
        self.run_child("-c", "import sys;sys.path.insert(0,'.');import init_local as i;i.create('20001','20002')", fail=True)
        self.assertTrue(before == path.read_bytes())

    def test_bad_account(self):
        self.run_child("-c", "import sys;sys.path.insert(0,'.');import init_local as i\ntry:i.create('10001','10001')\nexcept ValueError:pass\nelse:raise AssertionError('self')")

    def test_adapter(self):
        cfg = self.work / "astrbot/data/cmd_config.json"
        cfg.write_text('{"dashboard": {}, "platform_settings": {}, "provider_settings": {}}', "utf8")
        self.run_child("setup_astrbot_config.py", "--owner-qq", "10003", fail=True)
        self.assertFalse(list(cfg.parent.glob("*.before-*")))
        self.run_child("setup_astrbot_config.py")
        d = self.read("astrbot/data/cmd_config.json")
        self.assertEqual(d["platform_settings"]["id_whitelist"], ["qq:FriendMessage:10002"])
        self.assertFalse(d["platform_settings"]["wl_ignore_admin_on_friend"])
        self.assertFalse(d["provider_settings"]["enable"])
        self.assertEqual(d["platform"][0]["ws_reverse_host"], "127.0.0.1")
        self.assertTrue(len(d["platform"][0]["ws_reverse_token"]) >= 40)
        self.assertEqual(len(d["provider_sources"]), 1)
        self.assertEqual(len(list(cfg.parent.glob("*.before-*"))), 1)

    def test_doctor(self):
        self.run_child("tools/doctor.py")
        self.run_child("tools/doctor.py", "--ready", fail=True)
        self.run_child("tools/manage_intent.py", "status")

    def test_identity_and_message_flow(self):
        self.run_child("tests/test_chat.py")

    def test_ignored_runtime_files(self):
        if not shutil.which("git"):
            self.skipTest("Git is unavailable")
        subprocess.run(["git", "init", "-q"], cwd=self.work, env=self.env, check=True)
        for name in ["memory/day.json", "logs/local.log", "ame_voice/persona.sqlite",
                     "ame_voice/voice/test.wav", "relay/prompts/persona_original.txt",
                     "secrets/manual.key", "input.py", "astrbot/data/config.json",
                     "astrbot/data/plugins/astrbot_plugin_tangtang/settings.local.json",
                     "relay/.env", "relay/prompts/persona.txt", "settings.local.json",
                     "proactive/config.json", "ame_voice/omni/local.key"]:
            r = subprocess.run(["git", "check-ignore", "-q", name], cwd=self.work, env=self.env)
            self.assertEqual(r.returncode, 0, name)


if __name__ == "__main__":
    unittest.main(verbosity=2)
