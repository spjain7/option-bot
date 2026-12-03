"""QR-007 'simple formula' high-win-rate strategies from the web, tested on 20 years of MCX daily futures (back-adjusted,
research/qr3/data.py) with realistic costs. Rules are taken as published (no stop, exit on strength, 20-day safety cap);
SELL = mirror. Entry at the NEXT session's open (no look-ahead); exit at the close of the exit-signal day.
DEV = 2006-2021, UNSEEN = 2022..2026-11-03 (nothing tuned: parameters are the published ones).
Random control: same side, same holding lengths, random entry days.   python -m research.qr7.simple"""
from pathlib import Path
import numpy as np, pandas as pd
from research.qr3 import data as D

OUT = Path(__file__).parent / "results"; OUT.mkdir(exist_ok=True)
CAP = 20


def rsi(c, n):
    d = np.diff(c, prepend=c[0]); up = pd.Series(np.clip(d, 0, None)).ewm(alpha=1 / n, adjust=False).mean()
    dn = pd.Series(np.clip(-d, 0, None)).ewm(alpha=1 / n, adjust=False).mean()
    return (100 - 100 / (1 + up / dn.replace(0, 1e-12))).to_numpy()


def feats(d):
    o, h, l, c = (d[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    s = lambda n: pd.Series(c).rolling(n).mean().to_numpy()
    r2, r5 = rsi(c, 2), rsi(c, 5)
    ibs = (c - l) / np.where(h > l, h - l, np.nan)
    lo7 = pd.Series(c).rolling(7).min().to_numpy(); hi7 = pd.Series(c).rolling(7).max().to_numpy()
    sh = lambda x, k: np.r_[np.full(k, np.nan), x[:-k]]
    return dict(o=o, h=h, l=l, c=c, sma5=s(5), sma200=s(200), r2=r2, r5=r5, ibs=ibs, lo7=lo7, hi7=hi7, sh=sh,
                ph=sh(h, 1), pl=sh(l, 1), t=d.time.reset_index(drop=True))


def strategies(F):
    c, sh = F["c"], F["sh"]; up, dn = c > F["sma200"], c < F["sma200"]
    r5 = F["r5"]
    S = {}
    # (entry mask, exit mask) for BUY; SELL mirrors
    S["RSI2<10 >SMA200, exit >SMA5 (Connors)"] = ((F["r2"] < 10) & up, c > F["sma5"]), ((F["r2"] > 90) & dn, c < F["sma5"])
    S["RSI2<5 >SMA200, exit >SMA5"] = ((F["r2"] < 5) & up, c > F["sma5"]), ((F["r2"] > 95) & dn, c < F["sma5"])
    S["RSI2<10 no trend filter, exit >SMA5"] = ((F["r2"] < 10), c > F["sma5"]), ((F["r2"] > 90), c < F["sma5"])
    cum = F["r2"] + sh(F["r2"], 1)
    S["Cumulative RSI2(2d)<35 >SMA200, exit RSI2>65"] = ((cum < 35) & up, F["r2"] > 65), ((cum > 165) & dn, F["r2"] < 35)
    tri_b = (r5 < 30) & (r5 < sh(r5, 1)) & (sh(r5, 1) < sh(r5, 2)) & (sh(r5, 2) < sh(r5, 3)) & (sh(r5, 3) < 60) & up
    tri_s = (r5 > 70) & (r5 > sh(r5, 1)) & (sh(r5, 1) > sh(r5, 2)) & (sh(r5, 2) > sh(r5, 3)) & (sh(r5, 3) > 40) & dn
    S["Triple RSI (RSI5<30, 3 falling) >SMA200, exit RSI5>50"] = (tri_b, r5 > 50), (tri_s, r5 < 50)
    S["IBS<0.2, exit close>prev high or IBS>0.8"] = ((F["ibs"] < 0.2), (c > F["ph"]) | (F["ibs"] > 0.8)), ((F["ibs"] > 0.8), (c < F["pl"]) | (F["ibs"] < 0.2))
    S["IBS<0.2 >SMA200, exit close>prev high or IBS>0.8"] = ((F["ibs"] < 0.2) & up, (c > F["ph"]) | (F["ibs"] > 0.8)), ((F["ibs"] > 0.8) & dn, (c < F["pl"]) | (F["ibs"] < 0.2))
    S["Double 7s (7-day low) >SMA200, exit 7-day high"] = ((c <= F["lo7"]) & up, c >= F["hi7"]), ((c >= F["hi7"]) & dn, c <= F["lo7"])
    d3 = (c < sh(c, 1)) & (sh(c, 1) < sh(c, 2)) & (sh(c, 2) < sh(c, 3)); u3 = (c > sh(c, 1)) & (sh(c, 1) > sh(c, 2)) & (sh(c, 2) > sh(c, 3))
    S["3 down closes >SMA200, exit >SMA5"] = (d3 & up, c > F["sma5"]), (u3 & dn, c < F["sma5"])
    # turn of month: enter at open of 4th-last session, exit at close of 3rd session of next month (BUY only by construction)
    t = F["t"]; ym = t.dt.year * 12 + t.dt.month
    rank_end = ym.groupby(ym).cumcount(ascending=False).to_numpy(); rank_start = ym.groupby(ym).cumcount().to_numpy()
    tom_sig = rank_end == 4                       # signal day = 5th-last -> enter next open (4th-last)
    S["Turn-of-month (last 4 + first 3 sessions)"] = (tom_sig, rank_start == 2), (np.zeros(len(c), bool), np.zeros(len(c), bool))
    return S


def simulate(F, ent, ex, side, cost):
    o, c = F["o"], F["c"]; n = len(c); tr = []; i = 0
    ent = np.nan_to_num(ent.astype(float)).astype(bool); ex = np.nan_to_num(ex.astype(float)).astype(bool)
    while i < n - 1:
        if ent[i]:
            e = i + 1; px = o[e]; j = e
            while j < n - 1 and not ex[j] and j - e < CAP:
                j += 1
            r = side * (c[j] / px - 1) - cost
            tr.append((F["t"][i], F["t"][j], side, px, c[j], r, j - e + 1)); i = j + 1
        else:
            i += 1
    return pd.DataFrame(tr, columns=["signal", "exit", "side", "entry_px", "exit_px", "ret", "days"])


def random_ctrl(F, T, side, cost, reps=200, seed=0):
    if not len(T):
        return np.nan
    rng = np.random.default_rng(seed); o, c = F["o"], F["c"]; n = len(c); w = []
    hold = T.days.to_numpy()
    for _ in range(reps):
        e = rng.integers(201, n - 25, len(hold)); j = e + hold - 1
        w.append((side * (c[j] / o[e] - 1) - cost > 0).mean())
    return float(np.mean(w))


def stats(T):
    if not len(T):
        return dict(n=0)
    r = T.ret; w, lo = r[r > 0], r[r <= 0]
    eq = r.cumsum(); dd = (eq - eq.cummax()).min()
    return dict(n=len(r), win=(r > 0).mean(), avg_win=w.mean() if len(w) else 0, avg_loss=lo.mean() if len(lo) else 0,
                worst=r.min(), pf=w.sum() / -lo.sum() if lo.sum() < 0 else np.inf, net=r.sum(), mean=r.mean(), maxdd=dd,
                days=T.days.mean())


def run():
    rows, alltr = [], []
    for sym in D.SYMS:
        d = D.daily(sym); d = d[d.split != "FWD"].reset_index(drop=True)
        F = feats(d); cost = D.COST[sym]
        for name, (b, s) in strategies(F).items():
            for side, (ent, ex) in ((1, b), (-1, s)):
                if not np.any(np.nan_to_num(ent.astype(float))):
                    continue
                T = simulate(F, ent, ex, side, cost); T["sym"] = sym; T["strategy"] = name
                T["period"] = np.where(T.signal < D.VAL_END, "DEV", "UNSEEN"); alltr.append(T)
                for per in ("DEV", "UNSEEN"):
                    t = T[T.period == per]
                    yrs = t.groupby(t.signal.dt.year).ret.sum()
                    rows.append(dict(sym=sym, side="BUY" if side > 0 else "SELL", strategy=name, period=per, **stats(t),
                                     random_win=random_ctrl(F, t, side, cost), yrs_pos=f"{(yrs > 0).sum()}/{len(yrs)}"))
    R = pd.DataFrame(rows); R.to_csv(OUT / "simple_results.csv", index=False)
    pd.concat(alltr).to_csv(OUT / "simple_trades.csv.gz", index=False)
    return R


if __name__ == "__main__":
    R = run()
    pd.set_option("display.width", 250)
    u = R[R.period == "UNSEEN"].copy()
    print(u.sort_values("win", ascending=False)[["sym", "side", "strategy", "n", "win", "random_win", "avg_win", "avg_loss", "worst", "pf", "net", "maxdd", "yrs_pos"]].round(3).head(40).to_string())
