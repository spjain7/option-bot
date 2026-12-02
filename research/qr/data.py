"""Price series for the research engine.
* Angel continuous MCX futures (front month until expiry): 1-hour Jul-2022..21-Oct-2026, 5-minute / 3-minute mid-2023..3-Nov-2026.
  Verified: 5-min bars resampled to 1 hour equal the 1-hour file exactly (14-Oct-2026, all 5 commodities).
* Contract rolls: the series jumps to the next contract after each expiry (gold's next contract ~1-2 % higher). Prices are
  BACK-ADJUSTED (ratio) with the official MCX bhavcopy closes of the expiring and the next contract on the expiry day, and
  every bar carries `brk` = True on the first bar after an expiry so the exit engine never holds a trade across a roll.
* Forward (genuinely unseen) data: our live WebSocket 1-minute archive (ws-bars) 4-Nov..2-Dec-2026, highest-volume contract
  per day, ratio-adjusted at switches with both contracts' closes.
* Splits: TRAIN .. 2024-12-31 · VAL 2025 · TEST 2026-01-01 .. 2026-11-03 · FWD 2026-11-04 .. (previously inspected data =
  everything up to 3-Nov-2026; only FWD is unseen).
* Costs per round trip (fraction of price): CTT 0.01 % (sell side) + exchange 0.0021 % x2 + stamp 0.002 % + SEBI + GST on
  fees ≈ 0.0175 %, plus 1 tick slippage each side."""
import glob
import json
from pathlib import Path

import numpy as np
import pandas as pd

A = Path("/home/claude/rd/mcxang/research/data/angel/MCX")
WS = Path("/home/claude/rd/ws2/wsbars")
CACHE = Path("/home/claude/rd/qr")
SYMS = ["GOLD", "SILVER", "CRUDEOIL", "COPPER", "ZINC"]
F1 = {"GOLD": "GOLD04DEC26FUT", "SILVER": "SILVER04DEC26FUT", "CRUDEOIL": "CRUDEOIL19NOV26FUT", "COPPER": "COPPER30OCT26FUT", "ZINC": "ZINC30OCT26FUT"}
F5 = {"GOLD": "GOLD04DEC26FUT", "SILVER": "SILVER04DEC26FUT", "CRUDEOIL": "CRUDEOIL19NOV26FUT", "COPPER": "COPPER30NOV26FUT", "ZINC": "ZINC30NOV26FUT"}
TICK = {"GOLD": 1.0, "SILVER": 1.0, "CRUDEOIL": 1.0, "COPPER": 0.05, "ZINC": 0.05}
STAT = 0.000175
TRAIN_END, VAL_END, TEST_END = pd.Timestamp("2025-01-01"), pd.Timestamp("2026-01-01"), pd.Timestamp("2026-11-04")
EXPIRIES = json.load(open("/home/claude/rd/mcx_expiries.json"))
ROLLS = {s: {pd.Timestamp(e): r for e, r, _ in v} for s, v in json.load(open("/home/claude/rd/mcx_rolls.json")).items()}


def cost_frac(sym, price):
    return STAT + 2 * TICK[sym] / np.asarray(price, float)


def split_of(t):
    t = pd.to_datetime(t)
    return np.where(t < TRAIN_END, "TRAIN", np.where(t < VAL_END, "VAL", np.where(t < TEST_END, "TEST", "FWD")))


def _ws_minutes(sym):
    rows = []
    for f in sorted(glob.glob(str(WS / "2026-1*/*.csv.gz"))):
        d = pd.read_csv(f, usecols=["time", "open", "high", "low", "close", "volume", "oi", "exch", "name", "symbol", "expiry"])
        rows.append(d[(d.exch == "MCX") & (d.name == sym)])
    d = pd.concat(rows); d["time"] = pd.to_datetime(d.time)
    d = d.drop_duplicates(["symbol", "time"]).sort_values("time")
    d["day"] = d.time.dt.normalize()
    vol = d.groupby(["day", "symbol"]).volume.sum().reset_index()
    pick = vol.sort_values("volume").groupby("day").tail(1).set_index("day").symbol.sort_index()
    d = d[d.symbol == d.day.map(pick)].copy()
    # ratio-adjust earlier days at each switch (both contracts' last closes on the switch day's previous day)
    sw = pick[pick != pick.shift()].index[1:]
    d["adj"] = 1.0
    allx = pd.concat(rows); allx["time"] = pd.to_datetime(allx.time)
    for s_day in sw:
        prev = pick[pick.index < s_day].index.max()
        old, new = pick.loc[prev], pick.loc[s_day]
        a = allx[(allx.symbol == old) & (allx.time.dt.normalize() == prev)].close
        b = allx[(allx.symbol == new) & (allx.time.dt.normalize() == prev)].close
        if len(a) and len(b):
            d.loc[d.day < s_day, "adj"] *= float(b.iloc[-1]) / float(a.iloc[-1])
    for c in ("open", "high", "low", "close"):
        d[c] = d[c] * d.adj
    d["brk_day"] = d.day.isin(sw)
    return d[["time", "open", "high", "low", "close", "volume", "oi", "brk_day"]]


