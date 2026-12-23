"""Qarzdorlik Excel'ini yuklash."""
import re
from datetime import date, timedelta

from qarzdorlik.hisobot import _money, vd_sync_now
from qarzdorlik.manba import (
    _ddmm, _jkey, _next_day, _sd_cur, _sd_debt_rows, dq_alias_fix, DQ_ALIAS_TARGETS, dq_ckey, dq_fkey, DQ_HOLAT,
    dq_info, DQ_SRC, orders_save, SD_OPEN_CACHE,
)
from umumiy.asos import baza_nusxasi, db, fmt_time, now_local
from umumiy.excel import xlsx_read
from umumiy.salesdoc import _sd_date, _sd_num

DQ_COLS = {"client": ("название клиента", "клиент"), "agent": ("агент",), "holat": ("holati",), "javobgar": ("javobgar",),
           "promise": ("beriladigan sana",), "currency": ("способ оплаты",), "date": ("дата",),
           "amount": ("остаток долга",), "tel": ("номер телефона", "телефон"),
           "comment": ("izoh", "izohi", "izohlar", "comment", "комментарий", "коментарий", "примечание", "изох")}


def _xl_date(v):
    v = (v or "").strip()
    if re.fullmatch(r"\d{5}(\.\d+)?", v):
        return (date(1899, 12, 30) + timedelta(days=int(float(v)))).isoformat()
    m = re.fullmatch(r"(\d{2})[./](\d{2})[./](\d{4}).*", v)
    if m:
        return f"{m.group(3)}-{m.group(2)}-{m.group(1)}"
    return v if re.fullmatch(r"\d{4}-\d{2}-\d{2}", v) else ""


def dq_parse_excel(raw):
    """Qarzdorlik Excel'idan qatorlar: mijoz, agent, holat, javobgar, beriladigan sana, valyuta, sana, qoldiq."""
    sheets = xlsx_read(raw)
    best = None
    for nm, rows in sheets.items():
        for i, r in enumerate(rows[:10]):
            low = {c: v.lower().strip() for c, v in r.items()}
            m = {f: next((c for c, v in low.items() if v in keys), None) for f, keys in DQ_COLS.items()}
            if m["client"] and m["amount"] and m["currency"]:
                score = sum(1 for v in m.values() if v) + (5 if nm.lower() == "sales" else 0)
                if not best or score > best[0]:
                    best = (score, nm, i, m)
    if not best:
        raise ValueError("Excel'da «Название клиента», «Способ оплаты» va «Остаток долга» ustunlari bor varaq topilmadi")
    _, nm, hi, m = best
    out = []
    for r in sheets[nm][hi + 1:]:
        g = lambda f: r.get(m[f], "") if m[f] else ""
        try:
            amt = abs(float(g("amount").replace(" ", "").replace(",", ".")))
        except ValueError:
            continue
        if not g("client") or amt < 0.005:
            continue
        prom = g("promise")
        out.append({"client": g("client"), "agent": g("agent"), "holat": g("holat"), "javobgar": g("javobgar"),
                    "promise": _xl_date(prom), "promise_text": "" if _xl_date(prom) else prom, "comment": g("comment"),
                    "currency": _sd_cur(g("currency")), "odate": _xl_date(g("date")), "amount": amt, "tel": g("tel")})
    return nm, out


def _dq_meta_rows(rows):
    """Excel qatorlaridan mijoz bo'yicha: javobgar (eng ko'p yozilgani), holat, beriladigan sana, izoh."""
    meta, spell = {}, {}
    for r in rows:
        ck = dq_ckey(r["client"])
        mm = meta.setdefault(ck, {"name": r["client"], "jav": {}, "hol": {}, "prom": "", "txt": []})
        if r["javobgar"]:
            mm["jav"][r["javobgar"]] = mm["jav"].get(r["javobgar"], 0) + 1
            d = spell.setdefault(_jkey(r["javobgar"]), {})
            nm = " ".join(r["javobgar"].split())
            d[nm] = d.get(nm, 0) + 1
        if r["holat"] in DQ_HOLAT:
            mm["hol"][r["holat"]] = mm["hol"].get(r["holat"], 0) + 1
        mm["prom"] = mm["prom"] or r["promise"]
        for t in (r.get("comment") or "", r.get("promise_text") or ""):
            t = " ".join(t.split())
            if t and t not in mm["txt"]:
                mm["txt"].append(t)
    canon = {k: max(v, key=v.get) for k, v in spell.items()}
    return meta, canon


