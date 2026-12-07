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
msgs = LV.messages(df, ["X", "MISSING"], "TEST")
check(len(msgs) == 1 and "for Mon 07-Dec" in msgs[0] and "not a buy/sell call" in msgs[0] and "Prev Day High" in msgs[0], "one card per instrument; missing symbol skipped")
check(LV.messages(df, ["MISSING"], "TEST") == [], "no data -> no message")
src = (Path(__file__).resolve().parents[1] / "alerts/levels.py").read_text()
check(len(LV.messages(pd.concat([df, df.assign(symbol="Y")]), ["X", "Y"])) == 2, "separate message for every instrument")
check("place_order" not in src and "import angel" not in src, "info only – no broker / order code")
print(f"{ok} levels checks passed")
