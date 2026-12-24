"""Qarzi yo'q mijoz qarzdor bo'lib chiqmasin: mijoz balansi (vozvrat) va «Qo'lda» qatorlarni tizim bilan solishtirish."""
import json
import unittest
from datetime import datetime
from unittest import mock

from tests.yordam import yangi_baza

from qarzdorlik import hisobot, manba
from qarzdorlik.hisob import balans_boyicha, nom_boshi
from umumiy.salesdoc import SalesDocError

HOZIR = datetime.fromisoformat("2026-12-23T16:46:00+05:00")


def balans(*rows, nomlar=("Наличный Cум", "Безналичный Cум", "Доллар США", "Clic")):
    """«Балансы клиентов» javobi: 0 — ID, 2 — nomi, 11 — umumiy, 12 dan — har valyuta."""
    return json.dumps({"currencyNames": list(nomlar), "data": [
        [i, i, nom, "", "", "", "", "", "", "", "", "0", *b, "", ""] for i, nom, *b in rows]})


def buyurtma(i, cid, dolg, sana="01.12.2026 09:00:00", valyuta="Наличный Cум", client="Ali"):
    return {"id": i, "client_id": cid, "client": client, "currency": valyuta, "date": sana, "dolg": dolg, "summa": dolg}


class Hisob(unittest.TestCase):
    def test_ortiqcha_eng_eski_yukdan_ayiriladi(self):
        y = [("b", "1", "uzs", "2026-12-05", 100), ("a", "1", "uzs", "2026-12-01", 80), ("c", "2", "uzs", "2026-12-01", 50)]
        self.assertEqual(balans_boyicha(y, {("1", "uzs"): 70, ("2", "uzs"): 50}), {"a": 0, "b": 70})
        self.assertEqual(balans_boyicha(y, {("1", "uzs"): 500, ("2", "uzs"): 50}), {})      # balans katta — yukka tegilmaydi

    def test_mijoz_balansda_yoq_yoki_ortiqcha_tolagan(self):
        y = [("a", "1", "uzs", "", 80), ("c", "2", "uzs", "", 50)]
        self.assertEqual(balans_boyicha(y, {("2", "uzs"): 50}), {"a": 0})
        self.assertEqual(balans_boyicha(y, {("1", "uzs"): -9, ("2", "uzs"): 50}), {"a": 0})

    def test_chala_balansga_ishonilmaydi(self):
        y = [(i, str(i), "uzs", "", 10) for i in range(100)]
        self.assertIsNone(balans_boyicha(y, {(str(i), "uzs"): 10 for i in range(90)}))
        self.assertIsNone(balans_boyicha(y[:2], {}))
        self.assertEqual(balans_boyicha([], {}), {})

    def test_nom_boshi(self):
        k = {"sinovmijozbir", "sinovboshqa", "ali"}
        self.assertEqual(nom_boshi("sinovmijozbirikki", k), "sinovmijozbir")
        self.assertIsNone(nom_boshi("alisher", k))                                       # juda qisqa
        self.assertIsNone(nom_boshi("namunadokon1", {"namunadokon12", "namunadokon13"}))      # bittadan ko'p


class Manba(unittest.TestCase):
    def setUp(self):
        yangi_baza()
        manba.SD_OPEN_CACHE.clear()
        self.addCleanup(manba.SD_OPEN_CACHE.clear)

    def test_balans_oqish(self):
        b = manba._sd_balans(balans(("a1", "Ali", "-1,500,000", "500,000", "-20.5", "0")))
        self.assertEqual(b, {("a1", "uzs"): 1000000.0, ("a1", "usd"): 20.5})
        for yomon in ("<html>", "{}", '{"currencyNames": ["Сум"], "data": [["a"]]}'):
            with self.assertRaises(SalesDocError):
                manba._sd_balans(yomon)

    def ochiq(self, javob):
        def sd_get(yol, nima, **k):
            if yol != manba.SD_BALANS_PATH:
                return json.dumps({"data": [buyurtma("1", "a", -1000), buyurtma("2", "b", -300), buyurtma("3", "b", -400, "05.12.2026")]})
            if isinstance(javob, Exception):
                raise javob
            return javob
        with mock.patch.object(manba, "sd_get", sd_get):
            return {k: r["debt"] for k, r in manba.sd_open_debts().items()}

    def test_vozvrat_qarzni_kamaytiradi(self):
        self.assertEqual(self.ochiq(balans(("b", "Vali", "-500", "0", "0", "0"))), {"2": 100.0, "3": 400.0})

    def test_balans_olinmasa_qarz_yoqolmaydi(self):
        for j in (SalesDocError("ruxsat yo'q"), "<html>", balans()):
            self.assertEqual(self.ochiq(j), {"1": 1000.0, "2": 300.0, "3": 400.0})

    def test_garnier(self):
        def ol(f, yol, nima, **k):
            return balans(("a", "Mijoz G", "-300", "0", "0"), nomlar=("Наличный Cум", "Безналичный Cум", "Доллар США")) \
                if yol == manba.SD_BALANS_PATH else json.dumps({"data": [buyurtma("1", "a", -580), buyurtma("2", "a", -890), buyurtma("3", "a", 0)]})
        with mock.patch.object(manba, "_firm_sd_get", ol):
            self.assertEqual([r[3] for r in manba.firm_rows("garnier", all_orders=True)], [0, 300, 0])


