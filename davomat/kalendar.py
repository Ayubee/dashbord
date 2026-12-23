"""Dam olish kunlari, bayramlar va kelmaslik sabablari."""
import re
from datetime import datetime, timedelta

from umumiy.asos import CFG, db, fmt_time, now_local, save_config


# ----------------------------------------------------------------- kalendar: dam olish / bayram, kelmaslik sabablari
CAL_KINDS = {"holiday": "Bayram", "off": "Dam olish"}
ABS_KINDS = ("excused", "unexcused")


def cal_days(d1, d2):
    """[d1, d2] oralig'idagi har bir dam olish/bayram kuni: {sana: {"kind", "name"}}."""
    out = {}
    try:
        a, b = datetime.strptime(d1, "%Y-%m-%d"), datetime.strptime(d2, "%Y-%m-%d")
    except (TypeError, ValueError):
        return out
    week = set(CFG.get("weekly_off") or [])
    x = a
    while x <= b and len(out) < 400:
        if x.weekday() in week:
            out[x.strftime("%Y-%m-%d")] = {"kind": "off", "name": ""}
        x += timedelta(days=1)
    for r in db.q("SELECT date, kind, name FROM calendar WHERE date BETWEEN ? AND ?", (d1, d2)):
        if r["kind"] in CAL_KINDS:
            out[r["date"]] = {"kind": r["kind"], "name": r["name"] or ""}
    return out


def absences_in(d1, d2):
    return {(r["pkey"], r["date"]): {"kind": r["kind"], "reason": r["reason"] or "", "by": r["by"]}
            for r in db.q("SELECT pkey, date, kind, reason, by FROM absences WHERE date BETWEEN ? AND ?", (d1, d2))}


def calendar_info():
    days = db.q("SELECT date, kind, name, by FROM calendar ORDER BY date")
    return {"weekly_off": CFG.get("weekly_off") or [], "reasons": CFG.get("absence_reasons") or [],
            "days": [d for d in days if d["kind"] in CAL_KINDS]}


def calendar_save_day(b, me):
    d, kind, name = str(b.get("date") or ""), str(b.get("kind") or ""), str(b.get("name") or "").strip()[:60]
    try:
        datetime.strptime(d, "%Y-%m-%d")
    except ValueError:
        return 400, {"error": "Sanani tanlang"}
    if not kind:
        db.x("DELETE FROM calendar WHERE date=?", (d,))
        return 200, {"ok": True, **calendar_info()}
    if kind not in CAL_KINDS:
        return 400, {"error": "Bayram yoki Dam olish ni tanlang"}
    db.x("INSERT OR REPLACE INTO calendar(date, kind, name, by, at) VALUES(?,?,?,?,?)",
         (d, kind, name, me, fmt_time(now_local())))
    return 200, {"ok": True, **calendar_info()}


def calendar_save_settings(b):
    if "weekly_off" in b:
        try:
            wk = sorted({int(x) for x in b.get("weekly_off") or []})
        except (TypeError, ValueError):
            return 400, {"error": "Hafta kunlari noto'g'ri"}
        if any(not 0 <= x <= 6 for x in wk) or len(wk) > 6:
            return 400, {"error": "Hafta kunlari noto'g'ri"}
        CFG["weekly_off"] = wk
    if "reasons" in b:
        rs, seen = [], set()
        for x in b.get("reasons") or []:
            x = re.sub(r"\s+", " ", str(x)).strip()[:40]
            if x and x.lower() not in seen:
                seen.add(x.lower())
                rs.append(x)
        if len(rs) > 30:
            return 400, {"error": "Sabablar juda ko'p"}
        CFG["absence_reasons"] = rs
    save_config(CFG)
    return 200, {"ok": True, **calendar_info()}


def set_absence(b, me):
    """Xodimga bir yoki bir necha kun (masalan otpusk) uchun sababli/sababsiz belgilash yoki olib tashlash.
    Dam olish va bayram kunlari o'tkazib yuboriladi."""
    key, kind, reason = str(b.get("key") or ""), str(b.get("kind") or ""), str(b.get("reason") or "").strip()
    d1, d2 = str(b.get("from") or ""), str(b.get("to") or b.get("from") or "")
    if not re.fullmatch(r"s\d+|t\d+-[\w-]{1,32}", key):
        return 400, {"error": "Xodim noto'g'ri"}
    try:
        a, z = datetime.strptime(d1, "%Y-%m-%d"), datetime.strptime(d2, "%Y-%m-%d")
    except ValueError:
        return 400, {"error": "Sanani tanlang"}
    if z < a:
        return 400, {"error": "Tugash sanasi boshlanishidan oldin bo'lmasin"}
    if (z - a).days > 92:
        return 400, {"error": "Bir martada ko'pi bilan 3 oy belgilash mumkin"}
    if kind and kind not in ABS_KINDS:
        return 400, {"error": "Sababli yoki Sababsiz ni tanlang"}
    if kind == "excused" and reason not in (CFG.get("absence_reasons") or []):
        return 400, {"error": "Sababni ro'yxatdan tanlang"}
    if kind != "excused":
        reason = ""
    rest = cal_days(d1, d2)
    n, x, nowt = 0, a, fmt_time(now_local())
    while x <= z:
        ds = x.strftime("%Y-%m-%d")
        x += timedelta(days=1)
        if not kind:
            db.x("DELETE FROM absences WHERE pkey=? AND date=?", (key, ds))
            n += 1
        elif ds not in rest:
            db.x("INSERT OR REPLACE INTO absences(pkey, date, kind, reason, by, at) VALUES(?,?,?,?,?,?)",
                 (key, ds, kind, reason, me, nowt))
            n += 1
    return 200, {"ok": True, "days": n, "skipped": 0 if not kind else len(rest)}
