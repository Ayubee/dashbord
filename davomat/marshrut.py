"""Davomat bo'limi so'rovlari (/api/...). Qarz ma'lumoti bu yerda yo'q."""
import json
import re
from datetime import date

from davomat.hisobot import day_summary, dinamika, export_csv, export_xlsx, feed, month_summary
from davomat.kalendar import cal_days, calendar_info, calendar_save_day, calendar_save_settings, set_absence
from davomat.oyliklar import oy_public, oy_save, oy_sync, oy_test, OyError
from davomat.shaxs import (
    add_manual_event, day_groups, delete_manual_event, make_ctx, MANUAL_KINDS, set_event_kind, unlinked_count,
)
from davomat.terminal import (
    add_term_user_manual, cancel_job, delete_terminal, discover_info, door_control, enroll_person, get_face,
    get_log_photo, get_photo, handle_push, job_info, job_photo, job_result, jobs_for_office, notices_brief,
    notices_info, push_status, receive_log, receive_users, remove_person, save_terminal, set_forward,
    set_terminal_active, term_clock_now, term_overview,
)
from davomat.xodimlar import autolink, link_user, save_staff, staff_info, terminals_info
from umumiy.asos import CFG, db, DEMO, fmt_time, LOGIN_LOCK, now_local, oy_ok, sana_ok, save_config
from umumiy.kirish import TOPILMADI


def get(h, p, qs, user):
    today = now_local().strftime("%Y-%m-%d")
    tid = int(qs["terminal"]) if qs.get("terminal", "").isdigit() else None
    if p == "/api/state":
        return h.send(200, {"demo": DEMO, "today": today, "now": fmt_time(now_local()),
                               "work_start": CFG.get("work_start"),
                               "repeat_gap_seconds": CFG.get("repeat_gap_seconds"),
                               "max_shift_hours": CFG.get("max_shift_hours", 20),
                               "terminals": [{k: t[k] for k in ("id", "name", "host", "connected", "error",
                                                                 "need_login", "last_poll", "model",
                                                                 "events_total", "last_event", "active", "push",
                                                                 "office")}
                                             for t in terminals_info()],
                               "unlinked": unlinked_count(make_ctx()), **notices_brief()})
    if p == "/api/notices/brief":
        return h.send(200, notices_brief())
    if p == "/api/notices":
        return h.send(200, notices_info())
    m = re.fullmatch(r"/jobphoto/(\d+)", p)
    if m:
        r = job_photo(int(m.group(1)))
        return h.send(200, r, "image/jpeg", {"Cache-Control": "private, max-age=86400"}) if r else h.send(404, b"", "text/plain")
    if p == "/api/terminals":
        return h.send(200, {"terminals": [{k: v for k, v in t.items()} for t in terminals_info()]})
    if p == "/api/staff":
        return h.send(200, staff_info())
    if p == "/api/term/overview":
        try:
            days = min(90, max(1, int(qs.get("days") or 30)))
        except ValueError:
            days = 30
        return h.send(*term_overview(tid or 0, days))
    m = re.fullmatch(r"/logphoto/(\d+)", p)
    if m:
        r = get_log_photo(int(m.group(1)))
        return h.send(200, r, "image/jpeg", {"Cache-Control": "private, max-age=86400"}) if r else h.send(404, b"", "text/plain")
    if p == "/api/oyliklar":
        return h.send(200, oy_public())
    if p == "/api/calendar":
        return h.send(200, calendar_info())
    if p == "/api/feed":
        return h.send(200, feed(int(qs["after"]) if qs.get("after", "").isdigit() else 0))
    if p in ("/api/day", "/api/person") and qs.get("date") and not sana_ok(qs["date"]):
        return h.send(400, {"error": "Sana noto'g'ri"})
    if p == "/api/month" and qs.get("month") and not oy_ok(qs["month"]):
        return h.send(400, {"error": "Oy noto'g'ri"})
    if p == "/api/day":
        return h.send(200, day_summary(qs.get("date") or today, tid))
    if p == "/api/month":
        return h.send(200, month_summary(qs.get("month") or today[:7], tid))
    if p == "/api/davomat/dinamika":
        d1, d2 = qs.get("from", ""), qs.get("to", "")
        if not (sana_ok(d1) and sana_ok(d2)) or d2 < d1 or (date.fromisoformat(d2) - date.fromisoformat(d1)).days > 61:
            return h.send(400, {"error": "Sana oralig'i noto'g'ri"})
        return h.send(200, dinamika(d1, d2, tid))
    if p == "/api/person":
        pd, pk = qs.get("date", ""), qs.get("key", "")
        g = day_groups(pd, make_ctx(), tid).get(pk)
        evs = [{"id": e["id"], "time": e["time"], "kind": e["kind"], "terminal": e["terminal"],
                "manual": e["manual_kind"] in MANUAL_KINDS, "manual_by": e["manual_by"],
                "manual_at": e["manual_at"], "added": bool(e["added_by"])}
               for e in (g["evs"] if g else [])]
        ab = db.q("SELECT kind, reason, by, at FROM absences WHERE pkey=? AND date=?", (pk, pd))
        return h.send(200, {"events": evs, "absence": ab[0] if ab else None,
                               "day_type": cal_days(pd, pd).get(pd), "reasons": CFG.get("absence_reasons") or []})
    m = re.fullmatch(r"/api/jobs/(\d+)", p)
    if m:
        return h.send(*job_info(int(m.group(1))))
    if p == "/api/export.xlsx":
        data, err = export_xlsx(qs.get("from") or today, qs.get("to") or qs.get("from") or today, tid)
        if err:
            return h.send(400, {"error": err})
        return h.send(200, data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                         {"Content-Disposition": f'attachment; filename="davomat_{qs.get("from") or today}_{qs.get("to") or today}.xlsx"',
                          "Cache-Control": "no-store"})
    if p == "/api/export.csv":
        d1, d2 = qs.get("from") or today, min(qs.get("to") or today, today)
        if not (sana_ok(d1) and sana_ok(d2)) or d2 < d1 or (date.fromisoformat(d2) - date.fromisoformat(d1)).days > 92:
            return h.send(400, {"error": "Sanalarni to'g'ri tanlang (ko'pi bilan 93 kun)"})
        return h.send(200, export_csv(d1, d2, tid), "text/csv; charset=utf-8",
                         {"Content-Disposition": f'attachment; filename="davomat_{d1}_{d2}.csv"'})
    m = re.fullmatch(r"/photo/(\d+)", p)
    if m:
        r = get_photo(int(m.group(1)))
        return h.send(200, r[0], r[1], {"Cache-Control": "private, max-age=86400"}) if r else h.send(404, b"", "text/plain")
    m = re.fullmatch(r"/face/([\w-]+)", p)
    if m:
        r = get_face(m.group(1))
        return h.send(200, r[0], r[1], {"Cache-Control": "private, max-age=600"}) if r else h.send(404, b"", "text/plain")
    return TOPILMADI


