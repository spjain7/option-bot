"""7-Dec-2026: daily key-levels card (alerts/levels.py). Offline checks.  python tests/test_levels.py"""
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from alerts import levels as LV  # noqa: E402

ok = 0


def check(c, n):
    global ok
    assert c, n
    ok += 1; print("✅", n)


days = pd.bdate_range("2026-10-26", "2026-12-04")
rows = []
for i, d in enumerate(days):
    for exp, base, oi in (("2026-12-18", 100 + i, 50 if d < pd.Timestamp("2026-11-20") else 900), ("2026-11-19", 98 + i, 800)):
        if pd.Timestamp(exp) >= d:
            rows.append(dict(date=d, symbol="X", expiry=pd.Timestamp(exp), open=base, high=base + 2, low=base - 2, close=base + 1, oi=oi))
df = LV._clean(pd.DataFrame(rows))
L = LV.levels(df, "X")
check(L["expiry"] == pd.Timestamp("2026-12-18"), "uses the contract with the most OI on the last day")
d = df[(df.expiry == L["expiry"])].iloc[-1]
P = (d.high + d.low + d.close) / 3
check(abs(L["day"]["P"] - P) < 1e-9 and abs(L["day"]["R1"] - (2 * P - d.low)) < 1e-9 and abs(L["day"]["S2"] - (P - (d.high - d.low))) < 1e-9,
      "day pivot P / R1 / S2 = classic floor formula")
check(L["day"]["BC"] <= L["day"]["P"] <= L["day"]["TC"], "CPR around the pivot")
w = df[(df.expiry == L["expiry"]) & (df.date >= "2026-11-30") & (df.date <= "2026-12-04")]
check(L["for"] == pd.Timestamp("2026-12-07").date() and L["week"]["H"] == w.high.max() and L["week"]["L"] == w.low.min() and L["week"]["C"] == w.close.iloc[-1],
      "Friday data -> levels for Monday; week = the completed week 30-Nov..4-Dec")
check("wk_so_far" not in L, "no 'this week so far' before the new week starts")
m = df[(df.expiry == L["expiry"]) & (df.date.dt.month == 11)]
check(L["month"]["H"] == m.high.max() and L["month"]["L"] == m.low.min(), "month = completed November")
L2 = LV.levels(df[df.date <= "2026-12-02"], "X")
check(L2["wk_so_far"] == (float(df[(df.expiry == L2['expiry']) & (df.date >= '2026-11-30') & (df.date <= '2026-12-02')].high.max()),
                          float(df[(df.expiry == L2['expiry']) & (df.date >= '2026-11-30') & (df.date <= '2026-12-02')].low.min()))
      and L2["week"]["H"] == df[(df.expiry == L2['expiry']) & (df.date >= '2026-11-23') & (df.date <= '2026-11-27')].high.max(),
      "mid-week: last completed week + this week so far")
up, dn = LV.nearest(L)
check(all(v > L["close"] for v, _ in up) and all(v < L["close"] for v, _ in dn) and len(up) <= 2, "nearest resistance above / support below")
m0 = LV.card(L)
check(sum(l.startswith("🔴 ") for l in m0.splitlines()) <= 2 and sum(l.startswith("🟢 ") for l in m0.splitlines()) <= 2, "max 2 resistances + 2 supports")
msgs = LV.messages(df, ["X", "MISSING"], "TEST")
check(len(msgs) == 1 and "Mon 07-Dec" in msgs[0] and "not spot" not in msgs[0] and "Trend changer" in msgs[0] and "ivot" not in msgs[0] and "buy/sell call" not in msgs[0].lower(), "one card per instrument; missing symbol skipped")
check(LV.messages(df, ["MISSING"], "TEST") == [], "no data -> no message")
src = (Path(__file__).resolve().parents[1] / "alerts/levels.py").read_text()
check(len(LV.messages(pd.concat([df, df.assign(symbol="Y")]), ["X", "Y"])) == 2, "separate message for every instrument")
import numpy as np  # noqa: E402
c = pd.DataFrame({"high": [10, 11, 12, 11, 10, 9, 10, 11, 10, 9, 8, 9, 10, 11, 10, 9, 10, 11, 12, 13, 14, 13, 12.5, 13, 12.8],
                  "low":  [9, 10, 11, 10, 9, 8, 9, 10, 9, 8, 7, 8, 9, 10, 9, 8, 9, 10, 11, 12, 13, 12, 11.5, 12, 11.8]}, dtype=float)
c["close"] = (c.high + c.low) / 2
c.loc[24, "high"] = 14.5; c.loc[24, "close"] = 12.5                      # breaks the 20-session high 14, closes back below
S = LV.structure(c)
check(S.get("trap_up") == 14.5, "bull trap = failed break of the prior 20-session high")
R = c.high[-20:].max() - c.low[-20:].min()
check(np.isclose(S["golden_dn"][1], c.high[-20:].max() - 0.618 * R) and np.isclose(S["golden_up"][0], c.low[-20:].min() + 0.618 * R), "golden 61.8 % both ways")
check(all(v < c.close.iloc[-1] for v in S["liq_dn"]) and all(v > c.close.iloc[-1] for v in S["liq_up"]), "liquidity: untaken swings on the right side")
P = {"touch_up": [1.0, 0.5, 0.1], "touch_dn": [1.0, 0.6, 0.2], "grid_step": 0.5}
Lt = {"close": 100.0, "atr": 10.0}
check(LV.touch(P, Lt, 105) == 50 and LV.touch(P, Lt, 95) == 60 and LV.touch(P, Lt, 130) == 10, "chance to reach a level from the history curve")
LV._PROF = {"X": {"touch_up": [1.0] + [0.5] * 40, "touch_dn": [1.0] + [0.4] * 40, "grid_step": 0.05, "up_q": [0.4, 0.8], "dn_q": [0.4, 0.8],
                  "zones": ["09:15–10:15", "10:15–12:00"], "hi_zone": [0.6, 0.4], "lo_zone": [0.3, 0.7]}}
oc = LV.card(L)
check("Breaks" in oc and "Trend changer" in oc and "%" not in oc, "today's view: plain words, no percentages")
LV._PROF["_bias"] = {"MCX": {L["bias_key"]: [500, 0.55, 0.8, 0.2]}, "NSE": {L["bias_key"]: [500, 0.55, 0.8, 0.2]}}
ob = LV.card(L)
check("Upside day likely" in ob and "not spot" not in ob, "bias sentence; no 'not spot' wording")
import datetime as _dt  # noqa: E402
ev = LV.events({"for": _dt.date(2026, 12, 9), "sym": "CRUDEOIL", "expiry": pd.Timestamp("2026-12-18")})
check(any("crude stock" in e and "21:00" in e for e in ev) and any("Fed decision tonight 00:30" in e for e in ev), "events: EIA Wednesday 21:00 IST (winter), Fed day")
Li = dict(L); Li["yday"] = {"date": L["asof"], "H": 131.0, "L": 129.0, "kind": "inside"}
check("H 131.0" not in LV.card(Li) and "inside day" not in LV.card(Li), "no yesterday high / low line (owner 17-Dec)")
check("place_order" not in src and "import angel" not in src, "info only – no broker / order code")
print(f"{ok} levels checks passed")
