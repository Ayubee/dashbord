"""Mijozlar bo'limi so'rovlari (/api/mijozlar) — faqat ko'rish."""
from mijozlar.manba import royxat
from umumiy.kirish import TOPILMADI


def get(h, p, qs, user):
    if p == "/api/mijozlar":
        return h.send(200, royxat(qs.get("fresh") == "1"))
    return TOPILMADI
