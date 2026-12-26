"""Qarz hisobi: davr hisoboti, kirim, ro'yxat, Excel va Telegram hisoboti."""
import html
import json
import re
from datetime import date, timedelta

from qarzdorlik.hisob import agentlarga, boshlangich_nusxa, kech_kalitlar, kechsiz_summa, nom_boshi, qolda_hisob, TIYIN, uchirildi, ulush
from qarzdorlik.manba import (
    _add_days, _ddmm, _dq_date, _dq_load_index, _dq_loads, _firm_by_client, _firm_snap, _jkey, _sd_by_okey,
    _sd_snap, dq_agent_of, dq_alias_fix, DQ_ALIAS_TARGETS, DQ_BG, dq_ckey, dq_eff_jav, dq_fkey, DQ_HOLAT, dq_info,
    dq_is_staff, DQ_MATCH_DAYS, dq_meta, DQ_NONE, DQ_OLD_FROM, DQ_OLD_SKIP_AGENTS, DQ_OWN_SHOPS, DQ_PERIODS,
    dq_person, DQ_SRC, firm_agents, FIRM_CACHE, firm_known, firm_on, firm_open, firm_open_meta, firm_open_view,
    firm_public, FIRMS, orders_all, orders_index, SD_OPEN_CACHE, sd_open_debts, sd_open_view, sd_payments,
)
from qarzdorlik.vada import vd_list, vd_sync
from umumiy.asos import CFG, db, fmt_time, now_local, save_config
from umumiy.excel import xlsx_bytes
from umumiy.salesdoc import SalesDocError, sd_cfg
from umumiy.telegram import tg_cfg, tg_send_doc


