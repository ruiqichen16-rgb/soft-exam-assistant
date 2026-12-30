# -*- coding: utf-8 -*-
"""应用内 OTA：从 GitHub Releases 检查并下载程序代码 / 素材包；只更新程序与素材，不动用户数据。"""
import os, sys, json, time, hashlib, zipfile, shutil, urllib.request, urllib.error
from pathlib import Path, PurePosixPath

REPO = "ruiqichen16-rgb/soft-exam-assistant"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
APP_DIR = Path(__file__).resolve().parent
CONTENT_DIR = APP_DIR / "content"
VERSION_FILE = APP_DIR / "VERSION"
CONTENT_VERSION_FILE = CONTENT_DIR / "VERSION"
UA = "SoftExamAssistant-OTA/1.0"


def _read_ver(p):
    try:
        return (Path(p).read_text(encoding="utf-8").strip() or "0.0.0")
    except Exception:
        return "0.0.0"


def version_key(v):
    parts = []
    for x in str(v or "0").replace("-", ".").split("."):
        try:
            parts.append(int("".join(ch for ch in x if ch.isdigit()) or 0))
        except Exception:
            parts.append(0)
    return tuple(parts) if parts else (0,)


def _http_json(url, timeout=25):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def check_for_update():
    cur = _read_ver(VERSION_FILE)
    cur_content = _read_ver(CONTENT_VERSION_FILE)
    data = _http_json(API)
    manifest = {}
    try:
        body = str(data.get("body") or "").strip()
        if body.startswith("{"):
            manifest = json.loads(body)
    except Exception:
        manifest = {}
    latest = str(manifest.get("version") or str(data.get("tag_name") or "").lstrip("v") or cur)
    latest_content = str(manifest.get("content_version") or cur_content)
    assets = {a.get("name"): a for a in (data.get("assets") or []) if a.get("name")}
    update_available = (version_key(latest) > version_key(cur)) or (version_key(latest_content) > version_key(cur_content))
    return {
        "current": cur, "current_content": cur_content,
        "latest": latest, "latest_content": latest_content,
        "update_available": update_available,
        "notes": str(manifest.get("notes") or data.get("name") or ""),
        "manifest": manifest, "assets": assets,
        "release_url": data.get("html_url") or "",
    }


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1024 * 512), b""):
            h.update(b)
    return h.hexdigest()


def _download_asset(asset, dest, progress=None, label=""):
    url = asset.get("browser_download_url") or asset.get("url")
    if not url:
        raise RuntimeError("asset download url missing")
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/octet-stream"})
    total = int(asset.get("size") or 0)
    got = 0; last = 0
    with urllib.request.urlopen(req, timeout=90) as r, open(dest, "wb") as f:
        try:
            total = int(r.headers.get("Content-Length") or total or 0)
        except Exception:
            pass
        while True:
            b = r.read(256 * 1024)
            if not b:
                break
            f.write(b); got += len(b)
            now = time.time()
            if progress and (now - last >= 0.8):
                last = now
                pct = int(got * 100 / total) if total else 0
                progress(pct, f"下载{label} {got // (1024*1024)}/{max(1,total // (1024*1024))}MB")
    if progress:
        progress(100, f"下载{label}完成")
    return dest


def _safe_extract(zpath, dst):
    dst = Path(dst); dst.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zpath) as z:
        for n in z.namelist():
            pure = PurePosixPath(n)
            if pure.is_absolute() or ".." in pure.parts:
                raise RuntimeError("unsafe zip path: " + n)
        z.extractall(dst)


def _copy_tree_over(src, dst, skip_top=()):
    src = Path(src); dst = Path(dst)
    for p in src.iterdir():
        if p.name in skip_top or p.name.startswith("_ota"):
            continue
        target = dst / p.name
        if p.is_dir():
            if target.exists() and not target.is_dir():
                target.unlink()
            shutil.copytree(p, target, dirs_exist_ok=True)
        else:
            if target.exists() and target.is_dir():
                shutil.rmtree(target)
            shutil.copy2(p, target)




def _bearer_get(url, token):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Authorization": "Bearer " + token,
                                                "Accept": "application/vnd.docker.distribution.manifest.v2+json,"
                                                          "application/vnd.oci.image.manifest.v1+json,"
                                                          "application/vnd.docker.distribution.manifest.list.v2+json,"
                                                          "application/vnd.oci.image.index.v1+json"})
    return urllib.request.urlopen(req, timeout=90)


def _dh_manifest_layers(repo, tag, tok):
    with _bearer_get(f"https://registry-1.docker.io/v2/{repo}/manifests/{tag}", tok) as r:
        man = json.loads(r.read().decode("utf-8"))
    if man.get("manifests"):
        subs = man.get("manifests") or []
        if not subs:
            raise RuntimeError("Docker Hub manifest list 为空")
        sub_dig = str(subs[0].get("digest") or "")
        with _bearer_get(f"https://registry-1.docker.io/v2/{repo}/manifests/{sub_dig}", tok) as r:
            man = json.loads(r.read().decode("utf-8"))
    return man.get("layers") or []


