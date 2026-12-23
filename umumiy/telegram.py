"""Telegram bot bilan aloqa (yuborish). Nima yuborilishini har bo'lim o'zi hal qiladi."""
import http.client
import json
import queue
import re
import time
import uuid

from umumiy.asos import CFG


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