def _dq_meta_merge(c, meta, canon, now, by, holat, only=None):
    """Excel'dagi javobgar / beriladigan sana / izoh (va boshidan yuklashda holat) dashboard'ga o'tadi, lekin
    dashboard'da kiritilgani o'chmaydi:
    - Excel'da bo'sh katak hech narsani o'zgartirmaydi;
    - dashboard'dagi qiymat Excel'dagidan boshqacha bo'lsa — faqat Excel'da shu qiymat oxirgi yuklashdan beri
      o'zgargan bo'lsa almashadi (aks holda dashboard'da qo'lda kiritilgani qoladi);
    - izoh o'chirilmaydi: Excel'dagi yangi matn oxiriga qo'shiladi."""
    old_meta = {r["ckey"]: dict(r) for r in c.execute("SELECT * FROM dq_meta").fetchall()}
    ch = {"javobgar": 0, "holat": 0, "promise": 0, "comment": 0, "kept": 0}
    for ck, mm in meta.items():
        if only is not None and ck not in only:
            continue
        o = old_meta.get(ck) or {}
        xl = {"javobgar": canon[_jkey(max(mm["jav"], key=mm["jav"].get))] if mm["jav"] else "",
              "holat": max(mm["hol"], key=mm["hol"].get) if (holat and mm["hol"]) else "", "promise": mm["prom"]}
        new, last, kept = {}, {}, False
        for f, lc in (("javobgar", "xl_jav"), ("holat", "xl_hol"), ("promise", "xl_prom")):
            x, cur, prev = xl[f], o.get(f) or "", o.get(lc) or ""
            last[lc] = x or prev
            if not x or not cur or _jkey(x) == _jkey(cur):
                new[f] = x or cur
            elif prev and _jkey(x) != _jkey(prev):      # Excel'da o'zgartirilgan — Excel'niki
                new[f] = x
            else:                                       # Excel'da o'zgarmagan — dashboard'da kiritilgani qoladi
                new[f], kept = cur, True
        com = o.get("comment") or ""
        for t in mm["txt"]:
            if t not in com:
                com = (com + "\n" + t) if com else t
        new["comment"] = com
        diff = [f for f in new if _jkey(new[f]) != _jkey(o.get(f) or "")]
        for f in diff:
            ch[f] += 1
        ch["kept"] += kept
        if not o:
            c.execute("INSERT INTO dq_meta(ckey, name, javobgar, holat, promise, comment, updated, by, agent, xl_jav, xl_hol, xl_prom) "
                      "VALUES(?,?,?,?,?,?,?,?,'',?,?,?)", (ck, mm["name"], new["javobgar"], new["holat"], new["promise"],
                                                           new["comment"], now, by, last["xl_jav"], last["xl_hol"], last["xl_prom"]))
        else:
            c.execute("UPDATE dq_meta SET javobgar=?, holat=?, promise=?, comment=?, xl_jav=?, xl_hol=?, xl_prom=?"
                      + (", updated=?, by=?" if diff else "") + " WHERE ckey=?",
                      (new["javobgar"], new["holat"], new["promise"], new["comment"], last["xl_jav"], last["xl_hol"],
                       last["xl_prom"], *((now, by) if diff else ()), ck))
    return ch


