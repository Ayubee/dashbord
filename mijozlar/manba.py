"""Mijozlar ma'lumoti (telefon, manzil): SalesDoc, Garnier va Linko'dan faqat o'qiladi.

SalesDoc va Garnier — «Балансы клиентов» (/clients/transactions): u yerda faqat balansi 0 bo'lmagan mijozlar turadi.
Linko — «Клиенты» (app.linko.uz/#/shop): hamma mijozlar. Ro'yxat server xotirasida turadi, bazaga yozilmaydi."""
import html
import json
import re
import threading
import time
from urllib.parse import urlsplit

from qarzdorlik.manba import _firm_sd_get, _lk_get, firm_cfg, firm_on, SD_BALANS_PATH
from umumiy.asos import fmt_time, now_local
from umumiy.excel import xlsx_bytes
from umumiy.matn import _fmt_phone
from umumiy.salesdoc import SalesDocError, sd_cfg, sd_get

TIZIMLAR = {"salesdoc": "SalesDoc", "garnier": "Garnier", "linko": "Linko"}
SD_YOL = SD_BALANS_PATH
LK_YOL = "market/market/?show_balance=false&from_desktop=true&page_size=500"
YANGI = 3600            # soatda bir yangilanadi
QAYTA = 60              # xatodan keyin (va «Yangilash» bosilganda) shuncha soniyadan tez-tez so'ralmaydi
KESH = {}               # {tizim: {"kalit", "vaqt", "olindi", "rows"}}
XATO = {}               # {tizim: (kalit, vaqt, matn)}
QULF = {t: threading.Lock() for t in TIZIMLAR}


def _matn(v):
    return " ".join(html.unescape(re.sub(r"<[^>]*>", " ", str(v or ""))).replace("\\'", "'").split())


def _kalit(t):
    c = sd_cfg() if t == "salesdoc" else firm_cfg(t)
    return c["host"], c["username"]


def ulangan(t):
    return bool(sd_cfg()["username"]) if t == "salesdoc" else firm_on(t)


def sd_oqi(raw, nom):
    """Ustunlar: 0 — ID, 2 — nomi, 4 — yuridik nomi, 6 — hudud, 8 — manzil, 9 — telefon; oxiridan 3-si — agent(lar)
    (o'rtadagi balans ustunlari soni valyutalarga qarab o'zgaradi)."""
    try:
        data = json.loads(raw).get("data")
    except (ValueError, AttributeError):
        data = None
    if not isinstance(data, list) or any(not isinstance(r, list) or len(r) < 20 for r in data):
        raise SalesDocError(f"{nom} mijozlar ro'yxati tushunarsiz ko'rinishda keldi (sahifa tuzilishi o'zgargan bo'lishi mumkin).")
    return [{"id": str(r[0]), "nom": _matn(r[2]), "yur": _matn(r[4]), "tel": _fmt_phone(_matn(r[9])), "manzil": _matn(r[8]),
             "moljal": "", "hudud": _matn(r[6]), "agent": ", ".join(x for x in map(str.strip, _matn(r[-3]).split(",")) if x)}
            for r in data]


def _nomi(v, *maydon):
    return _matn(" ".join(str(v.get(m) or "") for m in maydon)) if isinstance(v, dict) else ""


def lk_oqi(rows):
    return [{"id": str(o.get("id") or ""), "nom": _matn(o.get("name")), "yur": "", "tel": _fmt_phone(_matn(o.get("phone"))),
             "manzil": _matn(o.get("address")), "moljal": _matn(o.get("guide")), "hudud": _nomi(o.get("border"), "title"),
             "agent": _nomi(o.get("responsible_agent"), "first_name", "second_name")}
            for o in rows if isinstance(o, dict)]


def _lk_hammasi():
    yol, out, n = LK_YOL, [], 0
    while yol:
        j = _lk_get("linko", yol, nima="mijozlar ro'yxatini")
        if not isinstance(j.get("results"), list):
            raise SalesDocError("Linko mijozlar ro'yxati tushunarsiz ko'rinishda keldi.")
        out += j["results"]
        n += 1
        if j.get("next") and n >= 200:
            raise SalesDocError("Linko mijozlar ro'yxati oxirigacha o'qilmadi.")
        u = urlsplit(str(j.get("next") or ""))
        yol = u.path.split("/api/v1/", 1)[-1] + f"?{u.query}" if j.get("next") else ""
    return lk_oqi(out)


def _ol(t):
    if t == "salesdoc":
        return sd_oqi(sd_get(SD_YOL, "mijozlar ro'yxatini", xhr=True), "SalesDoc")
    if t == "garnier":
        return sd_oqi(_firm_sd_get("garnier", SD_YOL, "mijozlar ro'yxatini", timeout=120), "Garnier")
    return _lk_hammasi()


