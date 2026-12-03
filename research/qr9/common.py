"""QR-009 shared helpers: lot sizes, raw (unadjusted) futures prices, sectors, per-trade high/low and rupee P&L."""
from pathlib import Path
import numpy as np, pandas as pd
from research.qr8 import data as D

RD = Path("/home/claude/rd/qr9"); RD.mkdir(parents=True, exist_ok=True)
UNI = pd.read_csv("/home/claude/rd/research/data/angel/NSE_EQ/universe.csv").set_index("symbol")


def sector(sym):
    return UNI.industry.get(sym, "Other")


def lots():
    p = RD / "lots.csv"
    if p.exists():
        return pd.read_csv(p, index_col=0).lot
    d = pd.read_parquet("/home/claude/wtS/research/data/nse_fut/2026.parquet"); d = d[d.kind == "STK"]
    d = d[d.date >= d.date.max() - pd.Timedelta(days=20)].sort_values("expiry").groupby(["date", "symbol"]).head(1)
    d["lot"] = d.turnover / (d.contracts * d.settle)
    L = d.groupby("symbol").lot.median()
    L = L.map(lambda v: int(round(v / 5) * 5) if v >= 20 else int(round(v)))
    L.to_frame().to_csv(p)
    return L


def raw_factor(sym):
    """near-month (unadjusted) close / adjusted close, per date -> converts research prices back to the traded contract."""
    A = D._nse_contracts("STK"); a = A[A.symbol == sym].sort_values(["date", "expiry"]).groupby("date").head(1).set_index("date").close
    adj = D.daily(sym).set_index("time").close
    return (a / adj).reindex(adj.index).ffill()


def enrich(T, sym, side):
    """add raw prices, high/low while open, best/worst %, rupee P&L per lot, using the daily bars."""
    d = D.daily(sym).set_index("time"); f = raw_factor(sym); lot = lots().get(sym, np.nan)
    rows = []
    for r in T.itertuples():
        seg = d.loc[r.entry_time:r.exit_time]
        hi, lo = seg.high.max(), seg.low.min(); k = f.get(r.entry_time, 1.0)
        best = side * ((hi if side > 0 else lo) / r.entry - 1); worst = side * ((lo if side > 0 else hi) / r.entry - 1)
        e_raw = r.entry * k
        rows.append(dict(entry_day=str(pd.Timestamp(r.entry_time).date()), exit_day=str(pd.Timestamp(r.exit_time).date()),
                         entry=round(e_raw, 2), exit=round(r.exit * k, 2), high=round(hi * k, 2), low=round(lo * k, 2),
                         best_pct=round(best * 100, 2), worst_pct=round(worst * 100, 2), pnl_pct=round(r.ret * 100, 2),
                         best_rs=round(best * e_raw * lot), worst_rs=round(worst * e_raw * lot), pnl_rs=round(r.ret * e_raw * lot),
                         days=int(r.bars), period=r.period, reason=int(r.reason)))
    return pd.DataFrame(rows)


def streak(r):
    m = c = 0
    for x in r:
        c = c + 1 if x <= 0 else 0; m = max(m, c)
    return m
