"""Noto'g'ri ko'rinishdagi POST so'rovi serverda xato chiqarmasin — 400 javobi qaytsin."""
import http.client
import threading
import unittest
from http.server import ThreadingHTTPServer

from tests import yordam

import server


class NotogriSorov(unittest.TestCase):
    def test_royxat_va_buzuq_json(self):
        yordam.yangi_baza()
        srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            for matn in ("[1, 2]", '"matn"', "5", "{buzuq"):
                c = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=10)
                c.request("POST", "/api/auth/login", matn, {"Content-Type": "application/json"})
                self.assertEqual(c.getresponse().status, 400, matn)
                c.close()
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
