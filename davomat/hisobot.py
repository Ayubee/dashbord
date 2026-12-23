"""Davomat hisobi: kunlik, oylik, Excel/CSV, oxirgi o'tishlar."""
import calendar
import csv
import io
from datetime import date, datetime, timedelta

from davomat.hisob import davomat_foizi, kelmagan_holati, kun_hisobi
from davomat.hodisalar import terminals
from davomat.kalendar import absences_in, cal_days, CAL_KINDS
from davomat.shaxs import day_groups, event_kinds, make_ctx, max_shift_sec, person_of, roster, work_groups
from umumiy.asos import CFG, db, now_local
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
    maxs = max_shift_sec()
    ws = CFG.get("work_start", "09:00")
    rows = []
    for g in groups.values():
        lst = g["evs"]
        r = kun_hisobi(lst, d, now, ws, bool(dtype), maxs)
        if not r:                       # hamma o'tishi «Hisobga olinmasin» — kelgan emas
            continue
        first, last_out = r["first"], r["last"]
        rows.append({**g["p"], "first_in": first["time"] if first else None, "first_id": first["id"] if first else None,
                     "first_term": first["terminal"] if first else "",
                     "last_out": last_out["time"] if last_out else None,
                     "last_out_term": last_out["terminal"] if last_out else None,
                     "out_next_day": bool(last_out) and last_out["time"][:10] != d,
                     "inside": r["inside"], "worked_min": r["worked_min"], "late_min": r["late_min"],
                     "no_in": r["no_in"], "no_out": r["no_out"],
                     "count": len(lst), "terminals": sorted({e["terminal"] for e in lst})})
    rows.sort(key=lambda r: r["first_in"] or r["last_out"] or "")
    present = {r["key"] for r in rows}
    ros = {k: p for k, p in roster(ctx, tid).items() if p["since"] <= d}
    absent = []
    for k, p in ros.items():
        if k not in present:
            ab = absn.get((k, d))
            absent.append({**p, "absence": ab, "holat": kelmagan_holati(ab, is_today)})
    absent.sort(key=lambda p: (not p["linked"], (p["name"] or "").lower(), p["key"]))
    n = lambda *h: 0 if dtype else sum(1 for p in absent if p["holat"] in h)
    return {"date": d, "work_start": ws, "rows": rows, "absent": absent, "day_type": dtype,
            "stats": {"total": len(present | set(ros)), "came": len(rows),
                      "rate": None if dtype else davomat_foizi(len(present | set(ros)), len(rows)),
                      "inside": sum(r["inside"] for r in rows),
                      "late": sum(1 for r in rows if r["late_min"] > 0),
                      "no_out": sum(r["no_out"] for r in rows), "no_in": sum(r["no_in"] for r in rows),
                      "absent": n("absent", "excused", "unexcused"), "pending": n("pending"),
                      "excused": n("excused"), "unexcused": n("unexcused")}}


