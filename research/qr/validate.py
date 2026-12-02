"""Validation protocol (fixed before looking at VAL / TEST):
 1 TRAIN gate: trades >= 40 (swing) / 60 (intraday), mean R > 0, profit factor >= 1.2
 2 multiple testing: Benjamini-Hochberg FDR q = 0.10 over EVERY candidate evaluated (those below the trade minimum count
   as p = 1). p from a one-sided t-test of mean R > 0 (variance from the win / loss two-point approximation – screening only)
 3 VAL (2025) gate: trades >= 15, mean R > 0, profit factor >= 1.1, win rate not more than 10 points below TRAIN
 4 parameter stability: >= 50 % of the same family's other parameter values (same sym / tf / side / filters / exit) have
   TRAIN mean R > 0 (families with one parameter value pass)
 5 finalists: at most 25 per commodity x side (best TRAIN+VAL t-stat, distinct signal+filters), then TEST (2026) ONCE and
   FWD (4-Nov..2-Dec-2026, genuinely unseen) – reported, never used to choose.
Per finalist (trade level, OOS = VAL+TEST): Wilson 95 % CI of win rate, monthly block-bootstrap CI of mean R, profit factor,
max drawdown, Monte Carlo (1,000 reshuffles) 95th-percentile drawdown, max losing streak, trades / month, yearly R, matched
random-entry benchmark (same commodity / timeframe / side / exit / trade count per split, 500 draws), regime breakdown.
Every tier also requires beating the matched random benchmark (p <= 0.05). Tiers on OOS: A win >= 70 %, RR >= 1, PF >= 1.5, mean >= +0.20R, >= 100 OOS trades · B win 60-70 %, RR >= 1, mean > 0 ·
C win < 60 %, mean > 0 (robust)."""
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats as sst

from research.qr import exits as X
from research.qr import filters as FL
from research.qr import screen as SC
from research.qr import signals as SG

RES = Path("/home/claude/rd/qr")
INTRA = SG.INTRA


def load_all():
    parts = []
    for p in sorted((RES / "screen").glob("*.parquet")):
        d = pd.read_parquet(p)
        for c in ("sym", "tf", "signal", "family", "group", "scheme", "filters"):
            d[c] = d[c].astype(str)
        parts.append(d)
    return pd.concat(parts, ignore_index=True)


def _stats(d, sp):
    n = d[f"{sp}_n"].clip(lower=0); w = d[f"{sp}_w"]
    mean = d[f"{sp}_sumR"] / n.where(n > 0)
    pf = d[f"{sp}_sumW"] / (-d[f"{sp}_sumL"]).where(d[f"{sp}_sumL"] < 0)
    p = w / n.where(n > 0)
    mw = d[f"{sp}_sumW"] / w.where(w > 0); ml = d[f"{sp}_sumL"] / (n - w).where(n - w > 0)
    sd = np.sqrt((p * (1 - p)).clip(lower=1e-9)) * (mw.fillna(0) - ml.fillna(0)).abs()
    t = mean / (sd / np.sqrt(n.where(n > 1)))
    return mean, pf, p, t


def _gate_file(d):
    """per-file gates (one commodity x timeframe holds every member of a stability group). Returns (all p-values, kept rows)."""
    for sp in ("TRAIN", "VAL", "TEST", "FWD"):
        mean, pf, w, t = _stats(d, sp)
        d[f"{sp}_mean"], d[f"{sp}_pf"], d[f"{sp}_win"], d[f"{sp}_t"] = (x.astype(np.float32) for x in (mean, pf, w, t))
    intr = d.tf.astype(str).isin(list(INTRA))
    nmin = np.where(intr, 60, 40)
    g1 = (d.TRAIN_n >= nmin) & (d.TRAIN_mean > 0) & (d.TRAIN_pf >= 1.2)
    pval = np.where(d.TRAIN_n >= nmin, sst.t.sf(d.TRAIN_t.fillna(0).to_numpy(float), np.maximum(d.TRAIN_n.to_numpy(float) - 1, 1)), 1.0)
    d["p_train"] = pval.astype(np.float32)
    key = ["side", "family", "filters", "scheme"]
    pos = d.TRAIN_mean.gt(0).groupby([d[k] for k in key], observed=True).transform("sum")
    cnt = d.TRAIN_mean.groupby([d[k] for k in key], observed=True).transform("size")
    d["stab"] = np.where(cnt > 1, (pos - d.TRAIN_mean.gt(0)) / (cnt - 1).clip(lower=1), 1.0).astype(np.float32)
    keep = d[g1].copy()
    for c in ("sym", "tf", "signal", "family", "group", "scheme", "filters"):
        keep[c] = keep[c].astype(str)
    return pval, keep


