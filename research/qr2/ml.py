"""QR-002 Phase 6 — meta-labeling: predict whether an existing setup signal succeeds (not the price).
Candidates: every non-overlapping signal of every pre-registered behaviour setup (research/qr2/behaviour.py), both sides, five
commodities, 15m / 1h / 4h, with the triple barrier +1R / -1R (ATR1 stop) / max holding (session end intraday, 24 / 20 candles
swing), net of costs. Label = net R > 0 (1:1 reward-risk, so a 70 % hit rate would be a real edge).
Features (known at the signal candle's close): trend on this / higher / daily timeframe, RSI, ADX, ATR and volume percentiles,
distance from VWAP / previous-day levels / 20-candle extremes, candle shape, previous-day move and OI, gap, time of day, day of
week, an HMM regime (3 states, daily returns + range, fitted on the training years only, causally filtered) and international
moves (COMEX / WTI last hour and last day, USDINR last day – only from Dec-2024, missing before).
Validation: expanding walk-forward by year (test 2024, 2025, 2026), training rows whose outcome ends within 2 days of the test
start are purged (embargo); within each training set the last 20 % (by time) is the calibration set (isotonic). No tuning on test.
python -m research.qr2.ml"""
import json
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

from research.qr import data as D, signals as SG
from research.qr2 import behaviour as B

warnings.filterwarnings("ignore")
OUT = Path(__file__).parent / "results"
RES = Path("/home/claude/rd/qr2")
THRESH = (0.55, 0.60, 0.65, 0.70, 0.75, 0.80, 0.85, 0.90)
IM = Path("/home/claude/rd/im")


def _features(sym, tf):
    f = SG.context(sym, tf)
    f = f[~f.time.duplicated() & (f.time.dt.hour >= 9)].reset_index(drop=True)
    o, h, l, c, v = (f[x].to_numpy(float) for x in ("open", "high", "low", "close", "volume"))
    a = f.atr.to_numpy(); rng = np.where(h - l > 0, h - l, np.nan)
    X = pd.DataFrame(index=f.index)
    X["trend_tf"] = np.sign(f.e20 - f.e50); X["trend_hi"] = np.sign(pd.Series(c).ewm(span=80).mean() - pd.Series(c).ewm(span=200).mean())
    X["trend_d"] = f.dtr; X["rsi"] = f.rsi; X["adx"] = f.adx; X["di"] = f.pdi - f.mdi
    X["atr_pct"] = pd.Series(a).rolling(200, min_periods=50).rank(pct=True)
    X["vol_pct"] = pd.Series(v).rolling(200, min_periods=50).rank(pct=True); X["volx"] = f.volx
    X["d_vwap"] = (c - f.vwap) / a; X["d_pdh"] = (c - f.pdh) / f.datr; X["d_pdl"] = (c - f.pdl) / f.datr
    X["d_hh20"] = (c - pd.Series(h).rolling(20).max().shift()) / a; X["d_ll20"] = (c - pd.Series(l).rolling(20).min().shift()) / a
    X["d_e20"] = (c - f.e20) / a; X["d_e50"] = (c - f.e50) / a
    X["body"] = (c - o) / rng; X["pos"] = (c - l) / rng; X["uw"] = (h - np.maximum(o, c)) / rng; X["lw"] = (np.minimum(o, c) - l) / rng
    X["rng_atr"] = (h - l) / a
    X["pd_move"] = (f.pdc - f.pdo) / f.datr; X["doi"] = f.doi
    X["oi_lb"] = (f.oilab == "LB").astype(float); X["oi_sb"] = (f.oilab == "SB").astype(float)
    X["gap"] = f.gap; X["tmin"] = f.tmin; X["dow"] = f.dow; X["ret5"] = (c - np.r_[np.full(5, np.nan), c[:-5]]) / a
    # international (ended before this candle's close; asof)
    end = f.time + pd.Timedelta(minutes=SG.MINS[tf])
    for nm in ({"GOLD": "COMEX_GOLD", "SILVER": "COMEX_SILVER", "CRUDEOIL": "WTI", "COPPER": "COMEX_COPPER"}.get(sym), "USDINR", "DXY"):
        if nm is None or not (IM / f"{nm}_60m.parquet").exists():
            continue
        d = pd.read_parquet(IM / f"{nm}_60m.parquet")
        d["end"] = (d.time + pd.Timedelta(hours=1)).dt.tz_convert("Asia/Kolkata").dt.tz_localize(None)
        d["r1"] = np.log(d.close / d.close.shift()); d["r24"] = np.log(d.close / d.close.shift(24))
        m = pd.merge_asof(pd.DataFrame({"end": end}).reset_index().sort_values("end"), d[["end", "r1", "r24"]].sort_values("end"),
                          on="end", direction="backward", tolerance=pd.Timedelta(hours=3)).set_index("index").sort_index()
        key = "intl" if nm not in ("USDINR", "DXY") else nm.lower()
        X[f"{key}_r1"] = m.r1.to_numpy(); X[f"{key}_r24"] = m.r24.to_numpy()
    return f, X


