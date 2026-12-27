#!/usr/bin/env python3
"""
Davomat dashboard — Hikvision Face Recognition terminallari (ISAPI) uchun.
Bir nechta terminal (masalan SKLAD, OFIS), xodimlar va terminal ID larini xodimga bog'lash.

Ishga tushirish:   python server.py          (haqiqiy terminallar bilan)
                   python server.py --demo   (terminalsiz, sinov ma'lumotlari bilan)
Qo'shimcha:        --no-browser   --port=8090

Faqat Python standart kutubxonasi ishlatiladi — hech narsa o'rnatish shart emas.
"""
import hashlib
import io
import json
import os
import re
import secrets
import sqlite3
import sys
import tempfile
import threading
import time
import webbrowser
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from davomat import marshrut as davomat_marshrut
from davomat.hodisalar import terminals
from davomat.oyliklar import OyWorker
from davomat.terminal import (
    CloudSync, demo_setup, DemoGen, Forwarder, LocalJobs, start_poller, stop_poller, tg_find_chats, tg_public,
    tg_save, tg_test, TgWorker,
)
from mijozlar import marshrut as mijozlar_marshrut
from mijozlar.manba import MijozIshchi
from qarzdorlik import marshrut as qarzdorlik_marshrut
from qarzdorlik.ishchi import SdDebtWorker
from qarzdorlik.manba import PAY_KUN, SD_PAY_PATH
from umumiy.asos import (
    CFG, CLOUD, CONFIG_PATH, DATA, db, DEFAULTS, DEMO, FACES, fmt_time, LOGIN_LOCK, now_local, PHOTOS, POLLERS,
    save_config, sozlama_yukla, TERM_LOCK, WEB,
)
from umumiy.kirish import (
    add_account, boshqa_sessiyalar, check_pw, FAILS, hash_pw, is_admin, ruxsat, session_cookie, SESSION_DAYS,
    TOPILMADI, validate_new,
)
from umumiy.salesdoc import (
    _sd_http, SalesDocError, sd_cfg, SD_LOCK, sd_login, SD_SESS,
)
from umumiy.telegram import TgError


# ----------------------------------------------------------------- SalesDoc ulanishi (Qarzdorlik uchun, faqat o'qish)
def sd_public():
    c = sd_cfg()
    return {"connected": bool(c["username"] and c["password"]), "host": c["host"], "username": c["username"],
            "connected_at": c["connected_at"]}


def sd_save(b):
    if b.get("disconnect"):
        CFG["salesdoc"] = {}
        save_config(CFG)
        SD_SESS.update(cookies={}, user=None, host=None)
        PAY_KUN.clear()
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
    bugun = now_local().strftime("%Y-%m-%d")
    st, _, _, page = _sd_http(host, "GET", SD_PAY_PATH.format(d1=bugun, d2=bugun), cookies=cookies, timeout=90, xhr=True)
    try:
        ochildi = st == 200 and isinstance(json.loads(page), dict)
    except ValueError:
        ochildi = False
    if not ochildi:
        raise SalesDocError("SalesDoc'ga kirildi, lekin mijozlar to'lovlari ochilmadi — bu foydalanuvchida "
                            "«Оплаты клиентов» bo'limiga ruxsat bormi?")
    CFG["salesdoc"] = {"host": host, "username": user, "password": pw, "connected_at": fmt_time(now_local())}
    save_config(CFG)
    with SD_LOCK:
        SD_SESS.update(cookies=cookies, user=user, host=host)
    PAY_KUN.clear()
    return 200, {"ok": True, **sd_public()}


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
        sozlama_yukla()
        db.ochish(os.path.join(DATA, "attendance.db"))
        SD_SESS.update(cookies={}, user=None, host=None)
        PAY_KUN.clear()
        for t in terminals(with_password=True):
            start_poller(t)
    print(f"Zaxiradan tiklandi: {len(names)} ta fayl", flush=True)


# ----------------------------------------------------------------- http
# Har bo'lim — alohida sahifa va manzil. Davomat va Qarzdorlik bir-biriga bog'liq emas.
SAHIFALAR = {"/davomat": "davomat/index.html", "/qarzdorlik": "qarzdorlik/index.html",
             "/mijozlar": "mijozlar/index.html",
             # ikkalasi bitta fayl: web/boshqa.js manzilga qarab ajratadi
             "/sozlamalar": "index.html", "/terminallar": "index.html"}
# olib tashlangan yoki ko'chirilgan bo'limlar — eski xatcho'plar ham ochilsin
KOCHGAN = {**{k: "/davomat" for k in ("/", "/index.html", "/savdo", "/rasxodlar", "/oylik", "/bildirishnomalar")},
           "/terminal": "/terminallar#holat"}
