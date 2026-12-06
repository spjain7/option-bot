"""6-Dec-2026: cash dip-buy B1/B2 live (cashstock/dip.py). Research parity (QR-009, research/qr9 on exp/stock-call-audit) was
checked on the research cash data: B1 763/763 and B2 678/678 trades identical, P&L differences 0. These are offline checks.
python tests/test_cash_dip.py"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cashstock import dip as DP  # noqa: E402

ok = 0


def check(c, n):
    global ok
    assert c, n
    ok += 1; print("✅", n)


def stock(n=300, drop_days=3, drop=0.05, after=None):
    """steady uptrend (+0.2 %/day) then `drop_days` closes of -drop each; optional path after the signal."""
    c = 100 * np.exp(np.arange(n) * 0.002)
    for k in range(drop_days):
        c[n - drop_days + k] = c[n - drop_days + k - 1] * (1 - drop)
    if after is not None:
        c = np.r_[c, c[-1] * np.cumprod(1 + np.asarray(after))]
    o = np.r_[c[0], c[:-1]]; h = np.maximum(o, c) * 1.004; l = np.minimum(o, c) * 0.996
    return o, h, l, c


def panel(series, n_rows):
    idx = pd.bdate_range("2024-01-01", periods=n_rows)
    W = {}
    for f, j in (("open", 0), ("high", 1), ("low", 2), ("close", 3)):
        W[f] = pd.DataFrame({k: pd.Series(v[j][:n_rows], index=idx[:len(v[j][:n_rows])]) for k, v in series.items()}).reindex(idx)
    W["volume"] = W["close"] * 0 + 1e6
    W["symbol"] = pd.Series({k: k for k in series})
    return W


o, h, l, c = stock()
X = DP.series(o, h, l, c); i = len(c) - 1
check(DP.signal(X, c, i, "B2") and not DP.signal(X, c, i, "B1"), "3 x -5 % in an uptrend -> B2 (10 % below SMA20, RSI7 < 30, above SMA200); not B1")
check(not DP.signal(X, c, i - 3, "B2"), "no signal before the dip")
o2, h2, l2, c2 = stock(drop_days=4, drop=0.04)
X2 = DP.series(o2, h2, l2, c2)
check(DP.signal(X2, c2, len(c2) - 1, "B1"), "4 down closes, 8 % below SMA15, RSI3 < 15 -> B1")
# exits
o3, h3, l3, c3 = stock(after=[0.03, 0.02, 0.0])
X3 = DP.series(o3, h3, l3, c3); j, px, why = DP.simulate(o3, h3, l3, c3, X3, 299, "B2")
check(why == "target" and abs(px - (o3[300] + X3["atr"][299])) < 1e-9, "B2: +1 ATR target from the actual open")
o4, h4, l4, c4 = stock(after=[-0.02, -0.08, -0.05])
X4 = DP.series(o4, h4, l4, c4); j, px, why = DP.simulate(o4, h4, l4, c4, X4, 299, "B2")
check(why == "stop-loss" and px <= o4[300] - 2 * X4["atr"][299] + 1e-9, "B2: stop 2 ATR below the open, gap fills at the open")
o5, h5, l5, c5 = stock(drop_days=4, drop=0.04, after=[0.01, 0.06, 0.0])
X5 = DP.series(o5, h5, l5, c5); j, px, why = DP.simulate(o5, h5, l5, c5, X5, 299, "B1")
check("RSI(3)" in why and px == c5[j], "B1: exit at the close of the first session with RSI(3) > 50")
o6, h6, l6, c6 = stock(after=[0.0])
check(DP.simulate(o6, h6, l6, c6, DP.series(o6, h6, l6, c6), 299, "B2") is None, "trade with no exit yet -> None (still running)")
# guard: a > 20 % one-day move in the last 25 sessions (corporate action / bad data) blocks the call
cg = c.copy(); cg[-10] = cg[-11] * 0.7
check(not DP.clean(cg, len(cg) - 1) and DP.clean(c, len(c) - 1), "corporate-action guard (> 20 % day in the last 25 sessions)")
# step: live call, limits, entry next day, paper rules never sent
uni = ["AAA", "BBB", "CCC", "DDD"]
S = {k: stock(drop=0.05 + 0.002 * n_) for n_, k in enumerate(uni)}
W = panel(S, 300)
st, msgs = {}, []
DP.step(st, W, msgs, universe=uni)
check(len(st["pending"]) == DP.MAX_NEW and len(msgs) == 2 * DP.MAX_NEW, f"at most {DP.MAX_NEW} new live calls per evening (2 messages each)")
check([p["symbol"] for p in st["pending"]] == ["DDD", "CCC"], "deepest dips first")
check(len(st["paper_open"]) == 2 and all("limit" in p["paper_reason"] for p in st["paper_open"]), "the rest is tracked on paper, never sent")
check(msgs[0].startswith("🟢 BUY DDD") and "SL" in msgs[0] and "T1" in msgs[0], "levels card first")
check("dip-buy B2" in msgs[1] and "79 % won" in msgs[1] and DP.WARN in msgs[1], "why message with the backtest record")
m2 = []; DP.step(st, W, m2, universe=uni)
check(not [x for x in m2 if x.startswith("🟢")], "same evening again -> no repeat")
S2 = {k: stock(drop=0.05 + 0.002 * n_, after=[0.0]) for n_, k in enumerate(uni)}
W2 = panel(S2, 301); m3 = []; DP.step(st, W2, m3, universe=uni)
check(len(st["open"]) == 2 and sum("ENTRY" in x for x in m3) == 2, "entry at the next session's open")
check(all(r["key"] not in [p["key"] for p in st["pending"]] for r in st["open"]), "one position per stock")
src = (Path(__file__).resolve().parents[1] / "cashstock/dip.py").read_text()
check("import angel" not in src and "place_order" not in src, "alerts only – no broker / order code")
print(f"{ok} cash dip checks passed")
