"""Mijozlar bo'limi so'rovlari (/api/mijozlar) — faqat ko'rish."""
from mijozlar.manba import excel, royxat
from umumiy.kirish import TOPILMADI


def get(h, p, qs, user):
    if p == "/api/mijozlar":
        return h.send(200, royxat(qs.get("fresh") == "1"))
    return TOPILMADI


def post(h, p, body, me):
    if p == "/api/mijozlar.xlsx":
        data = excel(body.get("mijozlar"))
        if data is None:
            return h.send(400, {"error": "Mijozlar ro'yxati topilmadi. Sahifani yangilab, qayta urinib ko'ring."})
        return h.send(200, data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                      {"Content-Disposition": 'attachment; filename="mijozlar.xlsx"', "Cache-Control": "no-store"})
    return TOPILMADI
