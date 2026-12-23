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
import http.client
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
import uuid
import webbrowser
from datetime import date, datetime, timedelta
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit

from davomat import marshrut as davomat_marshrut
from davomat.hisobot import day_summary, month_summary
from davomat.hodisalar import terminals
from davomat.kalendar import cal_days
from davomat.oyliklar import OyWorker
from davomat.shaxs import make_ctx, work_groups
from davomat.terminal import (
    CloudSync, demo_setup, DemoGen, Forwarder, LocalJobs, start_poller, stop_poller, tg_find_chats, tg_public,
    tg_save, tg_test, TgWorker,
)
from qarzdorlik import marshrut as qarzdorlik_marshrut
from qarzdorlik.ishchi import SdDebtWorker
from qarzdorlik.manba import dq_info
from umumiy.asos import (
    CFG, CLOUD, CONFIG_PATH, DATA, db, DEFAULTS, DEMO, FACES, fmt_time, LOGIN_LOCK, now_local, PHOTOS, POLLERS,
    save_config, sozlama_yukla, TERM_LOCK, WEB,
)
from umumiy.excel import xlsx_bytes, xlsx_read
from umumiy.kirish import (
    add_account, boshqa_sessiyalar, check_pw, FAILS, hash_pw, is_admin, ruxsat, session_cookie, SESSION_DAYS,
    TOPILMADI, validate_new,
)
from umumiy.matn import _fmt_phone
from umumiy.salesdoc import (
    _sd_date, _sd_http, _sd_is_login, _sd_num, SalesDocError, sd_cfg, sd_get, SD_LOCK, sd_login, SD_SESS,
)
from umumiy.telegram import TgError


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
SD_CACHE = {}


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
        BILLZ_AUTH.update(token=None, at=0, secret=None)
        BILLZ_CACHE.clear()
        SD_SESS.update(cookies={}, user=None, host=None)
        SD_CACHE.clear()
        for t in terminals(with_password=True):
            start_poller(t)
    print(f"Zaxiradan tiklandi: {len(names)} ta fayl", flush=True)


# ----------------------------------------------------------------- http
# Har bo'lim — alohida sahifa va manzil. Davomat va Qarzdorlik bir-biriga bog'liq emas.
SAHIFALAR = {"/davomat": "davomat/index.html", "/qarzdorlik": "qarzdorlik/index.html",
             **{k: "index.html" for k in ("/savdo", "/rasxodlar", "/oylik", "/terminal", "/bildirishnomalar", "/sozlamalar")}}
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
                if not (re.fullmatch(r"\d{4}-\d{2}-\d{2}", d1) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", d2)) or d2 < d1:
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
            if p == "/api/billz/link":
                return self.send(*billz_link_seller(body))
            if p == "/api/sales/plan":
                return self.send(*sales_plan_save(body))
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
