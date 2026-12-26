"""Kunlik qarz nusxasi va kechki hisobot (fon ishchisi)."""
import threading
import time

from qarzdorlik.hisobot import sd_paid_send, vd_sync_now
from qarzdorlik.manba import dq_bg_refresh, firm_tick, pay_davr, SD_DEBT_SNAP_AT, sd_debt_snapshot, SD_DEBT_STATE, SD_OPEN_CACHE
from umumiy.asos import CLOUD, db, now_local
from umumiy.salesdoc import sd_cfg
from umumiy.telegram import tg_cfg, TgError


class SdDebtWorker(threading.Thread):
    """Har kuni 00:05 da SalesDoc qarzlari nusxasi; belgilangan vaqtda kun hisobotini Telegram'ga yuborish.
    Telegram'ni faqat ofis kompyuteri yuboradi (bulut nusxasi ham ishlasa, xabar ikki marta kelmasin)."""
    daemon = True

    def run(self):
        dq_bg_refresh(pay_davr())     # server yoqilishi bilan: birinchi ochilgan sahifa manbalarni kutib qolmasin
        time.sleep(20)
        while True:
            try:
                self.tick()
            except Exception as e:
                SD_DEBT_STATE["error"] = f"{now_local().strftime('%d.%m %H:%M')} · {e}"
                print(f"[salesdoc qarzlar] {e}", flush=True)
            time.sleep(60)

    @staticmethod
    def tick():
        firm_tick()
        if not sd_cfg()["username"]:
            return
        now = now_local()
        day = now.date().isoformat()
        hit = SD_OPEN_CACHE.get("v")
        if not hit or time.time() - hit[0] > 240:     # qarzdorlik sahifasi tez ochilishi uchun ma'lumot doim tayyor tursin
            dq_bg_refresh(pay_davr())
        row = db.q("SELECT taken, sent FROM sd_debt_days WHERE date=?", (day,))
        if not row and (now.hour, now.minute) >= SD_DEBT_SNAP_AT and time.time() - SD_DEBT_STATE["try_at"] > 300:
            SD_DEBT_STATE["try_at"] = time.time()
            n = sd_debt_snapshot(day)
            SD_DEBT_STATE["error"] = None
            vd_sync_now()
            print(f"[salesdoc qarzlar] {day} kun boshi nusxasi: {n} ta buyurtma", flush=True)
            return
        c = tg_cfg()
        if CLOUD or not (row and c["enabled"] and c["token"] and any(x.get("qarz", True) for x in c["chats"]) and c["sd_debt"]) or row[0]["sent"]:
            return
        if now.strftime("%H:%M") < c["sd_debt_time"] or time.time() - SD_DEBT_STATE["send_try"] < 600:
            return
        SD_DEBT_STATE["send_try"] = time.time()
        st, res = sd_paid_send(day)
        if st != 200 or res.get("error"):
            raise TgError(res.get("error") or "yuborilmadi")
