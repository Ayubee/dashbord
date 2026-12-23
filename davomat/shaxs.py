"""Shaxsni aniqlash (terminal ID -> xodim) va o'tishlarni keldi/ketdi ga ajratish."""
import re
import secrets
import threading
from datetime import datetime, timedelta

from davomat.hisob import boshlangan_kun
from davomat.hodisalar import term_names
from umumiy.asos import CFG, db, fmt_time, IN_ST, now_local, OUT_ST, parse_time


# ----------------------------------------------------------------- shaxs aniqlash (terminal ID -> xodim)
def make_ctx():
    return {
        "staff": {s["id"]: s for s in db.q("SELECT id, name, code, dept, created FROM staff")},
        "links": {(l["terminal_id"], l["emp"]): l["staff_id"] for l in db.q("SELECT * FROM links")},
        "tusers": {(u["terminal_id"], u["emp"]): u["name"] for u in db.q("SELECT * FROM term_users")},
        "tnames": term_names(),
        "first": {(r["terminal_id"], r["emp"]): r["d"] for r in db.q(
            "SELECT terminal_id, emp, MIN(date) d FROM events GROUP BY terminal_id, emp")},
        "tdept": {(r["terminal_id"], r["emp"]): r["name"] for r in db.q(
            "SELECT u.terminal_id, u.emp, g.name FROM term_users u JOIN term_groups g "
            "ON g.terminal_id = u.terminal_id AND g.group_id = u.dept_id")},
    }


def dept_of(sid, ctx):
    """Xodim departamenti: terminaldagisi (bir nechta bo'lsa — birinchisi), bo'lmasa dashboarddagi bo'limi."""
    if "sdept" not in ctx:
        sd = {}
        for k in sorted(ctx["links"]):
            v = ctx["links"][k]
            if v not in sd and ctx["tdept"].get(k):
                sd[v] = ctx["tdept"][k]
        ctx["sdept"] = sd
    s = ctx["staff"].get(sid) or {}
    return ctx["sdept"].get(sid) or s.get("dept") or ""


def staff_since(sid, ctx):
    """Xodim qaysi kundan kutiladi (undan oldingi kunlarda «kelmadi» deb yozilmaydi)."""
    if "since" not in ctx:
        f = {}
        for k, v in ctx["links"].items():
            d = ctx["first"].get(k)
            if d and d < f.get(v, "9"):
                f[v] = d
        ctx["since"] = {i: boshlangan_kun(s["created"], f.get(i)) for i, s in ctx["staff"].items()}
    return ctx["since"].get(sid, "")


def person_of(tid, emp, ctx, ev_name=""):
    sid = ctx["links"].get((tid, emp))
    s = ctx["staff"].get(sid)
    if s:
        return {"key": f"s{sid}", "name": s["name"], "code": s["code"] or "", "dept": dept_of(sid, ctx), "linked": True,
                "since": staff_since(sid, ctx)}
    return {"key": f"t{tid}-{emp}", "name": ctx["tusers"].get((tid, emp)) or ev_name or "",
            "code": f"{ctx['tnames'].get(tid, '?')} · ID {emp}", "dept": ctx["tdept"].get((tid, emp), ""),
            "linked": False, "since": ctx["first"].get((tid, emp), "")}


def key_pairs(key, ctx):
    """Shaxs kaliti -> [(terminal_id, emp), ...]"""
    if key.startswith("s"):
        sid = int(key[1:])
        return [k for k, v in ctx["links"].items() if v == sid]
    m = re.fullmatch(r"t(\d+)-(.+)", key)
    return [(int(m.group(1)), m.group(2))] if m else []


def max_shift_sec():
    try:
        return max(4.0, min(36.0, float(CFG.get("max_shift_hours", 20)))) * 3600
    except (TypeError, ValueError):
        return 20 * 3600


