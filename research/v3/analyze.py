"""V3 analysis of the setup-first trades (research/v3/setups.py).

Periods: NSE (1-minute era) TRAIN 2008/13-2018 | VAL 2019-2020 | TEST 2021-Feb-2023 (looked at in V2 -> "previously inspected");
         MCX (3-minute 2023-26)  TRAIN -> Jun-2025 | VAL Jul-2025 -> Feb-2026 | TEST Mar -> Nov-2026 (2026 seen in QR-010).
Strategy = group (MCX / IDX / STK, pooled over its instruments) x setup x variant x side x entry mode x target k.
  net R per trade: target hit -> k, stopped -> -1, neither -> close-out (clipped to [-1, k]); minus round-trip cost in R.
  break-even accuracy (binary approximation) = (1 + cost) / (1 + k) with the median cost of the strategy's trades.
Selection: TRAIN n >= 150, expectancy > 0; VAL: one-sided binomial of the hit rate against the strategy's own break-even
accuracy, Benjamini-Hochberg over every strategy that passed TRAIN, q < 0.10, and VAL expectancy > 0. TEST is reported once.
Date-clustered bootstrap CI (TEST). Accuracy bands for the leaderboard: 90+, 85-90, 80-85, 75-80, 70-75, 65-70 % (TEST hit).
  python -m research.v3.analyze -> results/v3_*.csv"""
import glob
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats as SPS

RD = Path("/home/claude/rd/v3"); OUT = Path(__file__).resolve().parents[1] / "v2" / "results"
MCX = ["GOLD", "SILVER", "CRUDEOIL", "NATURALGAS", "COPPER", "ZINC", "ALUMINIUM"]
KS = [0.25, 0.33, 0.5, 0.75, 1.0, 1.5, 2.0]
RNG = np.random.default_rng(9)


def load():
    T = pd.concat([pd.read_parquet(f) for f in glob.glob(str(RD / "tr_*.parquet"))], ignore_index=True)
    T["group"] = np.where(T.sym.isin(MCX), "MCX", np.where(T.sym.isin(["NIFTY", "BANKNIFTY"]), "IDX", "STK"))
    t = pd.to_datetime(T.sig_time)
    T["per"] = np.where(T.group == "MCX", np.select([t < "2025-07-01", t < "2026-03-01"], ["TRAIN", "VAL"], "TEST"),
                        np.select([t < "2019-01-01", t < "2021-01-01"], ["TRAIN", "VAL"], "TEST"))
    T["vfam"] = T.variant.str.replace(r"#\d", "", regex=True); T["nth"] = T.variant.str.extract(r"#(\d)").fillna("1")
    T["sideS"] = np.where(T.side > 0, "BUY", "SELL")
    for k in KS:
        hit = T[f"hit{k}"] == 1
        T[f"R{k}"] = np.where(hit, k, np.where(T.stopped, -1.0, T.close_r.clip(-1, k))) - T.cost_r
    return T


def boot(d, col, B=2000):
    g = d.groupby("day")[col].agg(["sum", "count"]).to_numpy()
    if len(g) < 10:
        return np.nan, np.nan
    i = RNG.integers(0, len(g), (B, len(g))); s = g[i, 0].sum(1) / g[i, 1].sum(1)
    return float(np.quantile(s, .025)), float(np.quantile(s, .975))


def metr(d, k):
    r = d[f"R{k}"].to_numpy(); w = d[f"hit{k}"].to_numpy()
    if not len(r):
        return dict(n=0)
    wn, ls = r[r > 0], r[r <= 0]; eq = np.cumsum(r); st = cur = 0
    for x in r <= 0:
        cur = cur + 1 if x else 0; st = max(st, cur)
    months = max(1.0, (pd.Timestamp(d.sig_time.max()) - pd.Timestamp(d.sig_time.min())).days / 30.4)
    c = float(d.cost_r.median())
    return dict(n=len(r), per_month=len(r) / months, hit=float(w.mean()), profitable=float((r > 0).mean()), exp=float(r.mean()),
                exp2x=float((r - d.cost_r.to_numpy()).mean()), pf=float(wn.sum() / -ls.sum()) if ls.sum() < 0 else np.inf,
                dd=float((np.maximum.accumulate(np.r_[0, eq])[1:] - eq).max()), streak=st, avg_win=float(wn.mean()) if len(wn) else np.nan,
                avg_loss=float(ls.mean()) if len(ls) else np.nan, cost_med=c, be=(1 + c) / (1 + k))