def _resample(d, rule):
    day = d.time.dt.normalize()
    if rule == "1D":
        k = day
    else:
        k = day + ((d.time - day) // pd.Timedelta(rule)) * pd.Timedelta(rule)
    agg = dict(open=("open", "first"), high=("high", "max"), low=("low", "min"), close=("close", "last"), volume=("volume", "sum"))
    if "oi" in d:
        agg["oi"] = ("oi", "last")
    return d.groupby(k.rename("t")).agg(**agg).reset_index().rename(columns={"t": "time"})


def _adjust(d, sym):
    """ratio back-adjust Angel continuous bars at every expiry with a known roll ratio; brk = first bar after any expiry."""
    d = d.sort_values("time").reset_index(drop=True)
    day = d.time.dt.normalize()
    f = np.ones(len(d))
    for e, r in ROLLS.get(sym, {}).items():
        f[(day <= e).values] *= r
    for c in ("open", "high", "low", "close"):
        d[c] = d[c] * f
    ex = sorted(pd.Timestamp(x) for x in EXPIRIES[sym])
    first_after = set()
    days = pd.Series(day.unique())
    for e in ex:
        nxt = days[days > e]
        if len(nxt) and e >= days.iloc[0]:
            first_after.add(nxt.iloc[0])
    d["brk"] = day.isin(first_after) & (day != day.shift())
    return d


def base(sym, kind):
    """kind '1h' (Jul-2022..) or '5m' (mid-2023..) or '3m'; always extended to the forward period. Cached."""
    p = CACHE / f"{sym}_{kind}.parquet"
    if p.exists():
        return pd.read_parquet(p)
    if kind == "1h":
        h = pd.read_csv(A / f"{F1[sym]}_ONE_HOUR.csv", parse_dates=["time"])
        m5 = pd.read_csv(A / f"{F5[sym]}_FIVE_MINUTE.csv", parse_dates=["time"])
        ext = _resample(m5[m5.time > h.time.max()], "1h")
        raw = pd.concat([h[["time", "open", "high", "low", "close", "volume"]], ext])
    else:
        fn = {"5m": "FIVE_MINUTE", "3m": "THREE_MINUTE"}[kind]
        raw = pd.read_csv(A / f"{F5[sym]}_{fn}.csv", parse_dates=["time"])[["time", "open", "high", "low", "close", "volume"]]
    raw = raw[(raw.time.dt.hour >= 9)].drop_duplicates("time")
    d = _adjust(raw, sym)
    # forward: WebSocket 1-minute bars after the Angel data, scaled to join the adjusted series
    w = _ws_minutes(sym)
    w = w[w.time > d.time.max()]
    if len(w):
        rule = {"1h": "1h", "5m": "5min", "3m": "3min"}[kind]
        wr = _resample(w.drop(columns=["brk_day"]), rule)
        wr["brk"] = wr.time.dt.normalize().isin(set(w[w.brk_day].time.dt.normalize())) & (wr.time.dt.normalize() != wr.time.dt.normalize().shift())
        # join: scale the forward series so its first close continues the last adjusted close (bridges the gap ratio)
        last = d.iloc[-1]; firstw = wr.iloc[0]
        sc = float(last.close) / float(firstw.open)
        if abs(sc - 1) > 0.03:                              # different contract at the join: rescale the HISTORY instead
            for c in ("open", "high", "low", "close"):
                d[c] = d[c] / sc
        wr = wr.drop(columns=[c for c in ("oi",) if c in wr])
        d = pd.concat([d, wr], ignore_index=True)
    d["split"] = split_of(d.time)
    CACHE.mkdir(parents=True, exist_ok=True)
    d.to_parquet(p)
    return d


TF = {"3m": ("3m", None), "5m": ("5m", None), "10m": ("5m", "10min"), "15m": ("5m", "15min"), "30m": ("5m", "30min"),
      "1h": ("1h", None), "2h": ("1h", "2h"), "4h": ("1h", "4h"), "1d": ("1h", "1D")}
INTRADAY = {"3m", "5m", "10m", "15m", "30m", "1hI"}


def series(sym, tf):
    """bars of timeframe tf (MCX day-anchored at 09:00 for 2h / 4h) with brk / split / session-day columns."""
    p = CACHE / f"S_{sym}_{tf}.parquet"
    if p.exists():
        return pd.read_parquet(p)
    src, rule = TF[tf]
    d = base(sym, src)
    if rule is None:
        out = d.copy()
    else:
        day = d.time.dt.normalize()
        if rule in ("2h", "4h"):
            hrs = int(rule[0])
            k = day + pd.to_timedelta(9 + ((d.time.dt.hour - 9).clip(lower=0) // hrs) * hrs, unit="h")
        elif rule == "1D":
            k = day
        else:
            k = day + ((d.time - day) // pd.Timedelta(rule)) * pd.Timedelta(rule)
        out = d.groupby(k.rename("t")).agg(open=("open", "first"), high=("high", "max"), low=("low", "min"), close=("close", "last"),
                                           volume=("volume", "sum"), brk=("brk", "max")).reset_index().rename(columns={"t": "time"})
    out["day"] = out.time.dt.normalize()
    out["split"] = split_of(out.time)
    out = out.reset_index(drop=True)
    out.to_parquet(p)
    return out