def gates(_unused=None):
    pv, kept = [], []
    for p in sorted((RES / "screen").glob("*.parquet")):
        a, k = _gate_file(pd.read_parquet(p))
        pv.append(a.astype(np.float32)); kept.append(k)
    pval = np.sort(np.concatenate(pv)); m = len(pval)
    ok = pval <= 0.10 * np.arange(1, m + 1) / m
    thr = float(pval[np.max(np.nonzero(ok)[0])]) if ok.any() else -1.0
    d = pd.concat(kept, ignore_index=True)
    d["fdr"] = d.p_train <= thr
    d["g_train"] = True
    d["g_val"] = (d.VAL_n >= 15) & (d.VAL_mean > 0) & (d.VAL_pf >= 1.1) & (d.VAL_win >= d.TRAIN_win - 0.10)
    d["g_stab"] = d.stab >= 0.5
    d.attrs["n_all"] = m; d.attrs["fdr_p"] = thr
    return d


def finalists(d, per=25):
    c = d[d.g_train & d.fdr & d.g_val & d.g_stab].copy()
    nt = c.TRAIN_n + c.VAL_n
    c["comb_mean"] = (c.TRAIN_sumR + c.VAL_sumR) / nt
    c["comb_t"] = c.TRAIN_t + c.VAL_t
    c["nf"] = c.filters.fillna("").map(lambda x: 0 if not x else x.count("+") + 1)
    # identical trades (a filter that removes nothing) -> keep the simplest version
    c = c.sort_values(["nf"]).drop_duplicates(["sym", "side", "tf", "signal", "scheme", "TRAIN_n", "TRAIN_sumR", "VAL_n", "VAL_sumR"])
    c = c.sort_values("comb_t", ascending=False)
    c = c.drop_duplicates(["sym", "side", "tf", "signal", "filters"])
    return c.groupby(["sym", "side"]).head(per)


def wilson(w, n, z=1.96):
    if n == 0:
        return (np.nan, np.nan)
    p = w / n; den = 1 + z * z / n; ctr = (p + z * z / (2 * n)) / den; hw = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return ctr - hw, ctr + hw


_CACHE = {}


def _ctx(sym, tf, sd):
    k = (sym, tf, sd)
    if k not in _CACHE:
        _CACHE.clear()
        f = SG.context(sym, tf)
        sigs = {nm: (bm, sm) for nm, fam, g, bm, sm in SG.build(f, sym)}
        _CACHE[k] = (f, sigs, FL.build(f), X.outcomes(f, sym, tf in INTRA, SC.MAXH.get(tf, 0), sides=(sd,)))
    return _CACHE[k]