def sd_paid_report(d1, d2, live_age=0, view=False):
    """Excel qatorlari bo'yicha hisobot. Har mijoz (+valyuta, manba): base — boshlang'ich qarz (Excel), start — davr
    boshida qolgani, paid — davrda uchirilgani, left — davr oxirida qolgani, total — Excel'dan beri jami uchirilgani.
    (natija, None) yoki (None, xato_matni)."""
    try:
        dq_alias_fix()
    except SalesDocError:
        pass
    info = dq_info()
    base_day = info.get("base_day")
    if not base_day:
        return None, "Boshlang'ich holat yo'q — Qarzdorlik sahifasida «Excel'dan yuklash» orqali qarzdorlik Excel'ini yuklang."
    today = now_local().date().isoformat()
    if d2 < base_day:
        return None, f"Hisob {_ddmm(base_day)} dan boshlanadi (Excel — {info.get('label') or ''})."
    d1, notes = max(d1, base_day), []
    davr = []              # davr boshi haqida ogohlantirish (ma'lumot eskirgani emas — «notes»dan alohida)
    if d1 == base_day:
        s_open, s_rows, start_at = None, None, info.get("label") or ""
    else:
        r = db.q("SELECT taken FROM sd_debt_days WHERE date=?", (d1,))
        if not r:
            return None, f"{_ddmm(d1)} uchun kun boshi nusxasi yo'q (dashboard o'sha kuni o'chiq bo'lgan bo'lishi mumkin)."
        s_rows = _sd_snap(d1)
        s_open, start_at = _sd_open_by_key(s_rows), r[0]["taken"]
    if d2 >= today:
        if view:
            e_rows, end_at, warn = sd_open_view(live_age)
            if warn:
                notes.append(warn)
        else:
            e_rows, end_at = sd_open_debts(live_age), fmt_time(now_local())
    else:
        # kun oxiri — faqat aynan keyingi kun boshidagi nusxa (keyinroq kunniki shu kun nomi bilan ko'rsatilmaydi)
        nxt = db.q("SELECT date, taken FROM sd_debt_days WHERE date=?", (_add_days(d2, 1),))
        if not nxt:
            return None, (f"{_ddmm(d2)} kun oxiri nusxasi hali olinmagan (00:05 dan keyin olinadi)." if _add_days(d2, 1) == today
                          else f"{_ddmm(d2)} kuni uchun nusxa yo'q (dashboard o'sha kuni o'chiq bo'lgan bo'lishi mumkin).")
        if nxt[0]["taken"][11:16] > "06:00":
            notes.append(f"{_ddmm(d2)} kun oxiri nusxasi kech olingan: {_ddmm(nxt[0]['taken'][:10])} {nxt[0]['taken'][11:16]} holati")
        e_rows, end_at = _sd_snap(nxt[0]["date"]), nxt[0]["taken"]
        lv = (SD_OPEN_CACHE.get("v") or (0, {}))[1]
        for oid, r in e_rows.items():       # eski nusxalarda muddat saqlanmagan — hozirgi ro'yxatdan
            if not r.get("srok") and oid in lv:
                r["srok"] = lv[oid].get("srok") or ""
    e_open, e_srok = _sd_open_by_key(e_rows), _sd_srok_by_key(e_rows)
    meta = dq_meta()
    pays = {}
    for p in db.q("SELECT ckey, source, currency, date, amount FROM dq_pay WHERE date>=?", (base_day,)):
        pays.setdefault((p["ckey"], p["currency"], p["source"]), []).append((p["date"], p["amount"]))
    clients, xrows = {}, {}
    sana_n, xl_sum = {}, {}       # SalesDoc, (mijoz, valyuta, yuk sanasi): Excel qatorlarida sanalgani [davr boshi, qoldi]; Excel summasi
    ag_base = {}                  # {qator kaliti: {agent: boshlang'ich qarzi}}
    xl_day = info.get("xl_day") or base_day
    for b in db.q("SELECT * FROM dq_base"):
        if b["source"] == "salesdoc" and b["ckey"] in DQ_ALIAS_TARGETS and (b["odate"] or "") > xl_day:
            continue        # Excel kunidan keyingi yuk pastda «yangi yuk» bo'lib qo'shiladi — ikki marta sanalmasin
        k = (b["ckey"], b["currency"], b["source"])
        if k not in clients:
            m = meta.get(b["ckey"]) or {}
            clients[k] = {"ckey": b["ckey"], "client": b["client"], "currency": b["currency"], "source": b["source"],
                          "tel": b["tel"] or "", "agent": dq_agent_of(m, b["agent"]), "agent0": b["agent"] or "",
                          "javobgar": dq_person(m.get("javobgar")) or DQ_NONE, "holat": m.get("holat") or "",
                          "promise": m.get("promise") or "", "comment": m.get("comment") or "",
                          "staff": dq_is_staff(b["client"], m.get("javobgar"), dq_agent_of(m, b["agent"])),
                          "base": 0.0, "start": 0.0, "left": 0.0, "orders": 0, "odates": [], "odates_all": [], "srok": "",
                          "sync": False, "sync_src": "", "nomlar": []}
        c = clients[k]
        if b["client"] not in c["nomlar"]:
            c["nomlar"].append(b["client"])
        c["tel"] = c["tel"] or b["tel"] or ""
        c["base"] += b["amount"]
        c["orders"] += 1
        c["odates_all"].append(b["odate"])
        xrows.setdefault(k, []).append((b["odate"] or "", b["amount"]))
        if b["source"] == "salesdoc":
            ok = (b["ckey"], b["currency"], b["odate"])
            st = b["amount"] if s_open is None else min(s_open.get(ok, 0.0), b["amount"])
            c["start"] += st
            lf = min(e_open.get(ok, 0.0), b["amount"])
            c["left"] += lf
            fo = (dq_fkey(b["client"]), b["currency"], b["odate"] or "")
            x = sana_n.setdefault(fo, [0.0, 0.0])
            x[0], x[1] = x[0] + st, x[1] + lf
            xl_sum[fo] = xl_sum.get(fo, 0.0) + b["amount"]
            _qosh(ag_base, k, dq_person(b["agent"]), b["amount"])
            if lf > 0.005:
                c["odates"].append(b["odate"])
                sr = e_srok.get(ok, "")
                if sr and (not c["srok"] or sr < c["srok"]):
                    c["srok"] = sr
        elif b["odate"]:
            c["odates"].append(b["odate"])
    # Garnier/Linko ulangan bo'lsa — o'sha tizimdagi qarz bo'yicha (davr oxiri: jonli yoki keyingi kun nusxasi;
    # davr boshi: Excel kuni bo'lsa — Excel summasi, kun nusxasi bo'lsa — o'sha, bo'lmasa — davrda uchgani 0)
    fsync = {}
    for f in FIRMS:
        known = firm_known(f) if firm_on(f) else set()
        if not known:
            continue
        if d2 >= today:
            e = firm_open_view(f, live_age) if view else firm_open(f, live_age)
        else:
            nx = db.q("SELECT date FROM sd_firm_days WHERE firm=? AND date>? ORDER BY date LIMIT 1", (f, d2))
            e = _firm_snap(f, nx[0]["date"]) if nx else None
            if not nx:
                notes.append(f"{FIRMS[f]['name']}: {_ddmm(d2)} uchun nusxa yo'q — Excel summasi ko'rsatildi")
            elif nx[0]["date"] != _add_days(d2, 1):
                notes.append(f"{FIRMS[f]['name']}: {_ddmm(d2)} nusxasi yo'q — {_ddmm(nx[0]['date'])} boshidagi holat ko'rsatildi")
        if e is None:
            continue
        s_raw = None
        if d1 != base_day:
            b1 = boshlangich_nusxa(d1, d2, [r["date"] for r in db.q("SELECT date FROM sd_firm_days WHERE firm=?", (f,))])
            s_raw = _firm_snap(f, b1) if b1 else "left"
            if not b1:
                davr.append(f"{FIRMS[f]['name']}: bu davr uchun kun boshi nusxasi yo'q — uchirilgani noma'lum, 0 ko'rsatildi")
            elif b1 != d1:
                davr.append(f"{FIRMS[f]['name']}: {_ddmm(d1)} nusxasi yo'q — uchirilgani {_ddmm(b1)} dan hisoblandi")
        s = _firm_by_client(s_raw, xl_day) if isinstance(s_raw, dict) else s_raw
        fsync[f] = (known, _firm_by_client(e, xl_day), s, e, s_raw)
    fbase = {}       # bir mijoz Excel'da bir necha nom bilan bo'lsa — qarz Excel summalariga mutanosib bo'linadi
    for c in clients.values():
        if c["source"] in fsync and dq_fkey(c["client"]) in fsync[c["source"]][0]:
            c["sync"] = True
            fk = (c["source"], dq_fkey(c["client"]), c["currency"])
            fbase[fk] = fbase.get(fk, 0.0) + c["base"]
    # «Qo'lda» qatorlar: Excel yuklanganda SalesDoc buyurtmasi bilan sanasi mos kelmagan bo'lishi mumkin. Shu nomli, shu
    # valyutadagi, yuk sanasi ±7 kun ichidagi buyurtma SalesDoc / Garnier / Linko'da topilsa — o'sha buyurtma qoldig'i
    # bo'yicha kuzatiladi. Bunday buyurtma yo'q (vozvrat, o'chirilgan, sanasi o'zgargan), lekin mijozning o'zi tizimda bor
    # bo'lsa — uning o'sha yerdagi ochiq qarzi bo'yicha. Boshqa qatorda sanalgan yuk bu yerda ikkinchi marta sanalmaydi.
    # Xodimlar, o'zimizning do'konlar va dashboard'da uchirilgan summa kiritilganlarga tegilmaydi.
    qsys = []
    sd_idx = orders_index("salesdoc") if sd_cfg()["username"] else {}
    if sd_idx:
        by = lambda rows: {} if rows is None else _sd_by_okey(rows)
        qsys.append(("salesdoc", sd_idx, by(e_rows), None if s_open is None else by(s_rows)))
    for f, (known, _, s, e_raw, s_raw) in fsync.items():
        qsys.append((f, orders_index(f), e_raw, None if s is None else s_raw))
    own = {dq_ckey(x) for x in DQ_OWN_SHOPS}
    qmatch = {}
    for k, c in clients.items():
        if c["source"] != "qolda" or c["staff"] or c["ckey"] in own or pays.get(k):
            continue
        fk = dq_fkey(c["client"])
        bor_tizim = []        # [(tizim, mijozning o'sha yerdagi kaliti)]
        for sysn, idx, e_map, s_map in qsys:
            fk1 = fk if any((fk, x) in idx for x in ("uzs", "usd")) else None
            if not fk1 and any(c["odates_all"]):       # nomi o'zgargan: shu valyutada, aynan shu kuni yuk olgan va nomining boshi bir xil mijoz
                fk1 = nom_boshi(fk, {k1 for (k1, cu), ods in idx.items() if cu == c["currency"] and set(ods) & set(c["odates_all"]) - {""}})
            if fk1:
                bor_tizim.append((sysn, fk1, e_map, s_map))
        for sysn, idx, e_map, s_map in qsys:
            cand = set()
            for od in c["odates_all"]:
                if not od:
                    continue
                lo, hi = _add_days(od, -DQ_MATCH_DAYS), min(_add_days(od, DQ_MATCH_DAYS), xl_day)
                cand |= {(fk, c["currency"], x) for x in idx.get((fk, c["currency"]), []) if lo <= x <= hi}
            if cand:
                qmatch[k] = (sysn, cand, e_map, s_map, bor_tizim)
                c["sync"], c["sync_src"] = True, sysn
                break
        if k not in qmatch and bor_tizim:
            sysn, _, e_map, s_map = bor_tizim[0]
            qmatch[k] = (sysn, None, e_map, s_map, bor_tizim)
            c["sync"], c["sync_src"] = True, sysn
    fagents = {f: firm_agents(f) for f in fsync}
    # Excel'dan keyingi yangi yuklar (yuk sanasi Excel kunidan keyin): boshlang'ich qarz — buyurtma summasi,
    # qoldi — o'sha tizimdagi hozirgi qoldiq. Davr ichida chiqqan yuk davr boshida to'liq summa bilan hisoblanadi.
    nsys = []
    if sd_cfg()["username"]:
        live = {}           # o'tgan kunda ham: nusxada qarzi bor yuk keyin o'zgargan yoki o'chirilgan bo'lsa ham o'sha kuni bor edi
        for r in e_rows.values():
            x = live.setdefault((dq_fkey(r["client"]), r["currency"], r.get("odate") or ""),
                                {"summa": 0.0, "client": r["client"], "agent": r.get("agent") or "", "tel": r.get("tel") or ""})
            x["summa"] += max(abs(float(r.get("summa") or 0)), float(r["debt"] or 0))
        srk = {}
        for r in e_rows.values():
            sr, kk = r.get("srok") or "", (dq_fkey(r["client"]), r["currency"], r.get("odate") or "")
            if sr:
                srk[kk] = min(srk.get(kk) or sr, sr)
        nsys.append(("salesdoc", orders_all("salesdoc"), live, _sd_by_okey(e_rows),
                     None if s_rows is None else _sd_by_okey(s_rows), srk))
    for f, (known, _, s, e_raw, s_raw) in fsync.items():
        nsys.append((f, orders_all(f), firm_open_meta(f) if d2 >= today else {}, e_raw, None if s is None else s_raw, {}))
    xl_has = {(dq_fkey(c["client"]), c["currency"]) for c in clients.values()}
    xl_hol = {}           # Excel'dagi mijozlar (valyutasidan qat'i nazar) va holati
    for c in clients.values():
        fk = dq_fkey(c["client"])
        xl_hol[fk] = xl_hol.get(fk) or c["holat"]
    late, late_sum, late_ids, bor = {"n": 0, "uzs": 0.0, "usd": 0.0}, {}, set(), {}
    if d2 < today and sd_cfg()["username"]:
        # o'tgan kun: yuk sanasi shu kungacha, lekin SalesDoc'ga nusxadan keyin kiritilgan buyurtmalar. Nusxada yo'qligi
        # uchun ular «to'langan» bo'lib ko'rinmasin — davr hisobiga kirmaydi, soni va summasi alohida aytiladi
        nd = _add_days(d2, 1)
        was = {str(r["oid"]) for r in db.q("SELECT DISTINCT oid FROM sd_debt_snap WHERE date<=?", (nd,))}
        aft = {str(r["oid"]): dict(r) for r in db.q("SELECT oid, client, currency, odate, summa, debt FROM sd_debt_snap "
                                                   "WHERE date>? AND odate>? AND odate<=?", (nd, xl_day, d2))}
        for oid, r in (SD_OPEN_CACHE.get("v") or (0, {}))[1].items():
            if xl_day < (r.get("odate") or "") <= d2:
                aft.setdefault(oid, r)
        for r in db.q("SELECT oid, client, currency, odate, MAX(ABS(summa)) AS summa FROM sd_debt_snap "
                      "WHERE date<=? AND odate>? AND odate<=? GROUP BY oid", (nd, xl_day, d2)):
            kk = (dq_fkey(r["client"]), r["currency"], r["odate"])      # o'sha kungacha nusxalarda ko'rilgan yuklar
            bor[kk] = bor.get(kk, 0.0) + (r["summa"] or 0)
        for oid, r in aft.items():
            if oid not in was:
                late_ids.add(oid)
                sm = abs(float(r["summa"] or 0))
                late["n"] += 1
                late[r["currency"]] = round(late[r["currency"]] + sm, 2)
                kk = (dq_fkey(r["client"]), r["currency"], r["odate"])
                late_sum[kk] = late_sum.get(kk, 0.0) + sm
    # Garnier/Linko: nusxada buyurtma ID si yo'q — o'sha kungacha biror nusxada ko'rinmagan, keyin qarzi paydo bo'lgan yuk
    kech_firma = {}
    if d2 < today:
        for f in fsync:
            allo = orders_all(f)
            nx = db.q("SELECT MIN(date) d FROM sd_firm_days WHERE firm=? AND date>?", (f, d2))[0]["d"]
            keys = {o: {(r["fkey"], r["currency"], r["odate"]) for r in db.q(
                f"SELECT DISTINCT fkey, currency, odate FROM sd_firm_snap WHERE firm=? AND date{o}? AND odate>? AND odate<=? AND debt>0.005",
                (f, nx, xl_day, d2))} for o in ("<=", ">")}
            hozir = {x for x, v in (FIRM_CACHE.get(f) or (0, {}))[1].items() if v > TIYIN and xl_day < x[2] <= d2}
            kech_firma[f] = kech_kalitlar(keys["<="], keys[">"] | hozir)
            for kk in kech_firma[f]:
                late["n"] += 1
                late[kk[1]] = round(late[kk[1]] + float((allo.get(kk) or {}).get("summa") or 0), 2)
    cidx, newl, nkeys = {}, {}, {}      # nkeys — mijozga qo'shilgan yangi/eski yuklar kaliti
    for k, c in clients.items():
        cidx.setdefault((c["source"], dq_fkey(c["client"]), c["currency"]), k)
    for sysn, allo, live, e_map, s_map, srk in nsys:
        keys = dict(allo)
        for kk, v in live.items():
            if kk not in keys or v["summa"] > keys[kk]["summa"]:
                keys[kk] = {**keys.get(kk, {}), **v}
        for (fk, cur, od), v in keys.items():
            summa = float(v.get("summa") or 0)
            if sysn == "salesdoc" and (fk, cur, od) in late_sum:
                summa = kechsiz_summa(summa, v.get("ids"), late_ids, late_sum[(fk, cur, od)], bor.get((fk, cur, od), 0.0))
            if not od or od <= xl_day or od > d2 or summa <= 0.005 or (fk, cur, od) in kech_firma.get(sysn, ()):
                continue
            left = min(e_map.get((fk, cur, od), 0.0), summa)
            start = summa if (s_map is None or od >= d1) else left if s_map == "left" else \
                min(s_map.get((fk, cur, od), 0.0), summa)
            start = max(start, left)
            k = cidx.get((sysn, fk, cur))
            if k is None:
                ck = dq_ckey(v.get("client"))
                k = (ck, cur, sysn)
                cidx[(sysn, fk, cur)] = k
                if k not in clients:
                    m = meta.get(ck) or {}
                    fa = v.get("agent") or ""
                    ag, jav = dq_agent_of(m, fa), dq_eff_jav(m, fa)
                    clients[k] = {"ckey": ck, "client": v.get("client") or ck, "currency": cur, "source": sysn,
                                  "tel": v.get("tel") or "", "agent": ag, "agent0": fa, "javobgar": jav or DQ_NONE,
                                  "holat": m.get("holat") or "", "promise": m.get("promise") or "", "comment": m.get("comment") or "",
                                  "staff": dq_is_staff(v.get("client"), jav, ag), "base": 0.0, "start": 0.0, "left": 0.0,
                                  "orders": 0, "odates": [], "odates_all": [], "srok": "", "sync": sysn in FIRMS,
                                  "sync_src": "", "only_new": True}
            n = newl.setdefault(k, {"base": 0.0, "start": 0.0, "left": 0.0, "n": 0, "od": [], "odo": [], "srok": ""})
            n["base"] += summa
            _qosh(ag_base, k, dq_person(v.get("agent")), summa)
            n["start"] += start
            n["left"] += left
            n["n"] += 1
            n["odo"].append(od)
            if left > 0.005:
                nkeys.setdefault(k, []).append((sysn, fk, cur, od))
                n["od"].append(od)
                sr = srk.get((fk, cur, od), "")
                if sr and (not n["srok"] or sr < n["srok"]):
                    n["srok"] = sr
    # Excel'dan oldingi eski yuklar (DQ_OLD_FROM dan Excel kunigacha chiqqan): Excel'da UMUMAN yo'q mijozlarning
    # SalesDoc / Garnier / Linko'dagi qarzi. Mijoz shu valyutada Excel'da bor bo'lsa qo'shilmaydi — ikki marta
    # sanalmasin (masalan, «Rafiq» Excel'da do'konlarning jami qarzi bo'lib bitta qatorda turibdi).
    # Istisno: mijoz Excel'da faqat SalesDoc yuklari bilan turgan bo'lsa — SalesDoc'da ochiq, lekin Excel qatorlarida
    # sanalmagan qismi qo'shiladi (Excel kuni kechqurun kiritilgan yoki keyin yana ochilgan yuk).
    # Boshlang'ich qarz — Excel kunidan keyingi birinchi kun boshi nusxasidagi qarz (bo'lmasa — hozirgi qoldiq).
    skip_ag = {_jkey(a) for a in DQ_OLD_SKIP_AGENTS}
    osys = []
    if sd_cfg()["username"]:
        fd = db.q("SELECT MIN(date) d FROM sd_debt_days WHERE date>=?", (base_day,))
        b0rows = _sd_snap(fd[0]["d"]) if fd and fd[0]["d"] else {}
        fd = db.q("SELECT MIN(date) d FROM sd_debt_days WHERE date>?", (base_day,))       # Excel'dan keyingi birinchi haqiqiy nusxa
        b1 = _sd_by_okey(_sd_snap(fd[0]["d"])) if fd and fd[0]["d"] else {}
        # boshqa manbali («Qo'lda», Garnier, Linko) qatori ham bor mijoz — ikki marta sanalmasin
        aralash = {(dq_fkey(c["client"]), c["currency"]) for c in clients.values() if c["source"] != "salesdoc"} | \
            {(fk1, k[1]) for k, x in qmatch.items() for t, fk1, _, _ in x[4] if t == "salesdoc"}
        om = {}
        for r in list(b0rows.values()) + list(e_rows.values()):
            om[(dq_fkey(r["client"]), r["currency"], r.get("odate") or "")] = {
                "client": r["client"], "agent": r.get("agent") or "", "tel": r.get("tel") or ""}
        osys.append(("salesdoc", _sd_by_okey(e_rows), None if s_rows is None else _sd_by_okey(s_rows), _sd_by_okey(b0rows), om))
    fod = {}              # {tizim: (ochiq yuklar sanasi, qarzi yopilganlarniki)}
    fb0 = {}              # {tizim: {(mijoz, valyuta): Excel kunigacha chiqqan yuklarning birinchi nusxadagi qarzi}}
    for f, (known, _, s, e_raw, s_raw) in fsync.items():
        fd = db.q("SELECT MIN(date) d FROM sd_firm_days WHERE firm=? AND date>=?", (f, base_day))
        om = {**orders_all(f), **(firm_open_meta(f) if d2 >= today else {})}
        b0 = _firm_snap(f, fd[0]["d"]) if fd and fd[0]["d"] else {}
        fb0[f] = _firm_by_client(b0, xl_day)
        # yuk chiqqan sana (Excel qatorida yo'q): hozir ochiq buyurtmalar sanasi; qarzi yopilgan mijozda — birinchi
        # nusxada ochiq bo'lganlari, u ham bo'lmasa — Excel kunigacha chiqqan oxirgi buyurtma
        op, cl = {}, {}
        for m, g in ((e_raw, op), (b0, cl)):
            for (k1, cu1, od1), debt in m.items():
                if od1 and od1 <= xl_day and debt > 0.005:
                    g.setdefault((k1, cu1), []).append(od1)
        for kk, ds in orders_index(f).items():
            ds = [x for x in ds if x and x <= xl_day]
            if ds and kk not in cl:
                cl[kk] = [max(ds)]
        fod[f] = (op, cl)
        osys.append((f, e_raw, None if s is None else s_raw, b0, om))
    for sysn, e_map, s_map, b0, om in osys:
        for key in set(e_map) | set(b0):
            fk, cur, od = key
            if not od or od < DQ_OLD_FROM or od > xl_day:
                continue
            v = om.get(key) or {}
            if (fk, cur) in xl_has:
                if sysn != "salesdoc" or (fk, cur) in aralash:
                    continue
                st, lf = sana_n.get(key, (0.0, 0.0))
                left = max(e_map.get(key, 0.0) - lf, 0.0)
                st = None if s_map is None else max(s_map.get(key, 0.0) - st, 0.0)
                b = max(b1.get(key, 0.0) - xl_sum.get(key, 0.0), left, st or 0.0)
                if b <= 0.02:
                    continue
                start = b if st is None else st
            else:
                if _jkey(v.get("agent")) in skip_ag:
                    continue
                left = e_map.get(key, 0.0)
                b = max(b0.get(key, 0.0), left)
                if b <= 0.005:
                    continue
                start = b if s_map is None else left if s_map == "left" else min(s_map.get(key, 0.0), b)
            start = max(start, left)
            k = cidx.get((sysn, fk, cur))
            if k is None:
                ck = dq_ckey(v.get("client") or fk)
                k = (ck, cur, sysn)
                cidx[(sysn, fk, cur)] = k
                if k not in clients:
                    m = meta.get(ck) or {}
                    fa = v.get("agent") or ""
                    ag, jav = dq_agent_of(m, fa), dq_eff_jav(m, fa)
                    clients[k] = {"ckey": ck, "client": v.get("client") or ck, "currency": cur, "source": sysn,
                                  "tel": v.get("tel") or "", "agent": ag, "agent0": fa, "javobgar": jav or DQ_NONE,
                                  "holat": m.get("holat") or "", "promise": m.get("promise") or "", "comment": m.get("comment") or "",
                                  "staff": dq_is_staff(v.get("client"), jav, ag), "base": 0.0, "start": 0.0, "left": 0.0,
                                  "orders": 0, "odates": [], "odates_all": [], "srok": "", "sync": sysn in FIRMS,
                                  "sync_src": "", "only_new": True}
            n = newl.setdefault(k, {"base": 0.0, "start": 0.0, "left": 0.0, "n": 0, "od": [], "odo": [], "srok": ""})
            n["base"] += b
            _qosh(ag_base, k, dq_person(v.get("agent")), b)
            n["old"] = n.get("old", 0.0) + b
            n["start"] += start
            n["left"] += left
            n["n"] += 1
            n["odo"].append(od)
            if left > 0.005:
                nkeys.setdefault(k, []).append((sysn, fk, cur, od))
                n["od"].append(od)
    lidx = _dq_load_index(e_rows, {f: (v[3], firm_open_meta(f) if d2 >= today else {}) for f, v in fsync.items()})
    ag_start = {}                      # {(mijoz, valyuta): {agent: davr boshidagi qarzi}} — SalesDoc
    for r in (s_rows or {}).values():
        _qosh(ag_start, (dq_fkey(r["client"]), r["currency"]), dq_person(r.get("agent")), float(r["debt"] or 0))
    yuk_ag = {str(o): dq_person(r.get("agent")) for o, r in e_rows.items()}
    sanaldi, yuk_bor = {}, set()       # tizim + mijoz + valyuta: qatorlarda sanalgan (davr boshi, qoldi); ko'rsatilgan yuk ID lari
    for k, c in sorted(clients.items(), key=lambda x: x[0] in qmatch):       # «Qo'lda» — boshqa qatorlardan keyin
        lkeys, lpart = [(x, 1.0) for x in nkeys.get(k, [])], 1.0
        if k in qmatch:
            sysn, cand = qmatch[k][:2]
            lkeys += [((sysn, *x), 1.0) for x in cand] if cand else \
                [((t, *x), 1.0) for t, fk1, e_map, _ in qmatch[k][4] for x in e_map if x[:2] == (fk1, c["currency"])]
        elif c["source"] == "salesdoc" and not c.get("only_new"):
            lkeys += [(("salesdoc#", c["ckey"], c["currency"], x), 1.0) for x in set(c["odates_all"])]
        elif c["sync"] and not c.get("only_new"):
            fk = (dq_fkey(c["client"]), c["currency"])
            lpart = c["base"] / fbase[(c["source"], *fk)] if fbase[(c["source"], *fk)] > 0.005 else 0.0
            lkeys += [((c["source"], *x), lpart) for x in fsync[c["source"]][3] if x[:2] == fk and (not x[2] or x[2] <= xl_day)]
        xo = None         # Garnier/Linko: eski qarzning Excel summasidan ortig'i (boshlang'ich, davr boshi, qoldi)
        if c.pop("only_new", False):
            # Excel'da yo'q yuk: mijoz boshqa valyutada Excel'da bo'lsa — o'sha yerdagi holati
            c["holat"] = c["holat"] or xl_hol.get(dq_fkey(c["client"])) or ""
        elif k in qmatch:                         # «Qo'lda» — topilgan buyurtmalar qoldig'i bo'yicha
            sysn, cand, e_map, s_map, bor_tizim = qmatch[k]
            c["left"] = _qolda_qoldi(c, cand, e_map, bor_tizim, 2, sanaldi)
            c["start"] = c["base"] if s_map is None else c["left"] if s_map == "left" else \
                _qolda_qoldi(c, cand, s_map, bor_tizim, 3, sanaldi)
            c["start"] = max(c["start"], c["left"])
            fa = (fagents.get(sysn) or {}).get(dq_fkey(c["client"])) if sysn in FIRMS else ""
            if fa:
                m = meta.get(c["ckey"]) or {}
                c["agent0"], c["agent"] = fa, dq_agent_of(m, fa)
                c["javobgar"] = dq_eff_jav(m, fa) or DQ_NONE
                c["staff"] = dq_is_staff(c["client"], c["javobgar"], c["agent"])
        elif c["sync"]:
            known, e, s = fsync[c["source"]][:3]
            fk = (dq_fkey(c["client"]), c["currency"])
            fa = fagents[c["source"]].get(fk[0]) or ""
            if fa:                       # agent va javobgar — Garnier/Linko'dagi agent (qo'lda o'zgartirilgani qoladi)
                m = meta.get(c["ckey"]) or {}
                c["agent0"], c["agent"] = fa, dq_agent_of(m, fa)
                c["javobgar"] = dq_eff_jav(m, fa) or DQ_NONE
                c["staff"] = dq_is_staff(c["client"], c["javobgar"], c["agent"])
            part = c["base"] / fbase[(c["source"], *fk)] if fbase[(c["source"], *fk)] > 0.005 else 0.0
            c["left"] = min(e.get(fk, 0.0) * part, c["base"])
            c["start"] = c["base"] if s is None else c["left"] if s == "left" else min(s.get(fk, 0.0) * part, c["base"])
            c["start"] = max(c["start"], c["left"])
            c["odates"] += fod[c["source"]][0].get(fk, [])
            c["odates_all"] += fod[c["source"]][1].get(fk, [])
            over = lambda m: max(m.get(fk, 0.0) * part - c["base"], 0.0)
            xl = over(e)
            xb = max(over(fb0[c["source"]]), xl)
            if xb > 0.005:
                xs = xb if s is None else xl if s == "left" else min(over(s), xb)
                xo = (xb, max(xs, xl), xl)
        elif c["source"] != "salesdoc":           # qo'lda: Excel summasi minus kiritilgan uchirilgan summalar
            c["start"], c["left"], c["ortiqcha"] = qolda_hisob(c["base"], pays.get(k, []), d1, d2)
        # holati bo'sh yoki «Nomalum» — «Unadigan» hisoblanadi (bazadagi yozuv o'zgarmaydi). Hodimlar va o'zimizning
        # do'konlar alohida yuradi.
        if c["holat"] not in DQ_HOLAT[:2] and not c["staff"] and c["ckey"] not in own:
            c["holat"] = DQ_HOLAT[0]
        n = newl.get(k)
        c["new_base"] = round(n["base"] - n.get("old", 0.0), 2) if n else 0.0
        c["old_base"] = round(n.get("old", 0.0), 2) if n else 0.0     # Excel'ga kirmagan eski yuklar
        if n:
            c["base"] += n["base"]
            c["start"] += n["start"]
            c["left"] += n["left"]
            c["orders"] += n["n"]
            c["odates"] += n["od"]
            c["odates_all"] += n["odo"]
            if n["srok"] and (not c["srok"] or n["srok"] < c["srok"]):
                c["srok"] = n["srok"]
        if xo:
            c["old_base"] = round(c["old_base"] + xo[0], 2)
            c["base"] += xo[0]
            c["start"] += xo[1]
            c["left"] += xo[2]
        c["paid"], c["total"] = uchirildi(c["base"], c["start"], c["left"])
        if len({" ".join(x.lower().split()) for x in c.pop("nomlar", [])}) > 1:
            c["nomlar"] = sorted({b["client"] for b in db.q("SELECT DISTINCT client FROM dq_base WHERE ckey=?", (c["ckey"],))})
        od = sorted(x for x in c.pop("odates") if x)
        allod = sorted(x for x in c.pop("odates_all") if x)
        od = od or allod            # qarzi yopilgan bo'lsa — barcha yuklar sanasi
        c["odate"], c["odate_last"] = (od[0], od[-1]) if od else ("", "")
        for f in ("base", "start", "left", "paid", "total"):
            c[f] = round(c[f], 2)
        idx1 = lidx
        if k in qmatch:         # boshqa qatorda ko'ringan yuk bu yerda takrorlanmaydi
            idx1 = {x: [y for y in lidx.get(x, []) if (x[0], y[0]) not in yuk_bor] for x, _ in lkeys}
            tz = {t: fk1 for t, fk1, _, _ in qmatch[k][4]}
        else:
            tz = {c["source"]: dq_fkey(c["client"])}
        c["loads"] = _dq_loads(c, lkeys, idx1, xrows.get(k, []))
        yuk_bor |= {(c["sync_src"] or c["source"], x[0]) for x in c["loads"] if x[0]}
        if (c["sync_src"] or c["source"]) == "salesdoc" and not (meta.get(c["ckey"]) or {}).get("agent"):
            _yuk_agentlari(c, yuk_ag, ag_start.get((dq_fkey(c["client"]), c["currency"])) or ag_base.get(k) or {}, ag_base.get(k) or {})
        for t, fk1 in tz.items():
            x = sanaldi.setdefault((t, fk1, c["currency"]), [0.0, 0.0])
            x[0] += c["start"]
            x[1] += c["left"]
    seen = {}                # bitta buyurtma ikki qarz qatorida (masalan, «Qo'lda» va SalesDoc) — takror bo'lishi mumkin
    for c in clients.values():
        for x in c["loads"]:
            if x[0]:
                seen.setdefault((c["sync_src"] or c["source"], x[0], c["currency"]), []).append(c)
    for cs in seen.values():
        if len({c["source"] for c in cs}) > 1:
            for c in cs:
                c["dup"] = ", ".join(sorted({f"{x['client']} ({DQ_SRC.get(x['source'], x['source'])})" for x in cs if x is not c}))
    yoq = _yoqolgan(info, d1, d2, e_rows)
    lst = list(clients.values())
    F = ("base", "start", "paid", "left", "total")
    summ = {}
    for c in lst:
        t = summ.setdefault(c["currency"], {**{f: 0.0 for f in F}, "clients": 0, "closed": 0, "count": 0})
        for f in F:
            t[f] += c[f]
        t["clients"] += c["paid"] > 0.005
        t["closed"] += c["left"] < 0.005
        t["count"] += 1

    def group(field, label=None):
        g = {}
        for c in lst:
            nm = c[field] or "— (ko'rsatilmagan)"
            nm = label(nm) if label else nm
            x = g.setdefault(" ".join(nm.lower().split()), {"name": nm, "uzs": [0.0] * 5, "usd": [0.0] * 5, "clients": 0})
            for i, f in enumerate(F):
                x[c["currency"]][i] += c[f]
            x["clients"] += c["paid"] > 0.005
        return sorted(g.values(), key=lambda x: (-x["uzs"][2], -x["usd"][2], -x["uzs"][0], -x["usd"][0], x["name"]))
    lst.sort(key=lambda c: (-c["paid"], -c["total"], -c["base"], c["client"]))
    return {"from": d1, "to": d2, "base_day": base_day, "base_label": info.get("label") or "", "start_at": start_at,
            "end_at": end_at, "notes": notes, "davr": davr, "late": late, "yoqolgan": yoq, "summary": summ, "clients": lst, "javobgar": group("javobgar"), "holat": group("holat"),
            "source": group("source", lambda x: DQ_SRC.get(x, x))}, None


