"""QR-009 final: general-rule portfolio on all 146 F&O stocks (rules + exits chosen on 2006-2021 only), optional market-dip
filter (equal-weight F&O index down >= 3% over the last 5 sessions, ~ lower third of 2006-2021 signal days), one position per
stock at a time across rules. Reports DISC / VAL / HOLD (HOLD looked at once). Writes trade ledger with high / low / best / worst
and rupee P&L per lot.  python -m research.qr9.build"""
import json
import numpy as np, pandas as pd
from research.qr9 import grid as G, common as C, portfolio as PF

RD = G.RD
PICK = [  # (name, stage-2 rule index from stage2_rules.csv, exit)  - top distinct by min(DISC win, VAL win)
    ("B1", "BUY", "close < SMA15 - 8%, 4 down closes, RSI(3) < 15, close > SMA200", "RSIREC", "first close with RSI(3) > 50, max 15 sessions", "none", "none"),
    ("B2", "BUY", "close < SMA20 - 10%, 3 down closes, RSI(7) < 30, close > SMA200", "ATR1/2", "target or stop, else close of session 10", "1 x ATR14", "2 x ATR14"),
    ("B3", "BUY", "close < SMA50 - 6%, 3 down closes, RSI(5) < 15, close > SMA200", "ATR1/2", "target or stop, else close of session 10", "1 x ATR14", "2 x ATR14"),
    ("B4", "BUY", "close < SMA10 - 8%, 3 down closes, RSI(7) < 35, close > SMA200", "ATR1/2", "target or stop, else close of session 10", "1 x ATR14", "2 x ATR14"),
    ("B5", "BUY", "close < SMA10 - 8%, 2 down closes, RSI(2) < 5, close > SMA200", "ATR1/2", "target or stop, else close of session 10", "1 x ATR14", "2 x ATR14"),
    ("B6", "BUY", "close < SMA5 - 6%, 2 down closes, RSI(3) < 10, close > SMA200", "ATR1/2", "target or stop, else close of session 10", "1 x ATR14", "2 x ATR14"),
    ("S1", "SELL", "close > SMA5 + 8%, 2 up closes, RSI(14) > 80", "ATR1/2", "target or stop, else close of session 10", "1 x ATR14", "2 x ATR14"),
    ("S2", "SELL", "close > SMA5 + 10%, 2 up closes, RSI(5) > 90", "ATR1/2", "target or stop, else close of session 10", "1 x ATR14", "2 x ATR14"),
]
KEYS = {"B1": ("close<SMA15-8%", "4 down closes", "RSI3<15", 1, 1), "B2": ("close<SMA20-10%", "3 down closes", "RSI7<30", 1, 1),
        "B3": ("close<SMA50-6%", "3 down closes", "RSI5<15", 1, 1), "B4": ("close<SMA10-8%", "3 down closes", "RSI7<35", 1, 1),
        "B5": ("close<SMA10-8%", "2 down closes", "RSI2<5", 1, 1), "B6": ("close<SMA5-6%", "2 down closes", "RSI3<10", 1, 1),
        "S1": ("close<SMA5-8%", "2 down closes", "RSI14<20", 0, -1), "S2": ("close<SMA5-10%", "2 down closes", "RSI5<10", 0, -1)}


def trades():
    T = pd.read_parquet(RD / "stage2_trades.parquet"); R = pd.read_csv(G.OUT / "stage2_rules.csv", index_col=0)
    out = []
    for name, side, entry, ex, exrule, tgt, stp in PICK:
        a, c_, b, ti, s = KEYS[name]
        k = R[(R.A == a) & (R.C == c_) & (R.B == b) & (R.ti == ti) & (R.side == s)].index[0]
        t = T[(T.rule == k) & (T.exit_type == ex)].copy(); t["strategy"] = name; t["side"] = side
        out.append(t)
    return pd.concat(out, ignore_index=True)


def no_overlap(T):
    keep = []
    for sym, g in T.sort_values(["entry_day", "strategy"]).groupby("sym"):
        busy = pd.Timestamp("1900-01-01")
        for i, r in g.iterrows():
            if r.entry_day > busy:
                keep.append(i); busy = r.exit_day
    return T.loc[keep].sort_values("entry_day")


def rupees(T):
    P = pd.read_parquet(RD / "cash146.parquet", columns=["date", "symbol", "close", "series"])
    L = C.lots(); rows = []
    for sym, g in T.groupby("sym"):
        raw = P[(P.symbol == sym)].sort_values(["date", "series"]).drop_duplicates("date").set_index("date").close
        adj = G.adjusted(pd.read_parquet(RD / "cash146.parquet", filters=[("symbol", "==", sym)]), sym).set_index("date").close
        f = (raw / adj).reindex(g.entry_day).to_numpy(); lot = L.get(sym, np.nan)
        g = g.assign(k=f, lot=lot); rows.append(g)
    T = pd.concat(rows)
    for col in ("entry", "exit", "high", "low"):
        T[col + "_px"] = (T[col] * T.k).round(2)
    T["pnl_rs"] = (T.ret * T.entry_px * T.lot).round(); T["best_rs"] = (T.best * T.entry_px * T.lot).round(); T["worst_rs"] = (T.worst * T.entry_px * T.lot).round()
    return T


def report(T, label):
    F = T.drop(columns=["entry", "exit"]).rename(columns={"entry_day": "entry", "exit_day": "exit"})
    F["sector"] = F.sym.map(C.sector); F["pnl_rs"] = F.get("pnl_rs", np.nan)
    out = {"label": label}
    for p in ("DISC", "VAL", "HOLD", None):
        q = F if p is None else F[F.period == p]
        out[p or "ALL"] = PF.stats(q)
    return out


if __name__ == "__main__":
    M = pd.read_parquet(RD / "stage2_trades.parquet", columns=["mkt_ret5"])
    T = trades()
    thr = -0.03
    print("market-dip filter: equal-weight F&O index 5-session return <= -3% (about the lower third of 2006-2021 signal days)")
    for nm, sub in (("all 8 rules", T), ("BUY rules only", T[T.side == "BUY"])):
        for filt in (False, True):
            q = sub[sub.mkt_ret5 <= thr] if filt else sub
            q = no_overlap(q)
            r = report(q, nm + (" + market-dip filter" if filt else ""))
            print(r["label"], {p: {k: round(v, 4) if isinstance(v, float) else v for k, v in r[p].items() if k in ("n", "win", "exp", "pf", "per_year", "maxdd", "max_open")} for p in ("DISC", "VAL", "HOLD")})
