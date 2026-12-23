"""Testlar uchun vaqtinchalik baza: haqiqiy ma'lumotlar papkasiga tegilmaydi."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="davomat_test_")

import umumiy.asos as asos  # noqa: E402

asos.sozlama_yukla()


def yangi_baza():
    """Har test sinfi bo'sh bazadan boshlanadi."""
    f = tempfile.mktemp(suffix=".db", dir=os.environ["DATA_DIR"])
    asos.db.ochish(f)
    return asos.db
