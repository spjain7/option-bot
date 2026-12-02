"""QR-002 Phase 2 — independent audit of QR-001.   python -m research.qr2.audit [part ...]
Parts: reconcile · rerun · causality · data · costs · selection · multitest · accuracy  (default: all)
Outputs research/qr2/results/audit_*.csv|json. The TIME-stop bug found here is fixed in research/qr/exits.py; `rerun` re-scores
every QR-001 finalist with the fixed engine (old numbers come from research/qr/results/finalists_detail.csv)."""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from research.qr import data as D, exits as X, filters as FL, screen as SC, signals as SG, validate as V

OUT = Path(__file__).parent / "results"; OUT.mkdir(exist_ok=True)
QR = Path(__file__).parents[1] / "qr" / "results"
RES = Path("/home/claude/rd/qr")


def _save(name, obj):
    if isinstance(obj, pd.DataFrame):
        obj.to_csv(OUT / f"audit_{name}.csv", index=False)
    else:
        (OUT / f"audit_{name}.json").write_text(json.dumps(obj, indent=1, default=str))


# 1 ── reported numbers vs the saved trade-level records ─────────────────────────────────────────────────────────────
def reconcile():
    F = pd.read_csv(QR / "finalists_detail.csv")
    rows = []
    for _, r in F.iterrows():
        T = pd.read_parquet(RES / f"trades_{int(r.id):03d}.parquet")
        x = dict(id=r.id)
        for sp in ("TRAIN", "VAL", "TEST"):
            g = T[T.split == sp]
            x[f"{sp}_n_diff"] = len(g) - r[f"{sp}_n"]
            x[f"{sp}_mean_diff"] = (g.R.mean() - r[f"{sp}_mean"]) if len(g) else 0.0
            x[f"{sp}_win_diff"] = ((g.R > 0).mean() - r[f"{sp}_win"]) if len(g) else 0.0
        # overlap: a trade may only start on a bar after the previous trade's exit bar
        f = SG.context(r.sym, r.tf)
        ti = np.searchsorted(f.time.to_numpy(), T.time.to_numpy())
        x["overlapping_trades"] = int((ti[1:] <= T.exit_i.to_numpy()[:-1]).sum())
        x["losses_beyond_-1.2R"] = int((T.R < -1.2).sum())
        rows.append(x)
    d = pd.DataFrame(rows)
    _save("reconcile", d)
    print("reconcile: max |n diff|", d.filter(like="_n_diff").abs().max().max(), "max |mean diff|",
          round(d.filter(like="_mean_diff").abs().max().max(), 6), "overlaps", d.overlapping_trades.sum(),
          "trades below -1.2R", d["losses_beyond_-1.2R"].sum())
    return d


# 2 ── re-score every finalist with the fixed exit engine ────────────────────────────────────────────────────────────
def tier_on_test(s):
    o = s["TEST"]
    if not o["n"] or not (o["mean"] > 0) or s["bench_p"] > 0.05:
        return None
    rr_ok = s["rr"] is None or s["rr"] >= 1
    if o["win"] >= 0.70 and rr_ok and (o["pf"] or 0) >= 1.5 and o["mean"] >= 0.20 and o["n"] >= 100:
        return "A"
    if 0.60 <= o["win"] < 0.70 and rr_ok and o["win_lo"] > 0.5:
        return "B"
    return "C" if o.get("mean_lo", -1) > 0 else None


def _test_ci(T):
    g = T[T.split == "TEST"]
    if len(g) < 5:
        return np.nan
    mon = g.groupby(pd.to_datetime(g.time).dt.to_period("M")).R.apply(list)
    rng = np.random.default_rng(3)
    b = [np.mean([r for k in rng.integers(0, len(mon), len(mon)) for r in mon.iloc[k]]) for _ in range(1000)]
    return float(np.percentile(b, 2.5))


