"""6-Dec-2026: V2 index SELL shadow (alerts/v2idx_shadow.py). Research parity (5,218 trades, 0 differences, NIFTY/BANKNIFTY
Jun-2021..Feb-2023) was checked against research/v2 on branch exp/intraday-v2; these are the offline checks.
python tests/test_v2idx_shadow.py"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from alerts import v2idx_shadow as S  # noqa: E402

ok = 0


def check(n, c):
    global ok
    assert c, n
    ok += 1; print("✅", n)


def d5(rows, day="2026-12-01"):
    t = pd.date_range(f"{day} 09:15", periods=len(rows), freq="5min")
    a = np.array(rows, float)
    return pd.DataFrame(dict(time=t, open=a[:, 0], high=a[:, 1], low=a[:, 2], close=a[:, 3], volume=100, day=pd.Timestamp(day)))


# SELL, R = 10, k = 1.5 -> stop 110, target 85 (entry 100 at bar 1)
b = d5([[100, 100, 100, 100], [100, 101, 99, 100], [100, 104, 90, 92], [92, 93, 84, 85], [85, 86, 84, 85]])
t = S.trade(b, 1, 10.0, -1, 1.5)
check("SELL target 85 hit on bar 3 -> +1.5R", t["outcome"] == "TARGET" and t["exit_i"] == 3 and t["gross"] == 1.5)
b = d5([[100, 100, 100, 100], [100, 111, 84, 100], [100, 101, 99, 100], [100, 101, 99, 100]])
check("stop and target in one bar -> stop first", S.trade(b, 1, 10.0, -1, 1.5)["outcome"] == "STOP")
b = d5([[100, 100, 100, 100], [100, 101, 99, 100], [100, 101, 99, 100], [100, 101, 95, 96]])
t = S.trade(b, 1, 10.0, -1, 1.5)
check("neither -> session close, +0.4R", t["outcome"] == "SESSION_CLOSE" and abs(t["gross"] - 0.4) < 1e-9)
check("no entry when fewer than 3 bars are left", S.trade(d5([[100, 100, 100, 100]] * 3), 1, 10.0, -1, 1.5) is None)
F = dict(x_pwl=np.array([-1.0, 0.5, 3.0, np.nan]), sweep_pdh=np.array([1.0, 1.0, 1.0, 1.0]))
m = S.rule_mask(F, [dict(f="x_pwl", lo=None, hi=2.0), dict(f="sweep_pdh", eq=1.0)])
check("quintile condition lo <= x < hi, flags ==, NaN never fires", list(m) == [True, True, False, False])
check("42 frozen rules, all SELL", len(S.CFG["rules"]) == 42 and {r["side"] for r in S.CFG["rules"]} == {"SELL"})
st = S.store({})
S._log(st, "t", "trade", dict(a=1)); S._log(st, "t", "trade", dict(a=2))
check("hash chain verifies", S.verify_log(st))
st["log"][0]["data"]["a"] = 9
check("tampering is detected", not S.verify_log(st))
# end to end on synthetic 1-minute futures bars: warm-up, partial day, no Telegram / no network
rng = np.random.default_rng(1); rows = []
days = pd.bdate_range("2026-10-01", "2026-11-30")
px = 25000.0
for d in days:
    for i in range(375):
        o = px; px *= np.exp(rng.normal(0, 0.0006)); rows.append(dict(time=d + pd.Timedelta(minutes=555 + i), open=o, high=max(o, px) * 1.0002,
                                                                       low=min(o, px) * 0.9998, close=px, volume=100))
x = pd.DataFrame(rows); x["name"] = "NIFTY"; x["symbol"] = "NIFTY29DEC26FUT"; x["expiry"] = pd.Timestamp("2026-12-29"); x["exch"] = "NFO"
x = x[~((x.time.dt.date == days[-1].date()) & (x.time.dt.minute % 2 == 0))]     # last day half missing
st = S.store({"since": str(days[0].date())})
info = S.run(x, st, pd.Timestamp("2026-11-30 20:30"), days[-1])
check("first 21 sessions are warm-up only", sum("warm-up" in i for i in info) == 21)
check("today's incomplete session is retried, not skipped", any("retried" in i for i in info) and not st["skipped"])
check("every processed session is recorded once", len(st["done"]) == len(days) - 22)
n0 = len(st["log"]); S.run(x, st, pd.Timestamp("2026-11-30 21:00"), days[-1])
check("re-run adds nothing", len(st["log"]) == n0 and S.verify_log(st))
check("every paper trade is SELL with stop above / target below entry",
      all(t["stop"] > t["entry"] > t["target"] for t in st["trades"]))
src = (Path(__file__).resolve().parents[1] / "alerts/v2idx_shadow.py").read_text()
check("module never imports notify / angel / telegram", not any(w in src for w in ("import notify", "from notify", "import angel", "from angel", "telegram")))
print(f"{ok} checks passed")
