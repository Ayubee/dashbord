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


if __name__ == "__main__":
    unittest.main()
