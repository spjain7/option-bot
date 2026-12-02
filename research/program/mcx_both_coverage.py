"""MCX-BOTH-002 (02-Dec-2026): 'do we miss moves?' – big moves = zigzag legs on daily closes reversing by >= 2 daily ATR
(Jul-2022..Oct-2026, GOLD SILVER CRUDEOIL COPPER ZINC). A leg is CAUGHT when a rule-set fired on the leg's side after the
leg started and >= 1 day before it ended. Compares the current live MCX set (BUY-only, daily-uptrend filter; approximated by
its rule families) with the proposed both-sides set. Trades from mcx_both.py.  python research/program/mcx_both_coverage.py"""
import sys
from pathlib import Path
import numpy as np
import pandas as pd
ROOT = Path(__file__).resolve().parents[2]; sys.path.insert(0, str(ROOT))
from research.program import mcx_both as MB  # noqa: E402

T = pd.read_parquet(ROOT / "research/program/results/mcx_both_trades.parquet")
T["oiok"] = ((T.side > 0) & T.oilab.isin(["LB", "SC"])) | ((T.side < 0) & T.oilab.isin(["SB", "LU"]))
T["oisb"] = (T.side < 0) & (T.oilab == "SB")
q = lambda tf, rule, side, flt, tgt: (T.tf == tf) & (T.rule == rule) & (T.side == side) & (T.flt == flt) & (T.tgt == tgt)  # noqa: E731
SETS = {
    "CURRENT (live-like, BUY only)": [q("2h", "EMAX", 1, "ALIGN", "2R"), q("4h", "MACD0", 1, "ALIGN", "2R"), q("2h", "MOMO", 1, "ALIGN", "2R"),
                                      q("1h", "MACD0", 1, "any", "2R")],
    "PROPOSED BUY": [q("1h", "BO", 1, "ALIGN", "3R"), q("2h", "EMAX", 1, "ALIGN", "3R"), q("1d", "MACD0", 1, "any", "2R")],
    "PROPOSED SELL": [q("4h", "EMAX", -1, "ALIGN", "2R") & T.oiok, q("1h", "MACD0", -1, "any", "2R") & T.beyond_pd,
                      q("4h", "BO", -1, "any", "2R") & T.oisb],
}
SETS["PROPOSED BOTH"] = SETS["PROPOSED BUY"] + SETS["PROPOSED SELL"]
SETS["CURRENT + PROPOSED SELL"] = SETS["CURRENT (live-like, BUY only)"] + SETS["PROPOSED SELL"]


def legs(sym):
    D = MB.resample(MB.load(sym), 24)
    c = D.close.values; h, l = D.high.values, D.low.values
    tr = np.maximum(h - l, np.abs(np.r_[h[0], h[1:]] - np.r_[c[0], c[:-1]]))
    atr = pd.Series(tr).ewm(alpha=1 / 14, adjust=False).mean().values
    out = []; piv = 0; dirn = 0; ext = c[0]
    for i in range(1, len(c)):
        if dirn >= 0 and c[i] > ext:
            ext, piv_hi = c[i], i
        if dirn <= 0 and c[i] < ext:
            ext, piv_lo = c[i], i
        if dirn >= 0 and c[i] < ext - 2 * atr[i] and dirn == 1:
            out.append((1, piv, piv_hi)); piv, dirn, ext = piv_hi, -1, c[i]; piv_lo = i
        elif dirn <= 0 and c[i] > ext + 2 * atr[i] and dirn == -1:
            out.append((-1, piv, piv_lo)); piv, dirn, ext = piv_lo, 1, c[i]; piv_hi = i
        elif dirn == 0:
            if c[i] > c[0] + 2 * atr[i]: dirn, piv_hi, ext = 1, i, c[i]
            elif c[i] < c[0] - 2 * atr[i]: dirn, piv_lo, ext = -1, i, c[i]
    return [(s, D.day.iat[a], D.day.iat[b], (c[b] / c[a] - 1) * 100) for s, a, b in out if b > a]


rows = []
for sym in MB.F:
    for s, t0, t1, mv in legs(sym):
        r = dict(sym=sym, side=s, start=t0, end=t1, move=round(mv, 1))
        for nm, ms in SETS.items():
            m = np.zeros(len(T), bool)
            for x in ms:
                m |= x.values
            hit = T[m & (T.sym == sym) & (T.side == s) & (T.t >= t0) & (T.t < t1 - pd.Timedelta(days=1))]
            r[nm] = len(hit) > 0
        rows.append(r)
L = pd.DataFrame(rows)
pd.set_option("display.width", 250)
print(f"{len(L)} big moves ({(L.side > 0).sum()} up, {(L.side < 0).sum()} down), median move {L.move.abs().median():.1f} %")
print((L.groupby(["side"])[list(SETS)].mean() * 100).round(0).to_string())
print((L.groupby(["sym"])[list(SETS)].mean() * 100).round(0).to_string())
for nm, ms in SETS.items():
    m = np.zeros(len(T), bool)
    for x in ms:
        m |= x.values
    g = T[m]
    print(f"{nm:32s} trades {len(g):5d} (≈{len(g) / 51:.0f}/month)  won {100 * (g.R > 0).mean():.0f} %  avg {g.R.mean():+.3f}R  "
          + "  ".join(f"{p} {g[g.per == p].R.mean():+.2f}" for p in ("P1", "P2", "P3")))
L.to_csv(ROOT / "research/program/results/mcx_both_coverage.csv", index=False)
