# -*- coding: utf-8 -*-
"""动态排期：按“有效学习日”消费计划内容，周末默认休息（可强行学习），
未打卡日不消耗内容 → 内容自动顺延并跳过周末。
输入 data/plan.json（内容单元按原日期键），data/progress/*.json（按实际日期保存，含 unit_date）。
"""
import json, datetime
from pathlib import Path


def _load(p, default=None):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return default


def _save(p, obj):
    p = Path(p)
    tmp = p.with_suffix(p.suffix + ".tmp")
    json.dump(obj, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    import os
    os.replace(tmp, p)


def meaningful(prog):
    if not isinstance(prog, dict):
        return False
    if prog.get("submitted"):
        return True
    for it in prog.get("items", []) or []:
        if it.get("status") in ("done", "undone"):
            return True
        if str(it.get("remark") or "").strip():
            return True
    return False


def load_state(data_dir):
    p = Path(data_dir) / "schedule_state.json"
    st = _load(p, {}) or {}
    st.setdefault("force_dates", [])
    return st


def save_state(data_dir, st):
    _save(Path(data_dir) / "schedule_state.json", st)


def force_date(data_dir, ds):
    st = load_state(data_dir)
    if ds not in st["force_dates"]:
        st["force_dates"].append(ds)
        st["force_dates"] = sorted(set(st["force_dates"]))
        save_state(data_dir, st)


def compute_schedule(data_dir, today=None):
    data_dir = Path(data_dir)
    today = today or datetime.date.today()
    plan = _load(data_dir / "plan.json", {}) or {}
    units = sorted((plan.get("days") or {}).keys())
    st = load_state(data_dir)
    force = set(st.get("force_dates", []))
    pdir = data_dir / "progress"
    assignments = {}
    meaningful_dates = []
    if pdir.exists():
        for f in sorted(pdir.glob("*.json")):
            ds = f.stem
            try:
                d = datetime.date.fromisoformat(ds)
            except Exception:
                continue
            if d > today:
                continue
            prog = _load(f, {})
            if meaningful(prog):
                meaningful_dates.append(ds)
    i = 0
    for ds in meaningful_dates:
        if i >= len(units):
            break
        assignments[ds] = units[i]
        i += 1
    today_s = today.isoformat()
    is_weekend = today.weekday() >= 5
    today_forced = today_s in force
    if today_s in assignments:
        today_unit = assignments[today_s]
        today_status = "assigned"
    elif is_weekend and not today_forced:
        today_unit = None
        today_status = "rest"
    elif i < len(units):
        today_unit = units[i]
        today_status = "next"
    else:
        today_unit = None
        today_status = "done"

    # missed weekdays (start .. yesterday, no meaningful progress)
    missed = []
    try:
        start = datetime.date.fromisoformat(units[0])
        cur = start
        while cur < today:
            if cur.weekday() < 5 and cur.isoformat() not in assignments:
                # 不把强制学习日/未来视为 missed；只列工作日无进度
                missed.append(cur.isoformat())
            cur += datetime.timedelta(days=1)
    except Exception:
        pass

    # projected finish: assign remaining units to upcoming study slots
    proj = None
    try:
        idx = i
        cur = today
        # if today's unit is being shown but not yet consumed, include today slot
        include_today = (today_s not in assignments and today_unit is not None)
        while idx < len(units):
            ds = cur.isoformat()
            if (cur.weekday() < 5 or ds in force) and (cur > today or include_today):
                if cur == today and include_today:
                    include_today = False
                proj = ds
                idx += 1
            elif cur == today and include_today:
                # today is weekend forced? handled by weekday condition above; otherwise skip
                pass
            cur += datetime.timedelta(days=1)
    except Exception:
        pass

    idx_today = (units.index(today_unit) + 1) if today_unit in units else None
    return {
        "today": today_s, "units": units, "assignments": assignments,
        "next_index": i, "today_unit": today_unit, "today_status": today_status,
        "is_weekend": is_weekend, "today_forced": today_forced,
        "missed_weekdays": missed, "projected_finish": proj,
        "today_day_no": idx_today,
    }


def projected_unit_map(data_dir, today=None, horizon_days=90):
    """未来每个实际日期预计对应的内容单元键（假定未来工作日都学习、周末休息）。"""
    s = compute_schedule(data_dir, today=today)
    units = s["units"]; idx = s["next_index"]
    today = datetime.date.fromisoformat(s["today"])
    force = set(load_state(data_dir).get("force_dates", []))
    out = {}
    if s["today_status"] == "next" and s["today_unit"]:
        out[s["today"]] = s["today_unit"]
        idx += 1
    cur = today + datetime.timedelta(days=1)
    end = today + datetime.timedelta(days=horizon_days)
    while idx < len(units) and cur <= end:
        ds = cur.isoformat()
        if cur.weekday() < 5 or ds in force:
            out[ds] = units[idx]; idx += 1
        cur += datetime.timedelta(days=1)
    return out