def _qosh(g, k, agent, summa):
    x = g.setdefault(k, {})
    x[agent or ""] = x.get(agent or "", 0.0) + summa


def _yuk_agentlari(c, yuk_ag, davr_boshi, boshi):
    """SalesDoc'da agent har yukda alohida: mijozning agenti — ochiq yuklari ko'prog'ining agenti; yuklari bir necha agentda
    bo'lsa, `parts` da har agentning ulushi turadi («Agent» bo'yicha ko'rinishda qarz egasiga yoziladi)."""
    qoldi, yuk = {}, {}
    for x in c["loads"]:
        a = yuk_ag.get(str(x[0])) or c["agent"] or ""
        qoldi[a] = qoldi.get(a, 0.0) + x[3]
        yuk.setdefault(a, []).append(x)
    if not qoldi:
        return
    c["agent0"] = c["agent"] = asosiy = max(qoldi, key=qoldi.get)
    if len(qoldi) < 2:
        return
    # yuki qolmagan agentning uchirgani asosiy agentga yozilmasin — uning o'z qismi bo'lib chiqadi
    c["parts"] = []
    for a, (b, s, l) in sorted(agentlarga(qoldi, davr_boshi, boshi, c["start"], c["base"], asosiy).items(), key=lambda x: -x[1][2]):
        L = yuk.get(a, [])
        od, sr = sorted(x[1] for x in L if x[1]), sorted(x[4] for x in L if x[4])
        p, t = uchirildi(b, s, l)
        c["parts"].append({"agent": a, "agent0": a, "base": b, "start": s, "left": l, "paid": p, "total": t, "new_base": 0, "old_base": 0,
                           "loads": L, "odate": od[0] if od else "", "odate_last": od[-1] if od else "", "srok": sr[0] if sr else ""})


