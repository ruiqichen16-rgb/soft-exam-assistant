# -*- coding: utf-8 -*-
"""圆角立体按钮（tk.Canvas 绘制），兼容常用 tk.Button 接口。"""
import tkinter as tk
import tkinter.font as tkfont

BG_MAP = {
    "#233b5d": "#2563EB", "#1b2f4b": "#1D4ED8", "#1f4e79": "#2563EB",
    "#6b3f8a": "#7C3AED", "#553270": "#6D28D9", "#4a3f8a": "#4F46E5",
    "#3a3270": "#4338CA",
}


def _norm(c):
    if not isinstance(c, str):
        return c
    s = c.strip().lower()
    return BG_MAP.get(s, c)


def _shade(hexcolor, factor=0.85):
    try:
        h = hexcolor.lstrip("#")
        if len(h) == 3:
            h = "".join(ch * 2 for ch in h)
        r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
        if factor < 1:
            r, g, b = int(r * factor), int(g * factor), int(b * factor)
        else:
            r, g, b = [int(v + (255 - v) * (factor - 1)) for v in (r, g, b)]
        return f"#{max(0,min(255,r)):02x}{max(0,min(255,g)):02x}{max(0,min(255,b)):02x}"
    except Exception:
        return hexcolor


class RoundButton(tk.Canvas):
    def __init__(self, master, text="", command=None, font=None, bg="#FFFFFF", fg="#0F172A",
                 activebackground=None, activeforeground=None, relief=None, bd=0,
                 padx=12, pady=5, state="normal", width=None, height=None,
                 radius=16, **kw):
        try:
            m_bg = master.cget("bg")
        except Exception:
            m_bg = "#F1F5F9"
        super().__init__(master, highlightthickness=0, bd=0, bg=m_bg, cursor="hand2")
        self._text = str(text)
        self._cmd = command
        self._font = font or ("Noto Sans CJK SC", 10)
        self._fg = fg
        self._state = state
        self._padx = padx
        self._pady = pady
        self._radius = radius
        self._width = width      # may be char count; we use as min width
        self._height = height
        self._fill = _norm(bg)
        self._hover = _shade(self._fill, 1.10) if self._fill.lower() != "#ffffff" else "#EAF1FF"
        self._active = activebackground or self._hover
        self._border = _shade(self._fill, 0.78)
        self._shadow = _shade(self._fill, 0.70)
        self._dark = self._fill.lower() in ("#2563eb", "#1d4ed8", "#7c3aed", "#6d28d9", "#4f46e5", "#4338ca")
        self._is_white = self._fill.lower() in ("#ffffff", "white")
        if self._is_white:
            self._fill = "#F9FCFF"
            self._fg = fg if fg not in ("#ffffff", "white") else "#1E293B"
            self._border = "#CFE0F5"
            self._shadow = "#B7CBE6"
            self._hover = "#EAF3FF"
        self.bind("<Configure>", lambda e: self._draw())
        self.bind("<Button-1>", self._press)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Enter>", lambda e: self._set_hover(True))
        self.bind("<Leave>", lambda e: self._set_hover(False))
        self._hovered = False
        self._show_fill_when_disabled = False
        self._resize()

    def _resize(self):
        f = tkfont.Font(font=self._font)
        lines = self._text.split("\n") or [""]
        w = max(f.measure(l) for l in lines) + 2 * self._padx + 12
        if self._width:
            try:
                w = max(w, int(self._width) * 9 + 18)
            except Exception:
                pass
        h = len(lines) * f.metrics("linespace") + 2 * self._pady + 8
        try:
            if self._height:
                h = max(h, int(self._height))
        except Exception:
            pass
        self.configure(width=w, height=h)
        self._draw()

    def _draw(self):
        self.delete("all")
        w = max(1, self.winfo_width() if self.winfo_width() > 1 else int(self["width"]))
        h = max(1, self.winfo_height() if self.winfo_height() > 1 else int(self["height"]))
        r = min(self._radius, h // 2)
        # shadow (3D bottom)
        self._rr(2, 3, w - 1, h - 1, r, fill=self._shadow if self._state != "disabled" else "#D8DEE8", outline="")
        # body
        fill = self._fill if (self._state != "disabled" or getattr(self, "_show_fill_when_disabled", False)) else "#E2E8F0"
        if self._hovered and self._state != "disabled":
            fill = self._hover
        outline = self._border if self._state != "disabled" else "#CBD5E1"
        self._rr(1, 1, w - 2, h - 3, r, fill=fill, outline=outline)
        # glass gloss + top highlight
        try:
            if self._state != "disabled" or getattr(self, "_show_fill_when_disabled", False):
                gcol = _shade(fill, 1.30) if not self._is_white else "#FFFFFF"
                self._rr(2 + r * 0.45, 2, w - 3 - r * 0.45, int((h - 2) * 0.48), max(4, int(r * 0.72)),
                         fill=gcol, outline="")
                self.create_oval(10, 5, 18, 8, fill="#FFFFFF", outline="")
            hl = _shade(fill, 1.25) if not self._is_white else "#FFFFFF"
            self.create_line(1 + r, 2, w - 2 - r, 2, fill=hl, width=1)
        except Exception:
            pass
        fg = self._fg if self._state != "disabled" else "#94A3B8"
        self.create_text(w / 2, (h - 2) / 2, text=self._text, fill=fg, font=self._font)
        self._cw, self._ch = w, h

    def _rr(self, x1, y1, x2, y2, r, **kw):
        pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2, x2 - r, y2,
               x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
        self.create_polygon(pts, smooth=True, splinesteps=24, **kw)

    def _set_hover(self, v):
        if self._state == "disabled":
            return
        self._hovered = v
        self._draw()

    def _press(self, e):
        if self._state != "disabled":
            self._draw()

    def _release(self, e):
        if self._state == "disabled":
            return
        if 0 <= e.x <= self.winfo_width() and 0 <= e.y <= self.winfo_height():
            if callable(self._cmd):
                self._cmd()

    # Button-like API
    def configure(self, cnf=None, **kw):
        if isinstance(cnf, dict):
            kw.update(cnf)
        elif cnf is not None and isinstance(cnf, str):
            return self.cget(cnf)
        dirty = False
        if "text" in kw:
            self._text = str(kw.pop("text")); dirty = True
        if "state" in kw:
            self._state = kw.pop("state"); dirty = True
            if self._state != "disabled":
                self._show_fill_when_disabled = False
        if "command" in kw:
            self._cmd = kw.pop("command")
        if "font" in kw:
            self._font = kw.pop("font"); dirty = True
        if "fg" in kw:
            self._fg = kw.pop("fg"); dirty = True
        if "bg" in kw or "background" in kw:
            c = kw.pop("bg", kw.pop("background", None))
            if self._state == "disabled":
                self._show_fill_when_disabled = True
            self._fill = _norm(c)
            self._hover = _shade(self._fill, 1.10) if self._fill.lower() != "#ffffff" else "#EAF1FF"
            self._shadow = _shade(self._fill, 0.70)
            self._border = _shade(self._fill, 0.78)
            self._is_white = self._fill.lower() in ("#ffffff", "white")
            if not self._is_white:
                self._fg = "#FFFFFF"
            dirty = True
        if "padx" in kw or "pady" in kw:
            self._padx = kw.pop("padx", self._padx); self._pady = kw.pop("pady", self._pady); dirty = True
        # ignore unsupported option kwargs (relief/bd/activebackground...)
        if dirty:
            self._resize()
        try:
            return super().configure(**kw)
        except Exception:
            return None

    config = configure

    def cget(self, key):
        if key == "text":
            return self._text
        if key == "state":
            return self._state
        try:
            return super().cget(key)
        except Exception:
            return None

    def invoke(self):
        if self._state != "disabled" and callable(self._cmd):
            self._cmd()