def rerun():
    F = pd.read_csv(QR / "finalists_detail.csv")
    rows, trades = [], []
    for k, (_, r) in enumerate(F.sort_values(["sym", "tf", "side"]).iterrows()):
        r = r.copy(); r["side"] = 1 if r.side == "BUY" else -1
        T, bench = V.detail(r)
        s = V.summarize(T, bench, r.scheme)
        s["TEST"]["mean_lo"] = _test_ci(T)
        x = dict(id=r.id, sym=r.sym, side="BUY" if r.side > 0 else "SELL", tf=r.tf, signal=r.signal, filters=r.filters, scheme=r.scheme,
                 time_scheme=r.scheme.endswith("TIME"), tier_test_old=r.get("tier_test"), tier_test_new=tier_on_test(s),
                 bench_p_old=r.bench_p, bench_p_new=s["bench_p"])
        for sp in ("TRAIN", "VAL", "TEST", "FWD"):
            x[f"{sp}_n_new"] = s[sp]["n"]; x[f"{sp}_mean_old"] = r[f"{sp}_mean"]; x[f"{sp}_mean_new"] = s[sp]["mean"]
            x[f"{sp}_win_new"] = s[sp]["win"]
        x["TEST_pf_new"] = s["TEST"]["pf"]; x["TEST_win_lo_new"] = s["TEST"]["win_lo"]; x["TEST_mean_lo_new"] = s["TEST"]["mean_lo"]
        x["TEST_maxdd_new"] = s["TEST"]["maxdd"]
        rows.append(x)
        trades.append(T.assign(id=r.id, sym=r.sym, tf=r.tf, side=r.side, signal=r.signal, filters=r.filters, scheme=r.scheme))
        if k % 20 == 0:
            print("rerun", k, flush=True)
    d = pd.DataFrame(rows)
    _save("rerun_finalists", d)
    pd.concat(trades).to_parquet(RES / "audit_trades_fixed.parquet")
    t = d[d.time_scheme]
    print(f"rerun: {len(t)} TIME-scheme finalists, TEST mean old {t.TEST_mean_old.mean():+.3f} -> new {t.TEST_mean_new.mean():+.3f};",
          "tiers old", d.tier_test_old.value_counts(dropna=False).to_dict(), "new", d.tier_test_new.value_counts(dropna=False).to_dict())
    return d


