"""cashstock/morning.py: one ACTIVE message per pending cash call after 09:16 with levels from the live open; dedup; retries."""
import json, sys, tempfile
from pathlib import Path
import pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cashstock import morning as M

st = {"breakout": {"pending": [dict(symbol="AETHER", close=1917.6, atr=75.5, day="2026-12-02", setup="HI52VOL"),
                               dict(symbol="MARINE", close=452.6, atr=23.67, day="2026-12-02", setup="MOMBURST"),
                               dict(symbol="NEWONE", close=100.0, atr=5.0, day="2026-12-03", setup="HI52VOL")]}}
f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False); f.write(json.dumps(st)); f.close()
master = pd.DataFrame(dict(exch_seg=["NSE", "NSE", "NSE"], symbol=["AETHER-EQ", "MARINE-EQ", "NEWONE-EQ"], token=["1", "2", "3"]))


class Api:
    def __init__(self, q): self.q, self.n = q, 0
    def quotes(self, x): self.n += 1; return self.q


state = {}
assert M.run(state, Api({}), master, pd.Timestamp("2026-12-03 09:10"), f.name) == []          # before 09:16
api = Api({"1": dict(open=1925.0, ltp=1931.0), "2": dict(open=0, ltp=0)})
m = M.run(state, api, master, pd.Timestamp("2026-12-03 09:17"), f.name)
assert len(m) == 1 and "ACTIVE – AETHER" in m[0] and "1,925.00" in m[0] and "1,698.50" in m[0], m   # SL = open - 3 ATR
assert "NEWONE" not in "".join(m)                                                               # signalled today -> tomorrow
api.q["2"] = dict(open=455.0, ltp=456.0)
m2 = M.run(state, api, master, pd.Timestamp("2026-12-03 09:32"), f.name)                         # retry gets MARINE only
assert len(m2) == 1 and "MARINE" in m2[0]
assert M.run(state, api, master, pd.Timestamp("2026-12-03 09:47"), f.name) == []                 # done for the day
print("cash-morning checks passed"); print(m[0])
