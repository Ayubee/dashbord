"""Qarz hisoboti va to'lov kiritish — baza bilan."""
import json
import threading
import unittest
from datetime import datetime
from unittest import mock

from tests.yordam import asos, yangi_baza

from qarzdorlik import amallar, hisobot, manba

HOZIR = datetime.fromisoformat("2026-12-23T16:46:00+05:00")


class Qarz(unittest.TestCase):
    def setUp(self):
        self.db = db = yangi_baza()
        amallar.PAY_RID.clear()
        manba.SD_OPEN_CACHE.clear()
        for m in (hisobot, amallar, manba):
            p = mock.patch.object(m, "now_local", lambda: HOZIR)
            p.start()
            self.addCleanup(p.stop)
        db.x("INSERT INTO dq_base(ckey, source, currency, odate, client, agent, tel, amount) VALUES('ali','qolda','uzs','','Ali','','',1000)")
        for k, v in (("base_day", "2026-12-13"), ("xl_day", "2026-12-12")):
            db.x("INSERT INTO dq_info(k, v) VALUES(?,?)", (k, v))

    def tolov(self, **b):
        return amallar.dq_pay_add({"ckey": "ali", "source": "qolda", "currency": "uzs", "date": "2026-12-23", **b}, "admin")

    def test_ortiqcha_tolov_sorab_kiritiladi(self):
        st, r = self.tolov(amount="1 500")
        self.assertEqual((st, r["ortiqcha"]), (409, 500))
        self.assertEqual(self.db.q("SELECT COUNT(*) n FROM dq_pay")[0]["n"], 0)
        self.assertEqual(self.tolov(amount="1 500", ortiqcha=True)[0], 200)

    def test_sana_chegarasi(self):
        for d in ("2027-01-01", "2020-01-01", "2026-02-31"):
            self.assertEqual(self.tolov(amount="10", date=d)[0], 400, d)

    def test_ikki_marta_bosilsa_bitta_yoziladi(self):
        ts = [threading.Thread(target=lambda: self.tolov(amount="100", rid="x1")) for _ in range(6)]
        [t.start() for t in ts], [t.join() for t in ts]
        self.assertEqual(self.db.q("SELECT amount FROM dq_pay"), [{"amount": 100.0}])

    def test_ochirilgan_tolov_jurnalda_qoladi(self):
        pid = self.tolov(amount="100")[1]["id"]
        self.assertEqual(amallar.dq_pay_del({"id": pid}, "admin")[0], 200)
        self.assertEqual(amallar.dq_pay_del({"id": pid}, "admin")[0], 404)
        h = amallar.dq_history("ali")
        self.assertEqual((h["pays"], h["ochirilgan"][0]["amount"], h["ochirilgan"][0]["del_by"]), ([], 100.0, "admin"))

    def test_hisobot_qolda(self):
        self.tolov(amount="300", date="2026-12-23")
        rep, err = self.rep("2026-12-13", "2026-12-23")
        self.assertIsNone(err)
        c = rep["clients"][0]
        self.assertEqual((c["base"], c["left"], c["paid"], c["total"]), (1000, 700, 300, 300))

    def rep(self, d1, d2):
        with mock.patch.object(hisobot, "sd_open_debts", lambda *a: {}):
            return hisobot.sd_paid_report(d1, d2)

    def test_oddiy_foydalanuvchi_faqat_izoh_va_sana(self):
        amallar.dq_meta_save({"ckey": "ali", "client": "Ali", "javobgar": "Umid", "holat": "Unadigan"}, "admin")
        amallar.dq_meta_save({"ckey": "ali", "client": "Ali", "javobgar": "Boshqa", "holat": "", "comment": "ertaga",
                              "promise": "2026-12-24"}, "xodim", admin=False)
        r = self.db.q("SELECT javobgar, holat, comment, promise FROM dq_meta")[0]
        self.assertEqual(tuple(r.values()), ("Umid", "Unadigan", "ertaga", "2026-12-24"))

    def test_ochirilgan_yuk_belgilanadi(self):
        for d, oid in (("2026-12-20", "7"), ("2026-12-20", "8"), ("2026-12-21", "8")):
            self.db.x("INSERT INTO sd_debt_snap(date, oid, client_id, client, currency, odate, summa, debt) "
                      "VALUES(?,?,'1','Vali','uzs','2026-12-19',50,50)", (d, oid))
        manba.yoqolgan_belgila({"8", "9"})
        y = hisobot._yoqolgan(manba.dq_info(), "2026-12-20", "2026-12-23", {})
        self.assertEqual((y["n"], y["uzs"]), (1, 50))


class Huquq(unittest.TestCase):
    def test_faqat_admin(self):
        from umumiy import kirish
        yangi_baza()
        kirish.add_account("bosh", "parol-123")
        kirish.add_account("oddiy", "parol-123")
        for p in ("/api/backup.zip", "/api/backup/restore", "/api/users/add", "/api/dq/import", "/api/dq/pay", "/api/settings"):
            self.assertIsNone(kirish.ruxsat(p, "bosh"))
            self.assertTrue(kirish.ruxsat(p, "oddiy"), p)
        for p in ("/api/absence", "/api/events/add", "/api/dq/meta", "/api/users/password", "/api/day", "/api/terminals/person"):
            self.assertIsNone(kirish.ruxsat(p, "oddiy"), p)

    def test_parol_almashsa_boshqa_sessiyalar_yopiladi(self):
        from umumiy import kirish
        db = yangi_baza()
        for t, u in (("a", "ali"), ("b", "ali"), ("c", "vali")):
            db.x("INSERT INTO sessions(token, username, expires) VALUES(?,?,9e12)", (t, u))
        kirish.boshqa_sessiyalar("ali", "a")
        self.assertEqual([r["token"] for r in db.q("SELECT token FROM sessions ORDER BY token")], ["a", "c"])


class Sozlama(unittest.TestCase):
    def test_yozish_uzilsa_eski_fayl_butun(self):
        asos.save_config({"a": 1})
        with self.assertRaises(TypeError):
            asos.save_config({"a": object()})
        with open(asos.CONFIG_PATH, encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"a": 1})


if __name__ == "__main__":
    unittest.main()