def _bor(t):
    """Shu ulanish bilan olingan ro'yxat (login yoki server almashgan bo'lsa — yo'q)."""
    k = KESH.get(t)
    return k if k and k["kalit"] == _kalit(t) else None


def yangila(t, eskirgan=YANGI):
    """Ro'yxat eskirgan bo'lsa qayta oladi. Olib bo'lmasa oxirgi olingani qoladi, xato esa yoziladi."""
    with QULF[t]:
        kalit, k, x = _kalit(t), _bor(t), XATO.get(t)
        if k and time.time() - k["vaqt"] < eskirgan or x and x[0] == kalit and time.time() - x[1] < QAYTA:
            return
        try:
            rows = _ol(t)
            if not rows and k and k["rows"]:
                raise SalesDocError(f"{TIZIMLAR[t]} bo'sh ro'yxat berdi — oxirgi olingani ko'rsatilyapti.")
        except Exception as e:
            XATO[t] = (kalit, time.time(), str(e) if isinstance(e, SalesDocError)
                       else f"{TIZIMLAR[t]} mijozlar ro'yxati olinmadi ({type(e).__name__}).")
            return
        KESH[t] = {"kalit": kalit, "vaqt": time.time(), "olindi": fmt_time(now_local()), "rows": rows}
        XATO.pop(t, None)


def _birga(tizimlar, eskirgan, kut):
    ish = [threading.Thread(target=yangila, args=(t, eskirgan), daemon=True) for t in tizimlar]
    for i in ish:
        i.start()
    for i in ish if kut else []:
        i.join()


def royxat(yangi=False):
    """Hamma ulangan tizimdagi mijozlar. Bori darhol beriladi, eskirgani fonda yangilanadi; birinchi marta (yoki
    «Yangilash» bosilganda) javob kutiladi."""
    bor = [t for t in TIZIMLAR if ulangan(t)]
    if yangi:
        _birga(bor, QAYTA, True)
    else:
        _birga([t for t in bor if not _bor(t)], YANGI, True)
        _birga([t for t in bor if _bor(t) and time.time() - _bor(t)["vaqt"] >= YANGI], YANGI, False)
    rows, holat = [], []
    for t, nom in TIZIMLAR.items():
        k = _bor(t) if t in bor else None
        x = XATO.get(t) if t in bor else None
        rows += [{**r, "manba": t} for r in (k["rows"] if k else [])]
        holat.append({"manba": t, "nom": nom, "ulangan": t in bor, "soni": len(k["rows"]) if k else 0,
                      "olindi": k["olindi"] if k else None, "xato": x[2] if x and x[0] == _kalit(t) else None})
    rows.sort(key=lambda r: (r["nom"].lower(), r["manba"]))
    return {"rows": rows, "tizimlar": holat}


def excel(tanlangan):
    """Sahifada ko'rinib turgan mijozlar — Excel. tanlangan = [[tizim, mijoz ID]] ekrandagi tartibda; ma'lumotning o'zi
    server xotirasidagi ro'yxatdan olinadi."""
    if not isinstance(tanlangan, list) or len(tanlangan) > 100000:
        return None
    bor = {(r["manba"], r["id"]): r for r in royxat()["rows"]}
    rows = [bor[k] for k in (tuple(x) for x in tanlangan if isinstance(x, list) and len(x) == 2 and all(isinstance(v, str) for v in x)) if k in bor]
    if not rows:
        return None
    ustun = [("№", "n", 6), ("Mijoz", "s", 36), ("Yuridik nomi", "s", 28), ("Telefon", "s", 20), ("Manzil", "s", 50),
             ("Mo'ljal", "s", 28), ("Hudud", "s", 18), ("Agent", "s", 40), ("Manba", "s", 11)]
    return xlsx_bytes([("Mijozlar", ustun, [
        [i, r["nom"], r["yur"] if r["yur"] != r["nom"] else "", r["tel"], r["manzil"], r["moljal"], r["hudud"], r["agent"],
         TIZIMLAR[r["manba"]]] for i, r in enumerate(rows, 1)])])


class MijozIshchi(threading.Thread):
    """Sahifa tez ochilsin: ro'yxat server ishga tushganda va keyin soatda bir fonda olinadi."""
    daemon = True

    def run(self):
        time.sleep(60)          # avval qarzdorlik ma'lumoti olinsin
        while True:
            try:
                _birga([t for t in TIZIMLAR if ulangan(t)], YANGI, True)
            except Exception as e:
                print(f"[mijozlar] {e}", flush=True)
            time.sleep(300)
