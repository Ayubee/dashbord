"""Qarzning sof hisob-kitobi: bazaga va tarmoqqa murojaat qilmaydi (testlar: tests/test_qarz_hisob.py)."""
import re

TIYIN = 0.005          # shundan kichik farq — yaxlitlash, qarz emas


def kechsiz_summa(jami, idlar, kech_idlar, kech_summa, nusxada):
    """O'tgan kun hisobida bitta kalitdagi (mijoz + valyuta + yuk sanasi) yuklar summasi — keyin kiritilganlarisiz.
    jami — hozirgi ro'yxatdagi summa; idlar — [[buyurtma ID, summa]] (eski ro'yxatda bo'lmasligi mumkin);
    kech_idlar / kech_summa — o'sha kundan keyin kiritilganlari; nusxada — o'sha kungacha nusxalarda ko'rilgan yuklar summasi.
    O'sha kuni haqiqatan bor bo'lgan yuk hech qachon ayirilmaydi."""
    if idlar and abs(sum(s for _, s in idlar) - jami) < 0.02:
        return round(sum(s for i, s in idlar if str(i) not in kech_idlar), 2)
    return round(max(jami - kech_summa, min(nusxada, jami), 0.0), 2)


def kech_kalitlar(oldin, keyin):
    """O'sha kungacha hech bir nusxada ko'rinmagan, lekin keyin qarzi paydo bo'lgan yuklar: tizimga keyin kiritilgan.
    Ular o'sha kuni «to'landi» bo'lib ko'rinmasligi kerak."""
    return set(keyin) - set(oldin)


def balans_boyicha(yuklar, balans):
    """Vozvrat yoki to'lov yukka bog'lanmay mijoz balansiga tushgan bo'lsa, yuk «ochiq» turaveradi, lekin qarz yo'q.
    yuklar — [(yuk, mijoz ID, valyuta, sana, qarz)]; balans — {(mijoz ID, valyuta): haqiqiy qarzi} (ro'yxatda yo'q — 0).
    Natija: {yuk: qolgan qarzi} — faqat o'zgarganlari; ortiqchasi eng eski yukdan ayiriladi. Balanslar ro'yxati chala
    ko'rinsa (juda ko'p qarzdor unda yo'q) — ishonilmaydi: None."""
    g = {}
    for y in yuklar:
        if y[4] > TIYIN:
            g.setdefault((y[1], y[2]), []).append(y)
    if g and max(balans.values(), default=0.0) <= TIYIN or \
            sum(1 for k in g if balans.get(k, 0.0) <= TIYIN) > max(3, len(g) * 0.05):
        return None
    out = {}
    for k, ys in g.items():
        ortiq = sum(y[4] for y in ys) - max(balans.get(k, 0.0), 0.0)
        for y in sorted(ys, key=lambda y: (y[3], str(y[0]))):
            if ortiq < 0.02:
                break
            t = min(y[4], ortiq)
            out[y[0]] = round(y[4] - t, 2)
            ortiq -= t
    return out


def boshlangich_nusxa(d1, d2, kunlar):
    """Davr boshi uchun nusxa: d1 kunining o'zi, bo'lmasa — davr ichidagi eng birinchisi, u ham bo'lmasa — None."""
    k = [x for x in kunlar if d1 <= x <= d2]
    return min(k) if k else None


def nom_boshi(kalit, kalitlar):
    """Tizimda nomi qisqartirilgan yoki uzaytirilgan mijoz: bir nomning boshi ikkinchisi bilan bir xil (kamida 8 belgi).
    Faqat bitta mos kelsa qaytadi, aks holda — None."""
    mos = {k for k in kalitlar if min(len(k), len(kalit)) >= 8 and (k.startswith(kalit) or kalit.startswith(k))}
    return mos.pop() if len(mos) == 1 else None


def qolda_hisob(boshlangich, tolovlar, d1, d2):
    """Qo'lda yuritiladigan qarz. tolovlar — [(sana, summa)]. Natija: (davr boshida, davr oxirida, ortiqcha to'lov)."""
    oldin = sum(a for d, a in tolovlar if d < d1)
    jami = sum(a for d, a in tolovlar if d <= d2)
    return max(boshlangich - oldin, 0.0), max(boshlangich - jami, 0.0), round(max(jami - boshlangich, 0.0), 2)


