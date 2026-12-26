"""Qarz manbalari: SalesDoc, Garnier, Linko, kunlik nusxalar, mijoz kaliti va javobgarlar."""
import http.client
import json
import re
import threading
import time
from datetime import date, timedelta
from urllib.parse import urlsplit

from qarzdorlik.hisob import balans_boyicha
from umumiy.asos import CFG, db, fmt_time, now_local, sana_ok, save_config
from umumiy.matn import _fmt_phone
from umumiy.salesdoc import _sd_date, _sd_http, _sd_is_login, _sd_num, SalesDocError, sd_cfg, sd_get, sd_login, SD_UA


# ----------------------------------------------------------------- Qarzdorlik: SalesDoc + qo'lda yuritiladigan qarzlar
# SalesDoc "Долги по заказам" (/clients/computation) har buyurtma bo'yicha faqat JAMI yopilgan summani beradi —
# qaysi kuni yopilgani yo'q. Shuning uchun har kuni ertalab (00:05) yopilmagan buyurtmalar nusxasi bazaga yoziladi.
# Hisob faqat Excel'ning «sales» varag'idagi qarzlar bo'yicha: boshlang'ich qarz (Excel) -> qancha uchirildi -> qancha qoldi.
# Excel'da yo'q qarzlar (yangi yuklar, Excel'ga kirmagan buyurtmalar) hisobga kirmaydi.
# SalesDoc qatori: kalit — mijoz + valyuta + buyurtma sanasi. Shu kalit bo'yicha SalesDoc'da hozir ochiq qolgan qarz —
# «qoldi» (Excel summasidan oshmaydi); ro'yxatdan chiqib ketgan bo'lsa — 0 (to'liq uchirilgan).
# Kunlik/oylik hisobot: har kuni 00:05 da olingan nusxa (kun boshi holati) bilan solishtiriladi.
# Qo'lda yuritiladigan qatorlar (o'zimizning do'kon va xodimlar, Garnier, Linko): uchirilgani dashboard'da kiritiladi.
# Mijozga javobgar, holat, beriladigan sana va izoh dashboard'da saqlanadi.
# SalesDoc'dagi ma'lumot o'zgarmaydi (faqat o'qiladi).
SD_DEBT_PATH = ("/clients/computation/AjaxIndex?type=debt&length=-1&status={st}&page=index&noFormatting=y"
                "&search[value]=&search[regex]=false&datestart=&endstart=&datestart_srok=&endstart_srok=")
# «Балансы клиентов»: mijozning haqiqiy balansi, vozvrat va yukka bog'lanmagan to'lovlar bilan (faqat balansi 0 bo'lmaganlar)
SD_BALANS_PATH = "/clients/transactions/JsonData?access=Y"
SD_DEBT_SNAP_AT = (0, 5)          # har kuni 00:05 dan keyin kun boshi nusxasi
SD_DEBT_KEEP_DAYS = 400
SD_DEBT_STATE = {"try_at": 0, "send_try": 0, "error": None}
SD_OPEN_CACHE = {}
DQ_HOLAT = ["Unadigan", "Unmaydigon", "Nomalum"]
DQ_SRC = {"salesdoc": "SalesDoc", "qolda": "Qo'lda", "garnier": "Garnier", "linko": "Linko"}
DQ_NONE = "— (belgilanmagan)"
# «O'zimizning magazinlar» tugmasi shu mijozlarni ko'rsatadi (nomi dq_ckey bo'yicha solishtiriladi)
DQ_OWN_SHOPS = ["Ubaydulloh UZ", "Nodirxon Do'kon", "Sherxon Do'kon Bozor", "Rafiq", "Aravon Mini Market"]
# SalesDoc'da bir nechta mijoz bo'lib turgan, dashboard'da bitta ko'rinadigan mijozlar: {SalesDoc nomi: dashboard nomi}.
# Excel'da bu mijoz qo'lda yozilgan bo'lsa ham, qarzi SalesDoc buyurtmalari bo'yicha kuzatiladi (dq_alias_fix).
DQ_ALIAS = {"Rafiq Чархий": "Rafiq", "Rafiq Навоий": "Rafiq", "Rafiq Космонавт": "Rafiq"}
DQ_STAFF = "Hodimlar"           # javobgari yoki agenti shu — hodim qarzi
DQ_STAFF_RE = re.compile(r"ишхак|ишхақ|ishhaq|ishxaq|ishhak|ishxak")   # nomida «иш хаки»
DQ_PERIODS = (1, 7, 15, 30)
DQ_OLD_FROM = "2026-01-01"      # Excel'ga kirmagan eski yuklar — shu sanadan (yil boshidan) beri chiqqanlari
DQ_OLD_SKIP_AGENTS = ("Ofis",)  # ichki hisoblar (tekshiruv, sklad, «Ritmga o'tgan tovarlar») — qarzdorlikka kirmaydi


def dq_is_staff(client, javobgar=None, agent=None):
    """Hodim qarzi — mijoz nomida «иш хаки» (ish haqi) bo'lsa yoki javobgari «Hodimlar» bo'lsa (agentiga qaralmaydi)."""
    return bool(DQ_STAFF_RE.search(dq_ckey(client))) or _jkey(javobgar or "") == _jkey(DQ_STAFF)


def _sd_cur(c):
    return "usd" if re.search(r"доллар|usd|\$", c or "", re.I) else "uzs"


def dq_ckey(name):
    """Mijoz kaliti: kichik harf, faqat harf va raqamlar (Excel va SalesDoc'dagi yozilishi bir xil bo'lsin)."""
    s = (name or "").lower().replace("ё", "е")
    for a in "ʻ’`ʼ‘'\\":
        s = s.replace(a, "")
    s = re.sub(r"[\W_]+", "", s)
    return _DQ_ALIAS_K.get(s, s) if _DQ_ALIAS_K else s


def _dq_key0(name):
    s = (name or "").lower().replace("ё", "е")
    for a in "ʻ’`ʼ‘'\\":
        s = s.replace(a, "")
    return re.sub(r"[\W_]+", "", s)


_DQ_ALIAS_K = {}
_DQ_ALIAS_K.update({_dq_key0(a): _dq_key0(b) for a, b in DQ_ALIAS.items()})
DQ_ALIAS_TARGETS = {_dq_key0(b): b for b in DQ_ALIAS.values()}


def _sd_debt_rows(status, timeout=240):
    raw = sd_get(SD_DEBT_PATH.format(st=status), "qarzlar ro'yxatini", xhr=True, timeout=timeout)
    try:
        data = json.loads(raw).get("data")
    except (ValueError, AttributeError):
        data = None
    if not isinstance(data, list):
        raise SalesDocError("SalesDoc qarzlar ro'yxati tushunarsiz ko'rinishda keldi (sahifa tuzilishi o'zgargan bo'lishi mumkin).")
    return [r for r in data if isinstance(r, dict) and r.get("id")]