def detail(row, rng=None):
    """trade-level statistics of one candidate (recomputes its signal / filter mask and outcomes)."""
    rng = rng or np.random.default_rng(7)
    sym, tf, sd = row.sym, row.tf, int(row.side)
    f, sigs, F, oc = _ctx(sym, tf, sd)
    m = sigs[row.signal][0 if sd > 0 else 1].copy()
    for fn in [x for x in str(row.filters).split("+") if x and x != "nan"]:
        m &= F[fn][1] if sd > 0 else F[fn][2]
    R, Xx = oc[sd]; s = SC.SCH.index(row.scheme)
    idx, rr = X.trades(m, R[s], Xx[s])
    tt = f.time.to_numpy()[idx]; sp = f.split.to_numpy()[idx]
    T = pd.DataFrame({"time": tt, "split": sp, "R": rr, "exit_i": Xx[s][idx]})
    # regimes at entry (known before entry)
    ad = f.adx.to_numpy()[idx]; dtr = f.dtr.to_numpy()[idx]
    a = f.atr.to_numpy(); ar = (a / pd.Series(a).rolling(100, min_periods=50).median().to_numpy())[idx]
    ar5 = (a / pd.Series(a).shift(5).to_numpy())[idx]; gp = f.gap.to_numpy()[idx]
    T["regime"] = np.select([(dtr == 1) & (ad >= 25), (dtr == -1) & (ad >= 25), (ad >= 20) & (ad < 25), ad < 20], ["strong bull", "strong bear", "weak trend", "sideways"], "other")
    T["vol"] = np.where(ar > 1.2, "high vol", np.where(ar < 0.8, "low vol", "normal vol"))
    T["volchg"] = np.where(ar5 > 1.15, "expanding", np.where(ar5 < 0.85, "compressing", "steady"))
    T["gapday"] = np.where(gp >= 0.2, "gap up", np.where(gp <= -0.2, "gap down", "no gap"))
    # random benchmark: same exit scheme, same trade count per split, random eligible bars
    valid = ~np.isnan(R[s])
    bench = []
    for _ in range(500):
        tot = []
        for spn, g in T.groupby("split"):
            pool = np.flatnonzero(valid & (f.split.to_numpy() == spn))
            if len(pool) == 0:
                continue
            pick = rng.choice(pool, size=min(len(g), len(pool)), replace=False)
            tot.extend(R[s][pick])
        bench.append(np.mean(tot) if tot else np.nan)
    return T, np.array(bench)


def summarize(T, bench, rr_scheme):
    out = {}
    for nm, g in (("TRAIN", T[T.split == "TRAIN"]), ("VAL", T[T.split == "VAL"]), ("TEST", T[T.split == "TEST"]),
                  ("OOS", T[T.split.isin(["VAL", "TEST"])]), ("FWD", T[T.split == "FWD"])):
        n = len(g); w = int((g.R > 0).sum())
        lo, hi = wilson(w, n)
        wins, losses = g.R[g.R > 0], g.R[g.R <= 0]
        eq = g.R.cumsum().to_numpy(); dd = float(np.max(np.maximum.accumulate(np.r_[0, eq]) - np.r_[0, eq])) if n else np.nan
        streak = 0; mx = 0
        for r in g.R:
            streak = streak + 1 if r <= 0 else 0; mx = max(mx, streak)
        o = dict(n=n, win=w / n if n else np.nan, win_lo=lo, win_hi=hi, mean=g.R.mean() if n else np.nan,
                 avg_win=wins.mean() if len(wins) else np.nan, avg_loss=losses.mean() if len(losses) else np.nan,
                 pf=wins.sum() / -losses.sum() if losses.sum() < 0 else np.nan, maxdd=dd, maxstreak=mx)
        if nm == "OOS" and n >= 5:
            mon = g.groupby(pd.to_datetime(g.time).dt.to_period("M")).R.apply(list)
            boots = []
            rng = np.random.default_rng(3)
            for _ in range(1000):
                pick = rng.integers(0, len(mon), len(mon))
                xs = [r for k in pick for r in mon.iloc[k]]
                boots.append(np.mean(xs))
            o["mean_lo"], o["mean_hi"] = np.percentile(boots, [2.5, 97.5])
            mc = []
            for _ in range(1000):
                e = np.cumsum(rng.permutation(g.R.to_numpy())); mc.append(np.max(np.maximum.accumulate(np.r_[0, e]) - np.r_[0, e]))
            o["mc_dd95"] = float(np.percentile(mc, 95))
            months = max(1, (pd.to_datetime(g.time).max() - pd.to_datetime(g.time).min()).days / 30.4)
            o["per_month"] = n / months
            o["pct_months_pos"] = float((g.groupby(pd.to_datetime(g.time).dt.to_period("M")).R.sum() > 0).mean())
        out[nm] = o
    out["years"] = T.groupby(pd.to_datetime(T.time).dt.year).R.agg(["size", "mean", "sum"]).round(3).to_dict("index")
    oos = T[T.split.isin(["VAL", "TEST"])]
    out["regime"] = {c: oos.groupby(c).R.agg(["size", "mean"]).round(3).to_dict("index") for c in ("regime", "vol", "volchg", "gapday")}
    tr_all = T.R.mean()
    out["bench_mean"] = float(np.nanmean(bench)); out["bench_p"] = float((bench >= tr_all).mean())
    rr = rr_scheme.split("|")[1]
    out["rr"] = float(rr[:-1]) if rr.endswith("R") else None
    o = out["OOS"]
    tier = None
    if o["n"] and o["mean"] > 0 and out["bench_p"] <= 0.05:
        rr_ok = out["rr"] is None or out["rr"] >= 1
        if o["win"] >= 0.70 and rr_ok and (o["pf"] or 0) >= 1.5 and o["mean"] >= 0.20 and o["n"] >= 100:
            tier = "A"
        elif 0.60 <= o["win"] < 0.70 and rr_ok:
            tier = "B"
        elif o.get("mean_lo", -1) > 0:
            tier = "C"
    out["tier"] = tier
    return out


