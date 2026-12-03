"""QR-009 shadow modules (stock futures daily rules + SILVER Easy Trendline 30m): log only, never send.
Exact parity with the research backtest (all 17 stock rules: identical trade returns; SILVER: all 102 trades, and replay on any
60-day window reproduces the full-history trades) was checked on the research branch (exp/stock-call-audit, research/qr9) because
it needs the research data; these tests pin the behaviour that parity relies on. python -m pytest tests/test_qr9_shadow.py -q"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cashstock import qr9_shadow as S
from alerts import qr9_shadow as E


def _daily(c, start="2024-01-01"):
    c = np.asarray(c, float)
    return pd.DataFrame(dict(day=pd.bdate_range(start, periods=len(c)), open=c, close=c))


def test_madev_buy_enters_next_open_exits_when_condition_ends():
    c = np.r_[np.full(30, 100.0), [99, 98, 97, 96, 95, 94, 93, 92, 91, 90], [92, 101, 102]]
    d = _daily(c); d["open"] = d.close.shift(1).fillna(100) + 0.5           # entry at next open, not at the signal close
    sig, ex = S.masks(d.close.to_numpy(), "MADEV", "BUY", "ORIG")
    t = S.replay(d, "MADEV", "BUY", "ORIG")
    assert len(t) >= 1 and t[0]["status"] == "CLOSED"
    i = int(np.flatnonzero(sig)[0])
    assert t[0]["signal"] == str(d.day.iat[i])[:10] and t[0]["entry"] == d.open.iat[i + 1]
    j = d.index[d.day == pd.Timestamp(t[0]["exit_day"])][0]
    assert ex[j] and not ex[i + 1:j].any()                                  # first exit close after entry
    assert abs(t[0]["ret"] - (d.close.iat[j] / d.open.iat[i + 1] - 1 - S.COST)) < 1e-5


def test_sell_mirror_and_one_trade_at_a_time():
    rng = np.random.default_rng(3); c = 100 * np.exp(np.cumsum(rng.normal(0, 0.02, 900)))
    for fam in ("MADEV", "BB", "HZ"):
        for side in ("BUY", "SELL"):
            tr = [t for t in S.replay(_daily(c), fam, side, "ORIG") if t["status"] == "CLOSED"]
            for a, b in zip(tr, tr[1:]):
                assert pd.Timestamp(b["entry_day"]) > pd.Timestamp(a["exit_day"])
            for t in tr:
                s = 1 if side == "BUY" else -1
                assert abs(t["ret"] - (s * (t["exit"] / t["entry"] - 1) - S.COST)) < 1e-4


def test_trend_variant_only_trades_on_trend_side():
    rng = np.random.default_rng(5); c = 100 * np.exp(np.cumsum(rng.normal(0.0005, 0.02, 1200)))
    sig_o, _ = S.masks(c, "BB", "BUY", "ORIG"); sig_t, _ = S.masks(c, "BB", "BUY", "TREND")
    s200 = pd.Series(c).rolling(200).mean().to_numpy()
    assert sig_t.sum() <= sig_o.sum() and np.all(c[sig_t] > s200[sig_t])


def test_continuous_rolls_and_adjusts():
    days = pd.bdate_range("2025-01-01", periods=60)
    rows = []
    for i, dday in enumerate(days):
        e1, e2 = pd.Timestamp("2025-01-30"), pd.Timestamp("2025-02-27")
        if dday <= e1:
            rows.append(dict(date=dday, symbol="X", expiry=e1, open=100 + i, high=101 + i, low=99 + i, close=100 + i))
        rows.append(dict(date=dday, symbol="X", expiry=e2, open=110 + i, high=111 + i, low=109 + i, close=110 + i))
    d = S.continuous(pd.DataFrame(rows), "X")
    assert len(d) == 60
    k = int(np.flatnonzero(d.day > pd.Timestamp("2025-01-30"))[0])
    assert abs(d.close.iat[k - 1] - (110 + k - 1)) < 1e-9                  # history scaled onto the new contract


def test_stock_run_logs_only_and_chain_verifies():
    rng = np.random.default_rng(9); n = 700
    days = pd.bdate_range("2023-01-02", periods=n)
    rows = []
    for sym in S.SYMBOLS:
        c = 100 * np.exp(np.cumsum(rng.normal(0, 0.025, n)))
        for dday, x in zip(days, c):
            rows.append(dict(date=dday, symbol=sym, expiry=pd.Timestamp("2030-01-01"), open=x, high=x * 1.01, low=x * 0.99, close=x))
    A = pd.DataFrame(rows)
    st = {}
    for dday in days[-80:]:
        S.run(A, st, dday + pd.Timedelta(hours=21), dday)
    assert S.verify_log(st) and set(st) >= {"open", "closed", "log", "since"}
    assert all(pd.Timestamp(c["signal"]) >= pd.Timestamp(st["since"]) for c in st["closed"])
    st["log"][0]["data"]["x"] = 1
    assert not S.verify_log(st)


def _bars30(n=2400, seed=1):
    rng = np.random.default_rng(seed); t0 = pd.Timestamp("2026-01-05 09:00"); times = []
    t = t0
    while len(times) < n:
        if t.weekday() < 5 and 9 <= t.hour < 23:
            times.append(t)
        t += pd.Timedelta("30min")
    c = 90000 * np.exp(np.cumsum(rng.normal(0.0002, 0.004, n)))
    o = np.r_[c[0], c[:-1]]
    d = pd.DataFrame(dict(time=times, open=o, high=np.maximum(o, c) * 1.002, low=np.minimum(o, c) * 0.998, close=c))
    d["day"] = d.time.dt.normalize()
    return d


def test_easytrend_replay_consistent_and_bounded():
    d = _bars30()
    daily = d.groupby("day").agg(high=("high", "max"), low=("low", "min"), close=("close", "last")).reset_index()
    tr = E.trades(d, daily)
    assert len(tr) > 0
    closed = [t for t in tr if t["status"] == "CLOSED"]
    for a, b in zip(closed, closed[1:]):
        assert pd.Timestamp(b["entry_time"]) > pd.Timestamp(a["exit_time"])
    for t in closed:
        assert abs(t["ret"] - (t["exit"] / t["entry"] - 1 - E.COST)) < 1e-4 and t["why"]


def test_closed30_drops_forming_candle():
    d = _bars30(50)
    now = d.time.iat[-1] + pd.Timedelta("10min")
    assert len(E.closed30(d, now)) == len(d) - 1


class _Api:
    def __init__(self, d):
        self.d = d

    def candles(self, ex, tok, iv, frm, to):
        assert iv == "THIRTY_MINUTE"
        return self.d[(self.d.time >= frm) & (self.d.time <= to)].drop(columns="day")


def test_silver_shadow_only_silver_and_never_sends():
    d = _bars30(3000); api = _Api(d); state = {}
    assert E.run(state, "GOLD", {"token": "1"}, api, d.time.iat[-1]) is None
    start = d.time.iat[1500]
    for k in range(1500, 3000, 7):
        E.run(state, "SILVER", {"token": "123"}, api, d.time.iat[k] + pd.Timedelta("30min"))
    st = state["qr9shadow"]
    assert E.verify_log(state)
    assert all(pd.Timestamp(x["signal_time"]) + pd.Timedelta("30min") > start for x in st["closed"])
    assert set(state) == {"qr9shadow"}                                     # nothing else in the bot state is touched


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for f in fns:
        f()
    print(f"{len(fns)} checks passed")
