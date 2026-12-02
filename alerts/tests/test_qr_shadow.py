"""QR-002 Phase 1: shadow paper trading of the QR-001 shortlist – never sent, exact research arithmetic, immutable log.
python -m alerts.tests.test_qr_shadow"""
import copy
import inspect
import sys
from pathlib import Path
import numpy as np
import pandas as pd
ROOT = Path(__file__).resolve().parents[2]; sys.path.insert(0, str(ROOT))
from alerts import qr_shadow as QS  # noqa: E402

ok = 0


def check(n, c):
    global ok
    assert c, n
    ok += 1; print("✅", n)


src = inspect.getsource(QS)
check("module never sends: no msgs / ledger / report / order code", all(x not in src for x in
      ("msgs.append", '"ledger"', "RP.add", "place_order", "telegram")) and "msgs" not in inspect.signature(QS.run).parameters)
check("8 rules, all BUY, GOLD / SILVER / ZINC only, frozen config hashes", len(QS.RULES) == 8 and QS.NAMES == ("GOLD", "SILVER", "ZINC")
      and all(r[4] == "BUY" for r in QS.RULES.values()) and len({QS.config_hash(k) for k in QS.RULES}) == 8)

# --- day-anchored 2h / 4h blocks from 1h candles; the short last block of a session waits for the next candle
t = [pd.Timestamp("2026-12-01") + pd.Timedelta(hours=h) for h in range(9, 24)]
h1 = pd.DataFrame({"time": t, "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 1})
f4 = QS.frame(h1, "4h")
check("4h blocks 09 13 17 complete, 21:00 block waits", list(f4.time.dt.hour) == [9, 13, 17])
h1b = pd.concat([h1, pd.DataFrame({"time": [pd.Timestamp("2026-12-02 09:00")], "open": 100.0, "high": 101, "low": 99, "close": 100,
                                    "volume": 1})])
check("21:00 block complete once the next session starts", list(QS.frame(h1b, "4h").time.dt.hour) == [9, 13, 17, 21])

# --- trade arithmetic (BUY, ATR 10 -> ATR1 stop 10 below the next open)
f = pd.DataFrame({"time": pd.date_range("2026-01-01", periods=6, freq="4h"), "open": [100, 100, 104, 106, 100, 100],
                  "high": [101, 103, 106, 107, 101, 101], "low": [99, 95, 103, 105, 99, 99], "close": [100, 102, 105, 106, 100, 100]})
r = QS.simulate(f, 0, 1.0, "0.5R", 20, 10.0, 0.0)
check("entry next open, 0.5R target 105 hit on bar 2", r["status"] == "CLOSED" and r["entry"] == 100 and abs(r["R"] - 0.5) < 1e-9 and r["exit_j"] == 2)
f2 = f.copy(); f2.loc[1, "low"] = 89; f2.loc[1, "high"] = 106
r = QS.simulate(f2, 0, 1.0, "0.5R", 20, 10.0, 0.0)
check("stop before target inside one candle", r["R"] == -1.0 and r["why"] == "stop")
r = QS.simulate(f, 0, 1.0, "TIME", 2, 10.0, 0.0)
check("TIME: closed at the close of candle signal+1+maxh", r["status"] == "CLOSED" and r["exit_j"] == 3 and abs(r["R"] - 0.6) < 1e-9)
f3 = f.copy(); f3.loc[1, "high"] = 140; f3.loc[2, ["open", "low"]] = [130, 85]
r = QS.simulate(f3, 0, 1.0, "TIME", 5, 10.0, 0.0)
check("TIME still stops after a big favourable run (QR-002 audit bug not copied)", r["R"] == -1.0)
r = QS.simulate(f, 0, 1.0, "0.5R", 20, 10.0, 0.001)
check("costs deducted in R (0.1 % of 100 / 10 risk = 0.01R)", abs(r["R"] - 0.49) < 1e-9)
check("pending until the entry candle exists", QS.simulate(f.iloc[:1], 0, 1.0, "0.5R", 20, 10.0, 0.0)["status"] == "PENDING")


# --- end to end: synthetic ZINC 1h series, scan by scan
def series(n=900, seed=1):
    rng = np.random.default_rng(seed)
    t = []; d = pd.Timestamp("2026-06-01")
    while len(t) < n:
        if d.weekday() < 5:
            t += [d + pd.Timedelta(hours=h) for h in range(9, 24)]
        d += pd.Timedelta(days=1)
    t = t[:n]
    i = np.arange(n); c = 300 + 0.03 * i + 3 * np.sin(i / 12) + rng.normal(0, 0.3, n)    # uptrend with pullbacks
    o = np.r_[c[0], c[:-1]]
    return pd.DataFrame({"time": t, "open": o, "high": np.maximum(o, c) + 0.5, "low": np.minimum(o, c) - 0.5, "close": c, "volume": 5})


h = series()
state, sent = {}, []
for j in range(700, len(h)):
    now = h.time.iat[j] + pd.Timedelta(minutes=61)
    QS.run(state, "ZINC", {"token": "1"}, h.iloc[: j + 1], {"ltp": float(h.close.iat[j])}, now)
st = state["qrshadow"]
check("signals logged, paper trades opened and closed", sum(b["event"] == "signal" for b in st["log"]) > 0 and len(st["closed"]) > 0)
check("no signal before the module's first scan (no back-fill)", all(pd.Timestamp(b["data"]["signal_time"]) >= h.time.iat[700] - pd.Timedelta(hours=4)
                                                                  for b in st["log"] if b["event"] == "signal"))
check("one trade at a time per rule", all(len([r for r in st["open"] if r["rule"] == k]) <= 1 for k in QS.RULES))
check("hash chain intact", QS.verify_log(state))
s2 = copy.deepcopy(state); s2["qrshadow"]["log"][0]["data"]["signal_close"] += 1
check("editing any logged event breaks the chain", not QS.verify_log(s2))
s3 = copy.deepcopy(state); del s3["qrshadow"]["log"][1]
check("deleting a logged event breaks the chain", not QS.verify_log(s3))
sm = QS.summary(state)
check("summary per rule + overlap map", len(sm["rules"]) == 8 and isinstance(sm["overlaps"], dict) and sm["log_intact"])

# --- contract roll: open trade closed on the old contract, a signal on the old contract's last candle is not traded
state2, op = {}, []
for j in range(700, len(h) - 1):
    QS.run(state2, "ZINC", {"token": "1"}, h.iloc[: j + 1], {"ltp": 1}, h.time.iat[j] + pd.Timedelta(minutes=61))
    op = [r for r in state2["qrshadow"]["open"] if r.get("entry") is not None]
    if op:
        break
QS.run(state2, "ZINC", {"token": "2"}, h.iloc[: j + 2], {"ltp": 1}, h.time.iat[j + 1] + pd.Timedelta(minutes=61))
check("roll closes every open paper trade", bool(op) and not state2["qrshadow"]["open"] and
      all(r["why"] == "contract roll" for r in state2["qrshadow"]["closed"] if r["key"] in {o["key"] for o in op}))
print(f"{ok} checks passed")
