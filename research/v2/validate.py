"""V2 Phase 6-7 – full evaluation of the rules that survived VAL.

Survivor = TRAIN exp > 0.03R and lift >= 3 pts (discover.py) AND VAL: BH q < 0.10 vs the matched baseline, VAL win >= baseline
+ 3 pts, VAL exp > 0. TEST is then reported as it comes (no further selection).
For each survivor: trades, trades/month, T1 hit %, profitable %, avg win / loss, expectancy, PF, max drawdown (R), worst
losing streak, date-clustered bootstrap 95 % CI of TEST expectancy, year-wise, regime-wise (daily trend up/down), double
costs, random baseline.  python -m research.v2.validate -> results/survivors.csv, results/survivor_years.csv"""
import functools
from pathlib import Path

import numpy as np
import pandas as pd

from research.v2 import discover as DS

OUT = Path(__file__).parent / "results"
RNG = np.random.default_rng(11)


@functools.lru_cache(maxsize=None)
def ctx(g, tf, side):
    E = DS.load(g, tf, side)
    gid = (E.sym + "|" + E.day.astype(str)).factorize()[0]
    return E, gid, DS.bins(E)


def trades(g, tf, side, rule, k):
    E, gid, C = ctx(g, tf, side)
    m = np.ones(len(E), bool)
    for c in rule.split(" & "):
        m &= C[c]
    idx = DS.first_per_day(m, gid)
    T = E.iloc[idx][["sym", "time", "day", "per", "dtrend", "cost_r", f"hit{k}", f"R{k}"]].copy()
    T.columns = ["sym", "time", "day", "per", "dtrend", "cost_r", "hit", "R"]
    T["R2"] = T.R - T.cost_r                                   # double costs
    return T


def metrics(r, w, days):
    if not len(r):
        return {}
    eq = np.cumsum(r); dd = float((np.maximum.accumulate(np.r_[0, eq])[1:] - eq).max())
    los = (r <= 0).astype(int); streak = 0; cur = 0
    for x in los:
        cur = cur + 1 if x else 0; streak = max(streak, cur)
    win, loss = r[r > 0], r[r <= 0]
    months = max(1, (pd.Timestamp(days.max()) - pd.Timestamp(days.min())).days / 30.4)
    return dict(n=len(r), per_month=len(r) / months, t1_hit=float(w.mean()), profitable=float((r > 0).mean()),
                avg_win=float(win.mean()) if len(win) else np.nan, avg_loss=float(loss.mean()) if len(loss) else np.nan,
                exp=float(r.mean()), pf=float(win.sum() / -loss.sum()) if loss.sum() < 0 else np.inf, max_dd_R=dd,
                worst_streak=streak)


def boot_ci(T, col="R", B=2000):
    """date-clustered bootstrap: resample trading days (all trades of a day together)."""
    if len(T) < 10:
        return np.nan, np.nan
    g = T.groupby("day")[col].agg(["sum", "count"]).to_numpy()
    i = RNG.integers(0, len(g), (B, len(g)))
    s = g[i, 0].sum(1) / g[i, 1].sum(1)
    return float(np.quantile(s, 0.025)), float(np.quantile(s, 0.975))


def tier(win, exp, pf, k, exp2):
    if exp2 <= 0 or pf < 1.3:
        return "none"
    if win >= 0.80 and k >= 0.5 and exp >= 0.10:
        return "HIGH-ACCURACY (80%+)"
    if win >= 0.65 and k >= 1.0 and exp >= 0.15:
        return "BALANCED (65-80%)"
    if win >= 0.45 and k >= 1.5 and exp >= 0.20:
        return "HIGH-REWARD"
    for lo in (0.75, 0.70, 0.65, 0.60):
        if win >= lo:
            return f"{int(lo * 100)}%+ (below tier rules)"
    return "positive, <60%"


def run():
    X = pd.read_csv(OUT / "discover_all.csv.gz") if (OUT / "discover_all.csv.gz").exists() else \
        pd.concat([pd.read_csv(f) for f in OUT.glob("discover_[MIS]*.csv.gz")], ignore_index=True)
    # BH across everything that reached VAL
    p = X.p_val.to_numpy(); n = len(p); o = np.argsort(p); q = np.empty(n)
    q[o] = np.minimum.accumulate((p[o] * n / np.arange(1, n + 1))[::-1])[::-1]; X["q_all"] = np.minimum(q, 1)
    S = X[(X.q_all < 0.10) & (X.VAL_win >= X.VAL_base + 0.03) & (X.VAL_exp > 0) & (X.VAL_n >= 30)].copy()
    print("reached VAL", n, "survived VAL", len(S))
    rows, yrs = [], []
    for r in S.itertuples():
        T = trades(r.group, r.tf, 1 if r.side == "BUY" else -1, r.rule, r.k)
        out = dict(group=r.group, tf=r.tf, side=r.side, rule=r.rule, target=f"{r.k}R", stop="1R (1 x ATR14 of the signal tf)",
                   exit="target / stop / session close", q_val=r.q_all)
        for per in ("TRAIN", "VAL", "TEST"):
            t = T[T.per == per]
            for kk, v in metrics(t.R.to_numpy(), t.hit.to_numpy(), t.day).items():
                out[f"{per}_{kk}"] = v
            out[f"{per}_base_win"] = getattr(r, f"{per}_base"); out[f"{per}_exp_2xcost"] = float(t.R2.mean()) if len(t) else np.nan
            for reg, mm in (("up", t.dtrend == 1), ("down", t.dtrend == 0)):
                out[f"{per}_exp_trend_{reg}"] = float(t.R[mm].mean()) if mm.any() else np.nan
        te = T[T.per == "TEST"]
        out["TEST_ci_lo"], out["TEST_ci_hi"] = boot_ci(te)
        out["TEST_win_ci_lo"], out["TEST_win_ci_hi"] = boot_ci(te, "hit")
        out["tier_TEST"] = tier(out.get("TEST_t1_hit", 0), out.get("TEST_exp", -1), out.get("TEST_pf", 0), r.k,
                                out.get("TEST_exp_2xcost", -1))
        rows.append(out)
        for (y, per), t in T.groupby([T.time.dt.year, "per"]):
            yrs.append(dict(group=r.group, tf=r.tf, side=r.side, rule=r.rule, target=r.k, year=y, per=per, n=len(t),
                            win=t.hit.mean(), exp=t.R.mean()))
    R = pd.DataFrame(rows)
    R.to_csv(OUT / "survivors.csv", index=False); pd.DataFrame(yrs).to_csv(OUT / "survivor_years.csv", index=False)
    return R


if __name__ == "__main__":
    R = run()
    if len(R):
        c = ["group", "tf", "side", "rule", "target", "TRAIN_t1_hit", "VAL_t1_hit", "TEST_t1_hit", "TEST_base_win", "TEST_n",
             "TEST_exp", "TEST_ci_lo", "TEST_exp_2xcost", "TEST_pf", "tier_TEST"]
        print(R[c].round(3).to_string())
