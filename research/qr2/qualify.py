"""QR-002 Phase 9 — qualification, multiple-testing control, cost / slippage stress, accuracy vs frequency.
Inputs: behaviour setups (exit chosen on TRAIN+VAL), the QR-001 finalists re-scored with the fixed engine, the 8 shadow rules.
Primary target: TEST (2026) win >= 70 % with Wilson lower bound >= 60 %, reward:risk >= 1, mean > 0 after costs, PF > 1.5,
>= 30 TEST trades, positive in at least 2 of the 3 broad regimes it traded (>= 5 trades each), beats the regime-matched random
benchmark after Benjamini-Hochberg (q = 0.10) across every setup tested in QR-002. High-accuracy candidates are stress-tested at
1x / 1.5x / 2x / 3x costs and with a realistic MCX spread assumption. python -m research.qr2.qualify"""
from pathlib import Path

import numpy as np
import pandas as pd

from research.qr import data as D, signals as SG
from research.qr2 import audit as AU, behaviour as B

OUT = Path(__file__).parent / "results"
RES = Path("/home/claude/rd/qr2")


def wilson_lo(k, n, z=1.96):
    if n == 0:
        return np.nan
    p = k / n; d = 1 + z * z / n
    return (p + z * z / (2 * n) - z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n))) / d


def bh(p, q=0.10):
    p = np.asarray(p, float); n = len(p); o = np.argsort(p)
    thr = q * np.arange(1, n + 1) / n
    ok = p[o] <= thr
    k = np.max(np.flatnonzero(ok)) + 1 if ok.any() else 0
    res = np.zeros(n, bool); res[o[:k]] = True
    return res


def _rr(scheme):
    e = scheme.split("|")[1]
    return float(e[:-1]) if e.endswith("R") else None


def behaviour_table():
    T = pd.read_parquet(RES / "behaviour_trades.parquet")
    T = T[T.chosen].copy()
    Bm = pd.read_csv(OUT / "behaviour_regime_bench.csv")
    rows = []
    for (sym, tf, setup, side, sch), g in T.groupby(["sym", "tf", "setup", "side", "scheme"]):
        te = g[g.split == "TEST"]; tv = g[g.split.isin(["TRAIN", "VAL"])]; fw = g[g.split == "FWD"]
        if len(te) == 0:
            continue
        trend = te.regime.str.split("_").str[0]
        reg = te.groupby(trend).R.agg(["size", "mean"])
        reg = reg[reg["size"] >= 5]
        months = max(1.0, (pd.to_datetime(te.time).max() - pd.to_datetime(te.time).min()).days / 30.4)
        b = Bm[(Bm.sym == sym) & (Bm.tf == tf) & (Bm.setup == setup) & (Bm.side == ("BUY" if side > 0 else "SELL")) & (Bm.scheme == sch)]
        w = te.R.gt(0)
        rows.append(dict(source="QR-002 behaviour", sym=sym, tf=tf, strategy=setup, side="BUY" if side > 0 else "SELL", scheme=sch, rr=_rr(sch),
                         TRVAL_n=len(tv), TRVAL_win=tv.R.gt(0).mean() if len(tv) else np.nan, TRVAL_mean=tv.R.mean() if len(tv) else np.nan,
                         TEST_n=len(te), TEST_win=w.mean(), TEST_win_lo=wilson_lo(w.sum(), len(te)), TEST_mean=te.R.mean(),
                         TEST_pf=te.R[te.R > 0].sum() / -te.R[te.R <= 0].sum() if (te.R <= 0).any() else np.nan,
                         TEST_per_month=len(te) / months, regimes_pos=int((reg["mean"] > 0).sum()), regimes_n=len(reg),
                         bench_p=float(b.bench_p.iat[0]) if len(b) else np.nan, FWD_n=len(fw), FWD_mean=fw.R.mean() if len(fw) else np.nan))
    return pd.DataFrame(rows)


