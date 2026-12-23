"""Davomatning sof hisobi."""
import unittest
from datetime import datetime, timedelta, timezone

from davomat.hisob import boshlangan_kun, davomat_foizi, kelmagan_holati, kun_hisobi

TZ = timezone(timedelta(hours=5))
SMENA = 20 * 3600


def e(vaqt, tur, sana="2026-12-22"):
    return {"time": f"{sana}T{vaqt}:00+05:00", "kind": tur}


def kun(evs, sana="2026-12-22", hozir="2026-12-23T16:46", dam=False, bosh="08:00"):
    return kun_hisobi(evs, sana, datetime.fromisoformat(hozir).replace(tzinfo=TZ), bosh, dam, SMENA)


class KunHisobi(unittest.TestCase):
    def test_oddiy_kun(self):
        r = kun([e("08:20", "in"), e("18:05", "out")])
        self.assertEqual((r["worked_min"], r["late_min"], r["no_in"], r["no_out"], r["inside"]), (585, 20, False, False, False))

    def test_tushlik(self):
        r = kun([e("07:50", "in"), e("12:00", "out"), e("13:00", "in"), e("18:00", "out")])
        self.assertEqual((r["worked_min"], r["late_min"]), (550, 0))

    def test_ketishi_belgilanmagan(self):
        r = kun([e("08:00", "in")])
        self.assertTrue(r["no_out"])
        self.assertEqual(r["worked_min"], 0)

    def test_tushlikdan_keyin_chiqish_yoq(self):
        r = kun([e("08:00", "in"), e("12:00", "out"), e("13:00", "in")])
        self.assertTrue(r["no_out"])
        self.assertEqual(r["worked_min"], 240)      # faqat aniq bo'lgan qismi

    def test_faqat_ketdi(self):
        r = kun([e("18:00", "out")])
        self.assertTrue(r["no_in"])
        self.assertEqual((r["late_min"], r["first"]), (0, None))     # 10 soat kechikdi deb yozilmaydi

    def test_bugun_ishda(self):
        r = kun([e("08:00", "in", "2026-12-23")], "2026-12-23")
        self.assertEqual((r["inside"], r["no_out"], r["worked_min"]), (True, False, 526))

    def test_tungi_smena(self):
        r = kun([e("22:00", "in"), e("06:00", "out", "2026-12-23")])
        self.assertEqual(r["worked_min"], 480)
        self.assertTrue(kun([e("22:00", "in")], hozir="2026-12-23T03:00")["inside"])
        self.assertTrue(kun([e("08:00", "in")], hozir="2026-12-23T16:46")["no_out"])

    def test_takror_hisobga_olinmaydi(self):
        self.assertIsNone(kun([e("08:00", "repeat")]))
        self.assertEqual(kun([e("08:00", "in"), e("08:01", "repeat"), e("17:00", "out")])["worked_min"], 540)

    def test_dam_olish_kuni_kechikish_yoq(self):
        self.assertEqual(kun([e("11:00", "in"), e("15:00", "out")], dam=True)["late_min"], 0)


class Foiz(unittest.TestCase):
    def test_foiz(self):
        self.assertEqual(davomat_foizi(20, 19), 95)
        self.assertIsNone(davomat_foizi(0, 0))

    def test_boshlangan_kun(self):
        self.assertEqual(boshlangan_kun("2026-11-10T09:00:00+05:00", "2026-11-03"), "2026-11-03")
        self.assertEqual(boshlangan_kun("2026-11-10T09:00:00+05:00", None), "2026-11-10")
        self.assertEqual(boshlangan_kun(None, None), "")

    def test_kelmagan_holati(self):
        self.assertEqual(kelmagan_holati(None, True), "pending")
        self.assertEqual(kelmagan_holati(None, False), "absent")
        self.assertEqual(kelmagan_holati({"kind": "excused"}, True), "excused")


if __name__ == "__main__":
    unittest.main()