def _sd_balans(raw):
    """{(mijoz ID, valyuta): qarzi} — «Балансы клиентов» javobidan. 0 — ID, 12-ustundan boshlab har valyuta balansi."""
    try:
        j = json.loads(raw)
        cur = [_sd_cur(n) for n in j["currencyNames"]]
        out = {}
        for r in j["data"]:
            for i, c in enumerate(cur):
                k = (str(r[0]), c)
                out[k] = out.get(k, 0.0) - _sd_num(r[12 + i])
        return out
    except (ValueError, KeyError, TypeError, IndexError, AttributeError):
        raise SalesDocError("SalesDoc mijozlar balansi tushunarsiz ko'rinishda keldi.")


def _balans_bilan(nom, ol, yuklar):
    """{yuk ID: qolgan qarzi} — balansga qarab kamayganlari. Balans olinmasa qarz yuklar bo'yicha qoladi (bo'sh natija)."""
    try:
        d = balans_boyicha(yuklar, _sd_balans(ol(SD_BALANS_PATH, "mijozlar balansini")))
        if d is None:
            raise SalesDocError("mijozlar balansi chala keldi")
        return d
    except SalesDocError as e:
        print(f"[qarzdorlik] {nom}: {e} — qarz yuklar bo'yicha qoldi", flush=True)
        return {}


def sd_open_debts(max_age=0):
    """SalesDoc'dagi yopilmagan buyurtmalar (qarzlar) — hozirgi holat. {buyurtma_id: {...}}"""
    hit = SD_OPEN_CACHE.get("v")
    if max_age and hit and time.time() - hit[0] < max_age:
        return hit[1]
    out, ortiq = {}, []
    for r in _sd_debt_rows(2):
        dolg = _sd_num(r.get("dolg"))
        if dolg > 0.005:              # musbat — ortiqcha to'lov: qarzga aralashmaydi, alohida ko'rsatiladi
            ortiq.append({"client": " ".join(str(r.get("client") or "").split()), "currency": _sd_cur(r.get("currency")),
                          "amount": round(dolg, 2)})
        if dolg >= -0.005:            # manfiy — mijoz qarzi
            continue
        out[str(r["id"])] = {"client_id": str(r.get("client_id") or ""), "client": (r.get("client") or "").strip(),
                             "tel": _fmt_phone(r.get("tel")), "agent": (r.get("agent") or "").strip(),
                             "exp": (r.get("exp") or "").strip(), "currency": _sd_cur(r.get("currency")),
                             "odate": _sd_date(r.get("date"))[:10], "summa": -_sd_num(r.get("summa")), "debt": -dolg,
                             "srok": _sd_date(r.get("date_exp"))[:10], "closed": abs(_sd_num(r.get("computation"))),
                             "firm": (r.get("firm_name") or "").strip()}
    prev = len(hit[1]) if hit else (db.q("SELECT rows FROM sd_debt_days ORDER BY date DESC LIMIT 1") or [{"rows": 0}])[0]["rows"]
    _src_full("SalesDoc", len(out), prev or 0)
    for k, d in _balans_bilan("SalesDoc", lambda p, w: sd_get(p, w, xhr=True), [
            (k, r["client_id"], r["currency"], r["odate"], r["debt"]) for k, r in out.items()]).items():
        out[k]["debt"] = d
    out = {k: r for k, r in out.items() if r["debt"] > 0.005}
    SD_OPEN_CACHE["v"], SD_OPEN_CACHE["ortiq"] = (time.time(), out), ortiq
    return out


SRC_LOW = {}


def _src_full(name, n, prev):
    """Manba ro'yxati to'liqmi: ochiq buyurtmalar soni birdan 30% dan ko'p kamaysa — chala javob deb qabul qilinmaydi
    (yo'qolgan buyurtma «to'landi» bo'lib ko'rinmasin). 15 daqiqa davomida shu holat takrorlansa — haqiqiy deb olinadi."""
    if prev < 100 or n >= prev * 0.7:
        SRC_LOW.pop(name, None)
        return
    lo = SRC_LOW.get(name)
    if not lo or abs(lo[0] - n) > max(3, lo[0] * 0.05):
        SRC_LOW[name] = lo = (n, time.time())
    if time.time() - lo[1] < 900:
        raise SalesDocError(f"{name} chala javob berdi ({prev} o'rniga {n} ta buyurtma) — oxirgi to'liq ma'lumot ko'rsatilyapti")
    SRC_LOW.pop(name, None)


DQ_STALE = 3600        # shuncha soniyagacha eski ma'lumot sahifaga darhol beriladi, yangisi fonda olinadi
DQ_BG = {"busy": False, "try_at": 0, "error": ""}
DQ_BG_LOCK = threading.Lock()


def dq_bg_refresh(pays=None):
    """SalesDoc, Garnier, Linko qarzlari va to'lovlarini fonda yangilaydi (bir vaqtda bittasi). pays — (d1, d2)."""
    with DQ_BG_LOCK:
        if DQ_BG["busy"] or time.time() - DQ_BG["try_at"] < 20:
            return
        DQ_BG.update(busy=True, try_at=time.time())

    def run():
        try:
            err = ""
            if sd_cfg()["username"]:
                try:
                    sd_open_debts()
                except SalesDocError as e:
                    err = str(e)
            for f in FIRMS:
                if firm_on(f):
                    firm_open(f)
            for f in ([None] if sd_cfg()["username"] else []) + [f for f in FIRMS if FIRMS[f]["kind"] == "salesdoc" and firm_on(f)]:
                if pays:
                    try:
                        ro = _pay_ol(*pays, f)
                        if ro is not None:
                            SD_PAY_CACHE[(f or "salesdoc", *pays)] = (time.time(), ro)
                    except SalesDocError:
                        pass
            DQ_BG["error"] = err
        except Exception as e:
            DQ_BG["error"] = str(e)
        finally:
            DQ_BG["busy"] = False
    threading.Thread(target=run, daemon=True).start()


def sd_open_view(max_age):
    """Sahifa uchun: (buyurtmalar, olingan vaqti, ogohlantirish). SalesDoc javobi kutilmaydi: oxirgi ma'lumot bor
    bo'lsa — o'sha (yangisi fonda olinadi); SalesDoc ishlamasa — oxirgi to'g'ri holat yoki oxirgi kun nusxasi."""
    hit = SD_OPEN_CACHE.get("v")
    if hit and max_age and time.time() - hit[0] < DQ_STALE:
        if time.time() - hit[0] >= max_age:
            dq_bg_refresh()
        w = DQ_BG["error"] if time.time() - hit[0] >= max_age else ""
        return hit[1], fmt_time(now_local() - timedelta(seconds=time.time() - hit[0])), w
    try:
        return sd_open_debts(max_age), fmt_time(now_local()), ""
    except SalesDocError as e:
        hit = SD_OPEN_CACHE.get("v")
        if hit:
            return hit[1], fmt_time(now_local() - timedelta(seconds=time.time() - hit[0])), str(e)
        r = db.q("SELECT date, taken FROM sd_debt_days WHERE taken LIKE '____-__-__T%' ORDER BY date DESC LIMIT 1")
        if not r:
            raise
        return _sd_snap(r[0]["date"]), r[0]["taken"], str(e)