def _qolda_qoldi(c, cand, m, bor_tizim, i, sanaldi):
    """«Qo'lda» qatorning tizimdagi qoldig'i: mos buyurtmalar (cand) qarzi, lekin mijozning o'sha tizimdagi jami ochiq
    qarzidan boshqa qatorlarda sanalmagan qismidan oshmaydi. i — bor_tizim ichidagi ro'yxat: 2 — davr oxiri, 3 — davr boshi."""
    qoldi = c["base"] if cand is None else min(sum(m.get(x, 0.0) for x in cand), c["base"])
    boshqa = 0.0
    for b in bor_tizim:
        t, fk1, e = b[0], b[1], b[i] if isinstance(b[i], dict) else b[2]
        jami = sum(v for x, v in e.items() if x[:2] == (fk1, c["currency"]))
        boshqa += max(jami - sanaldi.get((t, fk1, c["currency"]), (0.0, 0.0))[1 if i == 2 or e is b[2] else 0], 0.0)
    return min(qoldi, boshqa) if bor_tizim else qoldi


def _yoqolgan(info, d1, d2, e_rows):
    """Davrda qarzi bor edi-yu, SalesDoc'dan butunlay o'chirilgan yoki bekor qilingan yuklar: «uchirildi» ichida ko'rinadi,
    lekin to'lov emas. Summalar o'zgartirilmaydi — soni va summasi alohida aytiladi."""
    out = {"n": 0, "uzs": 0.0, "usd": 0.0}
    try:
        gone = set(json.loads(info.get("gone:salesdoc") or "[]")) - set(e_rows)
    except ValueError:
        gone = set()
    if not gone:
        return out
    last = {}
    for r in db.q("SELECT oid, currency, debt FROM sd_debt_snap WHERE date>=? AND date<=? ORDER BY date", (d1, d2)):
        if str(r["oid"]) in gone:
            last[r["oid"]] = r
    for r in last.values():
        out["n"] += 1
        out[r["currency"]] = round(out[r["currency"]] + (r["debt"] or 0), 2)
    return out