def classify(evs):
    """Bir kishining o'tishlari (vaqt bo'yicha, bir necha kun bo'lishi mumkin) -> keldi/ketdi/takror
    va har bir o'tishning ish kuni (e["wd"]).
    Qo'lda tuzatilgan holat (manual_kind) hammasidan ustun, keyin terminal holati (checkIn/checkOut).
    Tungi smena: kirishdan keyin max_shift_hours ichidagi chiqish (terminal yoki qo'lda "Ketdi" deb belgilangan)
    yarim tundan keyin bo'lsa ham kirish kuniga yoziladi. Holatsiz o'tishlar avvalgidek har kuni
    keldi/ketdi navbati bilan, kun boshida "keldi" dan boshlanadi."""
    gap = CFG.get("repeat_gap_seconds", 60)
    maxs = max_shift_sec()
    prev_t, prev_wd = None, None
    open_wd, last_in_t = None, None   # ochiq smena: qaysi kun boshlangan va oxirgi "keldi" vaqti
    for e in evs:
        t = parse_time(e["time"])
        if e.get("manual_kind") in MANUAL_KINDS:
            k = e["manual_kind"]
        elif prev_t is not None and (t - prev_t).total_seconds() < gap:
            k = "repeat"
        elif e["att_status"] in IN_ST:
            k = "in"
        elif e["att_status"] in OUT_ST:
            k = "out"
        else:
            k = "out" if open_wd == e["date"] else "in"
        if k == "repeat":
            wd = prev_wd or e["date"]
        elif k == "in":
            wd = e["date"]
            if open_wd != wd:
                open_wd = wd
            last_in_t = t
        else:
            carry = open_wd is not None and (open_wd == e["date"] or (t - last_in_t).total_seconds() <= maxs)
            wd = open_wd if carry else e["date"]
            open_wd, last_in_t = None, None
        prev_t, prev_wd = t, wd
        e["kind"], e["wd"] = k, wd


MANUAL_KINDS = ("in", "out", "repeat")


def set_event_kind(b, me):
    """O'tish holatini qo'lda o'zgartirish: in / out / repeat, yoki "" — terminal holatiga qaytarish."""
    try:
        eid = int(b.get("id") or 0)
    except (TypeError, ValueError):
        eid = 0
    kind = str(b.get("kind") or "")
    if kind and kind not in MANUAL_KINDS:
        return 400, {"error": "Holat noto'g'ri"}
    if not db.q("SELECT 1 FROM events WHERE id=?", (eid,)):
        return 404, {"error": "O'tish topilmadi"}
    if kind:
        db.x("UPDATE events SET manual_kind=?, manual_by=?, manual_at=? WHERE id=?",
             (kind, me, fmt_time(now_local()), eid))
    else:
        db.x("UPDATE events SET manual_kind=NULL, manual_by=NULL, manual_at=NULL WHERE id=?", (eid,))
    print(f"[tuzatish] o'tish #{eid}: {kind or 'avtomatik'} ({me})", flush=True)
    return 200, {"ok": True}


QOSHISH_LOCK = threading.Lock()


def add_manual_event(b, me):
    """Terminaldan o'tishni unutgan xodimga keldi/ketdi vaqtini qo'lda qo'shish.
    Terminal o'qishi va ofis↔bulut sinxroni bunday o'tishlarni hisobga olmaydi (added_by)."""
    ctx = make_ctx()
    key, kind = str(b.get("key") or ""), str(b.get("kind") or "")
    d, hm_ = str(b.get("date") or ""), str(b.get("time") or "")
    if kind not in ("in", "out"):
        return 400, {"error": "Keldi yoki Ketdi ni tanlang"}
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d) or not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", hm_):
        return 400, {"error": "Sana va vaqtni to'g'ri kiriting"}
    try:
        dt = datetime.strptime(f"{d} {hm_}", "%Y-%m-%d %H:%M").replace(tzinfo=now_local().tzinfo)
    except ValueError:
        return 400, {"error": "Sana noto'g'ri"}
    if dt > now_local() + timedelta(minutes=1):
        return 400, {"error": "Kelajakdagi vaqtni qo'shib bo'lmaydi"}
    pairs = key_pairs(key, ctx)
    if not pairs:
        return 400, {"error": "Xodim hech bir terminal ID siga bog'lanmagan — avval Sozlamalar → Moslash bo'limida bog'lang"}
    # shaxs o'sha kuni qaysi terminalda o'tgan bo'lsa — o'sha ID ga yozamiz
    used = db.q("SELECT terminal_id, emp FROM events WHERE date BETWEEN ? AND ? ORDER BY time DESC",
                (_shift_day(d, -1), _shift_day(d, 1)))
    tid, emp = next(((r["terminal_id"], r["emp"]) for r in used if (r["terminal_id"], r["emp"]) in pairs), pairs[0])
    name = person_of(tid, emp, ctx)["name"]
    t = fmt_time(dt)
    with QOSHISH_LOCK:   # tekshirish va yozish bitta amal: tugma ikki marta bosilsa ham bitta yozuv
        if db.q("SELECT 1 FROM events WHERE terminal_id=? AND emp=? AND substr(time,1,16)=?", (tid, emp, t[:16])):
            return 409, {"error": "Shu daqiqada o'tish allaqachon bor"}
        while True:   # terminal seriyalari musbat — qo'lda qo'shilganlarga manfiy, takrorlanmas raqam
            serial = -1 - secrets.randbelow(10 ** 12)
            if not db.q("SELECT 1 FROM events WHERE terminal_id=? AND serial=?", (tid, serial)):
                break
        nowt = fmt_time(now_local())
        eid = db.x("INSERT INTO events(terminal_id, serial, time, date, emp, name, att_status, verify, picture_url, "
                   "manual_kind, manual_by, manual_at, added_by) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (tid, serial, t, d, emp, name, "checkIn" if kind == "in" else "checkOut", "manual", "",
                    kind, me, nowt, me))
    print(f"[qo'lda] {name or emp}: {'keldi' if kind == 'in' else 'ketdi'} {t} qo'shildi ({me})", flush=True)
    return 200, {"ok": True, "id": eid}


