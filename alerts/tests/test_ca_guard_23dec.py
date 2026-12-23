"""23-Dec: BOSCH split/bonus false stop – registry entry, ledger correction, >40 % price-jump guard, switch-offs.
Run: python alerts/tests/test_ca_guard_23dec.py"""
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]; sys.path.insert(0, str(ROOT))
from alerts import dataquality as DQ, report as RP, strategies as ST, rulebook as RB  # noqa: E402

ok = 0


def check(c, n):
    global ok
    assert c, n
    ok += 1; print("✅", n)


e = DQ.REGISTRY["BOSCHLTD"][0]
check(e["adj_factor"] == 20.0 and abs(e["price_factor"] - 0.05) < 1e-12 and str(e["ex"].date()) == "2026-12-23",
      "BOSCH registry: 1:5 split x 3:1 bonus = 20, prices x0.05, ex 23-Dec")
st = {"ledger": [dict(key="BOSCHLTD|1dSTK|2026-11-30 09:15:00", status="CLOSED", entry=53005.0, sl=50365.0, exit=2860.0, note="stop",
                      side="BUY", name="BOSCHLTD")]}
RP.heal(st)
L = st["ledger"][0]
check(L["exit"] == 57200.0 and L["ca_fixed"] and "not a stop-loss" in L["note"], "BOSCH ledger exit shown in old units (57,200)")
RP.heal(st)
check(st["ledger"][0]["exit"] == 57200.0, "correction applied once")
check(not ST.is_live("FH_STK3H_SELL"), "stock 3h breakdown SELL switched off (shadow)")
check(RB.RULES["RB_MCX_3h_BO10_GOLD_BUY"]["status"] == "SHADOW" and RB.RULES["RB_MCX_4h_BO10_GOLD_BUY"]["status"] == "SHADOW",
      "GOLD 3h / 4h BO10 BUY switched off (shadow)")
src = open(ROOT / "alerts" / "stocks.py").read()
check("> 0.40" in src and "NOT closed on this" in src, "stock calls not closed on a >40 % price jump")
print(ok, "checks passed")
