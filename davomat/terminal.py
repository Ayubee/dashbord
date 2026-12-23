"""Terminal kuzatuvchisi, rasmlar, davomat xabarnomalari, bulut bilan sinxron, Face ID yozish."""
import base64
import email.utils
import hashlib
import hmac
import html
import http.client
import json
import os
import queue
import random
import re
import select
import socket
import threading
import time
import uuid
from datetime import datetime, timedelta
from urllib.parse import urlsplit

from davomat.hodisalar import (
    add_event, fetch_term_groups, store_term_groups, term_groups, term_names, terminals, upsert_term_user,
)
from davomat.qurilma import AuthError, Device
from davomat.shaxs import event_kinds, key_pairs, make_ctx, person_of
from umumiy.asos import (
    CFG, CLOUD, db, DEMO, FACES, fmt_time, now_local, parse_time, PHOTOS, POLLERS, save_config, TERM_LOCK, TSTATE,
)
from umumiy.kirish import HOST_RE
from umumiy.telegram import CHAT_RE, tg_call, tg_cfg, TG_Q, tg_send, TG_STATE, TOKEN_RE


# ----------------------------------------------------------------- terminal jurnali (tanilmagan yuz, nosozliklar)
FACE_FAIL = 76          # major 5: yuz tanilmadi (bazada yo'q yoki tanib bo'lmadi)
DOOR_CMDS = {"open": (1, "Eshik ochildi"), "close": (2, "Eshik yopildi (oddiy holat)"),
             "alwaysOpen": (3, "Eshik doim ochiq qilindi"), "alwaysClose": (4, "Eshik doim yopiq qilindi")}
LOG_KINDS = {   # (major, minor) -> (tur, matn). major 0 — dashboarddan berilgan eshik buyrug'i
    (5, FACE_FAIL): ("unknown", "Tanilmagan yuz"),
    (1, 1028): ("tamper", "Korpus ochildi (buzib ochishdan himoya)"),
    (1, 1029): ("tamper_ok", "Korpus himoyasi tiklandi"),
    (2, 39): ("net_off", "Tarmoq (Wi-Fi) uzildi"),
    (2, 1031): ("net_on", "Tarmoq tiklandi"),
    (2, 1024): ("power_on", "Terminal yoqildi (tok kelgan yoki qayta ishga tushgan)"),
    (2, 1025): ("power_off", "Terminal o'chdi"),
    (2, 1026): ("restart", "Terminal o'zini qayta ishga tushirdi"),
    **{(0, n): ("door", t) for n, t in DOOR_CMDS.values()},
}


def _int(v, default=None):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def log_kind(major, minor):
    k = LOG_KINDS.get((major, minor))
    if k:
        return k
    return "other", f"{ {1: 'Signal', 2: 'Nosozlik'}.get(major, 'Hodisa') } (kod {minor})"


def add_log(tid, ev, note=None):
    major, minor, t = _int(ev.get("major")), _int(ev.get("minor")), ev.get("time")
    if major is None or minor is None or not t:
        return None
    serial = _int(ev.get("serialNo"))
    if serial is None:
        serial = int(hashlib.md5(f"{t}|{major}|{minor}".encode()).hexdigest()[:12], 16)
    if db.q("SELECT 1 FROM term_log WHERE terminal_id=? AND major=? AND serial=?", (tid, major, serial)):
        return None
    return db.x("INSERT OR IGNORE INTO term_log(terminal_id, serial, time, date, major, minor, picture_url, note) "
                "VALUES(?,?,?,?,?,?,?,?)", (tid, serial, t, t[:10], major, minor, ev.get("pictureURL") or "",
                                            (note or "")[:64]))


def _log_photo_path(r):
    return os.path.join(PHOTOS, f"log{r['terminal_id']}_{r['major']}_{r['serial']}.jpg")


def get_log_photo(lid):
    r = db.q("SELECT terminal_id, serial, major, picture_url FROM term_log WHERE id=?", (lid,))
    if not r:
        return None
    r = r[0]
    fp = _log_photo_path(r)
    if os.path.exists(fp):
        with open(fp, "rb") as f:
            return f.read()
    if not r["picture_url"]:
        return None
    data = _download(device_of(r["terminal_id"]), r["picture_url"])
    if data and data[:2] == b"\xff\xd8":
        with open(fp, "wb") as f:
            f.write(data)
        return data
    return None


def _internet_time():
    """Ishonchli manba vaqti (HTTPS javobidagi Date sarlavhasi). Ulanib bo'lmasa — None."""
    host = urlsplit(CFG.get("cloud_url") or "").hostname or "www.google.com"
    try:
        conn = http.client.HTTPSConnection(host, timeout=8)
        try:
            t0 = time.time()
            conn.request("HEAD", "/")
            r = conn.getresponse()
            r.read()
            d = r.getheader("Date")
        finally:
            conn.close()
        return email.utils.parsedate_to_datetime(d).timestamp() + (time.time() - t0) / 2 if d else None
    except Exception:
        return None


CLOCK_LOCK = threading.Lock()


def sync_clock(tid, dev, state, force=False):
    """Terminal soatini tekshiradi va (farq >= 3 s yoki force) kompyuter soatiga to'g'rilaydi.
    Kompyuter soati internet vaqtidan 3 soniyadan ko'p farq qilsa — terminalni o'zgartirmaydi."""
    with CLOCK_LOCK:
        st, _, data = dev.request("GET", "/ISAPI/System/time", fatal=False)
        if st != 200:
            raise RuntimeError(f"soat o'qilmadi (HTTP {st})")
        x = data.decode("utf-8", "replace")
        g = lambda tag: (re.search(f"<{tag}>([^<]*)</{tag}>", x) or [None, ""])[1].strip()
        now = now_local()
        drift = round((parse_time(g("localTime")) - now).total_seconds())
        clock = {**(state.get("clock") or {}), "checked": fmt_time(now), "drift": drift, "mode": g("timeMode"),
                 "error": None}
        if force or abs(drift) >= 3:
            ref = _internet_time()
            pc_off = round(time.time() - ref) if ref else None
            if pc_off is not None and abs(pc_off) > 3:
                clock["error"] = (f"Kompyuter soati internet vaqtidan {abs(pc_off)} soniya "
                                  f"{'oldinda' if pc_off > 0 else 'orqada'} — terminal soati o'zgartirilmadi. "
                                  "Avval kompyuter soatini to'g'rilang (Windows: Sana va vaqt → Hozir sinxronlash).")
            else:
                tz = g("timeZone")
                for lt in (fmt_time(now_local()), now_local().strftime("%Y-%m-%dT%H:%M:%S")):
                    body = ('<?xml version="1.0" encoding="UTF-8"?><Time version="2.0" '
                            'xmlns="http://www.isapi.org/ver20/XMLSchema"><timeMode>manual</timeMode>'
                            f"<localTime>{lt}</localTime>" + (f"<timeZone>{html.escape(tz)}</timeZone>" if tz else "")
                            + "</Time>")
                    st, _, _ = dev.request("PUT", "/ISAPI/System/time", body.encode(), ctype="application/xml",
                                           fatal=False)
                    if st == 200:
                        break
                if st == 200:
                    clock.update(synced=fmt_time(now_local()), drift_before=drift, drift=0,
                                 ref="internet" if ref else "kompyuter")
                else:
                    clock["error"] = f"Terminal soatni qabul qilmadi (HTTP {st})"
        state["clock"] = clock
        return clock


def term_clock_now(b):
    tid = _int(b.get("terminal_id"), 0)
    t = db.q("SELECT * FROM terminals WHERE id=?", (tid,))
    if not t:
        return 404, {"error": "Terminal topilmadi"}
    if CLOUD and not DEMO:
        return queue_job("clock", tid, {"terminal_id": tid})
    if DEMO:
        return 200, {"ok": True, "clock": {"drift": 0, "synced": fmt_time(now_local())}}
    dev = device_of(tid)
    if not dev:
        return 502, {"error": f"{t[0]['name']} terminaliga hozir ulanib bo'lmayapti"}
    try:
        c = sync_clock(tid, dev, TSTATE.setdefault(tid, {}), force=True)
    except Exception as e:
        return 502, {"error": f"Terminalga ulanib bo'lmadi: {e}"}
    if c.get("error"):
        return 400, {"error": c["error"]}
    return 200, {"ok": True, "clock": c}


def door_control(b, by=""):
    """Eshikni masofadan boshqarish: open (bir martaga ochadi), close, alwaysOpen, alwaysClose."""
    tid, cmd = _int(b.get("terminal_id"), 0), str(b.get("cmd") or "")
    by = str(b.get("by") or by or "")[:32]
    if cmd not in DOOR_CMDS:
        return 400, {"error": "Noto'g'ri buyruq"}
    t = db.q("SELECT * FROM terminals WHERE id=?", (tid,))
    if not t:
        return 404, {"error": "Terminal topilmadi"}
    if not t[0]["active"]:
        return 409, {"error": f"{t[0]['name']} terminali o'chirib qo'yilgan"}
    if CLOUD and not DEMO:
        return queue_job("door", tid, {"terminal_id": tid, "cmd": cmd, "by": by})
    if not DEMO:
        dev = device_of(tid)
        if not dev:
            return 502, {"error": f"{t[0]['name']} terminaliga hozir ulanib bo'lmayapti"}
        body = ('<?xml version="1.0" encoding="UTF-8"?><RemoteControlDoor version="2.0" '
                f'xmlns="http://www.isapi.org/ver20/XMLSchema"><cmd>{cmd}</cmd></RemoteControlDoor>')
        try:
            st, _, data = dev.request("PUT", "/ISAPI/AccessControl/RemoteControl/door/1", body.encode(),
                                      ctype="application/xml", fatal=False)
        except Exception as e:
            return 502, {"error": f"Terminalga ulanib bo'lmadi: {e}"}
        if st != 200:
            x = data.decode("utf-8", "replace")
            why = (re.search(r"<subStatusCode>([^<]*)<", x) or re.search(r"<statusString>([^<]*)<", x) or [0, f"HTTP {st}"])[1]
            return 400, {"error": f"Terminal buyruqni bajarmadi: {why}"}
        p = POLLERS.get(tid)
        if p:
            p.health_at = 0    # eshik holati tezroq yangilansin
    n = now_local()
    add_log(tid, {"major": 0, "minor": DOOR_CMDS[cmd][0], "time": fmt_time(n), "serialNo": int(n.timestamp() * 1000)},
            note=by)
    return 200, {"ok": True}


def term_overview(tid, days=30):
    t = db.q("SELECT id, name, host, active FROM terminals WHERE id=?", (tid,))
    if not t:
        return 404, {"error": "Terminal topilmadi"}
    st = TSTATE.get(tid, {})
    since = (now_local() - timedelta(days=days - 1)).strftime("%Y-%m-%d")   # days=1 — faqat bugun
    rows = db.q("SELECT id, terminal_id, serial, time, major, minor, picture_url, note FROM term_log "
                "WHERE terminal_id=? AND date>=? ORDER BY time DESC, id DESC LIMIT 600", (tid, since))
    counts, log = {}, []
    for r in rows:
        kind, label = log_kind(r["major"], r["minor"])
        counts[kind] = counts.get(kind, 0) + 1
        log.append({"id": r["id"], "time": r["time"], "kind": kind, "label": label, "by": r["note"] or "",
                    "photo": bool(r["picture_url"]) or os.path.exists(_log_photo_path(r))})
    passed = db.q("SELECT COUNT(*) n FROM events WHERE terminal_id=? AND date>=? AND added_by IS NULL",
                  (tid, since))[0]["n"]
    return 200, {"terminal": t[0], "days": days, "connected": st.get("connected", False), "office": bool(st.get("office")),
                 "last_poll": st.get("last_poll"), "error": st.get("error"), "health": st.get("health"),
                 "clock": st.get("clock"), "counts": counts, "passed": passed, "log": log, "cloud": CLOUD,
                 "now": fmt_time(now_local())}


