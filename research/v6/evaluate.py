"""ARM V6 evaluation: validation, walk-forward, robustness, non-overlapping portfolio, year / instrument / direction tables.

Periods (chronological; all of 2023-26 MCX was looked at in earlier research, so none is fully untouched):
  TRAIN Jul-2023 -> Jun-2025 | VAL Jul-2025 -> Feb-2026 | TEST Mar-2026 -> Dec-2026 (reported once, never used to choose).
Strategy = instrument x timeframe x engine x side x stop buffer x exit (FIX 1/1.5/2/3/4 R, TRAIL, PART); also pooled over the
7 instruments. Trades are taken one at a time per strategy and instrument (a signal while the previous trade is open is skipped).
Net R = gross R - round-trip cost (R). Selection uses TRAIN only:
  n >= 100 (instrument) / 200 (pooled), net expectancy >= +0.15R, net profit factor >= 1.5.
VAL: one-sided t-test of the mean net R > 0, Benjamini-Hochberg over every strategy that passed TRAIN, q < 0.10, and VAL net
expectancy > 0. Survivors are then reported on TEST, at 1.5x and 2x costs, and for their buffer / target neighbours.
Walk-forward: half-year folds from Jul-2024; in each fold the strategies passing the TRAIN rules on all data before the fold
are traded in the fold (no look-ahead in the choice).   python -m research.v6.evaluate"""
import glob
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats as SPS

RD = Path("/home/claude/rd/v6"); OUT = Path(__file__).resolve().parents[1] / "v2" / "results"
EX = {"FIX1": ("G1.0", "t1.0"), "FIX1.5": ("G1.5", "t1.5"), "FIX2": ("G2.0", "t2.0"), "FIX3": ("G3.0", "t3.0"), "FIX4": ("G4.0", "t4.0"),
      "TRAIL": ("G_trail", "x_trail"), "PART": ("G_part", "x_part")}
KEY = ["sym", "tf", "engine", "side", "buf"]


def load():
    T = pd.concat([pd.read_parquet(f) for f in glob.glob(str(RD / "sig_*.parquet"))], ignore_index=True)
    T["time"] = pd.to_datetime(T.time)
    T["per"] = np.select([T.time < "2025-07-01", T.time < "2026-03-01"], ["TRAIN", "VAL"], "TEST")
    T["sideS"] = np.where(T.side > 0, "BUY", "SELL")
    return T.sort_values("time").reset_index(drop=True)


def exit_bar(d, ex):
    g, t = EX[ex]
    if ex.startswith("FIX"):
        xb = np.fmin(d[t].to_numpy(), d.stop_bar.to_numpy()); xb = np.where(np.isnan(xb), d.bars_left.to_numpy() - 1, xb)
    else:
        xb = d[t].to_numpy()
    return d.i.to_numpy() + 1 + xb


def nonoverlap(d, ex):
    """one position at a time per instrument/timeframe: keep a signal only if it comes after the previous kept trade's exit bar."""
    keep = np.zeros(len(d), bool)
    if not len(d):
        return keep
    xb = exit_bar(d, ex); ii = d.i.to_numpy(); sym = d.sym.to_numpy(); tf = d.tf.to_numpy()
    last = {}
    for j in range(len(d)):
        k = (sym[j], tf[j])
        if ii[j] > last.get(k, -1):
            keep[j] = True; last[k] = xb[j]
    return keep


def stats(r, t=None):
    r = np.asarray(r, float)
    if not len(r):
        return dict(n=0)
    w, l = r[r > 0], r[r <= 0]; eq = np.cumsum(r); st = cur = 0
    for x in r <= 0:
        cur = cur + 1 if x else 0; st = max(st, cur)
    return dict(n=len(r), win=float((r > 0).mean()), exp=float(r.mean()), pf=float(w.sum() / -l.sum()) if l.sum() < 0 else np.inf,
                dd=float((np.maximum.accumulate(np.r_[0, eq])[1:] - eq).max()), streak=st, avg_win=float(w.mean()) if len(w) else np.nan,
                avg_loss=float(l.mean()) if len(l) else np.nan)


def build(T):
    """every strategy x exit, non-overlapping trades, net R per period."""
    rows, tradelog = [], []
    for pooled in (False, True):
        keys = KEY if not pooled else KEY[1:]
        for key, d0 in T.groupby(keys):
            for ex in EX:
                d = d0.sort_values("time")
                d = d[nonoverlap(d, ex)]
                net = d[EX[ex][0]] - d.cost_r
                r = dict(zip(keys, key)); r.update(exit=ex, scope="POOLED" if pooled else "INSTR")
                if pooled:
                    r["sym"] = "ALL7"
                for p in ("TRAIN", "VAL", "TEST"):
                    m = (d.per == p).to_numpy()
                    for a, v in stats(net[m]).items():
                        r[f"{p}_{a}"] = v
                    r[f"{p}_gross"] = float(d[EX[ex][0]][m].mean()) if m.any() else np.nan
                    r[f"{p}_exp15"] = float((net - 0.5 * d.cost_r)[m].mean()) if m.any() else np.nan
                    r[f"{p}_exp2x"] = float((net - d.cost_r)[m].mean()) if m.any() else np.nan
                    if p == "VAL" and m.sum() >= 20:
                        r["p_val"] = float(SPS.ttest_1samp(net[m], 0, alternative="greater").pvalue)
                rows.append(r)
    return pd.DataFrame(rows)