def _snap_insert(c, day, rows):
    c.executemany("INSERT OR REPLACE INTO sd_debt_snap(date, oid, client_id, client, tel, agent, exp, currency, odate, summa, debt, srok) "
                  "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                  [(day, k, r["client_id"], r["client"], r["tel"], r["agent"], r["exp"], r["currency"], r["odate"],
                    r["summa"], r["debt"], r.get("srok") or "") for k, r in rows.items()])


def sd_debt_snapshot(day):
    rows = sd_open_debts()
    taken = fmt_time(now_local())
    with db.lock:
        c = db.conn
        c.execute("DELETE FROM sd_debt_snap WHERE date=?", (day,))
        _snap_insert(c, day, rows)
        c.execute("INSERT OR REPLACE INTO sd_debt_days(date, taken, rows, sent) VALUES(?,?,?,"
                  "(SELECT sent FROM sd_debt_days WHERE date=?))", (day, taken, len(rows), day))
        old = (now_local().date() - timedelta(days=SD_DEBT_KEEP_DAYS)).isoformat()
        c.execute("DELETE FROM sd_debt_snap WHERE date<?", (old,))
        c.execute("DELETE FROM sd_debt_days WHERE date<?", (old,))
        c.commit()
    return len(rows)


def _sd_snap(day):
    return {r["oid"]: r for r in db.q("SELECT * FROM sd_debt_snap WHERE date=?", (day,))}


def dq_meta():
    return {r["ckey"]: r for r in db.q("SELECT * FROM dq_meta")}


def _jkey(n):
    return " ".join((n or "").lower().split())


DQ_PERSON = {"umid tolipov": "Tolipov Umidjon"}      # bitta odamning boshqacha yozilgan ismi (egasi tasdiqlagan)


def dq_person(name):
    name = " ".join((name or "").split())
    return DQ_PERSON.get(_jkey(name), name)


def dq_jav_name(name):
    """Javobgar nomi: katta-kichik harf yoki bo'shliq farqi bilan yozilgan bo'lsa ham — bazadagi yozilishi bilan bitta."""
    name = dq_person(name)[:100]
    for r in db.q("SELECT DISTINCT javobgar FROM dq_meta WHERE javobgar<>''"):
        if _jkey(r["javobgar"]) == _jkey(name):
            return r["javobgar"]
    return name


def dq_info():
    return {r["k"]: r["v"] for r in db.q("SELECT k, v FROM dq_info")}


def sd_paid_info():
    days = db.q("SELECT date, taken, rows, sent FROM sd_debt_days ORDER BY date")
    info = dq_info()
    return {"connected": bool(sd_cfg()["username"]), "days": days, "first": info.get("base_day"),
            "label": info.get("label"), "error": SD_DEBT_STATE["error"]}


def _next_day(d):
    return (date.fromisoformat(d) + timedelta(days=1)).isoformat()


def _ddmm(d):
    return f"{d[8:]}.{d[5:7]}.{d[:4]}"


def dq_alias_fix(live_rows=None):
    """DQ_ALIAS mijozlari: dq_base'dagi SalesDoc'dan boshqa (qo'lda) qatorlari o'rniga SalesDoc buyurtmalari qo'yiladi.
    Boshlang'ich summa — Excel kunidan keyingi birinchi kun boshi nusxasidagi qarz (nusxa yo'q bo'lsa — hozirgi qarz).
    Qayta chaqirilsa hech narsa qilmaydi (qo'lda qator qolmagan bo'lsa)."""
    tg = list(DQ_ALIAS_TARGETS)
    if not tg:
        return False
    qm = ",".join("?" * len(tg))
    old = db.q(f"SELECT * FROM dq_base WHERE ckey IN ({qm}) AND source<>'salesdoc'", tg)
    if not old:
        return False
    base_day = dq_info().get("base_day") or ""
    xl_day = dq_info().get("xl_day") or ""
    snap = db.q("SELECT MIN(date) AS d FROM sd_debt_snap WHERE date>=?", (base_day,))
    day = snap[0]["d"] if snap and snap[0]["d"] else ""
    rows = list(_sd_snap(day).values()) if day else list((live_rows if live_rows is not None else sd_open_debts(0)).values())
    new = {}
    for r in rows:
        ck = dq_ckey(r.get("client"))
        if ck not in DQ_ALIAS_TARGETS or float(r.get("debt") or 0) <= 0.005:
            continue
        if xl_day and (r.get("odate") or "") > xl_day:      # keyingi yuklar hisobotda «yangi yuk» bo'lib qo'shiladi
            continue
        x = new.setdefault((ck, r["currency"], r.get("odate") or ""), {"agent": r.get("agent") or "", "tel": r.get("tel") or "", "amount": 0.0})
        x["amount"] += float(r["debt"])
        x["tel"] = x["tel"] or r.get("tel") or ""
    fixed = {ck for ck, _, _ in new}
    if not fixed:
        return False                     # SalesDoc'da hali topilmadi — qo'lda qatorlar o'z joyida qoladi
    tel = {o["ckey"]: o["tel"] for o in old if o["tel"]}
    with db.lock:
        c = db.conn
        c.executemany("DELETE FROM dq_base WHERE ckey=? AND source<>'salesdoc'", [(ck,) for ck in fixed])
        c.executemany("DELETE FROM dq_base WHERE ckey=? AND source='salesdoc'", [(ck,) for ck in fixed])
        c.executemany("INSERT INTO dq_base(ckey, source, currency, odate, client, agent, tel, amount) VALUES(?,?,?,?,?,?,?,?)",
                      [(k[0], "salesdoc", k[1], k[2], DQ_ALIAS_TARGETS[k[0]], x["agent"], x["tel"] or tel.get(k[0], ""),
                        round(x["amount"], 2)) for k, x in new.items()])
        c.commit()
    print(f"[qarzdorlik] {', '.join(DQ_ALIAS_TARGETS[k] for k in fixed)} SalesDoc buyurtmalariga o'tkazildi "
          f"({day or 'hozirgi qarz'}, {len(new)} qator)", flush=True)
    return True