def _dockerhub_fetch_content(repo, tag, staging, progress=None, prev_tag=None, base_dir=None):
    """从 Docker Hub Registry v2 匿名拉取 content 镜像层到 staging，返回含 plan.json 的目录。
    prev_tag/base_dir：若新镜像是在上一版内容镜像上加层构建，可跳过与上一版相同 digest 的层，直接用本地 content 副本叠加新层。"""
    import tarfile, urllib.parse
    staging = Path(staging); staging.mkdir(parents=True, exist_ok=True)
    q = urllib.parse.urlencode({"service": "registry.docker.io", "scope": f"repository:{repo}:pull"})
    tok = _http_json("https://auth.docker.io/token?" + q, timeout=30).get("token")
    if not tok:
        raise RuntimeError("Docker Hub 匿名 token 获取失败")
    layers = _dh_manifest_layers(repo, tag, tok)
    if not layers:
        raise RuntimeError("Docker Hub 内容镜像没有 layers")
    skip = set()
    if prev_tag and base_dir and Path(base_dir).exists():
        try:
            prev_layers = _dh_manifest_layers(repo, prev_tag, tok)
            skip = {str(x.get("digest") or "") for x in prev_layers}
            if skip:
                shutil.copytree(base_dir, staging / "content", dirs_exist_ok=True)
        except Exception:
            skip = set()
    for idx, layer in enumerate(layers):
        dig = str(layer.get("digest") or "")
        if not dig.startswith("sha256:"):
            raise RuntimeError("invalid layer digest")
        size = int(layer.get("size") or 0)
        if dig in skip:
            continue
        url = f"https://registry-1.docker.io/v2/{repo}/blobs/{dig}"
        dest = staging / f"layer_{idx}.tar.gz"
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Authorization": "Bearer " + tok})
        got = 0; last = 0
        with urllib.request.urlopen(req, timeout=120) as r, open(dest, "wb") as f:
            while True:
                b = r.read(256 * 1024)
                if not b: break
                f.write(b); got += len(b)
                now = time.time()
                if progress and (now - last >= 0.8):
                    last = now
                    pct = int(got * 100 / size) if size else 0
                    progress(pct, f"下载 Docker Hub 素材 {got // (1024*1024)}/{max(1,size // (1024*1024))}MB")
        h = hashlib.sha256()
        with open(dest, "rb") as f:
            for b in iter(lambda: f.read(1024 * 512), b""):
                h.update(b)
        if "sha256:" + h.hexdigest() != dig:
            raise RuntimeError("Docker Hub layer 校验失败")
        with tarfile.open(dest, "r:*") as tf:
            try:
                tf.extractall(staging, filter="data")
            except TypeError:
                tf.extractall(staging)
        dest.unlink(missing_ok=True)
    if (staging / "content" / "plan.json").exists():
        return staging / "content"
    if (staging / "plan.json").exists():
        return staging
    raise RuntimeError("Docker Hub 素材层内未找到 plan.json")


def apply_update(info, progress=None):
    """下载并应用更新。只改 /app 代码与 /app/content 素材，保留 /app/data 全部用户数据。"""
    manifest = info.get("manifest") or {}
    assets = info.get("assets") or {}
    tmp = APP_DIR / "_ota_tmp"
    if tmp.exists():
        shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    cur = info.get("current"); cur_content = info.get("current_content")
    latest = info.get("latest"); latest_content = info.get("latest_content")
    app_changed = version_key(latest) > version_key(cur)
    content_changed = version_key(latest_content) > version_key(cur_content)
    if progress:
        progress(0, "准备更新…")
    app_stage = None; content_stage = None
    try:
        if app_changed:
            an = manifest.get("app_asset") or f"app-{latest}.zip"
            asset = assets.get(an)
            if not asset:
                raise RuntimeError(f"Release 缺少程序包 {an}")
            zp = tmp / an
            _download_asset(asset, zp, progress, "程序包")
            want = str(manifest.get("app_sha256") or "").lower()
            if want and _sha256(zp).lower() != want:
                raise RuntimeError("程序包 SHA256 校验失败")
            app_stage = tmp / "app_stage"
            _safe_extract(zp, app_stage)
            if not (app_stage / "plan_app.py").exists():
                raise RuntimeError("程序包内容不完整（缺 plan_app.py）")
        if content_changed:
            if str(manifest.get("content_source") or "").lower() == "dockerhub":
                repo = manifest.get("content_repo") or "crqqq/soft-exam-assistant-content"
                tag = manifest.get("content_tag") or f"content-{latest_content}"
                content_stage = _dockerhub_fetch_content(repo, tag, tmp / "content_stage", progress,
                                                          prev_tag=f"content-{cur_content}", base_dir=CONTENT_DIR)
            else:
                cn = manifest.get("content_asset") or f"content-{latest_content}.zip"
                asset = assets.get(cn)
                if not asset:
                    raise RuntimeError(f"Release 缺少素材包 {cn}")
                zp = tmp / cn
                _download_asset(asset, zp, progress, "素材包")
                want = str(manifest.get("content_sha256") or "").lower()
                if want and _sha256(zp).lower() != want:
                    raise RuntimeError("素材包 SHA256 校验失败")
                content_stage = tmp / "content_stage"
                _safe_extract(zp, content_stage)
            if not (content_stage / "plan.json").exists():
                raise RuntimeError("素材内容不完整（缺 plan.json）")
        # 应用程序（不覆盖 content / data / _ota*）
        if app_stage is not None:
            _copy_tree_over(app_stage, APP_DIR, skip_top=("content", "data"))
        # 应用素材（整体切换；旧素材留一份 content.bak）
        if content_stage is not None:
            bak = APP_DIR / "content.bak"
            if bak.exists():
                shutil.rmtree(bak, ignore_errors=True)
            if CONTENT_DIR.exists():
                CONTENT_DIR.rename(bak)
            content_stage.rename(CONTENT_DIR)
        return {"app_updated": bool(app_stage is not None), "content_updated": bool(content_stage is not None),
                "version": latest, "content_version": latest_content}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def restart_app():
    os.chdir(str(APP_DIR))
    os.execv(sys.executable, [sys.executable, str(APP_DIR / "plan_app.py")])
