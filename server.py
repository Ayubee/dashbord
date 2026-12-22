#!/usr/bin/env python3
"""
Davomat dashboard — Hikvision Face Recognition terminallari (ISAPI) uchun.
Bir nechta terminal (masalan SKLAD, OFIS), xodimlar va terminal ID larini xodimga bog'lash.

Ishga tushirish:   python server.py          (haqiqiy terminallar bilan)
                   python server.py --demo   (terminalsiz, sinov ma'lumotlari bilan)
Qo'shimcha:        --no-browser   --port=8090

Faqat Python standart kutubxonasi ishlatiladi — hech narsa o'rnatish shart emas.
"""
import base64
import calendar
import csv
import email.utils
import hashlib
import hmac
import html
import html.parser
import http.client
import io
import queue
import json
import os
import random
import re
import secrets
import select
import socket
import sqlite3
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
import webbrowser
from datetime import date, datetime, timedelta
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit

BASE = os.path.dirname(os.path.abspath(__file__))
# Bulut (Railway va h.k.): PORT beriladi, ma'lumotlar doimiy diskka (DATA_DIR, masalan /data volume) yoziladi
CLOUD = bool(os.environ.get("PORT"))
DATA = os.environ.get("DATA_DIR") or os.path.join(BASE, "data")
PHOTOS = os.path.join(DATA, "photos")
FACES = os.path.join(DATA, "faces")
WEB = os.path.join(BASE, "web")
CONFIG_PATH = os.path.join(DATA, "config.json") if os.environ.get("DATA_DIR") else os.path.join(BASE, "config.json")

DEFAULTS = {
    "listen_host": "127.0.0.1",
    "listen_port": 8080,
    "poll_seconds": 2,
    "work_start": "09:00",
    "repeat_gap_seconds": 60,
    "max_shift_hours": 20,
    "weekly_off": [],          # haftalik dam olish kunlari: 0=Dushanba … 6=Yakshanba
    "absence_reasons": ["Kasal", "Otpusk", "Korxona ishi bo'yicha"],   # tungi smena: kirishdan keyin shu soat ichidagi chiqish — kirish kuniga yoziladi
    "backfill_days": 31,
}

DEMO = "--demo" in sys.argv
IN_ST = ("checkIn", "breakIn", "overtimeIn")
OUT_ST = ("checkOut", "breakOut", "overtimeOut")
TSTATE = {}     # terminal_id -> holat
POLLERS = {}    # terminal_id -> Poller
LOGIN_LOCK = threading.Lock()
TERM_LOCK = threading.Lock()


# ----------------------------------------------------------------- config / vaqt
def load_config():
    cfg = dict(DEFAULTS)
    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, encoding="utf-8") as f:
            cfg.update(json.load(f))
    else:
        save_config(cfg)
    return cfg


def save_config(cfg):
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)


def now_local():
    return datetime.now().astimezone()


def parse_time(s):
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=now_local().tzinfo)
    return dt


def fmt_time(dt):
    z = dt.strftime("%z")
    return dt.strftime("%Y-%m-%dT%H:%M:%S") + (z[:3] + ":" + z[3:] if z else "")


# ----------------------------------------------------------------- terminal (ISAPI + Digest auth)
class AuthError(Exception):
    pass


class Device:
    def __init__(self, host, port, user, password, timeout=10):
        self.host, self.port, self.user, self.password = host, int(port or 80), user, password
        self.timeout = timeout
        self.chal = None
        self.nc = 0
        self.lock = threading.Lock()
        self.disabled = False
        self.ok = False   # shu parol bilan kamida bir marta kirilgan (parol to'g'riligi isbotlangan)

    @staticmethod
    def _md5(s):
        return hashlib.md5(s.encode("utf-8")).hexdigest()

    def _auth(self, method, uri):
        c = self.chal
        self.nc += 1
        nc = f"{self.nc:08x}"
        cnonce = os.urandom(8).hex()
        ha1 = self._md5(f"{self.user}:{c['realm']}:{self.password}")
        ha2 = self._md5(f"{method}:{uri}")
        if "qop" in c:
            resp = self._md5(f"{ha1}:{c['nonce']}:{nc}:{cnonce}:auth:{ha2}")
            extra = f', qop=auth, nc={nc}, cnonce="{cnonce}"'
        else:
            resp = self._md5(f"{ha1}:{c['nonce']}:{ha2}")
            extra = ""
        h = (f'Digest username="{self.user}", realm="{c["realm"]}", nonce="{c["nonce"]}", '
             f'uri="{uri}", algorithm=MD5, response="{resp}"{extra}')
        if c.get("opaque"):
            h += f', opaque="{c["opaque"]}"'
        return h

    def request(self, method, path, body=None, ctype="application/json", fatal=True):
        if self.disabled:
            raise AuthError("Login yoki parol noto'g'ri")
        with self.lock:
            # Terminal bitta nonce'ni bir necha marta qabul qiladi, keyin sarlavhasiz 401 qaytaradi.
            # Shunda yangi nonce olib qayta urinamiz. Faqat YANGI nonce bilan ham 401 bo'lsa — parol xato.
            # Lekin ba'zan terminal to'g'ri parolni ham tasodifan rad etadi (yangi nonce bilan ham 401) —
            # parol oldin ishlagan bo'lsa (self.ok), biroz kutib bir necha marta qayta urinamiz.
            tries = 10 if self.ok else 3
            for attempt in range(tries):
                conn = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)
                headers = {}
                if body is not None:
                    headers["Content-Type"] = ctype
                fresh = bool(self.chal) and self.nc == 0
                if self.chal:
                    headers["Authorization"] = self._auth(method, path)
                try:
                    conn.request(method, path, body=body, headers=headers)
                    r = conn.getresponse()
                    data = r.read()
                finally:
                    conn.close()
                if r.status == 401:
                    wa = r.getheader("WWW-Authenticate") or ""
                    chal = {k: (v1 or v2) for k, v1, v2 in re.findall(r'(\w+)=(?:"([^"]*)"|([^,\s]*))', wa)}
                    self.chal = chal if "nonce" in chal else None
                    self.nc = 0
                    if not fresh and attempt < tries - 1:
                        continue
                    if self.ok and attempt < tries - 1:
                        time.sleep(0.5)
                        continue
                    print(f"[401] {self.host} {method} {path}", flush=True)
                    if fatal:
                        self.disabled = True  # terminal akkauntni bloklamasligi uchun to'xtaymiz
                    raise AuthError("Login yoki parol noto'g'ri")
                if self.chal:
                    self.ok = True
                return r.status, r.getheader("Content-Type") or "", data

    def post_json(self, path, obj, fatal=True):
        st, _, data = self.request("POST", path, json.dumps(obj).encode("utf-8"), fatal=fatal)
        return st, json.loads(data.decode("utf-8", "replace") or "{}")

    def info(self):
        st, _, data = self.request("GET", "/ISAPI/System/deviceInfo")
        if st != 200:
            raise RuntimeError(f"HTTP {st}")
        x = data.decode("utf-8", "replace")
        g = lambda tag: (re.search(f"<{tag}>(.*?)</{tag}>", x) or [None, ""])[1]
        return {"name": g("deviceName"), "model": g("model"), "serial": g("serialNumber"),
                "firmware": g("firmwareVersion"), "mac": g("macAddress")}


# ----------------------------------------------------------------- baza
class DB:
    def __init__(self, path):
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        with self.lock:
            c = self.conn
            cols = [r[1] for r in c.execute("PRAGMA table_info(events)").fetchall()]
            legacy = bool(cols) and "terminal_id" not in cols
            if legacy:
                c.execute("ALTER TABLE events RENAME TO events_old")
                c.execute("DROP INDEX IF EXISTS ev_date")
            c.executescript("""
            CREATE TABLE IF NOT EXISTS terminals(
                id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, host TEXT, port INTEGER,
                username TEXT, password TEXT, created TEXT);
            CREATE TABLE IF NOT EXISTS events(
                id INTEGER PRIMARY KEY AUTOINCREMENT, terminal_id INTEGER, serial INTEGER,
                time TEXT, date TEXT, emp TEXT, name TEXT, att_status TEXT, verify TEXT, picture_url TEXT,
                UNIQUE(terminal_id, serial));
            CREATE INDEX IF NOT EXISTS ev_date2 ON events(date, time);
            CREATE TABLE IF NOT EXISTS term_users(terminal_id INTEGER, emp TEXT, name TEXT,
                PRIMARY KEY(terminal_id, emp));
            CREATE TABLE IF NOT EXISTS staff(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, code TEXT,
                dept TEXT, created TEXT);
            CREATE TABLE IF NOT EXISTS links(terminal_id INTEGER, emp TEXT, staff_id INTEGER,
                PRIMARY KEY(terminal_id, emp));
            CREATE TABLE IF NOT EXISTS accounts(username TEXT PRIMARY KEY, salt TEXT, hash TEXT, created TEXT);
            CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, username TEXT, expires REAL);
            CREATE TABLE IF NOT EXISTS billz_days(date TEXT PRIMARY KEY, data TEXT, fetched REAL, final INTEGER);
            CREATE TABLE IF NOT EXISTS billz_stock(shop_id TEXT, pid TEXT, date TEXT, qty REAL,
                PRIMARY KEY(shop_id, pid, date));
            CREATE INDEX IF NOT EXISTS bstock_date ON billz_stock(date);
            CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, terminal_id INTEGER,
                payload TEXT, status TEXT, result TEXT, created REAL, taken REAL);
            CREATE TABLE IF NOT EXISTS term_groups(terminal_id INTEGER, group_id INTEGER, name TEXT,
                PRIMARY KEY(terminal_id, group_id));
            CREATE TABLE IF NOT EXISTS expenses(id INTEGER PRIMARY KEY, date TEXT, fund TEXT, article TEXT,
                cashbox TEXT, amount REAL, currency TEXT, comment TEXT, created TEXT, author TEXT, fetched REAL);
            CREATE INDEX IF NOT EXISTS exp_date ON expenses(date);
            CREATE TABLE IF NOT EXISTS calendar(date TEXT PRIMARY KEY, kind TEXT, name TEXT, by TEXT, at TEXT);
            CREATE TABLE IF NOT EXISTS absences(pkey TEXT, date TEXT, kind TEXT, reason TEXT, by TEXT, at TEXT,
                PRIMARY KEY(pkey, date));
            CREATE INDEX IF NOT EXISTS abs_date ON absences(date);
            CREATE TABLE IF NOT EXISTS term_log(id INTEGER PRIMARY KEY AUTOINCREMENT, terminal_id INTEGER,
                serial INTEGER, time TEXT, date TEXT, major INTEGER, minor INTEGER, picture_url TEXT, note TEXT,
                UNIQUE(terminal_id, major, serial));
            CREATE INDEX IF NOT EXISTS tlog_time ON term_log(terminal_id, time);
            CREATE TABLE IF NOT EXISTS notices(id INTEGER PRIMARY KEY AUTOINCREMENT, created REAL, ok INTEGER,
                title TEXT, text TEXT, job_id INTEGER, seen INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS sd_debt_days(date TEXT PRIMARY KEY, taken TEXT, rows INTEGER, sent TEXT);
            CREATE TABLE IF NOT EXISTS sd_debt_snap(date TEXT, oid TEXT, client_id TEXT, client TEXT, tel TEXT,
                agent TEXT, exp TEXT, currency TEXT, odate TEXT, summa REAL, debt REAL, PRIMARY KEY(date, oid));
            CREATE TABLE IF NOT EXISTS dq_meta(ckey TEXT PRIMARY KEY, name TEXT, javobgar TEXT, holat TEXT, promise TEXT,
                comment TEXT, updated TEXT, by TEXT);
            CREATE TABLE IF NOT EXISTS dq_manual(id INTEGER PRIMARY KEY AUTOINCREMENT, ckey TEXT, client TEXT, source TEXT,
                currency TEXT, odate TEXT, since TEXT, amount REAL, agent TEXT, tel TEXT, note TEXT, by TEXT, at TEXT);
            CREATE INDEX IF NOT EXISTS dqm_ckey ON dq_manual(ckey);
            CREATE TABLE IF NOT EXISTS dq_pay(id INTEGER PRIMARY KEY AUTOINCREMENT, ckey TEXT, source TEXT, currency TEXT,
                date TEXT, amount REAL, note TEXT, by TEXT, at TEXT);
            CREATE INDEX IF NOT EXISTS dqp_ckey ON dq_pay(ckey, date);
            CREATE TABLE IF NOT EXISTS dq_base(ckey TEXT, source TEXT, currency TEXT, odate TEXT, client TEXT, agent TEXT,
                tel TEXT, amount REAL, PRIMARY KEY(ckey, source, currency, odate));
            CREATE TABLE IF NOT EXISTS dq_info(k TEXT PRIMARY KEY, v TEXT);
            CREATE TABLE IF NOT EXISTS hd_staff(key TEXT PRIMARY KEY, fio TEXT, lavozim TEXT, oylik REAL, qarz REAL, tel TEXT,
                xl_oylik REAL, xl_qarz REAL, updated TEXT, by TEXT);
            CREATE TABLE IF NOT EXISTS sd_firm_snap(firm TEXT, date TEXT, fkey TEXT, currency TEXT, odate TEXT, debt REAL);
            CREATE INDEX IF NOT EXISTS sfs_fd ON sd_firm_snap(firm, date);
            CREATE TABLE IF NOT EXISTS sd_firm_days(firm TEXT, date TEXT, taken TEXT, rows INTEGER, PRIMARY KEY(firm, date));
            CREATE TABLE IF NOT EXISTS mijoz_vadalari(manba TEXT, ckey TEXT, mijoz TEXT, sana TEXT, izoh TEXT,
                kim TEXT, qachon TEXT, PRIMARY KEY(manba, ckey));
            CREATE TABLE IF NOT EXISTS mijoz_vadalari_jurnal(id INTEGER PRIMARY KEY AUTOINCREMENT, manba TEXT, ckey TEXT,
                mijoz TEXT, kim TEXT, qachon TEXT, eski TEXT, yangi TEXT);
            CREATE INDEX IF NOT EXISTS mvj_key ON mijoz_vadalari_jurnal(manba, ckey, id);
            """)
            if "admin" not in [r[1] for r in c.execute("PRAGMA table_info(accounts)")]:
                c.execute("ALTER TABLE accounts ADD COLUMN admin INTEGER NOT NULL DEFAULT 0")
            if not c.execute("SELECT 1 FROM accounts WHERE admin=1").fetchone():
                # admin hali yo'q — eng birinchi yaratilgan akkaunt admin bo'ladi
                c.execute("UPDATE accounts SET admin=1 WHERE username=(SELECT username FROM accounts "
                          "ORDER BY created, username LIMIT 1)")
            jcols = [r[1] for r in c.execute("PRAGMA table_info(jobs)")]
            for col, typ in (("attempts", "INTEGER NOT NULL DEFAULT 0"), ("note", "TEXT"), ("by", "TEXT"),
                             ("finished", "REAL"), ("retry_at", "REAL")):   # navbat: urinishlar soni, nima kutilyapti, kim qo'shgan
                if col not in jcols:
                    c.execute(f"ALTER TABLE jobs ADD COLUMN {col} {typ}")
            tcols = [r[1] for r in c.execute("PRAGMA table_info(terminals)")]
            if "active" not in tcols:
                # o'chirib qo'yilgan terminal: tarixi qoladi, lekin server unga ulanmaydi
                c.execute("ALTER TABLE terminals ADD COLUMN active INTEGER NOT NULL DEFAULT 1")
            mcols = [r[1] for r in c.execute("PRAGMA table_info(dq_meta)")]
            if "srok" not in [r[1] for r in c.execute("PRAGMA table_info(sd_debt_snap)")]:
                c.execute("ALTER TABLE sd_debt_snap ADD COLUMN srok TEXT")     # to'lov muddati (o'tgan kun ko'rinishi uchun)
            if "agent" not in mcols:
                # qo'lda o'zgartirilgan agent (bo'sh — SalesDoc/Excel'dagi agent)
                c.execute("ALTER TABLE dq_meta ADD COLUMN agent TEXT")
            if "xl_jav" not in mcols:
                # Excel'da oxirgi marta yozilgan qiymat: Excel'da o'zgarmagan bo'lsa, dashboard'da kiritilgani qoladi
                for col in ("xl_jav", "xl_hol", "xl_prom"):
                    c.execute(f"ALTER TABLE dq_meta ADD COLUMN {col} TEXT")
                # oxirgi Excel yuklashda yozilgan qatorlar (vaqti yuklash vaqtiga teng) — Excel'niki; keyin dashboard'da
                # o'zgartirilganlari (vaqti boshqa) — qo'lda kiritilgan deb himoyalanadi
                c.execute("UPDATE dq_meta SET xl_jav=javobgar, xl_hol=holat, xl_prom=promise "
                          "WHERE updated IN (SELECT v FROM dq_info WHERE k IN ('at', 'upd_at'))")
            if "dept_id" not in [r[1] for r in c.execute("PRAGMA table_info(term_users)")]:
                c.execute("ALTER TABLE term_users ADD COLUMN dept_id INTEGER")  # terminaldagi departament
            for col in ("mac", "serial"):  # IP o'zgarsa terminalni tarmoqdan shu bo'yicha topamiz
                if col not in tcols:
                    c.execute(f"ALTER TABLE terminals ADD COLUMN {col} TEXT")
            ecols = [r[1] for r in c.execute("PRAGMA table_info(events)")]
            # holatni qo'lda tuzatish (terminaldagi asl yozuv o'zgarmaydi); added_by — o'tishning o'zi dashboarddan qo'lda qo'shilgan
            for col in ("manual_kind", "manual_by", "manual_at", "added_by"):
                if col not in ecols:
                    c.execute(f"ALTER TABLE events ADD COLUMN {col} TEXT")
            if legacy:
                # eski (bitta terminalli) bazani ko'chirish: hamma eski o'tishlar 1-terminalga tegishli
                c.execute("INSERT INTO events(id, terminal_id, serial, time, date, emp, name, att_status, verify, "
                          "picture_url) SELECT id, 1, serial, time, date, emp, name, att_status, verify, picture_url "
                          "FROM events_old")
                c.execute("DROP TABLE events_old")
                if c.execute("SELECT name FROM sqlite_master WHERE name='users'").fetchone():
                    c.execute("INSERT OR IGNORE INTO term_users(terminal_id, emp, name) SELECT 1, emp, name FROM users")
                    c.execute("DROP TABLE users")
                for f in os.listdir(PHOTOS):
                    if re.fullmatch(r"\d+\.jpg", f):
                        os.replace(os.path.join(PHOTOS, f), os.path.join(PHOTOS, "1_" + f))
                for f in os.listdir(FACES):
                    os.remove(os.path.join(FACES, f))
                print("Baza yangi formatga ko'chirildi (eski o'tishlar 1-terminalga biriktirildi).")
            c.commit()

    def q(self, sql, args=()):
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    def x(self, sql, args=()):
        with self.lock:
            cur = self.conn.execute(sql, args)
            self.conn.commit()
            return cur.lastrowid

    def n(self, sql, args=()):
        """o'zgargan qatorlar soni (shartli UPDATE ikki oqimda ikki marta bajarilmasin)"""
        with self.lock:
            cur = self.conn.execute(sql, args)
            self.conn.commit()
            return cur.rowcount


db = None
CFG = None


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


# ----------------------------------------------------------------- shaxs aniqlash (terminal ID -> xodim)
def make_ctx():
    return {
        "staff": {s["id"]: s for s in db.q("SELECT id, name, code, dept FROM staff")},
        "links": {(l["terminal_id"], l["emp"]): l["staff_id"] for l in db.q("SELECT * FROM links")},
        "tusers": {(u["terminal_id"], u["emp"]): u["name"] for u in db.q("SELECT * FROM term_users")},
        "tnames": term_names(),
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


def person_of(tid, emp, ctx, ev_name=""):
    sid = ctx["links"].get((tid, emp))
    s = ctx["staff"].get(sid)
    if s:
        return {"key": f"s{sid}", "name": s["name"], "code": s["code"] or "", "dept": dept_of(sid, ctx), "linked": True}
    return {"key": f"t{tid}-{emp}", "name": ctx["tusers"].get((tid, emp)) or ev_name or "",
            "code": f"{ctx['tnames'].get(tid, '?')} · ID {emp}", "dept": ctx["tdept"].get((tid, emp), ""),
            "linked": False}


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
        out[f"s{sid}"] = {"key": f"s{sid}", "name": s["name"], "code": s["code"] or "", "dept": s["dept"] or "",
                          "linked": True}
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


# ----------------------------------------------------------------- Telegram xabarnomalari
TG_HOST = "api.telegram.org"
TG_Q = queue.Queue()
TG_STATE = {"sent": 0, "last_ok": None, "last_error": None}
TOKEN_RE = re.compile(r"^\d{5,15}:[\w-]{30,60}$")
CHAT_RE = re.compile(r"^(-?\d{3,20}|@\w{4,64})$")


def tg_cfg():
    c = {"enabled": False, "token": "", "bot": "", "chats": [], "terminals": [], "skip_repeat": True, "alerts": True,
         "sd_debt": True, "sd_debt_time": "21:00"}
    c.update(CFG.get("telegram") or {})
    return c


class TgError(Exception):
    pass


def tg_call(token, method, fields=None, files=None, timeout=25):
    """Bot API so'rovi (multipart). Xato bo'lsa Telegram javobini qaytaradi; tarmoq xatosida TgError."""
    b = uuid.uuid4().hex
    parts = [f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode("utf-8")
             for k, v in (fields or {}).items()]
    for k, (fname, data, ctype) in (files or {}).items():
        parts.append(f'--{b}\r\nContent-Disposition: form-data; name="{k}"; filename="{fname}"\r\n'
                     f'Content-Type: {ctype}\r\n\r\n'.encode() + data + b"\r\n")
    if parts:
        body, hdr = b"".join(parts) + f"--{b}--\r\n".encode(), {"Content-Type": f"multipart/form-data; boundary={b}"}
    else:
        body, hdr = b"", {"Content-Length": "0"}
    try:
        conn = http.client.HTTPSConnection(TG_HOST, timeout=timeout)
        try:
            conn.request("POST", f"/bot{token}/{method}", body, hdr)
            r = conn.getresponse()
            raw = r.read()
        finally:
            conn.close()
    except Exception as e:
        raise TgError(f"Telegram serveriga ulanib bo'lmadi ({type(e).__name__}). Internetni tekshiring.")
    try:
        return json.loads(raw.decode("utf-8"))
    except Exception:
        return {"ok": False, "error_code": r.status, "description": f"HTTP {r.status}"}


def tg_send(token, chat, text, photo=None):
    """Bitta chatga yuborish. (ok, xato_matni, yangi_chat_id)"""
    new_chat = None
    for _ in range(4):
        if photo:
            j = tg_call(token, "sendPhoto", {"chat_id": chat, "caption": text, "parse_mode": "HTML"},
                        {"photo": ("photo.jpg", photo, "image/jpeg")})
        else:
            j = tg_call(token, "sendMessage", {"chat_id": chat, "text": text, "parse_mode": "HTML"})
        if j.get("ok"):
            return True, None, new_chat
        prm = j.get("parameters") or {}
        if prm.get("migrate_to_chat_id"):          # guruh supergroup ga aylangan
            chat = new_chat = str(prm["migrate_to_chat_id"])
            continue
        if j.get("error_code") == 429 and prm.get("retry_after"):
            time.sleep(min(int(prm["retry_after"]), 60) + 1)
            continue
        if photo and j.get("error_code") == 400 and "photo" in str(j.get("description", "")).lower():
            photo = None                            # rasm qabul qilinmadi — matn bilan yuboramiz
            continue
        return False, j.get("description") or f"xato {j.get('error_code')}", new_chat
    return False, "Telegram javob bermadi", new_chat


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
    for ch in c["chats"]:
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
            chats.append({"id": cid, "title": str(ch.get("title") or cid)[:80]})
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


# ----------------------------------------------------------------- BILLZ (savdo tizimi) ulanishi
BILLZ_HOST = "api-admin.billz.ai"
BILLZ_AUTH = {"token": None, "at": 0, "secret": None}
BILLZ_LOCK = threading.Lock()


class BillzError(Exception):
    pass


def billz_cfg():
    c = {"secret": "", "company": "", "connected_at": None}
    c.update(CFG.get("billz") or {})
    return c


def _billz_http(method, path, body=None, token=None, timeout=30):
    hdr = {"Accept": "application/json"}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        hdr["Content-Type"] = "application/json"
    if token:
        hdr["Authorization"] = f"Bearer {token}"
    try:
        conn = http.client.HTTPSConnection(BILLZ_HOST, timeout=timeout)
        try:
            conn.request(method, path, data, hdr)
            r = conn.getresponse()
            raw = r.read()
        finally:
            conn.close()
    except Exception as e:
        raise BillzError(f"BILLZ serveriga ulanib bo'lmadi ({type(e).__name__}). Internetni tekshiring.")
    try:
        j = json.loads(raw.decode("utf-8")) if raw else {}
    except Exception:
        j = {"raw": raw[:300].decode("utf-8", "ignore")}
    return r.status, j


def billz_login(secret):
    st, j = _billz_http("POST", "/v1/auth/login", {"secret_token": secret})
    d = j.get("data") if isinstance(j, dict) else None
    if st != 200 or not d or not d.get("access_token"):
        msg = (j.get("message") or j.get("error") or "") if isinstance(j, dict) else ""
        raise BillzError("BILLZ kalitni qabul qilmadi" + (f": {msg}" if msg else ". Kalitni to'liq nusxalaganingizni tekshiring."))
    return d


def billz_token(force=False):
    secret = billz_cfg()["secret"]
    if not secret:
        raise BillzError("BILLZ ulanmagan. Sozlamalar → BILLZ bo'limida kalitni kiriting.")
    with BILLZ_LOCK:
        if force or BILLZ_AUTH["secret"] != secret or not BILLZ_AUTH["token"] or time.time() - BILLZ_AUTH["at"] > 3000:
            d = billz_login(secret)
            BILLZ_AUTH.update(token=d["access_token"], at=time.time(), secret=secret)
        return BILLZ_AUTH["token"]


def billz_get(path, params=None):
    """GET so'rov; token eskirgan bo'lsa bir marta yangilaydi. (status, json)"""
    q = ""
    if params:
        from urllib.parse import urlencode
        q = ("&" if "?" in path else "?") + urlencode({k: v for k, v in params.items() if v is not None}, doseq=True)
    st, j = _billz_http("GET", path + q, token=billz_token())
    if st == 401:
        st, j = _billz_http("GET", path + q, token=billz_token(force=True))
    return st, j


def billz_post(path, body):
    st, j = _billz_http("POST", path, body, token=billz_token())
    if st == 401:
        st, j = _billz_http("POST", path, body, token=billz_token(force=True))
    return st, j


BILLZ_CACHE = {}


def billz_cached(key, fn, ttl=60):
    hit = BILLZ_CACHE.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    v = fn()
    BILLZ_CACHE[key] = (time.time(), v)
    return v


def _ok(st, j, what):
    if st != 200 or not isinstance(j, dict):
        msg = (j.get("message") or j.get("error")) if isinstance(j, dict) else ""
        raise BillzError(f"BILLZ {what} ma'lumotini bermadi (HTTP {st}{': ' + str(msg) if msg else ''})")
    return j


def _norm_name(s):
    s = (s or "").lower().replace("ʻ", "").replace("'", "").replace("`", "").replace("ʼ", "")
    return " ".join(sorted(re.findall(r"\w+", s)))


def billz_company_id():
    """Kompaniya ID (cheklar qidiruvi uchun kerak) — mijozlar ro'yxatidan olinadi va saqlanadi."""
    c = billz_cfg()
    if c.get("company_id"):
        return c["company_id"]
    j = _ok(*billz_get("/v1/customers-list", {"limit": 1, "page": 1}), "mijozlar")
    cid = ((j.get("customers") or [{}])[0]).get("company_id") or ""
    if cid:
        CFG["billz"] = {**c, "company_id": cid}
        save_config(CFG)
    return cid


def _fetch_orders(d):
    cid = billz_company_id()
    orders, page = [], 1
    while page <= 60:
        j = _ok(*billz_get("/v3/order-search", {"company_id": cid, "start_date": d, "end_date": d, "page": page,
                                                "limit": 500, "epos_flag": 0, "only_deleted": "false"}), "savdo")
        batch = [o for g in (j.get("orders_sorted_by_date_list") or []) for o in (g.get("orders") or [])]
        orders += batch
        if not batch or len(orders) >= (j.get("count") or 0):
            break
        page += 1
    return orders


AGG_V = 2
PAY_NAMES = {"наличные": "Naqd", "naqd": "Naqd", "cash": "Naqd", "uzcard": "Uzcard", "humo": "Humo",
             "clic": "Click", "click": "Click", "payme": "Payme"}


def _pay_name(n):
    return PAY_NAMES.get((n or "").strip().lower(), n or "—")


def _agg_new(d=None):
    a = {"total": 0, "checks": 0, "refunds": 0, "exchanges": 0, "items": 0, "hours": [0] * 24,
         "shops": {}, "payments": {}, "sellers": {}, "products": {}}
    if d:
        a.update(date=d, v=AGG_V, by_shop={}, pq={}, pn={}, rets=[], sid={}, pc={}, pairs={})
    return a


def _agg_day(d, orders):
    top = _agg_new(d)
    for o in orders:
        od = o.get("order_detail") or {}
        shop = (od.get("shop") or {}).get("name") or "—"
        for a in (top, top["by_shop"].setdefault(shop, _agg_new())):
            _agg_order(a, o, od, shop)
        _agg_detail(top, o, od, shop)
    return top


def _agg_detail(top, o, od, shop):
    """Excel uchun: do'kon × tovar bo'yicha sotilgan/qaytgan dona va summa, qaytarishlar ro'yxati."""
    pq = top.setdefault("pq", {}).setdefault(shop, {})
    pn, rets = top.setdefault("pn", {}), top.setdefault("rets", [])
    if od.get("shop_id"):
        top.setdefault("sid", {})[shop] = od["shop_id"]
    ts = o.get("display_sold_at") or od.get("created_at") or o.get("created_at") or ""
    basket = set()
    for it in od.get("order_items") or []:
        pr = it.get("product") or {}
        pid = it.get("product_id") or pr.get("id")
        if not pid:
            continue
        if pid not in pn:
            cat = pr.get("category_name") or " / ".join(c.get("name") or "" for c in (pr.get("categories") or [])
                                                        if isinstance(c, dict))
            pn[pid] = [pr.get("name") or it.get("name") or "—", pr.get("sku") or it.get("sku") or "",
                       pr.get("barcode") or it.get("barcode") or "", cat]
        itp = it.get("total_price") or 0
        cur = pq.setdefault(pid, [0, 0, 0, 0])      # sotildi dona, summa, qaytdi dona, summa
        if it.get("is_returned") or o.get("order_type") == "RETURN" or itp < 0:
            q = it.get("returned_measurement_value") or it.get("measurement_value") or 0
            cur[2] += q
            cur[3] += -itp
            sellers = (", ".join(s.get("seller", {}).get("name") or "" for s in it.get("sellers") or [])
                       or (od.get("user") or {}).get("name") or "")
            rets.append([ts, shop, pid, q, -itp, sellers, o.get("order_number") or ""])
        else:
            cur[0] += it.get("measurement_value") or 0
            cur[1] += itp
            basket.add(pid)
    # birga sotiladigan tovarlar: har chekdagi tovar juftliklari (juda katta cheklar hisobga olinmaydi)
    if o.get("order_type") != "RETURN" and basket:
        pc, pairs = top.setdefault("pc", {}).setdefault(shop, {}), top.setdefault("pairs", {}).setdefault(shop, {})
        for pid in basket:
            pc[pid] = pc.get(pid, 0) + 1
        if 2 <= len(basket) <= 25:
            b = sorted(str(x) for x in basket)
            for i in range(len(b)):
                for k in range(i + 1, len(b)):
                    key = b[i] + "|" + b[k]
                    pairs[key] = pairs.get(key, 0) + 1


def _agg_order(a, o, od, shop):
    typ = o.get("order_type") or ""
    tp = od.get("total_price") or 0
    a["total"] += tp
    if typ == "SALE":
        a["checks"] += 1
    elif typ == "RETURN":
        a["refunds"] += 1
    elif typ == "EXCHANGE":
        a["exchanges"] += 1
    ts = o.get("display_sold_at") or od.get("created_at") or o.get("created_at") or ""
    if len(ts) >= 13 and ts[11:13].isdigit():
        a["hours"][int(ts[11:13]) % 24] += tp
    a["shops"][shop] = a["shops"].get(shop, 0) + tp
    for p in od.get("order_payments") or []:
        n = _pay_name((p.get("company_payment_type") or {}).get("name"))
        a["payments"][n] = a["payments"].get(n, 0) + (p.get("paid_amount") or 0) - (p.get("returned_amount") or 0)
    debt = (o.get("debt") or {}).get("amount") or 0 if isinstance(o.get("debt"), dict) else 0
    if debt:
        a["payments"]["Qarz"] = a["payments"].get("Qarz", 0) + debt
    for it in od.get("order_items") or []:
        itp = it.get("total_price") or 0
        mv = it.get("measurement_value") or 0
        sellers = [s.get("seller", {}).get("name") or "" for s in it.get("sellers") or []] or \
            [(od.get("user") or {}).get("name") or "—"]
        for sname in sellers:
            a["sellers"][sname or "—"] = a["sellers"].get(sname or "—", 0) + itp / len(sellers)
        pr = it.get("product") or {}
        pid = it.get("product_id") or pr.get("id") or pr.get("name")
        if pid:
            cur = a["products"].setdefault(pid, [pr.get("name") or it.get("name") or "—", 0, 0])
            cur[1] += -(it.get("returned_measurement_value") or mv) if itp < 0 else mv   # qaytarishda dona returned_* da
            cur[2] += itp
        if itp > 0:
            a["items"] += mv


DAY_LOCK = threading.Lock()


def billz_day(d, need=None):
    """Bir kunlik savdo yig'indisi. O'tgan kunlar bazada saqlanadi, bugungisi har daqiqada yangilanadi.
    need — bazadagi eski nusxada bo'lmasligi mumkin bo'lgan kalit (masalan "pq"): yo'q bo'lsa qayta yuklanadi."""
    today = now_local().strftime("%Y-%m-%d")
    if d > today:
        return _agg_day(d, [])
    r = db.q("SELECT data, fetched, final FROM billz_days WHERE date=?", (d,))
    if r and (r[0]["final"] or time.time() - r[0]["fetched"] < 60):
        a = json.loads(r[0]["data"])
        if a.get("v", 1) >= AGG_V and (not need or need in a):
            return a
    a = _agg_day(d, _fetch_orders(d))
    final = 1 if d < today and now_local().hour >= 1 else 0     # o'tgan kun — endi o'zgarmaydi
    db.x("INSERT OR REPLACE INTO billz_days(date, data, fetched, final) VALUES(?,?,?,?)",
         (d, json.dumps(a, ensure_ascii=False), time.time(), final))
    return a


def sales_report(d1, d2, shop=None):
    one_day = d1 == d2
    days = []
    x = datetime.fromisoformat(d1)
    while x.strftime("%Y-%m-%d") <= d2 and len(days) < 62:
        days.append(x.strftime("%Y-%m-%d"))
        x += timedelta(days=1)
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(4) as ex:
        full = list(ex.map(billz_day, days))
    sd = {}
    for a in full:
        for name, b in (a.get("by_shop") or {}).items():
            x = sd.setdefault(name, {"name": name, "total": 0, "checks": 0, "refunds": 0, "items": 0, "payments": {},
                                     "days": {}})
            for k in ("total", "checks", "refunds", "items"):
                x[k] += b[k]
            for k, v in b["payments"].items():
                x["payments"][k] = x["payments"].get(k, 0) + v
            x["days"][a["date"]] = b["total"]
    shops_detail = sorted(sd.values(), key=lambda x: -x["total"])
    for x in shops_detail:
        x["series"] = [{"t": d, "v": x["days"].get(d, 0)} for d in days]
        del x["days"]
        x["payments"] = [{"name": k, "total": v} for k, v in sorted(x["payments"].items(), key=lambda kv: -kv[1])]
    if shop:
        aggs = [{**_agg_new(), **((a.get("by_shop") or {}).get(shop) or {}), "date": a["date"]} for a in full]
    else:
        aggs = full
    total = sum(a["total"] for a in aggs)
    merge = lambda key: {k: sum(a[key].get(k, 0) for a in aggs) for a2 in aggs for k in a2[key]}
    shops, payments, sellers_sum = merge("shops"), merge("payments"), merge("sellers")
    prods = {}
    for a in aggs:
        for pid, (name, q, s) in a["products"].items():
            cur = prods.setdefault(pid, [name, 0, 0])
            cur[1] += q
            cur[2] += s
    if one_day:
        series = [{"t": f"{d1} {h:02d}:00:00", "v": v} for h, v in enumerate(aggs[0]["hours"])]
    else:
        series = [{"t": f"{a['date']} 00:00:00", "v": a["total"]} for a in aggs]
    # sotuvchilar + davomat
    links = billz_cfg().get("sellers") or {}
    ctx = make_ctx()
    staff_by_norm = {_norm_name(s["name"]): sid for sid, s in ctx["staff"].items()}
    att = {}
    wg = work_groups(days[0], days[-1], ctx) if days else {}
    cal = cal_days(days[0], days[-1]) if days else {}
    for d in days:
        if d > now_local().strftime("%Y-%m-%d"):
            break
        for r in day_summary(d, None, ctx, wg.get(d, {}), cal, {})["rows"]:
            a = att.setdefault(r["key"], {"days": 0, "worked": 0, "late_days": 0})
            a["days"] += 1
            a["worked"] += r["worked_min"]
            a["late_days"] += 1 if r["late_min"] > 0 else 0
            if one_day:
                a.update(first_in=r["first_in"], last_out=r["last_out"], inside=r["inside"], late=r["late_min"],
                         first_term=r["first_term"])
    sellers = []
    for name, tot in sorted(sellers_sum.items(), key=lambda kv: -kv[1]):
        if abs(tot) < 1:
            continue
        sid = links.get(name)
        if sid is None:
            sid = staff_by_norm.get(_norm_name(name))
        sid = sid if sid in ctx["staff"] else None
        sellers.append({"name": name, "total": tot, "share": tot / total if total else 0,
                        "staff_id": sid, "staff_name": ctx["staff"][sid]["name"] if sid else None,
                        "auto": sid is not None and name not in links, "att": att.get(f"s{sid}") if sid else None})
    top = sorted(prods.values(), key=lambda p: -p[2])[:15]
    return {"connected": True, "from": d1, "to": d2, "one_day": one_day, "total": total,
            "checks": sum(a["checks"] for a in aggs), "items": sum(a["items"] for a in aggs),
            "refunds": sum(a["refunds"] for a in aggs), "exchanges": sum(a["exchanges"] for a in aggs),
            "series": series,
            "shops": [{"name": k, "total": v} for k, v in sorted(shops.items(), key=lambda kv: -kv[1])],
            "payments": [{"name": k, "total": v} for k, v in sorted(payments.items(), key=lambda kv: -kv[1])],
            "sellers": sellers,
            "products": [{"name": n, "qty": q, "total": s} for n, q, s in top],
            "shop": shop, "shops_detail": shops_detail,
            "staff": [{"id": sid, "name": s["name"]} for sid, s in sorted(ctx["staff"].items(), key=lambda kv: kv[1]["name"])],
            "fetched": fmt_time(now_local())}


# ---------------------------------------------------------- savdo: taqqoslash, reja, prognoz
SUM_KEYS = ("total", "checks", "items", "refunds", "exchanges")


def _days_list(d1, d2, cap=62):
    out, x = [], datetime.fromisoformat(d1)
    while x.strftime("%Y-%m-%d") <= d2 and len(out) < cap:
        out.append(x.strftime("%Y-%m-%d"))
        x += timedelta(days=1)
    return out


def _billz_days(days):
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(4) as ex:
        return list(ex.map(billz_day, days))


def _hours_share(hours, now):
    """Kunning shu vaqtigacha bo'lgan qismi (soatlar bo'yicha savdo): 0..1"""
    tot = sum(hours or [])
    if not tot:
        return None
    h = now.hour
    return max(0.0, min(1.0, (sum(hours[:h]) + hours[h] * now.minute / 60) / tot))


def _cut(a, f):
    """Kun yig'indisini f ulushga kesadi (bugun hali tugamagan — taqqoslanadigan kun ham shu vaqtgacha olinadi)."""
    return {**a, **{k: a.get(k, 0) * f for k in SUM_KEYS}}


def _sum_aggs(aggs, shop=None, cut_last=None):
    s = {k: 0 for k in SUM_KEYS}
    shops = {}
    for i, a in enumerate(aggs):
        last = i == len(aggs) - 1 and cut_last is not None
        part = (a.get("by_shop") or {}).get(shop) or {} if shop else a
        if last:
            f = _hours_share(part.get("hours"), cut_last)
            part = _cut(part, 1.0 if f is None else f)
        for k in SUM_KEYS:
            s[k] += part.get(k, 0)
        if not shop:
            for name, b in (a.get("by_shop") or {}).items():
                if last:
                    f = _hours_share(b.get("hours"), cut_last)
                    b = _cut(b, 1.0 if f is None else f)
                shops[name] = shops.get(name, 0) + b.get("total", 0)
    s["shops"] = shops
    return s


def _prev_period(d1, d2):
    a, b = date.fromisoformat(d1), date.fromisoformat(d2)
    n = (b - a).days + 1
    today = now_local().date()
    if n > 1 and a.day == 1 and (a.year, a.month) == (b.year, b.month):
        pend = a - timedelta(days=1)                     # oy boshidan — o'tgan oyning xuddi shu kunlari
        pa = pend.replace(day=1)
        pb = pa.replace(day=min(b.day, pend.day))
        full = b.day == calendar.monthrange(b.year, b.month)[1]
        lbl = "o'tgan oyga nisbatan" if full else "o'tgan oyning shu kunlariga nisbatan"
    else:
        pa, pb = a - timedelta(days=n), b - timedelta(days=n)
        if n == 1:
            lbl = "kechaga nisbatan" if a == today else "oldingi kunga nisbatan"
        else:
            lbl = f"oldingi {n} kunga nisbatan"
    return pa.isoformat(), pb.isoformat(), lbl


def sales_compare(d1, d2, shop=None):
    """Tanlangan davrni oldingi shunday davr bilan solishtirish. Bugun hali tugamagan bo'lsa,
    taqqoslanadigan oxirgi kun ham xuddi shu soatgacha olinadi (adolatli bo'lishi uchun)."""
    now = now_local()
    today = now.strftime("%Y-%m-%d")
    pa, pb, lbl = _prev_period(d1, d2)
    live = d2 >= today
    prev = _sum_aggs(_billz_days(_days_list(pa, pb)), shop, cut_last=now if live else None)
    out = {"label": lbl + (" (shu vaqtgacha)" if live and d1 == d2 else ""), "from": pa, "to": pb, "prev": prev}
    if d1 == d2:                                         # bitta kun — o'tgan haftaning shu kuni ham
        w = (date.fromisoformat(d1) - timedelta(days=7)).isoformat()
        out["week"] = {"date": w, **_sum_aggs(_billz_days([w]), shop, cut_last=now if live else None)}
    return out


def plans_cfg():
    return CFG.get("sales_plans") or {}


def plan_for(month):
    """Shu oy rejasi; kiritilmagan bo'lsa — eng yaqin oldingi oyniki (bir marta kiritsangiz, keyingi oylarga ham o'tadi)."""
    p = plans_cfg()
    if month in p:                                       # ataylab bo'shatilgan oy ({}) ham shu oyniki hisoblanadi
        return p[month], month
    older = sorted(m for m in p if m < month and p[m])
    return (p[older[-1]], older[-1]) if older else ({}, None)


def sales_plan(month, shop=None):
    now = now_local()
    today = now.date()
    y, m = map(int, month.split("-"))
    ndays = calendar.monthrange(y, m)[1]
    first, last = date(y, m, 1), date(y, m, ndays)
    plan, src = plan_for(month)
    out = {"month": month, "days": ndays, "plan": plan, "plan_from": src, "state": "past" if last < today else
           "future" if first > today else "current"}
    if out["state"] == "future":
        out.update(actual=0, shops={}, elapsed=0, forecast=None)
    else:
        end = min(last, today)
        aggs = _billz_days(_days_list(first.isoformat(), end.isoformat()))
        s = _sum_aggs(aggs, shop)
        elapsed = float(ndays)
        if out["state"] == "current":
            # bugun kunning qancha qismi o'tdi — oxirgi kunlardagi soatlar bo'yicha savdo taqsimotidan
            hist = [a for a in aggs[:-1]][-14:]
            if len(hist) < 3:
                hist = _billz_days(_days_list((today - timedelta(days=7)).isoformat(), (today - timedelta(days=1)).isoformat()))
            prof = [0] * 24
            for a in hist:
                part = ((a.get("by_shop") or {}).get(shop) or {}) if shop else a
                for h, v in enumerate(part.get("hours") or []):
                    prof[h] += v
            f = _hours_share(prof, now)
            elapsed = today.day - 1 + (f if f is not None else (now.hour * 60 + now.minute) / 1440)
        k = ndays / elapsed if elapsed > 0.05 else None
        out.update(actual=s["total"], shops=s["shops"], elapsed=round(elapsed, 3),
                   forecast=s["total"] * k if k else None,
                   shop_forecast={n: v * k for n, v in s["shops"].items()} if k else {})
    names = set(out["shops"]) | {n for n in plan if n}
    try:
        st, j = billz_cached(("shoplist",), lambda: billz_get("/v1/shop", {"limit": 100}), ttl=3600)
        names |= {x.get("name") for x in ((j.get("shops") or []) if isinstance(j, dict) else []) if x.get("name")}
    except BillzError:
        pass
    out["shop_names"] = sorted(names)
    out["shop"] = shop
    return out


def sales_plan_save(b):
    month = str(b.get("month") or "")
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
        return 400, {"error": "Oy noto'g'ri"}
    clean = {}
    for k, v in (b.get("plan") or {}).items():
        k = str(k).strip()[:100]
        try:
            v = float(str(v).replace(" ", "").replace(",", ".") or 0)
        except ValueError:
            return 400, {"error": f"Reja summasi noto'g'ri: {k or 'umumiy'}"}
        if v < 0 or v > 1e15:
            return 400, {"error": f"Reja summasi noto'g'ri: {k or 'umumiy'}"}
        if v:
            clean[k] = round(v)
    p = dict(plans_cfg())
    p[month] = clean
    CFG["sales_plans"] = p
    save_config(CFG)
    return 200, {"ok": True}


# ---------------------------------------------------------- savdo: Excel eksport (kunlik tovarlar, qoldiq, qaytarish)
def xlsx_bytes(sheets):
    """Kutubxonasiz .xlsx. sheets = [(nom, [(sarlavha, tur, kenglik)], qatorlar)].
    tur: s — matn, n — son, m — pul (#,##0), u — pul kasr bilan (#,##0.00), d — sana ("YYYY-MM-DD"). Qiymat (qiymat, "red") bo'lsa — qizil fon.
    Varaqqa 4-element berilsa (nom, ustunlar, qatorlar, jami_qatorlar) — jadval ostida bitta bo'sh qatordan keyin
    qalin "Jami" qatorlari yoziladi (filtr va saralashga kirmaydi)."""
    import zipfile
    bad = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
    esc = lambda v: bad.sub("", str(v)).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    def col(i):
        s = ""
        i += 1
        while i:
            i, r = divmod(i - 1, 26)
            s = chr(65 + r) + s
        return s
    style = {"s": 0, "n": 0, "m": 2, "d": 3, "u": 12}
    red = {"s": 4, "n": 5, "m": 6, "d": 7, "u": 13}
    names, used = [], set()
    for nm, *_ in sheets:
        nm = re.sub(r"[\[\]:*?/\\]", " ", nm)[:31] or "Varaq"
        while nm in used:
            nm = nm[:28] + f"_{len(used)}"
        used.add(nm)
        names.append(nm)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                   '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
                   + "".join(f'<Override PartName="/xl/worksheets/sheet{i + 1}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                             for i in range(len(sheets))) + '</Types>')
        z.writestr("_rels/.rels",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
                   '</Relationships>')
        z.writestr("xl/workbook.xml",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                   'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
                   + "".join(f'<sheet name="{esc(n)}" sheetId="{i + 1}" r:id="rId{i + 1}"/>' for i, n in enumerate(names))
                   + '</sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   + "".join(f'<Relationship Id="rId{i + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i + 1}.xml"/>'
                             for i in range(len(sheets)))
                   + f'<Relationship Id="rId{len(sheets) + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
                   '</Relationships>')
        def xf(fmt, fill=0, font=0, wrap=False):
            a = f'<xf numFmtId="{fmt}" fontId="{font}" fillId="{fill}" borderId="0" xfId="0"'
            a += ' applyNumberFormat="1"' if fmt else ""
            a += ' applyFill="1"' if fill else ""
            a += ' applyFont="1"' if font else ""
            return a + (' applyAlignment="1"><alignment wrapText="1" vertical="center"/></xf>' if wrap else "/>")
        z.writestr("xl/styles.xml",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                   '<numFmts count="1"><numFmt numFmtId="164" formatCode="dd.mm.yyyy"/></numFmts>'
                   '<fonts count="3"><font><sz val="11"/><name val="Calibri"/></font>'
                   '<font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="Calibri"/></font>'
                   '<font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
                   '<fills count="4"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>'
                   '<fill><patternFill patternType="solid"><fgColor rgb="FF2F5597"/><bgColor indexed="64"/></patternFill></fill>'
                   '<fill><patternFill patternType="solid"><fgColor rgb="FFFFD7D7"/><bgColor indexed="64"/></patternFill></fill></fills>'
                   '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
                   '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
                   '<cellXfs count="15">' + xf(0) + xf(0, 2, 1, True) + xf(3) + xf(164)
                   + xf(0, 3) + xf(0, 3) + xf(3, 3) + xf(164, 3) + xf(0, 0, 0, True)
                   + xf(0, 0, 2) + xf(3, 0, 2) + xf(164, 0, 2) + xf(4) + xf(4, 3) + xf(4, 0, 2) + '</cellXfs>'
                   '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
                   '</styleSheet>')
        base = date(1899, 12, 30)
        bold = {"s": 9, "n": 9, "m": 10, "d": 11, "u": 14}
        for i, (nm, cols, rows, *foot) in enumerate(sheets):
            foot = foot[0] if foot else []
            out = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                   '<sheetViews><sheetView workbookViewId="0">'
                   + ('<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>' if rows else "")
                   + '</sheetView></sheetViews><cols>'
                   + "".join(f'<col min="{k + 1}" max="{k + 1}" width="{w}" customWidth="1"/>' for k, (_, _, w) in enumerate(cols))
                   + '</cols><sheetData>']
            if cols and cols[0][0] is not None:
                out.append('<row r="1">' + "".join(f'<c r="{col(k)}1" t="inlineStr" s="1"><is><t>{esc(h)}</t></is></c>'
                                                   for k, (h, _, _) in enumerate(cols)) + '</row>')
            for r, row in [*enumerate(rows, start=2), *enumerate(foot, start=len(rows) + 3)]:
                is_foot = r > len(rows) + 1
                cells = []
                for k, v in enumerate(row):
                    kind = cols[k][1] if k < len(cols) else "s"
                    st = bold[kind] if is_foot else style[kind]
                    if isinstance(v, tuple):
                        v, st = v[0], red[kind]
                    if v is None or v == "":
                        if st:
                            cells.append(f'<c r="{col(k)}{r}" s="{st}"/>')
                        continue
                    ref = f"{col(k)}{r}"
                    if kind == "d" and isinstance(v, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
                        cells.append(f'<c r="{ref}" s="{st}"><v>{(date.fromisoformat(v) - base).days}</v></c>')
                    elif isinstance(v, (int, float)) and not isinstance(v, bool) and kind != "s":
                        cells.append(f'<c r="{ref}" s="{st}"><v>{round(v, 2 if kind in ("m", "u") else 3) if isinstance(v, float) else v}</v></c>')
                    else:
                        if kind == "s" and cols[k][2] >= 60:
                            st = 8 if not st else st
                        cells.append(f'<c r="{ref}" t="inlineStr" s="{st}"><is><t xml:space="preserve">{esc(v)}</t></is></c>')
                out.append(f'<row r="{r}">' + "".join(cells) + '</row>')
            out.append('</sheetData>')
            if rows and cols[0][0] is not None:
                out.append(f'<autoFilter ref="A1:{col(len(cols) - 1)}{len(rows) + 1}"/>')
            out.append('</worksheet>')
            z.writestr(f"xl/worksheets/sheet{i + 1}.xml", "".join(out))
    return buf.getvalue()


STOCK_SNAP = {}
STOCK_LOCK = threading.Lock()


def _billz_products(fresh=False):
    """Barcha tovarlar (do'konlar bo'yicha qoldiq va narxlar) + do'kon nomlari {id: nom}.
    Har yangi olinganda bugungi qoldiq surati bazaga yoziladi — keyin '0 qolgan kunlar' shundan hisoblanadi."""
    def load():
        shop_names = {}
        try:
            st, j = billz_get("/v1/shop", {"limit": 100})
            for s in (j.get("shops") or []) if isinstance(j, dict) else []:
                shop_names[s.get("id")] = s.get("name")
        except BillzError:
            pass
        prods, page = [], 1
        while page <= 30:
            j = _ok(*billz_post("/v2/product-search-with-filters", _search_body("all", limit=1000, page=page)), "ombor")
            lst = j.get("products") or []
            prods += lst
            if not lst or len(prods) >= (j.get("count") or 0):
                break
            page += 1
        for p in prods:
            for s in p.get("product_supply_stock") or []:
                if s.get("shop_id") and s.get("shop_name"):
                    shop_names.setdefault(s["shop_id"], s["shop_name"])
        try:
            stock_snapshot(prods)
        except Exception as e:
            print(f"[billz qoldiq] {e}", flush=True)
        return prods, shop_names
    if fresh:
        BILLZ_CACHE.pop(("products",), None)
    return billz_cached(("products",), load, ttl=900)


def stock_snapshot(prods):
    """Qoldiq tarixi: (do'kon, tovar) bo'yicha faqat o'zgargan qiymat yoziladi; bir kunda oxirgi surat qoladi."""
    today = now_local().strftime("%Y-%m-%d")
    cur = {}
    for p in prods:
        pid = p.get("id")
        for sm in p.get("shop_measurement_values") or []:
            if pid and sm.get("shop_id"):
                cur[(sm["shop_id"], pid)] = sm.get("total_active_measurement_value") or 0
    with STOCK_LOCK:
        prev = {}
        for r in db.q("SELECT shop_id, pid, qty FROM billz_stock WHERE date<? ORDER BY date", (today,)):
            prev[(r["shop_id"], r["pid"])] = r["qty"]
        todays = {(r["shop_id"], r["pid"]) for r in db.q("SELECT shop_id, pid FROM billz_stock WHERE date=?", (today,))}
        put = [(k[0], k[1], today, q) for k, q in cur.items() if prev.get(k) != q]
        drop = [(k[0], k[1], today) for k in todays if k in cur and prev.get(k) == cur[k]]
        with db.lock:
            c = db.conn
            c.executemany("INSERT OR REPLACE INTO billz_stock(shop_id, pid, date, qty) VALUES(?,?,?,?)", put)
            c.executemany("DELETE FROM billz_stock WHERE shop_id=? AND pid=? AND date=?", drop)
            c.commit()
    STOCK_SNAP["at"] = time.time()


class StockSnap(threading.Thread):
    """Har soatda va har kuni 23:45 dan keyin BILLZ qoldig'ini suratga oladi (kun oxiri qoldig'i uchun)."""
    daemon = True

    def run(self):
        time.sleep(90)
        while True:
            try:
                if billz_cfg()["secret"]:
                    now = now_local()
                    late = now.hour == 23 and now.minute >= 45 and STOCK_SNAP.get("late") != now.date()
                    if late or time.time() - (STOCK_SNAP.get("at") or 0) > 3600:
                        _billz_products(fresh=True)
                        if late:
                            STOCK_SNAP["late"] = now.date()
            except Exception as e:
                print(f"[billz qoldiq] {e}", flush=True)
            time.sleep(300)


def billz_categories(total=0):
    """{tovar_id: "Kategoriya / Ichki kategoriya"} — BILLZ'da tovar ro'yxati kategoriyani bermaydi,
    shuning uchun har kategoriya bo'yicha alohida qidiriladi."""
    def load():
        st, j = billz_get("/v2/category", {"limit": 1000, "page": 1})
        if st != 200 or not isinstance(j, dict):
            return {}
        flat = []

        def walk(cs, path):
            for c in cs or []:
                pth = path + [c.get("name") or ""]
                if c.get("id"):
                    flat.append((c["id"], " / ".join(x for x in pth if x)))
                walk(c.get("subRows"), pth)
        walk(j.get("categories"), [])

        def members(cid):
            out, page = [], 1
            while page <= 20:
                body = _search_body("all", limit=1000, page=page)
                body["category_ids"] = [cid]
                st, r = billz_post("/v2/product-search-with-filters", body)
                if st != 200 or not isinstance(r, dict):
                    break
                cnt = r.get("count") or 0
                if total > 50 and cnt >= total * 0.9:      # filtr ishlamadi — hamma tovar qaytdi
                    return []
                lst = r.get("products") or []
                out += [p.get("id") for p in lst if p.get("id")]
                if not lst or len(out) >= cnt:
                    break
                page += 1
            return out
        from concurrent.futures import ThreadPoolExecutor
        m = {}
        flat = flat[:300]
        with ThreadPoolExecutor(4) as ex:
            for (cid, path), pids in zip(flat, ex.map(lambda x: members(x[0]), flat)):
                for pid in pids:
                    if len(path) > len(m.get(pid, "")):     # eng ichki kategoriya
                        m[pid] = path
        return m
    return billz_cached(("categories",), load, ttl=3600)


def _date_ranges(ds):
    """['2026-11-01','2026-11-02','2026-11-05'] -> '01.11–02.11, 05.11'"""
    out, i = [], 0
    while i < len(ds):
        j = i
        while j + 1 < len(ds) and (date.fromisoformat(ds[j + 1]) - date.fromisoformat(ds[j])).days == 1:
            j += 1
        f = lambda d: f"{d[8:10]}.{d[5:7]}"
        out.append(f(ds[i]) if i == j else f"{f(ds[i])}–{f(ds[j])}")
        i = j + 1
    return ", ".join(out)


EXPORT_MAX_DAYS = 93


def sales_export(d1, d2, shop=None):
    from concurrent.futures import ThreadPoolExecutor
    today = now_local().strftime("%Y-%m-%d")
    d2 = min(d2, today)
    days = _days_list(d1, d2, cap=EXPORT_MAX_DAYS)
    prods, shop_names = _billz_products(fresh=True)
    try:
        cats = billz_categories(len(prods))
    except BillzError:
        cats = {}
    snap = {}
    for r in db.q("SELECT shop_id, pid, date, qty FROM billz_stock ORDER BY date"):
        snap.setdefault((r["shop_id"], r["pid"]), []).append((r["date"], r["qty"]))
    # qoldiq surati boshlangan kundan oldingi kunlar orqaga, savdo bo'yicha hisoblanadi —
    # buning uchun davrdan keyingi kunlarning savdosi ham kerak (ko'pi bilan 62 kun)
    extra = _days_list((date.fromisoformat(d2) + timedelta(days=1)).isoformat(), today, cap=62) if d2 < today else []
    with ThreadPoolExecutor(4) as ex:
        aggs = list(ex.map(lambda d: billz_day(d, need="pq"), days + extra))
    by_date = {a["date"]: a for a in aggs}
    covered = set(days + extra)
    name2id = {v: k for k, v in shop_names.items() if v}
    for a in aggs:
        for n, sid in (a.get("sid") or {}).items():
            name2id.setdefault(n, sid)
            shop_names.setdefault(sid, n)
    sname = lambda sid: shop_names.get(sid) or sid
    P = {p.get("id"): p for p in prods if p.get("id")}
    info = {}
    for a in aggs:
        for pid, v in (a.get("pn") or {}).items():
            info.setdefault(pid, v)

    def pinfo(pid):
        p = P.get(pid)
        i = info.get(pid) or ["—", "", "", ""]
        name = (p or {}).get("name") or i[0]
        return (cats.get(pid) or i[3] or "Kategoriyasiz", name,
                (p or {}).get("sku") or i[1], (p or {}).get("barcode") or i[2])

    def prices(sid, pid):
        for sp in (P.get(pid) or {}).get("shop_prices") or []:
            if sp.get("shop_id") == sid:
                return sp.get("supply_price") or None, sp.get("retail_price") or None
        return None, None
    current = {}
    for pid, p in P.items():
        for sm in p.get("shop_measurement_values") or []:
            if sm.get("shop_id"):
                current[(sm["shop_id"], pid)] = sm.get("total_active_measurement_value") or 0
    want = (lambda sid: sname(sid) == shop) if shop else (lambda sid: True)

    # kunlik sof sotuv (sotildi − qaytdi): orqaga hisoblash uchun
    net, moved = {}, set()
    for a in aggs:
        for sn, items in (a.get("pq") or {}).items():
            sid = name2id.get(sn, sn)
            for pid, (sq, ss, rq, rs) in items.items():
                net[(a["date"], sid, pid)] = sq - rq
                moved.add((sid, pid))
    created = {pid: (p.get("created_at") or "")[:10] for pid, p in P.items()}

    def eod_series(key):
        """{kun: (qoldiq, aniq)} — davrning har kuni oxiridagi qoldiq; None — noma'lum yoki tovar hali yo'q edi."""
        rows = snap.get(key)
        if not rows:
            q = current.get(key)
            rows = [(today, q)] if q is not None else []
        if not rows:
            return {}
        out, k = {}, 0
        for d in days:
            while k + 1 < len(rows) and rows[k + 1][0] <= d:
                k += 1
            if rows[k][0] <= d:
                out[d] = (rows[k][1], True)
        f, q = rows[0]
        if f > days[0]:
            x = date.fromisoformat(f)
            dmin = date.fromisoformat(days[0])
            has_sales = key in moved
            while x > dmin:
                xs = x.isoformat()
                if xs not in covered and has_sales:
                    break
                if has_sales:
                    q = q + net.get((xs, key[0], key[1]), 0)
                x -= timedelta(days=1)
                xs = x.isoformat()
                if xs in out:
                    continue
                if xs < d1:
                    break
                if xs <= d2:
                    out[xs] = (q, False)
        c = created.get(key[1])
        if c:
            for d in list(out):
                if d < c:
                    del out[d]
        return out

    keys = {k for k in moved if want(k[0])}
    keys |= {k for k, q in current.items() if q and want(k[0])}
    keys |= {k for k, rows in snap.items() if want(k[0]) and any(q > 0 for dd, q in rows if dd <= d2)}
    eod = {k: eod_series(k) for k in keys}
    keys = {k for k in keys if k in moved or any(q is not None and q > 0 for q, _ in eod[k].values())
            or current.get(k)}

    # 1) kunlik savdo
    daily = []
    for d in days:
        a = by_date.get(d) or {}
        for sn, items in sorted((a.get("pq") or {}).items()):
            sid = name2id.get(sn, sn)
            if shop and sn != shop:
                continue
            for pid, (sq, ss, rq, rs) in items.items():
                cat, name, sku, bc = pinfo(pid)
                cost, retail = prices(sid, pid)
                nq = sq - rq
                ctot = nq * cost if cost else None
                e = eod.get((sid, pid), {}).get(d)
                zero = e is not None and e[0] is not None and e[0] <= 0
                daily.append([d, sn, cat, name, sku, bc, sq, rq, nq, ss, rs, cost, retail,
                              ss / sq if sq else None, ctot, (ss - rs - ctot) if ctot is not None else None,
                              ((e[0], "red") if zero else e[0]) if e else None,
                              ("0 qoldi" if zero else "") + ("" if not e or e[1] else " (taxminiy)" if zero else "")])
    daily.sort(key=lambda r: (r[0], r[1], r[2], r[3]))

    # 2) tovarlar (davr bo'yicha)
    tot = {}
    for a in (by_date.get(d) or {} for d in days):
        for sn, items in (a.get("pq") or {}).items():
            sid = name2id.get(sn, sn)
            for pid, v in items.items():
                t = tot.setdefault((sid, pid), [0, 0, 0, 0])
                for i in range(4):
                    t[i] += v[i]
    prod_rows, shop_tot, cat_tot = [], {}, {}
    for key in keys:
        sid, pid = key
        sn = sname(sid)
        cat, name, sku, bc = pinfo(pid)
        sq, ss, rq, rs = tot.get(key, [0, 0, 0, 0])
        cost, retail = prices(sid, pid)
        nq = sq - rq
        ctot = nq * cost if cost else None
        prof = (ss - rs - ctot) if ctot is not None else None
        cq = current.get(key)
        ser = eod.get(key) or {}
        zd = sorted(d for d, (q, _) in ser.items() if q is not None and q <= 0)
        exact = all(ex_ for _, ex_ in ser.values()) if ser else False
        prod_rows.append([sn, cat, name, sku, bc, sq, rq, nq, ss, rs, cost, retail, ctot, prof,
                          (cq, "red") if cq is not None and cq <= 0 else cq,
                          cq * cost if cq and cost and cq > 0 else None,
                          (len(zd), "red") if zd else 0, _date_ranges(zd),
                          "aniq" if exact else ("taxminiy" if ser else "noma'lum")])
        s = shop_tot.setdefault(sn, {"sq": 0, "rq": 0, "rs": 0, "cost": 0, "prof": 0, "stock": 0, "sv": 0, "rv": 0,
                                     "zero": 0})
        s["sq"] += sq
        s["rq"] += rq
        s["rs"] += rs
        s["cost"] += ctot or 0
        s["prof"] += prof or 0
        if cq and cq > 0:
            s["stock"] += cq
            s["sv"] += cq * (cost or 0)
            s["rv"] += cq * (retail or 0)
        s["zero"] += 1 if zd else 0
        c = cat_tot.setdefault(cat, [0, 0, 0, 0, 0, 0, 0])
        for i, v in enumerate((sq, rq, ss - rs, ctot or 0, prof or 0, cq if cq and cq > 0 else 0, 1 if zd else 0)):
            c[i] += v
    prod_rows.sort(key=lambda r: (r[0], r[1], r[2]))

    # 2b) do'konlar qoldig'i: tovar bitta qatorda, har do'kon alohida ustunda
    st_shops = sorted({sname(sid) for sid, _ in keys})
    piv = {}
    for sid, pid in keys:
        cq = current.get((sid, pid))
        x = piv.setdefault(pid, {"q": {}, "val": 0, "net": 0})
        x["q"][sname(sid)] = cq
        cost = prices(sid, pid)[0]
        if cq and cq > 0 and cost:
            x["val"] += cq * cost
        t = tot.get((sid, pid))
        if t:
            x["net"] += t[0] - t[2]
    stock_rows = []
    for pid, x in piv.items():
        cat, name, sku, bc = pinfo(pid)
        qs = [x["q"].get(sn) for sn in st_shops]
        have = [q for q in qs if q is not None]
        total = sum(q for q in have if q > 0)
        out = [sn for sn, q in zip(st_shops, qs) if q is not None and q <= 0]
        stock_rows.append([cat, name, sku, bc]
                          + [((q, "red") if q is not None and q <= 0 else q) for q in qs]
                          + [total, x["val"] or None, x["net"], ", ".join(out)])
    stock_rows.sort(key=lambda r: (r[0], r[1]))

    # 3) qaytarishlar
    rets = []
    for d in days:
        for ts, sn, pid, q, s_, sel, num in (by_date.get(d) or {}).get("rets") or []:
            if shop and sn != shop:
                continue
            cat, name, sku, bc = pinfo(pid)
            rets.append([d, ts[11:16], sn, cat, name, sku, q, s_, sel, num])
    rets.sort(key=lambda r: (r[0], r[1]))

    # 4) do'konlar
    shops_rows = []
    sd = {}
    for d in days:
        for sn, b in ((by_date.get(d) or {}).get("by_shop") or {}).items():
            if shop and sn != shop:
                continue
            x = sd.setdefault(sn, [0, 0])
            x[0] += b.get("total") or 0
            x[1] += b.get("checks") or 0
    for sn in sorted(set(sd) | set(shop_tot)):
        s = shop_tot.get(sn) or {}
        x = sd.get(sn) or [0, 0]
        shops_rows.append([sn, x[0], x[1], s.get("sq", 0), s.get("rq", 0), s.get("rs", 0), s.get("cost", 0),
                           s.get("prof", 0), s.get("stock", 0), s.get("sv", 0), s.get("rv", 0), s.get("zero", 0)])
    cat_rows = [[k, *v] for k, v in sorted(cat_tot.items(), key=lambda kv: -kv[1][2])]

    first = min((rows[0][0] for rows in snap.values() if rows), default=today)
    fd = lambda d: f"{d[8:10]}.{d[5:7]}.{d[:4]}"
    no_cat = sum(1 for r in prod_rows if r[1] == "Kategoriyasiz")
    notes = [
        ["Davr", f"{fd(d1)} — {fd(d2)}" + (f"  (do'kon: {shop})" if shop else "  (barcha do'konlar)")],
        ["Tayyorlangan", now_local().strftime("%d.%m.%Y %H:%M")],
        ["Manba", "BILLZ: cheklar, tovarlar ro'yxati, do'konlar bo'yicha qoldiq va narxlar"],
        ["Savdo summasi", "Chekdagi haqiqiy summa (chegirmalardan keyin). Qaytarish alohida ustunda, sof = sotildi − qaytdi."],
        ["Tannarx va sotuv narxi", "BILLZ'dagi hozirgi narx (shu do'kon bo'yicha). Tannarx jami = sof dona × tannarx; "
                                   "foyda = sof savdo summasi − tannarx jami (taxminiy, chunki tannarx hozirgisi)."],
        ["Kun oxiri qoldiq", f"Qoldiq tarixi shu dashboardda {fd(first)} dan beri saqlanmoqda (har soat va 23:45 da). "
                             "Undan oldingi kunlar hozirgi qoldiqdan orqaga, savdo va qaytarish bo'yicha hisoblanadi — "
                             "bu oraliqda tovar kirimi (prixod/ko'chirish) hisobga olinmaydi, shuning uchun 'taxminiy'."],
        ["0 qolgan kunlar", "Kun oxirida do'kondagi qoldiq 0 yoki undan kam bo'lgan kunlar. Tovar BILLZ'ga qo'shilishidan "
                            "oldingi kunlar sanalmaydi."],
        ["Do'konlar qoldig'i", "Har bir tovar bitta qatorda, har do'kondagi hozirgi qoldiq alohida ustunda (BILLZ'dan, "
                               "fayl tayyorlangan paytdagi). Qizil — shu do'konda tugagan (0 yoki minus), "
                               "holbuki davrda u yerda sotilgan yoki qoldig'i bo'lgan. Bo'sh katak — davrda shu do'konda "
                               "na savdo, na qoldiq bo'lgan."],
        ["Tovarlar varag'i", "Davrda sotilgan/qaytgan, yoki do'konda qoldig'i bo'lgan tovarlar. Butun davr davomida "
                             "qoldig'i 0 bo'lib, harakati bo'lmagan tovarlar kiritilmagan."],
        ["Kategoriya", f"BILLZ'dagi kategoriya. {no_cat} ta qatorda tovarga BILLZ'da kategoriya biriktirilmagan "
                       "('Kategoriyasiz')." if no_cat else "BILLZ'dagi kategoriya."],
    ]
    S, N, M, D = "s", "n", "m", "d"
    sheets = [
        ("Kunlik savdo", [("Sana", D, 11), ("Do'kon", S, 16), ("Kategoriya", S, 18), ("Tovar", S, 40), ("SKU", S, 12),
                          ("Shtrix-kod", S, 15), ("Sotildi (dona)", N, 9), ("Qaytdi (dona)", N, 9), ("Sof (dona)", N, 9),
                          ("Savdo summasi", M, 14), ("Qaytarish summasi", M, 13), ("Tannarx (1 dona)", M, 12),
                          ("Sotuv narxi (1 dona)", M, 12), ("O'rtacha sotilgan narx", M, 13), ("Tannarx jami", M, 14),
                          ("Foyda (taxminiy)", M, 14), ("Kun oxiri qoldiq", N, 10), ("Holat", S, 16)], daily),
        ("Tovarlar", [("Do'kon", S, 16), ("Kategoriya", S, 18), ("Tovar", S, 40), ("SKU", S, 12), ("Shtrix-kod", S, 15),
                      ("Sotildi (dona)", N, 9), ("Qaytdi (dona)", N, 9), ("Sof (dona)", N, 9), ("Savdo summasi", M, 14),
                      ("Qaytarish summasi", M, 13), ("Tannarx (1 dona)", M, 12), ("Sotuv narxi (1 dona)", M, 12),
                      ("Tannarx jami", M, 14), ("Foyda (taxminiy)", M, 14), ("Hozirgi qoldiq", N, 10),
                      ("Qoldiq (tannarxda)", M, 14), ("0 qolgan kunlar", N, 9), ("0 qolgan sanalar", S, 30),
                      ("Qoldiq tarixi", S, 11)], prod_rows),
        ("Do'konlar qoldig'i", [("Kategoriya", S, 18), ("Tovar", S, 40), ("SKU", S, 12), ("Shtrix-kod", S, 15)]
         + [(sn, N, max(9, min(16, len(sn) + 2))) for sn in st_shops]
         + [("Jami qoldiq (dona)", N, 11), ("Jami qoldiq (tannarxda)", M, 15), ("Davrda sotildi (sof dona)", N, 11),
            ("0 qolgan do'konlar", S, 24)], stock_rows),
        ("Qaytarishlar", [("Sana", D, 11), ("Vaqt", S, 7), ("Do'kon", S, 16), ("Kategoriya", S, 18), ("Tovar", S, 40),
                          ("SKU", S, 12), ("Dona", N, 7), ("Summa", M, 13), ("Sotuvchi", S, 24), ("Chek raqami", S, 15)], rets),
        ("Do'konlar", [("Do'kon", S, 18), ("Savdo (cheklar bo'yicha)", M, 16), ("Cheklar", N, 9), ("Sotilgan dona", N, 10),
                       ("Qaytgan dona", N, 10), ("Qaytarish summasi", M, 14), ("Tannarx jami", M, 15),
                       ("Foyda (taxminiy)", M, 15), ("Hozirgi qoldiq (dona)", N, 12), ("Qoldiq (tannarxda)", M, 16),
                       ("Qoldiq (sotuv narxida)", M, 16), ("0 qolgan tovarlar", N, 11)], shops_rows),
        ("Kategoriyalar", [("Kategoriya", S, 26), ("Sotildi (dona)", N, 10), ("Qaytdi (dona)", N, 10),
                           ("Sof savdo summasi", M, 15), ("Tannarx jami", M, 15), ("Foyda (taxminiy)", M, 15),
                           ("Hozirgi qoldiq (dona)", N, 12), ("0 qolgan tovarlar", N, 11)], cat_rows),
        ("Izoh", [("Nima", S, 24), ("Tushuntirish", S, 110)], notes),
    ]
    return xlsx_bytes(sheets)


# ---------------------------------------------------------- savdo: sotilmay yotgan qoldiq, ko'chirish, tovar tahlili
def _aggs_for(days, need):
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(4) as ex:
        return list(ex.map(lambda d: billz_day(d, need=need), days))


def _catalog():
    """BILLZ tovarlari: P {id: tovar}, do'kon nomlari, narx {(do'kon, id): (tannarx, sotuv)}, qoldiq, yetkazib beruvchi."""
    prods, shop_names = _billz_products()
    P, stock, price, sup = {}, {}, {}, {}
    for p in prods:
        pid = str(p.get("id") or "")
        if not pid:
            continue
        P[pid] = p
        for sm in p.get("shop_measurement_values") or []:
            if sm.get("shop_id"):
                stock[(sm["shop_id"], pid)] = sm.get("total_active_measurement_value") or 0
        for sp in p.get("shop_prices") or []:
            if sp.get("shop_id"):
                price[(sp["shop_id"], pid)] = (sp.get("supply_price") or 0, sp.get("retail_price") or 0)
        names = sorted({s.get("name") for s in p.get("suppliers") or [] if s.get("name")})
        sup[pid] = ", ".join(names) or "Ko'rsatilmagan"
    return P, dict(shop_names), price, stock, sup


def _shop_maps(shop_names, aggs):
    name2id = {v: k for k, v in shop_names.items() if v}
    for a in aggs:
        for n, sid in (a.get("sid") or {}).items():
            name2id.setdefault(n, sid)
            shop_names.setdefault(sid, n)
    return name2id


def _unit(p):
    return ((p or {}).get("measurement_unit") or {}).get("short_name") or ""


def stock_plus():
    """Sotilmay yotgan qoldiq (30/60/90 kun) va do'konlar orasida ko'chirish takliflari — oxirgi 90 kun savdosidan."""
    import math

    def load():
        P, shop_names, price, stock, sup = _catalog()
        today = now_local().date()
        days = _days_list((today - timedelta(days=89)).isoformat(), today.isoformat(), cap=90)
        aggs = _aggs_for(days, "pq")
        name2id = _shop_maps(shop_names, aggs)
        d30 = (today - timedelta(days=29)).isoformat()
        last, s30, s90, names = {}, {}, {}, {}
        for a in aggs:
            for pid, v in (a.get("pn") or {}).items():
                names.setdefault(str(pid), v)
            for sn, items in (a.get("pq") or {}).items():
                sid = name2id.get(sn, sn)
                for pid, (sq, ss, rq, rs) in items.items():
                    if sq <= 0:
                        continue
                    k = (sid, str(pid))
                    last[k] = max(last.get(k, ""), a["date"])
                    s90[k] = s90.get(k, 0) + sq
                    if a["date"] >= d30:
                        s30[k] = s30.get(k, 0) + sq
        pname = lambda pid: (P.get(pid) or {}).get("name") or (names.get(pid) or ["—"])[0]
        psku = lambda pid: (P.get(pid) or {}).get("sku") or ""
        sname = lambda sid: shop_names.get(sid) or str(sid)

        # 1) sotilmay yotgan tovarlar
        dead, buckets = [], {k: {"count": 0, "qty": 0, "value": 0, "retail": 0} for k in ("30", "60", "90")}
        shop_dead = {}
        for (sid, pid), q in stock.items():
            if q <= 0:
                continue
            created = ((P.get(pid) or {}).get("created_at") or "")[:10]
            age = (today - date.fromisoformat(created)).days if re.fullmatch(r"\d{4}-\d{2}-\d{2}", created) else 10 ** 4
            ls = last.get((sid, pid))
            idle = (today - date.fromisoformat(ls)).days if ls else min(age, 90)
            plus = not ls and age >= 90               # 90 kundan beri (yoki hech) sotilmagan
            if idle < 30:
                continue
            cost, retail = price.get((sid, pid), (0, 0))
            b = "90" if idle >= 90 else "60" if idle >= 60 else "30"
            for k in ("30", "60", "90"):
                if int(k) <= idle:
                    x = buckets[k]
                    x["count"] += 1
                    x["qty"] += q
                    x["value"] += q * cost
                    x["retail"] += q * retail
            sd = shop_dead.setdefault(sname(sid), {"count": 0, "value": 0})
            sd["count"] += 1
            sd["value"] += q * cost
            dead.append({"name": pname(pid), "sku": psku(pid), "shop": sname(sid), "qty": q, "unit": _unit(P.get(pid)),
                         "cost": cost, "value": q * cost, "retail": q * retail, "last": ls, "idle": idle, "plus": plus,
                         "bucket": b, "supplier": sup.get(pid, ""), "new": age < 90})
        dead.sort(key=lambda r: -r["value"])

        # 2) do'konlar orasida ko'chirish: birida tugayapti (3 kunga yetmaydi), boshqasida oylik ehtiyojdan ortiq
        # 3) SalesDoc ombori (sklad) — ulangan bo'lsa
        sk, sk_un, sk_info, sk_err = {}, [], None, None
        if sd_cfg()["username"]:
            try:
                sk, sk_un, sk_info = sklad_match(P)
            except SalesDocError as e:
                sk_err = str(e)
        SKLAD = "__sklad__"
        sname0 = sname
        sname = lambda sid: "Sklad (SalesDoc)" if sid == SKLAD else sname0(sid)

        by_pid, cost_any = {}, {}
        for (sid, pid), q in stock.items():
            by_pid.setdefault(pid, {})[sid] = q
        for (sid, pid), v in price.items():
            if v[0] and pid not in cost_any:
                cost_any[pid] = v[0]
        moves = []
        for pid, shops in by_pid.items():
            if len(shops) < 2 and not (sk.get(pid) or {}).get("avail", 0) >= 1:
                continue
            needs, extra = [], []
            for sid, q in shops.items():
                rate = max(s30.get((sid, pid), 0) / 30, s90.get((sid, pid), 0) / 90)
                if rate > 0 and q < rate * 3:
                    need = math.ceil(max(rate * 14, 1) - max(q, 0))
                    if need >= 1:
                        needs.append([sid, need, q, rate])
                sur = math.floor(q - math.ceil(rate * 30))
                if sur >= 1:
                    extra.append([sid, sur, q, rate])
            extra.sort(key=lambda x: -x[1])
            sa = (sk.get(pid) or {}).get("avail", 0)
            if sa >= 1:
                extra.insert(0, [SKLAD, math.floor(sa), sa, 0])     # avval skladdan
            if not needs or not extra:
                continue
            needs.sort(key=lambda x: -x[3])
            for n in needs:
                for e in extra:
                    if n[1] < 1:
                        break
                    if e[1] < 1:
                        continue
                    m = min(n[1], e[1])
                    n[1] -= m
                    e[1] -= m
                    cost = price.get((e[0], pid), (0, 0))[0]
                    if e[0] == SKLAD:     # skladning narxi yo'q — do'konlardagi tannarx
                        cost = cost_any.get(pid, 0)
                    moves.append({"sklad": e[0] == SKLAD, "name": pname(pid), "sku": psku(pid), "unit": _unit(P.get(pid)),
                                  "from": sname(e[0]), "from_qty": e[2], "from_rate": round(e[3], 2),
                                  "to": sname(n[0]), "to_qty": n[2], "to_rate": round(n[3], 2),
                                  "to_days": round(max(n[2], 0) / n[3], 1) if n[3] else None,
                                  "qty": m, "value": m * cost})
        moves.sort(key=lambda r: (r["to_days"] if r["to_days"] is not None else 99, -r["to_rate"]))

        sklad = None
        if sk_info or sk_err:
            rows = []
            for pid, o in sk.items():
                ps = by_pid.get(pid) or {}
                shops_q = sorted(((sname0(s_), q) for s_, q in ps.items() if q), key=lambda x: -x[1])
                rate = sum(s30.get((s_, pid), 0) for s_ in ps) / 30
                sq = sum(max(q, 0) for _, q in shops_q)
                cost = cost_any.get(pid, 0)
                rows.append({"name": pname(pid), "sku": psku(pid), "unit": _unit(P.get(pid)), "qty": o["qty"],
                             "reserved": o["reserved"], "avail": o["avail"], "by": o["by"],
                             "sd_name": o["sd_names"][0] if o["sd_names"] else "", "shops": shops_q, "shops_qty": sq,
                             "rate": round(rate, 2), "shop_days": round(sq / rate, 1) if rate else None,
                             "all_days": round((sq + max(o["avail"], 0)) / rate, 1) if rate else None,
                             "value": max(o["qty"], 0) * cost})
            rows.sort(key=lambda r: (r["shop_days"] if r["shop_days"] is not None else 10 ** 6, -r["rate"], -r["avail"]))
            sklad = {"error": sk_err, **(sk_info or {}), "rows": rows[:1500], "rows_total": len(rows),
                     "qty": sum(max(r["qty"], 0) for r in rows), "value": sum(r["value"] for r in rows),
                     "unmatched": sorted(sk_un, key=lambda r: -r["qty"])[:300], "unmatched_total": len(sk_un),
                     "unmatched_qty": sum(max(r["qty"], 0) for r in sk_un)}
        return {"connected": True, "sklad": sklad, "buckets": buckets, "dead": dead[:1500], "dead_total": len(dead),
                "shop_dead": [{"name": k, **v} for k, v in sorted(shop_dead.items(), key=lambda kv: -kv[1]["value"])],
                "moves": moves[:500], "moves_total": len(moves),
                "since": days[0], "fetched": fmt_time(now_local())}
    return billz_cached(("stockplus",), load, ttl=900)


def product_analytics(d1, d2, shop=None):
    """Tanlangan davr: ABC tahlili, qaytarish ulushi, yetkazib beruvchilar, birga sotiladigan tovarlar."""
    def load():
        today = now_local().strftime("%Y-%m-%d")
        days = _days_list(d1, min(d2, today), cap=EXPORT_MAX_DAYS)
        P, shop_names, price, stock, sup = _catalog()
        aggs = _aggs_for(days, "pairs")
        name2id = _shop_maps(shop_names, aggs)
        names = {}
        for a in aggs:
            for pid, v in (a.get("pn") or {}).items():
                names.setdefault(str(pid), v)
        pname = lambda pid: (P.get(pid) or {}).get("name") or (names.get(pid) or ["—"])[0]
        psku = lambda pid: (P.get(pid) or {}).get("sku") or ""
        sname = lambda sid: shop_names.get(sid) or str(sid)
        tot, shop_ret, prod_shop_ret = {}, {}, {}
        checks = 0
        for a in aggs:
            for sn, b in (a.get("by_shop") or {}).items():
                if not shop or sn == shop:
                    checks += (b.get("checks") or 0) + (b.get("exchanges") or 0)
            for sn, items in (a.get("pq") or {}).items():
                if shop and sn != shop:
                    continue
                sid = name2id.get(sn, sn)
                r = shop_ret.setdefault(sn, [0, 0, 0, 0])
                for pid, v in items.items():
                    pid = str(pid)
                    t = tot.setdefault(pid, [0, 0, 0, 0, 0])
                    for i in range(4):
                        t[i] += v[i]
                        r[i] += v[i]
                    t[4] += (v[0] - v[2]) * price.get((sid, pid), (0, 0))[0]
                    if v[2]:
                        prod_shop_ret.setdefault(pid, {})
                        prod_shop_ret[pid][sn] = prod_shop_ret[pid].get(sn, 0) + v[2]
        cur = {}
        for (sid, pid), q in stock.items():
            if (not shop or sname(sid) == shop) and q > 0:
                c = cur.setdefault(pid, [0, 0])
                c[0] += q
                c[1] += q * price.get((sid, pid), (0, 0))[0]

        # ABC — sof savdo (sotuv − qaytarish) bo'yicha
        ranked = sorted(((pid, t[1] - t[3]) for pid, t in tot.items() if t[1] - t[3] > 0), key=lambda x: -x[1])
        total = sum(v for _, v in ranked) or 1
        abc = {k: {"count": 0, "sum": 0, "profit": 0, "stock": 0} for k in "ABC"}
        rows, cum = [], 0
        for i, (pid, v) in enumerate(ranked):
            cls = "A" if cum / total < 0.8 else "B" if cum / total < 0.95 else "C"
            cum += v
            t = tot[pid]
            prof = v - t[4] if t[4] else None
            x = abc[cls]
            x["count"] += 1
            x["sum"] += v
            x["profit"] += prof or 0
            x["stock"] += (cur.get(pid) or [0, 0])[1]
            if len(rows) < 2500:
                rows.append({"rank": i + 1, "name": pname(pid), "sku": psku(pid), "cls": cls, "sum": v,
                             "share": v / total, "cum": cum / total, "qty": t[0] - t[2], "profit": prof,
                             "margin": prof / v if prof is not None and v else None,
                             "stock": (cur.get(pid) or [0])[0], "unit": _unit(P.get(pid)), "supplier": sup.get(pid, "")})
        for k in "ABC":
            abc[k]["share"] = abc[k]["sum"] / total
        abc_n = len(ranked)

        # qaytarishlar
        rshops = [{"name": sn, "sold": v[0], "ret": v[2], "rate": v[2] / v[0] if v[0] else None, "sum": v[1],
                   "ret_sum": v[3], "sum_rate": v[3] / v[1] if v[1] else None}
                  for sn, v in sorted(shop_ret.items(), key=lambda kv: -kv[1][3])]
        rprods = []
        for pid, t in tot.items():
            if t[2] > 0:
                rprods.append({"name": pname(pid), "sku": psku(pid), "sold": t[0], "ret": t[2],
                               "rate": t[2] / t[0] if t[0] else None, "ret_sum": t[3], "unit": _unit(P.get(pid)),
                               "shops": sorted(prod_shop_ret.get(pid, {}).items(), key=lambda kv: -kv[1])})
        rprods.sort(key=lambda r: -r["ret_sum"])

        # yetkazib beruvchilar
        sp = {}
        for pid, t in tot.items():
            s = sp.setdefault(sup.get(pid, "Ko'rsatilmagan"), {"products": 0, "qty": 0, "sum": 0, "cost": 0, "stock": 0,
                                                              "stock_items": 0})
            s["products"] += 1 if t[0] else 0
            s["qty"] += t[0] - t[2]
            s["sum"] += t[1] - t[3]
            s["cost"] += t[4]
        for pid, (q, val) in cur.items():
            s = sp.setdefault(sup.get(pid, "Ko'rsatilmagan"), {"products": 0, "qty": 0, "sum": 0, "cost": 0, "stock": 0,
                                                              "stock_items": 0})
            s["stock"] += val
            s["stock_items"] += 1
        ssum = sum(max(s["sum"], 0) for s in sp.values()) or 1
        sups = [{"name": k, **v, "profit": v["sum"] - v["cost"] if v["cost"] else None,
                 "margin": (v["sum"] - v["cost"]) / v["sum"] if v["cost"] and v["sum"] > 0 else None,
                 "share": max(v["sum"], 0) / ssum} for k, v in sp.items()]
        sups.sort(key=lambda r: (-r["sum"], -r["stock"]))

        # birga sotiladigan tovarlar (bitta chekda)
        pc, pairs = {}, {}
        for a in aggs:
            for sn, m in (a.get("pc") or {}).items():
                if shop and sn != shop:
                    continue
                for pid, n in m.items():
                    pc[pid] = pc.get(pid, 0) + n
            for sn, m in (a.get("pairs") or {}).items():
                if shop and sn != shop:
                    continue
                for k, n in m.items():
                    pairs[k] = pairs.get(k, 0) + n
        minc = 3 if len(days) > 3 else 2
        basket = []
        for k, n in sorted(pairs.items(), key=lambda kv: -kv[1]):
            if n < minc or len(basket) >= 60:
                break
            a_, b_ = k.split("|", 1)
            ca, cb = pc.get(a_) or n, pc.get(b_) or n
            lift = n * checks / (ca * cb) if checks and ca and cb else None
            if lift is not None and lift <= 1:
                continue
            basket.append({"a": pname(a_), "b": pname(b_), "n": n, "ab": n / ca, "ba": n / cb, "lift": lift})
        return {"connected": True, "from": days[0], "to": days[-1], "shop": shop, "total": total if ranked else 0,
                "products": abc_n, "abc": abc, "rows": rows, "ret_shops": rshops, "ret_products": rprods[:300],
                "suppliers": sups[:300], "basket": basket, "checks": checks,
                "shops": sorted({sn for a in aggs for sn in (a.get("by_shop") or {})}),
                "fetched": fmt_time(now_local())}
    return billz_cached(("prodan", d1, d2, shop), load, ttl=120)


def _search_body(status, limit=1, page=1, statistics=False):
    return {"status": status, "order": [""], "group_variations": False, "product_field_filters": [],
            "field_search_key": "", "archived_list": False, "brand_ids": [], "plu_codes": [], "supplier_ids": [],
            "measurement_unit_ids": [], "is_free_price": None, "statistics": statistics, "limit": limit, "page": page}


def stock_report():
    def load():
        prods, shop_names = _billz_products()
        count = len(prods)
        units, qty, retail, supply, zero, neg = {}, 0, 0, 0, 0, 0
        rows = {}
        for p in prods:
            unit = (p.get("measurement_unit") or {}).get("short_name") or ""
            q = (p.get("measurement_values") or {}).get("total_active_measurement_value") or 0
            prices = {sp.get("shop_id"): sp for sp in p.get("shop_prices") or []}
            per_shop = []
            for sm in p.get("shop_measurement_values") or []:
                sq = sm.get("total_active_measurement_value") or 0
                pr = prices.get(sm.get("shop_id")) or {}
                if sq > 0:
                    retail += sq * (pr.get("retail_price") or 0)
                    supply += sq * (pr.get("supply_price") or 0)
                if sq:
                    per_shop.append({"name": shop_names.get(sm.get("shop_id")) or sm.get("shop_name") or "", "qty": sq})
            qty += q
            units[unit] = units.get(unit, 0) + q
            if q == 0:
                zero += 1
            elif q < 0:
                neg += 1
            rows[p.get("id")] = {"name": p.get("name"), "sku": p.get("sku"), "unit": unit, "qty": q, "shops": per_shop}
        # oxirgi 7 kunda sotilgan, lekin kam qolgan (≤3) mahsulotlar
        sold = {}
        today = now_local()
        for k in range(7):
            try:
                a = billz_day((today - timedelta(days=k)).strftime("%Y-%m-%d"))
            except BillzError:
                continue
            for pid, (name, q, s) in a["products"].items():
                sold[pid] = sold.get(pid, 0) + q
        low = []
        for pid, q in sold.items():
            r = rows.get(pid)
            if r and q > 0 and r["qty"] <= 3:
                low.append({**r, "sold7": q})
        low.sort(key=lambda r: (r["qty"], -r["sold7"]))
        return {"connected": True, "products": count, "qty": qty,
                "units": [{"measurement_unit": k or "—", "measurement_value": v} for k, v in units.items() if v],
                "retail": retail, "supply": supply, "small_left": len(low), "zero_left": zero, "negative": neg,
                "low": low[:100], "fetched": fmt_time(now_local())}
    return billz_cached(("stock",), load, ttl=900)


def debts_report():
    def load():
        out, page, count = [], 1, None
        while page <= 40:
            j = _ok(*billz_get("/v1/customers-list", {"limit": 100, "page": page}), "mijozlar")
            lst = j.get("customers") or []
            count = j.get("count") or 0
            for c in lst:
                debt = c.get("debt_amount") or 0
                if debt > 0:
                    out.append({"name": " ".join(x for x in (c.get("first_name"), c.get("last_name")) if x).strip() or "—",
                                "phone": (c.get("phone_numbers") or [""])[0], "debt": debt,
                                "purchases": c.get("purchase_amount") or 0,
                                "shop": (c.get("registered_shop") or {}).get("name") or "",
                                "last": c.get("last_purchase_date") or ""})
            if not lst or page * 100 >= count:
                break
            page += 1
        out.sort(key=lambda r: -r["debt"])
        return {"connected": True, "customers": count or 0, "debtors": len(out),
                "total": sum(r["debt"] for r in out), "rows": out, "fetched": fmt_time(now_local())}
    return billz_cached(("debts",), load, ttl=300)


def _billz_debts():
    """BILLZ qarzlar ro'yxati (/v1/debt): har bir qarz — summa, to'langani, qachon olingani, qaytarish muddati."""
    out, page = [], 1
    while page <= 100:
        j = _ok(*billz_get("/v1/debt", {"limit": 100, "page": page}), "qarzlar")
        lst = j.get("data") or []
        out += lst
        if not lst or len(out) >= (j.get("count") or 0):
            break
        page += 1
    return out


def _fmt_phone(p):
    d = re.sub(r"\D", "", p or "")
    if len(d) == 9:
        d = "998" + d
    if len(d) == 12 and d.startswith("998"):
        return f"+{d[:3]} {d[3:5]} {d[5:8]} {d[8:10]} {d[10:]}"
    return (p or "").strip()


def debts_export():
    """Qarzdorlar Excel: 1-varaq — mijoz bo'yicha (ism, telefon, qarz, qachon olgan); 2-varaq — har bir to'lanmagan qarz."""
    custs, page = {}, 1
    while page <= 40:
        j = _ok(*billz_get("/v1/customers-list", {"limit": 100, "page": page}), "mijozlar")
        lst = j.get("customers") or []
        for c in lst:
            custs[c.get("id")] = c
        if not lst or page * 100 >= (j.get("count") or 0):
            break
        page += 1
    day = lambda s: s[:10] if re.match(r"\d{4}-\d{2}-\d{2}", s or "") else ""
    open_debts = {}
    for d in _billz_debts():
        left = (d.get("amount") or 0) - (d.get("paid_amount") or 0)
        if d.get("deleted_at") or left <= 0 or d.get("status") == "fully_paid":
            continue
        cid = (d.get("customer") or {}).get("id") or ""
        open_debts.setdefault(cid, []).append({
            "taken": day(d.get("created_at_tz") or d.get("created_at")), "due": day(d.get("repayment_at_tz") or d.get("repayment_date")),
            "amount": d.get("amount") or 0, "paid": d.get("paid_amount") or 0, "left": left,
            "shop": (d.get("shop") or {}).get("name") or "", "check": d.get("order_number") or "",
            "phones": d.get("contact_phones") or [], "name": (d.get("customer") or {}).get("name") or ""})
    for lst in open_debts.values():
        lst.sort(key=lambda x: x["taken"] or "9999")

    def who(cid, deb):
        c = custs.get(cid) or {}
        name = " ".join(x for x in (c.get("first_name"), c.get("last_name")) if x).strip() or (deb[0]["name"] if deb else "") or "—"
        phone = (c.get("phone_numbers") or [""])[0] or next((p for x in deb for p in x["phones"] if p), "")
        return name, _fmt_phone(phone)

    rows = []
    for cid, c in custs.items():
        debt = c.get("debt_amount") or 0
        if debt <= 0:
            continue
        deb = open_debts.get(cid, [])
        name, phone = who(cid, deb)
        dues = [x["due"] for x in deb if x["due"]]
        rows.append([name, phone, debt, deb[0]["taken"] if deb else "", min(dues) if dues else "",
                     len(deb) or "", (c.get("registered_shop") or {}).get("name") or (deb[0]["shop"] if deb else "")])
    rows.sort(key=lambda r: -r[2])
    rows = [[i + 1, *r] for i, r in enumerate(rows)]

    det = []
    for cid, deb in open_debts.items():
        name, phone = who(cid, deb)
        for x in deb:
            det.append([name, phone, x["taken"], x["amount"], x["paid"], x["left"], x["due"], x["shop"], x["check"]])
    det.sort(key=lambda r: (r[2] or "9999", r[0]))
    det = [[i + 1, *r] for i, r in enumerate(det)]

    total = sum(r[3] for r in rows)
    sheets = [
        ("Qarzdorlar", [("№", "n", 6), ("Mijoz ismi", "s", 30), ("Telefon raqami", "s", 19), ("Qarz summasi (so'm)", "m", 20),
                        ("Qarz olingan sana", "d", 18), ("Qaytarish muddati", "d", 18), ("Qarzlar soni", "n", 13), ("Do'kon", "s", 22)],
         rows, [["", "JAMI", f"{len(rows)} ta mijoz", total]]),
        ("Qarzlar tafsiloti", [("№", "n", 6), ("Mijoz ismi", "s", 30), ("Telefon raqami", "s", 19), ("Qarz olingan sana", "d", 18),
                               ("Qarz summasi (so'm)", "m", 20), ("To'langan (so'm)", "m", 18), ("Qolgan qarz (so'm)", "m", 19),
                               ("Qaytarish muddati", "d", 18), ("Do'kon", "s", 22), ("Chek raqami", "s", 16)],
         det, [["", "JAMI", "", "", sum(r[4] for r in det), sum(r[5] for r in det), sum(r[6] for r in det)]]),
    ]
    return xlsx_bytes(sheets)


# ---------------------------------------------------------- xodimlar olgan pul (BILLZ → Moliya → «Oylik Xodimlar»)
# BILLZ'da xodimga berilgan pul xarajat sifatida «Oylik Xodimlar / <ism>» toifasiga yoziladi: ism — quyi toifa,
# do'kon va sana — tranzaksiyaning o'zida. Manba: panel logini orqali v1/gl-transaction (bzx_fetch).
STAFF_FUND_RE = re.compile(r"oyli[kgq]|xodim|hodim|zarplat|ish\s*haq|avans", re.I)
STAFF_TITLES = {"apa", "opa", "aka", "amaki", "xola", "hola", "ota", "ona", "ustoz", "brat", "uka"}


def _nm_key(s):
    """Ismni solishtirish uchun: kichik harf, x/h va q/k farqisiz, faqat harflar."""
    s = (s or "").lower().replace("ʼ", "").replace("’", "").replace("'", "").replace("`", "")
    s = s.replace("x", "h").replace("q", "k").replace("yu", "u").replace("ya", "a")
    return re.sub(r"[^a-zа-я]", "", s)


def _staff_full_names():
    """[(ism kaliti, to'liq ism)] — dashboard xodimlari, keyin BILLZ foydalanuvchilari."""
    out = []
    for r in db.q("SELECT name FROM staff"):
        nm = " ".join((r["name"] or "").split())
        if len(nm.split()) >= 2:
            out.append((_nm_key(nm.split()[0]), nm))
    try:
        for u in billz_cached(("users",), lambda: _ok(*billz_get("/v1/user", {"limit": 100, "page": 1}),
                                                      "foydalanuvchilar").get("users") or [], ttl=3600):
            f, l = (u.get("first_name") or "").strip(), (u.get("last_name") or "").strip()
            if f and l:
                out.append((_nm_key(f.split()[0]), f"{f} {l}"))
    except BillzError:
        pass
    return out


def _staff_resolver():
    """BILLZ toifasidagi ism («Dilnoza apa») → to'liq ism-familiya, agar xodimlar orasida bittagina mos kelsa."""
    names = _staff_full_names()
    memo = {}

    def full(art):
        if art in memo:
            return memo[art]
        w = [t for t in art.split() if _nm_key(t) and _nm_key(t) not in STAFF_TITLES]
        res = art
        if w and len(w) == 1:
            k = _nm_key(w[0])
            hit = {_nm_key(n): n for f, n in names if f == k}
            if not hit and len(k) >= 5:
                hit = {_nm_key(n): n for f, n in names if len(f) >= 5 and (f.startswith(k) or k.startswith(f))}
            if len(hit) == 1:
                res = next(iter(hit.values()))
        memo[art] = res
        return res
    return full


def staff_pay_rows(d1, d2):
    c = bzp_cfg()
    if not (c["phone"] and c["password"]):
        raise BillzError("Xodimlar olgan pulni BILLZ «Moliya» bo'limidan olish uchun Sozlamalar → BILLZ da "
                         "BILLZ panel logini (telefon va parol) ni kiriting.")
    key = (d1, d2)
    hit = BZX_CACHE.get(key)
    if not hit or time.time() - hit[0] > 120:
        BZX_CACHE[key] = hit = (time.time(), bzx_fetch(d1, d2))
    full = _staff_resolver()
    out = []
    for r in hit[1]:
        if not STAFF_FUND_RE.search(r["fund"]):
            continue
        art = r["article"] if r["article"] != "—" else ""
        cur = r["currency"]
        out.append({**r, "name": full(art) if art else "(ism ko'rsatilmagan)", "billz_name": art or "—",
                    "usd": cur == "Доллар США"})
    out.sort(key=lambda r: (r["date"], r["time"], r["name"]))
    return out


def staff_debt_export(d1, d2):
    """Xodimlar olgan pul: kim (ism familiya), qaysi sana, qancha, qaysi do'kon — BILLZ «Oylik Xodimlar» xarajatlari."""
    rows = staff_pay_rows(d1, d2)
    if not rows:
        return None, "Bu davrda BILLZ'da «Oylik Xodimlar» toifasida pul berilmagan"
    shops = sorted({r["shop"] or "—" for r in rows})
    det, per, mon = [], {}, {}
    for i, r in enumerate(rows):
        cm = r["comment"] + (" (USD)" if r["usd"] else "")
        det.append([i + 1, r["name"], r["date"], r["amount"], r["shop"] or "—", r["time"], r["cashbox"],
                    r["person"] or r["author"], r["billz_name"], cm.strip()])
        p = per.setdefault(r["name"], {"n": 0, "sum": 0, "shop": {}, "a": "9999", "b": ""})
        p["n"] += 1
        p["sum"] += r["amount"]
        p["shop"][r["shop"] or "—"] = p["shop"].get(r["shop"] or "—", 0) + r["amount"]
        p["a"], p["b"] = min(p["a"], r["date"]), max(p["b"], r["date"])
        m = mon.setdefault(r["name"], {})
        m[r["date"][:7]] = m.get(r["date"][:7], 0) + r["amount"]
    order = sorted(per, key=lambda k: -per[k]["sum"])
    summ = [[i + 1, k, per[k]["n"], per[k]["sum"], *[per[k]["shop"].get(s, 0) for s in shops], per[k]["a"], per[k]["b"]]
            for i, k in enumerate(order)]
    total = sum(r["amount"] for r in rows)
    months = sorted({r["date"][:7] for r in rows})
    mn = ["Yan", "Fev", "Mar", "Apr", "May", "Iyun", "Iyul", "Avg", "Sen", "Okt", "Noy", "Dek"]
    mlab = [f"{mn[int(m[5:7]) - 1]} {m[:4]}" for m in months]
    mrows = [[i + 1, k, *[mon[k].get(m, 0) for m in months], per[k]["sum"]] for i, k in enumerate(order)]
    fd = lambda s: f"{s[8:10]}.{s[5:7]}.{s[:4]}"
    sheets = [
        ("Xodimlar olgan pul", [("№", "n", 6), ("Xodim (ism familiya)", "s", 28), ("Sana", "d", 12),
                                ("Summa (so'm)", "m", 15), ("Do'kon", "s", 14), ("Vaqt", "s", 7), ("Kassa", "s", 18),
                                ("Kim berdi (kassir)", "s", 22), ("BILLZ'dagi nomi", "s", 18), ("Izoh", "s", 28)],
         det, [["", "JAMI", "", total]]),
        ("Xodim bo'yicha jami", [("№", "n", 6), ("Xodim (ism familiya)", "s", 28), ("Necha marta", "n", 11),
                                 ("Jami olgan (so'm)", "m", 17), *[(s, "m", 14) for s in shops],
                                 ("Birinchi sana", "d", 12), ("Oxirgi sana", "d", 12)],
         summ, [["", "JAMI", len(rows), total, *[sum(r["amount"] for r in rows if (r["shop"] or "—") == s) for s in shops]]]),
        ("Oylar bo'yicha", [("№", "n", 6), ("Xodim (ism familiya)", "s", 28), *[(m, "m", 14) for m in mlab],
                            ("Jami (so'm)", "m", 16)],
         mrows, [["", "JAMI", *[sum(r["amount"] for r in rows if r["date"][:7] == m) for m in months], total]]),
        ("Izoh", [("Nima", "s", 22), ("Tushuntirish", "s", 100)], [
            ["Davr", f"{fd(d1)} — {fd(d2)}"],
            ["Tayyorlangan", now_local().strftime("%d.%m.%Y %H:%M")],
            ["Manba", "BILLZ → Moliya → Moliyaviy tranzaksiyalar: «Oylik Xodimlar» toifasidagi xarajatlar "
                      "(xodimga oylik hisobidan berilgan pul)."],
            ["Xodim", "BILLZ'da quyi toifa nomi (masalan «Oylik Xodimlar / Ayubxon»). Ism dashboard xodimlari yoki "
                      "BILLZ foydalanuvchilaridan bittasiga aniq mos kelsa, to'liq ism-familiya yoziladi; asl nomi "
                      "«BILLZ'dagi nomi» ustunida."],
            ["Sana / Do'kon", "Pul kassadan chiqarilgan vaqt va shu kassa turgan do'kon."],
            ["Kim berdi", "Xarajatni BILLZ'ga kiritgan kassir."],
        ]),
    ]
    return xlsx_bytes(sheets), None


def billz_link_seller(b):
    name = str(b.get("name") or "").strip()
    if not name:
        return 400, {"error": "Sotuvchi nomi yo'q"}
    c = billz_cfg()
    sellers = dict(c.get("sellers") or {})
    sid = b.get("staff_id")
    if sid in (None, ""):
        sellers[name] = 0          # 0 = ataylab bog'lanmagan
    else:
        sellers[name] = int(sid)
    CFG["billz"] = {**c, "sellers": sellers}
    save_config(CFG)
    BILLZ_CACHE.clear()
    return 200, {"ok": True}


def billz_public():
    c = billz_cfg()
    return {"connected": bool(c["secret"]), "company": c["company"], "connected_at": c["connected_at"],
            "secret_hint": ("…" + c["secret"][-4:]) if c["secret"] else "", "panel": bzp_public()}


def billz_save(b):
    if b.get("disconnect"):
        CFG["billz"] = {}
        save_config(CFG)
        BILLZ_AUTH.update(token=None, secret=None)
        BZP_AUTH.update(token=None, key=None)
        BZX_CACHE.clear()
        return 200, {"ok": True, **billz_public()}
    secret = str(b.get("secret") or "").strip()
    if not secret or len(secret) < 20 or len(secret) > 4096 or any(ch.isspace() for ch in secret):
        return 400, {"error": "Kalit noto'g'ri ko'rinishda. BILLZ bergan maxfiy kalitni to'liq nusxalang."}
    d = billz_login(secret)
    company = ""
    try:
        st, j = _billz_http("GET", "/v1/shop?limit=100", token=d["access_token"])
        shops = (j.get("shops") or (j.get("data") or {}).get("shops") or []) if isinstance(j, dict) else []
        company = ", ".join(s.get("name", "") for s in shops[:5] if s.get("name"))
    except BillzError:
        pass
    CFG["billz"] = {**billz_cfg(), "secret": secret, "company": company, "connected_at": fmt_time(now_local())}
    BILLZ_CACHE.clear()
    save_config(CFG)
    BILLZ_AUTH.update(token=d["access_token"], at=time.time(), secret=secret)
    return 200, {"ok": True, **billz_public()}


# ----------------------------------------------------------------- BILLZ rasxodlari (panel orqali, faqat o'qish)
# BILLZ integratsiya kaliti moliya bo'limiga ruxsat bermaydi (403). Rasxodlar ("Moliyaviy tranzaksiyalar" →
# Xarajat) panelning o'z API'sidan olinadi: server panelga foydalanuvchi telefon/paroli bilan kiradi.
# Faqat GET so'rovlar — BILLZ'da hech narsa yaratilmaydi, o'zgartirilmaydi, o'chirilmaydi.
BZP_LOCK = threading.Lock()
BZP_AUTH = {"token": None, "key": None}
BZX_CACHE = {}
BZP_PLATFORM = "7d4a4c38-dd84-4902-b744-0488b80a4c01"   # BILLZ veb-paneli har so'rovga qo'shadigan platforma ID


def bzp_cfg():
    c = {"host": "rafiq.billz.io", "phone": "", "password": "", "device": "", "connected_at": None}
    c.update(billz_cfg().get("panel") or {})
    return c


def _bzp_http(host, method, path, body=None, token=None, device=None, timeout=45):
    hdr = {"Accept": "application/json", "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Davomat-dashboard",
           "platform-id": BZP_PLATFORM, "Accept-Language": "ru"}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        hdr["Content-Type"] = "application/json"
    if token:
        hdr["Authorization"] = f"Bearer {token}"
    if device:
        hdr["device-guid"] = device
    try:
        conn = http.client.HTTPSConnection(host, timeout=timeout)
        try:
            conn.request(method, "/api/" + path.lstrip("/"), data, hdr)
            r = conn.getresponse()
            raw = r.read()
        finally:
            conn.close()
    except Exception as e:
        raise BillzError(f"BILLZ paneliga ulanib bo'lmadi ({type(e).__name__}). Internetni tekshiring.")
    try:
        j = json.loads(raw.decode("utf-8")) if raw else {}
    except Exception:
        j = {"raw": raw[:300].decode("utf-8", "ignore")}
    return r.status, j


def _find_key(o, key, depth=0):
    if isinstance(o, dict):
        if isinstance(o.get(key), str) and o[key]:
            return o[key]
        for v in o.values():
            if depth < 4:
                x = _find_key(v, key, depth + 1)
                if x:
                    return x
    return None


def bzp_login(c):
    cid = billz_cfg().get("company_id") or billz_company_id()
    st, j = _bzp_http(c["host"], "POST", "v2/auth/web/login",
                      {"company_id": cid, "password": c["password"], "phone": c["phone"]}, device=c["device"])
    tok = _find_key(j, "access_token")
    if st == 200 and tok:
        return tok
    txt = json.dumps(j, ensure_ascii=False)
    if "MAX_DEVICES_LIMIT" in txt:
        raise BillzError("BILLZ: bu foydalanuvchi uchun qurilmalar chegarasi to'lgan. BILLZ'da eski qurilmalardan "
                         "birini chiqarib yuboring (yoki boshqa foydalanuvchi bilan kiring).")
    err = str(j.get("error") or j.get("message") or "")[:150] if isinstance(j, dict) else ""
    if st in (400, 401, 403, 404) and ("no rows" in err or "password" in err.lower() or "invalid" in err.lower()
                                       or st == 401):
        raise BillzError("BILLZ paneli telefon raqam yoki parolni qabul qilmadi. Panelga qanday kirsangiz, "
                         "shunday yozing.")
    raise BillzError(f"BILLZ paneliga kirib bo'lmadi ({st}{': ' + err if err else ''}).")


def bzp_get(path, params):
    c = bzp_cfg()
    if not (c["phone"] and c["password"]):
        raise BillzError("Rasxodlar uchun BILLZ panel logini kiritilmagan.")
    key = (c["host"], c["phone"], c["password"])
    q = path + "?" + urlencode(params)
    with BZP_LOCK:
        if BZP_AUTH["key"] != key or not BZP_AUTH["token"]:
            BZP_AUTH.update(token=bzp_login(c), key=key)
        st, j = _bzp_http(c["host"], "GET", q, token=BZP_AUTH["token"])
        if st == 401:   # token eskirgan — qayta kiramiz
            BZP_AUTH.update(token=bzp_login(c), key=key)
            st, j = _bzp_http(c["host"], "GET", q, token=BZP_AUTH["token"])
    if st == 403:
        raise BillzError("Bu BILLZ foydalanuvchisida «Moliya → Tranzaksiyalar» bo'limini ko'rish ruxsati yo'q.")
    if st != 200 or not isinstance(j, dict):
        raise BillzError(f"BILLZ rasxodlarni bermadi ({st}).")
    return j


def _bz_s(v):
    if isinstance(v, dict):
        return v.get("String") or "" if v.get("Valid", True) else ""
    return "" if v is None else str(v)


def bzx_fetch(d1, d2):
    rows, page = [], 1
    while page <= 50:
        j = bzp_get("v1/gl-transaction", {"search": "", "limit": 1000, "page": page, "start_date": d1, "end_date": d2,
                                         "is_all_transactions": "true", "type": "expense"})
        got = j.get("gl_transactions") or []
        for t in got:
            if _bz_s(t.get("operation_type_name")).lower() not in ("expense", ""):
                continue
            if str(t.get("status") or "").lower() in ("deleted", "canceled", "cancelled", "rejected"):
                continue
            cat = (t.get("category") or "—").strip()
            fund, _, art = cat.partition(" / ")
            cur = t.get("currency_name") or ""
            pay = t.get("payment_method_name") or ""
            created = str(t.get("created_at") or "")
            rows.append({"id": t.get("external_id") or t.get("TxID"), "date": created[:10],
                         "op_date": str(t.get("date_at") or "")[:10], "time": created[11:16],
                         "fund": fund.strip() or "—", "article": art.strip() or "—",
                         "shop": _bz_s(t.get("shop_name")), "cashbox": _bz_s(t.get("cashbox_name")),
                         "amount": abs(float(t.get("amount") or 0)),
                         "currency": "Доллар США" if cur.upper() == "USD" else (pay or cur),
                         "comment": _bz_s(t.get("comment")), "author": t.get("created_by_user_name") or "",
                         "person": t.get("user_name") or ""})
        total = j.get("count") or 0
        if len(got) < 1000 or page * 1000 >= total:
            break
        page += 1
    return [r for r in rows if d1 <= r["date"] <= d2]


def billz_expenses(d1, d2, fresh=False):
    c = bzp_cfg()
    if not (c["phone"] and c["password"]):
        return {"connected": True, "need_panel": True, "from": d1, "to": d2, "rows": []}
    key = (d1, d2)
    hit = BZX_CACHE.get(key)
    err = None
    if fresh or not hit or time.time() - hit[0] > 120:
        try:
            BZX_CACHE[key] = hit = (time.time(), bzx_fetch(d1, d2))
        except BillzError as e:
            err = str(e)
            if hit:
                err += " Oxirgi olingan ma'lumot ko'rsatilmoqda."
    rows = sorted(hit[1], key=lambda r: (r["date"], r["time"], str(r["id"])), reverse=True) if hit else []
    return {"connected": True, "from": d1, "to": d2, "rows": rows, "error": err, "source": "billz",
            "fetched": fmt_time(datetime.fromtimestamp(hit[0])) if hit else None}


def bzp_public():
    c = bzp_cfg()
    ph = c["phone"]
    return {"connected": bool(c["phone"] and c["password"]), "host": c["host"],
            "phone": (ph[:4] + " ** *** " + ph[-4:-2] + " " + ph[-2:]) if len(ph) >= 9 else ph,
            "connected_at": c["connected_at"]}


def bzp_save(b):
    if not billz_cfg()["secret"]:
        return 400, {"error": "Avval BILLZ integratsiya kalitini ulang."}
    bc = billz_cfg()
    if b.get("disconnect"):
        bc.pop("panel", None)
        CFG["billz"] = bc
        save_config(CFG)
        BZP_AUTH.update(token=None, key=None)
        BZX_CACHE.clear()
        return 200, {"ok": True, **bzp_public()}
    host = re.sub(r"^https?://", "", str(b.get("host") or "rafiq.billz.io").strip().lower()).split("/")[0]
    if not re.fullmatch(r"[a-z0-9-]+\.billz\.io", host):
        return 400, {"error": "Panel manzili noto'g'ri. Masalan: rafiq.billz.io"}
    digits = re.sub(r"\D", "", str(b.get("phone") or ""))
    if len(digits) == 9:
        digits = "998" + digits
    if not re.fullmatch(r"\d{11,13}", digits):
        return 400, {"error": "Telefon raqamni to'liq yozing, masalan +998 90 123 45 67"}
    phone = "+" + digits
    pw = str(b.get("password") or "")
    old = bzp_cfg()
    if not pw:
        if old["password"] and old["phone"] == phone and old["host"] == host:
            pw = old["password"]
        else:
            return 400, {"error": "BILLZ panel parolini kiriting"}
    if len(pw) > 256:
        return 400, {"error": "Parol juda uzun"}
    c = {"host": host, "phone": phone, "password": pw, "device": old["device"] or str(uuid.uuid4())}
    tok = bzp_login(c)
    st, j = _bzp_http(host, "GET", "v1/gl-transaction?" + urlencode(
        {"limit": 1, "page": 1, "start_date": now_local().date().isoformat(), "is_all_transactions": "true",
         "type": "expense"}), token=tok)
    if st == 403:
        raise BillzError("Kirildi, lekin bu foydalanuvchida «Moliya → Tranzaksiyalar» ni ko'rish ruxsati yo'q.")
    if st != 200:
        raise BillzError(f"Kirildi, lekin rasxodlar ochilmadi ({st}).")
    bc["panel"] = {**c, "connected_at": fmt_time(now_local())}
    CFG["billz"] = bc
    save_config(CFG)
    BZP_AUTH.update(token=tok, key=(host, phone, pw))
    BZX_CACHE.clear()
    return 200, {"ok": True, **bzp_public()}


# ----------------------------------------------------------------- SalesDoc rasxodlari (faqat o'qish)
# SalesDoc'da API yo'q: dashboard foydalanuvchi logini bilan kirib, "Расходы" sahifasidagi jadvalni o'qiydi.
# Hech qanday forma yuborilmaydi (kirishdan tashqari) — SalesDoc'dagi ma'lumot o'zgarmaydi.
SD_LOCK = threading.Lock()
SD_SESS = {"cookies": {}, "user": None, "host": None}
SD_CACHE = {}
SD_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Davomat-dashboard"


class SalesDocError(Exception):
    pass


def sd_cfg():
    c = {"host": "rafiq.salesdoc.io", "username": "", "password": "", "connected_at": None}
    c.update(CFG.get("salesdoc") or {})
    return c


def _sd_http(host, method, path, form=None, cookies=None, timeout=60, xhr=False):
    hdr = {"User-Agent": SD_UA, "Accept": "application/json, text/plain, */*" if xhr else "text/html,*/*"}
    if xhr:
        hdr["X-Requested-With"] = "XMLHttpRequest"
    data = None
    if form is not None:
        from urllib.parse import urlencode
        data = urlencode(form).encode("utf-8")
        hdr["Content-Type"] = "application/x-www-form-urlencoded"
    if cookies:
        hdr["Cookie"] = "; ".join(f"{k}={v}" for k, v in cookies.items())
    try:
        conn = http.client.HTTPSConnection(host, timeout=timeout)
        try:
            conn.request(method, path, data, hdr)
            r = conn.getresponse()
            raw = r.read()
            got = {}
            for k, v in r.getheaders():
                if k.lower() == "set-cookie":
                    nv = v.split(";", 1)[0]
                    if "=" in nv:
                        n, val = nv.split("=", 1)
                        got[n.strip()] = val.strip()
            return r.status, r.getheader("Location"), got, raw.decode("utf-8", "ignore")
        finally:
            conn.close()
    except Exception as e:
        raise SalesDocError(f"SalesDoc serveriga ulanib bo'lmadi ({type(e).__name__}). Internetni tekshiring.")


def _sd_is_login(page):
    return "LoginForm[username]" in page


def sd_login(host, username, password):
    st, _, ck, _ = _sd_http(host, "GET", "/site/login")
    cookies = {k: v for k, v in ck.items() if v and v != "deleted"}
    st, loc, ck, page = _sd_http(host, "POST", "/site/login", {
        "LoginForm[username]": username, "LoginForm[password]": password, "LoginForm[rememberMe]": "1"}, cookies)
    for k, v in ck.items():
        if v and v != "deleted":
            cookies[k] = v
        else:
            cookies.pop(k, None)
    if st not in (301, 302, 303) and (_sd_is_login(page) or st >= 400):
        raise SalesDocError("SalesDoc login yoki parolni qabul qilmadi. SalesDoc saytiga kiradigan login/parolni tekshiring.")
    return cookies


class _SdTables(html.parser.HTMLParser):
    """Sahifadagi hamma jadvallarni (sarlavha + qatorlar matni) yig'adi."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables, self.stack = [], []

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self.stack.append({"head": [], "rows": [], "row": None, "cell": None, "in_head": False})
            return
        if not self.stack:
            return
        t = self.stack[-1]
        if tag == "thead":
            t["in_head"] = True
        elif tag == "tr":
            t["row"] = {"cells": [], "id": None, "summa": None}
        elif tag in ("td", "th") and t["row"] is not None:
            t["cell"] = []
        elif tag == "input" and t["row"] is not None:
            a = dict(attrs)
            if a.get("data-consumption-id"):
                t["row"]["id"] = a["data-consumption-id"]
        elif tag == "a" and t["row"] is not None:
            a = dict(attrs)
            if "update" in (a.get("class") or "").split() and a.get("summa"):
                t["row"]["summa"] = a["summa"]  # aniq summa (tiyinlari bilan)

    def handle_endtag(self, tag):
        if not self.stack:
            return
        t = self.stack[-1]
        if tag == "table":
            self.tables.append(self.stack.pop())
        elif tag == "thead":
            t["in_head"] = False
        elif tag in ("td", "th") and t["row"] is not None and t["cell"] is not None:
            t["row"]["cells"].append(" ".join("".join(t["cell"]).split()))
            t["cell"] = None
        elif tag == "tr" and t["row"] is not None:
            if t["in_head"]:
                t["head"] = t["row"]["cells"]
            else:
                t["rows"].append(t["row"])
            t["row"] = None

    def handle_data(self, data):
        if self.stack and self.stack[-1]["cell"] is not None:
            self.stack[-1]["cell"].append(data)


def _sd_num(s):
    s = (s or "").replace("\xa0", "").replace(" ", "").replace(",", "")
    try:
        return float(s)
    except ValueError:
        return 0.0


def _sd_date(s):
    m = re.match(r"(\d{2})\.(\d{2})\.(\d{4})(?:\s+(\d{2}:\d{2}(?::\d{2})?))?", s or "")
    if not m:
        return ""
    d = f"{m.group(3)}-{m.group(2)}-{m.group(1)}"
    return d + (" " + m.group(4) if m.group(4) else "")


def sd_parse(page):
    p = _SdTables()
    p.feed(page)
    cols = {"ИД": "id", "Фонд": "fund", "Статья расхода": "article", "Касса": "cashbox", "Сумма": "amount",
            "Валюта": "currency", "Дата расхода": "date", "Дата создания": "created", "Кто добавил": "author",
            "Комментарий": "comment"}
    for t in p.tables:
        if not {"Фонд", "Сумма", "Дата расхода"} <= set(t["head"]):
            continue
        idx = {cols[h]: i for i, h in enumerate(t["head"]) if h in cols}
        out = []
        for r in t["rows"]:
            c = r["cells"]
            g = lambda k: c[idx[k]] if k in idx and idx[k] < len(c) else ""
            rid = r["id"] or g("id")
            if not (rid and rid.isdigit()):
                continue
            out.append({"id": int(rid), "fund": g("fund"), "article": g("article"), "cashbox": g("cashbox"),
                        "amount": _sd_num(r["summa"] or g("amount")), "currency": g("currency"), "date": _sd_date(g("date")),
                        "created": _sd_date(g("created")), "author": g("author"), "comment": g("comment")})
        return out
    raise SalesDocError("SalesDoc'dagi rasxodlar jadvali topilmadi (sahifa tuzilishi o'zgargan bo'lishi mumkin).")


def sd_fetch(d1, d2):
    c = sd_cfg()
    if not c["username"]:
        raise SalesDocError("SalesDoc ulanmagan. Sozlamalar → SalesDoc bo'limida login/parolni kiriting.")
    path = f"/finans/consumption?dateType=DATE&datestart={d1}&endstart={d2}"
    with SD_LOCK:
        if SD_SESS["user"] != c["username"] or SD_SESS["host"] != c["host"]:
            SD_SESS.update(cookies={}, user=c["username"], host=c["host"])
        for attempt in range(2):
            if not SD_SESS["cookies"]:
                SD_SESS["cookies"] = sd_login(c["host"], c["username"], c["password"])
            st, loc, ck, page = _sd_http(c["host"], "GET", path, cookies=SD_SESS["cookies"], timeout=90)
            if st == 200 and not _sd_is_login(page):
                return sd_parse(page)
            SD_SESS["cookies"] = {}  # sessiya eskirgan — qayta kiramiz
        raise SalesDocError(f"SalesDoc rasxodlar sahifasini bermadi (HTTP {st}).")


def sd_get(path, what, xhr=False, timeout=120):
    """SalesDoc sahifasi yoki JSON (faqat o'qish). Sessiya eskirgan bo'lsa bir marta qayta kiradi."""
    c = sd_cfg()
    if not c["username"]:
        raise SalesDocError("SalesDoc ulanmagan. Sozlamalar → SalesDoc bo'limida login/parolni kiriting.")
    with SD_LOCK:
        if SD_SESS["user"] != c["username"] or SD_SESS["host"] != c["host"]:
            SD_SESS.update(cookies={}, user=c["username"], host=c["host"])
        st = 0
        for attempt in range(2):
            if not SD_SESS["cookies"]:
                SD_SESS["cookies"] = sd_login(c["host"], c["username"], c["password"])
            st, loc, ck, page = _sd_http(c["host"], "GET", path, cookies=SD_SESS["cookies"], timeout=timeout, xhr=xhr)
            if st == 200 and not _sd_is_login(page):
                return page
            if st in (403, 404):
                break
            SD_SESS["cookies"] = {}
        raise SalesDocError(f"SalesDoc {what} bermadi (HTTP {st})" + (" — bu foydalanuvchiga ruxsat yo'q bo'lishi mumkin." if st == 403 else "."))


def _norm_pname(s):
    s = (s or "").lower().replace("ё", "е")
    for a in "ʻ’`ʼ‘":
        s = s.replace(a, "'")
    return re.sub(r"[^0-9a-zа-яўқғҳ]+", "", s)


def _norm_bc(s):
    s = re.sub(r"\D", "", str(s or "")).lstrip("0")
    return s if len(s) >= 6 else ""


def sd_stock():
    """SalesDoc omboridagi qoldiq (tovar bo'yicha): haqiqiy qoldiq, yangi buyurtmalarga band, sotish mumkin + shtrix-kod."""
    def load():
        p = _SdTables()
        p.feed(sd_get("/stock/stock/detail", "ombor qoldig'ini"))
        tab = next((t for t in p.tables if "Ид" in t["head"]
                    and any(h.startswith("Фактический остаток") for h in t["head"])), None)
        if not tab:
            raise SalesDocError("SalesDoc ombor qoldig'i jadvali topilmadi (sahifa tuzilishi o'zgargan bo'lishi mumkin).")
        H = tab["head"]
        ix = lambda pre: next((i for i, h in enumerate(H) if h.startswith(pre)), None)
        i0, iid, iname = ix("#"), ix("Ид"), ix("Название")
        ifact, inew, iav = ix("Фактический остаток"), ix("Новые заявки"), ix("Доступно")
        cat = {}
        try:
            raw = json.loads(sd_get("/settings/api/get-products", "tovarlar ro'yxatini", xhr=True))
            rows = list(raw.values()) if isinstance(raw, dict) else list(raw)
            h = rows[0]
            ci, cn = h.index("id"), h.index("name")
            cbs = [h.index(k) for k in ("barcode", "piece_barcode", "gtin", "block_barcode", "box_barcode") if k in h]
            for r in rows[1:]:
                cat[str(r[ci])] = (r[cn] or "", [r[i] for i in cbs if r[i]])
        except (SalesDocError, ValueError, IndexError, TypeError, AttributeError):
            pass
        items = []
        for r in tab["rows"]:
            c = r["cells"]
            if ifact is None or len(c) <= ifact or c[ifact] == "" or (i0 is not None and c[i0].strip()):
                continue                      # kategoriya qatori (raqamlangan) — jami, tovar emas
            sid = c[iid] if iid is not None and iid < len(c) else ""
            if cat and sid not in cat:
                continue
            fact = _sd_num(c[ifact])
            new = _sd_num(c[inew]) if inew is not None and inew < len(c) else 0
            av = _sd_num(c[iav]) if iav is not None and iav < len(c) else fact - new
            if not (fact or av):
                continue
            name = (c[iname] if iname is not None and iname < len(c) else "") or cat.get(sid, ("", []))[0]
            items.append({"id": sid, "name": name, "qty": fact, "reserved": new, "avail": av,
                          "barcodes": [str(b) for b in cat.get(sid, ("", []))[1]]})
        return {"items": items, "barcodes": bool(cat), "fetched": fmt_time(now_local())}
    return billz_cached(("sdstock",), load, ttl=600)


def sklad_match(P):
    """SalesDoc ombori qoldig'ini BILLZ tovarlariga bog'laydi: avval shtrix-kod, keyin aynan bir xil nom.
    -> ({billz_id: {...}}, [bog'lanmaganlar], ma'lumot)"""
    sd = sd_stock()
    by_bc, by_name = {}, {}
    for pid, p in P.items():
        for b in [p.get("barcode")] + list(p.get("additional_barcodes") or []):
            nb = _norm_bc(b)
            if nb:
                by_bc.setdefault(nb, pid)
        nn = _norm_pname(p.get("name"))
        if nn:
            by_name.setdefault(nn, []).append(pid)
    out, un, how = {}, [], {"shtrix-kod": 0, "nomi": 0}
    for it in sd["items"]:
        pid, h = None, None
        nb = next((n for n in map(_norm_bc, it["barcodes"]) if n in by_bc), None)
        if nb:
            pid, h = by_bc[nb], "shtrix-kod"
        else:
            c = by_name.get(_norm_pname(it["name"])) or []
            if c:
                pid, h = c[0], "nomi"
        if not pid:
            un.append({**it, "barcode": ", ".join(it["barcodes"][:2])})
            continue
        how[h] += 1
        o = out.setdefault(pid, {"qty": 0, "reserved": 0, "avail": 0, "sd_names": [], "by": h})
        o["qty"] += it["qty"]
        o["reserved"] += it["reserved"]
        o["avail"] += it["avail"]
        o["sd_names"].append(it["name"])
    return out, un, {"items": len(sd["items"]), "matched": len(sd["items"]) - len(un), "how": how,
                     "barcodes": sd["barcodes"], "fetched": sd["fetched"]}


def sd_store(d1, d2, rows):
    """Davr uchun bazadagi nusxani SalesDoc'dagisi bilan bir xil qiladi (o'chirilganlar ham o'chadi)."""
    with db.lock:
        c = db.conn
        c.execute("DELETE FROM expenses WHERE date BETWEEN ? AND ?", (d1, d2))
        c.executemany("INSERT OR REPLACE INTO expenses(id, date, fund, article, cashbox, amount, currency, comment, "
                      "created, author, fetched) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                      [(r["id"], r["date"], r["fund"], r["article"], r["cashbox"], r["amount"], r["currency"],
                        r["comment"], r["created"], r["author"], time.time()) for r in rows])
        c.commit()


def expenses_report(d1, d2, fresh=False):
    key = (d1, d2)
    hit = SD_CACHE.get(key)
    err = None
    if fresh or not hit or time.time() - hit[0] > 120:
        try:
            rows = sd_fetch(d1, d2)
            rows = [r for r in rows if d1 <= r["date"] <= d2]
            sd_store(d1, d2, rows)
            SD_CACHE[key] = hit = (time.time(), rows)
        except SalesDocError as e:
            err = str(e)
    if hit and not err:
        at, rows = hit
    else:
        rows = db.q("SELECT id, date, fund, article, cashbox, amount, currency, comment, created, author "
                    "FROM expenses WHERE date BETWEEN ? AND ? ORDER BY date, id", (d1, d2))
        f = db.q("SELECT MAX(fetched) AS f FROM expenses WHERE date BETWEEN ? AND ?", (d1, d2))
        at = f[0]["f"] if f and f[0]["f"] else None
        if err:
            err += (" Oxirgi saqlangan ma'lumot ko'rsatilmoqda." if rows else "")
    rows = sorted(rows, key=lambda r: (r["date"], r["id"]), reverse=True)
    return {"connected": True, "from": d1, "to": d2, "rows": rows, "error": err,
            "fetched": fmt_time(datetime.fromtimestamp(at)) if at else None}


def sd_public():
    c = sd_cfg()
    return {"connected": bool(c["username"] and c["password"]), "host": c["host"], "username": c["username"],
            "connected_at": c["connected_at"]}


def sd_save(b):
    if b.get("disconnect"):
        CFG["salesdoc"] = {}
        save_config(CFG)
        SD_SESS.update(cookies={}, user=None, host=None)
        SD_CACHE.clear()
        return 200, {"ok": True, **sd_public()}
    host = str(b.get("host") or "rafiq.salesdoc.io").strip().lower()
    host = re.sub(r"^https?://", "", host).split("/")[0]
    user = str(b.get("username") or "").strip()
    pw = str(b.get("password") or "")
    if not re.fullmatch(r"[a-z0-9-]+\.salesdoc\.io", host):
        return 400, {"error": "Manzil noto'g'ri. Masalan: rafiq.salesdoc.io"}
    if not user or len(user) > 128:
        return 400, {"error": "SalesDoc loginini kiriting"}
    if not pw:
        if sd_cfg()["password"] and sd_cfg()["username"] == user and sd_cfg()["host"] == host:
            pw = sd_cfg()["password"]
        else:
            return 400, {"error": "SalesDoc parolini kiriting"}
    if len(pw) > 256:
        return 400, {"error": "Parol juda uzun"}
    cookies = sd_login(host, user, pw)
    st, _, _, page = _sd_http(host, "GET", "/finans/consumption?dateType=DATE", cookies=cookies, timeout=90)
    if st != 200 or _sd_is_login(page):
        raise SalesDocError("SalesDoc'ga kirildi, lekin rasxodlar sahifasi ochilmadi — bu foydalanuvchida "
                            "«Расходы» bo'limiga ruxsat bormi?")
    sd_parse(page)
    CFG["salesdoc"] = {"host": host, "username": user, "password": pw, "connected_at": fmt_time(now_local())}
    save_config(CFG)
    with SD_LOCK:
        SD_SESS.update(cookies=cookies, user=user, host=host)
    SD_CACHE.clear()
    return 200, {"ok": True, **sd_public()}


# ----------------------------------------------------------------- Qarzdorlik: SalesDoc + qo'lda yuritiladigan qarzlar
# SalesDoc "Долги по заказам" (/clients/computation) har buyurtma bo'yicha faqat JAMI yopilgan summani beradi —
# qaysi kuni yopilgani yo'q. Shuning uchun har kuni ertalab (00:05) yopilmagan buyurtmalar nusxasi bazaga yoziladi.
# Hisob faqat Excel'ning «sales» varag'idagi qarzlar bo'yicha: boshlang'ich qarz (Excel) -> qancha uchirildi -> qancha qoldi.
# Excel'da yo'q qarzlar (yangi yuklar, Excel'ga kirmagan buyurtmalar) hisobga kirmaydi.
# SalesDoc qatori: kalit — mijoz + valyuta + buyurtma sanasi. Shu kalit bo'yicha SalesDoc'da hozir ochiq qolgan qarz —
# «qoldi» (Excel summasidan oshmaydi); ro'yxatdan chiqib ketgan bo'lsa — 0 (to'liq uchirilgan).
# Kunlik/oylik hisobot: har kuni 00:05 da olingan nusxa (kun boshi holati) bilan solishtiriladi.
# Qo'lda yuritiladigan qatorlar (o'zimizning do'kon va xodimlar, Garnier, Linko): uchirilgani dashboard'da kiritiladi.
# Mijozga javobgar, holat, beriladigan sana va izoh dashboard'da saqlanadi.
# SalesDoc'dagi ma'lumot o'zgarmaydi (faqat o'qiladi).
SD_DEBT_PATH = ("/clients/computation/AjaxIndex?type=debt&length=-1&status={st}&page=index&noFormatting=y"
                "&search[value]=&search[regex]=false&datestart=&endstart=&datestart_srok=&endstart_srok=")
SD_DEBT_SNAP_AT = (0, 5)          # har kuni 00:05 dan keyin kun boshi nusxasi
SD_DEBT_KEEP_DAYS = 400
SD_DEBT_STATE = {"try_at": 0, "send_try": 0, "error": None}
SD_OPEN_CACHE = {}
DQ_HOLAT = ["Unadigan", "Unmaydigon", "Nomalum"]
DQ_SRC = {"salesdoc": "SalesDoc", "qolda": "Qo'lda", "garnier": "Garnier", "linko": "Linko"}
DQ_NONE = "— (belgilanmagan)"
# «O'zimizning magazinlar» tugmasi shu mijozlarni ko'rsatadi (nomi dq_ckey bo'yicha solishtiriladi)
DQ_OWN_SHOPS = ["Ubaydulloh UZ", "Nodirxon Do'kon", "Sherxon Do'kon Bozor", "Rafiq", "Aravon Mini Market"]
# SalesDoc'da bir nechta mijoz bo'lib turgan, dashboard'da bitta ko'rinadigan mijozlar: {SalesDoc nomi: dashboard nomi}.
# Excel'da bu mijoz qo'lda yozilgan bo'lsa ham, qarzi SalesDoc buyurtmalari bo'yicha kuzatiladi (dq_alias_fix).
DQ_ALIAS = {"Rafiq Чархий": "Rafiq", "Rafiq Навоий": "Rafiq", "Rafiq Космонавт": "Rafiq"}
DQ_STAFF = "Hodimlar"           # javobgari yoki agenti shu — hodim qarzi
DQ_STAFF_RE = re.compile(r"ишхак|ишхақ|ishhaq|ishxaq|ishhak|ishxak")   # nomida «иш хаки»
DQ_PERIODS = (1, 7, 15, 30)
DQ_OLD_FROM = "2026-01-01"      # Excel'ga kirmagan eski yuklar — shu sanadan (yil boshidan) beri chiqqanlari
DQ_OLD_SKIP_AGENTS = ("Ofis",)  # ichki hisoblar (tekshiruv, sklad, «Ritmga o'tgan tovarlar») — qarzdorlikka kirmaydi


def dq_is_staff(client, javobgar=None, agent=None):
    """Hodim qarzi — mijoz nomida «иш хаки» (ish haqi) bo'lsa yoki javobgari «Hodimlar» bo'lsa (agentiga qaralmaydi)."""
    return bool(DQ_STAFF_RE.search(dq_ckey(client))) or _jkey(javobgar or "") == _jkey(DQ_STAFF)


def _sd_cur(c):
    return "usd" if re.search(r"доллар|usd|\$", c or "", re.I) else "uzs"


def dq_ckey(name):
    """Mijoz kaliti: kichik harf, faqat harf va raqamlar (Excel va SalesDoc'dagi yozilishi bir xil bo'lsin)."""
    s = (name or "").lower().replace("ё", "е")
    for a in "ʻ’`ʼ‘'\\":
        s = s.replace(a, "")
    s = re.sub(r"[\W_]+", "", s)
    return _DQ_ALIAS_K.get(s, s) if _DQ_ALIAS_K else s


def _dq_key0(name):
    s = (name or "").lower().replace("ё", "е")
    for a in "ʻ’`ʼ‘'\\":
        s = s.replace(a, "")
    return re.sub(r"[\W_]+", "", s)


_DQ_ALIAS_K = {}
_DQ_ALIAS_K.update({_dq_key0(a): _dq_key0(b) for a, b in DQ_ALIAS.items()})
DQ_ALIAS_TARGETS = {_dq_key0(b): b for b in DQ_ALIAS.values()}


def _sd_debt_rows(status, timeout=240):
    raw = sd_get(SD_DEBT_PATH.format(st=status), "qarzlar ro'yxatini", xhr=True, timeout=timeout)
    try:
        data = json.loads(raw).get("data")
    except (ValueError, AttributeError):
        data = None
    if not isinstance(data, list):
        raise SalesDocError("SalesDoc qarzlar ro'yxati tushunarsiz ko'rinishda keldi (sahifa tuzilishi o'zgargan bo'lishi mumkin).")
    return [r for r in data if isinstance(r, dict) and r.get("id")]


def _sd_num(v):
    try:
        return float(str(v or 0).replace(",", "").replace(" ", ""))
    except ValueError:
        return 0.0


def sd_open_debts(max_age=0):
    """SalesDoc'dagi yopilmagan buyurtmalar (qarzlar) — hozirgi holat. {buyurtma_id: {...}}"""
    hit = SD_OPEN_CACHE.get("v")
    if max_age and hit and time.time() - hit[0] < max_age:
        return hit[1]
    out = {}
    for r in _sd_debt_rows(2):
        dolg = float(r.get("dolg") or 0)
        if dolg >= -0.005:            # manfiy — mijoz qarzi; 0 yoki musbat — qarz yo'q (ortiqcha to'lov)
            continue
        out[str(r["id"])] = {"client_id": str(r.get("client_id") or ""), "client": (r.get("client") or "").strip(),
                             "tel": _fmt_phone(r.get("tel")), "agent": (r.get("agent") or "").strip(),
                             "exp": (r.get("exp") or "").strip(), "currency": _sd_cur(r.get("currency")),
                             "odate": _sd_date(r.get("date"))[:10], "summa": -float(r.get("summa") or 0), "debt": -dolg,
                             "srok": _sd_date(r.get("date_exp"))[:10], "closed": abs(_sd_num(r.get("computation"))),
                             "firm": (r.get("firm_name") or "").strip()}
    prev = len(hit[1]) if hit else (db.q("SELECT rows FROM sd_debt_days ORDER BY date DESC LIMIT 1") or [{"rows": 0}])[0]["rows"]
    _src_full("SalesDoc", len(out), prev or 0)
    SD_OPEN_CACHE["v"] = (time.time(), out)
    return out


SRC_LOW = {}


def _src_full(name, n, prev):
    """Manba ro'yxati to'liqmi: ochiq buyurtmalar soni birdan 30% dan ko'p kamaysa — chala javob deb qabul qilinmaydi
    (yo'qolgan buyurtma «to'landi» bo'lib ko'rinmasin). 15 daqiqa davomida shu holat takrorlansa — haqiqiy deb olinadi."""
    if prev < 100 or n >= prev * 0.7:
        SRC_LOW.pop(name, None)
        return
    lo = SRC_LOW.get(name)
    if not lo or abs(lo[0] - n) > max(3, lo[0] * 0.05):
        SRC_LOW[name] = lo = (n, time.time())
    if time.time() - lo[1] < 900:
        raise SalesDocError(f"{name} chala javob berdi ({prev} o'rniga {n} ta buyurtma) — oxirgi to'liq ma'lumot ko'rsatilyapti")
    SRC_LOW.pop(name, None)


DQ_STALE = 3600        # shuncha soniyagacha eski ma'lumot sahifaga darhol beriladi, yangisi fonda olinadi
DQ_BG = {"busy": False, "try_at": 0, "error": ""}
DQ_BG_LOCK = threading.Lock()


def dq_bg_refresh(pays=None):
    """SalesDoc, Garnier, Linko qarzlari va to'lovlarini fonda yangilaydi (bir vaqtda bittasi). pays — (d1, d2)."""
    with DQ_BG_LOCK:
        if DQ_BG["busy"] or time.time() - DQ_BG["try_at"] < 20:
            return
        DQ_BG.update(busy=True, try_at=time.time())

    def run():
        try:
            err = ""
            if sd_cfg()["username"]:
                try:
                    sd_open_debts()
                except SalesDocError as e:
                    err = str(e)
            for f in FIRMS:
                if firm_on(f):
                    firm_open(f)
            for f in ([None] if sd_cfg()["username"] else []) + [f for f in FIRMS if FIRMS[f]["kind"] == "salesdoc" and firm_on(f)]:
                if pays:
                    try:
                        sd_payments(*pays, f, max_age=0)
                    except SalesDocError:
                        pass
            DQ_BG["error"] = err
        except Exception as e:
            DQ_BG["error"] = str(e)
        finally:
            DQ_BG["busy"] = False
    threading.Thread(target=run, daemon=True).start()


def sd_open_view(max_age):
    """Sahifa uchun: (buyurtmalar, olingan vaqti, ogohlantirish). SalesDoc javobi kutilmaydi: oxirgi ma'lumot bor
    bo'lsa — o'sha (yangisi fonda olinadi); SalesDoc ishlamasa — oxirgi to'g'ri holat yoki oxirgi kun nusxasi."""
    hit = SD_OPEN_CACHE.get("v")
    if hit and max_age and time.time() - hit[0] < DQ_STALE:
        if time.time() - hit[0] >= max_age:
            dq_bg_refresh()
        w = DQ_BG["error"] if time.time() - hit[0] >= max_age else ""
        return hit[1], fmt_time(now_local() - timedelta(seconds=time.time() - hit[0])), w
    try:
        return sd_open_debts(max_age), fmt_time(now_local()), ""
    except SalesDocError as e:
        hit = SD_OPEN_CACHE.get("v")
        if hit:
            return hit[1], fmt_time(now_local() - timedelta(seconds=time.time() - hit[0])), str(e)
        r = db.q("SELECT date, taken FROM sd_debt_days WHERE taken LIKE '____-__-__T%' ORDER BY date DESC LIMIT 1")
        if not r:
            raise
        return _sd_snap(r[0]["date"]), r[0]["taken"], str(e)


def _snap_insert(c, day, rows):
    c.executemany("INSERT OR REPLACE INTO sd_debt_snap(date, oid, client_id, client, tel, agent, exp, currency, odate, summa, debt, srok) "
                  "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                  [(day, k, r["client_id"], r["client"], r["tel"], r["agent"], r["exp"], r["currency"], r["odate"],
                    r["summa"], r["debt"], r.get("srok") or "") for k, r in rows.items()])


def sd_debt_snapshot(day):
    rows = sd_open_debts()
    taken = fmt_time(now_local())
    with db.lock:
        c = db.conn
        c.execute("DELETE FROM sd_debt_snap WHERE date=?", (day,))
        _snap_insert(c, day, rows)
        c.execute("INSERT OR REPLACE INTO sd_debt_days(date, taken, rows, sent) VALUES(?,?,?,"
                  "(SELECT sent FROM sd_debt_days WHERE date=?))", (day, taken, len(rows), day))
        old = (now_local().date() - timedelta(days=SD_DEBT_KEEP_DAYS)).isoformat()
        c.execute("DELETE FROM sd_debt_snap WHERE date<?", (old,))
        c.execute("DELETE FROM sd_debt_days WHERE date<?", (old,))
        c.commit()
    return len(rows)


def _sd_snap(day):
    return {r["oid"]: r for r in db.q("SELECT * FROM sd_debt_snap WHERE date=?", (day,))}


def dq_meta():
    return {r["ckey"]: r for r in db.q("SELECT * FROM dq_meta")}


def _jkey(n):
    return " ".join((n or "").lower().split())


DQ_PERSON = {"umid tolipov": "Tolipov Umidjon"}      # bitta odamning boshqacha yozilgan ismi (egasi tasdiqlagan)


def dq_person(name):
    name = " ".join((name or "").split())
    return DQ_PERSON.get(_jkey(name), name)


def dq_jav_name(name):
    """Javobgar nomi: katta-kichik harf yoki bo'shliq farqi bilan yozilgan bo'lsa ham — bazadagi yozilishi bilan bitta."""
    name = dq_person(name)[:100]
    for r in db.q("SELECT DISTINCT javobgar FROM dq_meta WHERE javobgar<>''"):
        if _jkey(r["javobgar"]) == _jkey(name):
            return r["javobgar"]
    return name


def dq_info():
    return {r["k"]: r["v"] for r in db.q("SELECT k, v FROM dq_info")}


def sd_paid_info():
    days = db.q("SELECT date, taken, rows, sent FROM sd_debt_days ORDER BY date")
    info = dq_info()
    return {"connected": bool(sd_cfg()["username"]), "days": days, "first": info.get("base_day"),
            "label": info.get("label"), "error": SD_DEBT_STATE["error"]}


def _next_day(d):
    return (date.fromisoformat(d) + timedelta(days=1)).isoformat()


def _ddmm(d):
    return f"{d[8:]}.{d[5:7]}.{d[:4]}"


def dq_alias_fix(live_rows=None):
    """DQ_ALIAS mijozlari: dq_base'dagi SalesDoc'dan boshqa (qo'lda) qatorlari o'rniga SalesDoc buyurtmalari qo'yiladi.
    Boshlang'ich summa — Excel kunidan keyingi birinchi kun boshi nusxasidagi qarz (nusxa yo'q bo'lsa — hozirgi qarz).
    Qayta chaqirilsa hech narsa qilmaydi (qo'lda qator qolmagan bo'lsa)."""
    tg = list(DQ_ALIAS_TARGETS)
    if not tg:
        return False
    qm = ",".join("?" * len(tg))
    old = db.q(f"SELECT * FROM dq_base WHERE ckey IN ({qm}) AND source<>'salesdoc'", tg)
    if not old:
        return False
    base_day = dq_info().get("base_day") or ""
    snap = db.q("SELECT MIN(date) AS d FROM sd_debt_snap WHERE date>=?", (base_day,))
    day = snap[0]["d"] if snap and snap[0]["d"] else ""
    rows = list(_sd_snap(day).values()) if day else list((live_rows if live_rows is not None else sd_open_debts(0)).values())
    new = {}
    for r in rows:
        ck = dq_ckey(r.get("client"))
        if ck not in DQ_ALIAS_TARGETS or float(r.get("debt") or 0) <= 0.005:
            continue
        x = new.setdefault((ck, r["currency"], r.get("odate") or ""), {"agent": r.get("agent") or "", "tel": r.get("tel") or "", "amount": 0.0})
        x["amount"] += float(r["debt"])
        x["tel"] = x["tel"] or r.get("tel") or ""
    fixed = {ck for ck, _, _ in new}
    if not fixed:
        return False                     # SalesDoc'da hali topilmadi — qo'lda qatorlar o'z joyida qoladi
    tel = {o["ckey"]: o["tel"] for o in old if o["tel"]}
    with db.lock:
        c = db.conn
        c.executemany("DELETE FROM dq_base WHERE ckey=? AND source<>'salesdoc'", [(ck,) for ck in fixed])
        c.executemany("DELETE FROM dq_base WHERE ckey=? AND source='salesdoc'", [(ck,) for ck in fixed])
        c.executemany("INSERT INTO dq_base(ckey, source, currency, odate, client, agent, tel, amount) VALUES(?,?,?,?,?,?,?,?)",
                      [(k[0], "salesdoc", k[1], k[2], DQ_ALIAS_TARGETS[k[0]], x["agent"], x["tel"] or tel.get(k[0], ""),
                        round(x["amount"], 2)) for k, x in new.items()])
        c.commit()
    print(f"[qarzdorlik] {', '.join(DQ_ALIAS_TARGETS[k] for k in fixed)} SalesDoc buyurtmalariga o'tkazildi "
          f"({day or 'hozirgi qarz'}, {len(new)} qator)", flush=True)
    return True


# --- Garnier va Linko: qarzlari boshqa tizimlarda (Garnier — alohida SalesDoc, Linko — app.linko.uz).
# Ulangan bo'lsa Excel'dagi Garnier/Linko qatorlari o'sha tizimdagi ochiq qarz bo'yicha kuzatiladi (qo'lda kiritish
# shart emas). Excel qatorlarida yuk sanasi yo'q, shuning uchun mijoz bo'yicha solishtiriladi: Excel kunigacha
# (shu kun ham) chiqqan buyurtmalardagi qolgan qarz — «qoldi». Excel summasidan ortig'i «eski yuk» bo'lib, Excel'dan
# keyingi yuklar «yangi yuk» bo'lib qo'shiladi. Mijoz o'sha tizimda topilmasa — avvalgidek qo'lda. Ikkala tizimdan ham faqat O'QILADI.
FIRMS = {"garnier": {"name": "Garnier", "kind": "salesdoc", "cfg": "salesdoc_garnier", "host": "rafiqgarnier.salesdoc.io"},
         "linko": {"name": "Linko", "kind": "linko", "cfg": "linko", "host": ""}}
FIRM_STATE = {f: {"error": None, "ok_at": None, "fail_at": 0, "try_at": 0} for f in FIRMS}
FIRM_CACHE = {}
FIRM_SESS = {f: {"cookies": {}, "key": None} for f in FIRMS}
FIRM_LOCKS = {f: threading.Lock() for f in FIRMS}


def firm_cfg(f):
    c = {"host": FIRMS[f]["host"], "username": "", "password": "", "token": "", "connected_at": None}
    c.update(CFG.get(FIRMS[f]["cfg"]) or {})
    return c


def firm_on(f):
    c = firm_cfg(f)
    return bool(c["host"] and c["username"] and c["password"])


def dq_fkey(name):
    """Garnier/Linko mijozini solishtirish kaliti: Excel'dagi nom oxiridagi «(9828)» kabi kod hisobga olinmaydi."""
    return dq_ckey(re.sub(r"\s*\([^()]*\)\s*$", "", name or ""))


def _firm_sd_get(f, path, what, timeout=240):
    c, s = firm_cfg(f), FIRM_SESS[f]
    with FIRM_LOCKS[f]:
        if s["key"] != (c["host"], c["username"]):
            s.update(cookies={}, key=(c["host"], c["username"]))
        st = 0
        for _ in range(2):
            if not s["cookies"]:
                s["cookies"] = sd_login(c["host"], c["username"], c["password"])
            st, _, _, page = _sd_http(c["host"], "GET", path, cookies=s["cookies"], timeout=timeout, xhr=True)
            if st == 200 and not _sd_is_login(page):
                return page
            if st in (403, 404):
                break
            s["cookies"] = {}
    raise SalesDocError(f"{FIRMS[f]['name']} SalesDoc {what} bermadi (HTTP {st}).")


def _lk_http(server, method, path, body=None, token=None, timeout=90):
    hdr = {"User-Agent": SD_UA, "Accept": "application/json", "Content-Type": "application/json"}
    if token:
        hdr["Authorization"] = "Token " + token
    try:
        conn = http.client.HTTPSConnection(f"{server}.linko.uz", timeout=timeout)
        try:
            conn.request(method, "/ru/api/v1/" + path.lstrip("/"), json.dumps(body).encode("utf-8") if body is not None else None, hdr)
            r = conn.getresponse()
            raw = r.read()
        finally:
            conn.close()
    except Exception as e:
        raise SalesDocError(f"Linko serveriga ulanib bo'lmadi ({type(e).__name__}). Internetni va server nomini tekshiring.")
    try:
        j = json.loads(raw.decode("utf-8", "ignore") or "null")
    except ValueError:
        j = None
    return r.status, j


def lk_login(server, username, password):
    st, j = _lk_http(server, "POST", "main/user/auth/", {"can_handle_2fa": True, "username": username, "password": password})
    if isinstance(j, dict) and j.get("verify_by_sms"):
        raise SalesDocError("Linko bu akkaunt uchun SMS kod so'rayapti — bunday akkaunt bilan avtomatik ulanib bo'lmaydi. "
                            "SMS so'ramaydigan foydalanuvchi bilan ulang.")
    tok = j.get("token") if isinstance(j, dict) else None
    if st != 200 or not tok:
        raise SalesDocError("Linko login yoki parolni qabul qilmadi. Server nomi, login va parolni tekshiring.")
    return str(tok)


def _lk_get(f, path, timeout=90):
    c = firm_cfg(f)
    st = 0
    with FIRM_LOCKS[f]:
        for i in range(2):
            tok = c.get("token") or ""
            if not tok:
                tok = c["token"] = lk_login(c["host"], c["username"], c["password"])
                CFG.setdefault(FIRMS[f]["cfg"], {})["token"] = tok
                save_config(CFG)
            st, j = _lk_http(c["host"], "GET", path, token=tok, timeout=timeout)
            if st == 200 and isinstance(j, dict):
                return j
            if st in (401, 403) and i == 0:      # kalit eskirgan — qayta kiramiz
                c["token"] = ""
                continue
            break
    raise SalesDocError(f"Linko buyurtmalar ro'yxatini bermadi (HTTP {st}).")


def firm_rows(f, all_orders=False):
    """[(kalit, valyuta, yuk sanasi, qolgan qarz, agent, buyurtma summasi, mijoz nomi, buyurtma ID)] — ochiq qarzli buyurtmalar
    (all_orders — hammasi, qarzsizlari ham)."""
    out = []
    if FIRMS[f]["kind"] == "salesdoc":
        raw = _firm_sd_get(f, SD_DEBT_PATH.format(st=1 if all_orders else 2), "qarzlar ro'yxatini", timeout=300)
        try:
            data = json.loads(raw).get("data")
        except (ValueError, AttributeError):
            data = None
        if not isinstance(data, list):
            raise SalesDocError(f"{FIRMS[f]['name']} SalesDoc qarzlar ro'yxati tushunarsiz ko'rinishda keldi.")
        for r in data:
            if not (isinstance(r, dict) and r.get("id")):
                continue
            dolg = _sd_num(r.get("dolg"))
            debt = -dolg if dolg < -0.005 else 0.0
            if debt > 0.005 or all_orders:
                out.append((dq_fkey(r.get("client")), _sd_cur(r.get("currency")), _sd_date(r.get("date"))[:10], debt,
                            " ".join(str(r.get("agent") or "").split()), abs(_sd_num(r.get("summa"))),
                            " ".join(str(r.get("client") or "").split()), str(r["id"])))
        return out
    path, n = "sales/order/?exclude_cancelled=True&status=3&page_size=500", 0     # status 3 — yetkazilgan
    while path and n < 400:
        j = _lk_get(f, path)
        n += 1
        for o in j.get("results") or []:
            if not isinstance(o, dict):
                continue
            bal = max(_sd_num(o.get("total_balance")), 0.0)
            if bal <= 0.005 and not all_orders:
                continue
            cl, cur, u = o.get("client"), o.get("currency"), o.get("user")
            cur = (cur.get("name") if isinstance(cur, dict) else cur) or ""
            ag = " ".join(f"{u.get('first_name') or ''} {u.get('second_name') or ''}".split()) if isinstance(u, dict) else ""
            nm = " ".join(str(cl.get("name") or "").split()) if isinstance(cl, dict) else ""
            out.append((dq_fkey(nm), "usd" if re.search(r"usd|dollar|\$", str(cur), re.I) else "uzs",
                        str(o.get("created_date") or "")[:10], bal, ag, max(_sd_num(o.get("total_price")), bal), nm,
                        str(o.get("id") or "")))
        nx = j.get("next")
        if nx:
            u = urlsplit(str(nx))
            path = u.path.split("/api/v1/", 1)[-1] + (f"?{u.query}" if u.query else "")
        else:
            path = ""
    return out


def _firm_group(rows):
    g = {}
    for k, cur, od, d, *_ in rows:
        if d > 0.005:
            g[(k, cur, od)] = g.get((k, cur, od), 0.0) + d
    return g


def _firm_open_meta(rows):
    """Ochiq buyurtmalar: {(kalit, valyuta, sana): {summa, mijoz, agent}} — bugun chiqqan yangi yuklar uchun."""
    out = {}
    for r in rows:
        if r[3] > 0.005:
            x = out.setdefault(r[:3], {"summa": 0.0, "client": r[6], "agent": r[4], "tel": "", "ids": []})
            x["summa"] += r[5]
            if len(r) > 7 and r[7]:
                x["ids"].append((r[7], r[3], r[5]))
    return out


def firm_open_meta(f):
    hit = FIRM_CACHE.get(f)
    return hit[2] if hit and len(hit) > 2 else {}


def firm_open_view(f, max_age):
    """firm_open, lekin eski ma'lumot bor bo'lsa kutmaydi (yangisi fonda olinadi)."""
    hit = FIRM_CACHE.get(f)
    if hit and max_age and time.time() - hit[0] < DQ_STALE:
        if time.time() - hit[0] >= max_age:
            dq_bg_refresh()
        return hit[1]
    return firm_open(f, max_age)


def firm_open(f, max_age=0):
    """{(kalit, valyuta, yuk sanasi): qolgan qarz} — hozirgi holat. Olib bo'lmasa — oxirgi olingani yoki None."""
    hit, st = FIRM_CACHE.get(f), FIRM_STATE[f]
    if hit and max_age and time.time() - hit[0] < max_age:
        return hit[1]
    if time.time() - st["fail_at"] < 120:
        return hit[1] if hit else None
    try:
        rows = firm_rows(f)
        g = _firm_group(rows)
        _src_full(FIRMS[f]["name"], len(g), len(hit[1]) if hit else 0)
    except SalesDocError as e:
        st.update(error=f"{now_local().strftime('%d.%m %H:%M')} · {e}", fail_at=time.time())
        return hit[1] if hit else None
    FIRM_CACHE[f] = (time.time(), g, _firm_open_meta(rows))
    st.update(error=None, ok_at=fmt_time(now_local()))
    return g


def firm_known(f):
    try:
        return set(json.loads(dq_info().get(f"firm_keys:{f}") or "[]"))
    except ValueError:
        return set()


DQ_MATCH_DAYS = 7      # «Qo'lda» qator: shu nomli, shu valyutadagi va yuk sanasi ±7 kun ichidagi buyurtma qidiriladi


def orders_save(f, rows):
    """f tizimidagi hamma buyurtmalar (yopilganlari ham): [(mijoz kaliti, valyuta, yuk sanasi, summa, mijoz, agent)],
    kalit + valyuta + sana bo'yicha jamlangan."""
    g = {}
    for k, cur, od, sm, nm, ag in rows:
        if k and od:
            x = g.setdefault((k, cur, od), [k, cur, od, 0.0, nm, ag])
            x[3] = round(x[3] + (sm or 0.0), 2)
            x[5] = x[5] or ag
    keys = sorted(g.values())
    with db.lock:
        db.conn.execute("INSERT OR REPLACE INTO dq_info(k, v) VALUES(?,?)", (f"orders:{f}", json.dumps(keys, ensure_ascii=False)))
        db.conn.commit()


def orders_index(f):
    """{(mijoz kaliti, valyuta): [yuk sanalari]}"""
    try:
        keys = json.loads(dq_info().get(f"orders:{f}") or "[]")
    except ValueError:
        keys = []
    out = {}
    for x in keys:
        out.setdefault((x[0], x[1]), []).append(x[2])
    return out


def orders_all(f):
    """{(mijoz kaliti, valyuta, yuk sanasi): {summa, mijoz, agent}} — hamma buyurtmalar (kunlik ro'yxatdan)."""
    try:
        keys = json.loads(dq_info().get(f"orders:{f}") or "[]")
    except ValueError:
        keys = []
    return {(x[0], x[1], x[2]): {"summa": x[3], "client": x[4], "agent": x[5], "tel": ""} for x in keys if len(x) >= 6}


def sd_orders_refresh():
    """Asosiy SalesDoc'dagi hamma buyurtmalar (og'ir so'rov — kuniga bir marta)."""
    rows = _sd_debt_rows(1, timeout=300)
    orders_save("salesdoc", [(dq_fkey(r.get("client")), _sd_cur(r.get("currency")), _sd_date(r.get("date"))[:10],
                              abs(_sd_num(r.get("summa"))), " ".join(str(r.get("client") or "").split()),
                              " ".join(str(r.get("agent") or "").split())) for r in rows])
    return len(rows)


def firm_agents(f):
    """{mijoz kaliti: agent} — Garnier/Linko'dagi agent (ulanmagan bo'lsa — bo'sh)."""
    if not firm_on(f):
        return {}
    try:
        return json.loads(dq_info().get(f"firm_agents:{f}") or "{}")
    except ValueError:
        return {}


def dq_eff_jav(m, fa=""):
    """Mijoz javobgari. Garnier/Linko mijozida (fa — o'sha tizimdagi agent) javobgar — o'sha agent; faqat dashboard'da
    qo'lda o'zgartirilgan bo'lsa (Excel'dagi oxirgi qiymatdan boshqa) — qo'lda kiritilgani qoladi."""
    m = m or {}
    jav = " ".join((m.get("javobgar") or "").split())
    if fa and (not jav or _jkey(dq_person(jav)) == _jkey(dq_person(m.get("xl_jav")))):
        return dq_person(fa)
    return dq_person(jav)


def firm_snapshot(f, day=None):
    """Hamma buyurtmalar: mijozlar ro'yxati (qaysi Excel mijozi shu tizimda bor) va kun boshi qarzlari nusxasi."""
    rows = firm_rows(f, all_orders=True)
    keys = sorted({r[0] for r in rows if r[0]})
    g = _firm_group(rows)
    orders_save(f, [(r[0], r[1], r[2], r[5], r[6], r[4]) for r in rows])
    # mijoz agenti: qarzi bor eng so'nggi buyurtmadagi agent (qarzi yo'q bo'lsa — eng so'nggi buyurtmadagi)
    ags = {}
    for k, cur, od, d, ag, *_ in sorted(rows, key=lambda r: (r[3] > 0.005, r[2])):
        if k and ag:
            ags[k] = ag
    with db.lock:
        c = db.conn
        c.execute("INSERT OR REPLACE INTO dq_info(k, v) VALUES(?,?)", (f"firm_keys:{f}", json.dumps(keys, ensure_ascii=False)))
        c.execute("INSERT OR REPLACE INTO dq_info(k, v) VALUES(?,?)", (f"firm_agents:{f}", json.dumps(ags, ensure_ascii=False)))
        if day:
            c.execute("DELETE FROM sd_firm_snap WHERE firm=? AND date=?", (f, day))
            c.executemany("INSERT INTO sd_firm_snap(firm, date, fkey, currency, odate, debt) VALUES(?,?,?,?,?,?)",
                          [(f, day, k[0], k[1], k[2], round(v, 2)) for k, v in g.items()])
            c.execute("INSERT OR REPLACE INTO sd_firm_days(firm, date, taken, rows) VALUES(?,?,?,?)",
                      (f, day, fmt_time(now_local()), len(g)))
            old = (now_local().date() - timedelta(days=SD_DEBT_KEEP_DAYS)).isoformat()
            c.execute("DELETE FROM sd_firm_snap WHERE date<?", (old,))
            c.execute("DELETE FROM sd_firm_days WHERE date<?", (old,))
        c.commit()
    FIRM_CACHE[f] = (time.time(), g, _firm_open_meta(rows))
    FIRM_STATE[f].update(error=None, ok_at=fmt_time(now_local()), fail_at=0)
    return len(keys), len(g)


def _firm_snap(f, day):
    return {(r["fkey"], r["currency"], r["odate"]): r["debt"]
            for r in db.q("SELECT fkey, currency, odate, debt FROM sd_firm_snap WHERE firm=? AND date=?", (f, day))}


SD_ORDERS_STATE = {"try_at": 0, "day": ""}


def _orders_new_fmt(v):
    try:
        x = json.loads(v or "[]")
    except ValueError:
        return False
    return not x or len(x[0]) >= 6


def firm_tick():
    """Har kuni 00:05 dan keyin Garnier/Linko kun boshi nusxasi (xato bo'lsa 5 daqiqadan keyin qayta)."""
    now = now_local()
    day = now.date().isoformat()
    info = dq_info()
    st = SD_ORDERS_STATE
    if sd_cfg()["username"] and time.time() - st["try_at"] > 1800 and \
            ("orders:salesdoc" not in info or not _orders_new_fmt(info["orders:salesdoc"])
             or (st["day"] != day and (now.hour, now.minute) >= SD_DEBT_SNAP_AT)):
        st["try_at"] = time.time()
        try:
            n = sd_orders_refresh()
            st["day"] = day
            print(f"[qarzdorlik] SalesDoc hamma buyurtmalar ro'yxati: {n} ta", flush=True)
        except SalesDocError as e:
            print(f"[qarzdorlik] SalesDoc buyurtmalar ro'yxati: {e}", flush=True)
    for f in FIRMS:          # yangilangan versiyada hali agentlar olinmagan bo'lsa — darhol (kunlik nusxani kutmay)
        st = FIRM_STATE[f]
        if firm_on(f) and (f"firm_agents:{f}" not in info or not _orders_new_fmt(info.get(f"orders:{f}"))) \
                and time.time() - st["try_at"] > 300:
            st["try_at"] = time.time()
            try:
                firm_snapshot(f)
            except SalesDocError as e:
                st.update(error=f"{now.strftime('%d.%m %H:%M')} · {e}", fail_at=time.time())
    if (now.hour, now.minute) < SD_DEBT_SNAP_AT:
        return
    for f in FIRMS:
        st = FIRM_STATE[f]
        if not firm_on(f) or time.time() - st["try_at"] < 300 or db.q("SELECT 1 FROM sd_firm_days WHERE firm=? AND date=?", (f, day)):
            continue
        st["try_at"] = time.time()
        try:
            nk, nr = firm_snapshot(f, day)
            print(f"[qarzdorlik] {FIRMS[f]['name']} {day} kun boshi nusxasi: {nr} ta qarz, {nk} ta mijoz", flush=True)
        except SalesDocError as e:
            st.update(error=f"{now.strftime('%d.%m %H:%M')} · {e}", fail_at=time.time())
            print(f"[qarzdorlik] {FIRMS[f]['name']}: {e}", flush=True)


def firm_public(f):
    c, st = firm_cfg(f), FIRM_STATE[f]
    return {"firm": f, "name": FIRMS[f]["name"], "kind": FIRMS[f]["kind"], "connected": firm_on(f), "host": c["host"],
            "username": c["username"], "connected_at": c["connected_at"], "error": st["error"], "ok_at": st["ok_at"],
            "clients": len(firm_known(f)) if firm_on(f) else 0}


def firm_save(b):
    f = b.get("firm")
    if f not in FIRMS:
        return 400, {"error": "Noma'lum manba"}
    nm = FIRMS[f]["name"]
    if b.get("disconnect"):
        CFG[FIRMS[f]["cfg"]] = {}
        save_config(CFG)
        FIRM_CACHE.pop(f, None)
        FIRM_SESS[f].update(cookies={}, key=None)
        FIRM_STATE[f].update(error=None, ok_at=None, fail_at=0)
        return 200, {"ok": True, **firm_public(f)}
    host = re.sub(r"^https?://", "", str(b.get("host") or FIRMS[f]["host"]).strip().lower()).split("/")[0]
    if FIRMS[f]["kind"] == "linko":
        host = host.split(".linko.uz")[0]
        if not re.fullmatch(r"[a-z0-9-]{2,40}", host):
            return 400, {"error": "Linko server nomini yozing (kirish oynasidagi «Сервер», masalan: babystill)"}
    elif not re.fullmatch(r"[a-z0-9-]+\.salesdoc\.io", host):
        return 400, {"error": "Manzil noto'g'ri. Masalan: rafiqgarnier.salesdoc.io"}
    user, pw = str(b.get("username") or "").strip(), str(b.get("password") or "")
    old = firm_cfg(f)
    if not user or len(user) > 128:
        return 400, {"error": f"{nm} loginini kiriting"}
    if not pw:
        if old["password"] and old["username"] == user and old["host"] == host:
            pw = old["password"]
        else:
            return 400, {"error": f"{nm} parolini kiriting"}
    if len(pw) > 256:
        return 400, {"error": "Parol juda uzun"}
    new = {"host": host, "username": user, "password": pw, "token": "", "connected_at": fmt_time(now_local())}
    if FIRMS[f]["kind"] == "linko":
        new["token"] = lk_login(host, user, pw)
    else:
        sd_login(host, user, pw)
    CFG[FIRMS[f]["cfg"]] = new
    save_config(CFG)
    FIRM_SESS[f].update(cookies={}, key=None)
    FIRM_CACHE.pop(f, None)
    FIRM_STATE[f].update(fail_at=0)
    try:
        nk, nr = firm_snapshot(f)        # mijozlar ro'yxati va hozirgi qarzlar — ulanish ishlayotganini ham tekshiradi
    except SalesDocError as e:
        CFG[FIRMS[f]["cfg"]] = {}
        save_config(CFG)
        raise SalesDocError(f"{nm}'ga kirildi, lekin qarzlar ro'yxati olinmadi: {e}")
    return 200, {"ok": True, "found": nk, "open": nr, **firm_public(f)}


def _dq_load_index(e_rows, firms):
    """Ochiq yuklar (buyurtmalar) kaliti bo'yicha: {(tizim, mijoz kaliti, valyuta, sana): [[ID, sana, summa, qoldi, muddati]]}.
    «salesdoc#» — Excel qatorlaridagi kabi to'liq nom kaliti (dq_ckey) bilan."""
    g = {}
    for oid, r in e_rows.items():
        od = r.get("odate") or ""
        x = [str(oid), od, abs(float(r.get("summa") or 0)), float(r["debt"] or 0), r.get("srok") or ""]
        g.setdefault(("salesdoc", dq_fkey(r["client"]), r["currency"], od), []).append(x)
        g.setdefault(("salesdoc#", dq_ckey(r["client"]), r["currency"], od), []).append(x)
    for f, (e_raw, meta) in firms.items():
        for key, debt in e_raw.items():
            v = meta.get(key) or {}
            ids = v.get("ids") or []
            if ids and abs(sum(x[1] for x in ids) - debt) < 0.02:
                g[(f, *key)] = [[i, key[2], sm, d, ""] for i, d, sm in ids]
            elif debt > 0.005:      # o'tgan kun nusxasida buyurtma ID si yo'q — kun bo'yicha jami
                g[(f, *key)] = [["", key[2], max(v.get("summa") or 0.0, debt), debt, ""]]
    return g


def _dq_loads(c, keys, idx, xrows):
    """Mijozning ochiq yuklari: [ID, yuk sanasi, yuk summasi, qoldi, to'lov muddati], eskisi oldin. Qoldilar yig'indisi
    doim mijoz qarziga (left) teng: yuki topilmagan qism — ID siz qator."""
    left = c["left"]
    if left <= 0.005:
        return []
    out, seen = [], set()
    for key, part in keys:
        for i, x in enumerate(idx.get(key, [])):
            u = (key[0].rstrip("#"), x[0]) if x[0] else (key, i)
            if u not in seen and x[3] * part > 0.005:
                seen.add(u)
                out.append([x[0], x[1], round(x[2] * part, 2), round(x[3] * part, 2), x[4]])
    out.sort(key=lambda x: (x[1] or "9", x[0]))
    diff = round(left - sum(x[3] for x in out), 2)
    if not out and len(xrows) > 1 and abs(sum(a for _, a in xrows) - left) < 0.02:
        return sorted([["", d, round(a, 2), round(a, 2), ""] for d, a in xrows if a > 0.005], key=lambda x: x[1] or "9")
    if diff > 0.005:
        out.append(["", "" if out else c["odate"], diff if out else c["base"], diff, ""])
    for x in reversed(out):         # hisobga kirmaydigan ortiqcha (Excel summasidan oshgan) — eng yangi yukdan ayiriladi
        if diff >= -0.005:
            break
        t = min(x[3], -diff)
        x[3], diff = round(x[3] - t, 2), round(diff + t, 2)
    return [x for x in out if x[3] > 0.005]


def _add_days(d, n):
    return (date.fromisoformat(d) + timedelta(days=n)).isoformat()


def _sd_by_okey(rows):
    """Asosiy SalesDoc ochiq qarzlari: {(mijoz kaliti, valyuta, yuk sanasi): qarz} (Garnier/Linko bilan bir xil ko'rinishda)."""
    g = {}
    for r in rows.values():
        k = (dq_fkey(r["client"]), r["currency"], r.get("odate") or "")
        g[k] = g.get(k, 0.0) + float(r["debt"] or 0)
    return g


def _firm_by_client(g, base_day):
    """Excel kunigacha chiqqan buyurtmalardagi qarz — mijoz + valyuta bo'yicha."""
    out = {}
    for (k, cur, od), d in g.items():
        if not od or od <= base_day:
            out[(k, cur)] = out.get((k, cur), 0.0) + d
    return out


def sd_paid_report(d1, d2, live_age=0, view=False):
    """Excel qatorlari bo'yicha hisobot. Har mijoz (+valyuta, manba): base — boshlang'ich qarz (Excel), start — davr
    boshida qolgani, paid — davrda uchirilgani, left — davr oxirida qolgani, total — Excel'dan beri jami uchirilgani.
    (natija, None) yoki (None, xato_matni)."""
    try:
        dq_alias_fix()
    except SalesDocError:
        pass
    info = dq_info()
    base_day = info.get("base_day")
    if not base_day:
        return None, "Boshlang'ich holat yo'q — Qarzdorlik sahifasida «Excel'dan yuklash» orqali qarzdorlik Excel'ini yuklang."
    today = now_local().date().isoformat()
    if d2 < base_day:
        return None, f"Hisob {_ddmm(base_day)} dan boshlanadi (Excel — {info.get('label') or ''})."
    d1, notes = max(d1, base_day), []
    if d1 == base_day:
        s_open, s_rows, start_at = None, None, info.get("label") or ""
    else:
        r = db.q("SELECT taken FROM sd_debt_days WHERE date=?", (d1,))
        if not r:
            return None, f"{_ddmm(d1)} uchun kun boshi nusxasi yo'q (dashboard o'sha kuni o'chiq bo'lgan bo'lishi mumkin)."
        s_rows = _sd_snap(d1)
        s_open, start_at = _sd_open_by_key(s_rows), r[0]["taken"]
    if d2 >= today:
        if view:
            e_rows, end_at, warn = sd_open_view(live_age)
            if warn:
                notes.append(warn)
        else:
            e_rows, end_at = sd_open_debts(live_age), fmt_time(now_local())
    else:
        # kun oxiri — faqat aynan keyingi kun boshidagi nusxa (keyinroq kunniki shu kun nomi bilan ko'rsatilmaydi)
        nxt = db.q("SELECT date, taken FROM sd_debt_days WHERE date=?", (_add_days(d2, 1),))
        if not nxt:
            return None, (f"{_ddmm(d2)} kun oxiri nusxasi hali olinmagan (00:05 dan keyin olinadi)." if _add_days(d2, 1) == today
                          else f"{_ddmm(d2)} kuni uchun nusxa yo'q (dashboard o'sha kuni o'chiq bo'lgan bo'lishi mumkin).")
        if nxt[0]["taken"][11:16] > "06:00":
            notes.append(f"{_ddmm(d2)} kun oxiri nusxasi kech olingan: {_ddmm(nxt[0]['taken'][:10])} {nxt[0]['taken'][11:16]} holati")
        e_rows, end_at = _sd_snap(nxt[0]["date"]), nxt[0]["taken"]
        lv = (SD_OPEN_CACHE.get("v") or (0, {}))[1]
        for oid, r in e_rows.items():       # eski nusxalarda muddat saqlanmagan — hozirgi ro'yxatdan
            if not r.get("srok") and oid in lv:
                r["srok"] = lv[oid].get("srok") or ""
    e_open, e_srok = _sd_open_by_key(e_rows), _sd_srok_by_key(e_rows)
    meta = dq_meta()
    pays = {}
    for p in db.q("SELECT ckey, source, currency, date, amount FROM dq_pay WHERE date>=?", (base_day,)):
        pays.setdefault((p["ckey"], p["currency"], p["source"]), []).append((p["date"], p["amount"]))
    clients, xrows = {}, {}
    for b in db.q("SELECT * FROM dq_base"):
        k = (b["ckey"], b["currency"], b["source"])
        if k not in clients:
            m = meta.get(b["ckey"]) or {}
            clients[k] = {"ckey": b["ckey"], "client": b["client"], "currency": b["currency"], "source": b["source"],
                          "tel": b["tel"] or "", "agent": dq_agent_of(m, b["agent"]), "agent0": b["agent"] or "",
                          "javobgar": dq_person(m.get("javobgar")) or DQ_NONE, "holat": m.get("holat") or "",
                          "promise": m.get("promise") or "", "comment": m.get("comment") or "",
                          "staff": dq_is_staff(b["client"], m.get("javobgar"), dq_agent_of(m, b["agent"])),
                          "base": 0.0, "start": 0.0, "left": 0.0, "orders": 0, "odates": [], "odates_all": [], "srok": "",
                          "sync": False, "sync_src": ""}
        c = clients[k]
        c["tel"] = c["tel"] or b["tel"] or ""
        c["base"] += b["amount"]
        c["orders"] += 1
        c["odates_all"].append(b["odate"])
        xrows.setdefault(k, []).append((b["odate"] or "", b["amount"]))
        if b["source"] == "salesdoc":
            ok = (b["ckey"], b["currency"], b["odate"])
            c["start"] += b["amount"] if s_open is None else min(s_open.get(ok, 0.0), b["amount"])
            lf = min(e_open.get(ok, 0.0), b["amount"])
            c["left"] += lf
            if lf > 0.005:
                c["odates"].append(b["odate"])
                sr = e_srok.get(ok, "")
                if sr and (not c["srok"] or sr < c["srok"]):
                    c["srok"] = sr
        elif b["odate"]:
            c["odates"].append(b["odate"])
    # Garnier/Linko ulangan bo'lsa — o'sha tizimdagi qarz bo'yicha (davr oxiri: jonli yoki keyingi kun nusxasi;
    # davr boshi: Excel kuni bo'lsa — Excel summasi, kun nusxasi bo'lsa — o'sha, bo'lmasa — davrda uchgani 0)
    fsync = {}
    xl_day = info.get("xl_day") or base_day
    for f in FIRMS:
        known = firm_known(f) if firm_on(f) else set()
        if not known:
            continue
        if d2 >= today:
            e = firm_open_view(f, live_age) if view else firm_open(f, live_age)
        else:
            nx = db.q("SELECT date FROM sd_firm_days WHERE firm=? AND date>? ORDER BY date LIMIT 1", (f, d2))
            e = _firm_snap(f, nx[0]["date"]) if nx else None
            if not nx:
                notes.append(f"{FIRMS[f]['name']}: {_ddmm(d2)} uchun nusxa yo'q — Excel summasi ko'rsatildi")
            elif nx[0]["date"] != _add_days(d2, 1):
                notes.append(f"{FIRMS[f]['name']}: {_ddmm(d2)} nusxasi yo'q — {_ddmm(nx[0]['date'])} boshidagi holat ko'rsatildi")
        if e is None:
            continue
        if d1 == base_day:
            s = None
        elif db.q("SELECT 1 FROM sd_firm_days WHERE firm=? AND date=?", (f, d1)):
            s = _firm_by_client(_firm_snap(f, d1), xl_day)
        else:
            s = "left"
        fsync[f] = (known, _firm_by_client(e, xl_day), s, e, _firm_snap(f, d1) if isinstance(s, dict) else s)
    fbase = {}       # bir mijoz Excel'da bir necha nom bilan bo'lsa — qarz Excel summalariga mutanosib bo'linadi
    for c in clients.values():
        if c["source"] in fsync and dq_fkey(c["client"]) in fsync[c["source"]][0]:
            c["sync"] = True
            fk = (c["source"], dq_fkey(c["client"]), c["currency"])
            fbase[fk] = fbase.get(fk, 0.0) + c["base"]
    # «Qo'lda» qatorlar: Excel yuklanganda SalesDoc buyurtmasi bilan sanasi mos kelmagan bo'lishi mumkin. Shu nomli, shu
    # valyutadagi, yuk sanasi ±7 kun ichidagi buyurtma SalesDoc / Garnier / Linko'da topilsa — o'sha buyurtma qoldig'i
    # bo'yicha kuzatiladi. Xodimlar, o'zimizning do'konlar va dashboard'da uchirilgan summa kiritilganlarga tegilmaydi.
    qsys = []
    sd_idx = orders_index("salesdoc") if sd_cfg()["username"] else {}
    if sd_idx:
        by = lambda rows: {} if rows is None else _sd_by_okey(rows)
        qsys.append(("salesdoc", sd_idx, by(e_rows), None if s_open is None else by(s_rows)))
    for f, (known, _, s, e_raw, s_raw) in fsync.items():
        qsys.append((f, orders_index(f), e_raw, None if s is None else s_raw))
    own = {dq_ckey(x) for x in DQ_OWN_SHOPS}
    qmatch = {}
    for k, c in clients.items():
        if c["source"] != "qolda" or c["staff"] or c["ckey"] in own or pays.get(k):
            continue
        fk = dq_fkey(c["client"])
        for sysn, idx, e_map, s_map in qsys:
            cand = set()
            for od in c["odates_all"]:
                if not od:
                    continue
                lo, hi = _add_days(od, -DQ_MATCH_DAYS), min(_add_days(od, DQ_MATCH_DAYS), xl_day)
                cand |= {(fk, c["currency"], x) for x in idx.get((fk, c["currency"]), []) if lo <= x <= hi}
            if cand:
                qmatch[k] = (sysn, cand, e_map, s_map)
                c["sync"], c["sync_src"] = True, sysn
                break
    fagents = {f: firm_agents(f) for f in fsync}
    # Excel'dan keyingi yangi yuklar (yuk sanasi Excel kunidan keyin): boshlang'ich qarz — buyurtma summasi,
    # qoldi — o'sha tizimdagi hozirgi qoldiq. Davr ichida chiqqan yuk davr boshida to'liq summa bilan hisoblanadi.
    nsys = []
    if sd_cfg()["username"]:
        live = {}
        if d2 >= today:
            for r in e_rows.values():
                x = live.setdefault((dq_fkey(r["client"]), r["currency"], r.get("odate") or ""),
                                    {"summa": 0.0, "client": r["client"], "agent": r.get("agent") or "", "tel": r.get("tel") or ""})
                x["summa"] += abs(float(r.get("summa") or 0))
        srk = {}
        for r in e_rows.values():
            sr, kk = r.get("srok") or "", (dq_fkey(r["client"]), r["currency"], r.get("odate") or "")
            if sr:
                srk[kk] = min(srk.get(kk) or sr, sr)
        nsys.append(("salesdoc", orders_all("salesdoc"), live, _sd_by_okey(e_rows),
                     None if s_rows is None else _sd_by_okey(s_rows), srk))
    for f, (known, _, s, e_raw, s_raw) in fsync.items():
        nsys.append((f, orders_all(f), firm_open_meta(f) if d2 >= today else {}, e_raw, None if s is None else s_raw, {}))
    xl_has = {(dq_fkey(c["client"]), c["currency"]) for c in clients.values()}
    xl_hol = {}           # Excel'dagi mijozlar (valyutasidan qat'i nazar) va holati
    for c in clients.values():
        fk = dq_fkey(c["client"])
        xl_hol[fk] = xl_hol.get(fk) or c["holat"]
    late, late_sum = {"n": 0, "uzs": 0.0, "usd": 0.0}, {}
    if d2 < today and sd_cfg()["username"]:
        # o'tgan kun: yuk sanasi shu kungacha, lekin SalesDoc'ga nusxadan keyin kiritilgan buyurtmalar. Nusxada yo'qligi
        # uchun ular «to'langan» bo'lib ko'rinmasin — davr hisobiga kirmaydi, soni va summasi alohida aytiladi
        nd = _add_days(d2, 1)
        was = {str(r["oid"]) for r in db.q("SELECT DISTINCT oid FROM sd_debt_snap WHERE date<=?", (nd,))}
        aft = {str(r["oid"]): dict(r) for r in db.q("SELECT oid, client, currency, odate, summa, debt FROM sd_debt_snap "
                                                   "WHERE date>? AND odate>? AND odate<=?", (nd, xl_day, d2))}
        for oid, r in (SD_OPEN_CACHE.get("v") or (0, {}))[1].items():
            if xl_day < (r.get("odate") or "") <= d2:
                aft.setdefault(oid, r)
        for oid, r in aft.items():
            if oid not in was:
                sm = abs(float(r["summa"] or 0))
                late["n"] += 1
                late[r["currency"]] = round(late[r["currency"]] + sm, 2)
                kk = (dq_fkey(r["client"]), r["currency"], r["odate"])
                late_sum[kk] = late_sum.get(kk, 0.0) + sm
    cidx, newl, nkeys = {}, {}, {}      # nkeys — mijozga qo'shilgan yangi/eski yuklar kaliti
    for k, c in clients.items():
        cidx.setdefault((c["source"], dq_fkey(c["client"]), c["currency"]), k)
    for sysn, allo, live, e_map, s_map, srk in nsys:
        keys = dict(allo)
        for kk, v in live.items():
            if kk not in keys or v["summa"] > keys[kk]["summa"]:
                keys[kk] = {**keys.get(kk, {}), **v}
        for (fk, cur, od), v in keys.items():
            summa = float(v.get("summa") or 0) - (late_sum.get((fk, cur, od), 0.0) if sysn == "salesdoc" else 0.0)
            if not od or od <= xl_day or od > d2 or summa <= 0.005:
                continue
            left = min(e_map.get((fk, cur, od), 0.0), summa)
            start = summa if (s_map is None or od >= d1) else left if s_map == "left" else \
                min(s_map.get((fk, cur, od), 0.0), summa)
            start = max(start, left)
            k = cidx.get((sysn, fk, cur))
            if k is None:
                ck = dq_ckey(v.get("client"))
                k = (ck, cur, sysn)
                cidx[(sysn, fk, cur)] = k
                if k not in clients:
                    m = meta.get(ck) or {}
                    fa = v.get("agent") or ""
                    ag, jav = dq_agent_of(m, fa), dq_eff_jav(m, fa)
                    clients[k] = {"ckey": ck, "client": v.get("client") or ck, "currency": cur, "source": sysn,
                                  "tel": v.get("tel") or "", "agent": ag, "agent0": fa, "javobgar": jav or DQ_NONE,
                                  "holat": m.get("holat") or "", "promise": m.get("promise") or "", "comment": m.get("comment") or "",
                                  "staff": dq_is_staff(v.get("client"), jav, ag), "base": 0.0, "start": 0.0, "left": 0.0,
                                  "orders": 0, "odates": [], "odates_all": [], "srok": "", "sync": sysn in FIRMS,
                                  "sync_src": "", "only_new": True}
            n = newl.setdefault(k, {"base": 0.0, "start": 0.0, "left": 0.0, "n": 0, "od": [], "odo": [], "srok": ""})
            n["base"] += summa
            n["start"] += start
            n["left"] += left
            n["n"] += 1
            n["odo"].append(od)
            if left > 0.005:
                nkeys.setdefault(k, []).append((sysn, fk, cur, od))
                n["od"].append(od)
                sr = srk.get((fk, cur, od), "")
                if sr and (not n["srok"] or sr < n["srok"]):
                    n["srok"] = sr
    # Excel'dan oldingi eski yuklar (DQ_OLD_FROM dan Excel kunigacha chiqqan): Excel'da UMUMAN yo'q mijozlarning
    # SalesDoc / Garnier / Linko'dagi qarzi. Mijoz shu valyutada Excel'da bor bo'lsa qo'shilmaydi — ikki marta
    # sanalmasin (masalan, «Rafiq» Excel'da do'konlarning jami qarzi bo'lib bitta qatorda turibdi).
    # Boshlang'ich qarz — Excel kunidan keyingi birinchi kun boshi nusxasidagi qarz (bo'lmasa — hozirgi qoldiq).
    skip_ag = {_jkey(a) for a in DQ_OLD_SKIP_AGENTS}
    osys = []
    if sd_cfg()["username"]:
        fd = db.q("SELECT MIN(date) d FROM sd_debt_days WHERE date>=?", (base_day,))
        b0rows = _sd_snap(fd[0]["d"]) if fd and fd[0]["d"] else {}
        om = {}
        for r in list(b0rows.values()) + list(e_rows.values()):
            om[(dq_fkey(r["client"]), r["currency"], r.get("odate") or "")] = {
                "client": r["client"], "agent": r.get("agent") or "", "tel": r.get("tel") or ""}
        osys.append(("salesdoc", _sd_by_okey(e_rows), None if s_rows is None else _sd_by_okey(s_rows), _sd_by_okey(b0rows), om))
    fod = {}              # {tizim: (ochiq yuklar sanasi, qarzi yopilganlarniki)}
    fb0 = {}              # {tizim: {(mijoz, valyuta): Excel kunigacha chiqqan yuklarning birinchi nusxadagi qarzi}}
    for f, (known, _, s, e_raw, s_raw) in fsync.items():
        fd = db.q("SELECT MIN(date) d FROM sd_firm_days WHERE firm=? AND date>=?", (f, base_day))
        om = {**orders_all(f), **(firm_open_meta(f) if d2 >= today else {})}
        b0 = _firm_snap(f, fd[0]["d"]) if fd and fd[0]["d"] else {}
        fb0[f] = _firm_by_client(b0, xl_day)
        # yuk chiqqan sana (Excel qatorida yo'q): hozir ochiq buyurtmalar sanasi; qarzi yopilgan mijozda — birinchi
        # nusxada ochiq bo'lganlari, u ham bo'lmasa — Excel kunigacha chiqqan oxirgi buyurtma
        op, cl = {}, {}
        for m, g in ((e_raw, op), (b0, cl)):
            for (k1, cu1, od1), debt in m.items():
                if od1 and od1 <= xl_day and debt > 0.005:
                    g.setdefault((k1, cu1), []).append(od1)
        for kk, ds in orders_index(f).items():
            ds = [x for x in ds if x and x <= xl_day]
            if ds and kk not in cl:
                cl[kk] = [max(ds)]
        fod[f] = (op, cl)
        osys.append((f, e_raw, None if s is None else s_raw, b0, om))
    for sysn, e_map, s_map, b0, om in osys:
        for key in set(e_map) | set(b0):
            fk, cur, od = key
            if not od or od < DQ_OLD_FROM or od > xl_day or (fk, cur) in xl_has:
                continue
            v = om.get(key) or {}
            if _jkey(v.get("agent")) in skip_ag:
                continue
            left = e_map.get(key, 0.0)
            b = max(b0.get(key, 0.0), left)
            if b <= 0.005:
                continue
            start = b if s_map is None else left if s_map == "left" else min(s_map.get(key, 0.0), b)
            start = max(start, left)
            k = cidx.get((sysn, fk, cur))
            if k is None:
                ck = dq_ckey(v.get("client") or fk)
                k = (ck, cur, sysn)
                cidx[(sysn, fk, cur)] = k
                if k not in clients:
                    m = meta.get(ck) or {}
                    fa = v.get("agent") or ""
                    ag, jav = dq_agent_of(m, fa), dq_eff_jav(m, fa)
                    clients[k] = {"ckey": ck, "client": v.get("client") or ck, "currency": cur, "source": sysn,
                                  "tel": v.get("tel") or "", "agent": ag, "agent0": fa, "javobgar": jav or DQ_NONE,
                                  "holat": m.get("holat") or "", "promise": m.get("promise") or "", "comment": m.get("comment") or "",
                                  "staff": dq_is_staff(v.get("client"), jav, ag), "base": 0.0, "start": 0.0, "left": 0.0,
                                  "orders": 0, "odates": [], "odates_all": [], "srok": "", "sync": sysn in FIRMS,
                                  "sync_src": "", "only_new": True}
            n = newl.setdefault(k, {"base": 0.0, "start": 0.0, "left": 0.0, "n": 0, "od": [], "odo": [], "srok": ""})
            n["base"] += b
            n["old"] = n.get("old", 0.0) + b
            n["start"] += start
            n["left"] += left
            n["n"] += 1
            n["odo"].append(od)
            if left > 0.005:
                nkeys.setdefault(k, []).append((sysn, fk, cur, od))
                n["od"].append(od)
    lidx = _dq_load_index(e_rows, {f: (v[3], firm_open_meta(f) if d2 >= today else {}) for f, v in fsync.items()})
    for k, c in clients.items():
        lkeys, lpart = [(x, 1.0) for x in nkeys.get(k, [])], 1.0
        if k in qmatch:
            lkeys += [((qmatch[k][0], *x), 1.0) for x in qmatch[k][1]]
        elif c["source"] == "salesdoc" and not c.get("only_new"):
            lkeys += [(("salesdoc#", c["ckey"], c["currency"], x), 1.0) for x in set(c["odates_all"])]
        elif c["sync"] and not c.get("only_new"):
            fk = (dq_fkey(c["client"]), c["currency"])
            lpart = c["base"] / fbase[(c["source"], *fk)] if fbase[(c["source"], *fk)] > 0.005 else 0.0
            lkeys += [((c["source"], *x), lpart) for x in fsync[c["source"]][3] if x[:2] == fk and (not x[2] or x[2] <= xl_day)]
        xo = None         # Garnier/Linko: eski qarzning Excel summasidan ortig'i (boshlang'ich, davr boshi, qoldi)
        if c.pop("only_new", False):
            # Excel'da yo'q yuk: mijoz boshqa valyutada Excel'da bo'lsa — o'sha yerdagi holati
            c["holat"] = c["holat"] or xl_hol.get(dq_fkey(c["client"])) or ""
        elif k in qmatch:                         # «Qo'lda» — topilgan buyurtmalar qoldig'i bo'yicha
            sysn, cand, e_map, s_map = qmatch[k]
            c["left"] = min(sum(e_map.get(x, 0.0) for x in cand), c["base"])
            c["start"] = c["base"] if s_map is None else c["left"] if s_map == "left" else \
                min(sum(s_map.get(x, 0.0) for x in cand), c["base"])
            c["start"] = max(c["start"], c["left"])
            fa = (fagents.get(sysn) or {}).get(dq_fkey(c["client"])) if sysn in FIRMS else ""
            if fa:
                m = meta.get(c["ckey"]) or {}
                c["agent0"], c["agent"] = fa, dq_agent_of(m, fa)
                c["javobgar"] = dq_eff_jav(m, fa) or DQ_NONE
                c["staff"] = dq_is_staff(c["client"], c["javobgar"], c["agent"])
        elif c["sync"]:
            known, e, s = fsync[c["source"]][:3]
            fk = (dq_fkey(c["client"]), c["currency"])
            fa = fagents[c["source"]].get(fk[0]) or ""
            if fa:                       # agent va javobgar — Garnier/Linko'dagi agent (qo'lda o'zgartirilgani qoladi)
                m = meta.get(c["ckey"]) or {}
                c["agent0"], c["agent"] = fa, dq_agent_of(m, fa)
                c["javobgar"] = dq_eff_jav(m, fa) or DQ_NONE
                c["staff"] = dq_is_staff(c["client"], c["javobgar"], c["agent"])
            part = c["base"] / fbase[(c["source"], *fk)] if fbase[(c["source"], *fk)] > 0.005 else 0.0
            c["left"] = min(e.get(fk, 0.0) * part, c["base"])
            c["start"] = c["base"] if s is None else c["left"] if s == "left" else min(s.get(fk, 0.0) * part, c["base"])
            c["start"] = max(c["start"], c["left"])
            c["odates"] += fod[c["source"]][0].get(fk, [])
            c["odates_all"] += fod[c["source"]][1].get(fk, [])
            over = lambda m: max(m.get(fk, 0.0) * part - c["base"], 0.0)
            xl = over(e)
            xb = max(over(fb0[c["source"]]), xl)
            if xb > 0.005:
                xs = xb if s is None else xl if s == "left" else min(over(s), xb)
                xo = (xb, max(xs, xl), xl)
        elif c["source"] != "salesdoc":           # qo'lda: Excel summasi minus kiritilgan uchirilgan summalar
            pl = pays.get(k, [])
            c["start"] = max(c["base"] - sum(a for d, a in pl if d < d1), 0.0)
            c["left"] = max(c["base"] - sum(a for d, a in pl if d <= d2), 0.0)
        # holati bo'sh yoki «Nomalum» — «Unadigan» hisoblanadi (bazadagi yozuv o'zgarmaydi). Hodimlar va o'zimizning
        # do'konlar alohida yuradi.
        if c["holat"] not in DQ_HOLAT[:2] and not c["staff"] and c["ckey"] not in own:
            c["holat"] = DQ_HOLAT[0]
        n = newl.get(k)
        c["new_base"] = round(n["base"] - n.get("old", 0.0), 2) if n else 0.0
        c["old_base"] = round(n.get("old", 0.0), 2) if n else 0.0     # Excel'ga kirmagan eski yuklar
        if n:
            c["base"] += n["base"]
            c["start"] += n["start"]
            c["left"] += n["left"]
            c["orders"] += n["n"]
            c["odates"] += n["od"]
            c["odates_all"] += n["odo"]
            if n["srok"] and (not c["srok"] or n["srok"] < c["srok"]):
                c["srok"] = n["srok"]
        if xo:
            c["old_base"] = round(c["old_base"] + xo[0], 2)
            c["base"] += xo[0]
            c["start"] += xo[1]
            c["left"] += xo[2]
        c["paid"] = max(c["start"] - c["left"], 0.0)
        c["total"] = max(c["base"] - c["left"], 0.0)
        od = sorted(x for x in c.pop("odates") if x)
        allod = sorted(x for x in c.pop("odates_all") if x)
        od = od or allod            # qarzi yopilgan bo'lsa — barcha yuklar sanasi
        c["odate"], c["odate_last"] = (od[0], od[-1]) if od else ("", "")
        for f in ("base", "start", "left", "paid", "total"):
            c[f] = round(c[f], 2)
        c["loads"] = _dq_loads(c, lkeys, lidx, xrows.get(k, []))
    seen = {}                # bitta buyurtma ikki qarz qatorida (masalan, «Qo'lda» va SalesDoc) — takror bo'lishi mumkin
    for c in clients.values():
        for x in c["loads"]:
            if x[0]:
                seen.setdefault((c["sync_src"] or c["source"], x[0], c["currency"]), []).append(c)
    for cs in seen.values():
        if len({c["source"] for c in cs}) > 1:
            for c in cs:
                c["dup"] = ", ".join(sorted({f"{x['client']} ({DQ_SRC.get(x['source'], x['source'])})" for x in cs if x is not c}))
    lst = list(clients.values())
    F = ("base", "start", "paid", "left", "total")
    summ = {}
    for c in lst:
        t = summ.setdefault(c["currency"], {**{f: 0.0 for f in F}, "clients": 0, "closed": 0, "count": 0})
        for f in F:
            t[f] += c[f]
        t["clients"] += c["paid"] > 0.005
        t["closed"] += c["left"] < 0.005
        t["count"] += 1

    def group(field, label=None):
        g = {}
        for c in lst:
            nm = c[field] or "— (ko'rsatilmagan)"
            nm = label(nm) if label else nm
            x = g.setdefault(" ".join(nm.lower().split()), {"name": nm, "uzs": [0.0] * 5, "usd": [0.0] * 5, "clients": 0})
            for i, f in enumerate(F):
                x[c["currency"]][i] += c[f]
            x["clients"] += c["paid"] > 0.005
        return sorted(g.values(), key=lambda x: (-x["uzs"][2], -x["usd"][2], -x["uzs"][0], -x["usd"][0], x["name"]))
    lst.sort(key=lambda c: (-c["paid"], -c["total"], -c["base"], c["client"]))
    return {"from": d1, "to": d2, "base_day": base_day, "base_label": info.get("label") or "", "start_at": start_at,
            "end_at": end_at, "notes": notes, "late": late, "summary": summ, "clients": lst, "javobgar": group("javobgar"), "holat": group("holat"),
            "source": group("source", lambda x: DQ_SRC.get(x, x))}, None


def _sd_srok_by_key(rows):
    """(mijoz, valyuta, yuk chiqqan sana) -> eng yaqin to'lov muddati (SalesDoc «Срок оплаты»)."""
    g = {}
    for r in rows.values():
        sr = r.get("srok") or ""
        if sr:
            k = (dq_ckey(r["client"]), r["currency"], r["odate"])
            g[k] = min(g.get(k) or sr, sr)
    return g


def _sd_open_by_key(rows):
    g = {}
    for r in rows.values():
        k = (dq_ckey(r["client"]), r["currency"], r["odate"])
        g[k] = g.get(k, 0.0) + r["debt"]
    return g


SD_CUR_NAME = {"uzs": "so'm", "usd": "$"}


def _sd_dt(t):
    if t and re.match(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}", t):
        return f"{t[8:10]}.{t[5:7]}.{t[:4]} {t[11:16]}"
    return t or ""


def _pct(p, s):
    return round(p / s * 100, 1) if s else 0


def sd_paid_xlsx(rep, vadalar=None):
    """vadalar — faqat admin uchun ({(manba, ckey): va'da}): «To'lov va'dasi» va «Va'da izohi» ustunlari qo'shiladi."""
    sheets = []
    per = _ddmm(rep["from"]) + (f" — {_ddmm(rep['to'])}" if rep["to"] != rep["from"] else "")
    curs = [c for c in ("uzs", "usd") if c in rep["summary"]]
    S = rep["summary"]
    pc = lambda p, b: str(_pct(p, b)).replace(".", ",") + "%"
    sheets.append(("Umumiy", [("Ko'rsatkich", "s", 46)] + [(SD_CUR_NAME[c], "u" if c == "usd" else "m", 22) for c in curs], [
        ["Boshlang'ich holat (Excel)", *[rep["base_label"] for _ in curs]],
        ["Davr", *[per for _ in curs]],
        ["Hisob vaqti", *[f"{_sd_dt(rep['start_at'])} → {_sd_dt(rep['end_at'])}" for _ in curs]],
        ["Boshlang'ich qarzdorlik (Excel + keyingi yangi yuklar)", *[S[c]["base"] for c in curs]],
        ["Davrda uchirildi", *[S[c]["paid"] for c in curs]],
        ["Davrda uchdi, % (boshlang'ich qarzdan)", *[pc(S[c]["paid"], S[c]["base"]) for c in curs]],
        ["Jami uchirildi (Excel'dan beri)", *[S[c]["total"] for c in curs]],
        ["Jami uchdi, %", *[pc(S[c]["total"], S[c]["base"]) for c in curs]],
        ["Qoldi", *[S[c]["left"] for c in curs]],
        ["Mijozlar soni", *[str(S[c]["count"]) for c in curs]],
        ["Davrda uchirgan mijozlar", *[str(S[c]["clients"]) for c in curs]],
        ["Qarzi to'liq yopilgan mijozlar", *[str(S[c]["closed"]) for c in curs]],
    ]))

    def money_cols(nm, k):
        return [(f"Boshlang'ich qarz ({nm})", k, 19), (f"Davrda uchirildi ({nm})", k, 18), ("Davrda %", "n", 10),
                (f"Jami uchirildi ({nm})", k, 18), ("Jami %", "n", 9), (f"Qoldi ({nm})", k, 18)]

    def money_vals(b, st, pd, lf, tt):
        return [b, pd, _pct(pd, b), tt, _pct(tt, b), lf]
    for key, title, who in (("javobgar", "Javobgarlar", "Javobgar"), ("holat", "Holat bo'yicha", "Holati"),
                            ("source", "Manba bo'yicha", "Manba")):
        lst = rep[key]
        cols, foot = [("№", "n", 6), (who, "s", 30)], ["", "JAMI"]
        for c in curs:
            cols += money_cols(SD_CUR_NAME[c], "u" if c == "usd" else "m")
            foot += money_vals(*(sum(x[c][i] for x in lst) for i in range(5)))
        cols.append(("Davrda uchirgan mijozlar", "n", 12))
        rows = []
        for i, x in enumerate(lst):
            r = [i + 1, x["name"]]
            for c in curs:
                r += money_vals(*x[c])
            rows.append(r + [x["clients"]])
        sheets.append((title, cols, rows, [foot]))
    for c in curs:
        k, nm = ("u" if c == "usd" else "m"), SD_CUR_NAME[c]
        cl = [x for x in rep["clients"] if x["currency"] == c]
        vd = (lambda x: (vadalar.get((x["source"], x["ckey"])) or {})) if vadalar is not None else None
        sheets.append((f"Mijozlar ({nm})", [
            ("№", "n", 6), ("Mijoz", "s", 32), ("Manba", "s", 11), ("Javobgar", "s", 24), ("Holati", "s", 12),
            ("Telefon", "s", 17)] + money_cols(nm, k) + [("Beriladigan sana", "d", 15), ("Izoh", "s", 40)]
            + ([("To'lov va'dasi", "d", 15), ("Va'da izohi", "s", 40)] if vd else []),
            [[i + 1, x["client"], DQ_SRC.get(x["source"], x["source"]), x["javobgar"], x["holat"], x["tel"],
              *money_vals(x["base"], x["start"], x["paid"], x["left"], x["total"]), x["promise"], x["comment"]]
             + ([vd(x).get("sana") or "", vd(x).get("izoh") or ""] if vd else [])
             for i, x in enumerate(cl)],
            [["", "JAMI", "", f"{len(cl)} ta mijoz", "", "",
              *money_vals(*(sum(x[f] for x in cl) for f in ("base", "start", "paid", "left", "total")))]]))
    return xlsx_bytes(sheets)


def _money(v, cur):
    s = f"{v:,.2f}" if cur == "usd" else f"{round(v):,}"
    return s.replace(",", " ").replace(".", ",") + (" $" if cur == "usd" else " so'm")


def sd_paid_caption(rep):
    d = rep["from"]
    pc = lambda p, s: str(_pct(p, s)).replace(".", ",") + "%"
    lines = [f"📊 <b>Uchirilgan qarzlar — {_ddmm(d)}</b>", f"Boshlang'ich holat: {html.escape(rep['base_label'])}", ""]
    for c in ("uzs", "usd"):
        t = rep["summary"].get(c)
        if not t:
            continue
        lines += [f"{'💵' if c == 'uzs' else '💲'} <b>{SD_CUR_NAME[c]}</b>",
                  f"Boshlang'ich qarz: {_money(t['base'], c)}",
                  f"Bugun uchirildi: <b>{_money(t['paid'], c)}</b> ({pc(t['paid'], t['base'])})",
                  f"Jami uchirildi: {_money(t['total'], c)} ({pc(t['total'], t['base'])})",
                  f"Qoldi: <b>{_money(t['left'], c)}</b>", ""]
    tail = f"🕒 {_sd_dt(rep['end_at'])[-5:]} holati · batafsil — Excel faylda"
    top = [x for x in rep["javobgar"] if x["uzs"][2] > 0.005 or x["usd"][2] > 0.005]
    jl = []
    for x in top:
        part = [f"{_money(x[c][2], c)} ({pc(x[c][2], x[c][0])})" for c in ("uzs", "usd") if x[c][2] > 0.005]
        jl.append(f"• {html.escape(x['name'][:40])} — " + " · ".join(part))
    while True:     # Telegram izohi 1024 belgidan oshmasin — sig'maganlar Excel'da
        more = len(top) - len(jl)
        body = lines + ((["👤 <b>Bugun uchirganlar</b>"] + jl + ([f"… yana {more} ta — Excel'da"] if more else []) + [""]) if jl else [])
        txt = "\n".join(body + [tail])
        if len(txt) <= 1024 or not jl:
            return txt[:1024]
        jl.pop()


def tg_send_doc(token, chat, caption, fname, data):
    """Telegram'ga fayl yuborish. (ok, xato_matni, yangi_chat_id)"""
    new_chat = None
    for _ in range(4):
        j = tg_call(token, "sendDocument", {"chat_id": chat, "caption": caption, "parse_mode": "HTML"},
                    {"document": (fname, data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
                    timeout=90)
        if j.get("ok"):
            return True, None, new_chat
        prm = j.get("parameters") or {}
        if prm.get("migrate_to_chat_id"):
            chat = new_chat = str(prm["migrate_to_chat_id"])
            continue
        if j.get("error_code") == 429 and prm.get("retry_after"):
            time.sleep(min(int(prm["retry_after"]), 60) + 1)
            continue
        return False, j.get("description") or f"xato {j.get('error_code')}", new_chat
    return False, "Telegram javob bermadi", new_chat


def sd_paid_send(day):
    """Kun hisobotini Telegram chatlariga yuboradi. (status, javob)"""
    c = tg_cfg()
    if not (c["token"] and c["chats"]):
        return 400, {"error": "Telegram'da bot tokeni yoki chat yo'q"}
    rep, err = sd_paid_report(day, day)
    if err:
        return 400, {"error": err}
    data, cap = sd_paid_xlsx(rep), sd_paid_caption(rep)
    sent, bad = 0, []
    for ch in c["chats"]:
        ok, e, new_chat = tg_send_doc(c["token"], ch["id"], cap, f"uchirilgan_qarzlar_{day}.xlsx", data)
        if new_chat:
            ch["id"] = new_chat
            save_config(CFG)
        if ok:
            sent += 1
        else:
            bad.append(f"{ch.get('title') or ch['id']}: {e}")
    if sent:
        db.x("UPDATE sd_debt_days SET sent=? WHERE date=?", (fmt_time(now_local()), day))
    if bad:
        return 400 if not sent else 200, {"error": "Yuborilmadi — " + "; ".join(bad), "sent": sent}
    return 200, {"ok": True, "sent": sent}


# --- qarzdorlik sahifasi: ro'yxat, izoh, qo'lda to'lov va qarz
# --- Kirim summa: SalesDoc (va Garnier) «Оплаты клиентов» — davrdagi haqiqiy to'lovlar (faqat o'qiladi)
SD_PAY_PATH = ("/clients/finans/AjaxIndex?summa_from=&summa_to=&payment_type=&datestart={d1}&endstart={d2}&by_date=DATE"
               "&draw=1&start=0&length=-1&search%5Bvalue%5D=&search%5Bregex%5D=false")
SD_PAY_CACHE = {}


def sd_payments(d1, d2, firm=None, max_age=120, stale=False):
    """[{mijoz, valyuta, summa, sana}] — d1..d2 dagi «Оплата» yozuvlari."""
    key = (firm or "salesdoc", d1, d2)
    hit = SD_PAY_CACHE.get(key)
    if hit and time.time() - hit[0] < max_age:
        return hit[1]
    if hit and stale and time.time() - hit[0] < DQ_STALE:
        dq_bg_refresh((d1, d2))
        return hit[1]
    path = SD_PAY_PATH.format(d1=d1, d2=d2)
    raw = _firm_sd_get(firm, path, "to'lovlar ro'yxatini", timeout=120) if firm \
        else sd_get(path, "to'lovlar ro'yxatini", xhr=True, timeout=120)
    try:
        j = json.loads(raw)
    except ValueError:
        j = None
    if not isinstance(j, dict):
        raise SalesDocError("SalesDoc to'lovlar ro'yxati tushunarsiz ko'rinishda keldi.")
    out, objs = [], j.get("dataObjs")
    if isinstance(objs, list) and objs and isinstance(objs[0], dict):
        for o in objs:
            out.append({"type": str(o.get("transType") or ""), "cur": _sd_cur(o.get("currency")),
                        "amount": _sd_num(o.get("sumOrigin") or o.get("sum")),
                        "client": " ".join(str(o.get("clientName") or o.get("name") or "").split()), "date": o.get("date") or ""})
    else:
        for r in j.get("data") or []:
            if isinstance(r, list) and len(r) > 21:
                out.append({"type": str(r[7] or ""), "cur": _sd_cur(r[8]), "amount": _sd_num(r[20]),
                            "client": " ".join(str(r[21] or r[5] or "").split()), "date": r[0]})
    out = [x for x in out if x["type"].strip().lower() in ("оплата", "") and x["amount"] > 0.005]
    SD_PAY_CACHE[key] = (time.time(), out)
    return out


def dq_kirim(d1, d2, stale=False):
    """Davrdagi to'lovlar jami (SalesDoc + Garnier) va mijoz bo'yicha {kalit|valyuta: summa}."""
    tot = {"uzs": 0.0, "usd": 0.0, "n": 0, "by": {}, "src": {}, "errors": [], "from": d1, "to": d2}
    srcs = ([(None, "SalesDoc")] if sd_cfg()["username"] else []) + \
        [(f, FIRMS[f]["name"]) for f in FIRMS if FIRMS[f]["kind"] == "salesdoc" and firm_on(f)]
    for f, nm in srcs:
        try:
            rows = sd_payments(d1, d2, f, stale=stale, max_age=120 if stale else 5)
        except SalesDocError as e:
            tot["errors"].append(f"{nm}: {e}")
            continue
        sx = tot["src"].setdefault(nm, {"uzs": 0.0, "usd": 0.0, "n": 0})
        for x in rows:
            tot[x["cur"]] += x["amount"]
            sx[x["cur"]] += x["amount"]
            sx["n"] += 1
            tot["n"] += 1
            k = f"{dq_fkey(x['client'])}|{x['cur']}"
            tot["by"][k] = tot["by"].get(k, 0.0) + x["amount"]
    for x in [tot, *tot["src"].values()]:
        x["uzs"], x["usd"] = round(x["uzs"], 2), round(x["usd"], 2)
    tot["ok"] = bool(srcs) and len(tot["errors"]) < len(srcs)
    return tot


def dq_period_start(days, end=None):
    """`end` kunigacha (yo'q bo'lsa — bugungacha) oxirgi `days` kun boshi: kun boshi nusxasi bor eng yaqin kun
    (Excel kunidan oldin emas)."""
    end = date.fromisoformat(end) if end else now_local().date()
    want = (end - timedelta(days=days - 1)).isoformat()
    base = dq_info().get("base_day") or want
    r = db.q("SELECT MIN(date) AS d FROM sd_debt_days WHERE date>=? AND date<=?", (max(want, base), end.isoformat()))
    return (r[0]["d"] if r and r[0]["d"] else max(want, base)), want


def dq_snap_days():
    """Kalendarda tanlash mumkin bo'lgan o'tgan kunlar: kun boshi va kun oxiri (ertasi kun boshi) nusxasi borlari."""
    have = {r["date"] for r in db.q("SELECT date FROM sd_debt_days")} | {dq_info().get("base_day") or ""}
    base = dq_info().get("base_day") or ""
    return sorted(d for d in have if d and d >= base and _add_days(d, 1) in have)


def dq_list(admin=False, days=1, on="", fresh=False):
    """Qarzdorlik ro'yxati. `on` — o'tgan kun (YYYY-MM-DD): o'sha kun oxiridagi qarzlar va o'sha kungacha
    `days` kunda uchirilgani (kunlik nusxalardan). Bo'sh yoki bugun — hozirgi holat (SalesDoc'dan jonli)."""
    today = now_local().date().isoformat()
    days = days if days in DQ_PERIODS else 1
    on = _dq_date(on)
    if on > today:
        return {"connected": bool(sd_cfg()["username"]), "error": f"{_ddmm(on)} — kelajak sana: bu kun uchun qarzdorlik holati hali yo'q.",
                "clients": [], "summary": {}, "admin": admin, "vadalar": [], "on": on, "base_day": dq_info().get("base_day") or ""}
    on = on if on < today else ""
    d1, want = dq_period_start(days, on or None)
    rep, err = sd_paid_report(d1, on or today, live_age=0 if fresh else 120, view=True)
    if err:
        return {"connected": bool(sd_cfg()["username"]), "error": err, "clients": [], "summary": {},
                "empty": not dq_info().get("base_day"), "admin": admin, "vadalar": [], "on": on, "snap_days": dq_snap_days(),
                "base_day": dq_info().get("base_day") or ""}
    if not on and not rep["notes"]:      # manba ishlamay, eski ma'lumot ko'rsatilayotgan bo'lsa — va'dalarga tegilmaydi
        vd_sync(rep["clients"])     # va'dalar faqat hozirgi holat bo'yicha tozalanadi
    names = {}
    for n in [x["name"] for x in rep["javobgar"] if x["name"] != DQ_NONE] + \
            [dq_person(r["javobgar"]) for r in db.q("SELECT DISTINCT javobgar FROM dq_meta WHERE javobgar<>''")]:
        names.setdefault(_jkey(n), n)
    names = sorted(names.values(), key=str.lower)
    kirim = dq_kirim(rep["from"], on or today, stale=not fresh)     # davri uchirilgan qarz bilan bir xil
    by = kirim.pop("by")
    for c in rep["clients"]:
        c["kirim"] = round(by.get(f"{dq_fkey(c['client'])}|{c['currency']}", 0.0), 2)
    return {"connected": True, "clients": rep["clients"], "kirim": kirim, "summary": rep["summary"], "base_label": rep["base_label"],
            "start_at": rep["start_at"], "end_at": rep["end_at"], "javobgars": names, "holats": DQ_HOLAT[:2], "sources": DQ_SRC,
            "admin": admin, "vadalar": vd_list() if admin else [],
            "days": days, "from": rep["from"], "from_want": want, "own": [dq_ckey(x) for x in DQ_OWN_SHOPS],
            "upd_at": dq_info().get("upd_at", ""), "on": on, "base_day": rep["base_day"], "snap_days": dq_snap_days(),
            "notes": rep["notes"], "late": rep["late"], "refreshing": DQ_BG["busy"],
            "firms": {f: firm_public(f) for f in FIRMS}}


def dq_orders(ckey, source, currency, on=""):
    """Mijozning SalesDoc buyurtmalari: yuk chiqqan sana, to'lov muddati, summa, qoldi va kunma-kun uchirilgan
    pullar (fakt). Kunlik uchirilgani kun boshi nusxalari farqidan: d kuni nusxasi — d-1 kun oxiridagi holat."""
    ck, today = dq_ckey(ckey), now_local().date().isoformat()
    if source != "salesdoc":
        return {"orders": [], "pays": []}
    base = db.q("SELECT odate, amount FROM dq_base WHERE ckey=? AND source='salesdoc' AND currency=? ORDER BY odate",
                (ck, currency))
    info = dq_info()
    base_day = info.get("base_day") or today
    days = [r["date"] for r in db.q("SELECT date FROM sd_debt_days WHERE date>? AND date<=? ORDER BY date", (base_day, today))]
    snaps = {}
    for d in days:
        g = {}
        for r in db.q("SELECT client, currency, odate, debt FROM sd_debt_snap WHERE date=?", (d,)):
            if dq_ckey(r["client"]) == ck and r["currency"] == currency:
                g[r["odate"]] = g.get(r["odate"], 0.0) + r["debt"]
        snaps[d] = g
    live, srok, summa, closed, firm = {}, {}, {}, {}, ""
    on = _dq_date(on) if _dq_date(on) < today else ""
    now_rows = sd_open_view(120)[0]
    if on:                      # o'tgan kun: qoldi va muddat o'sha kun oxiri bo'yicha
        for r in now_rows.values():
            if r.get("srok") and dq_ckey(r["client"]) == ck and r["currency"] == currency:
                srok[r["odate"]] = min(srok.get(r["odate"]) or r["srok"], r["srok"])
        now_rows, days, today = _sd_snap(_add_days(on, 1)), [d for d in days if d <= on], on
    for r in now_rows.values():
        if dq_ckey(r["client"]) == ck and r["currency"] == currency:
            o = r["odate"]
            live[o] = live.get(o, 0.0) + r["debt"]
            summa[o] = summa.get(o, 0.0) + r["summa"]
            closed[o] = closed.get(o, 0.0) + r.get("closed", 0.0)
            if r.get("srok"):
                srok[o] = min(srok.get(o) or r["srok"], r["srok"])
            firm = firm or r.get("firm") or ""
    orders, pays = [], {}
    for b in base:
        o, amt = b["odate"], b["amount"]
        prev = amt                              # Excel: base_day kuni boshidagi holat
        for d in days + ["live"]:
            cur = min((live if d == "live" else snaps[d]).get(o, 0.0), amt)
            # d kuni 00:05 dagi nusxa — oldingi kun oxiri; hozirgi holat bilan farq — bugun uchirilgani
            paid_day = today if d == "live" else (date.fromisoformat(d) - timedelta(days=1)).isoformat()
            if prev - cur > 0.005:
                x = pays.setdefault(paid_day, {"date": paid_day, "amount": 0.0, "orders": []})
                x["amount"] += prev - cur
                x["orders"].append(o)
            prev = cur
        left = min(live.get(o, 0.0), amt)
        orders.append({"odate": o, "srok": srok.get(o, ""), "base": round(amt, 2), "left": round(left, 2),
                       "paid": round(max(amt - left, 0.0), 2), "summa": round(summa.get(o, 0.0), 2),
                       "closed": round(closed.get(o, 0.0), 2), "overdue": bool(srok.get(o) and srok[o] < today and left > 0.005)})
    pl = sorted(pays.values(), key=lambda x: x["date"], reverse=True)
    for x in pl:
        x["amount"] = round(x["amount"], 2)
    return {"orders": orders, "pays": pl, "firm": firm, "base_day": base_day}


def _dq_date(v):
    v = str(v or "").strip()
    return v if re.fullmatch(r"\d{4}-\d{2}-\d{2}", v) else ""


def dq_agent_of(m, agent0):
    """Mijozning agenti: dashboard'da qo'lda o'zgartirilgan bo'lsa — o'sha, aks holda SalesDoc/Excel'dagisi."""
    return dq_person((m or {}).get("agent") or agent0)


def _dq_meta_upsert(c, ck, name, by, **f):
    """dq_meta'da faqat berilgan maydonlarni yangilaydi (qolganlari o'zgarmaydi)."""
    c.execute("INSERT OR IGNORE INTO dq_meta(ckey, name, javobgar, holat, promise, comment, agent) VALUES(?,?,'','','','','')",
              (ck, name[:200]))
    sets = ", ".join(f"{k}=?" for k in f)
    c.execute(f"UPDATE dq_meta SET {sets}, updated=?, by=? WHERE ckey=?", (*f.values(), fmt_time(now_local()), by, ck))


def dq_reassign(b, by):
    """Bir javobgar/agentning HAMMA mijozlarini boshqasiga o'tkazish (masalan, xodim ketganda)."""
    kind = b.get("by")
    if kind not in ("jav", "agent"):
        return 400, {"error": "Javobgar yoki agent tanlanmagan"}
    src, dst = " ".join(str(b.get("from") or "").split()), " ".join(str(b.get("to") or "").split())[:100]
    if not src:
        return 400, {"error": "Kimdan o'tkazilishi ko'rsatilmagan"}
    if not dst:
        return 400, {"error": "Kimga o'tkazilishini yozing"}
    none = src.startswith("—")                 # «— belgilanmagan / ko'rsatilmagan» guruhi
    meta, names, ags, fas = dq_meta(), {}, {}, {}
    fag = {f: firm_agents(f) for f in FIRMS}
    for r in db.q("SELECT ckey, client, agent, source FROM dq_base"):
        names.setdefault(r["ckey"], r["client"])
        fa = (fag.get(r["source"]) or {}).get(dq_fkey(r["client"])) or ""
        if fa:
            fas[r["ckey"]] = fa
        ags.setdefault(r["ckey"], set()).add(fa or r["agent"] or "")   # so'm va $ qarzida agent har xil bo'lishi mumkin
    if kind == "jav":
        dst = dq_jav_name(dst)
        cur = lambda ck: {dq_eff_jav(meta.get(ck), fas.get(ck, ""))}
    else:
        cur = lambda ck: {dq_agent_of(meta.get(ck), a) for a in ags[ck]}
    cks = [ck for ck in names if any((not v) if none else _jkey(v) == _jkey(src) for v in cur(ck))]
    if not cks:
        return 404, {"error": "Bu guruhda mijoz topilmadi"}
    if not none and _jkey(src) == _jkey(dst):
        return 400, {"error": "Yangi nom eskisi bilan bir xil"}
    with db.lock:
        c = db.conn
        for ck in cks:
            _dq_meta_upsert(c, ck, names[ck], by, **({"javobgar": dst} if kind == "jav" else {"agent": dst}))
        c.commit()
    print(f"[qarzdorlik] {by}: {'javobgar' if kind == 'jav' else 'agent'} «{src}» → «{dst}» ({len(cks)} ta mijoz)", flush=True)
    return 200, {"ok": True, "n": len(cks), "to": dst}


def dq_group_xlsx(b):
    """Bitta javobgar/agent mijozlari — Excel. Jadval sahifada (joriy filtr, saralash, yashirilgan ustunlar bilan)
    tuziladi; server faqat .xlsx qilib beradi."""
    cols, rows, foot = b.get("cols"), b.get("rows"), b.get("foot") or []
    if not isinstance(cols, list) or not isinstance(rows, list) or not isinstance(foot, list) \
            or not 0 < len(cols) <= 30 or len(rows) > 20000 or len(foot) > 10:
        return None
    cc = []
    for c in cols:
        if not (isinstance(c, list) and len(c) == 3 and c[1] in ("s", "n", "m", "u", "d")):
            return None
        cc.append((str(c[0])[:60], c[1], max(4, min(int(c[2] or 12), 80))))

    def clean(r):
        if not isinstance(r, list):
            return None
        return [v if isinstance(v, (int, float)) and not isinstance(v, bool) else ("" if v is None else str(v)[:2000])
                for v in r[:len(cc)]]
    rr, ff = [clean(r) for r in rows], [clean(r) for r in foot]
    if any(r is None for r in rr + ff):
        return None
    name = " ".join(str(b.get("name") or "Qarzdorlik").split())[:31]
    return xlsx_bytes([(name, cc, rr, ff)])


def dq_meta_save(b, by):
    ck = dq_ckey(b.get("ckey") or b.get("client"))
    if not ck:
        return 400, {"error": "Mijoz ko'rsatilmagan"}
    holat = str(b.get("holat") or "")
    if holat and holat not in DQ_HOLAT:
        return 400, {"error": "Holat noto'g'ri"}
    promise = str(b.get("promise") or "").strip()
    if promise and not _dq_date(promise):
        return 400, {"error": "Beriladigan sana noto'g'ri"}
    f = {"javobgar": dq_jav_name(b.get("javobgar")), "holat": holat, "promise": promise,
         "comment": str(b.get("comment") or "").strip()[:2000]}
    if "agent" in b:     # bo'sh — SalesDoc/Excel'dagi agentga qaytadi
        ag = " ".join(str(b.get("agent") or "").split())[:100]
        f["agent"] = "" if _jkey(dq_person(ag)) == _jkey(dq_person(b.get("agent0"))) else ag
    with db.lock:
        _dq_meta_upsert(db.conn, ck, str(b.get("client") or ""), by, **f)
        db.conn.commit()
    return 200, {"ok": True}


def dq_meta_bulk(b, by):
    """Belgilangan bir nechta mijozga bir yo'la «Beriladigan sana» va/yoki izoh.
    Berilmagan maydon o'zgarmaydi; izoh «add» bo'lsa — eskisi o'chmaydi, oxiriga qo'shiladi."""
    items = b.get("clients")
    if not isinstance(items, list) or not items:
        return 400, {"error": "Mijoz belgilanmagan"}
    if len(items) > 5000:
        return 400, {"error": "Juda ko'p mijoz"}
    cl = {}
    for it in items:
        it = it if isinstance(it, dict) else {}
        ck = dq_ckey(it.get("ckey") or it.get("client"))
        if ck:
            cl.setdefault(ck, str(it.get("client") or ""))
    if not cl:
        return 400, {"error": "Mijoz belgilanmagan"}
    f = {}
    if "promise" in b:
        promise = str(b.get("promise") or "").strip()
        if promise:
            try:
                date.fromisoformat(_dq_date(promise))
            except ValueError:
                return 400, {"error": "Beriladigan sana noto'g'ri"}
        f["promise"] = promise
    com, mode = str(b.get("comment") or "").strip()[:2000], b.get("comment_mode") or "add"
    if mode not in ("add", "set", "clear"):
        return 400, {"error": "Izoh rejimi noto'g'ri"}
    if mode == "clear":
        com = ""
    elif not com:
        mode = ""
    if not f and not mode:
        return 400, {"error": "Beriladigan sana yoki izohni kiriting"}
    with db.lock:
        c = db.conn
        old = {r["ckey"]: r["comment"] or "" for r in c.execute("SELECT ckey, comment FROM dq_meta").fetchall()}
        for ck, name in cl.items():
            g = dict(f)
            if mode == "add":
                o = old.get(ck, "")
                g["comment"] = o if com in o else ((o + "\n" + com) if o else com)[-2000:]
            elif mode:
                g["comment"] = com
            _dq_meta_upsert(c, ck, name, by, **g)
        c.commit()
    print(f"[qarzdorlik] {by}: {len(cl)} ta mijozga birdaniga" + (f" sana «{f['promise'] or 'o‘chirildi'}»" if f else "")
          + (f" izoh ({mode})" if mode else ""), flush=True)
    return 200, {"ok": True, "n": len(cl)}


def _dq_money(v):
    try:
        v = round(float(str(v).replace(" ", "").replace(",", ".")), 2)
    except ValueError:
        return None
    return v if 0 < v < 1e13 else None


def dq_pay_add(b, by):
    ck, src, cur = dq_ckey(b.get("ckey")), str(b.get("source") or ""), str(b.get("currency") or "")
    if not ck or src not in DQ_SRC or src == "salesdoc" or cur not in SD_CUR_NAME:
        return 400, {"error": "SalesDoc qarzlari SalesDoc'ning o'zidan hisoblanadi — qo'lda faqat qo'lda yuritiladigan qarzga kiritiladi"}
    amt, day = _dq_money(b.get("amount")), _dq_date(b.get("date")) or now_local().date().isoformat()
    if not amt:
        return 400, {"error": "Summani kiriting"}
    if not db.q("SELECT 1 FROM dq_base WHERE ckey=? AND source=? AND currency=?", (ck, src, cur)):
        return 404, {"error": "Bu mijozning qo'lda yuritiladigan qarzi yo'q"}
    db.x("INSERT INTO dq_pay(ckey, source, currency, date, amount, note, by, at) VALUES(?,?,?,?,?,?,?,?)",
         (ck, src, cur, day, amt, str(b.get("note") or "").strip()[:500], by, fmt_time(now_local())))
    return 200, {"ok": True}


def dq_history(ck):
    ck = dq_ckey(ck)
    return {"pays": db.q("SELECT id, source, currency, date, amount, note, by, at FROM dq_pay WHERE ckey=? ORDER BY date DESC, id DESC", (ck,)),
            "base": db.q("SELECT source, currency, odate, amount FROM dq_base WHERE ckey=? ORDER BY odate", (ck,))}


def dq_pay_del(b):
    pid = int(b.get("id") or 0)
    if not db.n("DELETE FROM dq_pay WHERE id=?", (pid,)):
        return 404, {"error": "Topilmadi"}
    return 200, {"ok": True}


# --- To'lov va'dasi: mijoz qachon pul berishga va'da qilgani. FAQAT ADMIN ko'radi va o'zgartiradi.
# Bitta mijozda (manba + mijoz kaliti) bitta va'da. Har o'zgarish jurnalga yoziladi.
VD_BAD_DATE = "Sanani to'g'ri kiriting (kun, oy, yil)"
VD_SYSTEM = "tizim"


def vd_list():
    return db.q("SELECT manba, ckey, mijoz, sana, izoh, kim, qachon FROM mijoz_vadalari ORDER BY sana, mijoz")


def vd_map():
    return {(r["manba"], r["ckey"]): r for r in vd_list()}


def _vd_val(sana, izoh):
    if not sana:
        return ""
    return _ddmm(sana) + (f" ({izoh})" if izoh else "")


def _vd_log(c, manba, ckey, mijoz, kim, eski, yangi):
    c.execute("INSERT INTO mijoz_vadalari_jurnal(manba, ckey, mijoz, kim, qachon, eski, yangi) VALUES(?,?,?,?,?,?,?)",
              (manba, ckey, mijoz, kim, fmt_time(now_local()), eski, yangi))


def vd_valid_date(v):
    """Haqiqiy sana (YYYY-MM-DD), yili 2020–2100. Noto'g'ri bo'lsa — None."""
    v = str(v or "").strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
        return None
    try:
        d = date.fromisoformat(v)
    except ValueError:
        return None
    return v if 2020 <= d.year <= 2100 else None


def vd_save(b, by):
    """Sana va izohni saqlash; sana bo'sh bo'lsa — va'da o'chiriladi."""
    manba, ck = str(b.get("manba") or b.get("source") or ""), dq_ckey(b.get("ckey") or b.get("client"))
    if manba not in DQ_SRC or not ck:
        return 400, {"error": "Mijoz ko'rsatilmagan"}
    raw = str(b.get("sana") or "").strip()
    izoh = str(b.get("izoh") or "").replace("\r", "").strip()[:500]
    sana = vd_valid_date(raw) if raw else ""
    if sana is None:
        return 400, {"error": VD_BAD_DATE}
    with db.lock:
        c = db.conn
        old = c.execute("SELECT mijoz, sana, izoh FROM mijoz_vadalari WHERE manba=? AND ckey=?", (manba, ck)).fetchone()
        if sana:
            cl = c.execute("SELECT client FROM dq_base WHERE ckey=? AND source=? LIMIT 1", (ck, manba)).fetchone()
            if not cl:
                return 404, {"error": "Bu mijoz qarzlar ro'yxatida yo'q"}
            mijoz = cl[0]
        else:
            mijoz = old[0] if old else str(b.get("client") or "")[:200]
        eski = _vd_val(old[1], old[2]) if old else ""
        yangi = _vd_val(sana, izoh)
        if eski == yangi:
            sana = None
        elif sana:
            c.execute("INSERT OR REPLACE INTO mijoz_vadalari(manba, ckey, mijoz, sana, izoh, kim, qachon) VALUES(?,?,?,?,?,?,?)",
                      (manba, ck, mijoz, sana, izoh, by, fmt_time(now_local())))
        else:
            c.execute("DELETE FROM mijoz_vadalari WHERE manba=? AND ckey=?", (manba, ck))
        if sana is not None:
            _vd_log(c, manba, ck, mijoz, by, eski, yangi)
            c.commit()
    return 200, {"ok": True, "changed": sana is not None, "vadalar": vd_list()}


def vd_journal(manba, ckey, limit=30):
    return db.q("SELECT kim, qachon, eski, yangi FROM mijoz_vadalari_jurnal WHERE manba=? AND ckey=? ORDER BY id DESC LIMIT ?",
                (manba, dq_ckey(ckey), limit))


def vd_sync(clients):
    """Har sinxronlashdan (qarzlar yangilangandan) keyin: qarzi to'liq yopilgan yoki ro'yxatdan chiqqan mijozning va'dasi
    o'chadi; mijoz kaliti (manba) o'zgargan, lekin shu nomli yagona mijoz bor bo'lsa — va'da o'sha mijozga ko'chadi.
    Xato bo'lsa ham sinxronlash to'xtamaydi (faqat yozib qo'yiladi)."""
    try:
        left, names = {}, {}
        for c in clients:
            k = (c["source"], c["ckey"])
            left[k] = left.get(k, 0.0) + max(float(c.get("left") or 0), 0.0)
            names.setdefault(c["ckey"], set()).add(k)
            names.setdefault(dq_ckey(c.get("client")), set()).add(k)
        with db.lock:
            con = db.conn
            rows = con.execute("SELECT manba, ckey, mijoz, sana, izoh FROM mijoz_vadalari").fetchall()
            taken = {(r[0], r[1]) for r in rows}
            changed = False
            for manba, ck, mijoz, sana, izoh in rows:
                k = (manba, ck)
                if k not in left:
                    cand = (names.get(ck, set()) | names.get(dq_ckey(mijoz), set())) - taken
                    if len(cand) == 1:
                        nk = next(iter(cand))
                        nm = next((c["client"] for c in clients if (c["source"], c["ckey"]) == nk), mijoz)
                        con.execute("UPDATE mijoz_vadalari SET manba=?, ckey=?, mijoz=? WHERE manba=? AND ckey=?",
                                    (nk[0], nk[1], nm, manba, ck))
                        val = _vd_val(sana, izoh)
                        _vd_log(con, manba, ck, mijoz, VD_SYSTEM, val, f"{val} → {DQ_SRC.get(nk[0], nk[0])}: {nm}")
                        _vd_log(con, nk[0], nk[1], nm, VD_SYSTEM, f"{DQ_SRC.get(manba, manba)}: {mijoz}", val)
                        taken.discard(k)
                        taken.add(nk)
                        k, ck, manba, mijoz, changed = nk, nk[1], nk[0], nm, True
                    elif cand:
                        continue        # bir nechta o'xshash mijoz — o'zi tanlamaymiz
                if left.get(k, 0.0) < 0.005:
                    con.execute("DELETE FROM mijoz_vadalari WHERE manba=? AND ckey=?", (manba, ck))
                    _vd_log(con, manba, ck, mijoz, VD_SYSTEM + " (qarz yopildi)", _vd_val(sana, izoh), "")
                    taken.discard(k)
                    changed = True
            if changed:
                con.commit()
    except Exception as e:
        print(f"[to'lov va'dasi] sinxronlashdan keyingi tekshiruv xatosi: {e}", flush=True)


def vd_sync_now():
    """Qarzlar ro'yxati yangilangandan keyin (Excel yuklash, kun boshi nusxasi) — xatosi sinxronlashga ta'sir qilmaydi."""
    try:
        t = now_local().date().isoformat()
        rep, err = sd_paid_report(t, t, live_age=600)
        if not err:
            vd_sync(rep["clients"])
    except Exception as e:
        print(f"[to'lov va'dasi] {e}", flush=True)


# --- Excel'dan boshlang'ich holat
def xlsx_read(raw):
    """Kutubxonasiz .xlsx o'qish: {varaq_nomi: [{ustun_harfi: qiymat}, ...]}"""
    import zipfile
    try:
        z = zipfile.ZipFile(io.BytesIO(raw))
        names = z.namelist()
        ss = []
        if "xl/sharedStrings.xml" in names:
            x = z.read("xl/sharedStrings.xml").decode("utf-8")
            for si in re.findall(r"<si>(.*?)</si>", x, re.S):
                ss.append(html.unescape("".join(re.findall(r"<t[^>]*>(.*?)</t>", si, re.S))))
        wb = z.read("xl/workbook.xml").decode("utf-8")
        rels = z.read("xl/_rels/workbook.xml.rels").decode("utf-8")
    except Exception:
        raise ValueError("Fayl .xlsx emas yoki buzilgan")
    target = {i: t for i, t in re.findall(r'<Relationship [^>]*Id="([^"]+)"[^>]*Target="([^"]+)"', rels)}
    target.update({i: t for t, i in re.findall(r'<Relationship [^>]*Target="([^"]+)"[^>]*Id="([^"]+)"', rels)})
    out = {}
    for tag in re.findall(r"<sheet [^>]*/>", wb):
        nm = html.unescape((re.search(r'name="([^"]*)"', tag) or [None, ""])[1])
        rid = (re.search(r'r:id="([^"]*)"', tag) or [None, ""])[1]
        path = target.get(rid, "")
        path = path.lstrip("/") if path.startswith("/") else "xl/" + path
        if path not in names:
            continue
        x = z.read(path).decode("utf-8")
        rows = []
        for body in re.findall(r"<row[^>]*>(.*?)</row>", x, re.S):
            d = {}
            for col, attrs, inner in re.findall(r'<c r="([A-Z]+)\d+"([^>]*?)(?:/>|>(.*?)</c>)', body, re.S):
                v = re.search(r"<v>(.*?)</v>", inner or "")
                t = re.search(r't="(\w+)"', attrs)
                val = html.unescape(v.group(1)) if v else html.unescape("".join(re.findall(r"<t[^>]*>(.*?)</t>", inner or "")))
                if t and t.group(1) == "s" and v:
                    val = ss[int(val)] if int(val) < len(ss) else ""
                d[col] = val.strip()
            rows.append(d)
        out[nm] = rows
    return out


DQ_COLS = {"client": ("название клиента", "клиент"), "agent": ("агент",), "holat": ("holati",), "javobgar": ("javobgar",),
           "promise": ("beriladigan sana",), "currency": ("способ оплаты",), "date": ("дата",),
           "amount": ("остаток долга",), "tel": ("номер телефона", "телефон"),
           "comment": ("izoh", "izohi", "izohlar", "comment", "комментарий", "коментарий", "примечание", "изох")}


def _xl_date(v):
    v = (v or "").strip()
    if re.fullmatch(r"\d{5}(\.\d+)?", v):
        return (date(1899, 12, 30) + timedelta(days=int(float(v)))).isoformat()
    m = re.fullmatch(r"(\d{2})[./](\d{2})[./](\d{4}).*", v)
    if m:
        return f"{m.group(3)}-{m.group(2)}-{m.group(1)}"
    return v if re.fullmatch(r"\d{4}-\d{2}-\d{2}", v) else ""


def dq_parse_excel(raw):
    """Qarzdorlik Excel'idan qatorlar: mijoz, agent, holat, javobgar, beriladigan sana, valyuta, sana, qoldiq."""
    sheets = xlsx_read(raw)
    best = None
    for nm, rows in sheets.items():
        for i, r in enumerate(rows[:10]):
            low = {c: v.lower().strip() for c, v in r.items()}
            m = {f: next((c for c, v in low.items() if v in keys), None) for f, keys in DQ_COLS.items()}
            if m["client"] and m["amount"] and m["currency"]:
                score = sum(1 for v in m.values() if v) + (5 if nm.lower() == "sales" else 0)
                if not best or score > best[0]:
                    best = (score, nm, i, m)
    if not best:
        raise ValueError("Excel'da «Название клиента», «Способ оплаты» va «Остаток долга» ustunlari bor varaq topilmadi")
    _, nm, hi, m = best
    out = []
    for r in sheets[nm][hi + 1:]:
        g = lambda f: r.get(m[f], "") if m[f] else ""
        try:
            amt = abs(float(g("amount").replace(" ", "").replace(",", ".")))
        except ValueError:
            continue
        if not g("client") or amt < 0.005:
            continue
        prom = g("promise")
        out.append({"client": g("client"), "agent": g("agent"), "holat": g("holat"), "javobgar": g("javobgar"),
                    "promise": _xl_date(prom), "promise_text": "" if _xl_date(prom) else prom, "comment": g("comment"),
                    "currency": _sd_cur(g("currency")), "odate": _xl_date(g("date")), "amount": amt, "tel": g("tel")})
    return nm, out


def _dq_meta_rows(rows):
    """Excel qatorlaridan mijoz bo'yicha: javobgar (eng ko'p yozilgani), holat, beriladigan sana, izoh."""
    meta, spell = {}, {}
    for r in rows:
        ck = dq_ckey(r["client"])
        mm = meta.setdefault(ck, {"name": r["client"], "jav": {}, "hol": {}, "prom": "", "txt": []})
        if r["javobgar"]:
            mm["jav"][r["javobgar"]] = mm["jav"].get(r["javobgar"], 0) + 1
            d = spell.setdefault(_jkey(r["javobgar"]), {})
            nm = " ".join(r["javobgar"].split())
            d[nm] = d.get(nm, 0) + 1
        if r["holat"] in DQ_HOLAT:
            mm["hol"][r["holat"]] = mm["hol"].get(r["holat"], 0) + 1
        mm["prom"] = mm["prom"] or r["promise"]
        for t in (r.get("comment") or "", r.get("promise_text") or ""):
            t = " ".join(t.split())
            if t and t not in mm["txt"]:
                mm["txt"].append(t)
    canon = {k: max(v, key=v.get) for k, v in spell.items()}
    return meta, canon


def _dq_meta_merge(c, meta, canon, now, by, holat, only=None):
    """Excel'dagi javobgar / beriladigan sana / izoh (va boshidan yuklashda holat) dashboard'ga o'tadi, lekin
    dashboard'da kiritilgani o'chmaydi:
    - Excel'da bo'sh katak hech narsani o'zgartirmaydi;
    - dashboard'dagi qiymat Excel'dagidan boshqacha bo'lsa — faqat Excel'da shu qiymat oxirgi yuklashdan beri
      o'zgargan bo'lsa almashadi (aks holda dashboard'da qo'lda kiritilgani qoladi);
    - izoh o'chirilmaydi: Excel'dagi yangi matn oxiriga qo'shiladi."""
    old_meta = {r["ckey"]: dict(r) for r in c.execute("SELECT * FROM dq_meta").fetchall()}
    ch = {"javobgar": 0, "holat": 0, "promise": 0, "comment": 0, "kept": 0}
    for ck, mm in meta.items():
        if only is not None and ck not in only:
            continue
        o = old_meta.get(ck) or {}
        xl = {"javobgar": canon[_jkey(max(mm["jav"], key=mm["jav"].get))] if mm["jav"] else "",
              "holat": max(mm["hol"], key=mm["hol"].get) if (holat and mm["hol"]) else "", "promise": mm["prom"]}
        new, last, kept = {}, {}, False
        for f, lc in (("javobgar", "xl_jav"), ("holat", "xl_hol"), ("promise", "xl_prom")):
            x, cur, prev = xl[f], o.get(f) or "", o.get(lc) or ""
            last[lc] = x or prev
            if not x or not cur or _jkey(x) == _jkey(cur):
                new[f] = x or cur
            elif prev and _jkey(x) != _jkey(prev):      # Excel'da o'zgartirilgan — Excel'niki
                new[f] = x
            else:                                       # Excel'da o'zgarmagan — dashboard'da kiritilgani qoladi
                new[f], kept = cur, True
        com = o.get("comment") or ""
        for t in mm["txt"]:
            if t not in com:
                com = (com + "\n" + t) if com else t
        new["comment"] = com
        diff = [f for f in new if _jkey(new[f]) != _jkey(o.get(f) or "")]
        for f in diff:
            ch[f] += 1
        ch["kept"] += kept
        if not o:
            c.execute("INSERT INTO dq_meta(ckey, name, javobgar, holat, promise, comment, updated, by, agent, xl_jav, xl_hol, xl_prom) "
                      "VALUES(?,?,?,?,?,?,?,?,'',?,?,?)", (ck, mm["name"], new["javobgar"], new["holat"], new["promise"],
                                                           new["comment"], now, by, last["xl_jav"], last["xl_hol"], last["xl_prom"]))
        else:
            c.execute("UPDATE dq_meta SET javobgar=?, holat=?, promise=?, comment=?, xl_jav=?, xl_hol=?, xl_prom=?"
                      + (", updated=?, by=?" if diff else "") + " WHERE ckey=?",
                      (new["javobgar"], new["holat"], new["promise"], new["comment"], last["xl_jav"], last["xl_hol"],
                       last["xl_prom"], *((now, by) if diff else ()), ck))
    return ch


def dq_import_meta(raw, by):
    """Yangilash: Excel'dan faqat javobgar, beriladigan sana va izoh olinadi. Qarz summalari, qatorlar, holat,
    uchirilgan summalar, to'lov va'dalari va kunlik nusxalar o'zgarmaydi."""
    info = dq_info()
    if not info.get("base_day"):
        raise ValueError("Hali boshlang'ich Excel yuklanmagan — avval «Boshidan yuklash» bilan yuklang")
    sheet, rows = dq_parse_excel(raw)
    if not rows:
        raise ValueError(f"«{sheet}» varag'ida qarz qatori topilmadi")
    known = {r["ckey"] for r in db.q("SELECT DISTINCT ckey FROM dq_base")}
    meta, canon = _dq_meta_rows(rows)
    now = fmt_time(now_local())
    with db.lock:
        c = db.conn
        ch = _dq_meta_merge(c, meta, canon, now, by, holat=False, only=known)
        c.execute("INSERT OR REPLACE INTO dq_info(k, v) VALUES('upd_at', ?)", (now,))
        c.execute("INSERT OR REPLACE INTO dq_info(k, v) VALUES('upd_by', ?)", (by,))
        c.commit()
    miss = [mm["name"] for ck, mm in meta.items() if ck not in known]
    return {"ok": True, "sheet": sheet, "rows": len(rows), "clients": len(meta) - len(miss), "sources": {},
            "odd": [], "odd_count": 0, "base_day": info["base_day"], "label": info.get("label") or "", "update": True,
            "changes": ch, "missing": miss[:30], "missing_count": len(miss)}


def dq_import(raw, xl_day, label, by, update=False):
    """Boshidan yuklash: Excel'ning sales varag'i — boshlang'ich qarz (xl_day kechqurungi holat; hisob ertasidan
    boshlanadi). Oldingi boshlang'ich holat va kunlik nusxalar o'chiriladi. Qo'lda kiritilgan uchirilgan summalar,
    to'lov va'dalari, izohlar va dashboard'da o'zgartirilgan javobgarlar O'CHIRILMAYDI (_dq_meta_merge).
    update=True — yangilash: Excel'dan faqat javobgar, beriladigan sana va izoh olinadi (dq_import_meta)."""
    if update:
        return dq_import_meta(raw, by)
    info = dq_info()
    sheet, rows = dq_parse_excel(raw)
    if not rows:
        raise ValueError(f"«{sheet}» varag'ida qarz qatori topilmadi")
    base_day = info["base_day"] if update else _next_day(xl_day)
    # yangilashda ilgari bor qator manbasini saqlaydi (SalesDoc javobi o'zgarsa ham tarix boshqa manbaga o'tib ketmasin)
    old_src = {(r["ckey"], r["currency"], r["odate"]): r["source"]
               for r in db.q("SELECT ckey, source, currency, odate FROM dq_base")} if update else {}
    all_keys, sd_names, sd_all = set(), set(), []
    for r in _sd_debt_rows(1, timeout=300):           # hamma buyurtmalar (yopilganlari ham) — qator SalesDoc'nikimi?
        ck = dq_ckey(r.get("client"))
        sd_names.add(ck)
        all_keys.add((ck, _sd_cur(r.get("currency")), _sd_date(r.get("date"))[:10]))
        sd_all.append((dq_fkey(r.get("client")), _sd_cur(r.get("currency")), _sd_date(r.get("date"))[:10],
                       abs(_sd_num(r.get("summa"))), " ".join(str(r.get("client") or "").split()),
                       " ".join(str(r.get("agent") or "").split())))
    orders_save("salesdoc", sd_all)
    base, meta, stat, odd = {}, {}, {}, []
    for r in rows:
        ck = dq_ckey(r["client"])
        k = (ck, r["currency"], r["odate"])
        ag = dq_ckey(r["agent"])
        src = old_src.get(k) or ("garnier" if ag in ("garnier", "garner") else "linko" if ag == "linko" else
                                 "salesdoc" if k in all_keys else "qolda")
        if src == "qolda" and ck in sd_names and ck not in DQ_ALIAS_TARGETS:
            odd.append(f"{r['client']} ({r['odate'] or 'sanasiz'}, {_money(r['amount'], r['currency'])})")
        st = stat.setdefault(DQ_SRC[src], {"rows": 0, "uzs": 0.0, "usd": 0.0})
        st["rows"] += 1
        st[r["currency"]] += r["amount"]
        x = base.setdefault((ck, src, r["currency"], r["odate"]),
                            {"client": r["client"], "agent": r["agent"], "tel": r["tel"], "amount": 0.0})
        x["amount"] += r["amount"]
        x["tel"] = x["tel"] or r["tel"]
        meta.setdefault(ck, 1)
    meta, canon = _dq_meta_rows(rows)
    now = fmt_time(now_local())
    label = label or f"{_ddmm(xl_day)} kechqurun (Excel)"
    old_base = {(r["ckey"], r["source"], r["currency"], r["odate"]): r["amount"] for r in db.q("SELECT * FROM dq_base")} \
        if update else {}
    old_meta = {r["ckey"]: r for r in db.q("SELECT * FROM dq_meta")}
    ch = {"added": 0, "removed": 0, "amount": 0, "javobgar": 0, "holat": 0, "promise": 0}
    if update:
        for k, x in base.items():
            if k not in old_base:
                ch["added"] += 1
            elif abs(old_base[k] - round(x["amount"], 2)) > 0.005:
                ch["amount"] += 1
        ch["removed"] = sum(1 for k in old_base if k not in base)
    with db.lock:
        c = db.conn
        sent = c.execute("SELECT sent FROM sd_debt_days WHERE date=?", (base_day,)).fetchone()
        c.execute("DELETE FROM dq_base")
        c.executemany("INSERT INTO dq_base(ckey, source, currency, odate, client, agent, tel, amount) VALUES(?,?,?,?,?,?,?,?)",
                      [(k[0], k[1], k[2], k[3], x["client"], x["agent"], x["tel"], round(x["amount"], 2))
                       for k, x in base.items()])
        if update:
            c.execute("UPDATE sd_debt_days SET rows=? WHERE date=?", (len(base), base_day))
            c.execute("INSERT OR REPLACE INTO dq_info(k, v) VALUES('upd_at', ?)", (now,))
            c.execute("INSERT OR REPLACE INTO dq_info(k, v) VALUES('upd_by', ?)", (by,))
        else:
            c.execute("DELETE FROM sd_debt_snap")       # eski boshlang'ich holatga tegishli nusxalar
            c.execute("DELETE FROM sd_debt_days")
            # boshlang'ich kun qatori: shu kuni nusxa olinmaydi (kun boshi holati — Excel), yuborilgan bo'lsa — belgisi qoladi
            c.execute("INSERT INTO sd_debt_days(date, taken, rows, sent) VALUES(?,?,?,?)",
                      (base_day, label, len(base), sent[0] if sent else None))
            # qo'lda kiritilgan uchirilgan summalar o'chirilmaydi (hisobga faqat yangi boshlang'ich kundan keyingilari kiradi)
            c.execute("DELETE FROM dq_info WHERE k IN ('upd_at', 'upd_by')")
            for k, v in (("base_day", base_day), ("xl_day", xl_day), ("label", label), ("sheet", sheet), ("at", now), ("by", by)):
                c.execute("INSERT OR REPLACE INTO dq_info(k, v) VALUES(?,?)", (k, v))
        _dq_meta_merge(c, meta, canon, now, by, holat=True)
        c.commit()
    SD_OPEN_CACHE.clear()
    try:
        dq_alias_fix()
    except Exception as e:          # SalesDoc javob bermasa — keyingi ochilishda qayta urinadi
        print(f"[qarzdorlik] dq_alias_fix: {e}", flush=True)
    vd_sync_now()
    return {"ok": True, "sheet": sheet, "rows": len(rows), "sources": stat, "clients": len(meta),
            "odd": odd[:30], "odd_count": len(odd), "base_day": base_day, "label": label,
            "update": update, "changes": ch if update else None}


# ----------------------------------------------------------------- Hodimlar oyligi
# Xodim oylik/avans so'rab kelganda: hozir qancha berish mumkin. Oylik va qarz — Excel'dan (yoki dashboard'da qo'lda),
# ishlagan kun — Face ID davomatidan, olgan avansi — SalesDoc «Расходы»dagi ish haqi / avans / oylik xarajatlaridan
# (xodim ismi izohda yoki moddada). Berish mumkin = oylik ÷ kunlar × ishlagan kun − olgan avans − qarz.
# Excel qayta yuklanganda dashboard'da qo'lda o'zgartirilgan oylik/qarz o'chmaydi (Excel'da o'sha qiymat o'zgarmagan bo'lsa).
HD_DAYS = 30            # oylik necha kunga beriladi (Excel'dagi «Oylik necha kunga beriladi» bilan almashadi)
HD_COLS = {"fio": ("f.i", "f.i.o", "fio", "фио", "familiya ism", "xodim", "hodim", "ф.и.о", "ф.и", "сотрудник"),
           "fam": ("familiya", "фамилия"), "ism": ("ism", "имя"),
           "lavozim": ("lavozim", "должность"),
           "oylik": ("oylik", "oylik (so'm)", "haqi", "ish haqi", "oklad", "оклад", "зарплата", "ойлик"),
           "qarz": ("qarz", "qarzi", "qarz (so'm)", "долг", "карз", "қарз"),
           "tel": ("telefon", "телефон", "tel")}


def _hd_tokens(s):
    return {t for t in (_nm_key(w) for w in re.split(r"[\s,.;/()-]+", s or "")) if len(t) >= 3}


def _hd_same(a, b):
    """Ikki ism bitta odammi: qisqarog'idagi hamma so'zlar (kamida 2 ta, yoki ism bitta so'z bo'lsa — o'sha) ikkinchisida bor."""
    ta, tb = _hd_tokens(a), _hd_tokens(b)
    if not ta or not tb:
        return False
    x, y = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    return x <= y and (len(x) >= 2 or len(y) == 1)


def _hd_num(v):
    try:
        return round(abs(float(str(v).replace(" ", "").replace("\xa0", "").replace(",", "."))), 2)
    except ValueError:
        return None


def hd_parse_excel(raw):
    """Excel'dan xodimlar: F.I (yoki Familiya + Ism), lavozim, oylik, qarz, telefon. Bir yoki bir necha varaqdan."""
    sheets = xlsx_read(raw)
    out, days, used = {}, None, []
    for nm, rows in sheets.items():
        for r in rows[:6]:
            for c, v in r.items():
                if re.search(r"necha kunga", v or "", re.I):
                    for v2 in r.values():
                        n = _hd_num(v2)
                        if n and 20 <= n <= 31:
                            days = int(n)
        for i, r in enumerate(rows[:12]):
            low = {c: " ".join((v or "").lower().split()) for c, v in r.items()}
            m = {f: next((c for c, v in low.items() if v in keys), None) for f, keys in HD_COLS.items()}
            if not ((m["fio"] or (m["fam"] and m["ism"])) and (m["oylik"] or m["qarz"])):
                continue
            used.append(nm)
            for r2 in rows[i + 1:]:
                g = lambda f: (r2.get(m[f], "") if m[f] else "").strip()
                fio = g("fio") or " ".join(x for x in (g("fam"), g("ism")) if x)
                fio = " ".join(fio.split())
                if not fio or not _hd_tokens(fio):
                    continue
                k = _nm_key(fio)
                x = out.setdefault(k, {"fio": fio, "lavozim": "", "oylik": None, "qarz": None, "tel": ""})
                x["lavozim"] = x["lavozim"] or g("lavozim")
                x["tel"] = x["tel"] or g("tel")
                for f in ("oylik", "qarz"):
                    v = _hd_num(g(f)) if g(f) else None
                    if v is not None:
                        x[f] = v
            break
    if not out:
        raise ValueError("Excel'da «F.I» (yoki «Familiya» va «Ism») hamda «Oylik» yoki «Qarz» ustunlari bor varaq topilmadi")
    return out, days, used


def hd_import(raw, by):
    rows, days, used = hd_parse_excel(raw)
    old = {r["key"]: r for r in db.q("SELECT * FROM hd_staff")}
    now, ch = fmt_time(now_local()), {"new": 0, "oylik": 0, "qarz": 0, "kept": 0}
    with db.lock:
        c = db.conn
        for k, x in rows.items():
            o = old.get(k)
            if not o:
                ch["new"] += 1
                c.execute("INSERT INTO hd_staff(key, fio, lavozim, oylik, qarz, tel, xl_oylik, xl_qarz, updated, by) "
                          "VALUES(?,?,?,?,?,?,?,?,?,?)", (k, x["fio"], x["lavozim"], x["oylik"] or 0, x["qarz"] or 0, x["tel"],
                                                          x["oylik"], x["qarz"], now, by))
                continue
            new = {}
            for f in ("oylik", "qarz"):
                v, cur, prev = x[f], o[f] or 0, o["xl_" + f]
                if v is None or abs(v - cur) < 0.005:
                    new[f] = cur
                elif prev is None or abs(v - (prev or 0)) > 0.005 or abs(cur - (prev or 0)) < 0.005:
                    new[f] = v                    # Excel'da o'zgargan (yoki dashboard'da o'zgartirilmagan) — Excel'niki
                    ch[f] += 1
                else:
                    new[f] = cur                  # dashboard'da qo'lda o'zgartirilgan, Excel'da esa o'zgarmagan — qoladi
                    ch["kept"] += 1
            c.execute("UPDATE hd_staff SET fio=?, lavozim=?, oylik=?, qarz=?, tel=?, xl_oylik=?, xl_qarz=?, updated=?, by=? WHERE key=?",
                      (x["fio"], x["lavozim"] or o["lavozim"] or "", new["oylik"], new["qarz"], x["tel"] or o["tel"] or "",
                       x["oylik"] if x["oylik"] is not None else o["xl_oylik"], x["qarz"] if x["qarz"] is not None else o["xl_qarz"],
                       now, by, k))
        if days:
            c.execute("INSERT OR REPLACE INTO dq_info(k, v) VALUES('hd_days', ?)", (str(days),))
        c.commit()
    return {"ok": True, "rows": len(rows), "sheets": used, "days": days or hd_days(), "changes": ch}


def hd_days():
    try:
        return int(dq_info().get("hd_days") or HD_DAYS)
    except ValueError:
        return HD_DAYS


def hd_save(b, by):
    k = str(b.get("key") or "")
    if b.get("delete"):
        db.x("DELETE FROM hd_staff WHERE key=?", (k,))
        return 200, {"ok": True}
    fio = " ".join(str(b.get("fio") or "").split())[:120]
    if not k:
        if not _hd_tokens(fio):
            return 400, {"error": "Xodimning familiya va ismini yozing"}
        k = _nm_key(fio)
    vals = {}
    for f in ("oylik", "qarz"):
        v = _hd_num(b.get(f)) if str(b.get(f) or "").strip() else 0.0
        if v is None:
            return 400, {"error": "Summa noto'g'ri"}
        vals[f] = v
    o = db.q("SELECT * FROM hd_staff WHERE key=?", (k,))
    now = fmt_time(now_local())
    if o:
        db.x("UPDATE hd_staff SET oylik=?, qarz=?, lavozim=?, updated=?, by=? WHERE key=?",
             (vals["oylik"], vals["qarz"], str(b.get("lavozim") or o[0]["lavozim"] or "")[:80], now, by, k))
    else:
        db.x("INSERT INTO hd_staff(key, fio, lavozim, oylik, qarz, tel, updated, by) VALUES(?,?,?,?,?,?,?,?)",
             (k, fio, str(b.get("lavozim") or "")[:80], vals["oylik"], vals["qarz"], "", now, by))
    return 200, {"ok": True}


def hd_report(m):
    """Oy bo'yicha: har xodim — oylik, ishlagan kun, hisoblangan, olgan avans, qarz, berish mumkin."""
    if not re.fullmatch(r"\d{4}-\d{2}", m or ""):
        m = now_local().strftime("%Y-%m")
    y, mo = map(int, m.split("-"))
    d1, d2 = f"{m}-01", f"{m}-{calendar.monthrange(y, mo)[1]:02d}"
    days = hd_days()
    staff = db.q("SELECT * FROM hd_staff ORDER BY fio")
    att = month_summary(m)["rows"]
    exp_err = None
    if sd_cfg()["username"]:
        try:
            ex = expenses_report(d1, min(d2, now_local().strftime("%Y-%m-%d")))
            exp_rows, exp_err = ex["rows"], ex.get("error")
        except Exception as e:      # SalesDoc javob bermasa ham panel ochilsin
            exp_rows, exp_err = [], str(e)
    else:
        exp_rows = []
    exp_rows = db.q("SELECT id, date, fund, article, amount, currency, comment FROM expenses WHERE date BETWEEN ? AND ? "
                    "ORDER BY date, id", (d1, d2)) if not exp_rows else exp_rows
    staff_exp = [e for e in exp_rows if STAFF_FUND_RE.search(f"{e.get('fund') or ''} {e.get('article') or ''}")
                 and (e.get("currency") or "").lower() not in ("usd", "доллар", "$")]
    used, out = set(), []
    for st in staff:
        a = next((r for r in att if _hd_same(st["fio"], r["name"] or "")), None)
        mine = [e for e in staff_exp if _hd_same(st["fio"], f"{e.get('comment') or ''} {e.get('article') or ''}")
                or any(_hd_same(st["fio"], x) for x in re.split(r"[;,\n]", e.get("comment") or "") if x.strip())]
        used |= {e["id"] for e in mine}
        wd = a["total_days"] if a else 0
        calc = round((st["oylik"] or 0) / days * wd, 2)
        avans = round(sum(float(e["amount"] or 0) for e in mine), 2)
        qarz = round(st["qarz"] or 0, 2)
        out.append({"key": st["key"], "fio": st["fio"], "lavozim": st["lavozim"] or "", "tel": st["tel"] or "",
                    "oylik": st["oylik"] or 0, "days_worked": wd, "att_name": a["name"] if a else "", "absent": a is None,
                    "calc": calc, "avans": avans, "qarz": qarz, "berish": round(max(calc - avans - qarz, 0), 2),
                    "qarz_qoladi": round(max(qarz - max(calc - avans, 0), 0), 2),
                    "avans_list": [{"date": e["date"], "amount": e["amount"], "article": e.get("article") or "",
                                    "comment": e.get("comment") or ""} for e in mine]})
    unmatched = [{"date": e["date"], "amount": e["amount"], "article": e.get("article") or "", "comment": e.get("comment") or ""}
                 for e in staff_exp if e["id"] not in used]
    tot = {f: round(sum(r[f] for r in out), 2) for f in ("oylik", "calc", "avans", "qarz", "berish")}
    return {"month": m, "days": days, "rows": out, "total": tot, "unmatched": unmatched, "exp_error": exp_err,
            "sd": bool(sd_cfg()["username"]), "today": now_local().strftime("%Y-%m-%d")}


class SdDebtWorker(threading.Thread):
    """Har kuni 00:05 da SalesDoc qarzlari nusxasi; belgilangan vaqtda kun hisobotini Telegram'ga yuborish.
    Telegram'ni faqat ofis kompyuteri yuboradi (bulut nusxasi ham ishlasa, xabar ikki marta kelmasin)."""
    daemon = True

    def run(self):
        time.sleep(20)
        while True:
            try:
                self.tick()
            except Exception as e:
                SD_DEBT_STATE["error"] = f"{now_local().strftime('%d.%m %H:%M')} · {e}"
                print(f"[salesdoc qarzlar] {e}", flush=True)
            time.sleep(60)

    @staticmethod
    def tick():
        firm_tick()
        if not sd_cfg()["username"]:
            return
        now = now_local()
        day = now.date().isoformat()
        hit = SD_OPEN_CACHE.get("v")
        if not hit or time.time() - hit[0] > 240:     # qarzdorlik sahifasi tez ochilishi uchun ma'lumot doim tayyor tursin
            dq_bg_refresh((day, day))
        row = db.q("SELECT taken, sent FROM sd_debt_days WHERE date=?", (day,))
        if not row and (now.hour, now.minute) >= SD_DEBT_SNAP_AT and time.time() - SD_DEBT_STATE["try_at"] > 300:
            SD_DEBT_STATE["try_at"] = time.time()
            n = sd_debt_snapshot(day)
            SD_DEBT_STATE["error"] = None
            vd_sync_now()
            print(f"[salesdoc qarzlar] {day} kun boshi nusxasi: {n} ta buyurtma", flush=True)
            return
        c = tg_cfg()
        if CLOUD or not (row and c["enabled"] and c["token"] and c["chats"] and c["sd_debt"]) or row[0]["sent"]:
            return
        if now.strftime("%H:%M") < c["sd_debt_time"] or time.time() - SD_DEBT_STATE["send_try"] < 600:
            return
        SD_DEBT_STATE["send_try"] = time.time()
        st, res = sd_paid_send(day)
        if st != 200 or res.get("error"):
            raise TgError(res.get("error") or "yuborilmadi")


# ----------------------------------------------------------------- Oyliklar API (boshqa dashboarddan o'tishlarni o'qish)
# "Oyliklar" dashboardi terminal o'tishlarini o'zi qabul qiladi. Uning egasi API (manzil + kalit) bersa, bizning
# server o'tishlarni o'sha yerdan o'qib turadi — terminal sozlamasiga ham, ofis kompyuteriga ham bog'liq bo'lmaydi.
# API formati oldindan noma'lum, shuning uchun javobdagi ro'yxat va maydonlar (ID, ism, vaqt, kirdi/ketdi, rasm)
# nomlariga qarab avtomatik aniqlanadi. Biz faqat O'QIYMIZ (GET) — oyliklarda hech narsa o'zgarmaydi.
class OyError(Exception):
    pass


OY_STATE = {"last_ok": None, "last_error": None, "last_added": 0, "last_rows": 0, "fields": None}
OY_LOCK = threading.Lock()
OY_AUTH = ("bearer", "token", "header", "query", "none")
OY_F = {   # maydon nomi (kichik harf, _ - . siz) -> qaysi ma'lumot
    "emp": ("terminalempno", "terminalemployeeno", "employeenostring", "employeeno", "employeeid", "employeecode", "empno", "empid", "emp", "employee",
            "workerid", "staffid", "personid", "personno", "userid", "cardno", "tabelno", "tabel", "code", "xodimid"),
    "name": ("terminalusername", "name", "fullname", "fio", "employeename", "personname", "workername", "staffname", "username",
             "employeefullname", "xodim", "ism"),
    "time": ("datetime", "time", "eventtime", "eventdatetime", "timestamp", "ts", "createdat", "created", "checktime",
             "punchtime", "passtime", "vaqt", "at", "date"),
    "date": ("date", "eventdate", "day", "sana"),
    "status": ("attendancestatus", "direction", "inout", "type", "status", "kind", "eventtype", "action", "mode"),
    "serial": ("serialno", "serial", "serialnumber"),
    "rid": ("id", "eventid", "uuid", "pk", "_id"),
    "photo": ("pictureurl", "picurl", "picture", "photourl", "photo", "imageurl", "image", "img", "snapshot",
              "snapshoturl", "faceurl", "rasm"),
    "verify": ("currentverifymode", "verifymode", "verify", "method"),
    "term": ("terminalname", "terminal", "devicename", "device"),
}


def oy_cfg():
    c = {"url": "", "key": "", "auth": "bearer", "header": "X-API-Key", "param": "token", "terminal_id": None,
         "notify": False, "interval": 60, "connected_at": None}
    c.update(CFG.get("oyliklar") or {})
    return c


def oy_public():
    c = oy_cfg()
    k = c["key"]
    t = db.q("SELECT name FROM terminals WHERE id=?", (c["terminal_id"],)) if c["terminal_id"] else []
    return {"connected": bool(c["url"] and c["terminal_id"]), "url": c["url"], "auth": c["auth"],
            "header": c["header"], "param": c["param"], "terminal_id": c["terminal_id"],
            "terminal": t[0]["name"] if t else "", "notify": c["notify"], "interval": c["interval"],
            "has_key": bool(k), "key_hint": ("…" + k[-4:]) if len(k) >= 8 else ("••••" if k else ""),
            "connected_at": c["connected_at"], **OY_STATE}


def _oy_norm(k):
    return re.sub(r"[^a-z0-9]", "", str(k).lower())


def _oy_flat(d, pre="", out=None, depth=0):
    out = {} if out is None else out
    for k, v in d.items():
        nk = pre + _oy_norm(k)
        if isinstance(v, dict) and depth < 2:
            _oy_flat(v, nk, out, depth + 1)
            if pre == "":   # ichki obyekt: {"employee": {"id": 5, "name": ".."}} -> employeeid, employeename
                for kk, vv in v.items():
                    if not isinstance(vv, (dict, list)):
                        out.setdefault(_oy_norm(k) + _oy_norm(kk), vv)
        elif not isinstance(v, list):
            out.setdefault(nk, v)
    return out


def _oy_list(j, depth=0):
    """Javob ichidagi eng uzun obyektlar ro'yxati (data / items / events / AcsEvent.InfoList ...)."""
    if isinstance(j, list):
        return j if any(isinstance(x, dict) for x in j) else []
    best = []
    if isinstance(j, dict) and depth < 4:
        for v in j.values():
            r = _oy_list(v, depth + 1)
            if len(r) > len(best):
                best = r
    return best


def _oy_pick(rows):
    """Qaysi kalit nima ekanini birinchi 50 ta yozuvga qarab tanlaydi."""
    keys = {}
    for r in rows[:50]:
        for k, v in r.items():
            if v not in (None, "") and not isinstance(v, (dict, list)):
                keys[k] = keys.get(k, 0) + 1
    m = {}
    for f, names in OY_F.items():
        for n in names:
            hit = [k for k in keys if k == n] or [k for k in keys if k.endswith(n) and f in ("emp", "name", "photo")
                                                     and len(n) > 3]
            if hit and hit[0] not in m.values():
                m[f] = hit[0]
                break
    if m.get("time") and m.get("date") == m["time"]:
        m.pop("date")
    return m


def _oy_time(v, day=None):
    if v in (None, ""):
        return None
    sv = str(v).strip()
    if isinstance(v, (int, float)) or re.fullmatch(r"\d{9,13}(\.\d+)?", sv):
        x = float(v)
        x = x / 1000 if x > 1e11 else x
        return fmt_time(datetime.fromtimestamp(x).astimezone())
    if day and re.fullmatch(r"\d{1,2}:\d{2}(:\d{2})?", sv):
        sv = f"{day} {sv}"
    m = re.fullmatch(r"(\d{2})[./](\d{2})[./](\d{4})[ T]*(.*)", sv)
    if m:
        sv = f"{m[3]}-{m[2]}-{m[1]} {m[4]}".strip()
    sv = re.sub(r"Z$", "+00:00", sv)
    try:
        dt = datetime.fromisoformat(sv)
    except ValueError:
        return None
    if len(sv) <= 10:   # faqat sana — o'tish vaqti emas
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=now_local().tzinfo)
    return fmt_time(dt.astimezone(now_local().tzinfo))


def _oy_status(v):
    x = _oy_norm(v)
    if not x:
        return ""
    for st in IN_ST + OUT_ST:
        if x == st.lower():
            return st
    if x in ("in", "enter", "entry", "entrance", "kirdi", "kirish", "keldi", "kelish", "come", "arrive", "arrival",
             "start", "checkedin", "1"):
        return "checkIn"
    if x in ("out", "exit", "leave", "ketdi", "ketish", "chiqdi", "chiqish", "left", "departure", "end",
             "checkedout", "2"):
        return "checkOut"
    if re.search(r"(^|check|clock|punch)in$", x) or "kir" in x or "kel" in x:
        return "checkIn"
    if re.search(r"(^|check|clock|punch)out$", x) or "ket" in x or "chiq" in x:
        return "checkOut"
    return ""


def oy_parse(raw):
    """JSON javob -> (o'tishlar, maydonlar xaritasi)."""
    try:
        j = json.loads(raw.decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError):
        raise OyError("API JSON qaytarmadi. Javob boshi: " + raw[:200].decode("utf-8", "replace"))
    rows = [_oy_flat(r) for r in _oy_list(j) if isinstance(r, dict)]
    if not rows:
        if isinstance(j, dict) and any(_oy_norm(k) in ("error", "detail", "message") for k in j):
            raise OyError("API xato qaytardi: " + json.dumps(j, ensure_ascii=False)[:300])
        return [], {}
    m = _oy_pick(rows)
    if "emp" not in m or "time" not in m:
        raise OyError("Javobda o'tishlar ro'yxati topildi, lekin xodim ID si va vaqt maydonlari aniqlanmadi. "
                      "Maydonlar: " + ", ".join(sorted(rows[0])[:30]))
    keys = set().union(*rows[:50])
    names = [n for n in OY_F["name"] if n in keys]      # ism bo'sh bo'lsa keyingi mos maydon
    terms = [n for n in OY_F["term"] if n in keys]      # "terminal" (qisqa nom) va "terminalName"
    out = []
    for r in rows:
        emp = str(r.get(m["emp"]) or "").strip()
        if emp.endswith(".0"):
            emp = emp[:-2]
        t = _oy_time(r.get(m["time"]), r.get(m["date"]) if m.get("date") else None)
        if not emp or not t or len(emp) > 32:
            continue
        try:
            serial = int(r[m["serial"]]) if m.get("serial") else None
        except (TypeError, ValueError):
            serial = None
        rid = r.get(m["rid"]) if m.get("rid") else None
        name = next((str(r[n]).strip() for n in names if r.get(n) not in (None, "")), "")
        out.append({"emp": emp, "name": name[:64], "time": t, "serial": serial,
                    "terms": [str(r[n]) for n in terms if r.get(n) not in (None, "")],
                    "rid": "" if rid is None else str(rid)[:64],
                    "status": _oy_status(r.get(m["status"])) if m.get("status") else "",
                    "verify": str(r.get(m.get("verify"), "") or "")[:32],
                    "photo": str(r.get(m.get("photo"), "") or "") if m.get("photo") else ""})
    return out, m


def _oy_url(c, d1, d2):
    u = c["url"].strip()
    if re.search(r"/ext/v1/?$", u):   # oyliklar API'sining asosiy manzili berilsa — xom o'tishlar
        u = u.rstrip("/") + "/davomat/events"
    rep = {"{from}": d1, "{to}": d2, "{date}": d2, "{since}": d1}
    if any(k in u for k in rep):
        for k, v in rep.items():
            u = u.replace(k, v)
    else:
        u += ("&" if "?" in u else "?") + urlencode({"from": d1, "to": d2})
    if c["auth"] == "query" and c["key"]:
        u += ("&" if "?" in u else "?") + urlencode({c["param"] or "token": c["key"]})
    return u


def _oy_headers(c):
    h = {"User-Agent": "davomat-dashboard/1.0", "Accept": "application/json"}
    k = c["key"]
    if k and c["auth"] == "bearer":
        h["Authorization"] = "Bearer " + k
    elif k and c["auth"] == "token":
        h["Authorization"] = "Token " + k
    elif k and c["auth"] == "header":
        h[c["header"] or "X-API-Key"] = k
    return h


def _oy_get(c, url, limit=30 << 20, timeout=40):
    req = urllib.request.Request(url, headers=_oy_headers(c))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.headers.get("Content-Type", ""), r.read(limit + 1)[:limit]
    except urllib.error.HTTPError as e:
        body = e.read(400).decode("utf-8", "replace")
        if e.code in (401, 403):
            raise OyError(f"Oyliklar kalitni qabul qilmadi ({e.code}). Kalit va kirish usulini tekshiring. {body[:150]}")
        if e.code == 429:
            raise OyError("Oyliklar so'rovlar sonini cheklab qo'ydi (429). Bir daqiqadan keyin qayta urinib ko'ring.")
        if e.code == 404:
            raise OyError("API manzili topilmadi (404). Oyliklar egasi bergan manzilni to'liq yozing.")
        raise OyError(f"Oyliklar xato qaytardi ({e.code}): {body[:200]}")
    except (urllib.error.URLError, OSError) as e:
        raise OyError(f"Oyliklar serveriga ulanib bo'lmadi: {getattr(e, 'reason', e)}")


def oy_fetch(c, d1, d2):
    st, ct, raw = _oy_get(c, _oy_url(c, d1, d2))
    return oy_parse(raw)


def _oy_photo(c, ref):
    if not ref:
        return None
    if ref.startswith("data:image") and "," in ref:
        try:
            return base64.b64decode(ref.split(",", 1)[1])
        except ValueError:
            return None
    if not ref.startswith(("http://", "https://", "/")):
        return None
    if ref.startswith("/"):
        u = urlsplit(c["url"])
        ref = f"{u.scheme}://{u.netloc}{ref}"
    try:
        st, ct, data = _oy_get(c, ref, limit=3 << 20, timeout=20)
    except OyError:
        return None
    return data if data[:2] == b"\xff\xd8" else None


def _oy_tmap():
    return {_oy_norm(t["name"]): t["id"] for t in db.q("SELECT id, name FROM terminals")}


def _oy_tid(c, e, tmap):
    return next((tmap[_oy_norm(x)] for x in e.get("terms") or [] if _oy_norm(x) in tmap), c["terminal_id"])


def oy_store(c, evs):
    """Yangi o'tishlarni bazaga yozadi. Ofis kompyuteridan kelgan (yoki terminaldan o'qilgan) xuddi shu o'tish
    ikkinchi marta yozilmaydi: shu terminal, shu ID, ±3 soniya ichida o'tish bo'lsa — o'tkazib yuboriladi."""
    new, photos, tmap = [], 0, _oy_tmap()
    for e in sorted(evs, key=lambda e: e["time"]):
        tid = _oy_tid(c, e, tmap)
        t0 = parse_time(e["time"])
        lo, hi = fmt_time(t0 - timedelta(seconds=3))[:19], fmt_time(t0 + timedelta(seconds=3))[:19]
        if db.q("SELECT 1 FROM events WHERE terminal_id=? AND emp=? AND added_by IS NULL "
                "AND substr(time,1,19) BETWEEN ? AND ? LIMIT 1",
                (tid, e["emp"], lo, hi)):
            continue
        serial = e["serial"]
        if serial is None:
            serial = int(hashlib.md5(f"oy|{e['rid']}|{e['time']}|{e['emp']}".encode()).hexdigest()[:12], 16)
        eid = add_event(tid, {"employeeNoString": e["emp"], "name": e["name"], "time": e["time"], "serialNo": serial,
                              "attendanceStatus": e["status"], "currentVerifyMode": e["verify"]})
        if not eid:
            continue
        new.append(eid)
        if e["photo"] and photos < 30:
            photos += 1
            img = _oy_photo(c, e["photo"])
            if img:
                with open(os.path.join(PHOTOS, f"{tid}_{serial}.jpg"), "wb") as f:
                    f.write(img)
    return new


def oy_sync(days=1, notify=True):
    c = oy_cfg()
    if not (c["url"] and c["terminal_id"]):
        return 0
    with OY_LOCK:
        d2 = now_local().date()
        d1 = d2 - timedelta(days=max(0, days - 1))
        try:
            evs, m = oy_fetch(c, d1.isoformat(), d2.isoformat())
        except OyError as e:
            OY_STATE["last_error"] = f"{now_local().strftime('%d.%m %H:%M')} · {e}"
            raise
        new = oy_store(c, evs)
        OY_STATE.update(last_ok=fmt_time(now_local()), last_error=None, last_added=len(new), last_rows=len(evs),
                        fields=m)
        if new:
            print(f"[oyliklar] {len(new)} ta yangi o'tish olindi", flush=True)
            if notify and c["notify"]:
                tg_notify(new)
        return len(new)


class OyWorker(threading.Thread):
    daemon = True

    def run(self):
        last = 0
        while True:
            time.sleep(5)
            c = oy_cfg()
            if DEMO or not (c["url"] and c["terminal_id"]):
                continue
            if time.time() - last < max(20, int(c["interval"] or 60)):
                continue
            last = time.time()
            try:
                oy_sync(days=1)
            except Exception as e:
                print(f"[oyliklar] {e}", flush=True)


def _oy_input(b):
    c = oy_cfg()
    url = str(b.get("url") or "").strip()
    if not re.fullmatch(r"https?://[^\s/?#]+[^\s]*", url) or len(url) > 500:
        raise OyError("API manzilini to'liq yozing, masalan https://oyliklar-production.up.railway.app/api/events")
    auth = str(b.get("auth") or "bearer")
    if auth not in OY_AUTH:
        raise OyError("Kirish usulini tanlang")
    key = str(b.get("key") or "").strip()
    if not key and auth != "none":
        key = c["key"]
        if not key:
            raise OyError("Oyliklar bergan API kalitini (token) kiriting")
    if len(key) > 1000 or re.search(r"[\r\n]", key):
        raise OyError("Kalit noto'g'ri ko'rinishda")
    header = str(b.get("header") or "X-API-Key").strip()
    param = str(b.get("param") or "token").strip()
    if not re.fullmatch(r"[A-Za-z0-9-]{1,64}", header) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", param):
        raise OyError("Sarlavha yoki parametr nomi noto'g'ri")
    try:
        tid = int(b.get("terminal_id") or 0)
    except (TypeError, ValueError):
        tid = 0
    if not db.q("SELECT 1 FROM terminals WHERE id=?", (tid,)):
        raise OyError("O'tishlar qaysi terminalniki ekanini tanlang")
    try:
        interval = min(3600, max(20, int(b.get("interval") or 60)))
    except (TypeError, ValueError):
        interval = 60
    return {**c, "url": url, "auth": auth, "key": "" if auth == "none" else key, "header": header, "param": param,
            "terminal_id": tid, "notify": bool(b.get("notify")), "interval": interval}


def oy_test(b):
    """Saqlamasdan sinash: oxirgi 7 kunni o'qib, nechta o'tish va qaysi maydonlar topilganini ko'rsatadi."""
    c = _oy_input(b)
    d2 = now_local().date()
    evs, m = oy_fetch(c, (d2 - timedelta(days=6)).isoformat(), d2.isoformat())
    evs.sort(key=lambda e: e["time"], reverse=True)
    tmap, tn = _oy_tmap(), {t["id"]: t["name"] for t in db.q("SELECT id, name FROM terminals")}
    terms = {}
    for e in evs:
        k = (e["terms"][-1] if e["terms"] else "—")
        terms[k] = tn.get(_oy_tid(c, e, tmap), "?")
    return 200, {"ok": True, "rows": len(evs), "fields": m, "terminals": terms,
                 "sample": [{k: e[k] for k in ("emp", "name", "time", "status")} | {"photo": bool(e["photo"]),
                            "term": tn.get(_oy_tid(c, e, tmap), "")}
                            for e in evs[:8]]}


def oy_save(b):
    if b.get("disconnect"):
        CFG["oyliklar"] = {}
        save_config(CFG)
        OY_STATE.update(last_ok=None, last_error=None, last_added=0, last_rows=0, fields=None)
        return 200, {"ok": True, **oy_public()}
    c = _oy_input(b)
    d2 = now_local().date()
    oy_fetch(c, (d2 - timedelta(days=1)).isoformat(), d2.isoformat())   # ishlashini tekshiramiz
    c["connected_at"] = fmt_time(now_local())
    CFG["oyliklar"] = c
    save_config(CFG)
    try:
        oy_sync(days=min(62, max(1, int(b.get("backfill") or 1))), notify=False)   # tarix — Telegram'siz
    except OyError:
        pass
    return 200, {"ok": True, **oy_public()}


# ----------------------------------------------------------------- dashboard foydalanuvchilari
SESSION_DAYS = 30
FAILS = {}
USERNAME_RE = re.compile(r"^[\w.@-]{3,32}$")
HOST_RE = re.compile(r"^[A-Za-z0-9.\-]{1,253}$")


def hash_pw(pw, salt=None):
    salt = salt or secrets.token_hex(16)
    return salt, hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), bytes.fromhex(salt), 200_000).hex()


def check_pw(username, pw):
    r = db.q("SELECT salt, hash FROM accounts WHERE username=?", (username,))
    if not r:
        hash_pw(pw)
        return False
    return secrets.compare_digest(hash_pw(pw, r[0]["salt"])[1], r[0]["hash"])


def add_account(username, pw):
    salt, h = hash_pw(pw)
    first = not db.q("SELECT 1 FROM accounts WHERE admin=1")     # birinchi akkaunt — admin
    db.x("INSERT INTO accounts(username, salt, hash, created, admin) VALUES(?,?,?,?,?)",
         (username, salt, h, fmt_time(now_local()), 1 if first else 0))


def is_admin(username):
    r = db.q("SELECT admin FROM accounts WHERE username=?", (username,)) if username else []
    return bool(r and r[0]["admin"])


# ----------------------------------------------------------------- Agentlar qarzdorligi (alohida ilova)
# U alohida sayt (o'z bazasi, loginlari, boti bilan). Dashboard uni o'zgartirmaydi va ma'lumotini olmaydi —
# faqat admin uchun /qz/ manzilida o'sha saytni o'zini ko'rsatadi (so'rovlarni unga uzatadi).
QZ_RE = re.compile(rb"""(["'`])/(api/|icons/|app/|manifest\.webmanifest)""")
QZ_MAX_BODY = 32 * 1024 * 1024


def qz_url():
    return str((CFG.get("qarzdorli") or {}).get("url") or "").strip().rstrip("/")


def qz_save(b):
    url = str(b.get("url") or "").strip().rstrip("/")
    if url:
        if not re.match(r"^https?://", url, re.I):
            url = "https://" + url
        u = urlsplit(url)
        if u.scheme.lower() not in ("http", "https") or not u.hostname or not HOST_RE.match(u.hostname) \
                or u.query or u.fragment or u.username:
            return 400, {"error": "Manzil noto'g'ri. Masalan: https://qarzdorlik.up.railway.app"}
        try:
            c = (http.client.HTTPSConnection if u.scheme.lower() == "https" else http.client.HTTPConnection)(
                u.hostname, u.port, timeout=20)
            c.request("GET", (u.path or "") + "/api/state", headers={"Host": u.netloc, "User-Agent": "davomat-dashboard"})
            r = c.getresponse()
            raw = r.read()
            c.close()
        except Exception as e:
            return 502, {"error": f"Saytga ulanib bo'lmadi: {e}"}
        try:
            ok = r.status == 200 and {"setup_needed", "storage_warning"} <= set(json.loads(raw))
        except Exception:
            ok = False
        if not ok:     # o'sha saytning /api/state'i kirmasdan ham shu maydonlarni qaytaradi
            return 400, {"error": f"Bu manzil «Agentlar qarzdorligi» saytiga o'xshamaydi (javob: HTTP {r.status})"}
    CFG["qarzdorli"] = {"url": url}
    save_config(CFG)
    return 200, {"ok": True, "url": url}


def validate_new(username, pw):
    if not USERNAME_RE.match(username):
        return "Login 3–32 belgi bo'lsin: harf, raqam, _ . @ - (bo'sh joysiz)"
    if len(pw) < 6:
        return "Parol kamida 6 belgi bo'lsin"
    return None


def session_cookie(tok, max_age):
    sec = "; Secure" if CLOUD else ""   # bulutda faqat HTTPS orqali
    return {"Set-Cookie": f"dsid={tok}; HttpOnly; SameSite=Strict; Path=/; Max-Age={max_age}{sec}"}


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


# ----------------------------------------------------------------- zaxira (boshqa kompyuter/serverga ko'chirish)
BACKUP_RE = re.compile(r"^(attendance\.db|config\.json|photos/[\w.-]+\.jpg|faces/[\w.-]+\.(jpg|none))$")


def make_backup():
    """Baza (izchil nusxa), config.json, rasmlar va yuzlar — bitta zip."""
    import zipfile
    buf = io.BytesIO()
    fd, tmp = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        dst = sqlite3.connect(tmp)
        with db.lock:
            db.conn.backup(dst)
        dst.close()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(tmp, "attendance.db")
            if os.path.exists(CONFIG_PATH):
                z.write(CONFIG_PATH, "config.json")
            for sub, folder in (("photos", PHOTOS), ("faces", FACES)):
                for f in sorted(os.listdir(folder)):
                    name = f"{sub}/{f}"
                    if BACKUP_RE.match(name):
                        z.write(os.path.join(folder, f), name, compress_type=zipfile.ZIP_STORED)
    finally:
        os.remove(tmp)
    return buf.getvalue()


def restore_backup(raw):
    """Zaxiradan tiklash: hozirgi baza, sozlamalar va rasmlar ALMASHTIRILADI."""
    import zipfile
    global db, CFG
    if DEMO:
        raise ValueError("Demo rejimida tiklab bo'lmaydi")
    try:
        z = zipfile.ZipFile(io.BytesIO(raw))
        names = [i.filename for i in z.infolist() if not i.is_dir()]
    except zipfile.BadZipFile:
        raise ValueError("Bu zaxira (zip) fayli emas")
    if "attendance.db" not in names:
        raise ValueError("Zaxirada attendance.db yo'q")
    bad = [n for n in names if not BACKUP_RE.match(n)]
    if bad:
        raise ValueError(f"Zaxirada notanish fayl bor: {bad[0]}")
    if sum(i.file_size for i in z.infolist()) > 2 * 1024 ** 3:
        raise ValueError("Zaxira juda katta")
    fd, tmp = tempfile.mkstemp(suffix=".db", dir=DATA)
    os.close(fd)
    with open(tmp, "wb") as f:
        f.write(z.read("attendance.db"))
    try:
        c = sqlite3.connect(tmp)
        ok = c.execute("PRAGMA integrity_check").fetchone()[0] == "ok" and \
            c.execute("SELECT 1 FROM sqlite_master WHERE name='terminals'").fetchone()
        accounts = c.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] if ok else 0
        c.close()
    except sqlite3.DatabaseError:
        ok = False
    if not ok or not accounts:
        os.remove(tmp)
        raise ValueError("Zaxiradagi baza buzilgan yoki unda foydalanuvchi yo'q")
    with TERM_LOCK:
        for tid in list(POLLERS):
            stop_poller(tid)
        with db.lock:
            db.conn.close()
            os.replace(tmp, os.path.join(DATA, "attendance.db"))
        for sub, folder in (("photos", PHOTOS), ("faces", FACES)):
            for f in os.listdir(folder):
                os.remove(os.path.join(folder, f))
            for n in names:
                if n.startswith(sub + "/"):
                    with open(os.path.join(folder, n.split("/", 1)[1]), "wb") as f:
                        f.write(z.read(n))
        if "config.json" in names:
            cfg = dict(DEFAULTS)
            cfg.update(json.loads(z.read("config.json").decode("utf-8-sig")))
            save_config(cfg)
        CFG = load_config()
        db = DB(os.path.join(DATA, "attendance.db"))
        BILLZ_AUTH.update(token=None, at=0, secret=None)
        BILLZ_CACHE.clear()
        SD_SESS.update(cookies={}, user=None, host=None)
        SD_CACHE.clear()
        for t in terminals(with_password=True):
            start_poller(t)
    print(f"Zaxiradan tiklandi: {len(names)} ta fayl", flush=True)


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
    return {"pending": pend, "notices": nots,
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
            db.x("INSERT OR REPLACE INTO links(terminal_id, emp, staff_id) VALUES(?,?,?)", (t, e, sid))
    return 200, {"ok": True, "id": sid}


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
        db.x("INSERT OR REPLACE INTO links(terminal_id, emp, staff_id) VALUES(?,?,?)", (t, e, int(sid)))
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
        db.x("INSERT OR REPLACE INTO links(terminal_id, emp, staff_id) VALUES(?,?,?)", (t, e, sid))
    return 200, {"ok": True, "linked": n_link, "created": n_new}


# ----------------------------------------------------------------- http
class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def token(self):
        c = SimpleCookie()
        try:
            c.load(self.headers.get("Cookie") or "")
        except Exception:
            return None
        return c["dsid"].value if "dsid" in c else None

    def qz_proxy(self, method, path, query):
        user = self.session_user()
        if not is_admin(user):
            if method == "GET" and (self.headers.get("Accept") or "").startswith("text/html"):
                return self.send(302, b"", "text/plain", {"Location": "/"})
            return self.send(403 if user else 401, {"error": "Bu sahifa faqat admin uchun" if user else "Avval tizimga kiring"})
        base = qz_url()
        if not base:
            return self.send(404, {"error": "«Agentlar qarzdorligi» sayti manzili kiritilmagan"})
        if path == "/qz":
            return self.send(302, b"", "text/plain", {"Location": "/qz/"})
        u = urlsplit(base)
        target = (u.path or "") + (path[3:] or "/") + ("?" + query if query else "")
        n = int(self.headers.get("Content-Length") or 0)
        if n < 0 or n > QZ_MAX_BODY:
            return self.send(413, {"error": "Fayl juda katta"})
        body = self.rfile.read(n) if n else None
        hdr = {"Host": u.netloc, "Accept-Encoding": "identity", "User-Agent": "davomat-dashboard",
               "Accept": self.headers.get("Accept") or "*/*"}
        if self.headers.get("Content-Type"):
            hdr["Content-Type"] = self.headers.get("Content-Type")
        # faqat o'sha saytning cookie'si (aq_...) uzatiladi — dashboard sessiyasi tashqariga chiqmaydi
        ck = [x.strip() for x in (self.headers.get("Cookie") or "").split(";") if x.strip().startswith("aq_")]
        if ck:
            hdr["Cookie"] = "; ".join(ck)
        try:
            c = (http.client.HTTPSConnection if u.scheme.lower() == "https" else http.client.HTTPConnection)(
                u.hostname, u.port, timeout=180)
            c.request(method, target, body=body, headers=hdr)
            r = c.getresponse()
            data = r.read()
            c.close()
        except Exception as e:
            return self.send(502, {"error": f"«Agentlar qarzdorligi» saytiga ulanib bo'lmadi: {e}"})
        ctype = r.getheader("Content-Type") or "application/octet-stream"
        if ctype.startswith("text/html"):
            data = QZ_RE.sub(rb"\1/qz/\2", data)
        self.send_response(r.status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        for k in ("Content-Disposition", "Cache-Control"):
            if r.getheader(k):
                self.send_header(k, r.getheader(k))
        loc = r.getheader("Location")
        if loc:
            if loc.startswith(base):
                loc = loc[len(base):] or "/"
            self.send_header("Location", "/qz" + loc if loc.startswith("/") else loc)
        for sc in r.msg.get_all("Set-Cookie") or []:
            sc = re.sub(r"(?i)\bpath=/(?=;|$)", "Path=/qz/", sc)
            if not CLOUD:
                sc = re.sub(r"(?i);\s*secure\b", "", sc)    # ofisda http://localhost — Secure cookie saqlanmasdi
            self.send_header("Set-Cookie", sc)
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        self.send_header("Content-Security-Policy", "frame-ancestors 'self'")
        self.end_headers()
        self.wfile.write(data)

    def session_user(self):
        tok = self.token()
        if not tok:
            return None
        r = db.q("SELECT s.username FROM sessions s JOIN accounts a ON a.username = s.username "
                 "WHERE s.token=? AND s.expires>?", (tok, time.time()))
        return r[0]["username"] if r else None

    def do_GET(self):
        u = urlsplit(self.path)
        p = u.path
        qs = {k: v[0] for k, v in parse_qs(u.query).items()}
        tid = int(qs["terminal"]) if qs.get("terminal", "").isdigit() else None
        try:
            if p in ("/", "/index.html"):
                with open(os.path.join(WEB, "index.html"), "rb") as f:
                    return self.send(200, f.read(), "text/html; charset=utf-8", {"Cache-Control": "no-cache"})
            if p == "/qz" or p.startswith("/qz/"):
                return self.qz_proxy("GET", p, u.query)
            user = self.session_user()
            if p == "/api/auth/status":
                has = bool(db.q("SELECT 1 FROM accounts LIMIT 1"))
                return self.send(200, {"authed": bool(user), "user": user, "admin": is_admin(user), "setup_needed": not has})
            if not user:
                return self.send(401, {"error": "Avval tizimga kiring"})
            today = now_local().strftime("%Y-%m-%d")
            if p == "/api/state":
                return self.send(200, {"demo": DEMO, "today": today, "now": fmt_time(now_local()),
                                       "work_start": CFG.get("work_start"),
                                       "repeat_gap_seconds": CFG.get("repeat_gap_seconds"),
                                       "max_shift_hours": CFG.get("max_shift_hours", 20),
                                       "terminals": [{k: t[k] for k in ("id", "name", "host", "connected", "error",
                                                                         "need_login", "last_poll", "model",
                                                                         "events_total", "last_event", "active", "push",
                                                                         "office")}
                                                     for t in terminals_info()],
                                       "unlinked": unlinked_count(make_ctx()), **notices_brief()})
            if p == "/api/notices":
                return self.send(200, notices_info())
            m = re.fullmatch(r"/jobphoto/(\d+)", p)
            if m:
                r = job_photo(int(m.group(1)))
                return self.send(200, r, "image/jpeg", {"Cache-Control": "private, max-age=86400"}) if r else self.send(404, b"", "text/plain")
            if p == "/api/terminals":
                return self.send(200, {"terminals": [{k: v for k, v in t.items()} for t in terminals_info()]})
            if p == "/api/staff":
                return self.send(200, staff_info())
            if p == "/api/telegram":
                return self.send(200, tg_public())
            if p == "/api/billz":
                return self.send(200, billz_public())
            if p in ("/api/sales", "/api/sales/stock", "/api/sales/debts", "/api/sales/expenses", "/api/sales/compare", "/api/sales/plan",
                     "/api/sales/stockplus", "/api/sales/products"):
                if not billz_cfg()["secret"]:
                    return self.send(200, {"connected": False})
                try:
                    if p == "/api/sales/plan":
                        mo = qs.get("month") or today[:7]
                        if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", mo):
                            return self.send(400, {"error": "Oy noto'g'ri"})
                        return self.send(200, sales_plan(mo, (qs.get("shop") or "").strip()[:100] or None))
                    if p == "/api/sales/stockplus":
                        return self.send(200, stock_plus())
                    if p == "/api/sales/products":
                        d1 = qs.get("from") or today
                        d2 = min(qs.get("to") or d1, today)
                        if not (re.fullmatch(r"\d{4}-\d{2}-\d{2}", d1) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", d2)) or d2 < d1:
                            return self.send(400, {"error": "Sana noto'g'ri"})
                        if (datetime.strptime(d2, "%Y-%m-%d") - datetime.strptime(d1, "%Y-%m-%d")).days >= EXPORT_MAX_DAYS:
                            return self.send(400, {"error": f"Davr juda uzun (ko'pi bilan {EXPORT_MAX_DAYS} kun)"})
                        return self.send(200, product_analytics(d1, d2, (qs.get("shop") or "").strip()[:100] or None))
                    if p == "/api/sales/compare":
                        d1 = qs.get("from") or today
                        d2 = qs.get("to") or d1
                        if not (re.fullmatch(r"\d{4}-\d{2}-\d{2}", d1) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", d2)) or d2 < d1:
                            return self.send(400, {"error": "Sana noto'g'ri"})
                        return self.send(200, sales_compare(d1, d2, (qs.get("shop") or "").strip()[:100] or None))
                    if p == "/api/sales/expenses":
                        d1 = qs.get("from") or today
                        d2 = qs.get("to") or d1
                        if not (re.fullmatch(r"\d{4}-\d{2}-\d{2}", d1) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", d2)) or d2 < d1:
                            return self.send(400, {"error": "Sana noto'g'ri"})
                        if (datetime.strptime(d2, "%Y-%m-%d") - datetime.strptime(d1, "%Y-%m-%d")).days > 400:
                            return self.send(400, {"error": "Davr juda uzun (ko'pi bilan 1 yil)"})
                        return self.send(200, billz_expenses(d1, d2, fresh=qs.get("fresh") == "1"))
                    if p == "/api/sales":
                        d1 = qs.get("from") or today
                        d2 = qs.get("to") or d1
                        if not (re.fullmatch(r"\d{4}-\d{2}-\d{2}", d1) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", d2)) or d2 < d1:
                            return self.send(400, {"error": "Sana noto'g'ri"})
                        return self.send(200, sales_report(d1, d2, (qs.get("shop") or "").strip()[:100] or None))
                    return self.send(200, stock_report() if p.endswith("stock") else debts_report())
                except BillzError as e:
                    return self.send(200, {"connected": True, "error": str(e)})
            if p == "/api/sales/staff-debts.xlsx":
                if not billz_cfg()["secret"]:
                    return self.send(400, {"error": "BILLZ ulanmagan"})
                try:
                    d1, d2 = qs.get("from") or today, min(qs.get("to") or qs.get("from") or today, today)
                    if not (re.fullmatch(r"\d{4}-\d{2}-\d{2}", d1) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", d2)) or d2 < d1:
                        return self.send(400, {"error": "Sana noto'g'ri"})
                    data, err = staff_debt_export(d1, d2)
                except BillzError as e:
                    return self.send(502, {"error": str(e)})
                if err:
                    return self.send(400, {"error": err})
                return self.send(200, data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                 {"Content-Disposition": f'attachment; filename="xodimlar_olgan_pul_{d1}_{d2}.xlsx"',
                                  "Cache-Control": "no-store"})
            if p == "/api/sales/debts.xlsx":
                if not billz_cfg()["secret"]:
                    return self.send(400, {"error": "BILLZ ulanmagan"})
                try:
                    data = debts_export()
                except BillzError as e:
                    return self.send(502, {"error": str(e)})
                return self.send(200, data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                 {"Content-Disposition": f'attachment; filename="qarzdorliklar_{today}.xlsx"',
                                  "Cache-Control": "no-store"})
            if p == "/api/sales/export.xlsx":
                if not billz_cfg()["secret"]:
                    return self.send(400, {"error": "BILLZ ulanmagan"})
                d1 = qs.get("from") or today
                d2 = min(qs.get("to") or d1, today)
                if not (re.fullmatch(r"\d{4}-\d{2}-\d{2}", d1) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", d2)) or d2 < d1:
                    return self.send(400, {"error": "Sana noto'g'ri"})
                if (datetime.strptime(d2, "%Y-%m-%d") - datetime.strptime(d1, "%Y-%m-%d")).days >= EXPORT_MAX_DAYS:
                    return self.send(400, {"error": f"Davr juda uzun (ko'pi bilan {EXPORT_MAX_DAYS} kun)"})
                try:
                    data = sales_export(d1, d2, (qs.get("shop") or "").strip()[:100] or None)
                except BillzError as e:
                    return self.send(502, {"error": str(e)})
                return self.send(200, data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                 {"Content-Disposition": f'attachment; filename="savdo_{d1}_{d2}.xlsx"',
                                  "Cache-Control": "no-store"})
            if p == "/api/term/overview":
                try:
                    days = min(90, max(1, int(qs.get("days") or 30)))
                except ValueError:
                    days = 30
                return self.send(*term_overview(tid or 0, days))
            m = re.fullmatch(r"/logphoto/(\d+)", p)
            if m:
                r = get_log_photo(int(m.group(1)))
                return self.send(200, r, "image/jpeg", {"Cache-Control": "private, max-age=86400"}) if r else self.send(404, b"", "text/plain")
            if p == "/api/salesdoc":
                return self.send(200, sd_public())
            if p == "/api/hd":
                if not is_admin(user):
                    return self.send(403, {"error": "Hodimlar oyligini faqat admin ko'radi"})
                return self.send(200, hd_report(qs.get("m") or ""))
            if p == "/api/firms":
                return self.send(200, {f: firm_public(f) for f in FIRMS})
            if p == "/api/sdpaid":
                return self.send(200, sd_paid_info())
            if p == "/api/dq":
                adm = is_admin(user)
                try:
                    dd = int(qs.get("days") or 1)
                except ValueError:
                    dd = 1
                try:
                    return self.send(200, dq_list(adm, dd, (qs.get("date") or "").strip(), qs.get("fresh") == "1"))
                except SalesDocError as e:
                    return self.send(200, {"connected": True, "error": str(e), "clients": [], "summary": {},
                                           "admin": adm, "vadalar": []})
            if p == "/api/dq/orders":
                try:
                    return self.send(200, dq_orders(qs.get("ckey") or "", qs.get("source") or "", qs.get("currency") or "", qs.get("date") or ""))
                except SalesDocError as e:
                    return self.send(502, {"error": str(e)})
            if p == "/api/dq/vada/jurnal":
                if not is_admin(user):
                    return self.send(403, {"error": "Bu ma'lumot faqat admin uchun"})
                return self.send(200, {"rows": vd_journal(qs.get("manba") or "", qs.get("ckey") or "")})
            if p == "/api/dq/history":
                return self.send(200, dq_history(qs.get("ckey") or ""))
            if p == "/api/sdpaid.xlsx":
                d1 = qs.get("from") or today
                d2 = min(qs.get("to") or d1, today)
                if not (re.fullmatch(r"\d{4}-\d{2}-\d{2}", d1) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", d2)) or d2 < d1:
                    return self.send(400, {"error": "Sana noto'g'ri"})
                if not sd_cfg()["username"]:
                    return self.send(400, {"error": "SalesDoc ulanmagan. Sozlamalar → SalesDoc bo'limida login/parolni kiriting."})
                try:
                    rep, err = sd_paid_report(d1, d2)
                except SalesDocError as e:
                    return self.send(502, {"error": str(e)})
                if err:
                    return self.send(400, {"error": err})
                return self.send(200, sd_paid_xlsx(rep, vd_map() if is_admin(user) else None),
                                 "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                 {"Content-Disposition": f'attachment; filename="uchirilgan_qarzlar_{d1}_{d2}.xlsx"',
                                  "Cache-Control": "no-store"})
            if p == "/api/oyliklar":
                return self.send(200, oy_public())
            if p == "/api/expenses":
                if not sd_public()["connected"]:
                    return self.send(200, {"connected": False})
                d1 = qs.get("from") or today
                d2 = qs.get("to") or d1
                if not (re.fullmatch(r"\d{4}-\d{2}-\d{2}", d1) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", d2)) or d2 < d1:
                    return self.send(400, {"error": "Sana noto'g'ri"})
                if (datetime.strptime(d2, "%Y-%m-%d") - datetime.strptime(d1, "%Y-%m-%d")).days > 400:
                    return self.send(400, {"error": "Davr juda uzun (ko'pi bilan 1 yil)"})
                return self.send(200, expenses_report(d1, d2, fresh=qs.get("fresh") == "1"))
            if p == "/api/calendar":
                return self.send(200, calendar_info())
            if p == "/api/users":
                return self.send(200, {"users": db.q("SELECT username, created, admin FROM accounts ORDER BY username"),
                                       "me": user, "me_admin": is_admin(user)})
            if p == "/api/qz":
                if not is_admin(user):
                    return self.send(403, {"error": "Bu sahifa faqat admin uchun"})
                return self.send(200, {"url": qz_url()})
            if p == "/api/feed":
                return self.send(200, feed(int(qs.get("after", 0))))
            if p == "/api/day":
                return self.send(200, day_summary(qs.get("date") or today, tid))
            if p == "/api/month":
                return self.send(200, month_summary(qs.get("month") or today[:7], tid))
            if p == "/api/person":
                pd, pk = qs.get("date", ""), qs.get("key", "")
                g = day_groups(pd, make_ctx(), tid).get(pk)
                evs = [{"id": e["id"], "time": e["time"], "kind": e["kind"], "terminal": e["terminal"],
                        "manual": e["manual_kind"] in MANUAL_KINDS, "manual_by": e["manual_by"],
                        "manual_at": e["manual_at"], "added": bool(e["added_by"])}
                       for e in (g["evs"] if g else [])]
                ab = db.q("SELECT kind, reason, by, at FROM absences WHERE pkey=? AND date=?", (pk, pd))
                return self.send(200, {"events": evs, "absence": ab[0] if ab else None,
                                       "day_type": cal_days(pd, pd).get(pd), "reasons": CFG.get("absence_reasons") or []})
            m = re.fullmatch(r"/api/jobs/(\d+)", p)
            if m:
                return self.send(*job_info(int(m.group(1))))
            if p == "/api/backup.zip":
                data = make_backup()
                stamp = now_local().strftime("%Y-%m-%d_%H%M")
                return self.send(200, data, "application/zip",
                                 {"Content-Disposition": f'attachment; filename="davomat_zaxira_{stamp}.zip"',
                                  "Cache-Control": "no-store"})
            if p == "/api/export.xlsx":
                data, err = export_xlsx(qs.get("from") or today, qs.get("to") or qs.get("from") or today, tid)
                if err:
                    return self.send(400, {"error": err})
                return self.send(200, data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                 {"Content-Disposition": f'attachment; filename="davomat_{qs.get("from") or today}_{qs.get("to") or today}.xlsx"',
                                  "Cache-Control": "no-store"})
            if p == "/api/export.csv":
                d1, d2 = qs.get("from") or today, qs.get("to") or today
                return self.send(200, export_csv(d1, d2, tid), "text/csv; charset=utf-8",
                                 {"Content-Disposition": f'attachment; filename="davomat_{d1}_{d2}.csv"'})
            m = re.fullmatch(r"/photo/(\d+)", p)
            if m:
                r = get_photo(int(m.group(1)))
                return self.send(200, r[0], r[1], {"Cache-Control": "private, max-age=86400"}) if r else self.send(404, b"", "text/plain")
            m = re.fullmatch(r"/face/([\w-]+)", p)
            if m:
                r = get_face(m.group(1))
                return self.send(200, r[0], r[1], {"Cache-Control": "private, max-age=600"}) if r else self.send(404, b"", "text/plain")
            self.send(404, {"error": "not found"})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            self.send(500, {"error": str(e)})

    def client_ip(self):
        if CLOUD:  # proksi orqasida — haqiqiy IP X-Forwarded-For ning oxirgi (proksi qo'shgan) qiymati
            xff = [x.strip() for x in (self.headers.get("X-Forwarded-For") or "").split(",") if x.strip()]
            if xff:
                return xff[-1]
        return self.client_address[0]

    def do_POST(self):
        p = urlsplit(self.path).path
        if p == "/qz" or p.startswith("/qz/"):
            try:
                return self.qz_proxy("POST", p, urlsplit(self.path).query)
            except Exception as e:
                return self.send(500, {"error": str(e)})
        if p == "/api/backup/restore":
            return self.restore_upload()
        m = re.fullmatch(r"/hook/(\d+)/([0-9a-f]{32})/(forward|status|users|jobs|jobresult|log)", p)
        if m:
            try:
                n = int(self.headers.get("Content-Length") or 0)
                b = json.loads(self.rfile.read(n).decode("utf-8") or "{}") if 0 <= n <= 1024 * 1024 else {}
            except Exception:
                return self.send(400, {"error": "Noto'g'ri so'rov"})
            tid, tok, what = int(m.group(1)), m.group(2), m.group(3)
            fn = {"forward": lambda: set_forward(tid, tok, b),
                  "status": lambda: push_status(tid, tok, office=b.get("office") is True, b=b),
                  "users": lambda: receive_users(tid, tok, b), "jobs": lambda: jobs_for_office(tid, tok, b),
                  "jobresult": lambda: job_result(tid, tok, b),
                  "log": lambda: receive_log(tid, tok, b)}[what]
            return self.send(*fn())
        m = re.fullmatch(r"/hook/(\d+)/([0-9a-f]{32})", p)
        if m:
            try:
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n) if 0 <= n <= 8 * 1024 * 1024 else b""
                code = handle_push(int(m.group(1)), m.group(2), self.headers.get("Content-Type") or "", body,
                                   replay=self.headers.get("X-Davomat-Replay") == "1")
            except Exception as e:
                print(f"[push] xato: {e}", flush=True)
                code = 200   # terminal qayta-qayta yubormasligi uchun
            return self.send(code, b"" if code != 200 else b"OK", "text/plain")
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
        except Exception:
            return self.send(400, {"error": "Noto'g'ri so'rov"})
        username = str(body.get("username") or "").strip()
        pw = str(body.get("password") or "")
        ip = self.client_ip()
        try:
            if p == "/api/auth/setup":
                with LOGIN_LOCK:
                    if db.q("SELECT 1 FROM accounts LIMIT 1"):
                        return self.send(403, {"error": "Foydalanuvchi allaqachon yaratilgan"})
                    err = validate_new(username, pw)
                    if err:
                        return self.send(400, {"error": err})
                    add_account(username, pw)
                return self.login_ok(username)
            if p == "/api/auth/login":
                cnt, until = FAILS.get(ip, [0, 0])
                if until > time.time():
                    return self.send(429, {"error": f"Ko'p xato urinish. {int(until - time.time()) + 1} soniyadan keyin qayta urining."})
                if not username or not pw:
                    return self.send(400, {"error": "Login va parolni kiriting"})
                if not check_pw(username, pw):
                    cnt += 1
                    FAILS[ip] = [0, time.time() + 60] if cnt >= 5 else [cnt, 0]
                    return self.send(401, {"error": "Login yoki parol noto'g'ri"})
                FAILS.pop(ip, None)
                return self.login_ok(username)
            if p == "/api/auth/logout":
                tok = self.token()
                if tok:
                    db.x("DELETE FROM sessions WHERE token=?", (tok,))
                return self.send(200, {"ok": True}, extra=session_cookie("", 0))

            me = self.session_user()
            if not me:
                return self.send(401, {"error": "Avval tizimga kiring"})
            if p == "/api/users/add":
                err = validate_new(username, pw)
                if err:
                    return self.send(400, {"error": err})
                if db.q("SELECT 1 FROM accounts WHERE username=?", (username,)):
                    return self.send(409, {"error": "Bunday login bor"})
                add_account(username, pw)
                return self.send(200, {"ok": True})
            if p == "/api/users/delete":
                if username == me:
                    return self.send(400, {"error": "O'zingizni o'chira olmaysiz"})
                if is_admin(username) and not is_admin(me):
                    return self.send(403, {"error": "Adminni faqat admin o'chira oladi"})
                db.x("DELETE FROM accounts WHERE username=?", (username,))
                db.x("DELETE FROM sessions WHERE username=?", (username,))
                return self.send(200, {"ok": True})
            if p in ("/api/users/admin", "/api/qz/save"):
                if not is_admin(me):
                    return self.send(403, {"error": "Buni faqat admin qila oladi"})
                if p == "/api/qz/save":
                    return self.send(*qz_save(body))
                if not db.q("SELECT 1 FROM accounts WHERE username=?", (username,)):
                    return self.send(404, {"error": "Bunday foydalanuvchi yo'q"})
                on = body.get("admin") is True
                if not on and db.q("SELECT COUNT(*) n FROM accounts WHERE admin=1 AND username<>?", (username,))[0]["n"] == 0:
                    return self.send(400, {"error": "Kamida bitta admin qolishi kerak"})
                db.x("UPDATE accounts SET admin=? WHERE username=?", (1 if on else 0, username))
                return self.send(200, {"ok": True})
            if p == "/api/users/password":
                if not check_pw(me, str(body.get("old_password") or "")):
                    return self.send(403, {"error": "Joriy parol noto'g'ri"})
                if len(pw) < 6:
                    return self.send(400, {"error": "Yangi parol kamida 6 belgi bo'lsin"})
                salt, h = hash_pw(pw)
                db.x("UPDATE accounts SET salt=?, hash=? WHERE username=?", (salt, h, me))
                return self.send(200, {"ok": True})
            if p == "/api/terminals/save":
                if not LOGIN_LOCK.acquire(blocking=False):
                    return self.send(409, {"error": "Tekshirilmoqda, kuting…"})
                try:
                    return self.send(*save_terminal(body))
                finally:
                    LOGIN_LOCK.release()
            if p == "/api/terminals/delete":
                return self.send(*delete_terminal(int(body.get("id") or 0)))
            if p == "/api/terminals/active":
                return self.send(*set_terminal_active(int(body.get("id") or 0), bool(body.get("active"))))
            if p == "/api/terminals/discover":
                return self.send(200, discover_info())
            if p in ("/api/terminals/person", "/api/terminals/person/delete"):
                b = {k: v for k, v in body.items() if not str(k).startswith("_")}   # _ — ichki maydonlar
                b["_by"] = me
                return self.send(*(enroll_person(b) if p.endswith("person") else remove_person(b)))
            if p == "/api/notices/seen":
                db.x("UPDATE notices SET seen=1 WHERE seen=0")
                return self.send(200, {"ok": True})
            if p == "/api/jobs/cancel":
                return self.send(*cancel_job(body))
            if p == "/api/term/door":
                return self.send(*door_control({k: body.get(k) for k in ("terminal_id", "cmd")}, by=me))
            if p == "/api/term/clock":
                return self.send(*term_clock_now(body))
            if p == "/api/terminals/user/add":
                return self.send(*add_term_user_manual(body))
            if p == "/api/events/kind":
                return self.send(*set_event_kind(body, me))
            if p == "/api/calendar/day":
                return self.send(*calendar_save_day(body, me))
            if p == "/api/calendar/settings":
                return self.send(*calendar_save_settings(body))
            if p == "/api/absence":
                return self.send(*set_absence(body, me))
            if p == "/api/events/add":
                return self.send(*add_manual_event(body, me))
            if p == "/api/events/delete":
                return self.send(*delete_manual_event(body, me))
            if p == "/api/staff/save":
                return self.send(*save_staff(body))
            if p == "/api/staff/delete":
                sid = int(body.get("id") or 0)
                db.x("DELETE FROM staff WHERE id=?", (sid,))
                db.x("DELETE FROM links WHERE staff_id=?", (sid,))
                return self.send(200, {"ok": True})
            if p == "/api/staff/link":
                return self.send(*link_user(body))
            if p == "/api/staff/autolink":
                return self.send(*autolink())
            if p == "/api/billz/link":
                return self.send(*billz_link_seller(body))
            if p == "/api/sales/plan":
                return self.send(*sales_plan_save(body))
            if p in ("/api/oyliklar/save", "/api/oyliklar/test", "/api/oyliklar/sync"):
                try:
                    if p.endswith("save"):
                        return self.send(*oy_save(body))
                    if p.endswith("test"):
                        return self.send(*oy_test(body))
                    try:
                        days = min(62, max(1, int(body.get("days") or 1)))
                    except (TypeError, ValueError):
                        days = 1
                    return self.send(200, {"ok": True, "added": oy_sync(days=days, notify=False), **oy_public()})
                except OyError as e:
                    return self.send(400, {"error": str(e)})
            if p in ("/api/hd/import", "/api/hd/save"):
                if not is_admin(me):
                    return self.send(403, {"error": "Hodimlar oyligini faqat admin o'zgartiradi"})
                if p == "/api/hd/save":
                    return self.send(*hd_save(body, me))
                try:
                    raw = base64.b64decode(str(body.get("file") or ""), validate=False)
                except Exception:
                    return self.send(400, {"error": "Fayl o'qilmadi"})
                if not raw or len(raw) > 20 * 1024 * 1024:
                    return self.send(400, {"error": "Excel faylni tanlang (20 MB gacha)"})
                try:
                    return self.send(200, hd_import(raw, me))
                except ValueError as e:
                    return self.send(400, {"error": str(e)})
            if p == "/api/firms/save":
                if not is_admin(me):
                    return self.send(403, {"error": "Garnier/Linko ulanishini faqat admin o'zgartiradi"})
                try:
                    return self.send(*firm_save(body))
                except SalesDocError as e:
                    return self.send(400, {"error": str(e)})
            if p == "/api/salesdoc/save":
                try:
                    return self.send(*sd_save(body))
                except SalesDocError as e:
                    return self.send(400, {"error": str(e)})
            if p == "/api/dq/vada":
                if not is_admin(me):
                    return self.send(403, {"error": "To'lov va'dasini faqat admin belgilaydi"})
                return self.send(*vd_save(body, me))
            if p == "/api/dq/group.xlsx":
                data = dq_group_xlsx(body)
                if data is None:
                    return self.send(400, {"error": "Jadval noto'g'ri"})
                return self.send(200, data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                 {"Content-Disposition": 'attachment; filename="qarzdorlik.xlsx"', "Cache-Control": "no-store"})
            if p == "/api/dq/reassign":
                if not is_admin(me):
                    return self.send(403, {"error": "Mijozlarni boshqa javobgar/agentga faqat admin o'tkazadi"})
                return self.send(*dq_reassign(body, me))
            if p == "/api/dq/meta/bulk":
                return self.send(*dq_meta_bulk(body, me))
            if p in ("/api/dq/meta", "/api/dq/pay", "/api/dq/pay/del"):
                fn = {"/api/dq/meta": lambda: dq_meta_save(body, me), "/api/dq/pay": lambda: dq_pay_add(body, me),
                      "/api/dq/pay/del": lambda: dq_pay_del(body)}[p]
                return self.send(*fn())
            if p == "/api/dq/import":
                upd = bool(body.get("update"))
                day = _dq_date(body.get("date")) or (dq_info().get("xl_day", "") if upd else "")
                if not day:
                    return self.send(400, {"error": "Excel qaysi kunning holati ekanini tanlang"})
                try:
                    raw = base64.b64decode(str(body.get("file") or ""), validate=False)
                except Exception:
                    return self.send(400, {"error": "Fayl o'qilmadi"})
                if not raw or len(raw) > 20 * 1024 * 1024:
                    return self.send(400, {"error": "Excel faylni tanlang (20 MB gacha)"})
                label = str(body.get("label") or "").strip()[:60]
                try:
                    return self.send(200, dq_import(raw, day, label, me, update=upd))
                except ValueError as e:
                    return self.send(400, {"error": str(e)})
                except SalesDocError as e:
                    return self.send(502, {"error": str(e)})
            if p == "/api/sdpaid/send":
                day = str(body.get("date") or now_local().date().isoformat())
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
                    return self.send(400, {"error": "Sana noto'g'ri"})
                try:
                    return self.send(*sd_paid_send(day))
                except (SalesDocError, TgError) as e:
                    return self.send(502, {"error": str(e)})
            if p == "/api/billz/panel":
                try:
                    return self.send(*bzp_save(body))
                except BillzError as e:
                    return self.send(400, {"error": str(e)})
            if p == "/api/billz/save":
                try:
                    return self.send(*billz_save(body))
                except BillzError as e:
                    return self.send(400, {"error": str(e)})
            if p.startswith("/api/telegram/"):
                try:
                    if p == "/api/telegram/save":
                        return self.send(*tg_save(body))
                    if p == "/api/telegram/find_chats":
                        return self.send(*tg_find_chats())
                    if p == "/api/telegram/test":
                        return self.send(*tg_test())
                except TgError as e:
                    return self.send(502, {"error": str(e)})
            if p == "/api/settings":
                ws = str(body.get("work_start") or "")
                if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", ws):
                    return self.send(400, {"error": "Vaqt HH:MM ko'rinishida bo'lsin"})
                try:
                    gap = max(0, min(3600, int(body.get("repeat_gap_seconds", 60))))
                except ValueError:
                    return self.send(400, {"error": "Takror oralig'i raqam bo'lsin"})
                try:
                    msh = int(body.get("max_shift_hours", CFG.get("max_shift_hours", 20)))
                except (TypeError, ValueError):
                    return self.send(400, {"error": "Smena davomiyligi raqam bo'lsin"})
                if not 4 <= msh <= 36:
                    return self.send(400, {"error": "Smena davomiyligi 4 dan 36 soatgacha bo'lsin"})
                CFG["work_start"], CFG["repeat_gap_seconds"], CFG["max_shift_hours"] = ws, gap, msh
                save_config(CFG)
                return self.send(200, {"ok": True})
            self.send(404, {"error": "not found"})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            self.send(500, {"error": str(e)})

    def restore_upload(self):
        # Yangi (hali foydalanuvchisi yo'q) serverga ko'chirish: birinchi zaxirani loginsiz qabul qilamiz —
        # xuddi "birinchi admin yaratish" sahifasi kabi. Foydalanuvchi bo'lgach — faqat login bilan.
        fresh = not db.q("SELECT 1 FROM accounts LIMIT 1")
        if not fresh and not self.session_user():
            return self.send(401, {"error": "Avval tizimga kiring"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if not 0 < n <= 500 * 1024 * 1024:
            return self.send(400, {"error": "Zaxira fayli bo'sh yoki juda katta"})
        raw = self.rfile.read(n)
        try:
            restore_backup(raw)
        except ValueError as e:
            return self.send(400, {"error": str(e)})
        return self.send(200, {"ok": True}, extra=session_cookie("", 0))

    def login_ok(self, username):
        tok = secrets.token_urlsafe(32)
        db.x("DELETE FROM sessions WHERE expires<?", (time.time(),))
        db.x("INSERT INTO sessions(token, username, expires) VALUES(?,?,?)",
             (tok, username, time.time() + SESSION_DAYS * 86400))
        return self.send(200, {"ok": True, "user": username}, extra=session_cookie(tok, SESSION_DAYS * 86400))


def main():
    global db, CFG
    os.makedirs(DATA, exist_ok=True)
    CFG = load_config()
    os.makedirs(PHOTOS, exist_ok=True)
    os.makedirs(FACES, exist_ok=True)
    db = DB(os.path.join(DATA, "demo.db" if DEMO else "attendance.db"))
    TgWorker().start()
    Forwarder().start()
    CloudSync().start()
    OyWorker().start()
    SdDebtWorker().start()   # SalesDoc qarzlari: kunlik nusxa va Telegram hisoboti
    if not DEMO:
        StockSnap().start()   # BILLZ qoldiq tarixi (Excel'dagi "0 qolgan kunlar" uchun)
    if not CLOUD and not DEMO:
        LocalJobs().start()   # terminal ulanmaganda navbatga tushgan Face ID larni keyin yozadi
    if DEMO:
        demo_setup()
        DemoGen().start()
    else:
        # eski config.json dagi bitta terminalni bazaga ko'chirish
        if not db.q("SELECT 1 FROM terminals") and CFG.get("device_host"):
            db.x("INSERT INTO terminals(id, name, host, port, username, password, created) VALUES(1,?,?,?,?,?,?)",
                 (CFG.get("device_name") or "SKLAD", CFG["device_host"], CFG.get("device_port", 80),
                  CFG.get("username") or "admin", CFG.get("password") or "", fmt_time(now_local())))
            for k in ("device_host", "device_port", "username", "password"):
                CFG.pop(k, None)
            save_config(CFG)
            print("Terminal sozlamalari bazaga ko'chirildi.")
        for t in terminals(with_password=True):
            start_poller(t)
    host, port = CFG["listen_host"], CFG["listen_port"]
    if CLOUD:
        host, port = "0.0.0.0", int(os.environ["PORT"])
    for a in sys.argv:
        if a.startswith("--port="):
            port = int(a.split("=", 1)[1])
    srv = ThreadingHTTPServer((host, port), Handler)
    url = f"http://{'localhost' if host in ('0.0.0.0', '127.0.0.1') else host}:{port}"
    print(f"Dashboard: {url}   (to'xtatish: Ctrl+C)")
    if "--no-browser" not in sys.argv and not CLOUD:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
