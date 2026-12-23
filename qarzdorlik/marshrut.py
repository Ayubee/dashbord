"""Qarzdorlik bo'limi so'rovlari (/api/dq..., /api/sdpaid..., /api/firms). Davomat ma'lumoti bu yerda yo'q."""
import base64
import re

from qarzdorlik.amallar import (
    dq_group_xlsx, dq_history, dq_meta_bulk, dq_meta_save, dq_pay_add, dq_pay_del, dq_reassign,
)
from qarzdorlik.excel import dq_import
from qarzdorlik.hisobot import (
    dq_list, dq_orders, dq_oy_tolov, dq_tolovlar, sd_paid_report, sd_paid_send, sd_paid_xlsx,
)
from qarzdorlik.manba import _dq_date, dq_info, firm_public, firm_save, FIRMS, sd_paid_info
from qarzdorlik.vada import vd_journal, vd_map, vd_save
from umumiy.asos import now_local, oy_ok
from umumiy.kirish import is_admin, TOPILMADI
from umumiy.salesdoc import SalesDocError, sd_cfg
from umumiy.telegram import TgError


def get(h, p, qs, user):
    today = now_local().strftime("%Y-%m-%d")
    if p == "/api/firms":
        return h.send(200, {f: firm_public(f) for f in FIRMS})
    if p == "/api/sdpaid":
        return h.send(200, sd_paid_info())
    if p == "/api/dq":
        adm = is_admin(user)
        try:
            dd = int(qs.get("days") or 1)
        except ValueError:
            dd = 1
        try:
            return h.send(200, dq_list(adm, dd, (qs.get("date") or "").strip(), qs.get("fresh") == "1"))
        except SalesDocError as e:
            return h.send(200, {"connected": True, "error": str(e), "clients": [], "summary": {},
                                   "admin": adm, "vadalar": []})
    if p == "/api/dq/oy":
        return h.send(200, dq_oy_tolov(qs.get("date") or ""))
    if p == "/api/dq/tolovlar":
        if not oy_ok(qs.get("oy") or "") or qs["oy"] > today[:7]:
            return h.send(400, {"error": "Oy noto'g'ri"})
        try:
            return h.send(200, dq_tolovlar(qs.get("client") or "", qs.get("source") or "", qs.get("currency") or "", qs["oy"]))
        except SalesDocError as e:
            return h.send(502, {"error": str(e)})
    if p == "/api/dq/orders":
        try:
            return h.send(200, dq_orders(qs.get("ckey") or "", qs.get("source") or "", qs.get("currency") or "", qs.get("date") or ""))
        except SalesDocError as e:
            return h.send(502, {"error": str(e)})
    if p == "/api/dq/vada/jurnal":
        if not is_admin(user):
            return h.send(403, {"error": "Bu ma'lumot faqat admin uchun"})
        return h.send(200, {"rows": vd_journal(qs.get("manba") or "", qs.get("ckey") or "")})
    if p == "/api/dq/history":
        return h.send(200, dq_history(qs.get("ckey") or ""))
    if p == "/api/sdpaid.xlsx":
        d1 = qs.get("from") or today
        d2 = min(qs.get("to") or d1, today)
        if not (re.fullmatch(r"\d{4}-\d{2}-\d{2}", d1) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", d2)) or d2 < d1:
            return h.send(400, {"error": "Sana noto'g'ri"})
        if not sd_cfg()["username"]:
            return h.send(400, {"error": "SalesDoc ulanmagan. Sozlamalar → SalesDoc bo'limida login/parolni kiriting."})
        try:
            rep, err = sd_paid_report(d1, d2)
        except SalesDocError as e:
            return h.send(502, {"error": str(e)})
        if err:
            return h.send(400, {"error": err})
        return h.send(200, sd_paid_xlsx(rep, vd_map() if is_admin(user) else None),
                         "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                         {"Content-Disposition": f'attachment; filename="uchirilgan_qarzlar_{d1}_{d2}.xlsx"',
                          "Cache-Control": "no-store"})
    return TOPILMADI


def post(h, p, body, me):
    if p == "/api/firms/save":
        if not is_admin(me):
            return h.send(403, {"error": "Garnier/Linko ulanishini faqat admin o'zgartiradi"})
        try:
            return h.send(*firm_save(body))
        except SalesDocError as e:
            return h.send(400, {"error": str(e)})
    if p == "/api/dq/vada":
        if not is_admin(me):
            return h.send(403, {"error": "To'lov va'dasini faqat admin belgilaydi"})
        return h.send(*vd_save(body, me))
    if p == "/api/dq/group.xlsx":
        data = dq_group_xlsx(body)
        if data is None:
            return h.send(400, {"error": "Jadval noto'g'ri"})
        return h.send(200, data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                         {"Content-Disposition": 'attachment; filename="qarzdorlik.xlsx"', "Cache-Control": "no-store"})
    if p == "/api/dq/reassign":
        if not is_admin(me):
            return h.send(403, {"error": "Mijozlarni boshqa javobgar/agentga faqat admin o'tkazadi"})
        return h.send(*dq_reassign(body, me))
    if p == "/api/dq/meta/bulk":
        return h.send(*dq_meta_bulk(body, me))
    if p in ("/api/dq/meta", "/api/dq/pay", "/api/dq/pay/del"):
        fn = {"/api/dq/meta": lambda: dq_meta_save(body, me, is_admin(me)), "/api/dq/pay": lambda: dq_pay_add(body, me),
              "/api/dq/pay/del": lambda: dq_pay_del(body, me)}[p]
        return h.send(*fn())
    if p == "/api/dq/import":
        upd = bool(body.get("update"))
        day = _dq_date(body.get("date")) or (dq_info().get("xl_day", "") if upd else "")
        if not day:
            return h.send(400, {"error": "Excel qaysi kunning holati ekanini tanlang"})
        try:
            raw = base64.b64decode(str(body.get("file") or ""), validate=False)
        except Exception:
            return h.send(400, {"error": "Fayl o'qilmadi"})
        if not raw or len(raw) > 20 * 1024 * 1024:
            return h.send(400, {"error": "Excel faylni tanlang (20 MB gacha)"})
        label = str(body.get("label") or "").strip()[:60]
        try:
            return h.send(200, dq_import(raw, day, label, me, update=upd))
        except ValueError as e:
            return h.send(400, {"error": str(e)})
        except SalesDocError as e:
            return h.send(502, {"error": str(e)})
    if p == "/api/sdpaid/send":
        day = str(body.get("date") or now_local().date().isoformat())
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
            return h.send(400, {"error": "Sana noto'g'ri"})
        try:
            return h.send(*sd_paid_send(day))
        except (SalesDocError, TgError) as e:
            return h.send(502, {"error": str(e)})
    return TOPILMADI