def receive_log(tid, token, b):
    """Bulut: ofisdagi nusxadan terminal jurnali (tanilmagan yuzlar rasmi bilan, nosozliklar, eshik buyruqlari)."""
    rows = db.q("SELECT * FROM terminals WHERE id=?", (tid,))
    if not rows or not hmac.compare_digest(push_token(rows[0]), token):
        return 404, {"error": "topilmadi"}
    n = 0
    for it in (b.get("rows") or [])[:20]:
        t = str(it.get("time") or "")
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}([+-]\d{2}:\d{2})?", t):
            continue
        ev = {"major": it.get("major"), "minor": it.get("minor"), "time": t, "serialNo": it.get("serial")}
        lid = add_log(tid, ev, note=str(it.get("note") or ""))
        if not lid:
            continue
        n += 1
        if it.get("photo"):
            try:
                img = base64.b64decode(str(it["photo"]), validate=True)
            except Exception:
                img = b""
            if img[:2] == b"\xff\xd8" and len(img) < 400 * 1024:
                r = db.q("SELECT terminal_id, major, serial FROM term_log WHERE id=?", (lid,))[0]
                with open(_log_photo_path(r), "wb") as f:
                    f.write(img)
    return 200, {"ok": True, "added": n}


def _last_log(tid):
    r = db.q("SELECT time, major, serial FROM term_log WHERE terminal_id=? ORDER BY time DESC, major DESC, "
             "serial DESC LIMIT 1", (tid,))
    return [r[0]["time"], r[0]["major"], r[0]["serial"]] if r else None


# ----------------------------------------------------------------- terminal kuzatuvchisi
class Poller(threading.Thread):
    daemon = True

    def __init__(self, t):
        super().__init__()
        self.tid = t["id"]
        self.device = Device(t["host"], t["port"], t["username"], t["password"])
        self.device.ok = True   # bazadagi parol terminal qo'shilganda tekshirilgan
        self.combos = [(5, 0)]
        self.users_at = 0
        self.stopped = False
        self.primed = False   # birinchi so'rov — eski o'tishlarni yuklash (Telegram'ga yuborilmaydi)
        self.fails = 0
        self.auth_fails = 0
        self.searched_at = 0
        self.health_at = self.syslog_at = self.clock_at = 0
        self.syslog_primed = False
        self.state = TSTATE.setdefault(self.tid, {})
        self.state.update(connected=False, error=None, need_login=False, last_poll=None)

    def search(self, start, end, combos=None):
        out = []
        for major, minor in combos or self.combos:
            pos = 0
            sid = uuid.uuid4().hex[:16]
            while True:
                body = {"AcsEventCond": {"searchID": sid, "searchResultPosition": pos, "maxResults": 30,
                                         "major": major, "minor": minor,
                                         "startTime": fmt_time(start), "endTime": fmt_time(end)}}
                st, j = self.device.post_json("/ISAPI/AccessControl/AcsEvent?format=json", body)
                if st != 200:
                    if not combos and self.combos == [(5, 0)]:
                        # ba'zi proshivkalar minor=0 ni qabul qilmaydi
                        self.combos = [(5, 75), (5, 1), (5, 38), (5, FACE_FAIL)]
                        return self.search(start, end)
                    raise RuntimeError(f"AcsEvent HTTP {st}")
                a = j.get("AcsEvent", {})
                info = a.get("InfoList") or []
                out += info
                pos += len(info)
                if a.get("responseStatusStrg") != "MORE" or not info:
                    break
        return out

    def sync_users(self):
        pos = 0
        sid = uuid.uuid4().hex[:16]
        seen = []
        while True:
            st, j = self.device.post_json("/ISAPI/AccessControl/UserInfo/Search?format=json",
                                          {"UserInfoSearchCond": {"searchID": sid, "searchResultPosition": pos,
                                                                  "maxResults": 30}})
            if st != 200:
                return
            s = j.get("UserInfoSearch", {})
            lst = s.get("UserInfo") or []
            for u in lst:
                emp = str(u.get("employeeNo", "")).strip()
                if emp:
                    gid = int(u.get("groupId") or 0)
                    upsert_term_user(self.tid, emp, u.get("name", ""), gid)
                    seen.append([emp, u.get("name", ""), gid])
            pos += len(lst)
            if s.get("responseStatusStrg") != "MORE" or not lst:
                break
        self.users_at = time.time()
        try:
            store_term_groups(self.tid, fetch_term_groups(self.device))
        except Exception:
            pass
        if seen and CFG.get("cloud_url") and not CLOUD:
            threading.Thread(target=send_users_to_cloud, args=(self.tid, seen, term_groups(self.tid)),
                             daemon=True).start()

    def poll_once(self):
        if not self.state.get("device"):
            self.state["device"] = self.device.info()
            remember_identity(self.tid, self.state["device"])
        # bulut ishlatilsa — terminalga yangi qo'shilgan odamlar serverda tezroq ko'rinsin
        if time.time() - self.users_at > (90 if CFG.get("cloud_url") else 600):
            self.sync_users()
        last = db.q("SELECT MAX(time) t FROM events WHERE terminal_id=? AND added_by IS NULL", (self.tid,))[0]["t"]
        now = now_local()
        start = parse_time(last) if last else \
            (now - timedelta(days=CFG.get("backfill_days", 31))).replace(hour=0, minute=0, second=0)
        evs = self.search(start, now + timedelta(days=1))
        evs.sort(key=lambda e: (e.get("time", ""), e.get("serialNo") or 0))
        new_ids = [i for i in (add_event(self.tid, e) for e in evs if not self.stopped) if i]
        # yuzi tanilmagan urinishlar (ID siz) — alohida jurnalga, rasmi bilan
        new_logs = [i for i in (add_log(self.tid, e) for e in evs if _int(e.get("minor")) == FACE_FAIL) if i]
        if len(new_ids) <= 5:
            for i in new_ids:
                try:
                    get_photo(i)
                except Exception:
                    pass
        for i in new_logs[-5:]:
            try:
                get_log_photo(i)
            except Exception:
                pass
        if self.primed:
            tg_notify(new_ids)
            tg_notify_log(new_logs)
        self.primed = True
        self.extras()

    def extras(self):
        """Terminal holati, nosozliklar jurnali va soat — har biri o'z oralig'ida; xatosi o'tishlarga xalal bermaydi."""
        now = time.time()
        for attr, gap, fn in (("health_at", 60, self.health_once), ("syslog_at", 300, self.syslog_once),
                              ("clock_at", 1800, self.clock_once)):
            if self.stopped or now - getattr(self, attr) < gap:
                continue
            setattr(self, attr, now)
            try:
                fn()
            except Exception as e:
                print(f"[terminal {self.tid}] {fn.__name__}: {e}", flush=True)

    def health_once(self):
        d = self.device

        def get(path):
            st, _, data = d.request("GET", path, fatal=False)
            if st != 200:
                return {}
            try:
                return json.loads(data.decode("utf-8", "replace") or "{}")
            except ValueError:
                return {}
        ws = get("/ISAPI/AccessControl/AcsWorkStatus?format=json").get("AcsWorkStatus") or {}
        cnt = get("/ISAPI/AccessControl/UserInfo/Count?format=json").get("UserInfoCount") or {}
        first = lambda v: v[0] if isinstance(v, list) and v else v
        nets = {str(n.get("netType")): n.get("netStatus") for n in ws.get("InterfaceStatusList") or []}
        self.state["health"] = {
            "at": fmt_time(now_local()), "ip": d.host, "wifi": ws.get("wifiStatus"), "lan": nets.get("1"),
            "door_lock": first(ws.get("doorLockStatus")), "door": first(ws.get("doorStatus")),
            "magnetic": first(ws.get("magneticStatus")), "tamper": ws.get("hostAntiDismantleStatus"),
            "users": cnt.get("userNumber"), "faces": cnt.get("bindFaceUserNumber"),
            "fingers": cnt.get("bindFingerprintUserNumber"), "cards": cnt.get("bindCardUserNumber"),
            **{k: (self.state.get("device") or {}).get(k) for k in ("model", "firmware", "serial")}}

    def syslog_once(self):
        """Signal (korpus ochilishi) va nosozliklar (tarmoq uzilishi, qayta yoqilish) — terminal jurnalidan."""
        now = now_local()
        ids = []
        for major, minor in ((1, 0), (2, 0), (5, FACE_FAIL)):   # tanilmagan yuz: o'tgan kunlar ham to'ldiriladi
            last = db.q("SELECT MAX(time) t FROM term_log WHERE terminal_id=? AND major=?", (self.tid, major))[0]["t"]
            start = parse_time(last) if last else (now - timedelta(days=CFG.get("backfill_days", 31))).replace(
                hour=0, minute=0, second=0)
            evs = self.search(start, now + timedelta(days=1), combos=[(major, minor)])
            evs.sort(key=lambda e: (e.get("time", ""), e.get("serialNo") or 0))
            ids += [i for i in (add_log(self.tid, e) for e in evs
                                if major != 5 or _int(e.get("minor")) == FACE_FAIL) if i]
        if self.syslog_primed:
            tg_notify_log(ids)
        self.syslog_primed = True

    def clock_once(self, force=False):
        """Terminal soatini kompyuter soati bilan solishtiradi; 3 soniyadan ko'p farq bo'lsa to'g'rilaydi."""
        return sync_clock(self.tid, self.device, self.state, force)

    def moved(self):
        """Terminal javob bermasa — IP o'zgargan bo'lishi mumkin: tarmoqdan MAC/seriya bo'yicha qidiramiz."""
        if time.time() - self.searched_at < 60:
            return False
        self.searched_at = time.time()
        new = relocate_terminal(self.tid)
        if not new:
            return False
        d = self.device
        self.device = Device(new[0], new[1], d.user, d.password)
        self.device.ok = d.ok
        self.state["device"] = None
        self.fails = 0
        return True

    def run(self):
        while not self.stopped:
            try:
                self.poll_once()
                self.fails = self.auth_fails = 0
                self.state.update(connected=True, error=None, need_login=False, last_poll=fmt_time(now_local()))
            except AuthError as e:
                # IP boshqa qurilmaga o'tib qolgan bo'lishi mumkin — avval terminalimizni qidirib ko'ramiz
                if self.moved():
                    continue
                # 401 ba'zan bir martalik bo'ladi (Wi-Fi uzilib-ulanganda, qayta yoqilganda) — butunlay to'xtamaymiz,
                # lekin akkaunt bloklanmasligi uchun tobora uzoqroq kutib qayta urinamiz: 1, 5, keyin har 15 daqiqa.
                self.auth_fails += 1
                wait = (60, 300, 900)[min(self.auth_fails, 3) - 1]
                self.state.update(connected=False, need_login=True,
                                  error=f"{e}. {wait // 60} daqiqadan keyin qayta uriniladi. Parol o'zgargan bo'lsa — "
                                        "Sozlamalar → Terminallar bo'limida login/parolni yangilang.")
                print(f"[terminal {self.tid}] 401 — {wait} s dan keyin qayta urinish ({self.auth_fails})", flush=True)
                for _ in range(wait):
                    if self.stopped:
                        return
                    time.sleep(1)
                self.device.disabled = False
                continue
            except Exception as e:
                self.fails += 1
                if self.fails >= 3 and self.moved():
                    continue
                self.state.update(connected=False, error=f"Terminalga ulanib bo'lmadi: {e}")
                time.sleep(5)
            time.sleep(CFG.get("poll_seconds", 2))


def start_poller(t):
    stop_poller(t["id"])
    if not t.get("active", 1):
        return
    if CLOUD and not DEMO:
        # Bulutdan ofis tarmog'idagi terminalga ulanib bo'lmaydi — terminal o'zi hodisa yuboradi (/hook/...)
        TSTATE[t["id"]] = {"connected": False, "need_login": False, "last_poll": None, "device": None, "push": True,
                           "error": "Terminaldan hali signal kelmadi (terminal internetga ulanganini tekshiring)"}
        return
    if DEMO:
        TSTATE[t["id"]] = {"connected": True, "error": None, "need_login": False,
                           "last_poll": fmt_time(now_local()), "device": {"model": "DS-K1T343MFWX (demo)"}}
        return
    if not t.get("password"):
        TSTATE[t["id"]] = {"connected": False, "need_login": True, "last_poll": None, "device": None,
                           "error": "Parol kiritilmagan. Sozlamalar → Terminallar bo'limida kiriting."}
        return
    p = Poller(t)
    POLLERS[t["id"]] = p
    p.start()


