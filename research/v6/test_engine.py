"""Synthetic checks for research/v6/engine.py.  python -m research.v6.test_engine"""
import numpy as np, pandas as pd
from research.v6 import engine as E
ok = 0
def check(n, c):
    global ok; assert c, n; ok += 1; print("✅", n)
# pivots: a swing low at bar 5 must be unknown at bars 5..7 and known from bar 8 (3 bars of confirmation)
l = np.array([10, 9, 8, 7, 6, 5, 6, 7, 8, 9, 10, 11], float); h = l + 1
ph, ph2, phi, pl, pl2, pli, pli2 = E.pivots(h, l, len(l))
check("swing low not visible before its 3 confirmation bars (no look-ahead)", np.isnan(pl[7]) and pl[8] == 5 and pli[8] == 5)
# outcome: BUY, entry at next open, stop first, gap through stop
def mk(rows):
    a = np.array(rows, float); d = pd.DataFrame(dict(time=pd.date_range("2025-01-02 09:00", periods=len(a), freq="5min"), open=a[:, 0], high=a[:, 1], low=a[:, 2], close=a[:, 3], volume=100))
    d["day"] = d.time.dt.normalize(); F = E.features(d); F["atr"] = np.full(len(a), 2.0); return d, F
d, F = mk([[100, 100, 99, 100], [100, 101, 99.5, 100.5], [100.5, 103.5, 100, 103], [103, 104, 102, 103], [103, 103, 102, 102.5]])
r = E.outcome(F, d, 0, 1, 98.8, 0.10, 0.0)
check("entry = next bar's open, stop = ref - 0.10 ATR, R from the executable entry", r["entry"] == 100 and abs(r["R_pts"] - (100 - 98.6)) < 1e-9)
check("1R (101.4) and 2R (102.8) reached, 3R not", r["hit1.0"] == 1 and r["hit2.0"] == 1 and r["hit3.0"] == 0)
d, F = mk([[100, 100, 99, 100], [100, 102, 98.0, 101], [101, 101, 100, 100.5], [100.5, 101, 100, 100.5], [100, 101, 100, 100]])
r = E.outcome(F, d, 0, 1, 98.8, 0.10, 0.0)
check("bar touching stop and target -> stop first (loss)", r["hit1.0"] == 0 and r["G1.0"] == -1.0)
d, F = mk([[100, 100, 99, 100], [100, 100.5, 99.5, 100], [97, 97.5, 96, 97], [97, 98, 96, 97], [97, 98, 96, 97]])
r = E.outcome(F, d, 0, 1, 98.8, 0.10, 0.0)
check("gap below the stop fills at the open (loss beyond -1R)", r["G1.0"] < -1.0 and abs(r["G1.0"] - (97 - 100) / 1.4) < 1e-9)
r = E.outcome(F, d, 0, 1, 90.0, 0.10, 0.0)
check("stop wider than 2.5 ATR -> rejected", r is None)
print(ok, "checks passed")
