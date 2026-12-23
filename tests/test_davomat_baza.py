"""Davomat hisobi baza bilan: oylik, dam olish, ishga qo'shilgan kun, belgilar, takror yozuv."""
import threading
import unittest
from datetime import datetime
from unittest import mock

from tests.yordam import asos, yangi_baza

from davomat import hisobot, kalendar, shaxs, xodimlar

HOZIR = datetime.fromisoformat("2026-12-23T16:46:00+05:00")


class Oylik(unittest.TestCase):
    def setUp(self):
        self.db = db = yangi_baza()
        asos.CFG.update(work_start="08:00", weekly_off=[0], repeat_gap_seconds=60, max_shift_hours=20)
        for m in (hisobot, shaxs, kalendar, xodimlar):
            if hasattr(m, "now_local"):
                p = mock.patch.object(m, "now_local", lambda: HOZIR)
                p.start()
                self.addCleanup(p.stop)
        db.x("INSERT INTO terminals(id, name, host, port, username, password) VALUES(1,'T','h',80,'','')")
        db.x("INSERT INTO staff(id, name, code, dept, created) VALUES(1,'Ali','1','Sklad','2026-12-15T09:00:00+05:00')")
        db.x("INSERT INTO term_users(terminal_id, emp, name) VALUES(1,'5','Ali')")
        db.x("INSERT INTO links(terminal_id, emp, staff_id) VALUES(1,'5',1)")
        self.n = 0
        for d in ("16", "17", "21", "22"):          # 21.12.2026 — dushanba (dam olish)
            self.otish(f"2026-12-{d}T08:10:00+05:00", "in")
            self.otish(f"2026-12-{d}T17:00:00+05:00", "out")

    def otish(self, t, tur):
        self.n += 1
        self.db.x("INSERT INTO events(terminal_id, serial, time, date, emp, name, att_status, verify, picture_url, manual_kind) "
                  "VALUES(1,?,?,?,'5','Ali','','','',?)", (self.n, t, t[:10], tur))

    def test_ishga_qoshilgandan_oldin_kelmadi_emas(self):
        self.assertEqual(hisobot.day_summary("2026-12-03", None)["stats"]["absent"], 0)
        self.assertEqual(hisobot.day_summary("2026-12-18", None)["stats"]["absent"], 1)

    def test_bugun_hali_kelmagan(self):
        s = hisobot.day_summary("2026-12-23", None)
        self.assertEqual((s["stats"]["absent"], s["stats"]["pending"], s["absent"][0]["holat"]), (0, 1, "pending"))

    def test_oylik_foiz_100_dan_oshmaydi(self):
        r = hisobot.month_summary("2026-12", None)["rows"][0]
        # 15..22-dekabr: 7 ish kuni (21 — dam olish), shundan 3 kuni kelgan; dam olish kuni kelgani foizga kirmaydi
        self.assertEqual((r["work_days"], r["came_work_days"], r["total_days"], r["absent_days"], r["rate"]), (7, 3, 4, 4, 43))

    def test_dinamika(self):
        k = {x["date"][8:]: x for x in hisobot.dinamika("2026-12-16", "2026-12-31", None)["days"]}
        self.assertEqual(max(k), "23")                       # kelajak kunlar yo'q
        self.assertEqual((k["16"]["rate"], k["18"]["rate"], k["21"]["rate"]), (100, 0, None))   # 21 — dam olish
        self.assertEqual((k["22"]["tugadi"], k["23"]["tugadi"]), (True, False))

    def test_keyin_bayram_qilinsa_sababsiz_qolmaydi(self):
        kalendar.set_absence({"key": "s1", "kind": "unexcused", "from": "2026-12-18"}, "a")
        self.assertEqual(hisobot.month_summary("2026-12", None)["rows"][0]["unexcused_days"], 1)
        self.db.x("INSERT INTO calendar(date, kind, name) VALUES('2026-12-18','holiday','Bayram')")
        self.assertEqual(hisobot.month_summary("2026-12", None)["rows"][0]["unexcused_days"], 0)

    def test_belgi_boglanganda_kochadi(self):
        self.db.x("INSERT INTO term_users(terminal_id, emp, name) VALUES(1,'9','Vali')")
        self.db.x("INSERT INTO absences(pkey, date, kind, reason) VALUES('t1-9','2026-12-18','excused','Otpusk')")
        xodimlar.link_user({"terminal_id": 1, "emp": "9", "staff_id": 1})
        self.assertEqual(self.db.q("SELECT pkey, reason FROM absences"), [{"pkey": "s1", "reason": "Otpusk"}])

    def test_takror_qolda_yozuv(self):
        natija, b = [], {"key": "s1", "kind": "in", "date": "2026-12-19", "time": "08:00"}
        ts = [threading.Thread(target=lambda: natija.append(shaxs.add_manual_event(dict(b), "a")[0])) for _ in range(8)]
        [t.start() for t in ts], [t.join() for t in ts]
        self.assertEqual(sorted(natija), [200] + [409] * 7)

    def test_csv_da_hamma_kelmaganlar(self):
        t = hisobot.export_csv("2026-12-18", "2026-12-18", None)
        self.assertIn("Kelmadi", t if isinstance(t, str) else t.decode("utf-8-sig"))


if __name__ == "__main__":
    unittest.main()
