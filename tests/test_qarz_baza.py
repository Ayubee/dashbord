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

    def test_birlashtirilgan_mijoz_yuki_ikki_marta_sanalmaydi(self):
        # «Rafiq»: Excel kuni 12.12; bazada 11.12 (500) va 14.12 (900) yuki bor, 14.12 dagisi — Excel'dan keyingi yangi yuk
        for od, a in (("2026-12-11", 500), ("2026-12-14", 900)):
            self.db.x("INSERT INTO dq_base(ckey, source, currency, odate, client, agent, tel, amount) VALUES('rafiq','salesdoc','uzs',?,'Rafiq','','',?)", (od, a))
        yuk = {str(i): {"oid": str(i), "client": "Rafiq Навоий", "currency": "uzs", "odate": od, "summa": a, "debt": a, "agent": "", "tel": "", "srok": ""}
               for i, (od, a) in enumerate((("2026-12-11", 500.0), ("2026-12-14", 900.0)))}
        with mock.patch.object(hisobot, "sd_cfg", lambda: {"username": "x"}), \
                mock.patch.object(hisobot, "sd_open_debts", lambda *a: yuk):
            rep, err = hisobot.sd_paid_report("2026-12-13", "2026-12-23")
        self.assertIsNone(err)
        r = [c for c in rep["clients"] if c["ckey"] == "rafiq"]
        self.assertEqual([(c["base"], c["left"], c["total"]) for c in r], [(1400.0, 1400.0, 0.0)])

    def hisob(self, yuk):
        rows = {str(i): {"oid": str(i), "client": cl, "currency": "uzs", "odate": od, "summa": sm, "debt": q, "agent": ag, "tel": "", "srok": ""}
                for i, (cl, od, sm, q, ag) in enumerate(yuk)}
        with mock.patch.object(hisobot, "sd_cfg", lambda: {"username": "x"}), \
                mock.patch.object(hisobot, "sd_open_debts", lambda *a: rows):
            rep, err = hisobot.sd_paid_report("2026-12-13", "2026-12-23")
        self.assertIsNone(err)
        return {(c["ckey"], c["source"]): c for c in rep["clients"]}

    def excel(self, ck, cl, od, a, ag="", src="salesdoc"):
        self.db.x("INSERT INTO dq_base(ckey, source, currency, odate, client, agent, tel, amount) VALUES(?,?,'uzs',?,?,?,'',?)", (ck, src, od, cl, ag, a))

    def test_exceldan_keyin_kiritilgan_yuk_tushib_qolmaydi(self):
        # Excel kuni (12.12) kechqurun kiritilgan yuk Excel'da yo'q, lekin SalesDoc'da qarz
        self.excel("vali", "Vali", "2026-12-05", 100)
        r = self.hisob([("Vali", "2026-12-05", 100.0, 60.0, "A"), ("Vali", "2026-12-12", 450.0, 450.0, "A")])[("vali", "salesdoc")]
        self.assertEqual((r["left"], r["base"], r["total"], r["old_base"]), (510.0, 550.0, 40.0, 450.0))
        self.assertEqual(sum(x[3] for x in r["loads"]), 510.0)

    def test_qolda_qatori_bor_mijoz_ikki_marta_sanalmaydi(self):
        self.excel("vali", "Vali", "2026-12-05", 100)
        self.excel("vali", "Vali", "", 450, src="qolda")
        r = self.hisob([("Vali", "2026-12-05", 100.0, 100.0, "A"), ("Vali", "2026-12-12", 450.0, 450.0, "A")])
        self.assertEqual(r[("vali", "salesdoc")]["left"], 100.0)

    def test_agent_yuk_boyicha_bolinadi(self):
        self.excel("dokon", "Dokon", "2026-12-05", 1000, "Aziz")
        self.excel("dokon", "Dokon", "2026-12-06", 500, "Store")
        yuk = [("Dokon", "2026-12-05", 1000.0, 700.0, "Aziz"), ("Dokon", "2026-12-06", 500.0, 500.0, "Store")]
        r = self.hisob(yuk)[("dokon", "salesdoc")]
        self.assertEqual((r["agent"], r["left"]), ("Aziz", 1200.0))
        self.assertEqual([(p["agent"], p["base"], p["left"], p["total"]) for p in r["parts"]], [("Aziz", 1000.0, 700.0, 300.0), ("Store", 500.0, 500.0, 0.0)])
        self.db.x("INSERT INTO dq_meta(ckey, agent) VALUES('dokon','Karim')")       # qo'lda qo'yilgan agent qoladi
        r = self.hisob(yuk)[("dokon", "salesdoc")]
        self.assertEqual((r["agent"], r.get("parts")), ("Karim", None))

    def test_shu_oyda_tolangan(self):
        self.db.x("INSERT INTO dq_pay(ckey, source, currency, date, amount, note, by, at) VALUES('ali','qolda','uzs','2026-12-20',300,'','a','')")
        self.db.x("INSERT INTO dq_pay(ckey, source, currency, date, amount, note, by, at) VALUES('ali','qolda','uzs','2026-11-30',999,'','a','')")
        p = [{"cur": "uzs", "amount": 700.0, "client": "Ali", "date": "2026-12-05"}, {"cur": "usd", "amount": 5.0, "client": "Vali", "date": "2026-12-06"}]
        with mock.patch.object(hisobot, "sd_cfg", lambda: {"username": "x"}), mock.patch.object(hisobot, "sd_payments", lambda *a, **k: p), \
                mock.patch.object(hisobot, "firm_on", lambda f: False):
            d = hisobot.dq_oy_tolov()
            self.assertEqual((d["from"], d["to"], d["uzs"], d["usd"], d["n"], d["ok"]), ("2026-12-01", "2026-12-23", 1000.0, 5.0, 3, True))
            self.assertEqual([x["amount"] for x in hisobot.dq_tolovlar("ali", "salesdoc", "uzs", "2026-12")["rows"]], [700.0])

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