def _hmm_daily(sym):
    """daily observations for the HMM (previous session's return and range, so day d uses data up to d-1)."""
    d = D.series(sym, "1d").set_index("day")
    obs = pd.DataFrame({"r": np.log(d.close / d.close.shift()), "rg": np.log(d.high / d.low)}).shift(1).dropna()
    return obs


def _hmm_filter(model, Xo):
    """causal forward-filtered state probabilities (each row uses only rows up to itself)."""
    ll = model._compute_log_likelihood(Xo)
    A = model.transmat_; p = model.startprob_.copy(); out = np.zeros((len(Xo), model.n_components))
    for t in range(len(Xo)):
        pr = (p @ A) if t else p
        w = pr * np.exp(ll[t] - ll[t].max())
        p = w / w.sum(); out[t] = p
    return out


def build():
    T = pd.read_parquet(RES / "behaviour_trades.parquet")
    T = T[T.scheme == "ATR1|1R"].copy()
    rows = []
    for (sym, tf), g in T.groupby(["sym", "tf"]):
        f, X = _features(sym, tf)
        x = X.iloc[g.i.to_numpy()].reset_index(drop=True)
        rows.append(pd.concat([g.reset_index(drop=True), x], axis=1))
    C = pd.concat(rows, ignore_index=True)
    C["y"] = (C.R > 0).astype(int)
    C["year"] = pd.to_datetime(C.time).dt.year
    C.to_parquet(RES / "ml_candidates.parquet")
    print("candidates", len(C), C.groupby("year").size().to_dict(), "base win", round(C.y.mean(), 3))
    return C


def _models():
    from sklearn.linear_model import LogisticRegression
    from sklearn.ensemble import RandomForestClassifier
    from sklearn.pipeline import make_pipeline
    from sklearn.impute import SimpleImputer
    from sklearn.preprocessing import StandardScaler
    import lightgbm as lgb
    import xgboost as xgb
    from catboost import CatBoostClassifier
    return {
        "logreg": lambda: make_pipeline(SimpleImputer(strategy="median", add_indicator=True), StandardScaler(), LogisticRegression(C=0.1, max_iter=2000)),
        "random_forest": lambda: make_pipeline(SimpleImputer(strategy="median", add_indicator=True),
                                               RandomForestClassifier(n_estimators=300, min_samples_leaf=50, max_features=0.3, n_jobs=2, random_state=1)),
        "xgboost": lambda: xgb.XGBClassifier(n_estimators=300, max_depth=4, learning_rate=0.03, subsample=0.8, colsample_bytree=0.7,
                                             min_child_weight=20, n_jobs=2, random_state=1, verbosity=0),
        "lightgbm": lambda: lgb.LGBMClassifier(n_estimators=300, num_leaves=15, learning_rate=0.03, subsample=0.8, subsample_freq=1,
                                               colsample_bytree=0.7, min_child_samples=100, n_jobs=2, random_state=1, verbose=-1),
        "catboost": lambda: CatBoostClassifier(iterations=400, depth=4, learning_rate=0.05, verbose=0, random_seed=1, thread_count=2),
    }


