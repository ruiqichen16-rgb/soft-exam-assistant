# -*- coding: utf-8 -*-
"""API 设置对话框：OpenCode Go / deepseek-v4.1-flash / 高推理（high）。"""
import tkinter as tk
from tkinter import messagebox, ttk
import threading, queue
import llm_client as LC
from ui_kit import RoundButton

FONT = "Noto Sans CJK SC"


def open_settings(master, data_dir, on_saved=None):
    cfg = LC.load_config(data_dir)
    win = tk.Toplevel(master)
    win.title("API 设置 · 内嵌大模型")
    win.geometry("620x420")
    win.configure(bg="#ECF3FC")
    win.transient(master)
    win.grab_set()

    def _f(size=10, bold=False):
        return (FONT, int(round(size)), "bold" if bold else "normal")

    tk.Label(win, text="内嵌大模型 API 设置", font=_f(14, True), bg="#ECF3FC", fg="#1E293B").pack(anchor="w", padx=18, pady=(14, 2))
    tk.Label(win, text="所有分析 / 复盘 / 问答 / 加题都通过下面这套 OpenAI 兼容接口完成（默认接 OpenCode Go）。",
             font=_f(9.5), bg="#ECF3FC", fg="#64748B").pack(anchor="w", padx=18, pady=(0, 8))

    frm = tk.Frame(win, bg="#FFFFFF", highlightthickness=1, highlightbackground="#D3E2F5")
    frm.pack(fill="x", padx=18, pady=4)
    rows = [("API Key", "api_key", True), ("Base URL", "base_url", False), ("模型 Model", "model", False)]
    vars_ = {}
    for label, key, secret in rows:
        r = tk.Frame(frm, bg="#FFFFFF"); r.pack(fill="x", padx=12, pady=6)
        tk.Label(r, text=label, width=10, anchor="w", font=_f(9.5), bg="#FFFFFF", fg="#334155").pack(side="left")
        v = tk.StringVar(value=cfg.get(key, ""))
        vars_[key] = v
        e = tk.Entry(r, textvariable=v, font=_f(10), show=("•" if secret else ""), relief="solid", bd=1)
        e.pack(side="left", fill="x", expand=True)
    r = tk.Frame(frm, bg="#FFFFFF"); r.pack(fill="x", padx=12, pady=6)
    tk.Label(r, text="推理强度", width=10, anchor="w", font=_f(9.5), bg="#FFFFFF", fg="#334155").pack(side="left")
    tk.Label(r, text="high（已锁定，不使用 max）", font=_f(9.5, True), bg="#FFFFFF", fg="#1E3A8A").pack(side="left")

    status = tk.Label(win, text="", font=_f(9), bg="#ECF3FC", fg="#64748B", anchor="w")
    status.pack(fill="x", padx=18, pady=(4, 0))
    q = queue.Queue()

    def cur_cfg():
        c = dict(cfg)
        c.update({"api_key": vars_["api_key"].get().strip(),
                  "base_url": vars_["base_url"].get().strip() or LC.DEFAULT_BASE,
                  "model": vars_["model"].get().strip() or LC.DEFAULT_MODEL,
                  "reasoning": "high"})
        return LC.save_config(data_dir, c)

    def save():
        cur_cfg()
        status.configure(text="已保存到 data/llm_config.json（仅本机）", fg="#1F6B3A")
        if callable(on_saved):
            try:
                on_saved()
            except Exception:
                pass

    def test():
        c = dict(cfg); c.update({"api_key": vars_["api_key"].get().strip(),
                                  "base_url": vars_["base_url"].get().strip() or LC.DEFAULT_BASE,
                                  "model": vars_["model"].get().strip() or LC.DEFAULT_MODEL,
                                  "reasoning": "high"})
        status.configure(text="正在测试连接…", fg="#1D4ED8")
        def work():
            try:
                rep = LC.test_connection(cfg=c, data_dir=data_dir)
                q.put((True, rep))
            except Exception as e:
                q.put((False, str(e)))
        threading.Thread(target=work, daemon=True).start()
        win.after(300, poll)

    def poll():
        try:
            ok, msg = q.get_nowait()
        except queue.Empty:
            win.after(300, poll); return
        if ok:
            status.configure(text=f"连接成功 ✓ 模型回复：{msg[:30]}", fg="#1F6B3A")
        else:
            status.configure(text=f"连接失败：{msg}", fg="#9B2C2C")

    bar = tk.Frame(win, bg="#ECF3FC"); bar.pack(fill="x", padx=18, pady=(10, 12))
    RoundButton(bar, text="测试连接", command=test, font=_f(10), bg="#2563EB", fg="#FFFFFF", padx=14, pady=5).pack(side="left")
    RoundButton(bar, text="保存", command=save, font=_f(10, True), bg="#233B5D", fg="#FFFFFF", padx=16, pady=5).pack(side="right")
    RoundButton(bar, text="关闭", command=win.destroy, font=_f(10), padx=12, pady=5).pack(side="right", padx=(0, 8))
    return win