def main():
    T = load()
    print("signals x buffers:", len(T), T.groupby("per").size().to_dict())
    S = build(T)
    nmin = np.where(S.scope == "POOLED", 200, 100)
    S["pass_train"] = (S.TRAIN_n >= nmin) & (S.TRAIN_exp >= 0.15) & (S.TRAIN_pf >= 1.5)
    m = S.pass_train.to_numpy() & S.p_val.notna().to_numpy()
    p = S.p_val.to_numpy(); q = np.ones(len(S))
    if m.sum():
        pm = p[m]; o = np.argsort(pm); nn = len(pm); qq = np.empty(nn)
        qq[o] = np.minimum.accumulate((pm[o] * nn / np.arange(1, nn + 1))[::-1])[::-1]; q[m] = np.minimum(qq, 1)
    S["q_val"] = q
    S["survived"] = S.pass_train & (S.q_val < 0.10) & (S.VAL_exp > 0)
    S.to_csv(OUT / "v6_strategies.csv.gz", index=False)
    print("strategies:", len(S), "pass TRAIN:", int(S.pass_train.sum()), "VAL exp>0 among them:", int((S.pass_train & (S.VAL_exp > 0)).sum()),
          "survived (BH):", int(S.survived.sum()))
    # walk-forward (half-year folds)
    folds = [("2024-07-01", "2025-01-01"), ("2025-01-01", "2025-07-01"), ("2025-07-01", "2026-01-01"), ("2026-01-01", "2026-12-31")]
    WF = []
    for a, b in folds:
        pre = T[T.time < a]; fold = T[(T.time >= a) & (T.time < b)]
        for key, d0 in pre.groupby(KEY):
            for ex in EX:
                d = d0[nonoverlap(d0, ex)]; net = (d[EX[ex][0]] - d.cost_r).to_numpy()
                s = stats(net)
                if s["n"] >= 100 and s["exp"] >= 0.15 and s["pf"] >= 1.5:
                    f = fold[(fold.sym == key[0]) & (fold.tf == key[1]) & (fold.engine == key[2]) & (fold.side == key[3]) & (fold.buf == key[4])]
                    f = f[nonoverlap(f, ex)]
                    fn = (f[EX[ex][0]] - f.cost_r).to_numpy()
                    WF.append(dict(fold=a, sym=key[0], tf=key[1], engine=key[2], side=key[3], buf=key[4], exit=ex, pre_n=s["n"], pre_exp=s["exp"],
                                   n=len(fn), exp=float(fn.mean()) if len(fn) else np.nan, win=float((fn > 0).mean()) if len(fn) else np.nan))
    WF = pd.DataFrame(WF); WF.to_csv(OUT / "v6_walkforward.csv", index=False)
    if len(WF):
        g = WF.groupby("fold").apply(lambda x: pd.Series(dict(chosen=len(x), trades=int(x.n.sum()), exp=float((x.exp * x.n).sum() / max(x.n.sum(), 1)),
                                                              share_pos=float((x.exp > 0).mean()))))
        print("walk-forward:\n", g.round(3).to_string())
    # engine / direction / instrument / year tables (best-practice reporting, not selection): FIX2 and TRAIL, buffer 0.10, all periods
    T["net_fix2"] = T["G2.0"] - T.cost_r; T["net_trail"] = T.G_trail - T.cost_r; T["net_fix1"] = T["G1.0"] - T.cost_r
    b10 = T[T.buf == 0.10]
    for col, nm in (("engine", "engine"), ("sym", "instrument"), ("sideS", "direction"), ("tf", "timeframe")):
        b10.groupby([col, "per"])[["net_fix1", "net_fix2", "net_trail", "G2.0", "cost_r"]].mean().round(4).to_csv(OUT / f"v6_by_{nm}.csv")
    b10.groupby([b10.time.dt.year, "engine"])[["net_fix1", "net_fix2", "net_trail"]].mean().round(4).to_csv(OUT / "v6_by_year.csv")
    # excursion research
    hz = [f"mfe{h}" for h in (3, 5, 10, 20, 40)] + [f"mae{h}" for h in (3, 5, 10, 20, 40)]
    E = b10.groupby(["engine", "tf"]).agg(n=("hit1.0", "size"), R_atr=("R_atr", "median"), cost=("cost_r", "median"), hit1=("hit1.0", "mean"),
                                         hit2=("hit2.0", "mean"), hit3=("hit3.0", "mean"), hit4=("hit4.0", "mean"), stopped=("stopped", "mean"),
                                         late2R=("late2R", "mean"), **{h: (h, "median") for h in hz})
    E.round(3).to_csv(OUT / "v6_excursions.csv")
    print(E[["n", "R_atr", "cost", "hit1", "hit2", "hit3", "hit4", "late2R", "mfe10", "mae10"]].round(3).to_string())
    # stop buffer effect + exits
    X = T.groupby(["buf"]).agg(n=("hit1.0", "size"), R_atr=("R_atr", "median"), hit1=("hit1.0", "mean"), fix1=("net_fix1", "mean"),
                               fix2=("net_fix2", "mean"), trail=("net_trail", "mean"))
    print(X.round(3).to_string())
    return T, S


if __name__ == "__main__":
    main()
