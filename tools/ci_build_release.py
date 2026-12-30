# -*- coding: utf-8 -*-
"""CI 构建 app 发布包与 manifest（不依赖 Tk/PyMuPDF/网络）。"""
import argparse, json, zipfile, hashlib, os, shutil
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
APP = BASE / "app"

def sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1024 * 512), b""):
            h.update(b)
    return h.hexdigest()

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", required=True)
    ap.add_argument("--notes", default="")
    ap.add_argument("--outdir", default=str(BASE / "dist"))
    args = ap.parse_args()
    outdir = Path(args.outdir); outdir.mkdir(parents=True, exist_ok=True)
    ver = args.version.strip()
    cver = (BASE / "CONTENT_VERSION").read_text(encoding="utf-8").strip()
    zpath = outdir / f"app-{ver}.zip"
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for p in sorted(APP.rglob("*")):
            if not p.is_file() or "__pycache__" in p.parts or p.suffix == ".pyc":
                continue
            rel = p.relative_to(APP)
            if rel.parts and rel.parts[0] in ("content", "data"):
                continue
            data = p.read_bytes()
            if str(rel) == "VERSION":
                data = (ver + "\n").encode("utf-8")
            z.writestr(str(rel).replace("\\", "/"), data)
    digest = sha256(zpath)
    manifest = {
        "version": ver,
        "content_version": cver,
        "notes": args.notes or f"CI release v{ver}",
        "app_asset": zpath.name,
        "app_sha256": digest,
        "content_source": "dockerhub",
        "content_repo": "crqqq/soft-exam-assistant-content",
        "content_tag": f"content-{cver}",
    }
    (outdir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False))
    print(f"BUILT {zpath} sha256={digest}")

if __name__ == "__main__":
    main()
