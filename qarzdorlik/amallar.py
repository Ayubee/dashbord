"""Mijozga o'zgartirish kiritish: javobgar, sana, izoh, qo'lda to'lov."""
import json
import threading
from datetime import date

from qarzdorlik.hisob import summa_oqi, TIYIN, tolov_xatosi
from qarzdorlik.hisobot import _money, SD_CUR_NAME
from qarzdorlik.manba import (
    _dq_date, _jkey, dq_agent_of, dq_ckey, dq_eff_jav, dq_fkey, DQ_HOLAT, dq_info, dq_jav_name, dq_meta, dq_person,
    DQ_SRC, firm_agents, FIRMS,
)
from umumiy.asos import db, fmt_time, now_local
from umumiy.excel import xlsx_bytes


def _dq_meta_upsert(c, ck, name, by, **f):
    """dq_meta'da faqat berilgan maydonlarni yangilaydi (qolganlari o'zgarmaydi)."""
    c.execute("INSERT OR IGNORE INTO dq_meta(ckey, name, javobgar, holat, promise, comment, agent) VALUES(?,?,'','','','','')",
              (ck, name[:200]))
    sets = ", ".join(f"{k}=?" for k in f)
    c.execute(f"UPDATE dq_meta SET {sets}, updated=?, by=? WHERE ckey=?", (*f.values(), fmt_time(now_local()), by, ck))


def dq_reassign(b, by):
    """Bir javobgar/agentning HAMMA mijozlarini boshqasiga o'tkazish (masalan, xodim ketganda)."""
    kind = b.get("by")
    if kind not in ("jav", "agent"):
        return 400, {"error": "Javobgar yoki agent tanlanmagan"}
    src, dst = " ".join(str(b.get("from") or "").split()), " ".join(str(b.get("to") or "").split())[:100]
    if not src:
        return 400, {"error": "Kimdan o'tkazilishi ko'rsatilmagan"}
    if not dst:
        return 400, {"error": "Kimga o'tkazilishini yozing"}
    none = src.startswith("—")                 # «— belgilanmagan / ko'rsatilmagan» guruhi
    meta, names, ags, fas = dq_meta(), {}, {}, {}
    fag = {f: firm_agents(f) for f in FIRMS}
    for r in db.q("SELECT ckey, client, agent, source FROM dq_base"):
        names.setdefault(r["ckey"], r["client"])
        fa = (fag.get(r["source"]) or {}).get(dq_fkey(r["client"])) or ""
        if fa:
            fas[r["ckey"]] = fa
        ags.setdefault(r["ckey"], set()).add(fa or r["agent"] or "")   # so'm va $ qarzida agent har xil bo'lishi mumkin
    if kind == "jav":
        dst = dq_jav_name(dst)
        cur = lambda ck: {dq_eff_jav(meta.get(ck), fas.get(ck, ""))}
    else:
        cur = lambda ck: {dq_agent_of(meta.get(ck), a) for a in ags[ck]}
    cks = [ck for ck in names if any((not v) if none else _jkey(v) == _jkey(src) for v in cur(ck))]
    if kind == "agent" and isinstance(b.get("ckeys"), list):       # sahifada shu agentda turganlari (agent — yukdagi agent bo'yicha)
        tan = {str(x) for x in b["ckeys"]}
        cks = [ck for ck in names if ck in tan]
    if not cks:
        return 404, {"error": "Bu guruhda mijoz topilmadi"}
    if not none and _jkey(src) == _jkey(dst):
        return 400, {"error": "Yangi nom eskisi bilan bir xil"}
    with db.lock:
        c = db.conn
        for ck in cks:
            _dq_meta_upsert(c, ck, names[ck], by, **({"javobgar": dst} if kind == "jav" else {"agent": dst}))
        c.commit()
    print(f"[qarzdorlik] {by}: {'javobgar' if kind == 'jav' else 'agent'} «{src}» → «{dst}» ({len(cks)} ta mijoz)", flush=True)
    return 200, {"ok": True, "n": len(cks), "to": dst}