def _sd_srok_by_key(rows):
    """(mijoz, valyuta, yuk chiqqan sana) -> eng yaqin to'lov muddati (SalesDoc «Срок оплаты»)."""
    g = {}
    for r in rows.values():
        sr = r.get("srok") or ""
        if sr:
            k = (dq_ckey(r["client"]), r["currency"], r["odate"])
            g[k] = min(g.get(k) or sr, sr)
    return g


def _sd_open_by_key(rows):
    g = {}
    for r in rows.values():
        k = (dq_ckey(r["client"]), r["currency"], r["odate"])
        g[k] = g.get(k, 0.0) + r["debt"]
    return g


SD_CUR_NAME = {"uzs": "so'm", "usd": "$"}


def _sd_dt(t):
    if t and re.match(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}", t):
        return f"{t[8:10]}.{t[5:7]}.{t[:4]} {t[11:16]}"
    return t or ""


def _pct(p, s):
    return round(p / s * 100, 1) if s else 0


def sd_paid_xlsx(rep, vadalar=None):
    """vadalar — faqat admin uchun ({(manba, ckey): va'da}): «To'lov va'dasi» va «Va'da izohi» ustunlari qo'shiladi."""
    sheets = []
    per = _ddmm(rep["from"]) + (f" — {_ddmm(rep['to'])}" if rep["to"] != rep["from"] else "")
    curs = [c for c in ("uzs", "usd") if c in rep["summary"]]
    S = rep["summary"]
    pc = lambda p, b: str(_pct(p, b)).replace(".", ",") + "%"
    sheets.append(("Umumiy", [("Ko'rsatkich", "s", 46)] + [(SD_CUR_NAME[c], "u" if c == "usd" else "m", 22) for c in curs], [
        ["Boshlang'ich holat (Excel)", *[rep["base_label"] for _ in curs]],
        ["Davr", *[per for _ in curs]],
        ["Hisob vaqti", *[f"{_sd_dt(rep['start_at'])} → {_sd_dt(rep['end_at'])}" for _ in curs]],
        ["Boshlang'ich qarzdorlik (Excel + keyingi yangi yuklar)", *[S[c]["base"] for c in curs]],
        ["Davrda uchirildi", *[S[c]["paid"] for c in curs]],
        ["Davrda uchdi, % (boshlang'ich qarzdan)", *[pc(S[c]["paid"], S[c]["base"]) for c in curs]],
        ["Jami uchirildi (Excel'dan beri)", *[S[c]["total"] for c in curs]],
        ["Jami uchdi, %", *[pc(S[c]["total"], S[c]["base"]) for c in curs]],
        ["Qoldi", *[S[c]["left"] for c in curs]],
        ["Mijozlar soni", *[str(S[c]["count"]) for c in curs]],
        ["Davrda uchirgan mijozlar", *[str(S[c]["clients"]) for c in curs]],
        ["Qarzi to'liq yopilgan mijozlar", *[str(S[c]["closed"]) for c in curs]],
    ]))

    def money_cols(nm, k):
        return [(f"Boshlang'ich qarz ({nm})", k, 19), (f"Davrda uchirildi ({nm})", k, 18), ("Davrda %", "n", 10),
                (f"Jami uchirildi ({nm})", k, 18), ("Jami %", "n", 9), (f"Qoldi ({nm})", k, 18)]

    def money_vals(b, st, pd, lf, tt):
        return [b, pd, _pct(pd, b), tt, _pct(tt, b), lf]
    for key, title, who in (("javobgar", "Javobgarlar", "Javobgar"), ("holat", "Holat bo'yicha", "Holati"),
                            ("source", "Manba bo'yicha", "Manba")):
        lst = rep[key]
        cols, foot = [("№", "n", 6), (who, "s", 30)], ["", "JAMI"]
        for c in curs:
            cols += money_cols(SD_CUR_NAME[c], "u" if c == "usd" else "m")
            foot += money_vals(*(sum(x[c][i] for x in lst) for i in range(5)))
        cols.append(("Davrda uchirgan mijozlar", "n", 12))
        rows = []
        for i, x in enumerate(lst):
            r = [i + 1, x["name"]]
            for c in curs:
                r += money_vals(*x[c])
            rows.append(r + [x["clients"]])
        sheets.append((title, cols, rows, [foot]))
    for c in curs:
        k, nm = ("u" if c == "usd" else "m"), SD_CUR_NAME[c]
        cl = [x for x in rep["clients"] if x["currency"] == c]
        vd = (lambda x: (vadalar.get((x["source"], x["ckey"])) or {})) if vadalar is not None else None
        sheets.append((f"Mijozlar ({nm})", [
            ("№", "n", 6), ("Mijoz", "s", 32), ("Manba", "s", 11), ("Javobgar", "s", 24), ("Holati", "s", 12),
            ("Telefon", "s", 17)] + money_cols(nm, k) + [("Beriladigan sana", "d", 15), ("Izoh", "s", 40)]
            + ([("To'lov va'dasi", "d", 15), ("Va'da izohi", "s", 40)] if vd else []),
            [[i + 1, x["client"], DQ_SRC.get(x["source"], x["source"]), x["javobgar"], x["holat"], x["tel"],
              *money_vals(x["base"], x["start"], x["paid"], x["left"], x["total"]), x["promise"], x["comment"]]
             + ([vd(x).get("sana") or "", vd(x).get("izoh") or ""] if vd else [])
             for i, x in enumerate(cl)],
            [["", "JAMI", "", f"{len(cl)} ta mijoz", "", "",
              *money_vals(*(sum(x[f] for x in cl) for f in ("base", "start", "paid", "left", "total")))]]))
    return xlsx_bytes(sheets)


