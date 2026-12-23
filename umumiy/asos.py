"""Umumiy asos: yo'llar, sozlamalar (config.json), vaqt va baza. Ikkala bo'lim ham shu yerdan oladi."""
import json
import os
import re
import sqlite3
import sys
import threading
from datetime import date, datetime, timedelta, timezone

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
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
CFG_LOCK = threading.Lock()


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
    """Avval yonidagi vaqtinchalik faylga, keyin almashtiriladi: yozish yarmida uzilsa ham eski sozlama butun qoladi."""
    with CFG_LOCK:
        tmp = CONFIG_PATH + ".yangi"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, CONFIG_PATH)


TOSHKENT = timezone(timedelta(hours=5))     # O'zbekistonda yozgi vaqt yo'q


def now_local():
    """Toshkent vaqti — server yoki kompyuter qaysi mintaqaga sozlanganidan qat'i nazar."""
    return datetime.now(TOSHKENT)


def sana_ok(s):
    """YYYY-MM-DD va kalendarda bor kun."""
    try:
        return bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", s or "")) and bool(date.fromisoformat(s))
    except ValueError:
        return False


def oy_ok(s):
    return bool(re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", s or ""))


def parse_time(s):
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=now_local().tzinfo)
    return dt


def fmt_time(dt):
    z = dt.strftime("%z")
    return dt.strftime("%Y-%m-%dT%H:%M:%S") + (z[:3] + ":" + z[3:] if z else "")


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


def baza_nusxasi(sabab, saqla=10):
    """Xavfli amaldan oldin bazaning to'liq nusxasi: DATA/zaxira/attendance_<vaqt>_<sabab>.db (shu sababli oxirgi 10 tasi)."""
    d = os.path.join(DATA, "zaxira")
    os.makedirs(d, exist_ok=True)
    f = os.path.join(d, f"attendance_{now_local().strftime('%Y-%m-%d_%H%M%S')}_{sabab}.db")
    dst = sqlite3.connect(f)
    try:
        with db.lock:
            db.conn.backup(dst)
    finally:
        dst.close()
    for x in sorted(n for n in os.listdir(d) if n.endswith(f"_{sabab}.db"))[:-saqla]:
        os.remove(os.path.join(d, x))
    return f


class _Baza:
    """Hozirgi baza. Zaxiradan tiklanganda ichidagi ulanish almashadi, shuning uchun modullar shu bitta obyektni ishlatadi."""

    def __init__(self):
        self._d = None

    def ochish(self, path):
        self._d = DB(path)

    def __getattr__(self, name):
        return getattr(self._d, name)


db = _Baza()
CFG = {}        # joyida yangilanadi (boshqa dict bilan almashtirilmaydi)


def sozlama_yukla():
    c = load_config()
    CFG.clear()
    CFG.update(c)