def uchirildi(boshlangich, davr_boshi, qoldi):
    """(davrda uchirilgani, boshidan beri uchirilgani) — manfiy bo'lmaydi."""
    return round(max(davr_boshi - qoldi, 0.0), 2), round(max(boshlangich - qoldi, 0.0), 2)


def ulush(summa, vazn, asosiy):
    """summa ni vaznlarga mutanosib bo'ladi: {kalit: qismi}, yig'indisi aynan summa. Vazn bo'lmasa — hammasi asosiyga."""
    v = {k: x for k, x in vazn.items() if x > TIYIN}
    jami = sum(v.values())
    if not v or summa <= TIYIN:
        return {asosiy: round(summa, 2)}
    out = {k: round(summa * x / jami, 2) for k, x in v.items()}
    katta = max(out, key=out.get)
    out[katta] = round(out[katta] + summa - sum(out.values()), 2)
    return out


def agentlarga(qoldi, davr_boshi, boshi, start, base, asosiy):
    """Bitta mijoz qarzini yuk agentlariga bo'ladi. qoldi — {agent: ochiq yuklari qoldig'i} (aniq); davr_boshi va boshi —
    {agent: davr boshidagi va boshlang'ich qarzi} — uchirilgani shularga qarab bo'linadi. start, base — mijozning jami.
    Natija: {agent: (base, start, left)} — har ustun yig'indisi mijoznikiga teng."""
    left = sum(qoldi.values())
    kam = lambda m, *ol: {a: x - sum(o.get(a, 0.0) for o in ol) for a, x in m.items()}
    bugun = ulush(max(start - left, 0.0), kam(davr_boshi, qoldi), asosiy)
    oldin = ulush(max(base - max(start, left), 0.0), kam(boshi, qoldi, bugun), asosiy)
    out = {}
    for a in {*qoldi, *bugun, *oldin}:
        s = qoldi.get(a, 0.0) + bugun.get(a, 0.0)
        out[a] = (round(s + oldin.get(a, 0.0), 2), round(s, 2), round(qoldi.get(a, 0.0), 2))
    return {a: x for a, x in out.items() if x[0] > TIYIN}


def tolov_xatosi(summa, qoldiq, sana, bugun, boshlangan):
    """Kiritilayotgan to'lovni tekshirish. (xato matni yoki None, ortiqcha summa)."""
    if not summa:
        return "Summani to'g'ri kiriting", 0
    if sana > bugun:
        return "Kelajakdagi sana bilan to'lov kiritib bo'lmaydi", 0
    if boshlangan and sana < boshlangan:
        return (f"To'lov sanasi {boshlangan[8:10]}.{boshlangan[5:7]}.{boshlangan[:4]} dan oldin bo'lmasin: undan oldingi "
                "to'lovlar boshlang'ich qarzda hisobga olingan"), 0
    return None, round(max(summa - qoldiq, 0.0), 2)


def summa_oqi(v, valyuta):
    """Qo'lda yozilgan summa: «200 000», «200,000», «1.250.000», «12,5», «1 250,75». Tushunarsiz yoki 0 — None."""
    s = re.sub(r"\s", "", str(v or ""))
    if re.fullmatch(r"\d{1,3}(,\d{3})+(\.\d{1,2})?", s):          # vergul — minglik
        s = s.replace(",", "")
    elif re.fullmatch(r"\d{1,3}(\.\d{3})+(,\d{1,2})?", s) and (valyuta == "uzs" or s.count(".") > 1 or "," in s):
        s = s.replace(".", "").replace(",", ".")                 # nuqta — minglik
    elif re.fullmatch(r"\d+,\d{1,2}", s):
        s = s.replace(",", ".")
    n = round(float(s), 2) if re.fullmatch(r"\d{1,15}(\.\d+)?", s) else 0
    return n if 0 < n < 1e13 else None
