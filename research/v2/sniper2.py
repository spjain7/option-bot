"""V2 SNIPER part 2 – what each of the 8 confirmations is worth, and whether re-weighting (or a model) finds an edge.

For each group (MCX / IDX / STK) x timeframe x side, on every eligible bar (cost <= 0.30 R, after the first 15 minutes,
> 60 minutes left):
  1. factor lift: hit rate (1R target, 1R stop) with the factor minus without it, TRAIN / VAL / TEST
  2. joint contribution: logistic regression of the 1R hit on the 8 factors, TRAIN only (coefficients = optimised weights)
  3. models fitted on TRAIN only, all on information known at the bar's close:
       W  re-weighted 100-point score (logistic coefficients on the 8 factors)
       LR logistic regression on the 20 continuous features (+ hour)
       GB LightGBM (shallow: 15 leaves, 200 trees, learning rate 0.05) on the same features
     each model's probability is calibrated on VAL (isotonic); thresholds = the top 20 / 10 / 5 / 2 % of TRAIN scores;
     trades = first bar per instrument and session above the threshold; reported on VAL and TEST, and for IDX also on
     Mar-2023 -> Dec-2026 (TEST2, Angel futures; that period was used once before, for the V2 family test).
  4. per regime (daily trend up / down x today's range so far below / above 0.6 daily ATR) and per instrument:
     the re-weighted score fitted inside the cell, judged on TEST.
Every result is net of costs; expectancy uses the 1R target.  python -m research.v2.sniper2 GROUP TFS TAG"""
import glob
import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression

from research.v2 import sniper as SN, discover as DS, events as EV

warnings.filterwarnings("ignore")
OUT = Path(__file__).parent / "results"
FAC = list(SN.W0)
CONT = ["x_pdl", "x_pwl", "x_orl", "x_pdh", "x_pwh", "x_orh", "sweep_pdl", "sweep_pdh", "body", "dnw", "upw", "rvol", "day_rng",
        "comp6", "dtrend", "tod"]
TOPQ = [0.20, 0.10, 0.05, 0.02]


def X_of(E, cols):
    X = E[cols].astype("float32").to_numpy()
    X = np.where(np.isfinite(X), X, np.nan)
    return np.clip(np.nan_to_num(X, nan=0.0), -20, 20)


def first_day(E, m):
    i = np.flatnonzero(m)
    if not len(i):
        return i
    gid = E.sym.to_numpy()[i] + "|" + E.day.astype(str).to_numpy()[i]
    return i[np.r_[True, gid[1:] != gid[:-1]]]


def res(E, idx, per):
    T = E.iloc[idx]; T = T[T.per == per]
    if not len(T):
        return dict(n=0)
    r = T["R1.0"].to_numpy(); w, l = r[r > 0], r[r <= 0]
    eq = np.cumsum(r)
    return dict(n=len(T), hit=float(T["hit1.0"].mean()), exp=float(r.mean()), exp2x=float((r - T.cost_r.to_numpy()).mean()),
                pf=float(w.sum() / -l.sum()) if l.sum() < 0 else np.inf, dd=float((np.maximum.accumulate(np.r_[0, eq])[1:] - eq).max()),
                per_month=len(T) / max(1, (T.time.max() - T.time.min()).days / 30.4))


def fit_models(E, tr, va):
    y = E["hit1.0"].to_numpy().astype(int)
    out = {}
    F = E[["f_" + k for k in FAC]].to_numpy().astype(float)
    lr = LogisticRegression(max_iter=500).fit(F[tr], y[tr])
    out["W"] = (lr.predict_proba(F)[:, 1], dict(zip(FAC, lr.coef_[0])))
    Xc = X_of(E, CONT)
    lr2 = LogisticRegression(max_iter=1000, C=0.5).fit(Xc[tr], y[tr])
    out["LR"] = (lr2.predict_proba(Xc)[:, 1], None)
    try:
        import lightgbm as lgb
        gb = lgb.LGBMClassifier(n_estimators=200, num_leaves=15, learning_rate=0.05, min_child_samples=200, subsample=0.8,
                                subsample_freq=1, colsample_bytree=0.8, verbose=-1).fit(Xc[tr], y[tr])
        out["GB"] = (gb.predict_proba(Xc)[:, 1], None)
    except Exception as e:
        print("lightgbm skipped", e)
    cal = {}
    for k, (p, _) in out.items():                        # isotonic calibration on VAL
        iso = IsotonicRegression(out_of_bounds="clip").fit(p[va], y[va]); cal[k] = iso.predict(p)
    return out, cal


