"""Qarzdorlik kartalari tartibi foydalanuvchi xohishi bilan qat'iy: ruxsatsiz o'zgarmasin."""
import os
import re
import unittest

JS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web", "qarzdorlik", "qarzdorlik.js")


class Tartib(unittest.TestCase):
    def test_kartalar_ikki_qator(self):
        with open(JS, encoding="utf-8") as f:
            s = f.read()
        k = re.search(r"const DQ_ORDER = \[(.*?)\]", s).group(1).replace('"', "").split(", ")
        # chapda «Umumiy», keyin ustunma-ustun: 5 ustun x 2 qator
        self.assertEqual(k, ["all", "own", "staff", "bad", "good", "late", "fresh", "vd", "paid", "closed", "tom"])
        self.assertIn('const cards = `<div class="stats dqstats dqcols">', s)      # ustida boshqa kartalar qatori yo'q

    def test_uchirilgan_summa_tanlangan_kunniki(self):
        """«Uchirayotganlar» va «Umumiy»dagi summa bugungi yoki kalendarda tanlangan kunniki bo'lsin;
        1 / 7 / 15 kunlik tugmalari foydalanuvchi xohishi bilan yo'q."""
        with open(JS, encoding="utf-8") as f:
            s = f.read()
        self.assertIn('["closed", () => "Qarzini uchirayotganlar", "green", c => (c._o || c).paid > 0.005]', s)
        self.assertIn("fmt(T[x].paid, x)", s)
        self.assertNotIn("fmt(T[x].total, x)", s)
        self.assertNotIn("dqDays", s)

    def test_eslatmalar_qongiroqchada(self):
        """Eslatmalar sahifadagi sariq tasmada emas, qo'ng'iroqchada: foydalanuvchi shunday so'ragan."""
        with open(JS, encoding="utf-8") as f:
            s = f.read()
        self.assertIn("eslatmaQoy(l, dqOn)", s)
        self.assertNotIn("ta eslatma", s)

    def test_kutilayotganda_kelmagan_qism_otadi(self):
        """Foydalanuvchi qoidasi (25.12.2026): kutilgan summaning kelmagan qismi ertasi kunnikiga qo'shiladi."""
        with open(JS, encoding="utf-8") as f:
            s = f.read()
        self.assertIn("p.today + p.d15 + p.old", s)
        self.assertIn('k === "vd" ? dqVdAmt(c)', s)
        self.assertIn("old: dqVdLate(c) ? c.left : 0", s)
        self.assertIn("l[4] < dqRef()", s)


if __name__ == "__main__":
    unittest.main()