def _money(v, cur):
    s = f"{v:,.2f}" if cur == "usd" else f"{round(v):,}"
    return s.replace(",", " ").replace(".", ",") + (" $" if cur == "usd" else " so'm")


def sd_paid_caption(rep):
    d = rep["from"]
    pc = lambda p, s: str(_pct(p, s)).replace(".", ",") + "%"
    lines = [f"📊 <b>Uchirilgan qarzlar — {_ddmm(d)}</b>", f"Boshlang'ich holat: {html.escape(rep['base_label'])}", ""]
    for c in ("uzs", "usd"):
        t = rep["summary"].get(c)
        if not t:
            continue
        lines += [f"{'💵' if c == 'uzs' else '💲'} <b>{SD_CUR_NAME[c]}</b>",
                  f"Boshlang'ich qarz: {_money(t['base'], c)}",
                  f"Bugun uchirildi: <b>{_money(t['paid'], c)}</b> ({pc(t['paid'], t['base'])})",
                  f"Jami uchirildi: {_money(t['total'], c)} ({pc(t['total'], t['base'])})",
                  f"Qoldi: <b>{_money(t['left'], c)}</b>", ""]
    tail = f"🕒 {_sd_dt(rep['end_at'])[-5:]} holati · batafsil — Excel faylda"
    top = [x for x in rep["javobgar"] if x["uzs"][2] > 0.005 or x["usd"][2] > 0.005]
    jl = []
    for x in top:
        part = [f"{_money(x[c][2], c)} ({pc(x[c][2], x[c][0])})" for c in ("uzs", "usd") if x[c][2] > 0.005]
        jl.append(f"• {html.escape(x['name'][:40])} — " + " · ".join(part))
    while True:     # Telegram izohi 1024 belgidan oshmasin — sig'maganlar Excel'da
        more = len(top) - len(jl)
        body = lines + ((["👤 <b>Bugun uchirganlar</b>"] + jl + ([f"… yana {more} ta — Excel'da"] if more else []) + [""]) if jl else [])
        txt = "\n".join(body + [tail])
        if len(txt) <= 1024 or not jl:
            return txt[:1024]
        jl.pop()


