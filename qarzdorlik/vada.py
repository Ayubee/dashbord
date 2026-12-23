"""To'lov va'dasi (faqat admin)."""
import re
from datetime import date

from qarzdorlik.manba import _ddmm, dq_ckey, DQ_SRC
from umumiy.asos import db, fmt_time, now_local


# --- To'lov va'dasi: mijoz qachon pul berishga va'da qilgani. FAQAT ADMIN ko'radi va o'zgartiradi.
# Bitta mijozda (manba + mijoz kaliti) bitta va'da. Har o'zgarish jurnalga yoziladi.
VD_BAD_DATE = "Sanani to'g'ri kiriting (kun, oy, yil)"
VD_SYSTEM = "tizim"


def vd_list():
    return db.q("SELECT manba, ckey, mijoz, sana, izoh, kim, qachon FROM mijoz_vadalari ORDER BY sana, mijoz")


def vd_map():
    return {(r["manba"], r["ckey"]): r for r in vd_list()}


def _vd_val(sana, izoh):
    if not sana:
        return ""
    return _ddmm(sana) + (f" ({izoh})" if izoh else "")


def _vd_log(c, manba, ckey, mijoz, kim, eski, yangi):
    c.execute("INSERT INTO mijoz_vadalari_jurnal(manba, ckey, mijoz, kim, qachon, eski, yangi) VALUES(?,?,?,?,?,?,?)",
              (manba, ckey, mijoz, kim, fmt_time(now_local()), eski, yangi))


def vd_valid_date(v):
    """Haqiqiy sana (YYYY-MM-DD), yili 2020–2100. Noto'g'ri bo'lsa — None."""
    v = str(v or "").strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
        return None
    try:
        d = date.fromisoformat(v)
    except ValueError:
        return None
    return v if 2020 <= d.year <= 2100 else None


def vd_save(b, by):
    """Sana va izohni saqlash; sana bo'sh bo'lsa — va'da o'chiriladi."""
    manba, ck = str(b.get("manba") or b.get("source") or ""), dq_ckey(b.get("ckey") or b.get("client"))
    if manba not in DQ_SRC or not ck:
        return 400, {"error": "Mijoz ko'rsatilmagan"}
    raw = str(b.get("sana") or "").strip()
    izoh = str(b.get("izoh") or "").replace("\r", "").strip()[:500]
    sana = vd_valid_date(raw) if raw else ""
    if sana is None:
        return 400, {"error": VD_BAD_DATE}
    with db.lock:
        c = db.conn
        old = c.execute("SELECT mijoz, sana, izoh FROM mijoz_vadalari WHERE manba=? AND ckey=?", (manba, ck)).fetchone()
        if sana:
            cl = c.execute("SELECT client FROM dq_base WHERE ckey=? AND source=? LIMIT 1", (ck, manba)).fetchone()
            if not cl:
                return 404, {"error": "Bu mijoz qarzlar ro'yxatida yo'q"}
            mijoz = cl[0]
        else:
            mijoz = old[0] if old else str(b.get("client") or "")[:200]
        eski = _vd_val(old[1], old[2]) if old else ""
        yangi = _vd_val(sana, izoh)
        if eski == yangi:
            sana = None
        elif sana:
            c.execute("INSERT OR REPLACE INTO mijoz_vadalari(manba, ckey, mijoz, sana, izoh, kim, qachon) VALUES(?,?,?,?,?,?,?)",
                      (manba, ck, mijoz, sana, izoh, by, fmt_time(now_local())))
        else:
            c.execute("DELETE FROM mijoz_vadalari WHERE manba=? AND ckey=?", (manba, ck))
        if sana is not None:
            _vd_log(c, manba, ck, mijoz, by, eski, yangi)
            c.commit()
    return 200, {"ok": True, "changed": sana is not None, "vadalar": vd_list()}


def vd_journal(manba, ckey, limit=30):
    return db.q("SELECT kim, qachon, eski, yangi FROM mijoz_vadalari_jurnal WHERE manba=? AND ckey=? ORDER BY id DESC LIMIT ?",
                (manba, dq_ckey(ckey), limit))


def vd_sync(clients):
    """Har sinxronlashdan (qarzlar yangilangandan) keyin: qarzi to'liq yopilgan yoki ro'yxatdan chiqqan mijozning va'dasi
    o'chadi; mijoz kaliti (manba) o'zgargan, lekin shu nomli yagona mijoz bor bo'lsa — va'da o'sha mijozga ko'chadi.
    Xato bo'lsa ham sinxronlash to'xtamaydi (faqat yozib qo'yiladi)."""
    try:
        left, names = {}, {}
        for c in clients:
            k = (c["source"], c["ckey"])
            left[k] = left.get(k, 0.0) + max(float(c.get("left") or 0), 0.0)
            names.setdefault(c["ckey"], set()).add(k)
            names.setdefault(dq_ckey(c.get("client")), set()).add(k)
        with db.lock:
            con = db.conn
            rows = con.execute("SELECT manba, ckey, mijoz, sana, izoh FROM mijoz_vadalari").fetchall()
            taken = {(r[0], r[1]) for r in rows}
            changed = False
            for manba, ck, mijoz, sana, izoh in rows:
                k = (manba, ck)
                if k not in left:
                    cand = (names.get(ck, set()) | names.get(dq_ckey(mijoz), set())) - taken
                    if len(cand) == 1:
                        nk = next(iter(cand))
                        nm = next((c["client"] for c in clients if (c["source"], c["ckey"]) == nk), mijoz)
                        con.execute("UPDATE mijoz_vadalari SET manba=?, ckey=?, mijoz=? WHERE manba=? AND ckey=?",
                                    (nk[0], nk[1], nm, manba, ck))
                        val = _vd_val(sana, izoh)
                        _vd_log(con, manba, ck, mijoz, VD_SYSTEM, val, f"{val} → {DQ_SRC.get(nk[0], nk[0])}: {nm}")
                        _vd_log(con, nk[0], nk[1], nm, VD_SYSTEM, f"{DQ_SRC.get(manba, manba)}: {mijoz}", val)
                        taken.discard(k)
                        taken.add(nk)
                        k, ck, manba, mijoz, changed = nk, nk[1], nk[0], nm, True
                    elif cand:
                        continue        # bir nechta o'xshash mijoz — o'zi tanlamaymiz
                if left.get(k, 0.0) < 0.005:
                    con.execute("DELETE FROM mijoz_vadalari WHERE manba=? AND ckey=?", (manba, ck))
                    _vd_log(con, manba, ck, mijoz, VD_SYSTEM + " (qarz yopildi)", _vd_val(sana, izoh), "")
                    taken.discard(k)
                    changed = True
            if changed:
                con.commit()
    except Exception as e:
        print(f"[to'lov va'dasi] sinxronlashdan keyingi tekshiruv xatosi: {e}", flush=True)
