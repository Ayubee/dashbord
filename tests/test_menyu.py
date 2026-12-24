"""Menyu soddalashtirilgandan keyin: eski manzillar, qo'ng'iroqcha ma'lumoti va SalesDoc'ga ulash."""
import http.client
import json
import threading
import time
import unittest
from unittest import mock

from tests import yordam
import server
from umumiy.asos import CFG
from umumiy.salesdoc import SalesDocError


class Manzillar(unittest.TestCase):
    def setUp(self):
        self.db = yordam.yangi_baza()
        self.db.x("INSERT INTO accounts(username, salt, hash, created, admin) VALUES('ali','','','',0)")
        self.db.x("INSERT INTO sessions(token, username, expires) VALUES('t1','ali',?)", (time.time() + 1000,))
        self.srv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def ol(self, manzil, usul="GET", kirgan=True):
        c = http.client.HTTPConnection("127.0.0.1", self.srv.server_port, timeout=10)
        try:
            c.request(usul, manzil, "{}" if usul == "POST" else None, {"Cookie": "dsid=t1"} if kirgan else {})
            r = c.getresponse()
            return r.status, r.getheader("Location"), r.read()
        finally:
            c.close()

    def test_eski_manzillar_ochiladi(self):
        for m in ("/", "/savdo", "/rasxodlar", "/oylik", "/oylik/", "/bildirishnomalar"):
            self.assertEqual(self.ol(m)[:2], (302, "/davomat"), m)
        self.assertEqual(self.ol("/terminal")[:2], (302, "/terminallar#holat"))
        for m in ("/davomat", "/qarzdorlik", "/mijozlar", "/mijozlar/mijozlar.js", "/terminallar", "/sozlamalar", "/umumiy/qongiroq.js"):
            self.assertEqual(self.ol(m)[0], 200, m)

    def test_mijozlar_faqat_kirganlarga(self):
        self.assertEqual(self.ol("/api/mijozlar", kirgan=False)[0], 401)
        self.assertEqual(json.loads(self.ol("/api/mijozlar")[2])["rows"], [])

    def test_olib_tashlangan_sorovlar(self):
        for m in ("/api/expenses", "/api/hd"):
            self.assertEqual(self.ol(m)[0], 404, m)
        for m in ("/api/hd/save", "/api/hd/import"):
            self.assertEqual(self.ol(m, "POST")[0], 404, m)

    def test_qongiroqcha(self):
        self.db.x("INSERT INTO notices(created, ok, title, text, seen) VALUES(?,1,'Ali yozildi','',0)", (time.time(),))
        self.assertEqual(self.ol("/api/notices/brief", kirgan=False)[0], 401)
        d = json.loads(self.ol("/api/notices/brief")[2])
        self.assertEqual((d["notices_unread"], d["jobs_pending"], d["notice_last"]["title"]), (1, 0, "Ali yozildi"))
        n = json.loads(self.ol("/api/notices")[2])
        self.assertTrue(n["now"] and n["unread"] == 1)
        self.ol("/api/notices/seen", "POST")
        self.assertEqual(json.loads(self.ol("/api/notices/brief")[2])["notices_unread"], 0)


class Ulash(unittest.TestCase):
    def ula(self, holat, sahifa):
        self.sorov = []

        def http_(host, usul, yol, **k):
            self.sorov.append(yol)
            return holat, None, {}, sahifa
        with mock.patch.object(server, "sd_login", lambda *a: {"s": "1"}), mock.patch.object(server, "_sd_http", http_), \
                mock.patch.object(server, "save_config", lambda c: None), mock.patch.dict(CFG, {"salesdoc": {}}):
            r = server.sd_save({"host": "rafiq.salesdoc.io", "username": "u", "password": "p"})
            return r, dict(CFG["salesdoc"])

    def test_tolovlar_ochilsa_ulanadi(self):
        (kod, _), c = self.ula(200, '{"dataObjs": []}')
        self.assertEqual((kod, c["username"]), (200, "u"))
        self.assertIn("/clients/finans/", self.sorov[0])            # rasxodlar emas, Qarzdorlik ishlatadigan sahifa

    def test_ruxsat_bolmasa_saqlanmaydi(self):
        for holat, sahifa in ((403, ""), (200, "<html>LoginForm[username]</html>")):
            with self.assertRaises(SalesDocError):
                self.ula(holat, sahifa)


if __name__ == "__main__":
    unittest.main()