# --- Garnier va Linko: qarzlari boshqa tizimlarda (Garnier — alohida SalesDoc, Linko — app.linko.uz).
# Ulangan bo'lsa Excel'dagi Garnier/Linko qatorlari o'sha tizimdagi ochiq qarz bo'yicha kuzatiladi (qo'lda kiritish
# shart emas). Excel qatorlarida yuk sanasi yo'q, shuning uchun mijoz bo'yicha solishtiriladi: Excel kunigacha
# (shu kun ham) chiqqan buyurtmalardagi qolgan qarz — «qoldi». Excel summasidan ortig'i «eski yuk» bo'lib, Excel'dan
# keyingi yuklar «yangi yuk» bo'lib qo'shiladi. Mijoz o'sha tizimda topilmasa — avvalgidek qo'lda. Ikkala tizimdan ham faqat O'QILADI.
FIRMS = {"garnier": {"name": "Garnier", "kind": "salesdoc", "cfg": "salesdoc_garnier", "host": "rafiqgarnier.salesdoc.io"},
         "linko": {"name": "Linko", "kind": "linko", "cfg": "linko", "host": ""}}
FIRM_STATE = {f: {"error": None, "ok_at": None, "fail_at": 0, "try_at": 0} for f in FIRMS}
FIRM_CACHE = {}
FIRM_SESS = {f: {"cookies": {}, "key": None} for f in FIRMS}
FIRM_LOCKS = {f: threading.Lock() for f in FIRMS}


def firm_cfg(f):
    c = {"host": FIRMS[f]["host"], "username": "", "password": "", "token": "", "connected_at": None}
    c.update(CFG.get(FIRMS[f]["cfg"]) or {})
    return c


def firm_on(f):
    c = firm_cfg(f)
    return bool(c["host"] and c["username"] and c["password"])


def dq_fkey(name):
    """Garnier/Linko mijozini solishtirish kaliti: Excel'dagi nom oxiridagi «(9828)» kabi kod hisobga olinmaydi."""
    return dq_ckey(re.sub(r"\s*\([^()]*\)\s*$", "", name or ""))


def _firm_sd_get(f, path, what, timeout=240):
    c, s = firm_cfg(f), FIRM_SESS[f]
    with FIRM_LOCKS[f]:
        if s["key"] != (c["host"], c["username"]):
            s.update(cookies={}, key=(c["host"], c["username"]))
        st = 0
        for _ in range(2):
            if not s["cookies"]:
                s["cookies"] = sd_login(c["host"], c["username"], c["password"])
            st, _, _, page = _sd_http(c["host"], "GET", path, cookies=s["cookies"], timeout=timeout, xhr=True)
            if st == 200 and not _sd_is_login(page):
                return page
            if st in (403, 404):
                break
            s["cookies"] = {}
    raise SalesDocError(f"{FIRMS[f]['name']} SalesDoc {what} bermadi (HTTP {st}).")


def _lk_http(server, method, path, body=None, token=None, timeout=90):
    hdr = {"User-Agent": SD_UA, "Accept": "application/json", "Content-Type": "application/json"}
    if token:
        hdr["Authorization"] = "Token " + token
    try:
        conn = http.client.HTTPSConnection(f"{server}.linko.uz", timeout=timeout)
        try:
            conn.request(method, "/ru/api/v1/" + path.lstrip("/"), json.dumps(body).encode("utf-8") if body is not None else None, hdr)
            r = conn.getresponse()
            raw = r.read()
        finally:
            conn.close()
    except Exception as e:
        raise SalesDocError(f"Linko serveriga ulanib bo'lmadi ({type(e).__name__}). Internetni va server nomini tekshiring.")
    try:
        j = json.loads(raw.decode("utf-8", "ignore") or "null")
    except ValueError:
        j = None
    return r.status, j


def lk_login(server, username, password):
    st, j = _lk_http(server, "POST", "main/user/auth/", {"can_handle_2fa": True, "username": username, "password": password})
    if isinstance(j, dict) and j.get("verify_by_sms"):
        raise SalesDocError("Linko bu akkaunt uchun SMS kod so'rayapti — bunday akkaunt bilan avtomatik ulanib bo'lmaydi. "
                            "SMS so'ramaydigan foydalanuvchi bilan ulang.")
    tok = j.get("token") if isinstance(j, dict) else None
    if st != 200 or not tok:
        raise SalesDocError("Linko login yoki parolni qabul qilmadi. Server nomi, login va parolni tekshiring.")
    return str(tok)


def _lk_get(f, path, timeout=90, nima="buyurtmalar ro'yxatini"):
    c = firm_cfg(f)
    st = 0
    with FIRM_LOCKS[f]:
        for i in range(2):
            tok = c.get("token") or ""
            if not tok:
                tok = c["token"] = lk_login(c["host"], c["username"], c["password"])
                CFG.setdefault(FIRMS[f]["cfg"], {})["token"] = tok
                save_config(CFG)
            st, j = _lk_http(c["host"], "GET", path, token=tok, timeout=timeout)
            if st == 200 and isinstance(j, dict):
                return j
            if st in (401, 403) and i == 0:      # kalit eskirgan — qayta kiramiz
                c["token"] = ""
                continue
            break
    raise SalesDocError(f"Linko {nima} bermadi (HTTP {st}).")


def firm_rows(f, all_orders=False):
    """[(kalit, valyuta, yuk sanasi, qolgan qarz, agent, buyurtma summasi, mijoz nomi, buyurtma ID)] — ochiq qarzli buyurtmalar
    (all_orders — hammasi, qarzsizlari ham)."""
    out = []
    if FIRMS[f]["kind"] == "salesdoc":
        raw = _firm_sd_get(f, SD_DEBT_PATH.format(st=1 if all_orders else 2), "qarzlar ro'yxatini", timeout=300)
        try:
            data = json.loads(raw).get("data")
        except (ValueError, AttributeError):
            data = None
        if not isinstance(data, list):
            raise SalesDocError(f"{FIRMS[f]['name']} SalesDoc qarzlar ro'yxati tushunarsiz ko'rinishda keldi.")
        data = [r for r in data if isinstance(r, dict) and r.get("id")]
        kam = _balans_bilan(FIRMS[f]["name"], lambda p, w: _firm_sd_get(f, p, w), [
            (str(r["id"]), str(r.get("client_id") or ""), _sd_cur(r.get("currency")), _sd_date(r.get("date"))[:10],
             -_sd_num(r.get("dolg"))) for r in data])
        for r in data:
            dolg = _sd_num(r.get("dolg"))
            debt = kam.get(str(r["id"]), -dolg if dolg < -0.005 else 0.0)
            if debt > 0.005 or all_orders:
                out.append((dq_fkey(r.get("client")), _sd_cur(r.get("currency")), _sd_date(r.get("date"))[:10], debt,
                            " ".join(str(r.get("agent") or "").split()), abs(_sd_num(r.get("summa"))),
                            " ".join(str(r.get("client") or "").split()), str(r["id"])))
        return out
    path, n = "sales/order/?exclude_cancelled=True&status=3&page_size=500", 0     # status 3 — yetkazilgan
    while path and n < 400:
        j = _lk_get(f, path)
        n += 1
        for o in j.get("results") or []:
            if not isinstance(o, dict):
                continue
            bal = max(_sd_num(o.get("total_balance")), 0.0)
            if bal <= 0.005 and not all_orders:
                continue
            cl, cur, u = o.get("client"), o.get("currency"), o.get("user")
            cur = (cur.get("name") if isinstance(cur, dict) else cur) or ""
            ag = " ".join(f"{u.get('first_name') or ''} {u.get('second_name') or ''}".split()) if isinstance(u, dict) else ""
            nm = " ".join(str(cl.get("name") or "").split()) if isinstance(cl, dict) else ""
            out.append((dq_fkey(nm), "usd" if re.search(r"usd|dollar|\$", str(cur), re.I) else "uzs",
                        str(o.get("created_date") or "")[:10], bal, ag, max(_sd_num(o.get("total_price")), bal), nm,
                        str(o.get("id") or "")))
        nx = j.get("next")
        if nx:
            u = urlsplit(str(nx))
            path = u.path.split("/api/v1/", 1)[-1] + (f"?{u.query}" if u.query else "")
        else:
            path = ""
    return out


