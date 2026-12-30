# -*- coding: utf-8 -*-
"""解析下一个单调递增版本：基础版本 tag 不存在用基础版；已存在则在已有 <base>.<n> 上取 max+1。"""
import os, sys, json, subprocess, urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
REPO = "ruiqichen16-rgb/soft-exam-assistant"
GCM = Path(r"E:/Git/mingw64/bin/git-credential-manager.exe")


def get_token():
    t = os.environ.get("GITHUB_TOKEN", "").strip()
    if t:
        return t
    if GCM.exists():
        p = subprocess.run([str(GCM), "get"], input="protocol=https\nhost=github.com\n\n",
                           capture_output=True, text=True, timeout=20,
                           env={**os.environ, "GCM_INTERACTIVE": "never"})
        for line in p.stdout.splitlines():
            if line.startswith("password="):
                return line.split("=", 1)[1].strip()
    return ""


def next_version(base):
    tok = get_token()
    names = []
    for page in range(1, 6):
        req = urllib.request.Request(
            f"https://api.github.com/repos/{REPO}/tags?per_page=100&page={page}",
            headers={"Authorization": "Bearer " + tok, "Accept": "application/vnd.github+json",
                     "User-Agent": "SoftExamVersion/1.0"})
        with urllib.request.urlopen(req, timeout=30) as r:
            arr = json.loads(r.read().decode("utf-8"))
        names += [x.get("name", "") for x in arr]
        if len(arr) < 100:
            break
    tags = set(names)
    if f"v{base}" not in tags:
        return base
    mx = 0
    prefix = f"v{base}."
    for t in tags:
        if t.startswith(prefix):
            s = t[len(prefix):]
            if s.isdigit():
                mx = max(mx, int(s))
    return f"{base}.{mx + 1}"


if __name__ == "__main__":
    base = sys.argv[1] if len(sys.argv) > 1 else (BASE / "app" / "VERSION").read_text(encoding="utf-8").strip()
    print(next_version(base))