def stop_poller(tid):
    p = POLLERS.pop(tid, None)
    if p:
        p.stopped = True
    TSTATE.pop(tid, None)


def device_of(tid):
    p = POLLERS.get(tid)
    # ulanmagan terminaldan rasm so'rab sahifani kuttirmaymiz
    return p.device if p and TSTATE.get(tid, {}).get("connected") else None


# ----------------------------------------------------------------- rasmlar
def demo_avatar(seed, label):
    hue = int(hashlib.md5(seed.encode()).hexdigest()[:2], 16) * 360 // 256
    initials = "".join(w[0] for w in (label or "?").split()[:2]).upper() or "?"
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 300 400">
<rect width="300" height="400" fill="hsl({hue},45%,38%)"/>
<circle cx="150" cy="150" r="70" fill="hsl({hue},40%,70%)"/>
<rect x="60" y="240" width="180" height="200" rx="90" fill="hsl({hue},40%,70%)"/>
<text x="150" y="172" font-family="Arial" font-size="60" font-weight="700" text-anchor="middle" fill="hsl({hue},45%,25%)">{initials}</text>
</svg>""".encode()


def _download(dev, url_or_path):
    if not dev:
        return None
    u = urlsplit(url_or_path)
    path = (u.path or "/") + ("?" + u.query if u.query else "")
    try:
        st, ct, data = dev.request("GET", path, fatal=False)
    except Exception:
        return None
    if st == 200 and (data[:2] == b"\xff\xd8" or "image" in ct):
        return data
    return None


def get_photo(event_id):
    r = db.q("SELECT terminal_id, serial, emp, name, picture_url FROM events WHERE id=?", (event_id,))
    if not r:
        return None
    r = r[0]
    if DEMO:
        p = person_of(r["terminal_id"], r["emp"], make_ctx(), r["name"])
        return demo_avatar(p["key"], p["name"]), "image/svg+xml"
    fp = os.path.join(PHOTOS, f"{r['terminal_id']}_{r['serial']}.jpg")
    if os.path.exists(fp):
        with open(fp, "rb") as f:
            return f.read(), "image/jpeg"
    if not r["picture_url"]:
        return None
    data = _download(device_of(r["terminal_id"]), r["picture_url"])
    if data:
        with open(fp, "wb") as f:
            f.write(data)
        return data, "image/jpeg"
    return None


def _face_of(tid, emp):
    safe = re.sub(r"[^\w-]", "_", emp)
    fp = os.path.join(FACES, f"{tid}_{safe}.jpg")
    if os.path.exists(fp):
        with open(fp, "rb") as f:
            return f.read()
    miss = fp + ".none"
    if os.path.exists(miss) and time.time() - os.path.getmtime(miss) < 3600:
        return None
    dev = device_of(tid)
    if not dev:
        return None
    data = None
    try:
        st, j = dev.post_json("/ISAPI/Intelligent/FDLib/FDSearch?format=json",
                              {"searchResultPosition": 0, "maxResults": 1, "faceLibType": "blackFD",
                               "FDID": "1", "FPID": emp}, fatal=False)
        url = ((j.get("MatchList") or [{}])[0]).get("faceURL") if st == 200 else None
        data = _download(dev, url) if url else None
    except Exception:
        data = None
    if data:
        with open(fp, "wb") as f:
            f.write(data)
        return data
    open(miss, "w").close()
    return None


def get_face(key):
    ctx = make_ctx()
    pairs = key_pairs(key, ctx)
    if DEMO:
        name = ctx["staff"][int(key[1:])]["name"] if key.startswith("s") and int(key[1:]) in ctx["staff"] else \
            (ctx["tusers"].get(pairs[0]) if pairs else "?")
        return demo_avatar(key, name), "image/svg+xml"
    for tid, emp in pairs:
        data = _face_of(tid, emp)
        if data:
            return data, "image/jpeg"
    return None


# ----------------------------------------------------------------- demo
DEMO_PEOPLE = ["Aziz Karimov", "Dilnoza Rahimova", "Jasur Toshmatov", "Malika Yusupova", "Sardor Aliyev",
               "Nodira Ismoilova", "Bekzod Ergashev", "Gulnora Saidova"]


def demo_setup():
    if db.q("SELECT 1 FROM terminals"):
        for t in terminals():
            start_poller(t)
        return
    now = fmt_time(now_local())
    db.x("INSERT INTO terminals(id, name, host, port, username, password, created) VALUES(1,'SKLAD','demo-sklad',80,'admin','x',?)", (now,))
    db.x("INSERT INTO terminals(id, name, host, port, username, password, created) VALUES(2,'OFIS','demo-ofis',80,'admin','x',?)", (now,))
    for i, n in enumerate(DEMO_PEOPLE):
        upsert_term_user(1, str(i + 1), n)
    for i, n in enumerate(DEMO_PEOPLE[:5]):
        upsert_term_user(2, str(101 + i), n)
    depts = ["Moliya", "Savdo", "IT", "Moliya", "Sklad"]
    for i, n in enumerate(DEMO_PEOPLE[:5]):
        sid = db.x("INSERT INTO staff(name, code, dept, created) VALUES(?,?,?,?)", (n, f"W{i + 1:03d}", depts[i], now))
        db.x("INSERT INTO links VALUES(1, ?, ?)", (str(i + 1), sid))
        db.x("INSERT INTO links VALUES(2, ?, ?)", (str(101 + i), sid))
    base = now_local().replace(hour=8, minute=30, second=0, microsecond=0)
    serial = 1000
    for i, n in enumerate(DEMO_PEOPLE[:7]):
        tid, emp = (2, str(101 + i)) if i < 3 else (1, str(i + 1))
        t = base + timedelta(minutes=random.randint(0, 55), seconds=random.randint(0, 59))
        if t < now_local():
            serial += 1
            add_event(tid, {"employeeNoString": emp, "name": n, "time": fmt_time(t), "serialNo": serial})
    for i in (0, 3):
        t = base.replace(hour=13) + timedelta(minutes=random.randint(0, 30))
        if t < now_local():
            serial += 1
            add_event(1, {"employeeNoString": str(i + 1), "name": DEMO_PEOPLE[i], "time": fmt_time(t), "serialNo": serial})
    for t in terminals():
        start_poller(t)


class DemoGen(threading.Thread):
    daemon = True

    def run(self):
        serial = int(time.time())
        while True:
            time.sleep(random.randint(6, 12))
            ts = [t for t in terminals() if t["active"]]
            if not ts:
                continue
            tid = random.choice(ts)["id"]
            us = db.q("SELECT emp, name FROM term_users WHERE terminal_id=?", (tid,))
            if not us:
                continue
            u = random.choice(us)
            serial += 1
            eid = add_event(tid, {"employeeNoString": u["emp"], "name": u["name"], "time": fmt_time(now_local()),
                                  "serialNo": serial})
            if eid:
                tg_notify([eid])
            if tid in TSTATE:
                TSTATE[tid]["last_poll"] = fmt_time(now_local())


def tg_event_info(eid):
    r = db.q("SELECT id, terminal_id, time, date, emp, name FROM events WHERE id=?", (eid,))
    if not r:
        return None
    e = r[0]
    ctx = make_ctx()
    p = person_of(e["terminal_id"], e["emp"], ctx, e["name"])
    kind, late = "in", 0
    kind, g = event_kinds([e["date"]], ctx).get(eid, ("in", None))
    if g:
        first_in = next((x for x in g["evs"] if x["kind"] == "in"), None)
        if kind == "in" and first_in and first_in["id"] == eid:
            wh, wm = map(int, CFG.get("work_start", "09:00").split(":"))
            hh, mm = map(int, e["time"][11:16].split(":"))
            late = max(0, hh * 60 + mm - (wh * 60 + wm))
    return {"id": eid, "terminal_id": e["terminal_id"], "terminal": ctx["tnames"].get(e["terminal_id"], "—"),
            "emp": e["emp"], "name": p["name"] or "Nomsiz", "time": e["time"], "kind": kind, "late": late}


def tg_caption(i):
    icon, title, st = {"in": ("🟢", "Hodim kirdi", "Kirdi"), "out": ("🔴", "Hodim chiqdi", "Chiqdi"),
                       "repeat": ("🔁", "Hodim qayta o'tdi", "Takroriy o'tish")}[i["kind"]]
    t = i["time"]
    lines = [f"{icon} <b>{title}</b>", "",
             f"👤 Hodim: <b>{html.escape(i['name'])}</b>",
             f"🆔 ID raqami: {html.escape(i['emp'])}",
             f"📍 Holati: {st}",
             f"📅 Sanasi: {t[8:10]}.{t[5:7]}.{t[0:4]}",
             f"🕒 Soati: {t[11:16]}",
             f"🏢 Terminal: {html.escape(i['terminal'])}"]
    if i["late"] > 0:
        h, m = divmod(i["late"], 60)
        lines.append("⏰ Kechikdi: " + (f"{h} soat" + (f" {m} daqiqa" if m else "") if h else f"{m} daqiqa"))
    return "\n".join(lines)


def tg_photo(eid, wait=True):
    """Terminal olgan rasm (JPEG). Terminal rasmni biroz kechikib berishi mumkin — bir necha marta urinamiz."""
    for k in range(4 if wait else 1):
        try:
            r = get_photo(eid)
        except Exception:
            r = None
        if r and r[1] == "image/jpeg":
            return r[0]
        if DEMO or not wait:
            return None
        time.sleep(1.5)
    return None


def tg_deliver(c, info, photo, text=None):
    """Hamma tanlangan chatlarga yuboradi. Natija: [(chat, ok, xato)]"""
    out, changed = [], False
    for ch in [x for x in c["chats"] if x.get("davomat", True)]:
        ok, err, new_chat = tg_send(c["token"], ch["id"], text or tg_caption(info), photo)
        if new_chat:
            ch["id"], changed = new_chat, True
        out.append((ch, ok, err))
        if ok:
            TG_STATE["sent"] += 1
            TG_STATE["last_ok"] = fmt_time(now_local())
        else:
            TG_STATE["last_error"] = f"{now_local().strftime('%d.%m %H:%M')} · {ch.get('title') or ch['id']}: {err}"
    if changed:
        CFG["telegram"] = {**tg_cfg(), "chats": c["chats"]}
        save_config(CFG)
    return out


def tg_notify(ids):
    c = tg_cfg()
    if c["enabled"] and c["token"] and c["chats"]:
        for i in ids:
            TG_Q.put(i)


TG_ALERT_KINDS = ("unknown", "tamper")
TG_ALERT_LAST = {}   # (terminal, tur) -> oxirgi xabar vaqti: ketma-ket urinishlar bitta xabar bo'lsin


def tg_notify_log(ids):
    c = tg_cfg()
    if c["enabled"] and c["token"] and c["chats"] and c["alerts"]:
        for i in ids:
            TG_Q.put(("log", i))


def tg_log_alert(c, lid):
    r = db.q("SELECT id, terminal_id, time, major, minor FROM term_log WHERE id=?", (lid,))
    if not r:
        return
    r = r[0]
    kind, label = log_kind(r["major"], r["minor"])
    if kind not in TG_ALERT_KINDS or (c["terminals"] and r["terminal_id"] not in c["terminals"]):
        return
    key = (r["terminal_id"], kind)
    if time.time() - TG_ALERT_LAST.get(key, 0) < 60:
        return
    TG_ALERT_LAST[key] = time.time()
    t = r["time"]
    title = ("🚫 <b>Tanilmagan yuz</b>", "Terminal oldidagi odam bazada yo'q yoki yuzi tanilmadi.") if kind == "unknown" \
        else ("⚠️ <b>Terminal korpusi ochildi</b>", "Terminalni devordan olishga yoki ochishga urinish bo'lishi mumkin.")
    text = "\n".join([title[0], "", title[1], "",
                      f"📅 Sanasi: {t[8:10]}.{t[5:7]}.{t[0:4]}", f"🕒 Soati: {t[11:19]}",
                      f"🏢 Terminal: {html.escape(term_names().get(r['terminal_id'], '—'))}"])
    photo = None
    for _ in range(4 if kind == "unknown" else 1):
        photo = get_log_photo(lid)
        if photo:
            break
        time.sleep(1.5)
    tg_deliver(c, None, photo, text=text)


class TgWorker(threading.Thread):
    daemon = True

    def run(self):
        while True:
            eid = TG_Q.get()
            try:
                c = tg_cfg()
                if not (c["enabled"] and c["token"] and c["chats"]):
                    continue
                if isinstance(eid, tuple):
                    if c["alerts"]:
                        tg_log_alert(c, eid[1])
                    continue
                info = tg_event_info(eid)
                if not info or (c["terminals"] and info["terminal_id"] not in c["terminals"]):
                    continue
                if info["kind"] == "repeat" and c["skip_repeat"]:
                    continue
                tg_deliver(c, info, tg_photo(eid))
            except Exception as e:
                TG_STATE["last_error"] = f"{now_local().strftime('%d.%m %H:%M')} · {e}"


def tg_public():
    c = tg_cfg()
    tok = c["token"]
    return {"enabled": c["enabled"], "has_token": bool(tok), "token_hint": (tok.split(":")[0] + ":…" + tok[-4:]) if tok else "",
            "bot": c["bot"], "chats": c["chats"], "terminals": c["terminals"], "skip_repeat": c["skip_repeat"],
            "alerts": c["alerts"], "sd_debt": c["sd_debt"], "sd_debt_time": c["sd_debt_time"], "queue": TG_Q.qsize(), **TG_STATE}


def tg_save(b):
    c = tg_cfg()
    tok = str(b.get("token") or "").strip()
    if tok:
        if not TOKEN_RE.match(tok):
            return 400, {"error": "Token noto'g'ri ko'rinishda. BotFather bergan tokenni to'liq nusxalang "
                                  "(masalan 123456789:AAH...)."}
        j = tg_call(tok, "getMe")
        if not j.get("ok"):
            return 400, {"error": "Telegram bu tokenni qabul qilmadi: " + str(j.get("description") or "")}
        c["token"], c["bot"] = tok, j["result"].get("username") or ""
    chats = []
    for ch in b.get("chats", c["chats"]) or []:
        cid = str(ch.get("id") or "").strip()
        if not CHAT_RE.match(cid):
            return 400, {"error": f"Chat ID noto'g'ri: {cid}"}
        if cid not in [x["id"] for x in chats]:
            chats.append({"id": cid, "title": str(ch.get("title") or cid)[:80],
                          "davomat": ch.get("davomat", True) is not False, "qarz": ch.get("qarz", True) is not False})
    c["chats"] = chats
    c["terminals"] = [int(t) for t in (b.get("terminals", c["terminals"]) or []) if str(t).isdigit()]
    c["skip_repeat"] = bool(b.get("skip_repeat", c["skip_repeat"]))
    c["alerts"] = bool(b.get("alerts", c["alerts"]))
    c["sd_debt"] = bool(b.get("sd_debt", c["sd_debt"]))
    tm = str(b.get("sd_debt_time") or c["sd_debt_time"])
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", tm):
        return 400, {"error": "Qarzlar hisoboti vaqti HH:MM ko'rinishida bo'lsin"}
    c["sd_debt_time"] = tm
    c["enabled"] = bool(b.get("enabled", c["enabled"]))
    if c["enabled"] and not c["token"]:
        return 400, {"error": "Avval bot tokenini kiriting"}
    CFG["telegram"] = c
    save_config(CFG)
    return 200, {"ok": True, **tg_public()}


def tg_find_chats():
    c = tg_cfg()
    if not c["token"]:
        return 400, {"error": "Avval bot tokenini kiriting va saqlang"}
    j = tg_call(c["token"], "getUpdates", {"limit": 100, "timeout": 0})
    if not j.get("ok"):
        return 400, {"error": "Telegram: " + str(j.get("description") or "")}
    found = {}
    for u in j.get("result") or []:
        for k in ("message", "edited_message", "channel_post", "my_chat_member", "chat_member"):
            ch = (u.get(k) or {}).get("chat")
            if ch:
                name = ch.get("title") or " ".join(x for x in (ch.get("first_name"), ch.get("last_name")) if x) \
                    or ch.get("username") or str(ch["id"])
                found[str(ch["id"])] = {"id": str(ch["id"]), "title": name,
                                        "type": {"private": "shaxsiy", "group": "guruh", "supergroup": "guruh",
                                                 "channel": "kanal"}.get(ch.get("type"), ch.get("type") or "")}
    return 200, {"chats": list(found.values()), "bot": c["bot"]}


def tg_test():
    c = tg_cfg()
    if not c["token"]:
        return 400, {"error": "Avval bot tokenini kiriting va saqlang"}
    if not c["chats"]:
        return 400, {"error": "Avval kamida bitta chat qo'shing"}
    last = db.q("SELECT id FROM events ORDER BY time DESC, id DESC LIMIT 1")
    if last:
        info, photo = tg_event_info(last[0]["id"]), tg_photo(last[0]["id"], wait=False)
    else:
        n = fmt_time(now_local())
        info, photo = {"name": "Sinov xodim", "emp": "0", "time": n, "kind": "in", "late": 0,
                       "terminal": "SINOV"}, None
    res = tg_deliver(c, info, photo)
    bad = [f"{ch.get('title') or ch['id']}: {err}" for ch, ok, err in res if not ok]
    if bad:
        return 400, {"error": "Yuborilmadi — " + "; ".join(bad)}
    return 200, {"ok": True, "sent": len(res)}


# ----------------------------------------------------------------- terminal / xodim boshqaruvi
def test_terminal(host, port, user, pw):
    if DEMO:
        return 200, {"model": "DS-K1T343MFWX (demo)"}
    try:
        return 200, Device(host, port, user, pw).info()
    except AuthError:
        return 403, {"error": "Terminal login yoki paroli noto'g'ri. Diqqat: ko'p marta xato kiritilsa terminal "
                              "akkauntni bir muddat bloklaydi."}
    except Exception as e:
        return 502, {"error": f"Terminalga ulanib bo'lmadi ({host}:{port}): {e}"}


def save_terminal(b):
    tid = b.get("id")
    name = str(b.get("name") or "").strip()
    host = str(b.get("host") or "").strip()
    user = str(b.get("username") or "").strip()
    pw = str(b.get("password") or "")
    try:
        port = int(b.get("port") or 80)
    except ValueError:
        return 400, {"error": "Port raqam bo'lsin"}
    if not 1 <= len(name) <= 40:
        return 400, {"error": "Terminal nomini kiriting (masalan SKLAD)"}
    if not HOST_RE.match(host):
        return 400, {"error": "IP manzil noto'g'ri (masalan 192.168.1.15)"}
    if not user:
        return 400, {"error": "Terminal loginini kiriting"}
    if db.q("SELECT 1 FROM terminals WHERE lower(name)=lower(?) AND id!=?", (name, tid or 0)):
        return 409, {"error": "Bunday nomli terminal bor"}
    if db.q("SELECT 1 FROM terminals WHERE host=? AND port=? AND id!=?", (host, port, tid or 0)):
        return 409, {"error": "Bu IP manzildagi terminal allaqachon qo'shilgan"}
    with TERM_LOCK:
        if tid:
            old = db.q("SELECT * FROM terminals WHERE id=?", (tid,))
            if not old:
                return 404, {"error": "Terminal topilmadi"}
            old = old[0]
            pw = pw or old["password"]
            changed = (host, port, user, pw) != (old["host"], old["port"], old["username"], old["password"])
            if changed or TSTATE.get(tid, {}).get("need_login"):
                code, res = test_terminal(host, port, user, pw)
                if code != 200:
                    return code, res
                if (host, port) != (old["host"], old["port"]):  # boshqa qurilma bo'lishi mumkin — qayta tanib olamiz
                    db.x("UPDATE terminals SET mac=NULL, serial=NULL WHERE id=?", (tid,))
                remember_identity(tid, res)
            db.x("UPDATE terminals SET name=?, host=?, port=?, username=?, password=? WHERE id=?",
                 (name, host, port, user, pw, tid))
            if changed or not TSTATE.get(tid, {}).get("connected"):
                start_poller(db.q("SELECT * FROM terminals WHERE id=?", (tid,))[0])
            return 200, {"ok": True, "id": tid}
        if not pw:
            return 400, {"error": "Terminal parolini kiriting"}
        code, res = test_terminal(host, port, user, pw)
        if code != 200:
            return code, res
        tid = db.x("INSERT INTO terminals(name, host, port, username, password, created) VALUES(?,?,?,?,?,?)",
                   (name, host, port, user, pw, fmt_time(now_local())))
        remember_identity(tid, res)
        t = db.q("SELECT * FROM terminals WHERE id=?", (tid,))[0]
        start_poller(t)
        TSTATE.setdefault(tid, {})["device"] = res
        return 200, {"ok": True, "id": tid}


def delete_terminal(tid):
    with TERM_LOCK:
        stop_poller(tid)
        for sql in ("DELETE FROM terminals WHERE id=?", "DELETE FROM events WHERE terminal_id=?",
                    "DELETE FROM term_users WHERE terminal_id=?", "DELETE FROM links WHERE terminal_id=?"):
            db.x(sql, (tid,))
    return 200, {"ok": True}


def set_terminal_active(tid, active):
    with TERM_LOCK:
        if not db.q("SELECT 1 FROM terminals WHERE id=?", (tid,)):
            return 404, {"error": "Terminal topilmadi"}
        db.x("UPDATE terminals SET active=? WHERE id=?", (1 if active else 0, tid))
        start_poller(db.q("SELECT * FROM terminals WHERE id=?", (tid,))[0])  # o'chirilgan bo'lsa faqat to'xtatadi
    return 200, {"ok": True}


# ----------------------------------------------------------------- terminalni tarmoqdan topish (SADP)
def _norm_mac(m):
    return re.sub(r"[^0-9a-f]", "", str(m or "").lower())


def _same_serial(a, b):
    # SADP va deviceInfo seriyani turlicha uzunlikda beradi, lekin oxirgi 9 belgi (masalan LA2086631) bir xil.
    # MAC ham har doim mos kelmaydi (terminalda bir nechta tarmoq interfeysi bor), shuning uchun asosiysi — seriya.
    a, b = str(a or "").strip().upper(), str(b or "").strip().upper()
    return len(a) >= 9 and len(b) >= 9 and a[-9:] == b[-9:]


def _local_ips():
    ips = set()
    try:
        ips |= {a[4][0] for a in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)}
    except OSError:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    return sorted(i for i in ips if not i.startswith(("127.", "169.254.")))


DISCOVER_LOCK = threading.Lock()


def discover(wait=2.5):
    """Hikvision SADP: lokal tarmoqdagi hamma Hikvision qurilmalari o'z IP, MAC va seriyasini aytadi."""
    if DEMO:
        return [{"ip": t["host"], "port": t["port"], "model": "DS-K1T343MFWX (demo)", "mac": "", "serial": "",
                 "activated": True} for t in terminals()]
    probe = (f'<?xml version="1.0" encoding="utf-8"?><Probe><Uuid>{str(uuid.uuid4()).upper()}</Uuid>'
             f'<Types>inquiry</Types></Probe>').encode()
    with DISCOVER_LOCK:
        socks = []
        for ip in _local_ips():
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
                s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(ip))
                s.bind((ip, 0))
                s.setblocking(False)
                for _ in range(2):
                    s.sendto(probe, ("239.255.255.250", 37020))
                socks.append(s)
            except OSError:
                continue
        found = {}
        end = time.time() + wait
        try:
            while socks and time.time() < end:
                ready, _, _ = select.select(socks, [], [], 0.3)
                for s in ready:
                    try:
                        data, _ = s.recvfrom(65535)
                    except OSError:
                        continue
                    x = data.decode("utf-8", "ignore")
                    g = lambda k: (re.search(f"<{k}>([^<]*)</{k}>", x) or [None, ""])[1].strip()
                    mac, ip = _norm_mac(g("MAC")), g("IPv4Address")
                    if not ip or (mac or ip) in found:
                        continue
                    try:
                        port = int(g("HttpPort") or 80)
                    except ValueError:
                        port = 80
                    found[mac or ip] = {"ip": ip, "port": port, "model": g("DeviceDescription") or g("DeviceType"),
                                        "mac": mac, "serial": g("DeviceSN"),
                                        "activated": g("Activated").lower() != "false"}
        finally:
            for s in socks:
                s.close()
    return sorted(found.values(), key=lambda d: tuple(int(p) if p.isdigit() else 0 for p in d["ip"].split(".")))