def dq_import_meta(raw, by):
    """Yangilash: Excel'dan faqat javobgar, beriladigan sana va izoh olinadi. Qarz summalari, qatorlar, holat,
    uchirilgan summalar, to'lov va'dalari va kunlik nusxalar o'zgarmaydi."""
    info = dq_info()
    if not info.get("base_day"):
        raise ValueError("Hali boshlang'ich Excel yuklanmagan — avval «Boshidan yuklash» bilan yuklang")
    sheet, rows = dq_parse_excel(raw)
    if not rows:
        raise ValueError(f"«{sheet}» varag'ida qarz qatori topilmadi")
    known = {r["ckey"] for r in db.q("SELECT DISTINCT ckey FROM dq_base")}
    meta, canon = _dq_meta_rows(rows)
    now = fmt_time(now_local())
    with db.lock:
        c = db.conn
        ch = _dq_meta_merge(c, meta, canon, now, by, holat=False, only=known)
        c.execute("INSERT OR REPLACE INTO dq_info(k, v) VALUES('upd_at', ?)", (now,))
        c.execute("INSERT OR REPLACE INTO dq_info(k, v) VALUES('upd_by', ?)", (by,))
        c.commit()
    miss = [mm["name"] for ck, mm in meta.items() if ck not in known]
    return {"ok": True, "sheet": sheet, "rows": len(rows), "clients": len(meta) - len(miss), "sources": {},
            "odd": [], "odd_count": 0, "base_day": info["base_day"], "label": info.get("label") or "", "update": True,
            "changes": ch, "missing": miss[:30], "missing_count": len(miss)}