def main():
    d = gates()
    n_all = d.attrs["n_all"]
    summ = dict(candidates=n_all, fdr_p_threshold=d.attrs["fdr_p"], train_gate=int(d.g_train.sum()), fdr=int((d.g_train & d.fdr).sum()),
                val_gate=int((d.g_train & d.fdr & d.g_val).sum()), stable=int((d.g_train & d.fdr & d.g_val & d.g_stab).sum()))
    print(summ)
    fin = finalists(d)
    fin.to_parquet(RES / "finalists.parquet")
    cc = []
    for p in sorted((RES / "screen").glob("*.parquet")):
        x = pd.read_parquet(p, columns=["sym", "tf", "side", "stage"])
        cc.append(x.groupby(["sym", "tf", "side", "stage"], observed=True).size().rename("candidates").reset_index())
    pd.concat(cc).to_csv(RES / "candidate_counts.csv", index=False)
    rows = []
    fin = fin.sort_values(["sym", "tf", "side"]).reset_index(drop=True)
    for k, row in enumerate(fin.itertuples()):
        T, bench = detail(row)
        s = summarize(T, bench, row.scheme)
        T.assign(sym=row.sym, tf=row.tf, side=row.side, signal=row.signal, filters=row.filters, scheme=row.scheme).to_parquet(RES / f"trades_{k:03d}.parquet")
        rows.append(dict(id=k, sym=row.sym, side="BUY" if row.side > 0 else "SELL", tf=row.tf, family=row.family, signal=row.signal,
                         filters=row.filters, scheme=row.scheme, stab=row.stab, p_train=row.p_train, **{f"{a}_{b}": v for a in ("TRAIN", "VAL", "TEST", "OOS", "FWD") for b, v in s[a].items()},
                         years=json.dumps(s["years"], default=str), regime=json.dumps(s["regime"], default=str), bench_mean=s["bench_mean"],
                         bench_p=s["bench_p"], rr=s["rr"], tier=s["tier"]))
        if k % 10 == 0:
            print(k, len(fin), flush=True)
    R_ = pd.DataFrame(rows)
    R_.to_csv(RES / "finalists_detail.csv", index=False)
    json.dump(summ, open(RES / "funnel.json", "w"))
    print(R_.groupby(["sym", "side"]).size())
    print(R_.tier.value_counts(dropna=False))


if __name__ == "__main__":
    main()
