"""8 am view checks (offline, fake prices). Run: python tests/test_premarket.py"""
import datetime as dt
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from alerts import premarket as pm  # noqa: E402

ok = 0


def check(c, msg):
    global ok
    assert c, msg
    ok += 1; print("✅", msg)


d = dt.date(2026, 12, 16)
check(pm.mcx_close_time(d).strftime("%H:%M") == "23:55", "MCX close 23:55 IST in US winter")
check(pm.mcx_close_time(dt.date(2026, 7, 1)).strftime("%H:%M") == "23:30", "MCX close 23:30 IST in US summer")

idx = pd.date_range("2026-12-16 23:00", "2026-12-17 08:00", freq="5min", tz=pm.IST)


def fake(tk):
    base = {"INR=X": 90.0, "GC=F": 4000.0}.get(tk)
    if base is None:
        return None
    s = pd.Series(base, index=idx)
    s[s.index > pm.mcx_close_time(d)] = base * (1.01 if tk == "GC=F" else 1.0)
    return s


mv = pm.mcx_moves(["GOLD", "ZINC", "SILVER"], d, bars=fake)
check(abs(mv["GOLD"][0] - 0.01) < 1e-9 and mv["GOLD"][1] == "COMEX gold +1.0%", "gold +1% since MCX close")
check(mv["ZINC"][0] is None and mv["SILVER"][0] is None, "no $ price → no adjustment")


def jump(tk):
    s = fake("GC=F"); s.iloc[-1] = 8000.0; return s


check(pm.mcx_moves(["GOLD"], d, bars=jump)["GOLD"][0] is None, "move above 8% ignored (bad tick / roll)")
im = pm.index_moves(["NIFTY", "BANKNIFTY"], 26000.0, gift=lambda: (26130.0, "17-Dec 08:00"))
check(abs(im["NIFTY"][0] - 0.005) < 1e-9 and im["NIFTY"][1] == "GIFT Nifty +130", "GIFT Nifty +130 vs close")
check(pm.index_moves(["NIFTY"], 26000.0, gift=lambda: None)["NIFTY"][0] is None, "GIFT missing → last close")
check(pm.gift_nifty(get=lambda: {"giftnifty": {"LASTPRICE": "26,130.5", "TIMESTMP": "x"}})[0] == 26130.5, "GIFT feed parsed")

# card: levels re-centred on the expected open and the 8 am line shown
from alerts import levels as lv  # noqa: E402
L = {"sym": "NIFTY", "expiry": pd.Timestamp("2026-12-29"), "asof": d, "for": dt.date(2026, 12, 17), "close": 26000.0, "atr": 200.0,
     "day": lv.piv(26100, 25900, 26000), "yday": {"date": d, "H": 26100.0, "L": 25900.0, "kind": ""},
     "adj": 26150.0, "adj_note": "GIFT Nifty +150"}
c = lv.card(L)
check("Close 26,000 → Expected open ~26,150 (GIFT Nifty +150)" in c and "not spot" not in c and "H 26,100" not in c, "one plain open line, no spot / yday H-L")
up, dn = lv.day_levels({**L, "close": 26150.0})
check(all(abs(z["top"] - 26150) <= 3 * 200 for z in up + dn), "levels stay near the open")
check("~open 26,150" in c and "Opening above yesterday's high 26,100" in c, "levels centred on expected open")
src = open(pm.__file__).read().lower()
check(not any(w in src for w in ("placeorder", "place_order", "smartapi", "kite")), "info only – no broker / order code")
print(ok, "premarket checks passed")