def remember_identity(tid, info):
    mac, serial = _norm_mac((info or {}).get("mac")), str((info or {}).get("serial") or "").strip()
    if mac or serial:
        db.x("UPDATE terminals SET mac=COALESCE(NULLIF(?, ''), mac), serial=COALESCE(NULLIF(?, ''), serial) "
             "WHERE id=?", (mac, serial, tid))


def relocate_terminal(tid):
    """Terminal IP si o'zgargan bo'lsa (DHCP) — yangi IP ni topib, bazada yangilaydi. (host, port) yoki None."""
    if DEMO:
        return None
    rows = db.q("SELECT * FROM terminals WHERE id=?", (tid,))
    if not rows:
        return None
    t = rows[0]
    found = discover()
    mac = _norm_mac(t.get("mac"))
    cand = [d for d in found if (mac and d["mac"] == mac) or _same_serial(d["serial"], t.get("serial"))]
    if not cand and not mac and not t.get("serial"):
        # bu terminal hali "tanib olinmagan" (eski yozuv): boshqa terminalga tegishli bo'lmagan qurilmalardan
        # qaysi biri bizning login/parolni qabul qilsa — o'sha
        used = {(x["host"], x["port"]) for x in terminals() if x["id"] != tid}
        others = db.q("SELECT serial FROM terminals WHERE id!=?", (tid,))
        for d in found[:5]:
            if (d["ip"], d["port"]) in used or (d["ip"], d["port"]) == (t["host"], t["port"]) or \
                    any(_same_serial(o["serial"], d["serial"]) for o in others):
                continue
            try:
                info = Device(d["ip"], d["port"], t["username"], t["password"], timeout=5).info()
            except Exception:
                continue
            remember_identity(tid, info)
            cand = [d]
            break
    if not cand or (cand[0]["ip"], cand[0]["port"]) == (t["host"], t["port"]):
        return None
    d = cand[0]
    db.x("UPDATE terminals SET host=?, port=? WHERE id=?", (d["ip"], d["port"], tid))
    print(f"[IP] {t['name']}: {t['host']} -> {d['ip']} (terminal IP si o'zgargan, avtomatik yangilandi)", flush=True)
    return d["ip"], d["port"]


