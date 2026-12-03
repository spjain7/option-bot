"""QR-008 leaderboards + random-entry control + artifact data.
python -m research.qr8.board"""
import json
from pathlib import Path

import numpy as np
import pandas as pd

from research.qr8 import data as D, run as RN, strategies as ST

OUT = Path("/home/claude/rd/qr8/out")
RES = Path(__file__).parent / "results"; RES.mkdir(exist_ok=True)
MIN_N = {"1d": 20, "5m": 30, "15m": 30, "30m": 30}
THR = [0.70, 0.75, 0.80, 0.85, 0.90]


def load():
    S, T = [], []
    for k in ("daily", "intraday", "stocks"):
        p = OUT / f"summary_{k}.parquet"
        if p.exists():
            s = pd.read_parquet(p); s["set"] = k; S.append(s)
    S = pd.concat(S, ignore_index=True)
    S["tf"] = S.sid.map(lambda q: ST.REG[q]["tf"]); S["name"] = S.sid.map(lambda q: ST.REG[q]["name"])
    S["source"] = S.sid.map(lambda q: ST.REG[q]["source"]); S["url"] = S.sid.map(lambda q: ST.REG[q]["url"])
    S["min_n"] = S.tf.map(MIN_N); S["enough"] = S.n >= S.min_n
    S["kind"] = np.where(S.sym.isin(D.MCX), "MCX", np.where(S.sym.isin(D.IDX), "INDEX", "STOCK"))
    return S


def rand_control(sym, sid, side, var, reps=20):
    """same strategy, same exits, same number of trades, but entry bars drawn at random (intraday: within the same sessions)."""
    S = ST.REG[sid]; d = RN.bars(sym, S["tf"]); x = RN.ctx(sym, S["tf"], d)
    sp = S["f"](d, side, x); sig = np.asarray(sp["sig"], bool)
    if var == "TREND":
        c = d.close.to_numpy()
        if S["tf"] == "1d":
            from research.qr8 import ind as I
            s200 = I.sma(c, 200); sig = sig & ((c > s200) if side > 0 else (c < s200))
    k = int(sig.sum()); n = len(sig); wins = []
    if k == 0:
        return np.nan
    rng = np.random.default_rng(7)
    orig = ST.REG[sid]["f"]
    for r in range(reps):
        rs = np.zeros(n, bool); rs[rng.choice(np.arange(210, n - 2), size=min(k, n - 215), replace=False)] = True
        sp2 = dict(sp); sp2["sig"] = rs
        if "epx_full" in sp2 and sp2.get("etype", 0) in (1, 2):
            sp2["etype"] = 0; sp2.pop("epx_full")          # random entries fill at market
            if sp2.get("custom") == "easytrend":
                sp2.pop("custom")
                sp2["stop_d"] = 1.5 * np.nan_to_num(sp["aD"], nan=0) ; sp2["trail"] = 2 * np.nan_to_num(sp["aD"], nan=0)
        ST.REG[sid]["f"] = lambda d_, s_, x_, _sp=sp2: _sp
        try:
            res = RN.one((sym, sid, side))
        finally:
            ST.REG[sid]["f"] = orig
        for q in res:
            if q["var"] == ("ORIG" if var == "TREND" else var) and "trades" in q:
                wins.append((q["trades"].ret > 0).mean())
    return float(np.mean(wins)) if wins else np.nan