def _firm_group(rows):
    g = {}
    for k, cur, od, d, *_ in rows:
        if d > 0.005:
            g[(k, cur, od)] = g.get((k, cur, od), 0.0) + d
    return g


def _firm_open_meta(rows):
    """Ochiq buyurtmalar: {(kalit, valyuta, sana): {summa, mijoz, agent}} — bugun chiqqan yangi yuklar uchun."""
    out = {}
    for r in rows:
        if r[3] > 0.005:
            x = out.setdefault(r[:3], {"summa": 0.0, "client": r[6], "agent": r[4], "tel": "", "ids": []})
            x["summa"] += r[5]
            if len(r) > 7 and r[7]:
                x["ids"].append((r[7], r[3], r[5]))
    return out


def firm_open_meta(f):
    hit = FIRM_CACHE.get(f)
    return hit[2] if hit and len(hit) > 2 else {}


def firm_open_view(f, max_age):
    """firm_open, lekin eski ma'lumot bor bo'lsa kutmaydi (yangisi fonda olinadi)."""
    hit = FIRM_CACHE.get(f)
    if hit and max_age and time.time() - hit[0] < DQ_STALE:
        if time.time() - hit[0] >= max_age:
            dq_bg_refresh()
        return hit[1]
    return firm_open(f, max_age)


def firm_open(f, max_age=0):
    """{(kalit, valyuta, yuk sanasi): qolgan qarz} — hozirgi holat. Olib bo'lmasa — oxirgi olingani yoki None."""
    hit, st = FIRM_CACHE.get(f), FIRM_STATE[f]
    if hit and max_age and time.time() - hit[0] < max_age:
        return hit[1]
    if time.time() - st["fail_at"] < 120:
        return hit[1] if hit else None
    try:
        rows = firm_rows(f)
        g = _firm_group(rows)
        _src_full(FIRMS[f]["name"], len(g), len(hit[1]) if hit else 0)
    except SalesDocError as e:
        st.update(error=f"{now_local().strftime('%d.%m %H:%M')} · {e}", fail_at=time.time())
        return hit[1] if hit else None
    FIRM_CACHE[f] = (time.time(), g, _firm_open_meta(rows))
    st.update(error=None, ok_at=fmt_time(now_local()))
    return g


def firm_known(f):
    try:
        return set(json.loads(dq_info().get(f"firm_keys:{f}") or "[]"))
    except ValueError:
        return set()


DQ_MATCH_DAYS = 7      # «Qo'lda» qator: shu nomli, shu valyutadagi va yuk sanasi ±7 kun ichidagi buyurtma qidiriladi


def orders_save(f, rows):
    """f tizimidagi hamma buyurtmalar (yopilganlari ham): [(mijoz kaliti, valyuta, yuk sanasi, summa, mijoz, agent[, ID])],
    kalit + valyuta + sana bo'yicha jamlangan. Excel kunidan keyingi yuklarda har buyurtma ID va summasi ham saqlanadi:
    keyin kiritilgan buyurtma o'sha kunning boshqa yuklaridan aniq ajratiladi."""
    g, xl_day = {}, dq_info().get("xl_day") or ""
    for k, cur, od, sm, nm, ag, *oid in rows:
        if k and od:
            x = g.setdefault((k, cur, od), [k, cur, od, 0.0, nm, ag, []])
            x[3] = round(x[3] + (sm or 0.0), 2)
            x[5] = x[5] or ag
            if oid and od > xl_day:
                x[6].append([str(oid[0]), round(sm or 0.0, 2)])
    keys = sorted(g.values())
    with db.lock:
        db.conn.execute("INSERT OR REPLACE INTO dq_info(k, v) VALUES(?,?)", (f"orders:{f}", json.dumps(keys, ensure_ascii=False)))
        db.conn.commit()


def orders_index(f):
    """{(mijoz kaliti, valyuta): [yuk sanalari]}"""
    try:
        keys = json.loads(dq_info().get(f"orders:{f}") or "[]")
    except ValueError:
        keys = []
    out = {}
    for x in keys:
        out.setdefault((x[0], x[1]), []).append(x[2])
    return out


def orders_all(f):
    """{(mijoz kaliti, valyuta, yuk sanasi): {summa, mijoz, agent}} — hamma buyurtmalar (kunlik ro'yxatdan)."""
    try:
        keys = json.loads(dq_info().get(f"orders:{f}") or "[]")
    except ValueError:
        keys = []
    return {(x[0], x[1], x[2]): {"summa": x[3], "client": x[4], "agent": x[5], "tel": "",
                                 "ids": x[6] if len(x) > 6 else []} for x in keys if len(x) >= 6}


def sd_orders_refresh():
    """Asosiy SalesDoc'dagi hamma buyurtmalar (og'ir so'rov — soatiga bir marta)."""
    rows = _sd_debt_rows(1, timeout=300)
    yoqolgan_belgila({str(r["id"]) for r in rows})
    orders_save("salesdoc", [(dq_fkey(r.get("client")), _sd_cur(r.get("currency")), _sd_date(r.get("date"))[:10],
                              abs(_sd_num(r.get("summa"))), " ".join(str(r.get("client") or "").split()),
                              " ".join(str(r.get("agent") or "").split()), r["id"]) for r in rows])
    return len(rows)


