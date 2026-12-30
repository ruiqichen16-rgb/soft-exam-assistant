# -*- coding: utf-8 -*-
"""发布 OTA Release 到 GitHub Releases。
用法：
  python ota_release.py --notes "更新说明"                # 只有代码变化（app/VERSION 已改）
  python ota_release.py --notes "更新题库/页面" --content   # 素材也有变化（content/VERSION 已改），同时上传素材包
自动读取 app/VERSION、content/VERSION，生成 app-<ver>.zip / content-<cver>.zip，
写入 manifest JSON 到 release body，并上传 assets。Token 从环境变量 GITHUB_TOKEN
或本机 Git Credential Manager（github.com）读取，不落盘。
"""
import os, sys, json, zipfile, hashlib, subprocess, argparse, time, urllib.request, urllib.error
from pathlib import Path

BASE = Path(__file__).resolve().parent
REPO = "ruiqichen16-rgb/soft-exam-assistant"
API = f"https://api.github.com/repos/{REPO}"
UPLOADS = f"https://uploads.github.com/repos/{REPO}/releases"


def get_token():
    tok = os.environ.get("GITHUB_TOKEN", "").strip()
    if tok:
        return tok
    exe = Path(r"E:/Git/mingw64/bin/git-credential-manager.exe")
    if not exe.exists():
        raise SystemExit("未找到 GITHUB_TOKEN 或 Git Credential Manager")
    p = subprocess.run([str(exe), "get"], input="protocol=https\nhost=github.com\n\n",
                       capture_output=True, text=True,
                       env={**os.environ, "GCM_INTERACTIVE": "never"}, timeout=20)
    for line in p.stdout.splitlines():
        if line.startswith("password="):
            return line.split("=", 1)[1].strip()
    raise SystemExit("无法从 Git Credential Manager 读取 github token")


def api(method, url, token, data=None, headers=None, raw=False):
    h = {"Authorization": "Bearer " + token, "Accept": "application/vnd.github+json",
         "User-Agent": "SoftExamRelease/1.0"}
    if headers:
        h.update(headers)
    body = None
    if data is not None:
        if isinstance(data, (bytes, bytearray)):
            body = data
        else:
            body = json.dumps(data).encode("utf-8")
            h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            b = r.read()
            return r.status, (b if raw else json.loads(b.decode("utf-8") if b else "{}"))
    except urllib.error.HTTPError as e:
        txt = e.read().decode("utf-8", errors="replace")
        raise SystemExit(f"GitHub API {method} {url} -> {e.code}: {txt[:500]}")


def sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1024 * 512), b""):
            h.update(b)
    return h.hexdigest()


def make_app_zip(ver):
    out = BASE / "_release" / f"app-{ver}.zip"
    out.parent.mkdir(exist_ok=True)
    src = BASE / "app"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for p in src.rglob("*"):
            if not p.is_file() or "__pycache__" in p.parts or p.suffix == ".pyc":
                continue
            rel = p.relative_to(src)
            if rel.parts and rel.parts[0] in ("content", "data"):
                continue
            z.write(p, str(rel))
    return out


def make_content_zip(cver):
    out = BASE / "_release" / f"content-{cver}.zip"
    out.parent.mkdir(exist_ok=True)
    src = BASE / "content"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as z:  # 图片已压缩，直接存储更快
        for p in src.rglob("*"):
            if not p.is_file() or "__pycache__" in p.parts:
                continue
            z.write(p, str(p.relative_to(src)))
    return out


def upload_asset(token, rid, path):
    name = path.name
    # delete existing asset with same name
    st, rel = api("GET", f"{API}/releases/{rid}", token)
    for a in rel.get("assets", []):
        if a.get("name") == name:
            api("DELETE", f"{API}/releases/assets/{a['id']}", token)
    size = path.stat().st_size
    h = {"Authorization": "Bearer " + token, "Content-Type": "application/octet-stream",
         "Content-Length": str(size),
         "User-Agent": "SoftExamRelease/1.0", "Accept": "application/vnd.github+json"}
    req = urllib.request.Request(f"{UPLOADS}/{rid}/assets?name={name}", data=open(path, "rb"), headers=h, method="POST")
    print(f"  uploading {name} ({size/1024/1024:.1f} MB)...", flush=True)
    with urllib.request.urlopen(req, timeout=1800) as r:
        j = json.loads(r.read().decode("utf-8"))
        print("  uploaded state:", j.get("state"), flush=True)
        return j


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--notes", default="")
    ap.add_argument("--content", action="store_true", help="同时生成并上传素材包到 GitHub Release")
    ap.add_argument("--content-dockerhub", action="store_true", help="素材走 Docker Hub 内容镜像（不传 GitHub）；同时更新 manifest")
    ap.add_argument("--push-content", action="store_true", help="先 docker build/push 素材内容镜像 crqqq/soft-exam-assistant-content:content-<cver>，再发 release（隐含 --content-dockerhub）")
    ap.add_argument("--draft", action="store_true")
    args = ap.parse_args()
    token = get_token()
    app_ver = (BASE / "app" / "VERSION").read_text(encoding="utf-8").strip()
    content_ver = (BASE / "content" / "VERSION").read_text(encoding="utf-8").strip()
    print("release app", app_ver, "content", content_ver)
    if args.push_content:
        args.content_dockerhub = True
        tag = f"crqqq/soft-exam-assistant-content:content-{content_ver}"
        print("building content image", tag, flush=True)
        subprocess.run(["docker", "build", "-f", str(BASE / "Dockerfile.content"), "-t", tag, str(BASE)], check=True)
        subprocess.run(["docker", "push", tag], check=True)
    if args.content or args.content_dockerhub or args.push_content:
        (BASE / "CONTENT_VERSION").write_text(content_ver + "\n", encoding="utf-8")
    app_zip = make_app_zip(app_ver)
    app_sha = sha256(app_zip)
    content_zip = None
    if args.content:
        content_zip = make_content_zip(content_ver)
        content_sha = sha256(content_zip)
    # create release
    try:
        st, rel = api("POST", f"{API}/releases", token, {
            "tag_name": "v" + app_ver, "name": f"v{app_ver}", "body": "{}",
            "draft": args.draft, "prerelease": False})
    except SystemExit:
        st, rel = api("GET", f"{API}/releases/tags/v{app_ver}", token)
    rid = rel["id"]
    try:
        upload_asset(token, rid, app_zip)
        if content_zip is not None:
            upload_asset(token, rid, content_zip)
    except Exception:
        # 上传中途失败时把未完成 release 留在 draft；可重跑
        raise
    manifest = {
        "version": app_ver,
        "content_version": content_ver,
        "notes": args.notes,
        "app_asset": app_zip.name,
        "app_sha256": app_sha,
    }
    if content_zip is not None:
        manifest.update({"content_asset": content_zip.name, "content_sha256": content_sha})
    if args.content_dockerhub:
        manifest.update({"content_source": "dockerhub",
                         "content_repo": "crqqq/soft-exam-assistant-content",
                         "content_tag": f"content-{content_ver}"})
    api("PATCH", f"{API}/releases/{rid}", token, {"body": json.dumps(manifest, ensure_ascii=False)})
    print("release published:", rel.get("html_url"))
    print("manifest:", json.dumps(manifest, ensure_ascii=False))


if __name__ == "__main__":
    main()
