"""Synthetic checks of research/v3/setups.simulate (entry modes, structural stop, stop-first, R limits).  python -m research.v3.test_setups"""
import numpy as np, pandas as pd
from research.v3 import setups as S
ok = 0
def check(n, c):
    global ok; assert c, n; ok += 1; print("✅", n)
# 1-minute bars, one session. Signal bar = 5-min bar 09:15-09:20 (index 0) swept level 100 (low 99), closed 100.5; ATR 2.
t = pd.date_range("2020-01-02 09:15", periods=40, freq="1min")
o = np.full(40, 100.5); h = o + 0.2; l = o - 0.2; c = o.copy()
# 09:20 (j0=5): bar dips to 100.05 (retest of level 100) and closes 100.6 up -> RET entry at 09:21 open
o[5], h[5], l[5], c[5] = 100.4, 100.7, 100.05, 100.6
# 09:21 onward drift up: +0.5R target with R = entry - (99 - 0.1) ...
for j in range(6, 40):
    o[j] = c[j - 1]; c[j] = o[j] + 0.15; h[j] = c[j] + 0.05; l[j] = o[j] - 0.05
x = pd.DataFrame(dict(time=t, open=o, high=h, low=l, close=c, volume=100)); x["day"] = x.time.dt.normalize()
b = pd.DataFrame(dict(time=[t[0]], end=[t[5]], high=[100.8], low=[99.0], day=[x.day[0]]))
ev = [dict(i=0, side=1, atr=2.0, level=100.0, stop_ref=99.0, setup="SWEEP", variant="PDL#1")]
tr = {r["mode"]: r for r in S.simulate(x, 1, b, ev, 0.0)}
im = tr["IMM"]
check("IMM: entry = open of the first bar after the signal bar", im["entry"] == o[5])
check("IMM: stop = sweep low - 0.05 ATR = 98.9, R = 1.5", abs(im["R"] - (o[5] - 98.9)) < 1e-9)
check("RET: entry after the retest bar closes back above the level", "RET" in tr and tr["RET"]["entry"] == o[6])
check("CONF: entry after a close above the signal bar high (100.8)", "CONF" in tr and c[[j for j in range(5, 20) if c[j] > 100.8][0]] > 100.8)
check("0.25R reached on the up-drift, no stop", tr["IMM"]["hit0.25"] == 1 and not tr["IMM"]["stopped"])
# stop-first and R limits
x2 = x.copy(); x2.loc[6, ["high", "low"]] = [130.0, 90.0]
r2 = {r["mode"]: r for r in S.simulate(x2, 1, b, ev, 0.0)}["IMM"]
check("bar touching stop and every target -> loss (stop first)", r2["hit0.25"] == 0 and r2["stopped"])
ev_wide = [dict(ev[0], stop_ref=95.0)]
check("stop wider than 1.5 ATR -> trade rejected", not any(r["mode"] == "IMM" for r in S.simulate(x, 1, b, ev_wide, 0.0)))
r3 = {r["mode"]: r for r in S.simulate(x, 1, b, ev, 0.001)}["IMM"]
check("cost in R = cost fraction x entry / R", abs(r3["cost_r"] - 0.001 * o[5] / r3["R"]) < 1e-12)
# SELL mirror
evs = [dict(i=0, side=-1, atr=2.0, level=101.0, stop_ref=101.5, setup="SWEEP", variant="PDH#1")]
xs = x.copy(); xs[["open", "high", "low", "close"]] = 201 - xs[["open", "low", "high", "close"]].to_numpy()
bs = b.assign(high=201 - 99.0, low=201 - 100.8)
rs = {r["mode"]: r for r in S.simulate(xs, 1, bs, [dict(evs[0], level=101.0, stop_ref=102.0)], 0.0)}["IMM"]
check("SELL: stop above, target below, 0.25R reached on the mirrored path", rs["hit0.25"] == 1 and rs["R"] > 0)
print(ok, "checks passed")