def sd_paid_send(day):
    """Kun hisobotini Telegram chatlariga yuboradi. (status, javob)"""
    c = tg_cfg()
    if not (c["token"] and any(x.get("qarz", True) for x in c["chats"])):
        return 400, {"error": "Telegram'da bot tokeni yoki qarz hisoboti yuboriladigan chat yo'q"}
    rep, err = sd_paid_report(day, day)
    if err:
        return 400, {"error": err}
    data, cap = sd_paid_xlsx(rep), sd_paid_caption(rep)
    sent, bad = 0, []
    for ch in [x for x in c["chats"] if x.get("qarz", True)]:
        ok, e, new_chat = tg_send_doc(c["token"], ch["id"], cap, f"uchirilgan_qarzlar_{day}.xlsx", data)
        if new_chat:
            ch["id"] = new_chat
            save_config(CFG)
        if ok:
            sent += 1
        else:
            bad.append(f"{ch.get('title') or ch['id']}: {e}")
    if sent:
        db.x("UPDATE sd_debt_days SET sent=? WHERE date=?", (fmt_time(now_local()), day))
    if bad:
        return 400 if not sent else 200, {"error": "Yuborilmadi — " + "; ".join(bad), "sent": sent}
    return 200, {"ok": True, "sent": sent}


def dq_kirim(d1, d2, stale=False):
    """Davrdagi to'lovlar jami (SalesDoc + Garnier) va mijoz bo'yicha {kalit|valyuta: summa}."""
    tot = {"uzs": 0.0, "usd": 0.0, "n": 0, "by": {}, "src": {}, "errors": [], "from": d1, "to": d2}
    srcs = ([(None, "SalesDoc")] if sd_cfg()["username"] else []) + \
        [(f, FIRMS[f]["name"]) for f in FIRMS if FIRMS[f]["kind"] == "salesdoc" and firm_on(f)]
    for f, nm in srcs:
        try:
            rows = sd_payments(d1, d2, f, stale=stale, max_age=120 if stale else 5)
        except SalesDocError as e:
            tot["errors"].append(f"{nm}: {e}")
            continue
        sx = tot["src"].setdefault(nm, {"uzs": 0.0, "usd": 0.0, "n": 0})
        for x in rows:
            tot[x["cur"]] += x["amount"]
            sx[x["cur"]] += x["amount"]
            sx["n"] += 1
            tot["n"] += 1
            k = f"{dq_fkey(x['client'])}|{x['cur']}"
            tot["by"][k] = tot["by"].get(k, 0.0) + x["amount"]
    for x in [tot, *tot["src"].values()]:
        x["uzs"], x["usd"] = round(x["uzs"], 2), round(x["usd"], 2)
    tot["ok"] = bool(srcs) and len(tot["errors"]) < len(srcs)
    return tot


