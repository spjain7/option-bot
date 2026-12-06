"""QR-010b: the same staged search on 1-HOUR candles (owner 6-Dec-2026: "go for 1 hours"). Differences from 15m:
candles anchored at the session open (MCX 09:00, NSE 09:15), positions may be held overnight (max 16 candles ~ 2-3 sessions),
entries allowed on any candle. Same groups, periods, costs, entries, exits and random control.  python -m research.qr10.h1"""
import numpy as np, pandas as pd
from research.qr10 import m15 as M, stage2 as S2

M.RD = M.RD.parent / "qr10_1h"; M.RD.mkdir(parents=True, exist_ok=True)
MAXH = 16
_b15 = M.bars15
_feat = M.features


def bars1h(sym, recent=False):
    b = _b15(sym, recent)                                       # 15m candles anchored at the session open
    day = b.time.dt.normalize(); start = "09:00" if sym in M.MCX else "09:15"
    off = pd.Timedelta(hours=int(start[:2]), minutes=int(start[3:]))
    k = day + off + ((b.time - day - off) // pd.Timedelta("60min")) * pd.Timedelta("60min")
    h = b.groupby(k.rename("time")).agg(open=("open", "first"), high=("high", "max"), low=("low", "min"), close=("close", "last")).reset_index()
    h["day"] = h.time.dt.normalize()
    return h


def features(b):
    F = _feat(b); n = F["n"]
    F["dlast"] = np.minimum(np.arange(n) + MAXH, n - 1)       # overnight allowed: forced exit after 16 candles
    F["pos_end"] = np.full(n, 99); F["intraday"] = False
    return F


def fwd(F, s, cst):
    o, c, n = F["o"], F["c"], F["n"]
    out = np.full((len(M.H), n), np.nan, np.float32)
    for k, h in enumerate(M.H):
        i = np.arange(n - h - 1)                             # entry next open, exit at the close of candle i+h
        out[k, i] = s * (c[i + h] / o[i + 1] - 1) - cst
    return out


M.fwd = fwd
M.bars15 = bars1h
M.features = features
M.H = [1, 2, 4, 8, 16]
S2.EXITS = ["RSIREC", "MAREC", "ATR1/2", "ATR1/1", "ATR1.5/1.5", "ATR2/2", "T4", "T8", "T16"]
_sim = S2.simulate


def simulate(F, s, m, ex, p, cst):
    if ex in ("T8", "T16"):
        F2 = dict(F); F2["dlast"] = np.minimum(np.arange(F["n"]) + int(ex[1:]), F["n"] - 1)
        return _sim(F2, s, m, "EOD", p, cst)
    return _sim(F, s, m, ex, p, cst)


S2.simulate = simulate

if __name__ == "__main__":
    M.run(); M.rank(min_disc=150, min_val=60); S2.run()
