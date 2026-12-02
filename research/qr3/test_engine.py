"""hand-made candles -> known outcomes for the QR-003 daily engine.   python research/qr3/test_engine.py"""
import sys
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from research.qr3 import engine as E  # noqa: E402
ok = 0


def chk(n, c):
    global ok
    assert c, n
    ok += 1; print("✅", n)


def run(rows, side, e, k, rr, H, brk=None):
    a = np.array(rows, float); o, h, l, c = a.T
    atr = np.full(len(c), 10.0); nb = E.next_break(np.zeros(len(c), bool) if brk is None else np.array(brk))
    cfg = np.array([[e, k, rr, H]], float)
    R, X = E.outcomes(o, h, l, c, atr, nb, 0.0, float(side), cfg)
    return R[0, 0], X[0, 0]


base = [[100, 101, 99, 100], [100, 105, 98, 104], [104, 111, 103, 110], [110, 112, 108, 111], [111, 112, 109, 110]]
chk("NEXT: entry 100, 1R target 110 hit day 2", run(base, 1, 0, 1, 1, 5) == (1.0, 2))
chk("NEXT: H=1 exits at day-1 close 104 -> 0.4R", abs(run(base, 1, 0, 1, 1, 1)[0] - 0.4) < 1e-9)
b2 = [r[:] for r in base]; b2[1] = [100, 111, 89, 104]
chk("stop first when both inside one candle", run(b2, 1, 0, 1, 1, 5)[0] == -1.0)
chk("LIMIT25: limit 97.5 not reached (low 98) on day 1, reached later? no -> no trade",
    np.isnan(run([[100, 101, 99, 100], [100, 105, 98, 104], [104, 111, 103, 110]], 1, 1, 1, 1, 5)[0]))
b3 = [[100, 101, 99, 100], [99, 100, 96, 99], [99, 108, 98, 107], [107, 109, 106, 108]]
r, x = run(b3, 1, 1, 1, 1, 5)
chk("LIMIT25: filled at 97.5 on day 1, target 107.5 hit day 2", abs(r - 1.0) < 1e-9 and x == 2)
chk("CONFIRM: next close 104 > 100 -> enter 104, target 114 not hit, exit day-4 close 110 (H=3)", abs(run(base, 1, 3, 1, 1, 3)[0] - 0.6) < 1e-9)
chk("SELL mirror: short at 100, target 90", run([[100, 101, 99, 100], [100, 101, 95, 96], [96, 97, 89, 90]], -1, 0, 1, 1, 5) == (1.0, 2))
chk("roll: exit at the close before the break", abs(run(base, 1, 0, 2, 2, 10, brk=[0, 0, 0, 1, 0])[0] - 0.5) < 1e-9)
print(ok, "checks passed")