def qr001_table():
    d = pd.read_csv(OUT / "audit_rerun_finalists.csv")
    tr = pd.read_parquet("/home/claude/rd/qr/audit_trades_fixed.parquet")
    rows = []
    for _, r in d.iterrows():
        te = tr[(tr.id == r.id) & (tr.split == "TEST")]
        if not len(te):
            continue
        reg = te.groupby(te.regime.replace({"strong bull": "bull", "strong bear": "bear", "weak trend": "weak", "sideways": "range"})).R.agg(["size", "mean"])
        reg = reg[reg["size"] >= 5]
        months = max(1.0, (pd.to_datetime(te.time).max() - pd.to_datetime(te.time).min()).days / 30.4)
        w = te.R.gt(0)
        rows.append(dict(source="QR-001 finalist (fixed engine)", sym=r.sym, tf=r.tf, strategy=f"{r.signal} {'' if pd.isna(r.filters) else r.filters}".strip(),
                         side=r.side, scheme=r.scheme, rr=_rr(r.scheme), TRVAL_n=np.nan, TRVAL_win=np.nan,
                         TRVAL_mean=np.nan, TEST_n=len(te), TEST_win=w.mean(), TEST_win_lo=wilson_lo(w.sum(), len(te)), TEST_mean=te.R.mean(),
                         TEST_pf=te.R[te.R > 0].sum() / -te.R[te.R <= 0].sum() if (te.R <= 0).any() else np.nan, TEST_per_month=len(te) / months,
                         regimes_pos=int((reg["mean"] > 0).sum()), regimes_n=len(reg), bench_p=r.bench_p_new, FWD_n=r.FWD_n_new,
                         FWD_mean=r.FWD_mean_new, qr001_id=r.id))
    return pd.DataFrame(rows)


def run():
    Q = pd.concat([behaviour_table(), qr001_table()], ignore_index=True)
    Q["bh_pass"] = False
    for src, g in Q.groupby("source"):
        ok = g.bench_p.notna()
        Q.loc[g.index[ok], "bh_pass"] = bh(g.bench_p[ok].to_numpy())
    Q["wide_stop_or_tiny_target"] = Q.scheme.str.startswith(("ATR2", "SWING", "CANDLE")) | (Q.rr.notna() & (Q.rr < 1))
    Q["stable"] = (Q.regimes_n >= 2) & (Q.regimes_pos >= 2)
    Q["primary"] = ((Q.TEST_win >= 0.70) & (Q.TEST_win_lo >= 0.60) & ((Q.rr.isna()) | (Q.rr >= 1)) & (Q.TEST_mean > 0)
                    & (Q.TEST_pf > 1.5) & (Q.TEST_n >= 30) & Q.stable & Q.bh_pass)
    Q["superior_expectancy"] = (~Q.primary & (Q.TEST_mean >= 0.20) & (Q.TEST_pf > 1.5) & (Q.TEST_n >= 30) & Q.stable & Q.bh_pass)
    Q.to_csv(OUT / "qualification.csv", index=False)
    print("tested:", len(Q), "| BH pass:", int(Q.bh_pass.sum()), "| primary (>=70 %, 1:1, ...):", int(Q.primary.sum()),
          "| superior expectancy:", int(Q.superior_expectancy.sum()))
    print(Q[Q.primary | Q.superior_expectancy].round(3).to_string())
    print("closest to the 70 % target (TEST n >= 30, RR >= 1):")
    print(Q[(Q.TEST_n >= 30) & ((Q.rr.isna()) | (Q.rr >= 1))].sort_values("TEST_win", ascending=False).head(12)[
        ["source", "sym", "tf", "strategy", "side", "scheme", "TEST_n", "TEST_win", "TEST_win_lo", "TEST_mean", "TEST_pf", "bench_p", "bh_pass", "stable"]].round(3).to_string())
    return Q


