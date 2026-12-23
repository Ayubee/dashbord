"""Hikvision terminali bilan aloqa (ISAPI + Digest)."""
import hashlib
import http.client
import json
import os
import re
import threading
import time


# ----------------------------------------------------------------- terminal (ISAPI + Digest auth)
class AuthError(Exception):
    pass


class Device:
    def __init__(self, host, port, user, password, timeout=10):
        self.host, self.port, self.user, self.password = host, int(port or 80), user, password
        self.timeout = timeout
        self.chal = None
        self.nc = 0
        self.lock = threading.Lock()
        self.disabled = False
        self.ok = False   # shu parol bilan kamida bir marta kirilgan (parol to'g'riligi isbotlangan)

    @staticmethod
    def _md5(s):
        return hashlib.md5(s.encode("utf-8")).hexdigest()

    def _auth(self, method, uri):
        c = self.chal
        self.nc += 1
        nc = f"{self.nc:08x}"
        cnonce = os.urandom(8).hex()
        ha1 = self._md5(f"{self.user}:{c['realm']}:{self.password}")
        ha2 = self._md5(f"{method}:{uri}")
        if "qop" in c:
            resp = self._md5(f"{ha1}:{c['nonce']}:{nc}:{cnonce}:auth:{ha2}")
            extra = f', qop=auth, nc={nc}, cnonce="{cnonce}"'
        else:
            resp = self._md5(f"{ha1}:{c['nonce']}:{ha2}")
            extra = ""
        h = (f'Digest username="{self.user}", realm="{c["realm"]}", nonce="{c["nonce"]}", '
             f'uri="{uri}", algorithm=MD5, response="{resp}"{extra}')
        if c.get("opaque"):
            h += f', opaque="{c["opaque"]}"'
        return h

    def request(self, method, path, body=None, ctype="application/json", fatal=True):
        if self.disabled:
            raise AuthError("Login yoki parol noto'g'ri")
        with self.lock:
            # Terminal bitta nonce'ni bir necha marta qabul qiladi, keyin sarlavhasiz 401 qaytaradi.
            # Shunda yangi nonce olib qayta urinamiz. Faqat YANGI nonce bilan ham 401 bo'lsa — parol xato.
            # Lekin ba'zan terminal to'g'ri parolni ham tasodifan rad etadi (yangi nonce bilan ham 401) —
            # parol oldin ishlagan bo'lsa (self.ok), biroz kutib bir necha marta qayta urinamiz.
            tries = 10 if self.ok else 3
            for attempt in range(tries):
                conn = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)
                headers = {}
                if body is not None:
                    headers["Content-Type"] = ctype
                fresh = bool(self.chal) and self.nc == 0
                if self.chal:
                    headers["Authorization"] = self._auth(method, path)
                try:
                    conn.request(method, path, body=body, headers=headers)
                    r = conn.getresponse()
                    data = r.read()
                finally:
                    conn.close()
                if r.status == 401:
                    wa = r.getheader("WWW-Authenticate") or ""
                    chal = {k: (v1 or v2) for k, v1, v2 in re.findall(r'(\w+)=(?:"([^"]*)"|([^,\s]*))', wa)}
                    self.chal = chal if "nonce" in chal else None
                    self.nc = 0
                    if not fresh and attempt < tries - 1:
                        continue
                    if self.ok and attempt < tries - 1:
                        time.sleep(0.5)
                        continue
                    print(f"[401] {self.host} {method} {path}", flush=True)
                    if fatal:
                        self.disabled = True  # terminal akkauntni bloklamasligi uchun to'xtaymiz
                    raise AuthError("Login yoki parol noto'g'ri")
                if self.chal:
                    self.ok = True
                return r.status, r.getheader("Content-Type") or "", data

    def post_json(self, path, obj, fatal=True):
        st, _, data = self.request("POST", path, json.dumps(obj).encode("utf-8"), fatal=fatal)
        return st, json.loads(data.decode("utf-8", "replace") or "{}")

    def info(self):
        st, _, data = self.request("GET", "/ISAPI/System/deviceInfo")
        if st != 200:
            raise RuntimeError(f"HTTP {st}")
        x = data.decode("utf-8", "replace")
        g = lambda tag: (re.search(f"<{tag}>(.*?)</{tag}>", x) or [None, ""])[1]
        return {"name": g("deviceName"), "model": g("model"), "serial": g("serialNumber"),
                "firmware": g("firmwareVersion"), "mac": g("macAddress")}
