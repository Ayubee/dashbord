"""Hamma buyurtmalar ro'yxati kun davomida ham yangilanadi (soatda bir), har daqiqada emas."""
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from tests import yordam

from qarzdorlik import manba


class BuyurtmaYangilash(unittest.TestCase):
    def test_soatda_bir(self):
        yordam.yangi_baza()
        soat = [1_800_000_000.0]
        tun = datetime(2026, 12, 26, 12, 0, tzinfo=timezone(timedelta(hours=5)))
        with mock.patch.dict(manba.SD_ORDERS_STATE, {"try_at": 0, "ok_at": 0}), \
                mock.patch.object(manba, "sd_cfg", lambda: {"username": "x"}), \
                mock.patch.object(manba, "firm_on", lambda f: False), \
                mock.patch.object(manba, "now_local", lambda: tun), \
                mock.patch.object(manba, "dq_info", lambda: {"orders:salesdoc": "[]"}), \
                mock.patch.object(manba.time, "time", lambda: soat[0]), \
                mock.patch.object(manba, "sd_orders_refresh", return_value=1) as f:
            manba.firm_tick()
            soat[0] += 60
            manba.firm_tick()
            self.assertEqual(f.call_count, 1)
            soat[0] += 3600
            manba.firm_tick()
            self.assertEqual(f.call_count, 2)
            f.side_effect = manba.SalesDocError("ulanmadi")     # xatodan keyin 30 daqiqa kutib, qayta uriniladi
            soat[0] += 3700
            manba.firm_tick()
            soat[0] += 60
            manba.firm_tick()
            self.assertEqual(f.call_count, 3)


if __name__ == "__main__":
    unittest.main()
