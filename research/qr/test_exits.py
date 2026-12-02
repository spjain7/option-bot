"""Hand-made candles -> known exit results (stop-first, gap fills, targets, session end, roll, trail, partial, costs)."""
import sys
from pathlib import Path
import numpy as np
import pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from research.qr import exits as X  # noqa: E402
import research.qr.data as D  # noqa: E402
D.STAT = 0.0; D.TICK["TEST"] = 0.0
ok = 0


def check(n, c):
    global ok
    assert c, n
    ok += 1; print("✅", n)


def mk(rows, day=None, brk=None):
    f = pd.DataFrame(rows, columns=["open", "high", "low", "close"])
    f["atr"] = 10.0
    f["day"] = day if day is not None else np.zeros(len(f), int)
    f["brk"] = brk if brk is not None else np.zeros(len(f), bool)
    return f


names = X.scheme_names(); ix = {n: k for k, n in enumerate(names)}
# BUY, signal bar 0, entry at bar1 open 100, ATR1 stop 90, targets 105 (0.5R) / 110 (1R) / 120 (2R)
f = mk([[100, 101, 99, 100], [100, 106, 99, 105], [105, 111, 104, 110], [110, 121, 109, 120], [120, 121, 119, 120]])
R, Xi = X.outcomes(f, "TEST", intraday=True, maxh=10, sides=(1,))[1]
check("0.5R target hit on the entry candle", np.isclose(R[ix["ATR1|0.5R"], 0], 0.5))
check("1R hit on the 2nd candle", np.isclose(R[ix["ATR1|1R"], 0], 1.0) and Xi[ix["ATR1|1R"], 0] == 2)
check("2R hit on the 3rd candle", np.isclose(R[ix["ATR1|2R"], 0], 2.0))
check("3R not reached -> closed at the session's last close (120 = 2R)", np.isclose(R[ix["ATR1|3R"], 0], 2.0))
check("PARTIAL: half at 1R, rest at 2R = 1.5R", np.isclose(R[ix["ATR1|PARTIAL"], 0], 1.5))
# stop and target inside the same candle -> stop
f = mk([[100, 101, 99, 100], [100, 112, 89, 100], [100, 101, 99, 100]])
R, _ = X.outcomes(f, "TEST", True, 10, (1,))[1]
check("stop and 1R target in the same candle -> -1R (stop first)", np.isclose(R[ix["ATR1|1R"], 0], -1.0))
# gap through the stop
f = mk([[100, 101, 99, 100], [100, 101, 95, 96], [80, 82, 79, 81]])
R, _ = X.outcomes(f, "TEST", True, 10, (1,))[1]
check("gap below the stop fills at the open (80 -> -2R)", np.isclose(R[ix["ATR1|1R"], 0], -2.0))
# session end: trade from bar 0 entered bar1 closes at day-0 last bar; bar on day 1 not used
f = mk([[100, 101, 99, 100], [100, 101, 99, 103], [103, 104, 102, 104], [200, 300, 100, 250]], day=np.array([0, 0, 0, 1]))
R, _ = X.outcomes(f, "TEST", True, 10, (1,))[1]
check("intraday: closed at the session's last close (104 -> 0.4R)", np.isclose(R[ix["ATR1|TIME"], 0], 0.4))
# roll: swing trade must exit before the first bar after expiry
f = mk([[100, 101, 99, 100], [100, 101, 99, 102], [102, 103, 101, 102], [150, 160, 140, 150]], brk=np.array([0, 0, 0, 1], bool))
R, _ = X.outcomes(f, "TEST", False, 10, (1,))[1]
check("swing: never held across a contract roll (closed at 102 -> 0.2R)", np.isclose(R[ix["ATR1|TIME"], 0], 0.2))
# SELL mirror
f = mk([[100, 101, 99, 100], [100, 101, 94, 95], [95, 96, 89, 90], [90, 91, 89, 90]])
R, _ = X.outcomes(f, "TEST", True, 10, (-1,))[-1]
check("SELL: 1R at 90", np.isclose(R[ix["ATR1|1R"], 0], 1.0))
# costs
D.STAT = 0.001
f = mk([[100, 101, 99, 100], [100, 111, 99, 110], [110, 111, 109, 110]])
R, _ = X.outcomes(f, "TEST", True, 10, (1,))[1]
check("cost 0.1 % of 100 on a 10-point risk = 0.01R", np.isclose(R[ix["ATR1|1R"], 0], 0.99))
# overlap: evaluate() takes one trade at a time
D.STAT = 0.0
f = mk([[100, 101, 99, 100]] + [[100, 101, 99.5, 100]] * 6)
R, Xi = X.outcomes(f, "TEST", True, 10, (1,))[1]
st = X.evaluate(np.ones(7, bool), R[ix["ATR1|TIME"]], Xi[ix["ATR1|TIME"]], np.zeros(7, np.int64), 1)
check("no overlapping trades (all signal bars inside one open trade -> 1 trade)", st[0, 0] == 1)
# QR-002 audit regression: TIME must still see its stop after price has run past every fixed target (3R)
f = mk([[100, 101, 99, 100], [100, 131, 99, 130], [130, 131, 85, 86], [86, 90, 80, 88]])
R, Xi = X.outcomes(f, "TEST", intraday=False, maxh=5, sides=(1,))[1]
check("TIME exit stops at -1R even after a +3R run (audit fix)", abs(R[ix["ATR1|TIME"], 0] + 1.0) < 1e-9 and Xi[ix["ATR1|TIME"], 0] == 2)
print(f"{ok} checks passed")
