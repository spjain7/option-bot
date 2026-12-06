"""6-Dec-2026: one odd bar must not switch the WebSocket bars off for the day; real differences still fail."""
import sys
from pathlib import Path
import pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import wsbars as WB

t = pd.date_range("2026-12-04 09:00", periods=8, freq="15min")
rest = pd.DataFrame(dict(time=t, open=100.0, high=101.0, low=99.0, close=100.5, volume=1000.0))
ws = rest.copy()
ok, note = WB.verify_ok(rest, ws); assert ok, note
ws1 = rest.copy(); ws1.loc[2, "high"] = 105.0                  # one glitch bar (3.96 %)
ok, note = WB.verify_ok(rest, ws1); assert ok and "odd bars 1/8" in note, note
ws3 = rest.copy(); ws3.loc[[1, 3, 5], "close"] = 101.5         # 3 of 8 bars off -> fail
ok, note = WB.verify_ok(rest, ws3); assert not ok, note
ws2 = rest.iloc[:3].copy(); ws2.loc[1, "close"] = 101.5        # fewer than 4 bars: any difference fails
ok, note = WB.verify_ok(rest.iloc[:3], ws2); assert not ok, note
wsv = rest.assign(volume=500.0)                                 # volume units still checked
ok, note = WB.verify_ok(rest, wsv); assert not ok, note
print("ws verify glitch checks passed")

# REST refused -> WebSocket bars are used (verify skipped) instead of returning nothing
import tempfile
import angel as AN
a = AN.Angel.__new__(AN.Angel)
a._setup(cache_dir=tempfile.mkdtemp(), ws_dir=tempfile.mkdtemp(), ws=True)
calls = []
a._candles = lambda *x: None
def fake_ws(exch, token, interval, frm, to, kind, verify=True):
    calls.append(verify)
    return None if verify else rest.copy()
a._ws_series = fake_ws
a._checked = lambda df, *x: df
out = a.candles("MCX", "1", "FIFTEEN_MINUTE", t[0], t[-1])
assert out is not None and len(out) == 8 and calls == [True, False] and a.stats["ws_rescue"] == 1, (calls, a.stats)
print("ws rescue check passed")

# spike clip
import wsbars as _WB
_d = pd.DataFrame(dict(time=pd.date_range("2026-12-04 10:00", periods=4, freq="min"), open=[100, 100, 100.2, 100.1],
                       high=[100.3, 104.0, 100.4, 100.3], low=[99.8, 99.9, 96.0, 99.9], close=[100, 100.2, 100.1, 100.2], volume=1))
_c = _WB.clip_spikes(_d)
assert _c.high[1] == 100.2 and _c.low[2] == 100.1 and _c.high[0] == 100.3 and (_c.close == _d.close).all()
print("✅ spike wicks clipped, normal bars and closes untouched")