def dq_group_xlsx(b):
    """Bitta javobgar/agent mijozlari — Excel. Jadval sahifada (joriy filtr, saralash, yashirilgan ustunlar bilan)
    tuziladi; server faqat .xlsx qilib beradi."""
    cols, rows, foot = b.get("cols"), b.get("rows"), b.get("foot") or []
    if not isinstance(cols, list) or not isinstance(rows, list) or not isinstance(foot, list) \
            or not 0 < len(cols) <= 30 or len(rows) > 20000 or len(foot) > 10:
        return None
    cc = []
    for c in cols:
        if not (isinstance(c, list) and len(c) == 3 and c[1] in ("s", "n", "m", "u", "d")):
            return None
        cc.append((str(c[0])[:60], c[1], max(4, min(int(c[2] or 12), 80))))

    def clean(r):
        if not isinstance(r, list):
            return None
        return [v if isinstance(v, (int, float)) and not isinstance(v, bool) else ("" if v is None else str(v)[:2000])
                for v in r[:len(cc)]]
    rr, ff = [clean(r) for r in rows], [clean(r) for r in foot]
    if any(r is None for r in rr + ff):
        return None
    name = " ".join(str(b.get("name") or "Qarzdorlik").split())[:31]
    return xlsx_bytes([(name, cc, rr, ff)])


def dq_meta_save(b, by, admin=True):
    """Mijoz ma'lumoti. Oddiy foydalanuvchi faqat izoh va beriladigan sanani o'zgartiradi — qolgani o'z holicha qoladi."""
    ck = dq_ckey(b.get("ckey") or b.get("client"))
    if not ck:
        return 400, {"error": "Mijoz ko'rsatilmagan"}
    holat = str(b.get("holat") or "")
    if holat and holat not in DQ_HOLAT:
        return 400, {"error": "Holat noto'g'ri"}
    promise = str(b.get("promise") or "").strip()
    if promise and not _dq_date(promise):
        return 400, {"error": "Beriladigan sana noto'g'ri"}
    f = {"javobgar": dq_jav_name(b.get("javobgar")), "holat": holat, "promise": promise,
         "comment": str(b.get("comment") or "").strip()[:2000]}
    if not admin:
        f = {k: f[k] for k in ("promise", "comment")}
    elif "agent" in b:     # bo'sh — SalesDoc/Excel'dagi agentga qaytadi
        ag = " ".join(str(b.get("agent") or "").split())[:100]
        f["agent"] = "" if _jkey(dq_person(ag)) == _jkey(dq_person(b.get("agent0"))) else ag
    with db.lock:
        _dq_meta_upsert(db.conn, ck, str(b.get("client") or ""), by, **f)
        db.conn.commit()
    return 200, {"ok": True}


def dq_meta_bulk(b, by):
    """Belgilangan bir nechta mijozga bir yo'la «Beriladigan sana» va/yoki izoh.
    Berilmagan maydon o'zgarmaydi; izoh «add» bo'lsa — eskisi o'chmaydi, oxiriga qo'shiladi."""
    items = b.get("clients")
    if not isinstance(items, list) or not items:
        return 400, {"error": "Mijoz belgilanmagan"}
    if len(items) > 5000:
        return 400, {"error": "Juda ko'p mijoz"}
    cl = {}
    for it in items:
        it = it if isinstance(it, dict) else {}
        ck = dq_ckey(it.get("ckey") or it.get("client"))
        if ck:
            cl.setdefault(ck, str(it.get("client") or ""))
    if not cl:
        return 400, {"error": "Mijoz belgilanmagan"}
    f = {}
    if "promise" in b:
        promise = str(b.get("promise") or "").strip()
        if promise:
            try:
                date.fromisoformat(_dq_date(promise))
            except ValueError:
                return 400, {"error": "Beriladigan sana noto'g'ri"}
        f["promise"] = promise
    com, mode = str(b.get("comment") or "").strip()[:2000], b.get("comment_mode") or "add"
    if mode not in ("add", "set", "clear"):
        return 400, {"error": "Izoh rejimi noto'g'ri"}
    if mode == "clear":
        com = ""
    elif not com:
        mode = ""
    if not f and not mode:
        return 400, {"error": "Beriladigan sana yoki izohni kiriting"}
    with db.lock:
        c = db.conn
        old = {r["ckey"]: r["comment"] or "" for r in c.execute("SELECT ckey, comment FROM dq_meta").fetchall()}
        for ck, name in cl.items():
            g = dict(f)
            if mode == "add":
                o = old.get(ck, "")
                g["comment"] = o if com in o else ((o + "\n" + com) if o else com)[-2000:]
            elif mode:
                g["comment"] = com
            _dq_meta_upsert(c, ck, name, by, **g)
        c.commit()
    print(f"[qarzdorlik] {by}: {len(cl)} ta mijozga birdaniga" + (f" sana «{f['promise'] or 'o‘chirildi'}»" if f else "")
          + (f" izoh ({mode})" if mode else ""), flush=True)
    return 200, {"ok": True, "n": len(cl)}


