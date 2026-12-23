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
import hashlib
import html
import html.parser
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
from datetime import date, datetime, timedelta
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from davomat import marshrut as davomat_marshrut
from davomat.hisobot import month_summary
from davomat.hodisalar import terminals
from davomat.oyliklar import OyWorker
from davomat.terminal import (
    CloudSync, demo_setup, DemoGen, Forwarder, LocalJobs, start_poller, stop_poller, tg_find_chats, tg_public,
    tg_save, tg_test, TgWorker,
)
from qarzdorlik import marshrut as qarzdorlik_marshrut
from qarzdorlik.ishchi import SdDebtWorker
from qarzdorlik.manba import dq_info, PAY_KUN
from umumiy.asos import (
    CFG, CLOUD, CONFIG_PATH, DATA, db, DEFAULTS, DEMO, FACES, fmt_time, LOGIN_LOCK, now_local, PHOTOS, POLLERS,
    sana_ok, save_config, sozlama_yukla, TERM_LOCK, WEB,
)
from umumiy.excel import xlsx_read
from umumiy.kirish import (
    add_account, boshqa_sessiyalar, check_pw, FAILS, hash_pw, is_admin, ruxsat, session_cookie, SESSION_DAYS,
    TOPILMADI, validate_new,
)
from umumiy.salesdoc import (
    _sd_date, _sd_http, _sd_is_login, _sd_num, SalesDocError, sd_cfg, SD_LOCK, sd_login, SD_SESS,
)
from umumiy.telegram import TgError


# ----------------------------------------------------------------- SalesDoc rasxodlari (faqat o'qish)
EXP_KUN = {}            # {kun: SalesDoc'dan oxirgi olingan vaqti} — rasxodlarning o'zi bazada (expenses)
EXP_BG = {"busy": False, "at": 0, "error": ""}
EXP_BG_LOCK = threading.Lock()
EXP_YANGI, EXP_ESKI = 300, 6 * 3600       # oxirgi 8 kun 5 daqiqada, undan oldingilari 6 soatda bir yangilanadi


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


def _kunlar(d1, d2):
    a, n = date.fromisoformat(d1), (date.fromisoformat(d2) - date.fromisoformat(d1)).days
    return [(a + timedelta(days=i)).isoformat() for i in range(n + 1)]


def exp_yukla(d1, d2):
    """Davr rasxodlarini SalesDoc'dan olib, bazadagi nusxani yangilaydi."""
    boshi = time.time()
    rows = [r for r in sd_fetch(d1, d2) if d1 <= r["date"] <= d2]
    sd_store(d1, d2, rows)
    EXP_KUN.update({k: boshi for k in _kunlar(d1, d2)})
    EXP_BG["error"] = ""


def exp_eski(kunlar):
    """Hali olinmagan yoki yangilash vaqti kelgan kunlar."""
    chegara, t = (now_local().date() - timedelta(days=7)).isoformat(), time.time()
    return [k for k in kunlar if t - EXP_KUN.get(k, 0) > (EXP_YANGI if k >= chegara else EXP_ESKI)]


def exp_fonda(d1, d2):
    """Rasxodlarni fonda yangilaydi (bir vaqtda bittasi, xatodan keyin kamida 1 daqiqa kutib)."""
    with EXP_BG_LOCK:
        if EXP_BG["busy"] or time.time() - EXP_BG["at"] < 60:
            return
        EXP_BG.update(busy=True, at=time.time())

    def run():
        try:
            exp_yukla(d1, d2)
        except Exception as e:
            EXP_BG["error"] = str(e)
        finally:
            EXP_BG["busy"] = False
    threading.Thread(target=run, daemon=True).start()


class RasxodIshchi(threading.Thread):
    """O'tgan oy boshidan bugungacha bo'lgan rasxodlarni doim tayyor tutadi — sahifa SalesDoc javobini kutmaydi."""
    daemon = True

    def run(self):
        time.sleep(5)
        while True:
            try:
                if sd_public()["connected"]:
                    bugun = now_local().date()
                    eski = exp_eski(_kunlar((bugun.replace(day=1) - timedelta(days=1)).replace(day=1).isoformat(), bugun.isoformat()))
                    if eski:
                        exp_fonda(eski[0], eski[-1])
            except Exception as e:
                print(f"[rasxodlar] {e}", flush=True)
            time.sleep(60)