def discover_info():
    rows = db.q("SELECT id, name, host, port, mac, serial FROM terminals")
    out = []
    for d in discover():
        t = next((r for r in rows if _same_serial(r["serial"], d["serial"])), None) or \
            next((r for r in rows if r["mac"] and _norm_mac(r["mac"]) == d["mac"]), None) or \
            next((r for r in rows if (r["host"], r["port"]) == (d["ip"], d["port"])), None)
        out.append({**{k: d[k] for k in ("ip", "port", "model", "activated")},
                    "mac": "-".join(d["mac"][i:i + 2] for i in range(0, len(d["mac"]), 2)),
                    "terminal": t["name"] if t else None})
    return {"devices": out}


# ----------------------------------------------------------------- terminal -> bulut (HTTP push)
# Terminal har bir o'tishni (rasmi bilan) internet orqali to'g'ridan-to'g'ri shu serverga yuboradi —
# ofis kompyuteri o'chiq bo'lsa ham. Manzil: /hook/<terminal_id>/<token>. Token terminal parolidan
# hisoblanadi (HMAC), shuning uchun alohida maxfiy kalit saqlash/kiritish shart emas.
def push_token(t):
    key = f"{t.get('password') or ''}|{t.get('serial') or ''}".encode("utf-8")
    return hmac.new(key, f"davomat-push:{t['id']}".encode(), hashlib.sha256).hexdigest()[:32]


def _push_parts(ctype, body):
    """multipart / JSON / XML so'rovdan (hodisa-dict, rasm-bytes) ajratish."""
    from email.parser import BytesParser
    from email.policy import default as email_default
    event, pic = None, None
    parts = []
    if "multipart/" in ctype.lower():
        msg = BytesParser(policy=email_default).parsebytes(
            f"Content-Type: {ctype}\r\nMIME-Version: 1.0\r\n\r\n".encode() + body)
        for p in msg.iter_parts():
            parts.append((p.get_content_type(), p.get_param("name", header="content-disposition") or "",
                          p.get_payload(decode=True) or b""))
    else:
        parts.append((ctype, "", body))
    for ct, name, data in parts:
        if data[:2] == b"\xff\xd8" or ct.startswith("image/"):
            pic = pic or data
            continue
        txt = data.decode("utf-8", "replace").strip()
        if txt.startswith("{"):
            try:
                event = json.loads(txt)
            except ValueError:
                pass
        elif txt.startswith("<") and event is None:
            def g(k):
                m = re.search(f"<{k}>([^<]*)</{k}>", txt)
                return html.unescape(m.group(1)).strip() if m else None
            event = {"eventType": g("eventType"), "dateTime": g("dateTime"),
                     "AccessControllerEvent": {k: g(k) for k in ("majorEventType", "subEventType", "name",
                                                                 "employeeNoString", "serialNo", "attendanceStatus",
                                                                 "currentVerifyMode")}}
    return event, pic


# Uzatish (relay): terminal faqat bitta manzilga yubora oladi. Agar u ilgari boshqa tizimga (masalan oyliklar
# hisoblash) yuborgan bo'lsa — dashboard har bir so'rovni O'ZGARTIRMASDAN o'sha manzilga ham uzatadi.
FWD_Q = queue.Queue(maxsize=5000)
FWD_STATE = {}   # tid -> {"ok": n, "fail": n, "last_status": .., "last_at": ..}


def forward_url(tid):
    return (CFG.get("forward") or {}).get(str(tid))


class Forwarder(threading.Thread):
    daemon = True

    def run(self):
        while True:
            tid, url, ctype, body, tries = FWD_Q.get()
            st = FWD_STATE.setdefault(tid, {"ok": 0, "fail": 0})
            try:
                u = urlsplit(url)
                conn = (http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection)(
                    u.hostname, u.port, timeout=20)
                conn.request("POST", (u.path or "/") + ("?" + u.query if u.query else ""), body,
                             {"Content-Type": ctype, "Content-Length": str(len(body))})
                r = conn.getresponse()
                r.read()
                conn.close()
                code = r.status
            except Exception as e:
                code = f"xato: {e.__class__.__name__}"
            st.update(last_status=code, last_at=fmt_time(now_local()))
            if isinstance(code, int) and code < 500:
                st["ok" if code < 400 else "fail"] += 1
            elif tries < 5:
                threading.Timer(5 * (tries + 1), lambda a=(tid, url, ctype, body, tries + 1): FWD_Q.put(a)).start()
            else:
                st["fail"] += 1
                print(f"[uzatish] {url.split('?')[0][:40]}… yetkazilmadi: {code}", flush=True)


def set_forward(tid, token, b):
    rows = db.q("SELECT * FROM terminals WHERE id=?", (tid,))
    if not rows or not hmac.compare_digest(push_token(rows[0]), token):
        return 404, {"error": "topilmadi"}
    url = str(b.get("url") or "").strip()
    if url and not re.fullmatch(r"https://[\w.-]+(:\d+)?/[^\s]{0,200}", url):
        return 400, {"error": "Manzil https://... ko'rinishida bo'lsin"}
    fw = dict(CFG.get("forward") or {})
    if url:
        fw[str(tid)] = url
    else:
        fw.pop(str(tid), None)
    CFG["forward"] = fw
    save_config(CFG)
    return 200, {"ok": True, "forward": bool(url)}


class CloudSync(threading.Thread):
    """Ofisdagi nusxa -> bulut: terminaldan olingan o'tishlarni (rasmi bilan) bulut serveriga yetkazadi.
    Bulut qaysi vaqtgacha bilishini so'raydi va undan keyingilarni yuboradi — shuning uchun ofis kompyuteri
    yoki bulut bir muddat o'chiq bo'lsa ham, yoqilgach hammasi o'zi to'ldiriladi. Telegram'ni ofis yuboradi."""
    daemon = True

    def run(self):
        n = 0
        while True:
            try:
                if CFG.get("cloud_url") and not CLOUD and not DEMO:
                    for t in terminals(with_password=True):
                        if not t["active"]:
                            continue
                        self.jobs(t)                 # telefondan kelgan buyruqlar — har 4 soniyada
                        if n % 5 == 0:
                            self.sync(t)             # o'tishlar — har ~20 soniyada
            except Exception as e:
                print(f"[bulut] sinxron xatosi: {e}", flush=True)
            n += 1
            time.sleep(4)

    def jobs(self, t):
        t = {**t, **db.q("SELECT mac, serial FROM terminals WHERE id=?", (t["id"],))[0]}
        base = f"/hook/{t['id']}/{push_token(t)}"
        term_ok = bool(TSTATE.get(t["id"], {}).get("connected"))
        st, data = self._post(base + "/jobs", json.dumps({"terminal_ok": term_ok}).encode(),
                              {"Content-Type": "application/json"})
        if st != 200:
            return
        for j in json.loads(data or b"{}").get("jobs") or []:
            p = {**j["payload"], "terminal_id": t["id"]}
            fn = {"enroll": lambda p: enroll_person(p, queue_ok=False),
                  "delete": lambda p: remove_person(p, queue_ok=False), "door": door_control,
                  "clock": term_clock_now}.get(j["kind"])
            try:
                code, res = fn(p) if fn else (400, {"error": "Bu buyruqni ofisdagi dastur bilmaydi — yangilang"})
            except Exception as e:
                code, res = 500, {"error": f"Ofis kompyuterida xato: {e}"}
            if j["kind"] in DURABLE and code in RETRY_CODES:
                res = {**res, "retry": True}   # terminal bilan aloqa uzildi — bulut navbatda qoldirib, keyin qayta beradi
            print(f"[bulut] buyruq #{j['id']} ({j['kind']} ID {p.get('emp')}): {code}", flush=True)
            self._post(base + "/jobresult", json.dumps({"id": j["id"], "code": code, "result": res},
                                                       ensure_ascii=False).encode("utf-8"),
                       {"Content-Type": "application/json"})

    @staticmethod
    def _post(path, body, headers):
        u = urlsplit(CFG["cloud_url"])
        conn = http.client.HTTPSConnection(u.hostname, u.port, timeout=60)
        conn.request("POST", path, body, headers)
        r = conn.getresponse()
        data = r.read()
        conn.close()
        return r.status, data

    def sync_log(self, base, tid, last):
        """Bulutda yo'q jurnal yozuvlarini (tanilmagan yuz rasmi bilan) bo'laklab yuboradi."""
        lt, lm, ls = last if isinstance(last, list) and len(last) == 3 else ("", -1, -1)
        for _ in range(5):
            rows = db.q("SELECT * FROM term_log WHERE terminal_id=? AND (time, major, serial) > (?, ?, ?) "
                        "ORDER BY time, major, serial LIMIT 8", (tid, lt, lm, ls))
            if not rows:
                return
            out = []
            for r in rows:
                ph = None
                if r["major"] == 5:
                    try:
                        ph = get_log_photo(r["id"])
                    except Exception:
                        ph = None
                out.append({"time": r["time"], "major": r["major"], "minor": r["minor"], "serial": r["serial"],
                            "note": r["note"] or "", "photo": base64.b64encode(ph).decode() if ph else None})
            st, _ = self._post(base + "/log", json.dumps({"rows": out}).encode(), {"Content-Type": "application/json"})
            if st != 200:
                return
            lt, lm, ls = rows[-1]["time"], rows[-1]["major"], rows[-1]["serial"]

    def sync(self, t):
        t = {**t, **db.q("SELECT mac, serial FROM terminals WHERE id=?", (t["id"],))[0]}
        base = f"/hook/{t['id']}/{push_token(t)}"
        ts = TSTATE.get(t["id"], {})
        st, data = self._post(base + "/status", json.dumps({"office": True, "health": ts.get("health"),
                                                            "clock": ts.get("clock")}, ensure_ascii=False).encode(),
                              {"Content-Type": "application/json"})
        if st != 200:
            return
        resp = json.loads(data or b"{}")
        if "last_log" in resp:    # eski bulut versiyasi jurnalni qabul qilmaydi
            try:
                self.sync_log(base, t["id"], resp.get("last_log"))
            except Exception as e:
                print(f"[bulut] jurnal sinxron xatosi: {e}", flush=True)
        last = (resp.get("last_event") or {}).get("time") or ""
        evs = db.q("SELECT * FROM events WHERE terminal_id=? AND time>? AND added_by IS NULL ORDER BY time LIMIT 200",
                   (t["id"], last))
        for e in evs:
            ev = {"dateTime": e["time"], "eventType": "AccessControllerEvent",
                  "AccessControllerEvent": {"majorEventType": 5, "name": e["name"], "employeeNoString": e["emp"],
                                            "serialNo": e["serial"], "attendanceStatus": e["att_status"],
                                            "currentVerifyMode": e["verify"]}}
            b = "----sync" + uuid.uuid4().hex
            body = (f"--{b}\r\nContent-Disposition: form-data; name=\"event_log\"\r\n"
                    f"Content-Type: application/json\r\n\r\n{json.dumps(ev, ensure_ascii=False)}\r\n").encode()
            try:
                ph = get_photo(e["id"])
            except Exception:
                ph = None
            if ph and ph[1] == "image/jpeg":
                body += (f"--{b}\r\nContent-Disposition: form-data; name=\"Picture\"; filename=\"p.jpg\"\r\n"
                         f"Content-Type: image/jpeg\r\n\r\n").encode() + ph[0] + b"\r\n"
            body += f"--{b}--\r\n".encode()
            st, _ = self._post(base, body, {"Content-Type": f"multipart/form-data; boundary={b}",
                                            "X-Davomat-Replay": "1"})
            if st != 200:
                return