def yoqolgan_belgila(bor):
    """Oxirgi nusxalarda qarzi bor edi-yu, endi SalesDoc'ning hamma buyurtmalari ro'yxatida umuman yo'q yuklar (o'chirilgan
    yoki bekor qilingan) — ular to'langan emas. Ro'yxat chala kelgan bo'lsa (yarmidan ko'pi yo'q) — belgilanmaydi."""
    old = {str(r["oid"]) for r in db.q("SELECT DISTINCT oid FROM sd_debt_snap WHERE date>=?",
                                       ((now_local().date() - timedelta(days=45)).isoformat(),))}
    yoq = sorted(old - bor)
    if old and len(yoq) <= len(old) / 2:
        db.x("INSERT OR REPLACE INTO dq_info(k, v) VALUES('gone:salesdoc', ?)", (json.dumps(yoq),))


def firm_agents(f):
    """{mijoz kaliti: agent} — Garnier/Linko'dagi agent (ulanmagan bo'lsa — bo'sh)."""
    if not firm_on(f):
        return {}
    try:
        return json.loads(dq_info().get(f"firm_agents:{f}") or "{}")
    except ValueError:
        return {}


def dq_eff_jav(m, fa=""):
    """Mijoz javobgari. Garnier/Linko mijozida (fa — o'sha tizimdagi agent) javobgar — o'sha agent; faqat dashboard'da
    qo'lda o'zgartirilgan bo'lsa (Excel'dagi oxirgi qiymatdan boshqa) — qo'lda kiritilgani qoladi."""
    m = m or {}
    jav = " ".join((m.get("javobgar") or "").split())
    if fa and (not jav or _jkey(dq_person(jav)) == _jkey(dq_person(m.get("xl_jav")))):
        return dq_person(fa)
    return dq_person(jav)


def firm_snapshot(f, day=None):
    """Hamma buyurtmalar: mijozlar ro'yxati (qaysi Excel mijozi shu tizimda bor) va kun boshi qarzlari nusxasi."""
    rows = firm_rows(f, all_orders=True)
    keys = sorted({r[0] for r in rows if r[0]})
    g = _firm_group(rows)
    orders_save(f, [(r[0], r[1], r[2], r[5], r[6], r[4]) for r in rows])
    # mijoz agenti: qarzi bor eng so'nggi buyurtmadagi agent (qarzi yo'q bo'lsa — eng so'nggi buyurtmadagi)
    ags = {}
    for k, cur, od, d, ag, *_ in sorted(rows, key=lambda r: (r[3] > 0.005, r[2])):
        if k and ag:
            ags[k] = ag
    with db.lock:
        c = db.conn
        c.execute("INSERT OR REPLACE INTO dq_info(k, v) VALUES(?,?)", (f"firm_keys:{f}", json.dumps(keys, ensure_ascii=False)))
        c.execute("INSERT OR REPLACE INTO dq_info(k, v) VALUES(?,?)", (f"firm_agents:{f}", json.dumps(ags, ensure_ascii=False)))
        if day:
            c.execute("DELETE FROM sd_firm_snap WHERE firm=? AND date=?", (f, day))
            c.executemany("INSERT INTO sd_firm_snap(firm, date, fkey, currency, odate, debt) VALUES(?,?,?,?,?,?)",
                          [(f, day, k[0], k[1], k[2], round(v, 2)) for k, v in g.items()])
            c.execute("INSERT OR REPLACE INTO sd_firm_days(firm, date, taken, rows) VALUES(?,?,?,?)",
                      (f, day, fmt_time(now_local()), len(g)))
            old = (now_local().date() - timedelta(days=SD_DEBT_KEEP_DAYS)).isoformat()
            c.execute("DELETE FROM sd_firm_snap WHERE date<?", (old,))
            c.execute("DELETE FROM sd_firm_days WHERE date<?", (old,))
        c.commit()
    FIRM_CACHE[f] = (time.time(), g, _firm_open_meta(rows))
    FIRM_STATE[f].update(error=None, ok_at=fmt_time(now_local()), fail_at=0)
    return len(keys), len(g)


def _firm_snap(f, day):
    return {(r["fkey"], r["currency"], r["odate"]): r["debt"]
            for r in db.q("SELECT fkey, currency, odate, debt FROM sd_firm_snap WHERE firm=? AND date=?", (f, day))}


SD_ORDERS_YANGI = 3600     # hamma buyurtmalar ro'yxati soatda bir: bugun chiqib bugun to'langan yoki bekor qilingan yuk ham hisobga tushsin
SD_ORDERS_STATE = {"try_at": 0, "ok_at": 0}


def _orders_new_fmt(v, n=6):
    try:
        x = json.loads(v or "[]")
    except ValueError:
        return False
    return not x or len(x[0]) >= n


def firm_tick():
    """Har kuni 00:05 dan keyin Garnier/Linko kun boshi nusxasi (xato bo'lsa 5 daqiqadan keyin qayta)."""
    now = now_local()
    day = now.date().isoformat()
    info = dq_info()
    st = SD_ORDERS_STATE
    if sd_cfg()["username"] and time.time() - st["try_at"] > 1800 and \
            ("orders:salesdoc" not in info or not _orders_new_fmt(info["orders:salesdoc"], 7)
             or (time.time() - st["ok_at"] > SD_ORDERS_YANGI and (now.hour, now.minute) >= SD_DEBT_SNAP_AT)):
        st["try_at"] = time.time()
        try:
            n = sd_orders_refresh()
            st["ok_at"] = time.time()
            print(f"[qarzdorlik] SalesDoc hamma buyurtmalar ro'yxati: {n} ta", flush=True)
        except SalesDocError as e:
            print(f"[qarzdorlik] SalesDoc buyurtmalar ro'yxati: {e}", flush=True)
    for f in FIRMS:          # yangilangan versiyada hali agentlar olinmagan bo'lsa — darhol (kunlik nusxani kutmay)
        st = FIRM_STATE[f]
        if firm_on(f) and (f"firm_agents:{f}" not in info or not _orders_new_fmt(info.get(f"orders:{f}"))) \
                and time.time() - st["try_at"] > 300:
            st["try_at"] = time.time()
            try:
                firm_snapshot(f)
            except SalesDocError as e:
                st.update(error=f"{now.strftime('%d.%m %H:%M')} · {e}", fail_at=time.time())
    if (now.hour, now.minute) < SD_DEBT_SNAP_AT:
        return
    for f in FIRMS:
        st = FIRM_STATE[f]
        if not firm_on(f) or time.time() - st["try_at"] < 300 or db.q("SELECT 1 FROM sd_firm_days WHERE firm=? AND date=?", (f, day)):
            continue
        st["try_at"] = time.time()
        try:
            nk, nr = firm_snapshot(f, day)
            print(f"[qarzdorlik] {FIRMS[f]['name']} {day} kun boshi nusxasi: {nr} ta qarz, {nk} ta mijoz", flush=True)
        except SalesDocError as e:
            st.update(error=f"{now.strftime('%d.%m %H:%M')} · {e}", fail_at=time.time())
            print(f"[qarzdorlik] {FIRMS[f]['name']}: {e}", flush=True)