def dinamika(d1, d2, tid=None):
    """Kunma-kun davomat (grafik uchun). Dam olish kunida foiz yo'q (None); bugungi kun hali tugamagan — tugadi=False."""
    today = now_local().strftime("%Y-%m-%d")
    d2 = min(d2, today)
    ctx, cal, absn = make_ctx(), cal_days(d1, d2), absences_in(d1, d2)
    wg, kunlar = work_groups(d1, d2, ctx, tid), []
    d = date.fromisoformat(d1)
    while d.isoformat() <= d2:
        ds = d.isoformat()
        s = day_summary(ds, tid, ctx, wg.get(ds, {}), cal, absn)["stats"]
        dam = cal.get(ds)
        kunlar.append({"date": ds, "dam": dam["name"] or CAL_KINDS.get(dam["kind"], "Dam olish") if dam else None,
                       "total": s["total"], "came": s["came"], "late": s["late"], "absent": s["absent"], "excused": s["excused"],
                       "rate": None if dam else davomat_foizi(s["total"], s["came"]), "tugadi": ds < today})
        d += timedelta(days=1)
    return {"days": kunlar}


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
            p = people.setdefault(r["key"], {k: r[k] for k in ("key", "name", "code", "dept", "linked", "since")} | {"days": {}})
            p["days"][str(d)] = {"w": r["worked_min"], "late": r["late_min"], "in": r["first_in"][11:16] if r["first_in"] else None,
                                 "out": r["last_out"][11:16] if r["last_out"] else None,
                                 "no_in": r["no_in"], "no_out": r["no_out"], "terms": r["terminals"]}
    for k, p in roster(ctx, tid).items():
        people.setdefault(k, {**p, "days": {}})
    for p in people.values():
        p["abs"] = {}
    for (k, ds), a in absn.items():   # kelgan, dam olish yoki kelajak kunlar uchun belgi ko'rsatilmaydi
        dd = str(int(ds[8:10]))
        if k in people and dd not in people[k]["days"] and ds <= today and ds not in cal:
            people[k]["abs"][dd] = {"kind": a["kind"], "reason": a["reason"]}
    rows = sorted(people.values(), key=lambda p: (not p["linked"], (p["name"] or "").lower(), p["key"]))
    for p in rows:
        p["excused_days"] = sum(1 for v in p["abs"].values() if v["kind"] == "excused")
        p["unexcused_days"] = sum(1 for v in p["abs"].values() if v["kind"] == "unexcused")
        p["total_days"] = len(p["days"])
        p["total_min"] = sum(v["w"] for v in p["days"].values())
        p["late_days"] = sum(1 for v in p["days"].values() if v["late"] > 0)
        p["no_out_days"] = sum(1 for v in p["days"].values() if v["no_out"])
        # ish kunlari: xodim ro'yxatda bo'lgan, dam olishsiz kunlar; bugun — faqat kelgan bo'lsa (kun hali tugamagan)
        since = p.get("since") or ""
        ish = [str(d) for d in range(1, ndays + 1) for ds in [f"{m1[:8]}{d:02d}"]
               if since <= ds <= today and ds not in cal and (ds < today or str(d) in p["days"])]
        p["work_days"] = len(ish)
        p["came_work_days"] = sum(1 for d in ish if d in p["days"])
        p["absent_days"] = p["work_days"] - p["came_work_days"]
        p["rate"] = davomat_foizi(p["work_days"], p["came_work_days"])
    return {"month": m, "days": ndays, "today": today, "work_start": CFG.get("work_start"), "rows": rows,
            "day_types": {str(int(k[8:10])): v for k, v in cal.items()}}