CLOUD_USERS_SENT = {}   # tid -> (ro'yxat, vaqt): o'zgarmasa 30 daqiqada bir marta qayta yuboramiz


def send_users_to_cloud(tid, users, groups=None):
    """Ofisdagi nusxa: terminal foydalanuvchilari (va departamentlar) ro'yxatini bulut serveriga yuboradi."""
    key = json.dumps([sorted(users), groups or []], ensure_ascii=False)
    prev = CLOUD_USERS_SENT.get(tid)
    if prev and prev[0] == key and time.time() - prev[1] < 1800:
        return
    rows = db.q("SELECT * FROM terminals WHERE id=?", (tid,))
    u = urlsplit(CFG.get("cloud_url") or "")
    if not rows or u.scheme != "https" or not u.hostname:
        return
    try:
        conn = http.client.HTTPSConnection(u.hostname, u.port, timeout=20)
        conn.request("POST", f"/hook/{tid}/{push_token(rows[0])}/users",
                     json.dumps({"users": users, "groups": groups or []}, ensure_ascii=False).encode("utf-8"),
                     {"Content-Type": "application/json"})
        r = conn.getresponse()
        r.read()
        conn.close()
        if r.status == 200:
            CLOUD_USERS_SENT[tid] = (key, time.time())
    except Exception as e:
        print(f"[bulut] xodimlar ro'yxati yuborilmadi: {e}", flush=True)


def receive_users(tid, token, b):
    """Bulut: ofisdagi nusxadan terminal foydalanuvchilari ro'yxatini qabul qilish (to'liq ro'yxat)."""
    rows = db.q("SELECT * FROM terminals WHERE id=?", (tid,))
    if not rows or not hmac.compare_digest(push_token(rows[0]), token):
        return 404, {"error": "topilmadi"}
    users = b.get("users")
    if not isinstance(users, list) or len(users) > 5000:
        return 400, {"error": "noto'g'ri ro'yxat"}
    if isinstance(b.get("groups"), list) and len(b["groups"]) <= 256:
        store_term_groups(tid, b["groups"])
    keep = set()
    for item in users:
        try:
            emp, name = str(item[0]).strip()[:32], str(item[1] or "")[:64]
            gid = int(item[2]) if len(item) > 2 and item[2] is not None else None
        except (IndexError, TypeError, ValueError):
            continue
        if emp:
            upsert_term_user(tid, emp, name, gid)
            keep.add(emp)
    if keep:   # terminaldan o'chirilganlar ro'yxatdan ham olinadi (o'tishlari qoladi)
        for r in db.q("SELECT emp FROM term_users WHERE terminal_id=?", (tid,)):
            if r["emp"] not in keep:
                db.x("DELETE FROM term_users WHERE terminal_id=? AND emp=?", (tid, r["emp"]))
    return 200, {"ok": True, "count": len(keep)}


def add_term_user_manual(b):
    """Terminal ID sini qo'lda qo'shish (bulutda terminalga ulanib bo'lmaganda)."""
    try:
        tid = int(b.get("terminal_id") or 0)
    except ValueError:
        return 400, {"error": "Terminalni tanlang"}
    emp = str(b.get("emp") or "").strip()
    name = re.sub(r"\s+", " ", str(b.get("name") or "")).strip()[:64]
    if not db.q("SELECT 1 FROM terminals WHERE id=?", (tid,)):
        return 404, {"error": "Terminal topilmadi"}
    if not EMP_RE.match(emp):
        return 400, {"error": "Terminaldagi ID raqamini kiriting (masalan 8)"}
    upsert_term_user(tid, emp, name)
    return 200, {"ok": True}


def push_status(tid, token, office=False, b=None):
    rows = db.q("SELECT * FROM terminals WHERE id=?", (tid,))
    if not rows or not hmac.compare_digest(push_token(rows[0]), token):
        return 404, {"error": "topilmadi"}
    st = TSTATE.get(tid, {})
    if office:   # ofisdagi nusxa terminalni ko'rib turibdi va sinxronlayapti
        st = TSTATE.setdefault(tid, {})
        st.update(connected=True, error=None, need_login=False, push=True, office=True,
                  last_poll=fmt_time(now_local()))
        for k in ("health", "clock"):   # terminal holati va soati — ofis o'qigan ko'rinishda
            if isinstance((b or {}).get(k), dict) and len(json.dumps(b[k])) < 4000:
                st[k] = b[k]
    last = db.q("SELECT time, emp FROM events WHERE terminal_id=? AND added_by IS NULL ORDER BY time DESC LIMIT 1", (tid,))
    users = [r["emp"] for r in db.q("SELECT emp FROM term_users WHERE terminal_id=?", (tid,))]
    return 200, {"last_push": st.get("last_poll"), "connected": st.get("connected"), "forward": bool(forward_url(tid)),
                 "term_users": sorted(users),
                 "forward_state": FWD_STATE.get(tid, {}), "last_event": last[0] if last else None,
                 "last_log": _last_log(tid)}


def handle_push(tid, token, ctype, body, replay=False):
    """replay=True — ofisdagi nusxadan yetishmagan eski o'tishni to'ldirish: uzatilmaydi, Telegram'ga yuborilmaydi."""
    rows = db.q("SELECT * FROM terminals WHERE id=?", (tid,))
    if not rows or not rows[0]["active"] or not hmac.compare_digest(push_token(rows[0]), token):
        return 404
    fwd = None if replay else forward_url(tid)
    if fwd and body:
        try:
            FWD_Q.put_nowait((tid, fwd, ctype, body, 0))
        except queue.Full:
            pass
    event, pic = _push_parts(ctype, body)
    if not replay:
        st = TSTATE.setdefault(tid, {})
        st.update(connected=True, error=None, need_login=False, push=True, last_poll=fmt_time(now_local()))
    if not event:
        return 200
    a = event.get("AccessControllerEvent") or {}
    emp = str(a.get("employeeNoString") or a.get("employeeNo") or "").strip()
    if event.get("eventType") != "AccessControllerEvent" or str(a.get("majorEventType")) != "5" or not emp:
        return 200   # yurak urishi (heartbeat) yoki o'tish bo'lmagan hodisa
    t = event.get("dateTime") or fmt_time(now_local())
    try:
        serial = int(a.get("serialNo"))
    except (TypeError, ValueError):
        serial = None
    eid = add_event(tid, {"employeeNoString": emp, "name": a.get("name") or "", "time": t, "serialNo": serial,
                          "attendanceStatus": a.get("attendanceStatus") or "",
                          "currentVerifyMode": a.get("currentVerifyMode") or ""})
    if eid:
        if pic and pic[:2] == b"\xff\xd8":
            s = db.q("SELECT serial FROM events WHERE id=?", (eid,))[0]["serial"]
            with open(os.path.join(PHOTOS, f"{tid}_{s}.jpg"), "wb") as f:
                f.write(pic)
        if not replay:
            tg_notify([eid])
    return 200


# ----------------------------------------------------------------- terminalga xodim + Face ID yozish
EMP_RE = re.compile(r"^[0-9A-Za-z_-]{1,32}$")


def _isapi_err(j, st):
    sub = str(j.get("subStatusCode") or j.get("errorMsg") or j.get("statusString") or f"HTTP {st}")
    known = {
        "employeeNoAlreadyExist": "Bu ID terminalda band",
        "deviceUserAlreadyExistFace": "Bu odamning yuzi terminalda allaqachon bor",
        "faceDataModeling": "Rasmdan yuz modeli yasab bo'lmadi",
        "noFace": "Rasmda yuz topilmadi",
        "facePicQualityLow": "Rasm sifati past",
        "faceScoreLow": "Rasm sifati past",
        "multiFace": "Rasmda bir nechta yuz bor",
        "badPicSize": "Rasm o'lchami mos emas",
        "pictureSizeExceedLimit": "Rasm juda katta",
    }
    for k, v in known.items():
        if k.lower() in sub.lower():
            return f"{v} ({sub})"
    return sub


def _face_multipart(meta, img):
    b = "----davomat" + uuid.uuid4().hex
    body = (f"--{b}\r\nContent-Disposition: form-data; name=\"FaceDataRecord\"\r\n"
            f"Content-Type: application/json\r\n\r\n{json.dumps(meta)}\r\n"
            f"--{b}\r\nContent-Disposition: form-data; name=\"img\"; filename=\"face.jpg\"\r\n"
            f"Content-Type: image/jpeg\r\n\r\n").encode() + img + f"\r\n--{b}--\r\n".encode()
    return body, f"multipart/form-data; boundary={b}"


def _isapi_json(dev, method, path, obj=None, raw=None, ctype="application/json"):
    body = raw if raw is not None else json.dumps(obj).encode("utf-8")
    st, _, data = dev.request(method, path, body, ctype=ctype, fatal=False)
    try:
        j = json.loads(data.decode("utf-8", "replace") or "{}")
    except ValueError:
        j = {}
    return st, j


def _ok_isapi(st, j):
    return st == 200 and str(j.get("statusCode", 1)) == "1"


def _cache_face(tid, emp, img):
    safe = re.sub(r"[^\w-]", "_", emp)
    fp = os.path.join(FACES, f"{tid}_{safe}.jpg")
    for f in (fp, fp + ".none"):
        if os.path.exists(f):
            os.remove(f)
    if img:
        with open(fp, "wb") as f:
            f.write(img)


