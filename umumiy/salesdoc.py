"""SalesDoc bilan aloqa (faqat o'qish): login, so'rov, son va sana o'qish."""
import http.client
import re
import threading

from umumiy.asos import CFG


# ----------------------------------------------------------------- SalesDoc rasxodlari (faqat o'qish)
# SalesDoc'da API yo'q: dashboard foydalanuvchi logini bilan kirib, "Расходы" sahifasidagi jadvalni o'qiydi.
# Hech qanday forma yuborilmaydi (kirishdan tashqari) — SalesDoc'dagi ma'lumot o'zgarmaydi.
SD_LOCK = threading.Lock()
SD_SESS = {"cookies": {}, "user": None, "host": None}
SD_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Davomat-dashboard"


class SalesDocError(Exception):
    pass


def sd_cfg():
    c = {"host": "rafiq.salesdoc.io", "username": "", "password": "", "connected_at": None}
    c.update(CFG.get("salesdoc") or {})
    return c


def _sd_http(host, method, path, form=None, cookies=None, timeout=60, xhr=False):
    hdr = {"User-Agent": SD_UA, "Accept": "application/json, text/plain, */*" if xhr else "text/html,*/*"}
    if xhr:
        hdr["X-Requested-With"] = "XMLHttpRequest"
    data = None
    if form is not None:
        from urllib.parse import urlencode
        data = urlencode(form).encode("utf-8")
        hdr["Content-Type"] = "application/x-www-form-urlencoded"
    if cookies:
        hdr["Cookie"] = "; ".join(f"{k}={v}" for k, v in cookies.items())
    try:
        conn = http.client.HTTPSConnection(host, timeout=timeout)
        try:
            conn.request(method, path, data, hdr)
            r = conn.getresponse()
            raw = r.read()
            got = {}
            for k, v in r.getheaders():
                if k.lower() == "set-cookie":
                    nv = v.split(";", 1)[0]
                    if "=" in nv:
                        n, val = nv.split("=", 1)
                        got[n.strip()] = val.strip()
            return r.status, r.getheader("Location"), got, raw.decode("utf-8", "ignore")
        finally:
            conn.close()
    except Exception as e:
        raise SalesDocError(f"SalesDoc serveriga ulanib bo'lmadi ({type(e).__name__}). Internetni tekshiring.")


def _sd_is_login(page):
    return "LoginForm[username]" in page


def sd_login(host, username, password):
    st, _, ck, _ = _sd_http(host, "GET", "/site/login")
    cookies = {k: v for k, v in ck.items() if v and v != "deleted"}
    st, loc, ck, page = _sd_http(host, "POST", "/site/login", {
        "LoginForm[username]": username, "LoginForm[password]": password, "LoginForm[rememberMe]": "1"}, cookies)
    for k, v in ck.items():
        if v and v != "deleted":
            cookies[k] = v
        else:
            cookies.pop(k, None)
    if st not in (301, 302, 303) and (_sd_is_login(page) or st >= 400):
        raise SalesDocError("SalesDoc login yoki parolni qabul qilmadi. SalesDoc saytiga kiradigan login/parolni tekshiring.")
    return cookies


def _sd_date(s):
    m = re.match(r"(\d{2})\.(\d{2})\.(\d{4})(?:\s+(\d{2}:\d{2}(?::\d{2})?))?", s or "")
    if not m:
        return ""
    d = f"{m.group(3)}-{m.group(2)}-{m.group(1)}"
    return d + (" " + m.group(4) if m.group(4) else "")


def sd_get(path, what, xhr=False, timeout=120):
    """SalesDoc sahifasi yoki JSON (faqat o'qish). Sessiya eskirgan bo'lsa bir marta qayta kiradi."""
    c = sd_cfg()
    if not c["username"]:
        raise SalesDocError("SalesDoc ulanmagan. Sozlamalar → SalesDoc bo'limida login/parolni kiriting.")
    with SD_LOCK:
        if SD_SESS["user"] != c["username"] or SD_SESS["host"] != c["host"]:
            SD_SESS.update(cookies={}, user=c["username"], host=c["host"])
        st = 0
        for attempt in range(2):
            if not SD_SESS["cookies"]:
                SD_SESS["cookies"] = sd_login(c["host"], c["username"], c["password"])
            st, loc, ck, page = _sd_http(c["host"], "GET", path, cookies=SD_SESS["cookies"], timeout=timeout, xhr=xhr)
            if st == 200 and not _sd_is_login(page):
                return page
            if st in (403, 404):
                break
            SD_SESS["cookies"] = {}
        raise SalesDocError(f"SalesDoc {what} bermadi (HTTP {st})" + (" — bu foydalanuvchiga ruxsat yo'q bo'lishi mumkin." if st == 403 else "."))


def _sd_num(v):
    """«1 234 567.89», «1\u00a0234,5», «1,234,567» — hammasi son. Vergul: oxirida 1–2 raqam qolsa — kasr, aks holda minglik."""
    s = re.sub(r"\s", "", str(v or 0))
    if "," in s and "." not in s and re.fullmatch(r"[-+]?\d+,\d{1,2}", s):
        s = s.replace(",", ".")
    try:
        return float(s.replace(",", ""))
    except ValueError:
        return 0.0