def belgi_yoq(r):
    return "Kelishi belgilanmagan" if r["no_in"] else "Ketishi belgilanmagan" if r["no_out"] else ""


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

    def abs_txt(p):
        return {"excused": "Sababli: " + ((p["absence"] or {}).get("reason") or ""), "unexcused": "Sababsiz",
                "pending": "Hali kelmagan", "absent": "Kelmadi (belgilanmagan)"}[p["holat"]]
    while dt <= end:
        ds = dt.strftime("%Y-%m-%d")
        s = day_summary(ds, tid, ctx, wg.get(ds, {}), cal, absn)
        dtxt = (CAL_KINDS[s["day_type"]["kind"]] + (": " + s["day_type"]["name"] if s["day_type"]["name"] else "")) \
            if s["day_type"] else ""
        for r in s["rows"]:
            out_t = (r["last_out"][11:16] + (" (+1)" if r["out_next_day"] else "")) if r["last_out"] else ""
            w.writerow([s["date"], r["name"], r["code"], r["dept"], (r["first_in"] or "")[11:16], r["first_term"],
                        out_t, r["last_out_term"] or "",
                        f"{r['worked_min'] // 60}:{r['worked_min'] % 60:02d}",
                        f"{r['late_min'] // 60}:{r['late_min'] % 60:02d}" if r["late_min"] else "",
                        ", ".join(r["terminals"]), "; ".join(x for x in (dtxt, belgi_yoq(r)) if x)])
        if not s["day_type"]:
            for p in s["absent"]:
                w.writerow([s["date"], p["name"], p["code"], p["dept"], "", "", "", "", "", "", "", abs_txt(p)])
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
    person = lambda pp: people.setdefault(pp["key"], {"p": pp, "work": 0, "came": 0, "rest": 0, "noout": 0, "abs": 0, "exc": 0, "unx": 0,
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
            p["came" if not dt else "rest"] += 1
            p["noout"] += r["no_out"]
            p["min"] += r["worked_min"]
            if r["late_min"]:
                p["late_n"] += 1
                p["late"] += r["late_min"]
            if not dt:
                p["work"] += 1
            out_t = (r["last_out"][11:16] + (" (+1 kun)" if r["out_next_day"] else "")) if r["last_out"] \
                else ("hali ishda" if r["inside"] else "")
            rows.append([ds, wd, r["name"], r["code"], r["dept"], "Keldi", belgi_yoq(r), (r["first_in"] or "")[11:16], r["first_term"],
                         out_t, r["last_out_term"] or "", round(r["worked_min"] / 60, 2), hm(r["worked_min"]),
                         r["late_min"] or None, ", ".join(r["terminals"]), dtxt])
            grid[(r["key"], ds)] = r["first_in"][11:16] if r["first_in"] else "keldi"
        for pp in s["absent"]:
            if dt:
                grid[(pp["key"], ds)] = "dam"
                person(pp)
                continue
            p = person(pp)
            ab = pp["absence"] or {}
            if pp["holat"] == "pending":       # bugun: kun hali tugamagan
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
             v["exc"], v["unx"], davomat_foizi(v["work"], v["came"]), v["rest"],
             v["late_n"], v["late"], round(v["min"] / 60, 2), hm(v["min"]), v["noout"]] for v in order]
    mat = [[v["p"]["name"], v["p"]["code"], v["p"]["dept"]] + [grid.get((v["p"]["key"], ds), "") for ds in days]
           + [v["came"] + v["rest"], v["abs"]] for v in order]
    tname = next((t["name"] for t in terminals() if t["id"] == tid), "") if tid else "Hamma terminallar"
    info = [["Davr", f"{a:%d.%m.%Y} — {b:%d.%m.%Y}"], ["Terminal", tname],
            ["Ish boshlanishi", CFG.get("work_start", "09:00")],
            ["Tayyorlangan", now_local().strftime("%d.%m.%Y %H:%M")], ["", ""],
            ["Davomat", "Har kuni har bir xodim: Keldi yoki Kelmadi (sababli / sababsiz / belgilanmagan)."],
            ["Jami", "Xodim bo'yicha: ish kunlari, kelgan va kelmagan kunlar, kechikish, ishlagan soat."],
            ["Kunlar", "Jadval: kelgan kuni — kelgan vaqti, kelmagan kuni — sababi, dam olish/bayram — «dam», "
                       "bugun hali kelmagan — «—»."],
            ["", ""], ["Eslatma", "Ish kunlari — dam olish va bayram kunlarisiz, xodim ro'yxatga qo'shilgan kundan "
                                  "boshlab. Dam olish kuni kelgani alohida ustunda va foizga kirmaydi."],
            ["", "Ketishi belgilanmagan kunda oxirgi kirishdan keyingi vaqt noma'lum, ishlagan soatga qo'shilmaydi."]]
    sheets = [
        ("Davomat", [("Sana", "d", 11), ("Hafta kuni", "s", 12), ("Xodim", "s", 28), ("Tabel / ID", "s", 11),
                     ("Bo'lim", "s", 16), ("Holat", "s", 10), ("Sabab", "s", 22), ("Keldi", "s", 8),
                     ("Keldi (terminal)", "s", 16), ("Ketdi", "s", 14), ("Ketdi (terminal)", "s", 16),
                     ("Ishlagan (soat)", "n", 10), ("Ishlagan (s:daq)", "s", 10), ("Kechikish (daq)", "n", 10),
                     ("Terminallar", "s", 20), ("Kun turi", "s", 16)], rows),
        ("Jami", [("Xodim", "s", 28), ("Tabel / ID", "s", 11), ("Bo'lim", "s", 16), ("Ish kunlari", "n", 9),
                  ("Keldi (kun)", "n", 9), ("Kelmadi (kun)", "n", 10), ("Sababli", "n", 9), ("Sababsiz", "n", 9),
                  ("Davomat %", "n", 10), ("Dam olish kuni kelgan", "n", 11), ("Kechikkan kunlar", "n", 10), ("Kechikish jami (daq)", "n", 11),
                  ("Ishlagan (soat)", "n", 10), ("Ishlagan (s:daq)", "s", 11),
                  ("Ketishi belgilanmagan kunlar", "n", 14)], summ),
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