def enroll_person(b, queue_ok=True):
    """Terminalga yangi odam qo'shish yoki mavjudini yangilash (ism + yuz rasmi).
    queue_ok — terminalga yetib bo'lmasa navbatga qo'yish (navbatdan bajarilayotganda False)."""
    try:
        tid = int(b.get("terminal_id") or 0)
    except ValueError:
        return 400, {"error": "Terminalni tanlang"}
    emp = str(b.get("emp") or "").strip()
    name = re.sub(r"\s+", " ", str(b.get("name") or "")).strip()
    edit = bool(b.get("edit"))
    try:
        gid = int(b.get("group_id") or 0)
    except (TypeError, ValueError):
        gid = 0
    img = None
    if b.get("photo"):
        try:
            img = base64.b64decode(str(b["photo"]).split(",", 1)[-1], validate=True)
        except Exception:
            return 400, {"error": "Rasm o'qilmadi"}
        if not img.startswith(b"\xff\xd8"):
            return 400, {"error": "Rasm JPEG formatida bo'lsin"}
        if len(img) > 200 * 1024:
            return 400, {"error": "Rasm 200 KB dan katta — kichikroq rasm tanlang"}
    t = db.q("SELECT * FROM terminals WHERE id=?", (tid,))
    if not t:
        return 404, {"error": "Terminal topilmadi"}
    t = t[0]
    if not t["active"]:
        return 409, {"error": f"{t['name']} terminali o'chirib qo'yilgan"}
    if not EMP_RE.match(emp):
        return 400, {"error": "ID raqami faqat raqam/harf bo'lsin (masalan 12)"}
    if not 1 <= len(name) <= 32:
        return 400, {"error": "Ism familiyani kiriting (32 belgigacha — terminal shuncha qabul qiladi)"}
    if not edit and not img:
        return 400, {"error": "Yuz rasmini qo'shing (kamera yoki fayl)"}
    groups = dict(term_groups(tid))
    if groups and gid not in groups:
        return 400, {"error": "Departamentni tanlang (xodim qaysi bo'limda ishlaydi)"}
    retry = (_int(b.get("_attempt"), 0) or 0) > 0   # navbatdan qayta urinish: oldin yarim yozilgan bo'lishi mumkin
    if not edit and not retry and db.q("SELECT 1 FROM term_users WHERE terminal_id=? AND emp=?", (tid, emp)):
        return 409, {"error": f"ID {emp} {t['name']} terminalida band. Boshqa raqam tanlang."}
    if queue_ok and pending_job("enroll", tid, emp):
        return 409, {"error": f"ID {emp} uchun {t['name']} terminaliga yozish navbatda turibdi. "
                              "Bildirishnomalar bo'limida ko'ring yoki boshqa raqam tanlang."}
    job = {**{k: v for k, v in b.items() if not k.startswith("_")}, "emp": emp, "name": name, "group_id": gid}

    if CLOUD and not DEMO:
        # bulutdan terminalga ulanib bo'lmaydi — buyruq navbatga, uni ofis kompyuteri bajaradi
        return queue_job("enroll", tid, job, by=b.get("_by"))

    if not DEMO:
        dev = device_of(tid)
        if not dev or not TSTATE.get(tid, {}).get("connected"):
            if queue_ok:
                return queue_job("enroll", tid, job, by=b.get("_by"), reason=OFFLINE_TERM)
            return 503, {"error": f"{t['name']} terminaliga hozir ulanib bo'lmayapti"}
        user = {"UserInfo": {"employeeNo": emp, "name": name, "userType": "normal",
                             "Valid": {"enable": True, "beginTime": "2020-01-01T00:00:00",
                                       "endTime": "2037-12-31T23:59:59", "timeType": "local"},
                             "doorRight": "1", "RightPlan": [{"doorNo": 1, "planTemplateNo": "1"}]}}
        if gid:
            user["UserInfo"]["groupId"] = gid   # departament (terminalda "Департамент")
        try:
            if edit:
                st, j = _isapi_json(dev, "PUT", "/ISAPI/AccessControl/UserInfo/Modify?format=json", user)
            else:
                st, j = _isapi_json(dev, "POST", "/ISAPI/AccessControl/UserInfo/Record?format=json", user)
                if retry and not _ok_isapi(st, j) and "alreadyexist" in str(j.get("subStatusCode", "")).lower():
                    # oldingi urinishda xodim yozilib, aloqa uzilgan — endi yangilaymiz
                    st, j = _isapi_json(dev, "PUT", "/ISAPI/AccessControl/UserInfo/Modify?format=json", user)
            if not _ok_isapi(st, j):
                return 400, {"error": "Terminal xodimni qabul qilmadi: " + _isapi_err(j, st)}
            if img:
                meta = {"faceLibType": "blackFD", "FDID": "1", "FPID": emp}
                raw, ctype = _face_multipart(meta, img)
                st, j = _isapi_json(dev, "POST", "/ISAPI/Intelligent/FDLib/FaceDataRecord?format=json",
                                    raw=raw, ctype=ctype)
                if not _ok_isapi(st, j) and "exist" in str(j.get("subStatusCode", "")).lower():
                    raw, ctype = _face_multipart(meta, img)   # yuz bor edi — almashtiramiz
                    st, j = _isapi_json(dev, "PUT", "/ISAPI/Intelligent/FDLib/FDSetUp?format=json",
                                        raw=raw, ctype=ctype)
                if not _ok_isapi(st, j):
                    msg = "Xodim terminalga yozildi, lekin yuz rasmi qabul qilinmadi: " + _isapi_err(j, st) + \
                          ". Yuz aniq, yorug' joyda, to'g'ridan va yolg'iz tushgan rasm tanlang."
                    upsert_term_user(tid, emp, name, gid or None)
                    return 400, {"error": msg, "user_saved": True}
        except AuthError:
            return 403, {"error": "Terminal login/paroli noto'g'ri"}
        except Exception as e:
            if queue_ok:   # aloqa yo'lda uzildi — navbatga, terminal qaytganda qayta yoziladi
                return queue_job("enroll", tid, job, by=b.get("_by"), reason=f"Terminal bilan aloqa uzildi: {e}",
                                 attempts=1)
            return 502, {"error": f"Terminalga ulanib bo'lmadi: {e}"}
    _enroll_finish(tid, emp, name, img, b.get("staff_id"), gid)
    return 200, {"ok": True, "emp": emp}


def _enroll_finish(tid, emp, name, img, sid, gid=0):
    upsert_term_user(tid, emp, name, gid or None)
    if img:
        _cache_face(tid, emp, img)
    if sid == "new":
        dept = dict(term_groups(tid)).get(gid, "") if gid else ""
        sid = db.x("INSERT INTO staff(name, code, dept, created) VALUES(?,?,?,?)", (name, "", dept, fmt_time(now_local())))
    if sid not in (None, "", 0):
        db.x("INSERT OR REPLACE INTO links(terminal_id, emp, staff_id) VALUES(?,?,?)", (tid, emp, int(sid)))


# ----------------------------------------------------------------- bulut -> ofis buyruqlar navbati
# Bulut terminalga ulana olmaydi. Telefondan "terminalga yoz/o'chir" buyrug'i navbatga tushadi, ofisdagi nusxa
# uni olib terminalda bajaradi va natijani qaytaradi.
JOB_TTL = 30 * 60               # eshik/soat buyruqlari: kech bajarilsa xavfli — 30 daqiqada bekor
DURABLE = ("enroll", "delete")  # Face ID qo'shish/o'chirish: hammasi joyiga tushguncha navbatda kutadi
DURABLE_TTL = 14 * 86400
RETRY_CODES = (403, 502, 503)   # terminalga yetib bo'lmadi / login vaqtincha rad etildi — keyin qayta urinamiz
OFFLINE_TERM = "Terminal hozir ulanmagan (o'chiq yoki tarmoqda muammo)"
OFFLINE_OFFICE = "Ofis kompyuteri javob bermayapti (o'chiq yoki internet yo'q)"
JOBS_LOCK = threading.Lock()


def queue_job(kind, tid, payload, by=None, reason=None, attempts=0):
    jid = db.x("INSERT INTO jobs(kind, terminal_id, payload, status, created, by, note, attempts) "
               "VALUES(?,?,?,?,?,?,?,?)", (kind, tid, json.dumps(payload, ensure_ascii=False), "pending",
                                            time.time(), by, reason, attempts))
    out = {"queued": True, "job": jid}
    if reason:
        out["reason"] = reason
    return 202, out


def pending_job(kind, tid, emp):
    for j in db.q("SELECT payload FROM jobs WHERE kind=? AND terminal_id=? AND status='pending'", (kind, tid)):
        p = json.loads(j["payload"] or "{}")
        if str(p.get("emp")) == emp and not (kind == "enroll" and p.get("edit")):
            return True
    return False


