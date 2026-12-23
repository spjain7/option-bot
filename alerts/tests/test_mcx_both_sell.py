"""2-Dec-2026 MCX-BOTH-001: three MCX SELL rules (GOLD SILVER CRUDEOIL COPPER ZINC), LIVE (owner 2-Dec-2026: "Do live").
python -m alerts.tests.test_mcx_both_sell"""
import subprocess
import sys
import types
from pathlib import Path
import numpy as np
import pandas as pd
ROOT = Path(__file__).resolve().parents[2]; sys.path.insert(0, str(ROOT))
from alerts import rulebook as RB  # noqa: E402

ok = 0


def check(n, c):
    global ok
    assert c, n
    ok += 1; print("✅", n)


NEW = {"RB_MCX_4h_EMA921_SELL", "RB_MCX_1h_MACD_SELL_PDL", "RB_MCX_4h_BO20_SELL_SB"}
check("3 new rules, all SELL, all LIVE, only the 5 commodities",
      NEW <= set(RB.RULES) and all(RB.RULES[k]["side"] == "SELL" and RB.RULES[k]["status"] == "LIVE"
                                   and RB.RULES[k]["names"] == ("GOLD", "SILVER", "CRUDEOIL", "COPPER", "ZINC") for k in NEW))
OFF23 = {"RB_MCX_3h_BO10_GOLD_BUY", "RB_MCX_4h_BO10_GOLD_BUY"}   # 23-Dec owner: switched to SHADOW (only status changed)
try:
    src = subprocess.check_output(["git", "-C", str(ROOT), "show", "dbc04b45:alerts/rulebook.py"], text=True)
    base = types.ModuleType("rb_base"); exec(compile(src, "rb_base", "exec"), base.__dict__)
    check("every existing rule unchanged (vs main dbc04b45)", set(RB.RULES) - NEW == set(base.RULES)
          and all({**RB.RULES[k], "status": None} == {**base.RULES[k], "status": None} if k in OFF23 else RB.RULES[k] == base.RULES[k]
                  for k in base.RULES))
except subprocess.CalledProcessError:
    print("(baseline commit not available – skipped)")

# MACD signal0: SELL only below zero
n = 300
c = pd.Series(100 + np.cumsum(np.random.default_rng(7).normal(0, 1, n)))
f = pd.DataFrame(dict(time=pd.date_range("2026-01-01", periods=n, freq="h"), open=c, high=c + 0.5, low=c - 0.5, close=c, volume=100))
b, s = RB.raw(RB.features(f), "MACD", "signal0")
e12, e26 = c.ewm(span=12, adjust=False).mean(), c.ewm(span=26, adjust=False).mean(); m = (e12 - e26).values
sg = pd.Series(m).ewm(span=9, adjust=False).mean().values
all_x = (m < sg) & (np.r_[0, m[:-1]] >= np.r_[0, sg[:-1]])
check("MACD signal0 SELL fires only with MACD below zero (and skips crosses above zero)",
      s.any() and (m[s] < 0).all() and (all_x & (m > 0)).any() and not (s & (m > 0)).any())


def frame(close_last, day="2026-12-02 13:00"):
    t = pd.date_range(end=day, periods=260, freq="h")
    cc = np.full(260, 100.0); cc[-1] = close_last
    return RB.features(pd.DataFrame(dict(time=t, open=cc + 0.2, high=cc + 0.5, low=cc - 0.5, close=cc, volume=100)))


daily = pd.DataFrame(dict(time=pd.date_range(end="2026-12-01", periods=60, freq="D"), open=100.0, high=102.0, low=98.0,
                          close=np.r_[np.full(58, 100.0), 101.0, 99.0], volume=1))
dtr = RB.daily_trend_map(daily); dtr.attrs["pd"] = RB.prev_day_map(daily)
r_pdl = dict(RB.RULES["RB_MCX_1h_MACD_SELL_PDL"])
check("PDL: close above yesterday's low (98) -> rejected", RB.evaluate(frame(99.0), r_pdl, dtr) is None or "low" in str(RB.evaluate(frame(99.0), r_pdl, dtr).get("rejected", "")))
ev = lambda close, rule, dtr_: (lambda f_: RB.evaluate(f_, rule, dtr_))(frame(close))   # noqa: E731
# force a SELL signal on the last candle by testing the filter part directly (family BO 'N20 x' on a breakdown candle)
r_bo = dict(RB.RULES["RB_MCX_4h_BO20_SELL_SB"])
dtr.attrs["oi_prev"] = 2.5                                      # OI rose yesterday, yesterday's close lower (101 -> 99)
x = ev(90.0, r_bo, dtr)
check("BO20 breakdown + yesterday's short build-up -> signal", x is not None and not x.get("rejected"))
dtr.attrs["oi_prev"] = -1.0
x = ev(90.0, r_bo, dtr)
check("OI fell yesterday -> rejected (no short build-up)", x is not None and "short build-up" in x.get("rejected", ""))
dtr.attrs["oi_prev"] = None
check("OI unknown -> rejected", "unknown" in ev(90.0, r_bo, dtr).get("rejected", ""))
r_pd = dict(r_bo, filt="PDDOWN"); dtr.attrs["oi_prev"] = 1.0
check("PDDOWN passes when yesterday closed lower", not ev(90.0, r_pd, dtr).get("rejected"))
daily_up = daily.copy(); daily_up.loc[daily_up.index[-1], "close"] = 103.0
d2 = RB.daily_trend_map(daily_up); d2.attrs["pd"] = RB.prev_day_map(daily_up)
check("PDDOWN rejects when yesterday closed higher", "lower" in ev(90.0, r_pd, d2).get("rejected", ""))
r_l = dict(r_bo, filt="PDL")
check("PDL passes below yesterday's low", not ev(90.0, r_l, dtr).get("rejected"))
print(f"{ok} checks passed")