def firm_public(f):
    c, st = firm_cfg(f), FIRM_STATE[f]
    return {"firm": f, "name": FIRMS[f]["name"], "kind": FIRMS[f]["kind"], "connected": firm_on(f), "host": c["host"],
            "username": c["username"], "connected_at": c["connected_at"], "error": st["error"], "ok_at": st["ok_at"],
            "clients": len(firm_known(f)) if firm_on(f) else 0}


def firm_save(b):
    f = b.get("firm")
    if f not in FIRMS:
        return 400, {"error": "Noma'lum manba"}
    nm = FIRMS[f]["name"]
    if b.get("disconnect"):
        CFG[FIRMS[f]["cfg"]] = {}
        save_config(CFG)
        FIRM_CACHE.pop(f, None)
        PAY_KUN.clear()
        FIRM_SESS[f].update(cookies={}, key=None)
        FIRM_STATE[f].update(error=None, ok_at=None, fail_at=0)
        return 200, {"ok": True, **firm_public(f)}
    host = re.sub(r"^https?://", "", str(b.get("host") or FIRMS[f]["host"]).strip().lower()).split("/")[0]
    if FIRMS[f]["kind"] == "linko":
        host = host.split(".linko.uz")[0]
        if not re.fullmatch(r"[a-z0-9-]{2,40}", host):
            return 400, {"error": "Linko server nomini yozing (kirish oynasidagi «Сервер», masalan: babystill)"}
    elif not re.fullmatch(r"[a-z0-9-]+\.salesdoc\.io", host):
        return 400, {"error": "Manzil noto'g'ri. Masalan: rafiqgarnier.salesdoc.io"}
    user, pw = str(b.get("username") or "").strip(), str(b.get("password") or "")
    old = firm_cfg(f)
    if not user or len(user) > 128:
        return 400, {"error": f"{nm} loginini kiriting"}
    if not pw:
        if old["password"] and old["username"] == user and old["host"] == host:
            pw = old["password"]
        else:
            return 400, {"error": f"{nm} parolini kiriting"}
    if len(pw) > 256:
        return 400, {"error": "Parol juda uzun"}
    new = {"host": host, "username": user, "password": pw, "token": "", "connected_at": fmt_time(now_local())}
    if FIRMS[f]["kind"] == "linko":
        new["token"] = lk_login(host, user, pw)
    else:
        sd_login(host, user, pw)
    CFG[FIRMS[f]["cfg"]] = new
    save_config(CFG)
    FIRM_SESS[f].update(cookies={}, key=None)
    FIRM_CACHE.pop(f, None)
    PAY_KUN.clear()
    FIRM_STATE[f].update(fail_at=0)
    try:
        nk, nr = firm_snapshot(f)        # mijozlar ro'yxati va hozirgi qarzlar — ulanish ishlayotganini ham tekshiradi
    except SalesDocError as e:
        CFG[FIRMS[f]["cfg"]] = {}
        save_config(CFG)
        raise SalesDocError(f"{nm}'ga kirildi, lekin qarzlar ro'yxati olinmadi: {e}")
    return 200, {"ok": True, "found": nk, "open": nr, **firm_public(f)}


def _dq_load_index(e_rows, firms):
    """Ochiq yuklar (buyurtmalar) kaliti bo'yicha: {(tizim, mijoz kaliti, valyuta, sana): [[ID, sana, summa, qoldi, muddati]]}.
    «salesdoc#» — Excel qatorlaridagi kabi to'liq nom kaliti (dq_ckey) bilan."""
    g = {}
    for oid, r in e_rows.items():
        od = r.get("odate") or ""
        x = [str(oid), od, abs(float(r.get("summa") or 0)), float(r["debt"] or 0), r.get("srok") or ""]
        g.setdefault(("salesdoc", dq_fkey(r["client"]), r["currency"], od), []).append(x)
        g.setdefault(("salesdoc#", dq_ckey(r["client"]), r["currency"], od), []).append(x)
    for f, (e_raw, meta) in firms.items():
        for key, debt in e_raw.items():
            v = meta.get(key) or {}
            ids = v.get("ids") or []
            if ids and abs(sum(x[1] for x in ids) - debt) < 0.02:
                g[(f, *key)] = [[i, key[2], sm, d, ""] for i, d, sm in ids]
            elif debt > 0.005:      # o'tgan kun nusxasida buyurtma ID si yo'q — kun bo'yicha jami
                g[(f, *key)] = [["", key[2], max(v.get("summa") or 0.0, debt), debt, ""]]
    return g


def _dq_loads(c, keys, idx, xrows):
    """Mijozning ochiq yuklari: [ID, yuk sanasi, yuk summasi, qoldi, to'lov muddati], eskisi oldin. Qoldilar yig'indisi
    doim mijoz qarziga (left) teng: yuki topilmagan qism — ID siz qator."""
    left = c["left"]
    if left <= 0.005:
        return []
    out, seen = [], set()
    for key, part in keys:
        for i, x in enumerate(idx.get(key, [])):
            u = (key[0].rstrip("#"), x[0]) if x[0] else (key, i)
            if u not in seen and x[3] * part > 0.005:
                seen.add(u)
                out.append([x[0], x[1], round(x[2] * part, 2), round(x[3] * part, 2), x[4]])
    out.sort(key=lambda x: (x[1] or "9", x[0]))
    diff = round(left - sum(x[3] for x in out), 2)
    if not out and len(xrows) > 1 and abs(sum(a for _, a in xrows) - left) < 0.02:
        return sorted([["", d, round(a, 2), round(a, 2), ""] for d, a in xrows if a > 0.005], key=lambda x: x[1] or "9")
    if diff > 0.005:
        out.append(["", "" if out else c["odate"], diff if out else c["base"], diff, ""])
    for x in reversed(out):         # hisobga kirmaydigan ortiqcha (Excel summasidan oshgan) — eng yangi yukdan ayiriladi
        if diff >= -0.005:
            break
        t = min(x[3], -diff)
        x[3], diff = round(x[3] - t, 2), round(diff + t, 2)
    return [x for x in out if x[3] > 0.005]


def _add_days(d, n):
    return (date.fromisoformat(d) + timedelta(days=n)).isoformat()


def _sd_by_okey(rows):
    """Asosiy SalesDoc ochiq qarzlari: {(mijoz kaliti, valyuta, yuk sanasi): qarz} (Garnier/Linko bilan bir xil ko'rinishda)."""
    g = {}
    for r in rows.values():
        k = (dq_fkey(r["client"]), r["currency"], r.get("odate") or "")
        g[k] = g.get(k, 0.0) + float(r["debt"] or 0)
    return g


