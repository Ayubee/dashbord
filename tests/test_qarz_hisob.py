"""Qarzning sof hisobi."""
import unittest

from qarzdorlik import hisob
from qarzdorlik.hisob import boshlangich_nusxa, kech_kalitlar, kechsiz_summa, qolda_hisob, summa_oqi, tolov_xatosi, uchirildi
from umumiy.salesdoc import _sd_num


class Yuklar(unittest.TestCase):
    def test_kech_kiritilgan_id_boyicha(self):
        ids = [["1", 100.0], ["2", 40.0]]
        self.assertEqual(kechsiz_summa(140.0, ids, {"2"}, 40.0, 100.0), 100.0)

    def test_royxatda_yoq_kech_yuk_haqiqiysini_kesmaydi(self):
        # «2» bugun kiritilgan, ro'yxat ertalabki: undan ayirish asl yukni kamaytirmasin
        self.assertEqual(kechsiz_summa(100.0, [["1", 100.0]], {"2"}, 40.0, 0.0), 100.0)

    def test_id_siz_eski_royxat(self):
        self.assertEqual(kechsiz_summa(100.0, [], {"2"}, 40.0, 100.0), 100.0)
        self.assertEqual(kechsiz_summa(140.0, [], {"2"}, 40.0, 100.0), 100.0)
        self.assertEqual(kechsiz_summa(40.0, [], {"2"}, 40.0, 0.0), 0.0)

    def test_firmada_kech_kiritilgan(self):
        a, b, c = ("ali", "uzs", "2026-12-20"), ("vali", "uzs", "2026-12-20"), ("soli", "uzs", "2026-12-20")
        self.assertEqual(kech_kalitlar({a, c}, {a, b}), {b})

    def test_boshlangich_nusxa(self):
        k = ["2026-12-18", "2026-12-19", "2026-12-23"]
        self.assertEqual(boshlangich_nusxa("2026-12-17", "2026-12-23", k), "2026-12-18")
        self.assertEqual(boshlangich_nusxa("2026-12-19", "2026-12-20", k), "2026-12-19")
        self.assertIsNone(boshlangich_nusxa("2026-12-16", "2026-12-17", k))


class Tolov(unittest.TestCase):
    def test_qolda(self):
        p = [("2026-12-15", 300.0), ("2026-12-22", 200.0), ("2026-12-23", 900.0)]
        self.assertEqual(qolda_hisob(1000.0, p, "2026-12-20", "2026-12-22"), (700.0, 500.0, 0.0))
        self.assertEqual(qolda_hisob(1000.0, p, "2026-12-23", "2026-12-23"), (500.0, 0.0, 400.0))

    def test_uchirildi(self):
        self.assertEqual(uchirildi(1000.0, 700.0, 500.0), (200.0, 500.0))
        self.assertEqual(uchirildi(100.0, 100.0, 150.0), (0.0, 0.0))

    def test_tekshiruv(self):
        t = lambda s, q, d: tolov_xatosi(s, q, d, "2026-12-23", "2026-12-13")
        self.assertEqual(t(100, 300, "2026-12-23"), (None, 0))
        self.assertEqual(t(500, 300, "2026-12-23"), (None, 200))
        self.assertIn("Kelajak", t(100, 300, "2026-12-24")[0])
        self.assertIn("13.12.2026", t(100, 300, "2020-01-01")[0])
        self.assertTrue(t(None, 300, "2026-12-23")[0])


class Sonlar(unittest.TestCase):
    def test_summa_oqi(self):
        for v, c, n in (("200 000", "uzs", 200000), ("200\u00a0000", "uzs", 200000), ("200,000", "uzs", 200000),
                        ("1.250.000", "uzs", 1250000), ("12,5", "usd", 12.5), ("1 250,75", "usd", 1250.75),
                        ("1.250", "usd", 1.25), ("1.250", "uzs", 1250), (50000, "uzs", 50000)):
            self.assertEqual(summa_oqi(v, c), n, v)
        for v in ("", None, "0", "-5", "abc", "1,2,3", "nan", "1e5"):
            self.assertIsNone(summa_oqi(v, "uzs"), v)

    def test_sd_num(self):
        for v, n in (("1\u00a0234.5", 1234.5), ("1234,56", 1234.56), ("1,234,567", 1234567.0), ("1 234 567.89", 1234567.89),
                     ("-1\u202f000", -1000.0), (None, 0.0), ("yo'q", 0.0), (12.5, 12.5)):
            self.assertEqual(_sd_num(v), n, v)

    def test_agentlarga_yigindi_saqlanadi(self):
        r = hisob.agentlarga({"A": 700.0, "B": 500.0}, {"A": 800.0, "B": 500.0}, {"A": 1000.0, "B": 600.0, "C": 90.0}, 1300.0, 1690.0, "A")
        self.assertEqual(r, {"A": (1000.0, 800.0, 700.0), "B": (600.0, 500.0, 500.0), "C": (90.0, 0.0, 0.0)})
        self.assertEqual(sum(hisob.ulush(100.0, {"A": 1, "B": 1, "C": 1}, "A").values()), 100.0)
        self.assertEqual(hisob.ulush(50.0, {}, "A"), {"A": 50.0})


if __name__ == "__main__":
    unittest.main()
