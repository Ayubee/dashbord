"""Davomatning sof hisob-kitobi: bazaga va sozlamalarga murojaat qilmaydi (testlar: tests/test_davomat_hisob.py)."""
from datetime import datetime, timedelta


def daqiqa(hhmm):
    h, m = str(hhmm).split(":")[:2]
    return int(h) * 60 + int(m)


def kun_hisobi(evs, sana, hozir, ish_boshi, dam_kuni, eng_uzun_smena_sek):
    """Bir xodimning bir ish kuni. evs — vaqt bo'yicha, har birida "time" va "kind" (in / out / repeat).
    Hamma o'tishi «hisobga olinmasin» bo'lsa — None (kelgan hisoblanmaydi).
    no_in  — kelishi belgilanmagan (faqat «Ketdi» bor): kechikish hisoblanmaydi;
    no_out — ketishi belgilanmagan: oxirgi kirishdan keyingi vaqt noma'lum va ishlagan vaqtga qo'shilmaydi."""
    real = [e for e in evs if e["kind"] != "repeat"]
    if not real:
        return None
    vaqt = lambda e: datetime.fromisoformat(e["time"])
    ins, outs = [e for e in real if e["kind"] == "in"], [e for e in real if e["kind"] == "out"]
    sek, kirdi = 0.0, None
    for e in real:
        if e["kind"] == "in" and kirdi is None:
            kirdi = vaqt(e)
        elif e["kind"] == "out" and kirdi is not None:
            sek += (vaqt(e) - kirdi).total_seconds()
            kirdi = None
    # hali ishda: bugun kelgan, yoki kecha kelgan-u tungi smena hali tugamagan
    bugun, kecha = hozir.strftime("%Y-%m-%d"), (hozir - timedelta(days=1)).strftime("%Y-%m-%d")
    ishda = real[-1]["kind"] == "in" and (
        sana == bugun or (sana == kecha and (hozir - vaqt(real[-1])).total_seconds() <= eng_uzun_smena_sek))
    if kirdi is not None and ishda:
        sek += max(0, (hozir - kirdi).total_seconds())
    kech = max(0, daqiqa(ins[0]["time"][11:16]) - daqiqa(ish_boshi)) if ins and not dam_kuni else 0
    return {"first": ins[0] if ins else None, "last": outs[-1] if outs else None, "inside": ishda,
            "worked_min": int(sek // 60), "late_min": kech, "no_in": not ins, "no_out": kirdi is not None and not ishda}


def davomat_foizi(ish_kunlari, kelgan):
    """Ish kunlarining necha foizida kelgan (dam olish kunidagi kelishlar kirmaydi). Ish kuni bo'lmasa — None."""
    return round(kelgan / ish_kunlari * 100) if ish_kunlari else None


def boshlangan_kun(qoshilgan, birinchi_otish):
    """Xodim shu kundan boshlab kutiladi: ro'yxatga qo'shilgan kuni yoki undan oldingi birinchi o'tishi."""
    k = [x[:10] for x in (qoshilgan, birinchi_otish) if x]
    return min(k) if k else ""


def kelmagan_holati(belgi, bugunmi):
    """Kelmagan odamning holati: excused / unexcused — belgilangan; pending — bugun, kun hali tugamagan; absent — kelmadi."""
    if belgi:
        return belgi["kind"]
    return "pending" if bugunmi else "absent"
