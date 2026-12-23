"""Xodimlar ro'yxati va terminal ID larini bog'lash."""
import json

from davomat.hodisalar import term_groups, terminals
from davomat.shaxs import dept_of, make_ctx
from umumiy.asos import db, fmt_time, now_local, TSTATE


def terminals_info():
    out = []
    for t in terminals():
        st = TSTATE.get(t["id"], {})
        agg = db.q("SELECT COUNT(*) n, MAX(time) last FROM events WHERE terminal_id=? AND added_by IS NULL",
                   (t["id"],))[0]
        users = db.q("SELECT COUNT(*) n FROM term_users WHERE terminal_id=?", (t["id"],))[0]["n"]
        out.append({**t, "connected": st.get("connected", False), "error": st.get("error"),
                    "need_login": st.get("need_login", False), "last_poll": st.get("last_poll"),
                    "model": (st.get("device") or {}).get("model", ""), "events_total": agg["n"],
                    "last_event": agg["last"], "users_total": users, "push": bool(st.get("push")),
                    "office": bool(st.get("office"))})
    return out


def staff_info():
    ctx = make_ctx()
    tn = ctx["tnames"]
    staff = []
    for s in db.q("SELECT id, name, code, dept FROM staff ORDER BY lower(name)"):
        s["links"] = [{"terminal_id": t, "terminal": tn.get(t, "?"), "emp": e, "tname": ctx["tusers"].get((t, e), "")}
                      for (t, e), sid in sorted(ctx["links"].items()) if sid == s["id"] and t in tn]
        s["tdept"] = dept_of(s["id"], ctx)
        staff.append(s)
    tusers = []
    for (t, e), name in sorted(ctx["tusers"].items(), key=lambda x: (x[0][0], x[0][1].zfill(12))):
        if t not in tn:
            continue
        sid = ctx["links"].get((t, e))
        tusers.append({"terminal_id": t, "terminal": tn[t], "emp": e, "name": name,
                       "staff_id": sid if sid in ctx["staff"] else None, "dept": ctx["tdept"].get((t, e), "")})
    act = {t["id"]: bool(t["active"]) for t in terminals()}
    pend = []   # terminalga hali yetib bormagan (navbatdagi) qo'shish/o'chirishlar
    for j in db.q("SELECT kind, terminal_id, payload FROM jobs WHERE status='pending' AND kind IN ('enroll','delete')"):
        p = json.loads(j["payload"] or "{}")
        pend.append({"kind": j["kind"], "terminal_id": j["terminal_id"], "terminal": tn.get(j["terminal_id"], "?"),
                     "emp": str(p.get("emp") or ""), "name": p.get("name") or "", "edit": bool(p.get("edit"))})
    return {"staff": staff, "term_users": tusers, "pending": pend,
            "terminals": [{"id": k, "name": v, "active": act.get(k, True), "groups": term_groups(k)}
                          for k, v in sorted(tn.items())]}


def save_staff(b):
    sid = b.get("id")
    name = str(b.get("name") or "").strip()
    code = str(b.get("code") or "").strip()[:30]
    dept = str(b.get("dept") or "").strip()[:60]
    if not 1 <= len(name) <= 80:
        return 400, {"error": "Xodim ismini kiriting"}
    if sid:
        db.x("UPDATE staff SET name=?, code=?, dept=? WHERE id=?", (name, code, dept, sid))
    else:
        sid = db.x("INSERT INTO staff(name, code, dept, created) VALUES(?,?,?,?)",
                   (name, code, dept, fmt_time(now_local())))
    if isinstance(b.get("links"), list):
        db.x("DELETE FROM links WHERE staff_id=?", (sid,))
        for l in b["links"]:
            try:
                t, e = int(l["terminal_id"]), str(l["emp"])
            except Exception:
                continue
            _bogla(t, e, sid)
    return 200, {"ok": True, "id": sid}


def _bogla(t, e, sid):
    """Terminal ID ni xodimga bog'laydi; shu ID ga qo'yilgan kelmaslik belgilari ham xodimga o'tadi
    (xodimning o'sha kuni o'z belgisi bo'lsa — o'zgarmaydi)."""
    db.x("INSERT OR REPLACE INTO links(terminal_id, emp, staff_id) VALUES(?,?,?)", (t, e, sid))
    db.x("UPDATE OR IGNORE absences SET pkey=? WHERE pkey=?", (f"s{sid}", f"t{t}-{e}"))


def link_user(b):
    try:
        t, e = int(b["terminal_id"]), str(b["emp"])
    except Exception:
        return 400, {"error": "Noto'g'ri so'rov"}
    sid = b.get("staff_id")
    if sid == "new":
        name = (db.q("SELECT name FROM term_users WHERE terminal_id=? AND emp=?", (t, e)) or [{"name": ""}])[0]["name"]
        sid = db.x("INSERT INTO staff(name, code, dept, created) VALUES(?,?,?,?)",
                   (name or f"Xodim {e}", "", "", fmt_time(now_local())))
    if sid in (None, "", 0):
        db.x("DELETE FROM links WHERE terminal_id=? AND emp=?", (t, e))
    else:
        _bogla(t, e, int(sid))
    return 200, {"ok": True}


def autolink():
    """Bog'lanmagan terminal foydalanuvchilarini ism bo'yicha mavjud xodimga ulaydi, bo'lmasa yangi xodim yaratadi."""
    ctx = make_ctx()
    by_name = {s["name"].strip().lower(): sid for sid, s in ctx["staff"].items()}
    n_link = n_new = 0
    for (t, e), name in sorted(ctx["tusers"].items()):
        if t not in ctx["tnames"] or ctx["links"].get((t, e)) in ctx["staff"]:
            continue
        key = (name or "").strip().lower()
        if key and key in by_name:
            sid = by_name[key]
            n_link += 1
        else:
            sid = db.x("INSERT INTO staff(name, code, dept, created) VALUES(?,?,?,?)",
                       (name or f"Xodim {e}", "", "", fmt_time(now_local())))
            if key:
                by_name[key] = sid
            n_new += 1
        _bogla(t, e, sid)
    return 200, {"ok": True, "linked": n_link, "created": n_new}