def _dur(sec):
    m = int(sec // 60)
    if m < 60:
        return f"{max(1, m)} daqiqa"
    if m < 1440:
        return f"{m // 60} soat" + (f" {m % 60} daqiqa" if m % 60 else "")
    return f"{m // 1440} kun" + (f" {m % 1440 // 60} soat" if m % 1440 // 60 else "")


def _job_who(j):
    p = json.loads(j["payload"] or "{}")
    return p, (f"{p['name']} (ID {p.get('emp')})" if p.get("name") else f"ID {p.get('emp')}"), \
        term_names().get(j["terminal_id"], "?")


def finish_job(j, ok, error=None):
    """Navbatdagi buyruqni yakunlaydi va (Face ID bo'lsa) bildirishnoma yozadi. Ikki marta yakunlanmaydi."""
    if not db.n("UPDATE jobs SET status=?, result=?, finished=? WHERE id=? AND status='pending'",
                ("done" if ok else "error", json.dumps({} if ok else {"error": error or "Noma'lum xato"},
                                                       ensure_ascii=False), time.time(), j["id"])):
        return
    if j["kind"] not in DURABLE:
        return
    p, who, tn = _job_who(j)
    if j["kind"] == "enroll":
        act = "ma'lumotlari yangilandi" if p.get("edit") else "Face ID ro'yxatdan o'tkazildi"
        title = f"{who} — {tn} terminalida {act}" if ok else f"{who} — {tn} terminaliga yozilmadi"
    else:
        title = f"{who} — {tn} terminalidan o'chirildi" if ok else f"{who} — {tn} terminalidan o'chirilmadi"
    waited = time.time() - (j["created"] or time.time())
    parts = [] if ok else [error or "Noma'lum xato"]
    if waited >= 60:
        parts.append(f"Navbatda {_dur(waited)} kutdi")
    # hech kutmasdan darhol bajarilgani oynaning o'zida ko'rindi — tarixga yoziladi, lekin "yangi" deb belgilanmaydi.
    # "navbatga qo'yildi" deyilgan bo'lsa (note bor) — albatta yangi bildirishnoma
    queued = (db.q("SELECT note FROM jobs WHERE id=?", (j["id"],)) or [{}])[0].get("note")
    db.x("INSERT INTO notices(created, ok, title, text, job_id, seen) VALUES(?,?,?,?,?,?)",
         (time.time(), 1 if ok else 0, title, ". ".join(parts), j["id"], 0 if queued or waited >= 60 else 1))
    if not ok and j["kind"] == "enroll" and not CLOUD:
        print(f"[navbat] {title}: {error}", flush=True)


def expire_jobs():
    now = time.time()
    act = {t["id"]: t["active"] for t in db.q("SELECT id, active FROM terminals")}
    for j in db.q("SELECT * FROM jobs WHERE status='pending'"):
        if j["terminal_id"] not in act:
            finish_job(j, False, "Terminal dashboarddan o'chirilgan")
        elif not act[j["terminal_id"]] and j["kind"] in DURABLE:
            finish_job(j, False, "Terminal o'chirib qo'yilgan (Sozlamalar → Terminallar)")
        elif j["kind"] in DURABLE and j["created"] < now - DURABLE_TTL:
            finish_job(j, False, f"{DURABLE_TTL // 86400} kun ichida bajarilmadi — terminal yoki ofis kompyuteri "
                                 f"shuncha vaqt ulanmadi. Qayta qo'shib ko'ring" +
                       (f" (oxirgi sabab: {j['note']})" if j["note"] else ""))
        elif j["kind"] not in DURABLE and j["created"] < now - JOB_TTL:
            finish_job(j, False, "Ofis kompyuteri 30 daqiqa ichida javob bermadi. Kompyuter va dashboard "
                                 "yoqiqligini tekshirib, qayta urining.")


def wait_reason(j):
    """Navbatdagi buyruq nimani kutayotgani (foydalanuvchiga ko'rsatish uchun)."""
    if j["status"] != "pending" or _busy(j):
        return None
    st = TSTATE.get(j["terminal_id"], {})
    if CLOUD and not DEMO:
        seen = st.get("office_seen")
        if not seen or time.time() - seen > 25:
            return OFFLINE_OFFICE + (f" · oxirgi aloqa {fmt_time(datetime.fromtimestamp(seen))}" if seen else "")
        if st.get("office_term_ok") is False:
            return "Ofis kompyuteri yoqiq, lekin terminalni ko'rmayapti (terminal o'chiq yoki tarmoqda muammo)"
        return j["note"] if j["attempts"] else None
    if not st.get("connected"):
        return OFFLINE_TERM
    return j["note"] if j["attempts"] else None


def _busy(j):
    """ofis/terminal hozir aynan shu buyruqni bajaryapti"""
    return bool(j["taken"] and time.time() - j["taken"] < 120)


def job_info(jid):
    expire_jobs()
    r = db.q("SELECT * FROM jobs WHERE id=?", (jid,))
    if not r:
        return 404, {"error": "topilmadi"}
    r = r[0]
    out = {"status": r["status"], "taken": bool(r["taken"]), **json.loads(r["result"] or "{}")}
    why = wait_reason(r) if r["kind"] in DURABLE else None
    if why:
        out["reason"] = why
        if not r["note"]:   # foydalanuvchiga "navbatda qoldi" deyiladi — natijasi bildirishnoma bo'lib chiqadi
            db.x("UPDATE jobs SET note=? WHERE id=?", (why[:300], jid))
    return 200, out


def jobs_for_office(tid, token, b=None):
    rows = db.q("SELECT * FROM terminals WHERE id=?", (tid,))
    if not rows or not hmac.compare_digest(push_token(rows[0]), token):
        return 404, {"error": "topilmadi"}
    now = time.time()
    st = TSTATE.setdefault(tid, {})
    term_ok = (b or {}).get("terminal_ok") is not False   # eski ofis versiyasi buni yubormaydi
    st.update(office_seen=now, office_term_ok=term_ok)
    expire_jobs()
    out = []
    for j in db.q("SELECT id, kind, payload, taken, attempts, retry_at FROM jobs WHERE terminal_id=? AND status='pending' "
                  "ORDER BY id LIMIT 20", (tid,)):
        if (j["taken"] and now - j["taken"] < 120) or (j["retry_at"] or 0) > now:
            continue   # hozir bajarilyapti yoki yaqinda urinib ko'rilgan
        if j["kind"] in DURABLE and not term_ok:
            continue   # terminal ulanmaguncha navbatda turadi — ofis uni ko'rgan zahoti beriladi
        db.x("UPDATE jobs SET taken=?, attempts=attempts+1 WHERE id=?", (now, j["id"]))
        p = json.loads(j["payload"])
        p.pop("staff_id", None)   # xodimga bog'lash bulutda qilinadi
        p["_attempt"] = j["attempts"]
        out.append({"id": j["id"], "kind": j["kind"], "payload": p})
        if len(out) >= 5:
            break
    return 200, {"jobs": out}


def job_result(tid, token, b):
    rows = db.q("SELECT * FROM terminals WHERE id=?", (tid,))
    if not rows or not hmac.compare_digest(push_token(rows[0]), token):
        return 404, {"error": "topilmadi"}
    j = db.q("SELECT * FROM jobs WHERE id=? AND terminal_id=?", (int(b.get("id") or 0), tid))
    if not j or j[0]["status"] != "pending":
        return 200, {"ok": True}
    j = j[0]
    p = json.loads(j["payload"])
    res = b.get("result") or {}
    ok = b.get("code") == 200
    if not ok and j["kind"] in DURABLE and res.get("retry"):
        # terminalga yetib bo'lmadi — navbatda qoladi, 2 daqiqadan keyin ofisga qayta beriladi
        db.x("UPDATE jobs SET note=?, taken=NULL, retry_at=? WHERE id=?",
             (str(res.get("error") or "")[:300], time.time() + 120, j["id"]))
        return 200, {"ok": True}
    if j["kind"] == "enroll" and (ok or res.get("user_saved")):
        img = base64.b64decode(str(p["photo"]).split(",", 1)[-1]) if p.get("photo") and ok else None
        _enroll_finish(tid, p["emp"], p["name"], img, p.get("staff_id"), int(p.get("group_id") or 0))
    if j["kind"] == "delete" and ok:
        db.x("DELETE FROM term_users WHERE terminal_id=? AND emp=?", (tid, p["emp"]))
        _cache_face(tid, p["emp"], None)
    finish_job(j, ok, res.get("error"))
    return 200, {"ok": True}


def run_local_jobs():
    """Ofis/lokal nusxa: terminal ulanmagan paytda navbatga tushgan Face ID buyruqlarini terminal qaytgach bajaradi."""
    if not JOBS_LOCK.acquire(blocking=False):
        return
    try:
        expire_jobs()
        for j in db.q("SELECT * FROM jobs WHERE status='pending' ORDER BY id"):
            if j["kind"] not in DURABLE or not TSTATE.get(j["terminal_id"], {}).get("connected"):
                continue
            if (j["retry_at"] or 0) > time.time():
                continue   # yaqinda urinildi — bir daqiqa dam
            db.x("UPDATE jobs SET taken=?, attempts=attempts+1 WHERE id=?", (time.time(), j["id"]))
            p = {**json.loads(j["payload"]), "terminal_id": j["terminal_id"], "_attempt": j["attempts"]}
            fn = enroll_person if j["kind"] == "enroll" else remove_person
            try:
                code, res = fn(p, queue_ok=False)
            except Exception as e:
                code, res = 500, {"error": f"Xato: {e}"}
            if code in RETRY_CODES:
                db.x("UPDATE jobs SET note=?, taken=NULL, retry_at=? WHERE id=?",
                     (str(res.get("error") or "")[:300], time.time() + 60, j["id"]))
                continue
            print(f"[navbat] #{j['id']} ({j['kind']} ID {p.get('emp')}): {code}", flush=True)
            finish_job(j, code == 200, res.get("error"))
    finally:
        JOBS_LOCK.release()


class LocalJobs(threading.Thread):
    daemon = True

    def run(self):
        while True:
            try:
                run_local_jobs()
            except Exception as e:
                print(f"[navbat] xato: {e}", flush=True)
            time.sleep(5)


def notices_info():
    expire_jobs()
    pend = []
    for j in db.q("SELECT * FROM jobs WHERE status='pending' AND kind IN ('enroll','delete') ORDER BY id"):
        p, who, tn = _job_who(j)
        pend.append({"id": j["id"], "kind": j["kind"], "edit": bool(p.get("edit")), "emp": p.get("emp"),
                     "name": p.get("name") or "", "terminal": tn, "terminal_id": j["terminal_id"],
                     "created": fmt_time(datetime.fromtimestamp(j["created"])), "attempts": j["attempts"],
                     "by": j["by"] or "", "photo": bool(p.get("photo")), "reason": wait_reason(j),
                     "busy": _busy(j)})
    nots = db.q("SELECT n.*, j.payload LIKE ? ph FROM notices n LEFT JOIN jobs j ON j.id=n.job_id "
                "ORDER BY n.id DESC LIMIT 150", ('%"photo": "data:%',))
    for n in nots:
        n["created"] = fmt_time(datetime.fromtimestamp(n["created"]))
        n["photo"] = bool(n.pop("ph"))
    return {"now": fmt_time(now_local()), "pending": pend, "notices": nots,
            "unread": db.q("SELECT COUNT(*) n FROM notices WHERE seen=0")[0]["n"]}


def notices_brief():
    last = db.q("SELECT id, ok, title FROM notices WHERE seen=0 ORDER BY id DESC LIMIT 1")
    return {"notices_unread": db.q("SELECT COUNT(*) n FROM notices WHERE seen=0")[0]["n"],
            "notice_last": last[0] if last else None,
            "notice_max": db.q("SELECT COALESCE(MAX(id), 0) n FROM notices")[0]["n"],
            "jobs_pending": db.q("SELECT COUNT(*) n FROM jobs WHERE status='pending' AND kind IN ('enroll','delete')")[0]["n"]}


def cancel_job(b):
    j = db.q("SELECT * FROM jobs WHERE id=?", (_int(b.get("id"), 0),))
    if not j or j[0]["status"] != "pending":
        return 404, {"error": "Bu buyruq navbatda yo'q (bajarilgan yoki bekor qilingan)"}
    j = j[0]
    if _busy(j):
        return 409, {"error": "Hozir terminalga yozilyapti — bir daqiqadan keyin natijasini ko'ring"}
    db.x("UPDATE jobs SET status='cancelled', finished=? WHERE id=? AND status='pending'", (time.time(), j["id"]))
    return 200, {"ok": True}


def job_photo(jid):
    j = db.q("SELECT payload FROM jobs WHERE id=?", (jid,))
    if not j:
        return None
    ph = json.loads(j[0]["payload"] or "{}").get("photo")
    try:
        return base64.b64decode(str(ph).split(",", 1)[-1]) if ph else None
    except Exception:
        return None


def remove_person(b, queue_ok=True):
    """Terminaldan odamni (yuzi bilan) o'chiradi. Dashboarddagi eski o'tishlari qoladi."""
    try:
        tid, emp = int(b.get("terminal_id") or 0), str(b.get("emp") or "").strip()
    except ValueError:
        return 400, {"error": "Noto'g'ri so'rov"}
    if not EMP_RE.match(emp):
        return 400, {"error": "Noto'g'ri ID"}
    if queue_ok and pending_job("delete", tid, emp):
        return 409, {"error": "Bu ID ni o'chirish allaqachon navbatda turibdi"}
    name = (db.q("SELECT name FROM term_users WHERE terminal_id=? AND emp=?", (tid, emp)) or [{}])[0].get("name") or ""
    job = {"terminal_id": tid, "emp": emp, "name": name}
    if CLOUD and not DEMO:
        return queue_job("delete", tid, job, by=b.get("_by"))
    if not DEMO:
        dev = device_of(tid)
        if not dev or not TSTATE.get(tid, {}).get("connected"):
            if queue_ok:
                return queue_job("delete", tid, job, by=b.get("_by"), reason=OFFLINE_TERM)
            return 503, {"error": "Terminalga hozir ulanib bo'lmayapti"}
        try:
            st, j = _isapi_json(dev, "PUT", "/ISAPI/AccessControl/UserInfo/Delete?format=json",
                                {"UserInfoDelCond": {"EmployeeNoList": [{"employeeNo": emp}]}})
        except AuthError:
            return 403, {"error": "Terminal login/paroli noto'g'ri"}
        except Exception as e:
            if queue_ok:
                return queue_job("delete", tid, job, by=b.get("_by"), reason=f"Terminal bilan aloqa uzildi: {e}")
            return 502, {"error": f"Terminalga ulanib bo'lmadi: {e}"}
        if not _ok_isapi(st, j):
            return 400, {"error": "Terminal o'chirmadi: " + _isapi_err(j, st)}
    db.x("DELETE FROM term_users WHERE terminal_id=? AND emp=?", (tid, emp))
    _cache_face(tid, emp, None)
    return 200, {"ok": True}