def run(groups, tfs, tag):
    lift, coef, mod, cal_rows, reg_rows = [], [], [], [], []
    for g in groups:
        for tf in tfs:
            for side in (1, -1):
                S = "BUY" if side > 0 else "SELL"
                E = SN.load(g, tf, side)
                if g == "IDX":
                    fs = sorted(glob.glob(str(EV.RD / f"ev2_*_{tf}.parquet")))
                    E2 = SN.load(g, tf, side, files=fs); E = pd.concat([E, E2], ignore_index=True)
                el = (E.cost_ok & (E.tod * EV.TF_MIN[tf] >= SN.MIN_SES) & (E.bars_left_min > SN.CLOSE_SES)).to_numpy()
                E = E[el].reset_index(drop=True)
                per = E.per.to_numpy(); tr, va = per == "TRAIN", per == "VAL"
                y = E["hit1.0"].to_numpy()
                for k in FAC:
                    f = E["f_" + k].to_numpy()
                    for p in ("TRAIN", "VAL", "TEST", "TEST2"):
                        m = per == p
                        if m.sum() and f[m].any() and (~f[m]).any():
                            lift.append(dict(group=g, tf=tf, side=S, factor=k, period=p, share=float(f[m].mean()),
                                             hit_with=float(y[m & f].mean()), hit_without=float(y[m & ~f].mean()),
                                             lift=float(y[m & f].mean() - y[m & ~f].mean())))
                M, C = fit_models(E, tr, va)
                coef.append(dict(group=g, tf=tf, side=S, **{k: round(v, 3) for k, v in M["W"][1].items()}))
                for name, (p, _) in M.items():
                    pc = C[name]
                    for q in TOPQ:
                        thr = np.quantile(p[tr], 1 - q)
                        idx = first_day(E, p >= thr)
                        for pp in ("VAL", "TEST", "TEST2"):
                            r = res(E, idx, pp)
                            if r.get("n"):
                                mod.append(dict(group=g, tf=tf, side=S, model=name, top=q, period=pp, **r))
                    # calibration: VAL-calibrated probability deciles vs TEST outcome
                    for pp in ("TEST", "TEST2"):
                        m = per == pp
                        if m.sum() > 1000:
                            d = pd.DataFrame(dict(pc=pc[m], y=y[m]))
                            d["bin"] = pd.qcut(d.pc, 10, duplicates="drop")
                            for b_, x in d.groupby("bin", observed=True):
                                cal_rows.append(dict(group=g, tf=tf, side=S, model=name, period=pp, pred=float(x.pc.mean()), actual=float(x.y.mean()), n=len(x)))
                # original score in the same frame, for a like-for-like comparison
                for t in (70, 85, 95):
                    idx = first_day(E, E.score.to_numpy() >= t)
                    for pp in ("VAL", "TEST", "TEST2"):
                        r = res(E, idx, pp)
                        if r.get("n"):
                            mod.append(dict(group=g, tf=tf, side=S, model=f"ORIG>={t}", top=np.nan, period=pp, **r))
                rnd = first_day(E, np.ones(len(E), bool))
                for pp in ("VAL", "TEST", "TEST2"):
                    r = res(E, rnd, pp)
                    if r.get("n"):
                        mod.append(dict(group=g, tf=tf, side=S, model="random", top=np.nan, period=pp, **r))
                # regimes and instruments: re-weighted score fitted inside each cell (TRAIN), top 10 %, TEST
                E["regime"] = np.where(E.dtrend == 1, "up", "down") + "/" + np.where(E.day_rng <= 0.6, "quiet", "active")
                for col in ("regime", "sym"):
                    for cell, d in E.groupby(col):
                        p_ = d.per.to_numpy()
                        if (p_ == "TRAIN").sum() < 3000 or (p_ == "TEST").sum() < 500:
                            continue
                        Fm = d[["f_" + k for k in FAC]].to_numpy().astype(float)
                        lr = LogisticRegression(max_iter=300).fit(Fm[p_ == "TRAIN"], d["hit1.0"].to_numpy()[p_ == "TRAIN"].astype(int))
                        pr = lr.predict_proba(Fm)[:, 1]; thr = np.quantile(pr[p_ == "TRAIN"], 0.9)
                        dd = d.reset_index(drop=True); idx = first_day(dd, pr >= thr)
                        rb = first_day(dd, np.ones(len(dd), bool))
                        for pp in ("VAL", "TEST", "TEST2"):
                            r = res(dd, idx, pp); rr = res(dd, rb, pp)
                            if r.get("n"):
                                reg_rows.append(dict(group=g, tf=tf, side=S, by=col, cell=cell, period=pp, **r, base_hit=rr.get("hit"), base_exp=rr.get("exp")))
                print(g, tf, S, len(E), flush=True)
    for nm, rows in (("lift", lift), ("coef", coef), ("models", mod), ("calib", cal_rows), ("cells", reg_rows)):
        pd.DataFrame(rows).to_csv(OUT / f"sniper2_{nm}_{tag}.csv", index=False)


if __name__ == "__main__":
    a = sys.argv[1:]
    run(tuple(a[0].split(",")), tuple(a[1].split(",")), a[2])