def expenses_report(d1, d2, fresh=False):
    """Davr rasxodlari. Bazada bor bo'lsa — darhol o'sha (eskirgan bo'lsa yangisi fonda olinadi, `refreshing`);
    hali olinmagan kunlar yoki «Yangilash» bosilganda — SalesDoc javobi kutiladi."""
    kunlar, err = _kunlar(d1, d2), None
    yoq = [k for k in kunlar if k not in EXP_KUN]
    if fresh or yoq:
        try:
            exp_yukla(*((d1, d2) if fresh else (yoq[0], yoq[-1])))
        except SalesDocError as e:
            err = str(e)
    else:
        eski = exp_eski(kunlar)
        if eski:
            err = EXP_BG["error"] or None
            exp_fonda(eski[0], eski[-1])
    rows = db.q("SELECT id, date, fund, article, cashbox, amount, currency, comment, created, author "
                "FROM expenses WHERE date BETWEEN ? AND ? ORDER BY date DESC, id DESC", (d1, d2))
    at = EXP_KUN.get(min(d2, max(d1, now_local().date().isoformat())))
    if at is None:
        at = db.q("SELECT MAX(fetched) AS f FROM expenses WHERE date BETWEEN ? AND ?", (d1, d2))[0]["f"]
    if err and rows:
        err += " Oxirgi saqlangan ma'lumot ko'rsatilmoqda."
    return {"connected": True, "from": d1, "to": d2, "rows": rows, "error": err, "refreshing": EXP_BG["busy"],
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
        EXP_KUN.clear()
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
    st, _, _, page = _sd_http(host, "GET", "/finans/consumption?dateType=DATE", cookies=cookies, timeout=90)
    if st != 200 or _sd_is_login(page):
        raise SalesDocError("SalesDoc'ga kirildi, lekin rasxodlar sahifasi ochilmadi — bu foydalanuvchida "
                            "«Расходы» bo'limiga ruxsat bormi?")
    sd_parse(page)
    CFG["salesdoc"] = {"host": host, "username": user, "password": pw, "connected_at": fmt_time(now_local())}
    save_config(CFG)
    with SD_LOCK:
        SD_SESS.update(cookies=cookies, user=user, host=host)
    EXP_KUN.clear()
    PAY_KUN.clear()
    return 200, {"ok": True, **sd_public()}


# ----------------------------------------------------------------- Hodimlar oyligi
# Xodim oylik/avans so'rab kelganda: hozir qancha berish mumkin. Oylik va qarz — Excel'dan (yoki dashboard'da qo'lda),
# ishlagan kun — Face ID davomatidan, olgan avansi — SalesDoc «Расходы»dagi ish haqi / avans / oylik xarajatlaridan
# (xodim ismi izohda yoki moddada). Berish mumkin = oylik ÷ kunlar × ishlagan kun − olgan avans − qarz.
# Excel qayta yuklanganda dashboard'da qo'lda o'zgartirilgan oylik/qarz o'chmaydi (Excel'da o'sha qiymat o'zgarmagan bo'lsa).
STAFF_FUND_RE = re.compile(r"oyli[kgq]|xodim|hodim|zarplat|ish\s*haq|avans", re.I)     # ish haqi / avans rasxodlari
HD_DAYS = 30            # oylik necha kunga beriladi (Excel'dagi «Oylik necha kunga beriladi» bilan almashadi)
HD_COLS = {"fio": ("f.i", "f.i.o", "fio", "фио", "familiya ism", "xodim", "hodim", "ф.и.о", "ф.и", "сотрудник"),
           "fam": ("familiya", "фамилия"), "ism": ("ism", "имя"),
           "lavozim": ("lavozim", "должность"),
           "oylik": ("oylik", "oylik (so'm)", "haqi", "ish haqi", "oklad", "оклад", "зарплата", "ойлик"),
           "qarz": ("qarz", "qarzi", "qarz (so'm)", "долг", "карз", "қарз"),
           "tel": ("telefon", "телефон", "tel")}


STAFF_TITLES = {"apa", "opa", "aka", "amaki", "xola", "hola", "ota", "ona", "ustoz", "brat", "uka"}


def _nm_key(s):
    """Ismni solishtirish uchun: kichik harf, x/h va q/k farqisiz, faqat harflar."""
    s = (s or "").lower().replace("ʼ", "").replace("’", "").replace("'", "").replace("`", "")
    s = s.replace("x", "h").replace("q", "k").replace("yu", "u").replace("ya", "a")
    return re.sub(r"[^a-zа-я]", "", s)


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
        EXP_KUN.clear()
        PAY_KUN.clear()
        for t in terminals(with_password=True):
            start_poller(t)
    print(f"Zaxiradan tiklandi: {len(names)} ta fayl", flush=True)


# ----------------------------------------------------------------- http
# Har bo'lim — alohida sahifa va manzil. Davomat va Qarzdorlik bir-biriga bog'liq emas.
SAHIFALAR = {"/davomat": "davomat/index.html", "/qarzdorlik": "qarzdorlik/index.html",
             **{k: "index.html" for k in ("/rasxodlar", "/oylik", "/terminal", "/bildirishnomalar", "/sozlamalar")}}
WEB_FAYL = re.compile(r"/(?:(?:umumiy|davomat|qarzdorlik)/)?[a-z_]+\.(?:js|css)")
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
            if p in ("/", "/index.html"):
                return self.send(302, b"", "text/plain", {"Location": "/davomat"})
            if p.rstrip("/") == "/savdo":           # olib tashlangan bo'lim — eski xatcho'plar ochilsin
                return self.send(302, b"", "text/plain", {"Location": "/davomat"})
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
            if p == "/api/hd":
                if not is_admin(user):
                    return self.send(403, {"error": "Hodimlar oyligini faqat admin ko'radi"})
                return self.send(200, hd_report(qs.get("m") or ""))
            r = qarzdorlik_marshrut.get(self, p, qs, user)
            if r is not TOPILMADI:
                return r
            if p == "/api/expenses":
                if not sd_public()["connected"]:
                    return self.send(200, {"connected": False})
                d1 = qs.get("from") or today
                d2 = qs.get("to") or d1
                if not (sana_ok(d1) and sana_ok(d2)) or d2 < d1:
                    return self.send(400, {"error": "Sana noto'g'ri"})
                if (datetime.strptime(d2, "%Y-%m-%d") - datetime.strptime(d1, "%Y-%m-%d")).days > 400:
                    return self.send(400, {"error": "Davr juda uzun (ko'pi bilan 1 yil)"})
                return self.send(200, expenses_report(d1, d2, fresh=qs.get("fresh") == "1"))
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
            r = qarzdorlik_marshrut.post(self, p, body, me)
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
    RasxodIshchi().start()
    SdDebtWorker().start()   # SalesDoc qarzlari: kunlik nusxa va Telegram hisoboti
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