KEY = ["group", "setup", "vfam", "nth", "sideS", "mode"]


def strategies(T):
    rows = []
    for key, d in T.groupby(KEY):
        d = d.sort_values("sig_time")
        for k in KS:
            r = dict(zip(KEY, key)); r["k"] = k
            for p in ("TRAIN", "VAL", "TEST"):
                for a, v in metr(d[d.per == p], k).items():
                    r[f"{p}_{a}"] = v
            rows.append(r)
    S = pd.DataFrame(rows)
    ok = (S.TRAIN_n >= 150) & (S.TRAIN_exp > 0)
    S["passed_train"] = ok
    p = np.ones(len(S))
    for i in np.flatnonzero(ok.to_numpy()):
        n = S.VAL_n.iat[i]
        if n and n >= 30:
            p[i] = SPS.binomtest(int(round(S.VAL_hit.iat[i] * n)), int(n), min(max(S.VAL_be.iat[i], 1e-6), 1 - 1e-6), alternative="greater").pvalue
    S["p_val"] = p
    m = ok.to_numpy(); q = np.ones(len(S)); pm = p[m]; o = np.argsort(pm); nn = len(pm)
    if nn:
        qq = np.empty(nn); qq[o] = np.minimum.accumulate((pm[o] * nn / np.arange(1, nn + 1))[::-1])[::-1]; q[m] = np.minimum(qq, 1)
    S["q_val"] = q
    S["survived"] = ok & (S.q_val < 0.10) & (S.VAL_exp > 0)
    return S


def band(h):
    for lo, lab in ((0.90, "90%+"), (0.85, "85-90%"), (0.80, "80-85%"), (0.75, "75-80%"), (0.70, "70-75%"), (0.65, "65-70%")):
        if h >= lo:
            return lab
    return "<65%"


def main():
    T = load()
    print("trades", len(T), T.groupby(["group", "per"]).size().to_dict())
    S = strategies(T)
    S.to_csv(OUT / "v3_strategies.csv.gz", index=False)
    sv = S[S.survived].copy()
    for i, r in sv.iterrows():
        d = T[(T.group == r.group) & (T.setup == r.setup) & (T.vfam == r.vfam) & (T.nth == r.nth) & (T.sideS == r.sideS) & (T["mode"] == r["mode"]) & (T.per == "TEST")]
        sv.loc[i, "TEST_ci_lo"], sv.loc[i, "TEST_ci_hi"] = boot(d, f"R{r.k}")
        sv.loc[i, "TEST_hit_lo"], sv.loc[i, "TEST_hit_hi"] = boot(d, f"hit{r.k}")
    for c_ in ("TEST_ci_lo", "TEST_ci_hi", "TEST_hit_lo", "TEST_hit_hi"):
        if c_ not in sv:
            sv[c_] = np.nan
    sv["band"] = sv.TEST_hit.map(band) if len(sv) else []
    sv.to_csv(OUT / "v3_survivors.csv", index=False)
    print("strategies", len(S), "passed TRAIN", int(S.passed_train.sum()), "survived VAL", len(sv),
          "TEST exp>0", int((sv.TEST_exp > 0).sum()), "TEST CI>0", int((sv.TEST_ci_lo > 0).sum()))
    # accuracy-first view: every strategy (no selection) with TRAIN hit >= 65 %, how it nets after costs
    A = S[(S.TRAIN_n >= 150)].copy(); A["band_tr"] = A.TRAIN_hit.map(band)
    print(A.groupby("band_tr").agg(n=("TRAIN_n", "size"), exp_pos=("TRAIN_exp", lambda x: (x > 0).mean()), be=("TRAIN_be", "median"),
                                   hit=("TRAIN_hit", "median"), k=("k", "median")).round(3).to_string())
    return T, S, sv


if __name__ == "__main__":
    main()
