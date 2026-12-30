# -*- coding: utf-8 -*-
import os, sys, subprocess, shutil
from pathlib import Path


def open_external(path):
    """跨平台打开文件/文件夹：Windows 用 startfile，macOS 用 open，Linux 用 evince/xdg-open。"""
    p = str(Path(path).resolve())
    try:
        if os.name == "nt":
            os.startfile(p)
            return True
        if sys.platform == "darwin":
            subprocess.Popen(["open", p])
            return True
        for cand in (["evince", p], ["mupdf", p], ["xdg-open", p]):
            if shutil.which(cand[0]):
                subprocess.Popen(cand)
                return True
        return False
    except Exception:
        return False