def post(h, p, body, me):
    if p == "/api/terminals/save":
        if not LOGIN_LOCK.acquire(blocking=False):
            return h.send(409, {"error": "Tekshirilmoqda, kuting…"})
        try:
            return h.send(*save_terminal(body))
        finally:
            LOGIN_LOCK.release()
    if p == "/api/terminals/delete":
        return h.send(*delete_terminal(int(body.get("id") or 0)))
    if p == "/api/terminals/active":
        return h.send(*set_terminal_active(int(body.get("id") or 0), bool(body.get("active"))))
    if p == "/api/terminals/discover":
        return h.send(200, discover_info())
    if p in ("/api/terminals/person", "/api/terminals/person/delete"):
        b = {k: v for k, v in body.items() if not str(k).startswith("_")}   # _ — ichki maydonlar
        b["_by"] = me
        return h.send(*(enroll_person(b) if p.endswith("person") else remove_person(b)))
    if p == "/api/notices/seen":
        db.x("UPDATE notices SET seen=1 WHERE seen=0")
        return h.send(200, {"ok": True})
    if p == "/api/jobs/cancel":
        return h.send(*cancel_job(body))
    if p == "/api/term/door":
        return h.send(*door_control({k: body.get(k) for k in ("terminal_id", "cmd")}, by=me))
    if p == "/api/term/clock":
        return h.send(*term_clock_now(body))
    if p == "/api/terminals/user/add":
        return h.send(*add_term_user_manual(body))
    if p == "/api/events/kind":
        return h.send(*set_event_kind(body, me))
    if p == "/api/calendar/day":
        return h.send(*calendar_save_day(body, me))
    if p == "/api/calendar/settings":
        return h.send(*calendar_save_settings(body))
    if p == "/api/absence":
        return h.send(*set_absence(body, me))
    if p == "/api/events/add":
        return h.send(*add_manual_event(body, me))
    if p == "/api/events/delete":
        return h.send(*delete_manual_event(body, me))
    if p == "/api/staff/save":
        return h.send(*save_staff(body))
    if p == "/api/staff/delete":
        sid = int(body.get("id") or 0)
        db.x("DELETE FROM staff WHERE id=?", (sid,))
        db.x("DELETE FROM links WHERE staff_id=?", (sid,))
        return h.send(200, {"ok": True})
    if p == "/api/staff/link":
        return h.send(*link_user(body))
    if p == "/api/staff/autolink":
        return h.send(*autolink())
    if p in ("/api/oyliklar/save", "/api/oyliklar/test", "/api/oyliklar/sync"):
        try:
            if p.endswith("save"):
                return h.send(*oy_save(body))
            if p.endswith("test"):
                return h.send(*oy_test(body))
            try:
                days = min(62, max(1, int(body.get("days") or 1)))
            except (TypeError, ValueError):
                days = 1
            return h.send(200, {"ok": True, "added": oy_sync(days=days, notify=False), **oy_public()})
        except OyError as e:
            return h.send(400, {"error": str(e)})
    if p == "/api/settings":
        ws = str(body.get("work_start") or "")
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", ws):
            return h.send(400, {"error": "Vaqt HH:MM ko'rinishida bo'lsin"})
        try:
            gap = max(0, min(3600, int(body.get("repeat_gap_seconds", 60))))
        except ValueError:
            return h.send(400, {"error": "Takror oralig'i raqam bo'lsin"})
        try:
            msh = int(body.get("max_shift_hours", CFG.get("max_shift_hours", 20)))
        except (TypeError, ValueError):
            return h.send(400, {"error": "Smena davomiyligi raqam bo'lsin"})
        if not 4 <= msh <= 36:
            return h.send(400, {"error": "Smena davomiyligi 4 dan 36 soatgacha bo'lsin"})
        CFG["work_start"], CFG["repeat_gap_seconds"], CFG["max_shift_hours"] = ws, gap, msh
        save_config(CFG)
        return h.send(200, {"ok": True})
    return TOPILMADI