def run():
    S = load()
    S.to_csv(RES / "all_runs.csv", index=False)
    E = S[S.enough].copy()
    # accuracy boards
    boards = {}
    for t in THR:
        b = E[E.win >= t].sort_values(["win", "n"], ascending=False)
        boards[f"{int(t * 100)}"] = b
    # random-entry control for every run in the 70%+ board with positive expectancy, + top accuracy per instrument (non-stock)
    need = E[(E.win >= 0.70)]
    ctl = {}
    for _, r in need.iterrows():
        key = (r.sym, r.sid, 1 if r.side == "BUY" else -1, r["var"])
        if r["var"] == "R1" or key in ctl:
            continue
        try:
            ctl[key] = easytrend_random(key[0], key[2], key[3]) if r.sid == "I01" else rand_control(*key)
        except Exception as e:
            ctl[key] = np.nan
    def cval(r):
        if r["var"] == "R1":
            return np.nan
        return ctl.get((r.sym, r.sid, 1 if r.side == "BUY" else -1, r["var"]), np.nan)
    E["random_win"] = [cval(r) for _, r in E.iterrows()]
    from scipy.stats import binom
    m = len(E)
    E["p_vs_random"] = np.where(E.random_win.notna(), binom.sf(np.round(E.win * E.n) - 1, E.n, E.random_win.fillna(0.5)), np.nan)
    o = E.p_vs_random.rank(method="first")
    E["q_bh"] = np.minimum(1, E.p_vs_random * m / o)
    E.to_csv(RES / "eligible_runs.csv", index=False)
    # cross-stock: every strategy x side x variant pooled over all stocks
    st = S[S.kind == "STOCK"].copy()
    g = st.groupby(["sid", "side", "var", "tf"])
    X = g.apply(lambda q: pd.Series(dict(stocks=len(q), trades=int(q.n.sum()), pooled_win=float((q.win * q.n).sum() / max(q.n.sum(), 1)),
                                         median_win=float(q.win.median()), pooled_exp=float((q.exp * q.n).sum() / max(q.n.sum(), 1)),
                                         share_win70_profit=float(((q.win >= 0.7) & (q.exp > 0) & q.enough).mean()),
                                         share_profitable=float((q.exp > 0).mean()),
                                         unseen_pooled_win=float((q.UNSEEN_win.fillna(0) * q.UNSEEN_n).sum() / max(q.UNSEEN_n.sum(), 1)),
                                         unseen_pooled_exp=float((q.UNSEEN_exp.fillna(0) * q.UNSEEN_n).sum() / max(q.UNSEEN_n.sum(), 1)))),
                include_groups=False).reset_index()
    X.to_csv(RES / "cross_stock.csv", index=False)
    print("70%+ runs:", int((E.win >= 0.7).sum()), "of", len(E), "| with exp>0:", int(((E.win >= 0.7) & (E.exp > 0)).sum()))
    for t in THR:
        b = E[E.win >= t]
        print(f"{int(t*100)}%+: {len(b)} runs, exp>0 {int((b.exp > 0).sum())}, UNSEEN win>={t:.0%} {int((b.UNSEEN_win >= t).sum())}, "
              f"beats random by 5pts {int((b.win - b.random_win >= 0.05).sum())}")
    return S, E


def easytrend_random(sym, side, var, reps=30):
    """apples-to-apples control for I01: identical exit engine (stop, breakeven lock, trail, RSI / trendline exits), random entries
    (stop order at the signal bar's close, same count)."""
    S = ST.REG["I01"]; d = RN.bars(sym, "30m"); x = RN.ctx(sym, "30m", d); sp = S["f"](d, side, x)
    sig = np.asarray(sp["sig"], bool)
    if var == "TREND":
        dd = x["daily"]; from research.qr8 import ind as I
        tr = pd.Series(dd.close.to_numpy() > I.ema(dd.close.to_numpy(), 20), index=dd.day).shift(1); ok = d.day.map(tr).to_numpy()
        sig = sig & ((ok == True) if side > 0 else (ok == False))
    k = int(sig.sum()); n = len(sig); c = d.close.to_numpy(); rng = np.random.default_rng(11); w = []
    for _ in range(reps):
        idx = np.sort(rng.choice(np.arange(210, n - 2), size=k, replace=False))
        sp2 = dict(sp); sp2["epx_full"] = c.copy()
        rows = RN.easytrend_sim(d, sp2, side, idx, D.cost(sym))
        if rows:
            R = np.array(rows); ret = side * (R[:, 3] - R[:, 1]) / R[:, 1] - D.cost(sym); w.append((ret > 0).mean())
    return float(np.mean(w))


if __name__ == "__main__":
    run()
