"""23-Dec: open calls on an expired futures contract take their report price from the current contract.
Run: python alerts/tests/test_roll_marks.py"""
import sys
from pathlib import Path
import pandas as pd
ROOT = Path(__file__).resolve().parents[2]; sys.path.insert(0, str(ROOT))
from alerts import report as RP  # noqa: E402

ok = 0


def check(c, n):
    global ok
    assert c, n
    ok += 1; print("✅", n)


st = {"ledger": [dict(key="NIFTY|1w|x", name="NIFTY", seg="NSE", cat="FUTURES", status="OPEN", mark_key="61471", symbol="NIFTY23NOV26FUT",
                      entry=24958.0, sl=23539.1),
                 dict(key="HAL|1d|x", name="HAL", seg="NSE", cat="FUTURES", status="OPEN", mark_key="58975", symbol="HAL29DEC26FUT"),
                 dict(key="NIFTY|old", name="NIFTY", seg="NSE", cat="FUTURES", status="CLOSED", mark_key="1", symbol="NIFTY27OCT26FUT")]}
now = pd.Timestamp("2026-12-23 11:15")
c = dict(token="99999", symbol="NIFTY29DEC26FUT", expiry="2026-12-29")
check(RP.roll_marks(st, "NIFTY", "NFO", c, now) == 1, "expired Nov contract -> rolled once")
L = st["ledger"][0]
check(L["mark_key"] == "99999" and L["symbol"] == "NIFTY29DEC26FUT" and L["entry"] == 24958.0 and L["sl"] == 23539.1
      and L["rolled_from"] == ["NIFTY23NOV26FUT:61471"], "price source moved; entry / SL unchanged; old contract kept")
check(RP.roll_marks(st, "NIFTY", "NFO", c, now) == 0, "idempotent")
check(RP.roll_marks(st, "HAL", "NFO", dict(token="2", symbol="HAL27JAN27FUT", expiry="2027-01-27"), now) == 0
      and st["ledger"][1]["mark_key"] == "58975", "contract still trading -> not moved")
check(st["ledger"][2]["mark_key"] == "1", "closed calls untouched")
check(RP.roll_marks(st, "NIFTY", "MCX", c, now) == 0, "other segment untouched")
print(ok, "roll checks passed")