class Qolda(unittest.TestCase):
    """Excel'da «Qo'lda» bo'lib qolgan mijoz SalesDoc'da bor bo'lsa — qarzi o'sha yerdagidek."""

    def setUp(self):
        self.db = yangi_baza()
        manba.SD_OPEN_CACHE.clear()
        for m in (hisobot, manba):
            p = mock.patch.object(m, "now_local", lambda: HOZIR)
            p.start()
            self.addCleanup(p.stop)
        for k, v in (("base_day", "2026-12-13"), ("xl_day", "2026-12-12")):
            self.db.x("INSERT INTO dq_info(k, v) VALUES(?,?)", (k, v))

    def hisob(self, qator, buyurtmalar, ochiq=(), tolov=None):
        """qator — (nomi, yuk sanasi, summa); buyurtmalar — SalesDoc'dagi hammasi (nomi, sana, summa); ochiq — qarzi borlari."""
        ck = manba.dq_ckey(qator[0])
        self.db.x("INSERT INTO dq_base(ckey, source, currency, odate, client, agent, tel, amount) VALUES(?,'qolda','uzs',?,?,'','',?)",
                  (ck, qator[1], qator[0], qator[2]))
        if tolov:
            self.db.x("INSERT INTO dq_pay(ckey, source, currency, date, amount, note, by, at) VALUES(?,'qolda','uzs','2026-12-20',?,'','a','')", (ck, tolov))
        manba.orders_save("salesdoc", [(manba.dq_fkey(n), "uzs", s, sm, n, "", str(i)) for i, (n, s, sm) in enumerate(buyurtmalar)])
        e = {str(i): {"oid": str(i), "client": n, "currency": "uzs", "odate": s, "summa": q, "debt": q, "agent": "", "tel": "", "srok": ""}
             for i, (n, s, q) in enumerate(ochiq)}
        with mock.patch.object(hisobot, "sd_cfg", lambda: {"username": "x"}), mock.patch.object(hisobot, "sd_open_debts", lambda *a: e):
            rep, err = hisobot.sd_paid_report("2026-12-13", "2026-12-23")
        self.assertIsNone(err)
        return {c["source"]: c["left"] for c in rep["clients"]}

    def test_yuki_qaytarilgan(self):
        self.assertEqual(self.hisob(("Mijoz A", "2026-12-12", 300), [("Mijoz A", "2026-07-31", 850)]), {"qolda": 0})

    def test_sanasi_ozgargan_yuk_ikki_marta_sanalmaydi(self):
        y = [("Mijoz B", "2026-12-15", 2000)]
        self.assertEqual(self.hisob(("Mijoz B", "2026-12-12", 2000), y, y), {"qolda": 0, "salesdoc": 2000})

    def test_nomi_ozgargan(self):
        n = "Sinovmijoz-Bir"
        r = self.hisob(("Sinovmijoz Bir Ikki", "2026-05-17", 1222), [(n, "2026-05-17", 3369)], [(n, "2026-05-17", 1122)])
        self.assertEqual(sum(r.values()), 1122)          # 1222 + 1122 emas

    def test_qarzi_borniki_qoladi(self):
        y = [("Ali", "2026-12-10", 900)]
        self.assertEqual(self.hisob(("Ali", "2026-12-12", 1000), y, y)["qolda"], 900)

    def test_tizimda_yoq_mijoz_oz_holicha(self):
        self.assertEqual(self.hisob(("Mijoz V", "", 620), [("Ali", "2026-12-10", 900)]), {"qolda": 620})

    def test_xodim_va_tolov_kiritilganga_tegilmaydi(self):
        self.assertEqual(self.hisob(("Ali иш хаки", "", 500), [("Ali иш хаки", "2026-12-01", 5)]), {"qolda": 500})
        self.db.x("DELETE FROM dq_base")
        self.assertEqual(self.hisob(("Vali", "", 500), [("Vali", "2026-12-01", 5)], tolov=100), {"qolda": 400})


if __name__ == "__main__":
    unittest.main()