WEB_FAYL = re.compile(r"/(?:(?:umumiy|davomat|qarzdorlik|mijozlar)/)?[a-z_]+\.(?:js|css)")
WEB_TUR = {"html": "text/html; charset=utf-8", "js": "text/javascript; charset=utf-8", "css": "text/css; charset=utf-8"}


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

    def session_user(self):
        tok = self.token()
        if not tok:
            return None
        r = db.q("SELECT s.username FROM sessions s JOIN accounts a ON a.username = s.username "
                 "WHERE s.token=? AND s.expires>?", (tok, time.time()))
        return r[0]["username"] if r else None

    def web_fayl(self, nom):
        """web/ papkasidan sahifa, skript yoki uslub. O'zgarmagan bo'lsa brauzer o'zidagi nusxani ishlatadi (304)."""
        try:
            with open(os.path.join(WEB, *nom.split("/")), "rb") as f:
                b = f.read()
        except OSError:
            return self.send(404, b"", "text/plain")
        tag = '"' + hashlib.sha1(b).hexdigest()[:20] + '"'
        h = {"Cache-Control": "no-cache", "ETag": tag}
        if self.headers.get("If-None-Match") == tag:
            self.send_response(304)
            for k, v in h.items():
                self.send_header(k, v)
            return self.end_headers()
        return self.send(200, b, WEB_TUR[nom.rsplit(".", 1)[1]], h)

    def do_GET(self):
        u = urlsplit(self.path)
        p = u.path
        qs = {k: v[0] for k, v in parse_qs(u.query).items()}
        tid = int(qs["terminal"]) if qs.get("terminal", "").isdigit() else None
        try:
            yangi = KOCHGAN.get(p.rstrip("/") or "/")
            if yangi:
                return self.send(302, b"", "text/plain", {"Location": yangi})
            if p.rstrip("/") in SAHIFALAR or WEB_FAYL.fullmatch(p):
                return self.web_fayl(SAHIFALAR.get(p.rstrip("/")) or p[1:])
            user = self.session_user()
            if p == "/api/auth/status":
                has = bool(db.q("SELECT 1 FROM accounts LIMIT 1"))
                return self.send(200, {"authed": bool(user), "user": user, "admin": is_admin(user), "setup_needed": not has,
                                       "today": now_local().strftime("%Y-%m-%d") if user else None})
            if not user:
                return self.send(401, {"error": "Avval tizimga kiring"})
            yoq = ruxsat(p, user)
            if yoq:
                return self.send(403, {"error": yoq})
            today = now_local().strftime("%Y-%m-%d")
            r = davomat_marshrut.get(self, p, qs, user)
            if r is not TOPILMADI:
                return r
            if p == "/api/telegram":
                return self.send(200, tg_public())
            if p.startswith("/api/sales") and p != "/api/salesdoc":
                return self.send(404, {"error": "Savdo (BILLZ) bo'limi olib tashlangan"})
            if p == "/api/salesdoc":
                return self.send(200, sd_public())
            r = qarzdorlik_marshrut.get(self, p, qs, user)
            if r is not TOPILMADI:
                return r
            r = mijozlar_marshrut.get(self, p, qs, user)
            if r is not TOPILMADI:
                return r
            if p == "/api/users":
                adm = is_admin(user)            # oddiy foydalanuvchi boshqa loginlarni ko'rmaydi
                return self.send(200, {"users": db.q("SELECT username, created, admin FROM accounts WHERE ? OR username=? "
                                                     "ORDER BY username", (adm, user)),
                                       "me": user, "me_admin": is_admin(user)})
            if p == "/api/backup.zip":
                data = make_backup()
                stamp = now_local().strftime("%Y-%m-%d_%H%M")
                return self.send(200, data, "application/zip",
                                 {"Content-Disposition": f'attachment; filename="davomat_zaxira_{stamp}.zip"',
                                  "Cache-Control": "no-store"})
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
        if p == "/api/backup/restore":
            return self.restore_upload()
        r = davomat_marshrut.hook(self, p)      # terminal va ofis kompyuteridan (o'z kaliti bilan, loginsiz)
        if r is not TOPILMADI:
            return r
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
            if not isinstance(body, dict):
                raise ValueError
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
            yoq = ruxsat(p, me)
            if yoq:
                return self.send(403, {"error": yoq})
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
            if p == "/api/users/admin":
                if not is_admin(me):
                    return self.send(403, {"error": "Buni faqat admin qila oladi"})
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
                boshqa_sessiyalar(me, self.token())
                return self.send(200, {"ok": True})
            r = davomat_marshrut.post(self, p, body, me)
            if r is not TOPILMADI:
                return r
            r = qarzdorlik_marshrut.post(self, p, body, me)
            if r is not TOPILMADI:
                return r
            r = mijozlar_marshrut.post(self, p, body, me)
            if r is not TOPILMADI:
                return r
            if p == "/api/salesdoc/save":
                try:
                    return self.send(*sd_save(body))
                except SalesDocError as e:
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
            self.send(404, {"error": "not found"})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            self.send(500, {"error": str(e)})

    def restore_upload(self):
        # Yangi (hali foydalanuvchisi yo'q) serverga ko'chirish: birinchi zaxirani loginsiz qabul qilamiz —
        # xuddi "birinchi admin yaratish" sahifasi kabi. Foydalanuvchi bo'lgach — faqat login bilan.
        fresh = not db.q("SELECT 1 FROM accounts LIMIT 1")
        if not fresh:
            me = self.session_user()
            if not me:
                return self.send(401, {"error": "Avval tizimga kiring"})
            yoq = ruxsat("/api/backup/restore", me)
            if yoq:
                return self.send(403, {"error": yoq})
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
    os.makedirs(DATA, exist_ok=True)
    sozlama_yukla()
    os.makedirs(PHOTOS, exist_ok=True)
    os.makedirs(FACES, exist_ok=True)
    db.ochish(os.path.join(DATA, "demo.db" if DEMO else "attendance.db"))
    TgWorker().start()
    Forwarder().start()
    CloudSync().start()
    OyWorker().start()
    SdDebtWorker().start()   # SalesDoc qarzlari: kunlik nusxa va Telegram hisoboti
    MijozIshchi().start()    # mijozlar telefoni va manzili: soatda bir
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
        # ofisdagi nusxa terminalni saytga ulab turadi; odamlar ishlaydigan joy — jonli sayt
        threading.Timer(1.0, lambda: webbrowser.open((not DEMO and CFG.get("cloud_url")) or url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
