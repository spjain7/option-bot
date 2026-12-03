"""QR-009 portfolio maths for a set of strategies' trade lists (equal capital per trade, returns in % of notional, net of costs).
stats: accuracy, expectancy, frequency, drawdown (on the exit-date ordered sum), overlaps, sector mix, monthly correlation, by year."""
import numpy as np, pandas as pd


def frame(strats):
    rows = []
    for s in strats:
        for t in s["trades"]:
            rows.append(dict(strategy=s["id"], sym=s["sym"], sector=s["sector"], side=s["side"], entry=pd.Timestamp(t["entry_day"]),
                             exit=pd.Timestamp(t["exit_day"]), ret=t["pnl_pct"] / 100, pnl_rs=t.get("pnl_rs", np.nan), period=t["period"]))
    return pd.DataFrame(rows).sort_values("entry").reset_index(drop=True)


def stats(F, start=None, end=None):
    if start is not None:
        F = F[(F.entry >= start) & (F.entry <= end)]
    r = F.ret.to_numpy(); n = len(r)
    if not n:
        return dict(n=0)
    yrs = max((F.entry.max() - F.entry.min()).days / 365.25, 1 / 12)
    eq = F.sort_values("exit").ret.cumsum().to_numpy(); dd = float((eq - np.maximum.accumulate(np.r_[0, eq])[1:]).min())
    w, lo = r[r > 0], r[r <= 0]
    er = F.sort_values("exit").pnl_rs.fillna(0).cumsum().to_numpy(); dd_rs = float((er - np.maximum.accumulate(np.r_[0, er])[1:]).min())
    # overlap: max number of positions open on the same day; share of trades that overlap another strategy on the same stock
    ev = pd.concat([pd.Series(1, F.entry), pd.Series(-1, F.exit + pd.Timedelta(days=1))]).groupby(level=0).sum().sort_index().cumsum()
    same = 0
    for sym, g in F.groupby("sym"):
        g = g.sort_values("entry").to_numpy()
        for i in range(len(g)):
            for j in range(len(g)):
                if i != j and g[i][0] != g[j][0] and g[i][4] <= g[j][5] and g[j][4] <= g[i][5]:
                    same += 1; break
    return dict(n=n, win=float((r > 0).mean()), exp=float(r.mean()), pf=float(w.sum() / -lo.sum()) if lo.sum() < 0 else np.inf,
                rr=float(w.mean() / -lo.mean()) if len(lo) else np.inf, per_year=n / yrs, per_month=n / yrs / 12, maxdd=dd, maxdd_rs=dd_rs,
                net=float(r.sum()), net_rs=float(F.pnl_rs.sum()), max_open=int(ev.max()), avg_open=float(ev.reindex(pd.bdate_range(F.entry.min(), F.exit.max()), method="ffill").fillna(0).mean()),
                same_stock_overlap=same / n, years=yrs)


def by_year(F):
    g = F.groupby(F.entry.dt.year)
    return pd.DataFrame(dict(trades=g.size(), win=g.ret.apply(lambda x: (x > 0).mean()), net_pct=g.ret.sum() * 100, exp_pct=g.ret.mean() * 100,
                             rs=g.pnl_rs.sum()))


def monthly_corr(F):
    m = F.assign(m=F.exit.dt.to_period("M")).pivot_table(index="m", columns="strategy", values="ret", aggfunc="sum").fillna(0)
    C = m.corr(); iu = np.triu_indices(len(C), 1)
    return C, float(np.nanmean(C.values[iu])), float(np.nanmax(C.values[iu])) if len(iu[0]) else np.nan


def sectors(F):
    return F.groupby("sector").agg(trades=("ret", "size"), win=("ret", lambda x: (x > 0).mean()), net_pct=("ret", lambda x: x.sum() * 100))