PAY_LOCK = threading.Lock()
PAY_RID = {}          # so'rov belgisi → javob: tugma ikki marta bosilsa yoki tarmoq qayta yuborsa, to'lov bitta yoziladi


def dq_pay_add(b, by):
    ck, src, cur = dq_ckey(b.get("ckey")), str(b.get("source") or ""), str(b.get("currency") or "")
    if not ck or src not in DQ_SRC or src == "salesdoc" or cur not in SD_CUR_NAME:
        return 400, {"error": "SalesDoc qarzlari SalesDoc'ning o'zidan hisoblanadi — qo'lda faqat qo'lda yuritiladigan qarzga kiritiladi"}
    now = now_local()
    amt, day = summa_oqi(b.get("amount"), cur), _dq_date(b.get("date"))
    if b.get("date") and not day:
        return 400, {"error": "Sana noto'g'ri"}
    day, rid = day or now.date().isoformat(), str(b.get("rid") or "")[:64]
    with PAY_LOCK:
        if rid and rid in PAY_RID:
            return 200, PAY_RID[rid]
        base = db.q("SELECT SUM(amount) AS s FROM dq_base WHERE ckey=? AND source=? AND currency=?", (ck, src, cur))[0]["s"]
        if base is None:
            return 404, {"error": "Bu mijozning qo'lda yuritiladigan qarzi yo'q"}
        start = dq_info().get("base_day") or ""
        paid = db.q("SELECT SUM(amount) AS s FROM dq_pay WHERE ckey=? AND source=? AND currency=? AND date>=?",
                    (ck, src, cur, start))[0]["s"] or 0.0
        left = round(max(base - paid, 0.0), 2)
        err, over = tolov_xatosi(amt, left, day, now.date().isoformat(), start)
        if err:
            return 400, {"error": err}
        if over > TIYIN and b.get("ortiqcha") is not True:
            return 409, {"error": f"Qoldiq {_money(left, cur)}. Kiritilgan summa undan {_money(over, cur)} ko'p.", "ortiqcha": over}
        pid = db.x("INSERT INTO dq_pay(ckey, source, currency, date, amount, note, by, at) VALUES(?,?,?,?,?,?,?,?)",
                   (ck, src, cur, day, amt, str(b.get("note") or "").strip()[:500], by, fmt_time(now)))
        res = {"ok": True, "id": pid, "qoldi": round(max(left - amt, 0.0), 2), "ortiqcha": over}
        if rid:
            PAY_RID[rid] = res
            while len(PAY_RID) > 500:
                PAY_RID.pop(next(iter(PAY_RID)))
    return 200, res


def _pay_jurnal():
    try:
        return json.loads(dq_info().get("pay_del") or "[]")
    except ValueError:
        return []


def dq_history(ck):
    ck = dq_ckey(ck)
    return {"pays": db.q("SELECT id, source, currency, date, amount, note, by, at FROM dq_pay WHERE ckey=? ORDER BY date DESC, id DESC", (ck,)),
            "base": db.q("SELECT source, currency, odate, amount FROM dq_base WHERE ckey=? ORDER BY odate", (ck,)),
            "ochirilgan": [x for x in reversed(_pay_jurnal()) if x["ckey"] == ck]}


def dq_pay_del(b, by):
    """To'lov yozuvini o'chirish. Kim, qachon va qanday yozuvni o'chirgani saqlanib qoladi."""
    try:
        pid = int(b.get("id") or 0)
    except (TypeError, ValueError):
        pid = 0
    with PAY_LOCK:
        r = db.q("SELECT * FROM dq_pay WHERE id=?", (pid,))
        if not r:
            return 404, {"error": "Topilmadi"}
        log = _pay_jurnal() + [{**r[0], "del_by": by, "del_at": fmt_time(now_local())}]
        with db.lock:              # jurnal va o'chirish — birga
            c = db.conn
            c.execute("INSERT OR REPLACE INTO dq_info(k, v) VALUES('pay_del', ?)", (json.dumps(log[-2000:], ensure_ascii=False),))
            c.execute("DELETE FROM dq_pay WHERE id=?", (pid,))
            c.commit()
    return 200, {"ok": True}