def oy_chegarasi(oy, bugun):
    """'YYYY-MM' → (birinchi kun, oxirgi kun yoki bugun)."""
    d1 = date.fromisoformat(oy + "-01")
    oxiri = (d1.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    return d1.isoformat(), min(oxiri.isoformat(), bugun)


def dq_oy_tolov(on=""):
    """Oy boshidan shu kungacha to'langan pul: SalesDoc va Garnier'dagi haqiqiy to'lovlar + dashboard'da qo'lda
    kiritilganlar. Linko to'lovlari bu tizimdan olinmaydi — `yoq` da aytiladi."""
    bugun = now_local().date().isoformat()
    kun = min(_dq_date(on) or bugun, bugun)
    d1, _ = oy_chegarasi(kun[:7], bugun)
    k = dq_kirim(d1, kun, stale=True)
    k.pop("by")
    q = {"uzs": 0.0, "usd": 0.0, "n": 0}
    for r in db.q("SELECT source, currency, amount FROM dq_pay WHERE date BETWEEN ? AND ?", (d1, kun)):
        f = r["source"]
        if f in FIRMS and firm_on(f):       # ulangan firma to'lovi o'z tizimidan keladi — ikki marta sanalmasin
            continue
        q[r["currency"]] += r["amount"]
        q["n"] += 1
    return {**k, "qolda": {**q, "uzs": round(q["uzs"], 2), "usd": round(q["usd"], 2)},
            "uzs": round(k["uzs"] + q["uzs"], 2), "usd": round(k["usd"] + q["usd"], 2), "n": k["n"] + q["n"],
            "yoq": [FIRMS[f]["name"] for f in FIRMS if FIRMS[f]["kind"] != "salesdoc"]}


def dq_tolovlar(client, source, currency, oy):
    """Bitta mijozning bir oylik haqiqiy to'lovlari — SalesDoc yoki Garnier «Оплаты клиентов» dan."""
    if source not in ("salesdoc", *[f for f in FIRMS if FIRMS[f]["kind"] == "salesdoc"]):
        return {"rows": [], "from": "", "to": ""}
    d1, d2 = oy_chegarasi(oy, now_local().date().isoformat())
    k = dq_fkey(client)
    rows = [x for x in sd_payments(d1, d2, None if source == "salesdoc" else source, stale=True)
            if x["cur"] == currency and dq_fkey(x["client"]) == k]
    return {"rows": [{"date": x["date"], "amount": x["amount"]} for x in rows], "from": d1, "to": d2}


def dq_period_start(days, end=None):
    """`end` kunigacha (yo'q bo'lsa — bugungacha) oxirgi `days` kun boshi: kun boshi nusxasi bor eng yaqin kun
    (Excel kunidan oldin emas)."""
    end = date.fromisoformat(end) if end else now_local().date()
    want = (end - timedelta(days=days - 1)).isoformat()
    base = dq_info().get("base_day") or want
    r = db.q("SELECT MIN(date) AS d FROM sd_debt_days WHERE date>=? AND date<=?", (max(want, base), end.isoformat()))
    return (r[0]["d"] if r and r[0]["d"] else max(want, base)), want


def dq_snap_days():
    """Kalendarda tanlash mumkin bo'lgan o'tgan kunlar: kun boshi va kun oxiri (ertasi kun boshi) nusxasi borlari."""
    have = {r["date"] for r in db.q("SELECT date FROM sd_debt_days")} | {dq_info().get("base_day") or ""}
    base = dq_info().get("base_day") or ""
    return sorted(d for d in have if d and d >= base and _add_days(d, 1) in have)


def dq_list(admin=False, days=1, on="", fresh=False):
    """Qarzdorlik ro'yxati. `on` — o'tgan kun (YYYY-MM-DD): o'sha kun oxiridagi qarzlar va o'sha kungacha
    `days` kunda uchirilgani (kunlik nusxalardan). Bo'sh yoki bugun — hozirgi holat (SalesDoc'dan jonli)."""
    today = now_local().date().isoformat()
    days = days if days in DQ_PERIODS else 1
    on = _dq_date(on)
    if on > today:
        return {"connected": bool(sd_cfg()["username"]), "error": f"{_ddmm(on)} — kelajak sana: bu kun uchun qarzdorlik holati hali yo'q.",
                "clients": [], "summary": {}, "admin": admin, "vadalar": [], "on": on, "base_day": dq_info().get("base_day") or ""}
    on = on if on < today else ""
    d1, want = dq_period_start(days, on or None)
    rep, err = sd_paid_report(d1, on or today, live_age=0 if fresh else 120, view=True)
    if err:
        return {"connected": bool(sd_cfg()["username"]), "error": err, "clients": [], "summary": {},
                "empty": not dq_info().get("base_day"), "admin": admin, "vadalar": [], "on": on, "snap_days": dq_snap_days(),
                "base_day": dq_info().get("base_day") or ""}
    if not on and not rep["notes"]:      # manba ishlamay, eski ma'lumot ko'rsatilayotgan bo'lsa — va'dalarga tegilmaydi
        vd_sync(rep["clients"])     # va'dalar faqat hozirgi holat bo'yicha tozalanadi
    names = {}
    for n in [x["name"] for x in rep["javobgar"] if x["name"] != DQ_NONE] + \
            [dq_person(r["javobgar"]) for r in db.q("SELECT DISTINCT javobgar FROM dq_meta WHERE javobgar<>''")]:
        names.setdefault(_jkey(n), n)
    names = sorted(names.values(), key=str.lower)
    kirim = dq_kirim(rep["from"], on or today, stale=not fresh)     # davri uchirilgan qarz bilan bir xil
    by = kirim.pop("by")
    for c in rep["clients"]:
        c["kirim"] = round(by.get(f"{dq_fkey(c['client'])}|{c['currency']}", 0.0), 2)
        if c.get("parts"):          # to'lovda agent yo'q — bugun qarzi kamaygan agentlarga bo'linadi
            u = ulush(c["kirim"], {p["agent"]: p["paid"] for p in c["parts"]}, c["agent"])
            for p in c["parts"]:
                p["kirim"] = u.get(p["agent"], 0.0)
    return {"connected": True, "clients": rep["clients"], "kirim": kirim, "summary": rep["summary"], "base_label": rep["base_label"],
            "start_at": rep["start_at"], "end_at": rep["end_at"], "javobgars": names, "holats": DQ_HOLAT[:2], "sources": DQ_SRC,
            "admin": admin, "vadalar": vd_list() if admin else [],
            "days": days, "from": rep["from"], "from_want": want, "own": [dq_ckey(x) for x in DQ_OWN_SHOPS],
            "upd_at": dq_info().get("upd_at", ""), "on": on, "base_day": rep["base_day"], "snap_days": dq_snap_days(),
            "notes": rep["notes"], "davr": rep["davr"], "late": rep["late"], "yoqolgan": rep["yoqolgan"],
            "ortiq": _ortiq() if not on else None, "refreshing": DQ_BG["busy"],
            "firms": {f: firm_public(f) for f in FIRMS}}


def _ortiq():
    """SalesDoc'da qarzidan ko'p to'lagan mijozlar (ortiqcha to'lov) — qarz summasiga aralashmaydi."""
    l = SD_OPEN_CACHE.get("ortiq") or []
    t = {"n": len({dq_fkey(x["client"]) for x in l}), "uzs": 0.0, "usd": 0.0}
    for x in l:
        t[x["currency"]] = round(t[x["currency"]] + x["amount"], 2)
    return {**t, "rows": sorted(l, key=lambda x: -x["amount"])[:200]}


def dq_orders(ckey, source, currency, on=""):
    """Mijozning SalesDoc buyurtmalari: yuk chiqqan sana, to'lov muddati, summa, qoldi va kunma-kun uchirilgan
    pullar (fakt). Kunlik uchirilgani kun boshi nusxalari farqidan: d kuni nusxasi — d-1 kun oxiridagi holat."""
    ck, today = dq_ckey(ckey), now_local().date().isoformat()
    if source != "salesdoc":
        return {"orders": [], "pays": []}
    base = db.q("SELECT odate, amount FROM dq_base WHERE ckey=? AND source='salesdoc' AND currency=? ORDER BY odate",
                (ck, currency))
    info = dq_info()
    base_day = info.get("base_day") or today
    days = [r["date"] for r in db.q("SELECT date FROM sd_debt_days WHERE date>? AND date<=? ORDER BY date", (base_day, today))]
    snaps = {}
    for d in days:
        g = {}
        for r in db.q("SELECT client, currency, odate, debt FROM sd_debt_snap WHERE date=?", (d,)):
            if dq_ckey(r["client"]) == ck and r["currency"] == currency:
                g[r["odate"]] = g.get(r["odate"], 0.0) + r["debt"]
        snaps[d] = g
    live, srok, summa, closed, firm = {}, {}, {}, {}, ""
    on = _dq_date(on) if _dq_date(on) < today else ""
    now_rows = sd_open_view(120)[0]
    if on:                      # o'tgan kun: qoldi va muddat o'sha kun oxiri bo'yicha
        for r in now_rows.values():
            if r.get("srok") and dq_ckey(r["client"]) == ck and r["currency"] == currency:
                srok[r["odate"]] = min(srok.get(r["odate"]) or r["srok"], r["srok"])
        now_rows, days, today = _sd_snap(_add_days(on, 1)), [d for d in days if d <= on], on
    for r in now_rows.values():
        if dq_ckey(r["client"]) == ck and r["currency"] == currency:
            o = r["odate"]
            live[o] = live.get(o, 0.0) + r["debt"]
            summa[o] = summa.get(o, 0.0) + r["summa"]
            closed[o] = closed.get(o, 0.0) + r.get("closed", 0.0)
            if r.get("srok"):
                srok[o] = min(srok.get(o) or r["srok"], r["srok"])
            firm = firm or r.get("firm") or ""
    orders, pays = [], {}
    for b in base:
        o, amt = b["odate"], b["amount"]
        prev = amt                              # Excel: base_day kuni boshidagi holat
        for d in days + ["live"]:
            cur = min((live if d == "live" else snaps[d]).get(o, 0.0), amt)
            # d kuni 00:05 dagi nusxa — oldingi kun oxiri; hozirgi holat bilan farq — bugun uchirilgani
            paid_day = today if d == "live" else (date.fromisoformat(d) - timedelta(days=1)).isoformat()
            if prev - cur > 0.005:
                x = pays.setdefault(paid_day, {"date": paid_day, "amount": 0.0, "orders": []})
                x["amount"] += prev - cur
                x["orders"].append(o)
            prev = cur
        left = min(live.get(o, 0.0), amt)
        orders.append({"odate": o, "srok": srok.get(o, ""), "base": round(amt, 2), "left": round(left, 2),
                       "paid": round(max(amt - left, 0.0), 2), "summa": round(summa.get(o, 0.0), 2),
                       "closed": round(closed.get(o, 0.0), 2), "overdue": bool(srok.get(o) and srok[o] < today and left > 0.005)})
    pl = sorted(pays.values(), key=lambda x: x["date"], reverse=True)
    for x in pl:
        x["amount"] = round(x["amount"], 2)
    return {"orders": orders, "pays": pl, "firm": firm, "base_day": base_day}


def vd_sync_now():
    """Qarzlar ro'yxati yangilangandan keyin (Excel yuklash, kun boshi nusxasi) — xatosi sinxronlashga ta'sir qilmaydi."""
    try:
        t = now_local().date().isoformat()
        rep, err = sd_paid_report(t, t, live_age=600)
        if not err:
            vd_sync(rep["clients"])
    except Exception as e:
        print(f"[to'lov va'dasi] {e}", flush=True)
