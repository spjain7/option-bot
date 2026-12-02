"""QR-003 daily data: 20 years of Angel continuous MCX futures (Dec-2005 .. Oct-2026) extended to 2-Dec-2026 with the
QR series' daily returns. Roll days are detected (first session after the commodity's expiry window with an abnormal open gap)
and ratio back-adjusted; `brk` marks them so no trade is held across a roll.
Splits (new for QR-003, daily research): DISC 2006-2016 (discovery) · VAL 2017-2021 (selection) · TEST 2022-01-01..2026-11-03
(reported, not used for any choice) · FWD 2026-11-04.. (newest)."""
from pathlib import Path
import numpy as np
import pandas as pd

SRC = Path("/home/claude/rd/research/data/angel/MCX")
CACHE = Path("/home/claude/rd/qr3")
FILES = {"GOLD": "GOLD04DEC26FUT", "SILVER": "SILVER04DEC26FUT", "CRUDEOIL": "CRUDEOIL19NOV26FUT", "COPPER": "COPPER30OCT26FUT", "ZINC": "ZINC30OCT26FUT"}
SYMS = list(FILES)
# measured live spread (QR-002, ws-depth) as a fraction of price + statutory 0.0175 %: one full spread per round trip
COST = {"GOLD": 0.000175 + 0.00026, "SILVER": 0.000175 + 0.00036, "CRUDEOIL": 0.000175 + 0.00026, "COPPER": 0.000175 + 0.00030,
        "ZINC": 0.000175 + 0.00081}
DISC_END, VAL_END, TEST_END = pd.Timestamp("2017-01-01"), pd.Timestamp("2022-01-01"), pd.Timestamp("2026-11-04")


def _roll_window(sym, d):
    dom = d.dt.day
    if sym in ("GOLD", "SILVER"):
        return (dom >= 4) & (dom <= 9)
    if sym == "CRUDEOIL":
        return (dom >= 17) & (dom <= 24)
    return dom <= 4                                    # COPPER / ZINC expire on the last day of the month


def split_of(t):
    t = pd.to_datetime(t)
    return np.where(t < DISC_END, "DISC", np.where(t < VAL_END, "VAL", np.where(t < TEST_END, "TEST", "FWD")))


def daily(sym):
    p = CACHE / f"D_{sym}.parquet"
    if p.exists():
        return pd.read_parquet(p)
    d = pd.read_csv(SRC / f"{FILES[sym]}_ONE_DAY.csv", parse_dates=["time"])[["time", "open", "high", "low", "close", "volume"]]
    d = d[d.close > 0].drop_duplicates("time").sort_values("time").reset_index(drop=True)
    gap = np.log(d.open / d.close.shift())
    med = gap.abs().rolling(60, min_periods=20).median()
    brk = _roll_window(sym, d.time) & (gap.abs() > np.maximum(4 * med, 0.006)) & (d.time.dt.day != d.time.shift().dt.day)
    # first session of each window only
    brk &= ~brk.shift(fill_value=False)
    brk |= d.time.diff().dt.days > 5                   # missing stretches in the source (e.g. Feb-Apr 2022): treated as breaks
    f = np.ones(len(d))
    for i in np.flatnonzero(brk.to_numpy()):
        # adjust history so the roll gap disappears: earlier prices x (open_i / close_{i-1})
        f[:i] *= d.open.iat[i] / d.close.iat[i - 1]
    for c in ("open", "high", "low", "close"):
        d[c] = d[c] * f
    d["brk"] = brk.to_numpy()
    # extend Oct-2026 .. Dec-2026 with the QR (ratio-adjusted) daily series, by returns
    from research.qr import data as Q
    q = Q.series(sym, "1d")[["day", "open", "high", "low", "close", "volume"]].rename(columns={"day": "time"})
    q = q.drop_duplicates("time").set_index("time")
    last = d.time.iat[-1]
    ext = q[q.index > last]
    if len(ext) and last in q.index:
        sc = d.close.iat[-1] / q.loc[last, "close"]
        e = ext.copy()
        for c in ("open", "high", "low", "close"):
            e[c] = e[c] * sc
        e = e.reset_index(); e["brk"] = False
        d = pd.concat([d, e], ignore_index=True)
    d["split"] = split_of(d.time)
    CACHE.mkdir(parents=True, exist_ok=True)
    d.to_parquet(p)
    return d


if __name__ == "__main__":
    for s in SYMS:
        d = daily(s)
        print(s, len(d), d.time.min().date(), d.time.max().date(), "rolls", int(d.brk.sum()), d.split.value_counts().to_dict())
