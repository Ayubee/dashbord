"""Tez ochilish: SalesDoc'dan olingan to'lovlar saqlanadi, sahifa har safar SalesDoc'ni kutmaydi."""
import json
import unittest
from datetime import datetime
from unittest import mock

from tests import yordam
from qarzdorlik import manba

BUGUN = datetime.fromisoformat("2026-12-23T16:00:00+05:00")


class Tolov(unittest.TestCase):
    def setUp(self):
        yordam.yangi_baza()
        self.sorov, self.fon = [], []
        self.qator = [("2026-12-20", 100), ("2026-12-22", 50)]
        manba.PAY_KUN.clear()
        manba.SD_PAY_CACHE.clear()

        def olish(path, *a, **k):
            d1, d2 = path.split("datestart=")[1][:10], path.split("endstart=")[1][:10]
            self.sorov.append((d1, d2))
            return json.dumps({"dataObjs": [{"transType": "Оплата", "currency": "Сум", "sumOrigin": s, "clientName": "Ali", "date": k}
                                            for k, s in self.qator if not k[:2] == "20" or d1 <= k <= d2]})
        for p in (mock.patch.object(manba, "sd_get", olish), mock.patch.object(manba, "now_local", lambda: BUGUN),
                  mock.patch.object(manba, "dq_bg_refresh", self.fon.append)):
            p.start()
            self.addCleanup(p.stop)

    def jami(self, d1, d2, **k):
        return sum(x["amount"] for x in manba.sd_payments(d1, d2, **k))

    def test_davr_ichidagi_sana_qayta_soralmaydi(self):
        self.assertEqual(self.jami("2026-12-01", "2026-12-23", stale=True), 150.0)
        self.assertEqual(self.jami("2026-12-21", "2026-12-23", stale=True), 50.0)
        self.assertEqual(self.sorov, [("2026-12-01", "2026-12-23")])
        self.assertEqual(self.fon, [])

    def test_eskirgani_darhol_yangisi_fonda(self):
        self.jami("2026-12-20", "2026-12-23", stale=True)
        for k, (t, v) in list(manba.PAY_KUN.items()):
            manba.PAY_KUN[k] = (t - 600, v)
        self.assertEqual(self.jami("2026-12-20", "2026-12-23", stale=True), 150.0)
        self.assertEqual((len(self.sorov), self.fon), (1, [("2026-12-20", "2026-12-23")]))
        self.qator.append(("2026-12-23", 7))
        self.assertEqual(self.jami("2026-12-20", "2026-12-23", max_age=5), 157.0)      # hisobot/«Yangilash» — har doim yangisi

    def test_sanasi_oqilmasa_davr_boyicha_saqlanadi(self):
        self.qator = [("noma'lum", 30)]
        self.assertEqual(self.jami("2026-12-20", "2026-12-23", stale=True), 30.0)
        self.assertEqual(self.jami("2026-12-20", "2026-12-23", stale=True), 30.0)
        self.assertEqual((len(self.sorov), len(manba.PAY_KUN)), (1, 0))

    def test_rus_sanasi(self):
        self.qator = [("22.12.2026 14:05", 40)]
        self.assertEqual(self.jami("2026-12-20", "2026-12-23", stale=True), 40.0)
        self.assertEqual(self.jami("2026-12-22", "2026-12-22", stale=True), 40.0)


if __name__ == "__main__":
    unittest.main()