# 3 ── causality: every signal / filter at bar t must not change when the future is removed ─────────────────────────
def causality(cases=(("GOLD", "2h"), ("ZINC", "4h"), ("SILVER", "1h"), ("CRUDEOIL", "15m"), ("COPPER", "1d"))):
    rows = []
    real = D.series
    for sym, tf in cases:
        full = SG.context(sym, tf)
        Sf = {nm: (b, s) for nm, fam, g, b, s in SG.build(full, sym)}
        Ff = FL.build(full)
        rng = np.random.default_rng(11)
        for cut in sorted(rng.choice(np.arange(len(full) // 2, len(full) - 5), 6, replace=False)):
            tcut = full.time.iat[cut]

            def trunc(s, t, _r=real, _tc=tcut):
                x = _r(s, t)
                return x[x.time <= _tc] if t != "1d" else x[x.day <= _tc.normalize()]
            D.series = trunc
            SG._DAILY.clear() if hasattr(SG, "_DAILY") else None
            try:
                part = SG.context(sym, tf)
                Sp = {nm: (b, s) for nm, fam, g, b, s in SG.build(part, sym)}
                Fp = FL.build(part)
            finally:
                D.series = real
                SG._DAILY.clear() if hasattr(SG, "_DAILY") else None
            j = len(part) - 1
            assert part.time.iat[j] == tcut
            bad_s = [nm for nm in Sf if (Sf[nm][0][j] != Sp[nm][0][j]) or (Sf[nm][1][j] != Sp[nm][1][j])]
            bad_f = [nm for nm in Ff if nm in Fp and ((Ff[nm][1][j] != Fp[nm][1][j]) or (Ff[nm][2][j] != Fp[nm][2][j]))]
            rows.append(dict(sym=sym, tf=tf, cut=str(tcut), signals=len(Sf), filters=len(Ff), signal_mismatch=";".join(bad_s),
                             filter_mismatch=";".join(bad_f)))
    d = pd.DataFrame(rows)
    _save("causality", d)
    print("causality:", (d.signal_mismatch != "").sum(), "cuts with a signal mismatch,", (d.filter_mismatch != "").sum(), "with a filter mismatch")
    print(d[(d.signal_mismatch != "") | (d.filter_mismatch != "")].to_string()[:3000])
    return d


# 4 ── data integrity: duplicates, off-session rows, missing hours, forward join, roll adjustment vs bhav ─────────────
def data():
    out = {}
    for sym in D.SYMS:
        h = D.series(sym, "1h")
        dup = int(h.time.duplicated(keep=False).sum())
        off = int((h.time.dt.hour < 9).sum())
        per = h.groupby("day").size()
        typical = per.rolling(20, min_periods=5).median()
        short = int((per < typical - 2).sum())
        # forward join (Angel history -> WebSocket bars)
        w0 = h[h.split == "FWD"].time.min()
        before, after = h[h.time < w0].iloc[-1], h[h.time >= w0].iloc[0]
        jump = float(after.open / before.close - 1) if pd.notna(w0) else np.nan
        # returns on roll days vs other days
        lr = np.log(h.close / h.close.shift())
        r_roll = float(lr[h.brk].abs().median()); r_norm = float(lr[~h.brk & (h.day != h.day.shift())].abs().median())
        # daily returns vs exchange bhav front-month (non-switch days)
        b = pd.read_parquet(f"/home/claude/rd/mcx_{sym}.parquet")
        b["day"] = pd.to_datetime(b.time).dt.normalize(); b = b.set_index("day")
        dd = D.series(sym, "1d").set_index("day")
        j = pd.concat([dd.close.pct_change().rename("adj"), b.close.pct_change().rename("bhav"), b.switch], axis=1).dropna()
        j = j[~j.switch.astype(bool)]
        out[sym] = dict(duplicate_rows=dup, off_session_rows=off, sessions=len(per), short_sessions=short,
                        forward_join_gap_pct=round(100 * jump, 2), median_abs_ret_roll_open=r_roll, median_abs_ret_other_open=r_norm,
                        daily_ret_corr_vs_bhav=float(j.adj.corr(j.bhav)), daily_ret_mad_vs_bhav_pct=float(100 * (j.adj - j.bhav).abs().median()),
                        days_ret_diff_gt_1pct=int(((j.adj - j.bhav).abs() > 0.01).sum()), days_compared=len(j))
    _save("data", out)
    print(pd.DataFrame(out).T.to_string())
    return out


# 5 ── costs in R for the shortlisted strategies at 1x..3x and with realistic MCX spreads ─────────────────────────────
# measured: median best bid-ask of the most active contract in the live best-5 depth archive (ws-depth, 11-Nov..2-Dec-2026,
# research/qr2/results/mcx_spreads_measured.csv). Crossing it once per round trip (market orders) costs one full spread.
SPREAD_TICKS = {"GOLD": 33, "SILVER": 56, "CRUDEOIL": 2, "COPPER": 7, "ZINC": 6}


def cost_table(T, sym, scheme, f):
    k = float(scheme.split("|")[0].replace("ATR", "")) if scheme.startswith("ATR") else None
    ti = np.searchsorted(f.time.to_numpy(), pd.to_datetime(T.time).to_numpy())
    e = f.open.to_numpy()[np.minimum(ti + 1, len(f) - 1)]
    risk = k * f.atr.to_numpy()[ti] if k else np.nan * e
    base = D.cost_frac(sym, e) * e / risk
    out = {}
    for m in (1.0, 1.5, 2.0, 3.0):
        R = T.R.to_numpy() - (m - 1) * base
        out[f"x{m:g}"] = (float(R.mean()), float((R > 0).mean()))
    spread = (D.STAT * e + SPREAD_TICKS[sym] * D.TICK[sym]) / risk
    R = T.R.to_numpy() + base - spread
    out["realistic_spread"] = (float(R.mean()), float((R > 0).mean()))
    out["base_cost_R"] = float(np.nanmean(base))
    return out


# 6 ── selection bias: does TRAIN rank predict TEST? ─────────────────────────────────────────────────────────────────
def selection():
    d = pd.read_csv(OUT / "audit_rerun_finalists.csv")
    H = pd.read_csv(QR / "highwin_track_test.csv")
    out = dict(finalists=len(d), spearman_train_vs_test=float(d.TRAIN_mean_new.corr(d.TEST_mean_new, method="spearman")),
               spearman_val_vs_test=float(d.VAL_mean_new.corr(d.TEST_mean_new, method="spearman")),
               median_train_mean=float(d.TRAIN_mean_new.median()), median_test_mean=float(d.TEST_mean_new.median()),
               share_test_positive=float((d.TEST_mean_new > 0).mean()),
               highwin_train_win_median=float(H.TRAIN_win.median()), highwin_test_win_median=float(H.TEST_win.median()),
               highwin_share_keep70=float((H.TEST_win >= 0.7).mean()))
    _save("selection", out)
    print(out)
    return out


# 7 ── multiple testing with correlated strategies (TEST daily P&L) ─────────────────────────────────────────────────
def multitest(block=5, B=2000):
    tr = pd.read_parquet(RES / "audit_trades_fixed.parquet")
    tr = tr[tr.split == "TEST"]
    tr["day"] = pd.to_datetime(tr.time).dt.normalize()
    P = tr.pivot_table(index="day", columns="id", values="R", aggfunc="sum").fillna(0.0)
    days = pd.bdate_range(P.index.min(), P.index.max())
    P = P.reindex(days, fill_value=0.0)
    Xm = P.to_numpy(); n, k = Xm.shape
    mu = Xm.mean(0); sd = Xm.std(0, ddof=1) + 1e-12
    t = mu / sd * np.sqrt(n)
    rng = np.random.default_rng(5)
    Z = Xm - mu
    maxs = np.empty(B)
    for b in range(B):                                       # stationary bootstrap (mean block length `block` days)
        idx = np.empty(n, int); i = rng.integers(n)
        for j in range(n):
            idx[j] = i
            i = rng.integers(n) if rng.random() < 1 / block else (i + 1) % n
        zb = Z[idx]
        maxs[b] = (zb.mean(0) / (zb.std(0, ddof=1) + 1e-12) * np.sqrt(n)).max()
    p_adj = np.array([(maxs >= x).mean() for x in t])     # single-step max-t (White reality check style), FWER
    C = np.corrcoef(Xm.T); C = np.nan_to_num(C)
    ev = np.linalg.eigvalsh(C)
    meff = float(np.sum((ev >= 1) + (ev - np.floor(ev))))  # Li & Ji effective number of tests
    pos = P.columns[mu > 0]
    off = C[np.triu_indices(k, 1)]
    res = pd.DataFrame({"id": P.columns, "TEST_daily_t": t, "p_fwer_maxt": p_adj, "mean_R_per_day": mu})
    _save("multitest", res)
    summ = dict(strategies=k, test_days=n, effective_independent_tests=meff, median_pairwise_corr=float(np.median(off)),
                share_pairs_corr_gt_0_5=float((off > 0.5).mean()), survive_fwer_10pct=int((p_adj <= 0.10).sum()),
                survive_fwer_5pct=int((p_adj <= 0.05).sum()), ids_fwer_10pct=[int(x) for x in res.id[res.p_fwer_maxt <= 0.10]])
    _save("multitest_summary", summ)
    print(summ)
    return summ


# 8 ── how 'accuracy' is counted ─────────────────────────────────────────────────────────────────────────────────────
def accuracy():
    tr = pd.read_parquet(RES / "audit_trades_fixed.parquet")
    g = tr[tr.split == "TEST"]
    out = dict(rule="win = net R after costs > 0 (one trade at a time, entry next open)", trades=len(g),
               wins=int((g.R > 0).sum()), tiny_wins_0_to_0_05R=int(((g.R > 0) & (g.R < 0.05)).sum()),
               tiny_losses_m0_05_to_0R=int(((g.R <= 0) & (g.R > -0.05)).sum()), losses_beyond_m1_2R=int((g.R < -1.2).sum()))
    _save("accuracy", out)
    print(out)
    return out


PARTS = dict(reconcile=reconcile, rerun=rerun, causality=causality, data=data, selection=selection, multitest=multitest, accuracy=accuracy)

if __name__ == "__main__":
    for p in (sys.argv[1:] or list(PARTS)):
        PARTS[p]()
