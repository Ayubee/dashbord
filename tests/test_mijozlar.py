"""Mijozlar bo'limi: SalesDoc/Garnier/Linko javobini o'qish, xotira, xato holatlari."""
import json
import time
import unittest
from unittest import mock

from tests import yordam  # noqa: F401
from mijozlar import manba
from umumiy.excel import xlsx_read
from umumiy.asos import CFG
from umumiy.salesdoc import SalesDocError


def qator(i, nom, tel="998901234567", manzil="Navoiy 5", valyuta=3):
    """Haqiqiy javobdagi tartib: o'rtadagi balans ustunlari soni har xil (SalesDoc 27, Garnier 26 ustun)."""
    return ([f"a_{i}", f"a_{i}", nom, "", "Yur", "", "Qo'qon", "Пн", manzil, tel, "", "-10"] + ["0"] * valyuta
            + ['<span style="color: red">2026-12-14</span>', 10] + [""] * 6 + ["Ali Agent,Vali  Agent", ",", ""])


def javob(*rows):
    return json.dumps({"data": list(rows), "currency": [], "currencyNames": []})


LK = {"id": 7, "name": "mijoz l", "phone": "+998901112233", "address": "Qo'qon sh.", "guide": "5-dom",
      "border": {"id": 1, "title": "Beshariq"}, "responsible_agent": {"first_name": "Agent", "second_name": "R"}}


class Mijozlar(unittest.TestCase):
    def setUp(self):
        manba.KESH.clear()
        manba.XATO.clear()
        p = mock.patch.dict(CFG, {"salesdoc": {"username": "u", "password": "p"},
                                  "salesdoc_garnier": {"username": "g", "password": "p"},
                                  "linko": {"host": "sinov", "username": "l", "password": "p", "token": "t"}})
        p.start()
        self.addCleanup(p.stop)

    def soxta(self, sd=None, gr=None, lk=None):
        def ber(v):
            if isinstance(v, Exception):
                raise v
            return v
        self.sorov = []

        def lk_get(f, yol, timeout=90, nima=""):
            self.sorov.append(yol)
            return ber(lk[len(self.sorov) - 1] if isinstance(lk, list) else lk or {"results": [], "next": None})
        for nom, fn in (("sd_get", lambda *a, **k: ber(sd or javob())), ("_firm_sd_get", lambda *a, **k: ber(gr or javob())),
                        ("_lk_get", lk_get)):
            p = mock.patch.object(manba, nom, fn)
            p.start()
            self.addCleanup(p.stop)

    def test_uchala_tizim_bitta_royxatda(self):
        self.soxta(javob(qator(1, "Mijoz Marg\\'ilon")), javob(qator(2, "Mijoz G", "", "", 2)), {"results": [LK], "next": None})
        d = manba.royxat()
        r = {x["manba"]: x for x in d["rows"]}
        self.assertEqual((r["salesdoc"]["nom"], r["salesdoc"]["tel"], r["salesdoc"]["manzil"], r["salesdoc"]["hudud"]),
                         ("Mijoz Marg'ilon", "+998 90 123 45 67", "Navoiy 5", "Qo'qon"))
        self.assertEqual((r["salesdoc"]["agent"], r["garnier"]["agent"]), ("Ali Agent, Vali Agent",) * 2)
        self.assertEqual((r["garnier"]["tel"], r["garnier"]["manzil"]), ("", ""))      # yo'q ma'lumot to'qilmaydi
        self.assertEqual((r["linko"]["tel"], r["linko"]["moljal"], r["linko"]["hudud"], r["linko"]["agent"]),
                         ("+998 90 111 22 33", "5-dom", "Beshariq", "Agent R"))
        self.assertEqual([t["soni"] for t in d["tizimlar"]], [1, 1, 1])

    def test_linko_hamma_betlari_oqiladi(self):
        self.soxta(lk=[{"results": [LK], "next": "https://sinov.linko.uz/ru/api/v1/market/market/?page=2&page_size=500"},
                       {"results": [LK, LK], "next": None}])
        self.assertEqual(len(manba.royxat()["rows"]), 3)
        self.assertEqual(self.sorov[1], "market/market/?page=2&page_size=500")

    def test_bittasi_ishlamasa_qolgani_korinadi(self):
        self.soxta(javob(qator(1, "Ali")), SalesDocError("Garnier ruxsat bermadi"))
        d = manba.royxat()
        self.assertEqual([r["nom"] for r in d["rows"]], ["Ali"])
        self.assertEqual([t["xato"] for t in d["tizimlar"]], [None, "Garnier ruxsat bermadi", None])

    def test_xatoda_oxirgi_royxat_qoladi(self):
        self.soxta(javob(qator(1, "Ali")))
        manba.royxat()
        for yomon in (SalesDocError("uzildi"), javob(), "<html>"):
            manba.KESH["salesdoc"]["vaqt"] = 0
            manba.XATO.clear()
            self.soxta(yomon)
            manba.yangila("salesdoc")
            d = manba.royxat()
            self.assertEqual([r["nom"] for r in d["rows"]], ["Ali"])
            self.assertTrue(d["tizimlar"][0]["xato"])

    def test_xotiradan_beriladi(self):
        self.soxta(javob(qator(1, "Ali")))
        manba.royxat()
        self.soxta(SalesDocError("so'ralmasligi kerak"))
        self.assertIsNone(manba.royxat()["tizimlar"][0]["xato"])
        self.assertLess(time.time() - manba.KESH["salesdoc"]["vaqt"], 5)

    def test_ulanmagan_yoki_login_almashgan(self):
        self.soxta(javob(qator(1, "Ali")))
        manba.royxat()
        with mock.patch.dict(CFG, {"salesdoc": {}}):
            d = manba.royxat()
            self.assertEqual((d["rows"], d["tizimlar"][0]["ulangan"]), ([], False))
        self.soxta(javob(qator(2, "Vali")))
        with mock.patch.dict(CFG, {"salesdoc": {"username": "boshqa", "password": "p"}}):
            self.assertEqual([r["nom"] for r in manba.royxat()["rows"]], ["Vali"])


    def test_excel(self):
        self.soxta(javob(qator(1, "Ali"), qator(2, "Vali", "", "")))
        manba.royxat()
        raw = manba.excel([["salesdoc", "a_2"], ["salesdoc", "a_1"], ["salesdoc", "yo'q"], "xato", [1, 2]])
        v = xlsx_read(raw)["Mijozlar"]
        self.assertEqual([r.get("B") for r in v], ["Mijoz", "Vali", "Ali"])            # ekrandagi tartibda
        self.assertEqual((v[2]["D"], v[2]["E"], v[2]["I"]), ("+998 90 123 45 67", "Navoiy 5", "SalesDoc"))
        for yomon in (None, [], "x", [["salesdoc", "99"]]):
            self.assertIsNone(manba.excel(yomon))


if __name__ == "__main__":
    unittest.main()
