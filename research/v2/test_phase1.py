"""V2 Phase 1 tests. python -m research.v2.test_phase1"""
import numpy as np
import pandas as pd
from research.v2 import ref_sim as RS
from research.search import hit80_search as HS

ok = 0


def check(name, cond):
    global ok
    assert cond, name
    ok += 1; print("✅", name)


# ---- 1. hand-computed synthetic cases (R = 10, cost 0.1, k = 1 -> target entry +/- 11) ----
def bars(rows):
    a = np.array(rows, float); return a[:, 0], a[:, 1], a[:, 2], a[:, 3]


o, h, l, c = bars([[100, 100, 100, 100], [100, 105, 98, 104], [104, 112, 103, 110], [110, 111, 100, 101]])
w, x, r = RS.trade(o, h, l, c, 0, 1, 10, 1.0, 0.1, 10)
check("BUY: target 111 hit on bar 2 -> win, +1.0R net", w and x == 2 and abs(r - 1.0) < 1e-9)
o, h, l, c = bars([[100, 100, 100, 100], [100, 101, 95, 96], [96, 97, 89, 90]])
w, x, r = RS.trade(o, h, l, c, 0, -1, 10, 1.0, 0.1, 10)
check("SELL: target 89 hit on bar 2 -> win, +1.0R net", w and x == 2 and abs(r - 1.0) < 1e-9)
o, h, l, c = bars([[100, 100, 100, 100], [100, 112, 89, 100]])
w, x, r = RS.trade(o, h, l, c, 0, 1, 10, 1.0, 0.1, 10)
check("BUY: stop and target on one bar -> stop first, -1.1R", (not w) and abs(r + 1.1) < 1e-9)
o, h, l, c = bars([[100, 100, 100, 100], [100, 101, 99, 100], [85, 86, 84, 85]])
w, x, r = RS.trade(o, h, l, c, 0, 1, 10, 1.0, 0.1, 10)
check("BUY: gap through stop fills at the open (-1.6R)", (not w) and abs(r + 1.6) < 1e-9)
o, h, l, c = bars([[100, 100, 100, 100], [100, 101, 99, 100], [100, 101, 99, 103]])
w, x, r = RS.trade(o, h, l, c, 0, 1, 10, 1.0, 0.1, 2)
check("BUY: timeout -> exit at close of bar i+H (+0.2R)", (not w) and x == 2 and abs(r - 0.2) < 1e-9)
sl = np.array([False, False, True, False])
o, h, l, c = bars([[100, 100, 100, 100], [100, 101, 99, 100], [100, 101, 99, 102], [102, 120, 101, 118]])
w, x, r = RS.trade(o, h, l, c, 0, 1, 10, 1.0, 0.1, 10, session_last=sl)
check("intraday: closes at the session's last bar, never carries overnight", (not w) and x == 2 and abs(r - 0.1) < 1e-9)

# ---- 2. the HIT80 overlap bug, shown on a hand case ----
# signals at 0 and 2. 0.5R target (105.6) hit on bar 1 -> 0.5R trade ends at 1, so signal 2 is taken.
# the 2R target (121) is only hit on bar 4 -> a real 2R trader is still in the first trade at bar 3 and must skip signal 2.
o, h, l, c = bars([[100, 100, 100, 100], [100, 106, 99, 105], [105, 108, 104, 107], [107, 110, 106, 109],
                   [109, 122, 108, 121], [121, 122, 120, 121], [121, 122, 120, 121]])
sig = np.array([1, 0, 1, 0, 0, 0, 0], bool)
ex05 = np.full(7, -1); ex20 = np.full(7, -1)
for i in (0, 2):
    ex05[i] = RS.trade(o, h, l, c, i, 1, 10, 0.5, 0.1, 4)[1]; ex20[i] = RS.trade(o, h, l, c, i, 1, 10, 2.0, 0.1, 4)[1]
check("old method (0.5R exits) takes both signals for the 2R test", list(RS.sequential(sig, ex05)) == [0, 2])
check("fixed method (2R's own exits) takes only the first", list(RS.sequential(sig, ex20)) == [0])

# ---- 3. HIT80 vectorised outcomes() == reference simulator on random data (BUY and SELL, every k, fixed stops) ----
rng = np.random.default_rng(3); n = 3000
c0 = 1000 * np.exp(np.cumsum(rng.normal(0, 0.006, n)))
op = np.r_[c0[0], c0[:-1]] * np.exp(rng.normal(0, 0.002, n))
hi = np.maximum(op, c0) * np.exp(np.abs(rng.normal(0, 0.004, n))); lo = np.minimum(op, c0) * np.exp(-np.abs(rng.normal(0, 0.004, n)))
sw = np.zeros(n, bool); sw[[700, 1900]] = True
df = pd.DataFrame(dict(open=op, high=hi, low=lo, close=c0, switch=sw))
atr = pd.Series(hi - lo).rolling(14).mean().bfill().to_numpy()
F = dict(a=atr)
bad = 0; tot = 0
for side in (1, -1):
    for stop in ("1.0", "2.0"):
        valid, res = HS.outcomes(df, F, side, stop, 30)
        R = float(stop) * atr
        for k in (0.5, 1.0, 2.0):
            for i in np.flatnonzero(valid)[::7]:
                w, x, r = RS.trade(op, hi, lo, c0, i, side, R[i], k, 0.1, 30, sw=sw)
                tot += 1
                if w != res[k]["win"][i] or x != res[k]["ex"][i] or abs(r - res[k]["r"][i]) > 1e-9:
                    bad += 1
check(f"HIT80 outcomes() matches the independent simulator on {tot} random trades (BUY+SELL)", bad == 0)
print(f"{ok} checks passed")