FEATS_EXCL = {"sym", "tf", "setup", "side", "scheme", "chosen", "i", "time", "split", "R", "regime", "y", "year", "exit_time"}


def _design(C):
    X = C.drop(columns=[c for c in C.columns if c in FEATS_EXCL])
    X["side_num"] = C.side.astype(float)
    for col in ("sym", "tf", "setup"):
        X = pd.concat([X, pd.get_dummies(C[col], prefix=col, dtype=float)], axis=1)
    # side-relative versions of directional features (a BUY and a SELL see the same thing from their own side)
    for k in ("trend_tf", "trend_hi", "trend_d", "di", "d_vwap", "d_e20", "d_e50", "body", "pd_move", "gap", "ret5", "intl_r1", "intl_r24", "usdinr_r24", "dxy_r24"):
        if k in X:
            X[k + "_side"] = X[k] * C.side.to_numpy()
    return X.astype(float)


def _hmm_features(C, train_end):
    from hmmlearn.hmm import GaussianHMM
    out = np.full((len(C), 3), np.nan)
    for sym in C.sym.unique():
        obs = _hmm_daily(sym)
        tr = obs[obs.index < train_end]
        mu, sd = tr.mean(), tr.std()                              # scaled with TRAINING statistics only, outliers clipped
        obs = ((obs - mu) / sd).clip(-5, 5); tr = obs[obs.index < train_end]
        m = GaussianHMM(n_components=3, covariance_type="diag", n_iter=200, random_state=3, min_covar=1e-3).fit(tr.to_numpy())
        order = np.argsort(m.means_[:, 0])                       # state 0 = lowest mean return ... 2 = highest
        P = pd.DataFrame(_hmm_filter(m, obs.to_numpy())[:, order], index=obs.index)
        sel = (C.sym == sym).to_numpy()
        days = pd.to_datetime(C.time[sel]).dt.normalize()
        out[sel] = P.reindex(days).to_numpy()
    return out


def walk_forward():
    from sklearn.isotonic import IsotonicRegression
    C = pd.read_parquet(RES / "ml_candidates.parquet").sort_values("time").reset_index(drop=True)
    C["exit_time"] = pd.to_datetime(C.time) + pd.to_timedelta(np.where(C.tf == "15m", 1, np.where(C.tf == "1h", 3, 6)), unit="D")
    Xall = _design(C)
    preds = []
    for test_year in (2024, 2025, 2026):
        t0 = pd.Timestamp(f"{test_year}-01-01"); t1 = pd.Timestamp(f"{test_year + 1}-01-01")
        tr = (C.exit_time < t0 - pd.Timedelta(days=2)).to_numpy()                # purge + embargo
        te = ((pd.to_datetime(C.time) >= t0) & (pd.to_datetime(C.time) < t1)).to_numpy()
        if test_year == 2026:
            te = te & (pd.to_datetime(C.time) < D.TEST_END).to_numpy()            # forward period kept apart
        hm = _hmm_features(C, t0)
        X = Xall.copy(); X[["hmm0", "hmm1", "hmm2"]] = hm
        itr = np.flatnonzero(tr); cut = itr[int(0.8 * len(itr))]
        fit_i, cal_i = itr[itr < cut], itr[itr >= cut]
        for name, mk in _models().items():
            mdl = mk(); mdl.fit(X.iloc[fit_i], C.y.iloc[fit_i])
            iso = IsotonicRegression(out_of_bounds="clip", y_min=0, y_max=1).fit(mdl.predict_proba(X.iloc[cal_i])[:, 1], C.y.iloc[cal_i])
            p = iso.predict(mdl.predict_proba(X.iloc[np.flatnonzero(te)])[:, 1])
            preds.append(pd.DataFrame(dict(row=np.flatnonzero(te), model=name, year=test_year, p=p)))
            print(f"[ml] {test_year} {name} fitted on {len(fit_i)} / calibrated on {len(cal_i)} / tested on {te.sum()}", flush=True)
    P = pd.concat(preds, ignore_index=True)
    P = P.merge(C[["sym", "tf", "setup", "side", "time", "R", "y", "trend_d"]].reset_index().rename(columns={"index": "row"}), on="row")
    P.to_parquet(RES / "ml_predictions.parquet")
    return P