def hook(h, p):
    """Terminal (HTTP push) va ofis kompyuteri so'rovlari — manzildagi maxfiy kalit bilan."""
    m = re.fullmatch(r"/hook/(\d+)/([0-9a-f]{32})/(forward|status|users|jobs|jobresult|log)", p)
    if m:
        try:
            n = int(h.headers.get("Content-Length") or 0)
            b = json.loads(h.rfile.read(n).decode("utf-8") or "{}") if 0 <= n <= 1024 * 1024 else {}
        except Exception:
            return h.send(400, {"error": "Noto'g'ri so'rov"})
        tid, tok, what = int(m.group(1)), m.group(2), m.group(3)
        fn = {"forward": lambda: set_forward(tid, tok, b),
              "status": lambda: push_status(tid, tok, office=b.get("office") is True, b=b),
              "users": lambda: receive_users(tid, tok, b), "jobs": lambda: jobs_for_office(tid, tok, b),
              "jobresult": lambda: job_result(tid, tok, b),
              "log": lambda: receive_log(tid, tok, b)}[what]
        return h.send(*fn())
    m = re.fullmatch(r"/hook/(\d+)/([0-9a-f]{32})", p)
    if m:
        try:
            n = int(h.headers.get("Content-Length") or 0)
            body = h.rfile.read(n) if 0 <= n <= 8 * 1024 * 1024 else b""
            code = handle_push(int(m.group(1)), m.group(2), h.headers.get("Content-Type") or "", body,
                               replay=h.headers.get("X-Davomat-Replay") == "1")
        except Exception as e:
            print(f"[push] xato: {e}", flush=True)
            code = 200   # terminal qayta-qayta yubormasligi uchun
        return h.send(code, b"" if code != 200 else b"OK", "text/plain")
    return TOPILMADI
