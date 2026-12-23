"""Davomat hisobi: kunlik, oylik, Excel/CSV, oxirgi o'tishlar."""
import calendar
import csv
import io
from datetime import date, datetime, timedelta

from davomat.hodisalar import terminals
from davomat.kalendar import absences_in, cal_days, CAL_KINDS
from davomat.shaxs import day_groups, event_kinds, make_ctx, max_shift_sec, person_of, roster, work_groups
from umumiy.asos import CFG, db, now_local, parse_time
from umumiy.excel import xlsx_bytes


# ----------------------------------------------------------------- hisobotlar
def day_summary(d, tid=None, ctx=None, groups=None, cal=None, absn=None):
    ctx = ctx or make_ctx()
    if groups is None:
        groups = day_groups(d, ctx, tid)
    dtype = (cal if cal is not None else cal_days(d, d)).get(d)
    if absn is None:
        absn = absences_in(d, d)
    now = now_local()
    is_today = d == now.strftime("%Y-%m-%d")
    is_yday = d == (now - timedelta(days=1)).strftime("%Y-%m-%d")
    maxs = max_shift_sec()
    ws = CFG.get("work_start", "09:00")
    wh, wm = map(int, ws.split(":"))
    rows = []
    for key, g in groups.items():
        lst = g["evs"]
        real = [e for e in lst if e["kind"] != "repeat"]
        ins = [e for e in real if e["kind"] == "in"]
        outs = [e for e in real if e["kind"] == "out"]
        worked, cur = 0.0, None
        for e in real:
            if e["kind"] == "in" and cur is None:
                cur = parse_time(e["time"])
            elif e["kind"] == "out" and cur is not None:
                worked += (parse_time(e["time"]) - cur).total_seconds()
                cur = None
        inside = bool(real) and real[-1]["kind"] == "in"
        # hali chiqmagan: bugun kelgan, yoki kecha kelgan-u tungi smena hali tugamagan
        open_now = inside and (is_today or (is_yday and (now - parse_time(real[-1]["time"])).total_seconds() <= maxs))
        if cur is not None and open_now:
            worked += max(0, (now - cur).total_seconds())
        first = ins[0] if ins else (real[0] if real else lst[0])
        last_out = outs[-1] if outs else None
        hh, mm = map(int, first["time"][11:16].split(":"))
        late = 0 if dtype else max(0, hh * 60 + mm - (wh * 60 + wm))   # dam olish/bayramda kechikish yo'q
        p = g["p"]
        rows.append({**p, "first_in": first["time"], "first_id": first["id"], "first_term": first["terminal"],
                     "last_out": last_out["time"] if last_out else None,
                     "last_out_term": last_out["terminal"] if last_out else None,
                     "out_next_day": bool(last_out) and last_out["time"][:10] != d,
                     "inside": open_now, "worked_min": int(worked // 60), "late_min": late,
                     "count": len(lst), "terminals": sorted({e["terminal"] for e in lst})})
    rows.sort(key=lambda r: r["first_in"])
    present = {r["key"] for r in rows}
    ros = roster(ctx, tid)
    absent = sorted([{**p, "absence": absn.get((k, d))} for k, p in ros.items() if k not in present],
                    key=lambda p: (not p["linked"], (p["name"] or "").lower(), p["key"]))
    exc = sum(1 for p in absent if (p["absence"] or {}).get("kind") == "excused")
    unx = sum(1 for p in absent if (p["absence"] or {}).get("kind") == "unexcused")
    return {"date": d, "work_start": ws, "rows": rows, "absent": absent, "day_type": dtype,
            "stats": {"total": len(present | set(ros)), "came": len(rows),
                      "inside": sum(r["inside"] for r in rows),
                      "late": sum(1 for r in rows if r["late_min"] > 0),
                      "absent": 0 if dtype else len(absent),
                      "excused": 0 if dtype else exc, "unexcused": 0 if dtype else unx}}


def month_summary(m, tid=None):
    y, mo = map(int, m.split("-"))
    ndays = calendar.monthrange(y, mo)[1]
    today = now_local().strftime("%Y-%m-%d")
    ctx = make_ctx()
    people = {}
    m1, m2 = f"{y:04d}-{mo:02d}-01", f"{y:04d}-{mo:02d}-{ndays:02d}"
    wg = work_groups(m1, m2, ctx, tid)
    cal, absn = cal_days(m1, m2), absences_in(m1, m2)
    for d in range(1, ndays + 1):
        ds = f"{y:04d}-{mo:02d}-{d:02d}"
        if ds > today:
            break
        for r in day_summary(ds, tid, ctx, wg.get(ds, {}), cal, {})["rows"]:
            p = people.setdefault(r["key"], {k: r[k] for k in ("key", "name", "code", "dept", "linked")} | {"days": {}})
            p["days"][str(d)] = {"w": r["worked_min"], "late": r["late_min"], "in": r["first_in"][11:16],
                                 "out": r["last_out"][11:16] if r["last_out"] else None,
                                 "terms": r["terminals"]}
    for k, p in roster(ctx, tid).items():
        people.setdefault(k, {**p, "days": {}})
    for p in people.values():
        p["abs"] = {}
    for (k, ds), a in absn.items():   # kelgan kuni yoki kelajak kunlar uchun belgi ko'rsatilmaydi
        dd = str(int(ds[8:10]))
        if k in people and dd not in people[k]["days"] and ds <= today:
            people[k]["abs"][dd] = {"kind": a["kind"], "reason": a["reason"]}
    rows = sorted(people.values(), key=lambda p: (not p["linked"], (p["name"] or "").lower(), p["key"]))
    for p in rows:
        p["excused_days"] = sum(1 for v in p["abs"].values() if v["kind"] == "excused")
        p["unexcused_days"] = sum(1 for v in p["abs"].values() if v["kind"] == "unexcused")
        p["total_days"] = len(p["days"])
        p["total_min"] = sum(v["w"] for v in p["days"].values())
        p["late_days"] = sum(1 for v in p["days"].values() if v["late"] > 0)
    return {"month": m, "days": ndays, "today": today, "work_start": CFG.get("work_start"), "rows": rows,
            "day_types": {str(int(k[8:10])): v for k, v in cal.items()}}


def export_csv(d1, d2, tid=None):
    out = io.StringIO()
    out.write("﻿")  # Excel UTF-8 ni to'g'ri o'qishi uchun
    w = csv.writer(out, delimiter=";")
    w.writerow(["Sana", "Xodim", "Tabel / ID", "Departament", "Keldi", "Keldi (terminal)", "Ketdi", "Ketdi (terminal)",
                "Ishlagan (soat)", "Kechikish (soat:daq)", "Terminallar", "Holat"])
    dt = datetime.strptime(d1, "%Y-%m-%d")
    end = datetime.strptime(d2, "%Y-%m-%d")
    ctx = make_ctx()
    wg = work_groups(d1, d2, ctx, tid)
    cal, absn = cal_days(d1, d2), absences_in(d1, d2)

    def abs_txt(a):
        return ("Sababli: " + a["reason"]) if a["kind"] == "excused" else "Sababsiz"
    while dt <= end:
        ds = dt.strftime("%Y-%m-%d")
        s = day_summary(ds, tid, ctx, wg.get(ds, {}), cal, absn)
        dtxt = (CAL_KINDS[s["day_type"]["kind"]] + (": " + s["day_type"]["name"] if s["day_type"]["name"] else "")) \
            if s["day_type"] else ""
        for r in s["rows"]:
            out_t = (r["last_out"][11:16] + (" (+1)" if r["out_next_day"] else "")) if r["last_out"] else ""
            w.writerow([s["date"], r["name"], r["code"], r["dept"], r["first_in"][11:16], r["first_term"],
                        out_t, r["last_out_term"] or "",
                        f"{r['worked_min'] // 60}:{r['worked_min'] % 60:02d}",
                        f"{r['late_min'] // 60}:{r['late_min'] % 60:02d}" if r["late_min"] else "",
                        ", ".join(r["terminals"]), dtxt])
        if not s["day_type"]:
            for p in s["absent"]:
                if p["absence"]:
                    w.writerow([s["date"], p["name"], p["code"], p["dept"], "", "", "", "", "", "", "",
                                abs_txt(p["absence"])])
        dt += timedelta(days=1)
    return out.getvalue().encode("utf-8")


WEEKDAYS_UZ = ("Dushanba", "Seshanba", "Chorshanba", "Payshanba", "Juma", "Shanba", "Yakshanba")


def export_xlsx(d1, d2, tid=None):
    """Davomat .xlsx: har kuni har bir xodim keldi/kelmadi, xodim bo'yicha jami va kunlar jadvali."""
    try:
        a, b = date.fromisoformat(d1), date.fromisoformat(d2)
    except (TypeError, ValueError):
        return None, "Sanalarni to'g'ri tanlang"
    today = now_local().date()
    b = min(b, today)
    if b < a:
        return None, "Kelajakdagi kun uchun hisobot yo'q"
    if (b - a).days > 92:
        return None, "Davr juda uzun — ko'pi bilan 93 kun (3 oy)"
    d1, d2 = a.isoformat(), b.isoformat()
    ctx = make_ctx()
    wg = work_groups(d1, d2, ctx, tid)
    cal, absn = cal_days(d1, d2), absences_in(d1, d2)
    hm = lambda m: f"{m // 60}:{m % 60:02d}"
    rows, people, grid, days = [], {}, {}, []
    person = lambda pp: people.setdefault(pp["key"], {"p": pp, "work": 0, "came": 0, "abs": 0, "exc": 0, "unx": 0,
                                                      "late_n": 0, "late": 0, "min": 0})
    x = a
    while x <= b:
        ds = x.isoformat()
        days.append(ds)
        s = day_summary(ds, tid, ctx, wg.get(ds, {}), cal, absn)
        dt = s["day_type"]
        dtxt = (CAL_KINDS[dt["kind"]] + (": " + dt["name"] if dt["name"] else "")) if dt else "Ish kuni"
        wd = WEEKDAYS_UZ[x.weekday()]
        for r in s["rows"]:
            p = person(r)
            p["came"] += 1
            p["min"] += r["worked_min"]
            if r["late_min"]:
                p["late_n"] += 1
                p["late"] += r["late_min"]
            if not dt:
                p["work"] += 1
            out_t = (r["last_out"][11:16] + (" (+1 kun)" if r["out_next_day"] else "")) if r["last_out"] \
                else ("hali ishda" if r["inside"] else "")
            rows.append([ds, wd, r["name"], r["code"], r["dept"], "Keldi", "", r["first_in"][11:16], r["first_term"],
                         out_t, r["last_out_term"] or "", round(r["worked_min"] / 60, 2), hm(r["worked_min"]),
                         r["late_min"] or None, ", ".join(r["terminals"]), dtxt])
            grid[(r["key"], ds)] = r["first_in"][11:16]
        for pp in s["absent"]:
            if dt:
                grid[(pp["key"], ds)] = "dam"
                person(pp)
                continue
            p = person(pp)
            ab = pp["absence"] or {}
            if x == today and not ab:          # bugun: kun hali tugamagan
                rows.append([ds, wd, pp["name"], pp["code"], pp["dept"], "Hali kelmagan", "", "", "", "", "", None, "",
                             None, "", dtxt])
                grid[(pp["key"], ds)] = "—"
                continue
            p["work"] += 1
            p["abs"] += 1
            if ab.get("kind") == "excused":
                p["exc"] += 1
                why, g = "Sababli" + (": " + ab["reason"] if ab.get("reason") else ""), "sababli"
            elif ab.get("kind") == "unexcused":
                p["unx"] += 1
                why, g = "Sababsiz", "sababsiz"
            else:
                why, g = "Belgilanmagan", "kelmadi"
            rows.append([ds, wd, pp["name"], pp["code"], pp["dept"], ("Kelmadi", "red"), why, "", "", "", "", None, "",
                         None, "", dtxt])
            grid[(pp["key"], ds)] = (g, "red") if g != "sababli" else g
        x += timedelta(days=1)

    order = sorted(people.values(), key=lambda v: (not v["p"].get("linked", True), (v["p"]["name"] or "").lower()))
    summ = [[v["p"]["name"], v["p"]["code"], v["p"]["dept"], v["work"], v["came"], (v["abs"], "red") if v["abs"] else 0,
             v["exc"], v["unx"], round(v["came"] / v["work"] * 100) if v["work"] else None,
             v["late_n"], v["late"], round(v["min"] / 60, 2), hm(v["min"])] for v in order]
    mat = [[v["p"]["name"], v["p"]["code"], v["p"]["dept"]] + [grid.get((v["p"]["key"], ds), "") for ds in days]
           + [v["came"], v["abs"]] for v in order]
    tname = next((t["name"] for t in terminals() if t["id"] == tid), "") if tid else "Hamma terminallar"
    info = [["Davr", f"{a:%d.%m.%Y} — {b:%d.%m.%Y}"], ["Terminal", tname],
            ["Ish boshlanishi", CFG.get("work_start", "09:00")],
            ["Tayyorlangan", now_local().strftime("%d.%m.%Y %H:%M")], ["", ""],
            ["Davomat", "Har kuni har bir xodim: Keldi yoki Kelmadi (sababli / sababsiz / belgilanmagan)."],
            ["Jami", "Xodim bo'yicha: ish kunlari, kelgan va kelmagan kunlar, kechikish, ishlagan soat."],
            ["Kunlar", "Jadval: kelgan kuni — kelgan vaqti, kelmagan kuni — sababi, dam olish/bayram — «dam», "
                       "bugun hali kelmagan — «—»."],
            ["", ""], ["Eslatma", "Ish kunlari — dam olish va bayram kunlarisiz. Dam olish kuni kelganlar ham «Keldi» "
                                  "bo'lib yoziladi, lekin kelmaganlari hisoblanmaydi."]]
    sheets = [
        ("Davomat", [("Sana", "d", 11), ("Hafta kuni", "s", 12), ("Xodim", "s", 28), ("Tabel / ID", "s", 11),
                     ("Bo'lim", "s", 16), ("Holat", "s", 10), ("Sabab", "s", 22), ("Keldi", "s", 8),
                     ("Keldi (terminal)", "s", 16), ("Ketdi", "s", 14), ("Ketdi (terminal)", "s", 16),
                     ("Ishlagan (soat)", "n", 10), ("Ishlagan (s:daq)", "s", 10), ("Kechikish (daq)", "n", 10),
                     ("Terminallar", "s", 20), ("Kun turi", "s", 16)], rows),
        ("Jami", [("Xodim", "s", 28), ("Tabel / ID", "s", 11), ("Bo'lim", "s", 16), ("Ish kunlari", "n", 9),
                  ("Keldi (kun)", "n", 9), ("Kelmadi (kun)", "n", 10), ("Sababli", "n", 9), ("Sababsiz", "n", 9),
                  ("Davomat %", "n", 10), ("Kechikkan kunlar", "n", 10), ("Kechikish jami (daq)", "n", 11),
                  ("Ishlagan (soat)", "n", 10), ("Ishlagan (s:daq)", "s", 11)], summ),
        ("Kunlar", [("Xodim", "s", 28), ("Tabel / ID", "s", 11), ("Bo'lim", "s", 16)]
         + [(f"{date.fromisoformat(ds):%d.%m}", "s", 9) for ds in days]
         + [("Keldi", "n", 7), ("Kelmadi", "n", 8)], mat),
        ("Izoh", [(None, "s", 18), (None, "s", 90)], info),
    ]
    return xlsx_bytes(sheets), None


def feed(after):
    if after <= 0:
        evs = db.q("SELECT id, terminal_id, time, date, emp, name FROM events ORDER BY time DESC, id DESC LIMIT 40")
    else:
        evs = db.q("SELECT id, terminal_id, time, date, emp, name FROM events WHERE id>? ORDER BY id LIMIT 50",
                   (after,))
    ctx = make_ctx()
    kinds = event_kinds({e["date"] for e in evs}, ctx)
    out = []
    for e in evs:
        p = person_of(e["terminal_id"], e["emp"], ctx, e["name"])
        out.append({"id": e["id"], "time": e["time"], "kind": kinds.get(e["id"], ("in",))[0], **p,
                    "terminal": ctx["tnames"].get(e["terminal_id"], "—")})
    mx = db.q("SELECT COALESCE(MAX(id),0) m FROM events")[0]["m"]
    return {"events": out, "max_id": mx}
