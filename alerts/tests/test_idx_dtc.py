"""22-Dec: NIFTY / BANKNIFTY 12:15 day-trend (EXPERIMENTAL). Fires only at the 12:15 candle with 60m trend + day's average +
0.3 daily ATR from the open; stop 0.3 ATR; exit at 15:15; one call per index per day.   python alerts/tests/test_idx_dtc.py"""
import sys
from pathlib import Path
import numpy as np
import pandas as pd
ROOT = Path(__file__).resolve().parents[2]; sys.path.insert(0, str(ROOT))
from alerts import idx_dtc as D  # noqa: E402

ok = 0


def check(c, n):
    global ok
    assert c, n
    ok += 1; print("✅", n)


day = pd.Timestamp("2026-12-22")
h1 = pd.DataFrame(dict(time=pd.date_range(day - pd.Timedelta(days=30), periods=200, freq="h") + pd.Timedelta(minutes=15)))
h1["close"] = np.linspace(25000, 25800, len(h1)); h1["open"] = h1.close - 5; h1["high"] = h1.close + 10; h1["low"] = h1.close - 10
h1 = h1[h1.time + pd.Timedelta(minutes=60) <= day + pd.Timedelta(hours=12, minutes=15)]
dd = pd.DataFrame(dict(time=pd.bdate_range(end=day - pd.Timedelta(days=1), periods=30)))
dd["close"] = 25700.0; dd["high"] = 25825.0; dd["low"] = 25575.0; dd["open"] = 25700.0                       # daily ATR = 250
t = pd.date_range(day + pd.Timedelta(hours=9, minutes=15), day + pd.Timedelta(hours=12), freq="15min")      # last = 12:00 candle
px = np.linspace(25700, 25800, len(t))                                                                     # +100 = 0.4 ATR
c15 = pd.DataFrame(dict(time=t, open=px - 3, high=px + 5, low=px - 5, close=px, volume=1000.0)); c15.loc[0, "open"] = 25700.0
now = day + pd.Timedelta(hours=12, minutes=17)
s = D.evaluate(c15, h1, dd, now)
check(s["side"] == "BUY" and s["checkpoint"] == "12:15" and abs(s["stop_dist"] - 75) < 0.01, "12:15 candle, uptrend, above average, 0.4 ATR up -> BUY, stop 0.3 ATR (75 pts)")
check(D.evaluate(c15.iloc[:-1], h1, dd, now)["side"] is None, "11:45 candle is not the checkpoint -> nothing")
late = pd.concat([c15, c15.iloc[[-1]].assign(time=day + pd.Timedelta(hours=12, minutes=15))], ignore_index=True)
check(D.evaluate(late, h1, dd, now + pd.Timedelta(minutes=15))["side"] == "BUY", "one candle late (12:32 scan) -> 12:15 still evaluated")
weak = c15.copy(); weak.loc[weak.index[-1], "close"] = 25740.0
check(D.evaluate(weak, h1, dd, now)["side"] is None, "only 0.16 ATR from the open -> nothing")
dn = c15.copy(); pxd = np.linspace(25700, 25600, len(t)); dn["close"] = pxd; dn["high"] = pxd + 5; dn["low"] = pxd - 5; dn["open"] = pxd + 3
dn.loc[0, "open"] = 25700.0
check(D.evaluate(dn, h1, dd, now)["side"] is None, "down move while the 60m trend is up -> nothing")
h1d = h1.copy(); h1d["close"] = h1d.close.values[::-1]
check(D.evaluate(dn, h1d, dd, now)["side"] == "SELL", "down move with 60m trend down -> SELL")
st, msgs = {"day": {"date": str(day.date())}}, []
r = D.run(st, msgs, "NIFTY", {"token": "58875", "lot": 75}, c15, h1, dd, {"ltp": 25805.0}, now)
check(r["note"] == "sent" and len(msgs) == 2 and "EXPERIMENTAL" in msgs[0] and "12:15 day-trend" in msgs[0]
      and "BACKTEST ONLY" in msgs[1] and st["ledger"][0]["cat"] == "FUTURES (EXPERIMENTAL)" and st["ledger"][0]["key"].startswith("IDTC|"),
      "call + WHY sent, labelled EXPERIMENTAL 12:15 day-trend; ledger row in the experimental category")
check(abs(st["idxdtc"]["open"][0]["stop"] - 25730.0) < 0.01, "stop = entry - 75")
D.run(st, msgs, "NIFTY", {"token": "58875"}, c15, h1, dd, {"ltp": 25810.0}, now + pd.Timedelta(minutes=15))
check(len(st["idxdtc"]["open"]) == 1 and len(msgs) == 2, "one call per index per day")
D.track(st, "NIFTY", {"ltp": 25790.0}, day + pd.Timedelta(hours=14))
check(len(st["idxdtc"]["open"]) == 1, "above the stop before 15:15 -> still open")
m2 = []
D.track(st, "NIFTY", {"ltp": 25880.0}, day + pd.Timedelta(hours=15, minutes=17), m2)
rc = st["idxdtc"]["closed"][-1]
check(rc["exit_reason"] == "exit 15:15" and abs(rc["result_R"] - 1.0) < 1e-9 and "+75 pts" in m2[0] and st["ledger"][0]["status"] == "CLOSED",
      "15:17 scan -> exit at live price, +75 pts (+1R), exit alert, ledger closed")
st2, m3 = {"day": {"date": str(day.date())}}, []
D.run(st2, m3, "BANKNIFTY", {"token": "1"}, c15, h1, dd, {"ltp": 25805.0}, now)
D.track(st2, "BANKNIFTY", {"ltp": 25720.0}, day + pd.Timedelta(hours=13))
check(st2["idxdtc"]["closed"][-1]["exit_reason"] == "stop" and st2["idxdtc"]["closed"][-1]["result_R"] == -1.0, "stop hit -> -1R")
st3, m4 = {}, []
check(D.run(st3, m4, "NIFTY", {"token": "1"}, c15, h1, dd, {"ltp": 25805.0}, day + pd.Timedelta(hours=13, minutes=2))["note"] == "too late"
      and not m4, "signal seen only at 13:02 (47 min late) -> not sent")
src = open(D.__file__).read().lower()
check(not any(w in src for w in ("placeorder", "place_order", "smartapi")), "info only – no order code")
print(ok, "idx-dtc checks passed")