def stress():
    """cost / slippage stress for the high-accuracy candidates: the ZINC shadow rules + every Q row with TEST win >= 65 %."""
    Q = pd.read_csv(OUT / "qualification.csv")
    cand = Q[(Q.TEST_win >= 0.65) & (Q.TEST_n >= 20)]
    rows = []
    T = pd.read_parquet(RES / "behaviour_trades.parquet"); T = T[T.chosen]
    tr = pd.read_parquet("/home/claude/rd/qr/audit_trades_fixed.parquet")
    for _, r in cand.iterrows():
        if r.source.startswith("QR-002"):
            te = T[(T.sym == r.sym) & (T.tf == r.tf) & (T.setup == r.strategy) & (T.side == (1 if r.side == "BUY" else -1)) & (T.split == "TEST")]
        else:
            te = tr[(tr.id == r.qr001_id) & (tr.split == "TEST")]
        f = SG.context(r.sym, r.tf)
        if r.source.startswith("QR-002"):
            f = f[~f.time.duplicated() & (f.time.dt.hour >= 9)].reset_index(drop=True)
        ct = AU.cost_table(te, r.sym, r.scheme, f)
        rows.append(dict(sym=r.sym, tf=r.tf, strategy=r.strategy, side=r.side, scheme=r.scheme, TEST_n=len(te), base_cost_R=ct["base_cost_R"],
                         **{f"{k}_mean": v[0] for k, v in ct.items() if k != "base_cost_R"},
                         **{f"{k}_win": v[1] for k, v in ct.items() if k != "base_cost_R"}))
    # the four ZINC shadow rules (QR-001 high-win track, 0.5R)
    from research.qr import exits as X, screen as SC
    for tf, sig, sch in (("4h", "EMAPB_9", "ATR1|0.5R"), ("4h", "EMAPB_9", "ATR1.5|0.5R"), ("2h", "EMAPB_13", "ATR2|0.5R"), ("2h", "EMAPB_20", "ATR2|0.5R")):
        f = SG.context("ZINC", tf)
        m = {nm: b for nm, fam, g, b, s in SG.build(f, "ZINC")}[sig]
        R, Xx = X.outcomes(f, "ZINC", False, SC.MAXH[tf], sides=(1,))[1]
        s = SC.SCH.index(sch); idx, rr = X.trades(m, R[s], Xx[s])
        te = pd.DataFrame(dict(time=f.time.to_numpy()[idx], R=rr, split=f.split.to_numpy()[idx]))
        te = te[te.split == "TEST"]
        ct = AU.cost_table(te, "ZINC", sch, f)
        rows.append(dict(sym="ZINC", tf=tf, strategy=f"{sig} (shadow)", side="BUY", scheme=sch, TEST_n=len(te), base_cost_R=ct["base_cost_R"],
                         **{f"{k}_mean": v[0] for k, v in ct.items() if k != "base_cost_R"},
                         **{f"{k}_win": v[1] for k, v in ct.items() if k != "base_cost_R"}))
    S = pd.DataFrame(rows); S.to_csv(OUT / "cost_stress.csv", index=False)
    print(S.round(3).to_string())
    return S


def frequency():
    """accuracy vs trade frequency: every chosen setup / finalist (TEST) and every ML threshold (2026)."""
    Q = pd.read_csv(OUT / "qualification.csv")
    a = Q[Q.TEST_n >= 10][["source", "sym", "tf", "strategy", "side", "scheme", "rr", "TEST_n", "TEST_per_month", "TEST_win", "TEST_mean"]]
    a.to_csv(OUT / "accuracy_vs_frequency.csv", index=False)
    bins = pd.cut(a.TEST_per_month, [0, 2, 5, 10, 20, 1000])
    print(a.groupby(bins, observed=True).agg(n=("TEST_win", "size"), win=("TEST_win", "median"), mean=("TEST_mean", "median")).round(3))


if __name__ == "__main__":
    import sys
    for p in sys.argv[1:] or ["run", "stress", "frequency"]:
        globals()[p]()
