"""Terminallar, terminal foydalanuvchilari va o'tishlarni bazaga yozish."""
import hashlib
import uuid

from umumiy.asos import db


def terminals(with_password=False):
    cols = "id, name, host, port, username, created, active" + (", password" if with_password else "")
    return db.q(f"SELECT {cols} FROM terminals ORDER BY id")


def term_names():
    return {t["id"]: t["name"] for t in db.q("SELECT id, name FROM terminals")}


def upsert_term_user(tid, emp, name, dept_id=None):
    db.x("INSERT INTO term_users(terminal_id, emp, name) VALUES(?,?,?) ON CONFLICT(terminal_id, emp) DO UPDATE "
         "SET name=CASE WHEN excluded.name!='' THEN excluded.name ELSE term_users.name END", (tid, emp, name or ""))
    if dept_id is not None:
        db.x("UPDATE term_users SET dept_id=? WHERE terminal_id=? AND emp=?", (int(dept_id or 0), tid, emp))


def store_term_groups(tid, groups):
    """Terminal departamentlari ro'yxatini bazada yangilash: [[id, nom], ...]"""
    clean = []
    for g in groups or []:
        try:
            gid, name = int(g[0]), str(g[1] or "").strip()[:32]
        except (IndexError, TypeError, ValueError):
            continue
        if gid > 0 and name:
            clean.append((tid, gid, name))
    if not clean:
        return
    with db.lock:
        db.conn.execute("DELETE FROM term_groups WHERE terminal_id=?", (tid,))
        db.conn.executemany("INSERT OR REPLACE INTO term_groups(terminal_id, group_id, name) VALUES(?,?,?)", clean)
        db.conn.commit()


def term_groups(tid):
    return [[r["group_id"], r["name"]] for r in
            db.q("SELECT group_id, name FROM term_groups WHERE terminal_id=? ORDER BY group_id", (tid,))]


def fetch_term_groups(dev):
    """Terminaldagi departamentlar (Hikvision: LocalAttendance group). Topilmasa — None."""
    out, pos, sid = [], 0, uuid.uuid4().hex[:16]
    for _ in range(20):
        st, j = dev.post_json("/ISAPI/AccessControl/LocalAttendance/groupSearch?format=json",
                              {"GroupSearchCond": {"searchID": sid, "searchResultPosition": pos, "maxResults": 15,
                                                   "searchType": "all"}}, fatal=False)
        if st != 200 or not isinstance(j, dict):
            return out or None
        r = j.get("GroupSearchResult") or {}
        lst = r.get("GroupInfo") or []
        out += [[g.get("groupId"), g.get("groupName", "")] for g in lst if g.get("groupId")]
        pos += len(lst)
        if not lst or pos >= int(r.get("totalMatches") or 0):
            break
    return out


def add_event(tid, ev):
    emp = str(ev.get("employeeNoString") or ev.get("employeeNo") or "").strip()
    t = ev.get("time")
    if not emp or not t:
        return None
    serial = ev.get("serialNo")
    if serial is None:
        serial = int(hashlib.md5(f"{t}|{emp}".encode()).hexdigest()[:12], 16)
    if db.q("SELECT 1 FROM events WHERE terminal_id=? AND serial=?", (tid, serial)):
        return None
    name = (ev.get("name") or "").strip()
    upsert_term_user(tid, emp, name)
    return db.x("INSERT OR IGNORE INTO events(terminal_id, serial, time, date, emp, name, att_status, verify, "
                "picture_url) VALUES(?,?,?,?,?,?,?,?,?)",
                (tid, serial, t, t[:10], emp, name, ev.get("attendanceStatus") or "",
                 ev.get("currentVerifyMode") or "", ev.get("pictureURL") or ""))