def _wilson(k, n, z=1.96):
    if n == 0:
        return np.nan, np.nan
    p = k / n; d = 1 + z * z / n; c = p + z * z / (2 * n); s = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (c - s) / d, (c + s) / d


def _stats(R):
    R = np.asarray(R, float)
    if not len(R):
        return dict(n=0)
    eq = np.cumsum(R); dd = float(np.max(np.maximum.accumulate(np.r_[0, eq]) - np.r_[0, eq]))
    lo, hi = _wilson(int((R > 0).sum()), len(R))
    return dict(n=len(R), win=float((R > 0).mean()), win_lo=lo, win_hi=hi, meanR=float(R.mean()),
                pf=float(R[R > 0].sum() / -R[R <= 0].sum()) if (R <= 0).any() and R[R <= 0].sum() < 0 else np.nan, maxdd=dd)


def report():
    P = pd.read_parquet(RES / "ml_predictions.parquet").sort_values("time")
    rng = np.random.default_rng(9)
    rows, cal = [], []
    for (year, model), g in P.groupby(["year", "model"]):
        base = _stats(g.R)
        rows.append(dict(year=year, model=model, threshold="all signals", rejected=0.0, **base, brier=np.nan, rand_mean=np.nan, rand_p=np.nan))
        brier = float(np.mean((g.p - g.y) ** 2))
        for th in THRESH:
            acc = g[g.p >= th]
            s = _stats(acc.R)
            if s["n"]:
                rm = np.array([g.R.to_numpy()[rng.choice(len(g), s["n"], replace=False)].mean() for _ in range(500)])
                s["rand_mean"] = float(rm.mean()); s["rand_p"] = float((rm >= s["meanR"]).mean())
                s["mean_pred_p"] = float(acc.p.mean())
            rows.append(dict(year=year, model=model, threshold=th, rejected=1 - len(acc) / len(g), brier=brier, **s))
        g = g.assign(bin=pd.cut(g.p, [0, .4, .5, .55, .6, .65, .7, .75, .8, 1.0]))
        for b, x in g.groupby("bin", observed=True):
            cal.append(dict(year=year, model=model, bin=str(b), n=len(x), mean_pred=float(x.p.mean()), observed_win=float(x.y.mean())))
    # simple-rule comparison: only signals with the daily trend on the trade's side
    for year, g in P[P.model == "logreg"].groupby("year"):
        s = _stats(g[g.trend_d * g.side > 0].R)
        rows.append(dict(year=year, model="simple rule: with daily trend", threshold="rule",
                         rejected=1 - s.get("n", 0) / len(g), **s))
    Rp = pd.DataFrame(rows); Rp.to_csv(OUT / "ml_thresholds.csv", index=False)
    Cb = pd.DataFrame(cal); Cb.to_csv(OUT / "ml_calibration.csv", index=False)
    print(Rp[Rp.year == 2026].round(3).to_string())
    return Rp


if __name__ == "__main__":
    import sys
    for p in sys.argv[1:] or ["build", "walk_forward", "report"]:
        globals()[p]()
