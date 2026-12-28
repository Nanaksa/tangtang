"""Audit all blobs staged for a source-only publication. Do not print matches."""
import argparse
from pathlib import Path, PurePosixPath
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
PATTERNS = {
    'key or token': rb'(?:\bsk-[A-Za-z0-9_-]{24,}|\bAIza[A-Za-z0-9_-]{24,}|\bgh[pousr]_[A-Za-z0-9_]{24,}|github_pat_[A-Za-z0-9_]{25,}|-----BEGIN (?:RSA |OPENSSH |EC )?PRIVATE KEY-----)',
    'inline credentials': rb'(?i)(?:(?:api[_-]?key|password|secret|access[_-]?token|authorization)["\x27]?\s*[=:]\s*["\x27]?(?:bearer )?[a-z0-9/+._=-]{24,}|https?://[^/\s:]+:[^/\s@]+@)',
    'home path': rb'(?i)(?:[a-z]:[\\/]+users[\\/]+[a-z0-9_-]+|/home/[a-z0-9_-]+|/Users/[a-z0-9_-]+)',
    'identity': rb'(?i)(?:\b(?:BOT(?:_QQ)?|USER|OWNER(?:_QQ)?|CALL_OWNER|owner_user_id|bot_self_id)["\x27]?\s*[=:]\s*["\x27]?\d{6,}|(?:friendmessage:|qq=)\d{6,})',
    'contact': rb'(?i)[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}',
}


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def audit():
    tree = git("ls-files", "--stage", "-z").split(b"\x00")
    tracked = {}
    errors = []
    for row in filter(None, tree):
        info, path = row.split(b"\t", 1)
        mode, blob, stage = info.split()
        name = path.decode("utf-8")
        if mode not in [b"100644", b"100755"] or stage != b"0" or name in tracked:
            errors.append((name, "mode or conflict"))
            continue
        tracked[name] = blob.decode("ascii")
    if ".gitignore" not in tracked:
        raise SystemExit("Missing staged allowlist")
    listing = git("cat-file", "blob", tracked[".gitignore"]).decode("utf8")
    expected = {line[2:] for line in listing.splitlines() if line.startswith("!/")}
    for name in sorted(set(tracked) ^ expected):
        errors.append((name, "unexpected or missing"))
    for name, blob in tracked.items():
        path = PurePosixPath(name)
        if (path.is_absolute() or ".." in path.parts or
            any(x in {"secrets", "memory", "logs", ".venv", "backups", "snowluma"} for x in path.parts)
            or (path.suffix not in {".py", ".pyw", ".cpp", ".cmd", ".ps1", ".js", ".md", ".yaml", ".txt"}
                and not (name in (".gitignore", ".gitattributes", "relay/.env.example") or name.endswith(".example.json")))
            or path.name in {"persona.txt", "relay_api_key.txt", "enabled.flag"}):
            errors.append((name, "path"))
            continue
        data = git("cat-file", "blob", blob)
        if len(data) > 1_000_000 or b"\0" in data:
            errors.append((name, "size or binary"))
        try:
            data.decode("utf-8-sig")
        except UnicodeError:
            errors.append((name, "encoding"))
        for reason, pattern in PATTERNS.items():
            if re.search(pattern, data):
                errors.append((name, reason))
    for name, rule in errors:
        print("REVIEW", name, rule)
    print("Audited", len(tracked), "staged paths. Findings", len(errors))
    return int(bool(errors))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--staged", action="store_true", required=True)
    parser.parse_args()
    raise SystemExit(audit())