def delete_manual_event(b, me):
    try:
        eid = int(b.get("id") or 0)
    except (TypeError, ValueError):
        eid = 0
    r = db.q("SELECT name, time FROM events WHERE id=? AND added_by IS NOT NULL", (eid,))
    if not r:
        return 404, {"error": "Faqat qo'lda qo'shilgan o'tishni o'chirish mumkin"}
    db.x("DELETE FROM events WHERE id=? AND added_by IS NOT NULL", (eid,))
    print(f"[qo'lda] {r[0]['name']}: {r[0]['time']} o'chirildi ({me})", flush=True)
    return 200, {"ok": True}


def _shift_day(d, n):
    return (datetime.strptime(d, "%Y-%m-%d") + timedelta(days=n)).strftime("%Y-%m-%d")


def work_groups(d1, d2, ctx, tid=None):
    """Ish kunlari bo'yicha: {sana: {xodim_kaliti: {"p":..., "evs": [...]}}}.
    Oldingi 2 kun (ochiq smenani bilish uchun) va keyingi kun (yarim tundan keyingi chiqish) ham o'qiladi."""
    try:
        lo, hi = _shift_day(d1, -2), _shift_day(d2, 1)
    except (TypeError, ValueError):
        return {}
    sql = ("SELECT id, terminal_id, time, date, emp, name, att_status, manual_kind, manual_by, manual_at, added_by "
           "FROM events WHERE date BETWEEN ? AND ?")
    args = [lo, hi]
    if tid:
        sql += " AND terminal_id=?"
        args.append(tid)
    people = {}
    for e in db.q(sql + " ORDER BY time, id", args):
        p = person_of(e["terminal_id"], e["emp"], ctx, e["name"])
        g = people.setdefault(p["key"], {"p": p, "evs": []})
        e["terminal"] = ctx["tnames"].get(e["terminal_id"], "—")
        g["evs"].append(e)
    out = {}
    for key, g in people.items():
        classify(g["evs"])
        for e in g["evs"]:
            if d1 <= e["wd"] <= d2:
                out.setdefault(e["wd"], {}).setdefault(key, {"p": g["p"], "evs": []})["evs"].append(e)
    return out


def day_groups(d, ctx, tid=None):
    return work_groups(d, d, ctx, tid).get(d, {})


def event_kinds(dates, ctx):
    """O'tish id -> (holat, ish kuni guruhi). Yarim tundan keyingi chiqish oldingi kunga tegishli bo'lishi mumkin."""
    dates = sorted(dates)
    if not dates:
        return {}
    out = {}
    for groups in work_groups(_shift_day(dates[0], -1), dates[-1], ctx).values():
        for g in groups.values():
            for e in g["evs"]:
                out[e["id"]] = (e["kind"], g)
    return out


def roster(ctx, tid=None):
    """Kutilayotgan odamlar: ro'yxatdagi xodimlar + hali bog'lanmagan terminal foydalanuvchilari."""
    out = {}
    for sid, s in ctx["staff"].items():
        if tid and not any(v == sid and k[0] == tid for k, v in ctx["links"].items()):
            continue
        out[f"s{sid}"] = {"key": f"s{sid}", "name": s["name"], "code": s["code"] or "", "dept": dept_of(sid, ctx),
                          "linked": True, "since": staff_since(sid, ctx)}
    for (t, emp), name in ctx["tusers"].items():
        if (t, emp) in ctx["links"] and ctx["links"][(t, emp)] in ctx["staff"]:
            continue
        if tid and t != tid:
            continue
        if t not in ctx["tnames"]:
            continue
        p = person_of(t, emp, ctx)
        out[p["key"]] = p
    return out


def unlinked_count(ctx):
    return sum(1 for (t, emp) in ctx["tusers"] if t in ctx["tnames"]
               and ctx["links"].get((t, emp)) not in ctx["staff"])