def _firm_by_client(g, base_day):
    """Excel kunigacha chiqqan buyurtmalardagi qarz — mijoz + valyuta bo'yicha."""
    out = {}
    for (k, cur, od), d in g.items():
        if not od or od <= base_day:
            out[(k, cur)] = out.get((k, cur), 0.0) + d
    return out


# --- qarzdorlik sahifasi: ro'yxat, izoh, qo'lda to'lov va qarz
# --- Kirim summa: SalesDoc (va Garnier) «Оплаты клиентов» — davrdagi haqiqiy to'lovlar (faqat o'qiladi)
SD_PAY_PATH = ("/clients/finans/AjaxIndex?summa_from=&summa_to=&payment_type=&datestart={d1}&endstart={d2}&by_date=DATE"
               "&draw=1&start=0&length=-1&search%5Bvalue%5D=&search%5Bregex%5D=false")
SD_PAY_CACHE = {}       # {(tizim, d1, d2): (vaqti, to'lovlar)} — faqat sanasi o'qilmagan javoblar uchun
PAY_KUN = {}            # {(tizim, kun): (vaqti, o'sha kun to'lovlari)}
PAY_YANGI, PAY_ESKI = 300, 6 * 3600       # oxirgi 8 kun 5 daqiqada, undan oldingilari 6 soatda bir yangilanadi


def _pay_sana(v):
    v = str(v or "")
    return v[:10] if sana_ok(v[:10]) else _sd_date(v)[:10]


def pay_davr():
    """Fonda yangilanadigan to'lovlar davri: odatda oxirgi 8 kun; 6 soatda bir — o'tgan oy boshidan."""
    bugun = now_local().date()
    bosh = (bugun.replace(day=1) - timedelta(days=1)).replace(day=1).isoformat()
    tizim = ["salesdoc"] if sd_cfg()["username"] else [f for f in FIRMS if FIRMS[f]["kind"] == "salesdoc" and firm_on(f)]
    toliq = all(time.time() - PAY_KUN.get((t, bosh), (0,))[0] < PAY_ESKI for t in tizim)
    return (bugun - timedelta(days=7)).isoformat() if toliq else bosh, bugun.isoformat()


def sd_payments(d1, d2, firm=None, max_age=120, stale=False):
    """[{mijoz, valyuta, summa, sana}] — d1..d2 dagi «Оплата» yozuvlari. Kunma-kun saqlanadi, shuning uchun boshqa davr
    tanlansa faqat yetishmagan kunlar so'raladi. stale — bori darhol beriladi, eskirgani fonda yangilanadi."""
    src, t = firm or "salesdoc", time.time()
    hit = SD_PAY_CACHE.get((src, d1, d2))
    if hit and (t - hit[0] < max_age or stale and t - hit[0] < DQ_STALE):
        if t - hit[0] >= max_age:
            dq_bg_refresh((d1, d2))
        return hit[1]
    a, n = date.fromisoformat(d1), (date.fromisoformat(d2) - date.fromisoformat(d1)).days
    kunlar = [(a + timedelta(days=i)).isoformat() for i in range(n + 1)]
    chegara = (now_local().date() - timedelta(days=7)).isoformat()
    yosh = {k: t - PAY_KUN.get((src, k), (0,))[0] for k in kunlar}
    if stale:
        kerak = [k for k in kunlar if yosh[k] >= (DQ_STALE if k >= chegara else 4 * PAY_ESKI)]
        eski = [k for k in kunlar if yosh[k] >= (PAY_YANGI if k >= chegara else PAY_ESKI)]
        if eski and not kerak:
            dq_bg_refresh((eski[0], eski[-1]))
    else:
        kerak = kunlar if any(y >= max_age for y in yosh.values()) else []
    if kerak:
        out = _pay_ol(kerak[0], kerak[-1], firm)
        if out is not None:                 # sanasi o'qilmadi — davr bo'yicha saqlanadi
            if (kerak[0], kerak[-1]) != (d1, d2):
                out = _pay_ol(d1, d2, firm) or out
            SD_PAY_CACHE[(src, d1, d2)] = (time.time(), out)
            return out
    return [x for k in kunlar for x in PAY_KUN.get((src, k), (0, []))[1]]


def _pay_ol(d1, d2, firm=None):
    """To'lovlarni SalesDoc'dan olib, kunlarga ajratib saqlaydi (None). Biror yozuv sanasi davrga tushmasa — hech narsa
    saqlanmaydi va ro'yxatning o'zi qaytadi."""
    boshi = time.time()
    path = SD_PAY_PATH.format(d1=d1, d2=d2)
    raw = _firm_sd_get(firm, path, "to'lovlar ro'yxatini", timeout=120) if firm \
        else sd_get(path, "to'lovlar ro'yxatini", xhr=True, timeout=120)
    try:
        j = json.loads(raw)
    except ValueError:
        j = None
    if not isinstance(j, dict):
        raise SalesDocError("SalesDoc to'lovlar ro'yxati tushunarsiz ko'rinishda keldi.")
    out, objs = [], j.get("dataObjs")
    if isinstance(objs, list) and objs and isinstance(objs[0], dict):
        for o in objs:
            out.append({"type": str(o.get("transType") or ""), "cur": _sd_cur(o.get("currency")),
                        "amount": _sd_num(o.get("sumOrigin") or o.get("sum")),
                        "client": " ".join(str(o.get("clientName") or o.get("name") or "").split()), "date": o.get("date") or ""})
    else:
        for r in j.get("data") or []:
            if isinstance(r, list) and len(r) > 21:
                out.append({"type": str(r[7] or ""), "cur": _sd_cur(r[8]), "amount": _sd_num(r[20]),
                            "client": " ".join(str(r[21] or r[5] or "").split()), "date": r[0]})
    out = [x for x in out if x["type"].strip().lower() in ("оплата", "") and x["amount"] > 0.005]
    kun = {(date.fromisoformat(d1) + timedelta(days=i)).isoformat(): []
           for i in range((date.fromisoformat(d2) - date.fromisoformat(d1)).days + 1)}
    if any(_pay_sana(x["date"]) not in kun for x in out):
        return out
    for x in out:
        kun[_pay_sana(x["date"])].append(x)
    PAY_KUN.update({(firm or "salesdoc", k): (boshi, v) for k, v in kun.items()})
    return None


def _dq_date(v):
    v = str(v or "").strip()
    return v if sana_ok(v) else ""


def dq_agent_of(m, agent0):
    """Mijozning agenti: dashboard'da qo'lda o'zgartirilgan bo'lsa — o'sha, aks holda SalesDoc/Excel'dagisi."""
    return dq_person((m or {}).get("agent") or agent0)
