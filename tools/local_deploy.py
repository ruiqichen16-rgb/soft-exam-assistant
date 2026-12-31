# -*- coding: utf-8 -*-
"""本地 git push 后的兜底部署器：
- 等待远端 main 收到本次提交；
- 运行 CI 测试；
- 生成 app-<version>.zip + manifest；
- 调用 GitHub API 创建 Release 并上传 asset。
GitHub Actions 正常时由 Actions 完成；Actions 排队不可用时由本脚本保证本地 push 仍会自动部署。
"""
import os, sys, json, time, hashlib, subprocess, urllib.request, urllib.error
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
REPO = "ruiqichen16-rgb/soft-exam-assistant"
GIT = r"E:/Git/cmd/git.exe" if Path(r"E:/Git/cmd/git.exe").exists() else "git"
GCM = Path(r"E:/Git/mingw64/bin/git-credential-manager.exe")
LOG = BASE / ".git" / "local_deploy.log"


def log(msg):
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    print(line, flush=True)
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def token():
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
    raise RuntimeError("no github token")


def api(method, url, tok, data=None, raw=False, timeout=120):
    h = {"Authorization": "Bearer " + tok, "Accept": "application/vnd.github+json", "User-Agent": "SoftExamLocalDeploy/1.0"}
    body = None
    if data is not None:
        body = data if isinstance(data, (bytes, bytearray)) else json.dumps(data).encode("utf-8")
        if not isinstance(data, (bytes, bytearray)):
            h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=h, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        b = r.read()
        return json.loads(b.decode("utf-8")) if (b and not raw) else b


def git(*args):
    return subprocess.run([GIT, *args], cwd=str(BASE), capture_output=True, text=True)


def main():
    # 0) tests first
    r = subprocess.run([sys.executable, str(BASE / "tests" / "ci_test.py")], cwd=str(BASE))
    if r.returncode != 0:
        log("ci_test failed; abort deploy")
        return 1
    head = git("rev-parse", "HEAD").stdout.strip()
    # 1) wait for remote main to contain this commit (push finishing)
    for _ in range(40):
        out = git("ls-remote", "origin", "refs/heads/main").stdout.strip()
        remote = out.split()[0] if out else ""
        if remote == head:
            break
        time.sleep(1.5)
    else:
        log(f"remote main not updated to {head[:7]}; abort")
        return 1
    log(f"remote main updated to {head[:7]}")
    tok = token()
    # 先等 GitHub Actions 正常发版；若它已创建对应提交的 Release，本地兜底跳过
    for _ in range(30):
        try:
            rels = api("GET", f"https://api.github.com/repos/{REPO}/releases?per_page=10", tok)
            if any(str(r.get("target_commitish") or "").startswith(head[:12]) for r in rels):
                log("CI release already created for this commit; skip local fallback")
                return 0
        except Exception:
            pass
        time.sleep(4)
    log("no CI release after wait; running local fallback")
    base_ver = (BASE / "app" / "VERSION").read_text(encoding="utf-8").strip()
    ver = subprocess.run([sys.executable, str(BASE / "tools" / "resolve_version.py"), base_ver],
                         cwd=str(BASE), capture_output=True, text=True).stdout.strip() or base_ver
    log(f"version={ver}")
    outdir = BASE / "dist"
    if (outdir / f"app-{ver}.zip").exists():
        (outdir / f"app-{ver}.zip").unlink()
    r = subprocess.run([sys.executable, str(BASE / "tools" / "ci_build_release.py"),
                        "--version", ver, "--notes", "git push 自动部署（本地兜底，GitHub Actions 排队时）"],
                       cwd=str(BASE), capture_output=True, text=True)
    log(r.stdout[-400:])
    if r.returncode != 0:
        log("build failed: " + r.stderr[-400:])
        return 1
    manifest = (outdir / "manifest.json").read_text(encoding="utf-8")
    asset = outdir / f"app-{ver}.zip"
    # create release
    try:
        rel = api("POST", f"https://api.github.com/repos/{REPO}/releases", tok, {
            "tag_name": "v" + ver, "name": "v" + ver, "body": manifest,
            "target_commitish": head, "draft": False, "prerelease": False})
    except urllib.error.HTTPError as e:
        log(f"create release failed {e.code}: {e.read()[:300]!r}")
        return 1
    rid = rel["id"]
    log("release created id=" + str(rid))
    data = asset.read_bytes()
    req = urllib.request.Request(
        f"https://uploads.github.com/repos/{REPO}/releases/{rid}/assets?name={asset.name}",
        data=data, method="POST",
        headers={"Authorization": "Bearer " + tok, "Content-Type": "application/octet-stream",
                 "Content-Length": str(len(data)), "User-Agent": "SoftExamLocalDeploy/1.0",
                 "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=300) as resp:
        j = json.loads(resp.read().decode("utf-8"))
        log("asset uploaded state=" + str(j.get("state")))
    log("deploy done: https://github.com/%s/releases/tag/v%s" % (REPO, ver))
    return 0


if __name__ == "__main__":
    sys.exit(main())
