"""Foydalanuvchilar: login, parol, sessiya, admin."""
import hashlib
import re
import secrets

from umumiy.asos import CLOUD, db, fmt_time, now_local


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


def validate_new(username, pw):
    if not USERNAME_RE.match(username):
        return "Login 3–32 belgi bo'lsin: harf, raqam, _ . @ - (bo'sh joysiz)"
    if len(pw) < 6:
        return "Parol kamida 6 belgi bo'lsin"
    return None


def session_cookie(tok, max_age):
    sec = "; Secure" if CLOUD else ""   # bulutda faqat HTTPS orqali
    return {"Set-Cookie": f"dsid={tok}; HttpOnly; SameSite=Strict; Path=/; Max-Age={max_age}{sec}"}


# marshrut funksiyasi: "bu manzil meniki emas" belgisi
TOPILMADI = object()