def dq_import(raw, xl_day, label, by, update=False):
    """Boshidan yuklash: Excel'ning sales varag'i — boshlang'ich qarz (xl_day kechqurungi holat; hisob ertasidan
    boshlanadi). Oldingi boshlang'ich holat va kunlik nusxalar o'chiriladi. Qo'lda kiritilgan uchirilgan summalar,
    to'lov va'dalari, izohlar va dashboard'da o'zgartirilgan javobgarlar O'CHIRILMAYDI (_dq_meta_merge).
    update=True — yangilash: Excel'dan faqat javobgar, beriladigan sana va izoh olinadi (dq_import_meta)."""
    if update:
        return dq_import_meta(raw, by)
    info = dq_info()
    sheet, rows = dq_parse_excel(raw)
    if not rows:
        raise ValueError(f"«{sheet}» varag'ida qarz qatori topilmadi")
    base_day = info["base_day"] if update else _next_day(xl_day)
    # yangilashda ilgari bor qator manbasini saqlaydi (SalesDoc javobi o'zgarsa ham tarix boshqa manbaga o'tib ketmasin)
    old_src = {(r["ckey"], r["currency"], r["odate"]): r["source"]
               for r in db.q("SELECT ckey, source, currency, odate FROM dq_base")} if update else {}
    all_keys, sd_names, sd_all = set(), set(), []
    for r in _sd_debt_rows(1, timeout=300):           # hamma buyurtmalar (yopilganlari ham) — qator SalesDoc'nikimi?
        ck = dq_ckey(r.get("client"))
        sd_names.add(ck)
        all_keys.add((ck, _sd_cur(r.get("currency")), _sd_date(r.get("date"))[:10]))
        sd_all.append((dq_fkey(r.get("client")), _sd_cur(r.get("currency")), _sd_date(r.get("date"))[:10],
                       abs(_sd_num(r.get("summa"))), " ".join(str(r.get("client") or "").split()),
                       " ".join(str(r.get("agent") or "").split()), r["id"]))
    orders_save("salesdoc", sd_all)
    base, meta, stat, odd = {}, {}, {}, []
    for r in rows:
        ck = dq_ckey(r["client"])
        k = (ck, r["currency"], r["odate"])
        ag = dq_ckey(r["agent"])
        src = old_src.get(k) or ("garnier" if ag in ("garnier", "garner") else "linko" if ag == "linko" else
                                 "salesdoc" if k in all_keys else "qolda")
        if src == "qolda" and ck in sd_names and ck not in DQ_ALIAS_TARGETS:
            odd.append(f"{r['client']} ({r['odate'] or 'sanasiz'}, {_money(r['amount'], r['currency'])})")
        st = stat.setdefault(DQ_SRC[src], {"rows": 0, "uzs": 0.0, "usd": 0.0})
        st["rows"] += 1
        st[r["currency"]] += r["amount"]
        x = base.setdefault((ck, src, r["currency"], r["odate"]),
                            {"client": r["client"], "agent": r["agent"], "tel": r["tel"], "amount": 0.0})
        x["amount"] += r["amount"]
        x["tel"] = x["tel"] or r["tel"]
        meta.setdefault(ck, 1)
    meta, canon = _dq_meta_rows(rows)
    now = fmt_time(now_local())
    label = label or f"{_ddmm(xl_day)} kechqurun (Excel)"
    old_base = {(r["ckey"], r["source"], r["currency"], r["odate"]): r["amount"] for r in db.q("SELECT * FROM dq_base")} \
        if update else {}
    old_meta = {r["ckey"]: r for r in db.q("SELECT * FROM dq_meta")}
    ch = {"added": 0, "removed": 0, "amount": 0, "javobgar": 0, "holat": 0, "promise": 0}
    if update:
        for k, x in base.items():
            if k not in old_base:
                ch["added"] += 1
            elif abs(old_base[k] - round(x["amount"], 2)) > 0.005:
                ch["amount"] += 1
        ch["removed"] = sum(1 for k in old_base if k not in base)
    if not update:
        baza_nusxasi("boshidan_yuklash")       # kunlik nusxalar o'chadi — oldin butun baza saqlab qo'yiladi
    with db.lock:
        c = db.conn
        sent = c.execute("SELECT sent FROM sd_debt_days WHERE date=?", (base_day,)).fetchone()
        c.execute("DELETE FROM dq_base")
        c.executemany("INSERT INTO dq_base(ckey, source, currency, odate, client, agent, tel, amount) VALUES(?,?,?,?,?,?,?,?)",
                      [(k[0], k[1], k[2], k[3], x["client"], x["agent"], x["tel"], round(x["amount"], 2))
                       for k, x in base.items()])
        if update:
            c.execute("UPDATE sd_debt_days SET rows=? WHERE date=?", (len(base), base_day))
            c.execute("INSERT OR REPLACE INTO dq_info(k, v) VALUES('upd_at', ?)", (now,))
            c.execute("INSERT OR REPLACE INTO dq_info(k, v) VALUES('upd_by', ?)", (by,))
        else:
            c.execute("DELETE FROM sd_debt_snap")       # eski boshlang'ich holatga tegishli nusxalar
            c.execute("DELETE FROM sd_debt_days")
            # boshlang'ich kun qatori: shu kuni nusxa olinmaydi (kun boshi holati — Excel), yuborilgan bo'lsa — belgisi qoladi
            c.execute("INSERT INTO sd_debt_days(date, taken, rows, sent) VALUES(?,?,?,?)",
                      (base_day, label, len(base), sent[0] if sent else None))
            # qo'lda kiritilgan uchirilgan summalar o'chirilmaydi (hisobga faqat yangi boshlang'ich kundan keyingilari kiradi)
            c.execute("DELETE FROM dq_info WHERE k IN ('upd_at', 'upd_by')")
            for k, v in (("base_day", base_day), ("xl_day", xl_day), ("label", label), ("sheet", sheet), ("at", now), ("by", by)):
                c.execute("INSERT OR REPLACE INTO dq_info(k, v) VALUES(?,?)", (k, v))
        _dq_meta_merge(c, meta, canon, now, by, holat=True)
        c.commit()
    SD_OPEN_CACHE.clear()
    try:
        dq_alias_fix()
    except Exception as e:          # SalesDoc javob bermasa — keyingi ochilishda qayta urinadi
        print(f"[qarzdorlik] dq_alias_fix: {e}", flush=True)
    vd_sync_now()
    return {"ok": True, "sheet": sheet, "rows": len(rows), "sources": stat, "clients": len(meta),
            "odd": odd[:30], "odd_count": len(odd), "base_day": base_day, "label": label,
            "update": update, "changes": ch if update else None}
