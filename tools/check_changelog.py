# -*- coding: utf-8 -*-
"""校验更新日志：存在且含当前 app/VERSION；若本次提交改动 app/ 则必须同时更新 CHANGELOG.md。"""
import os, sys, subprocess
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
GIT = "git"


def git(args):
    try:
        p = subprocess.run([GIT, *args], cwd=str(BASE), capture_output=True, text=True, timeout=30)
        return p.stdout.strip() if p.returncode == 0 else ""
    except Exception:
        return ""


def main():
    cl = BASE / "CHANGELOG.md"
    if not cl.exists():
        print("ERROR: CHANGELOG.md 不存在；每次更新必须在仓库根目录维护更新日志。")
        return 1
    text = cl.read_text(encoding="utf-8", errors="ignore")
    ver = (BASE / "app" / "VERSION").read_text(encoding="utf-8").strip()
    if ver not in text:
        print(f"ERROR: CHANGELOG.md 未包含当前 app/VERSION（{ver}）；请在顶部新增本次更新条目。")
        return 1
    # 在 CI 或本地提供 BASE_SHA/HEAD_SHA 时，校验 app/** 改动必须同提交更新 CHANGELOG.md
    base = os.environ.get("BASE_SHA", "").strip()
    head = os.environ.get("HEAD_SHA", "").strip() or git(["rev-parse", "HEAD"])
    if base and head and set(base) != {"0"}:
        names = git(["diff", "--name-only", base, head]).splitlines()
        app_changed = any(n.startswith("app/") for n in names)
        if app_changed and "CHANGELOG.md" not in names:
            print("ERROR: 本次提交修改了 app/ 但未更新 CHANGELOG.md；请在顶部补充本次更新日志。")
            return 1
        print(f"changelog check OK (app_changed={app_changed}, files={len(names)})")
    else:
        print(f"changelog check OK (version={ver})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
