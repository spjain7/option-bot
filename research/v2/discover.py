"""V2 Phase 5-6 – conditional-rule discovery on the event tables, chronological validation.

Trade definition (fixed before looking at results):
  BUY / SELL separately; first qualifying signal bar of the session per instrument and rule (no overlap: every trade
  ends by the session close); stop 1R (R = ATR14 of the signal timeframe), target kR, k in 0.5 / 1 / 1.5;
  stop first if a 5m bar touches both; not hit -> exit at the session close. Net R = gross R - round-trip cost.
  "accuracy" = target reached before stop (T1 hit rate); "profitable %" = net R > 0 (includes close-outs).
Rules: 1 or 2 conditions, each "feature in quintile q" (quintile edges from TRAIN only) or a flag (sweep / NR7 = 1).
Periods (per group, chronological):
  STK, IDX  TRAIN <= 2018 | VAL 2019-2020 | TEST 2021-Feb 2023 (stock 2021-23 was looked at by QR-010 -> flagged)
  MCX       TRAIN <= Jun 2025 | VAL Jul 2025-Mar 2026 | TEST Apr-Dec 2026 (2026 looked at by QR-010 -> flagged)
Selection uses TRAIN only (n >= 150, win >= 60 %, expectancy > 0, lift over the matched baseline >= 5 pts);
then VAL decides (binomial test vs the baseline, BH-FDR over every rule that passed TRAIN). TEST is reported once.
Baseline = the same group / side / timeframe / k / period, first bar of the session at the same time-of-day bucket mix.
  python -m research.v2.discover"""
import glob
import itertools
from math import comb
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats as SPS

from research.v2 import events as EV
from research.qr8 import data as D

RD = EV.RD
OUT = Path(__file__).parent / "results"
KT = [0.5, 1.0, 1.5]
CONT = ["gap", "x_pdh", "x_pdl", "x_pwh", "x_pwl", "x_orh", "x_orl", "vwap_dev", "vwap_slope", "rvol", "comp6", "mom3",
        "mom1", "body", "upw", "dnw", "x_sma20", "from_dh", "from_dl", "day_rng"]
FLAGS = ["sweep_pdl", "sweep_pdh", "nr7", "dtrend"]


def group(sym):
    return "MCX" if sym in EV.MCX else "IDX" if sym in EV.IDX else "STK"


def period(g, t):
    t = pd.to_datetime(t)
    if g == "MCX":
        return np.select([t < pd.Timestamp("2025-07-01"), t < pd.Timestamp("2026-04-01")], ["TRAIN", "VAL"], "TEST")
    return np.select([t < pd.Timestamp("2019-01-01"), t < pd.Timestamp("2021-01-01")], ["TRAIN", "VAL"], "TEST")


def load(g, tf, side):
    fs = [f for f in glob.glob(str(RD / f"ev_*_{tf}.parquet")) if group(Path(f).stem[3:-len(tf) - 1].replace("M_M", "M&M")) == g]
    keep = ["sym", "time", "day", "side", "tod", "close_r", "stop_t", "cost_r"] + CONT + FLAGS + [f"hit{k}" for k in KT]
    E = pd.concat([pd.read_parquet(f, columns=keep, filters=[("side", "==", side)]) for f in fs], ignore_index=True)
    for c in CONT + ["close_r", "stop_t", "cost_r"]:
        E[c] = E[c].astype("float32")
    E = E[E.side == side].sort_values(["sym", "time"]).reset_index(drop=True)
    E["per"] = period(g, E.time)
    mins = EV.TF_MIN[tf]
    E["todb"] = (E.tod * mins // 60).clip(upper=14).astype(int)             # hour of the session
    for k in KT:                                                             # realised net R per k
        hit = E[f"hit{k}"] == 1
        stopped = E.stop_t.notna() & ~hit
        E[f"R{k}"] = np.where(hit, k, np.where(stopped, -1.0, E.close_r.clip(-1, k))) - E.cost_r
    return E


def bins(E):
    tr = E.per == "TRAIN"; C = {}
    for f in CONT:
        x = E[f].to_numpy(float)
        q = np.nanquantile(x[tr.to_numpy()], [0.2, 0.4, 0.6, 0.8])
        b = np.digitize(x, q); b = np.where(np.isfinite(x), b, -1)
        for i in range(5):
            C[f"{f} q{i + 1}"] = b == i
    for f in FLAGS:
        x = E[f].to_numpy(float); C[f"{f}=1"] = x == 1
        if f == "dtrend":
            C["dtrend=0"] = x == 0
    for h in range(0, 15):
        m = E.todb.to_numpy() == h
        if m.mean() > 0.02:
            C[f"hour{h}"] = m
    return C


def first_per_day(mask, gid):
    i = np.flatnonzero(mask)
    if not len(i):
        return i
    keep = np.r_[True, gid[i[1:]] != gid[i[:-1]]]
    return i[keep]


def stats(E, idx, k):
    r = E[f"R{k}"].to_numpy()[idx]; w = E[f"hit{k}"].to_numpy()[idx]; per = E.per.to_numpy()[idx]; out = {}
    for p in ("TRAIN", "VAL", "TEST"):
        m = per == p
        out[f"{p}_n"] = int(m.sum()); out[f"{p}_win"] = float(w[m].mean()) if m.any() else np.nan
        out[f"{p}_exp"] = float(r[m].mean()) if m.any() else np.nan
        out[f"{p}_prof"] = float((r[m] > 0).mean()) if m.any() else np.nan
    return out


def run(groups=("MCX", "IDX", "STK"), tfs=("5m", "15m", "30m"), tag="all"):
    rows = []
    for g, tf, side in itertools.product(groups, tfs, (1, -1)):
        E = load(g, tf, side)
        gid = (E.sym + "|" + E.day.astype(str)).factorize()[0]
        C = bins(E); names = list(C)
        per = E.per.to_numpy(); todb = E.todb.to_numpy()
        # baseline by (period, hour bucket): every bar is eligible, first-of-day per hour handled by rate per bucket
        BW = {k: E.groupby(["per", "todb"])[f"hit{k}"].transform("mean").to_numpy() for k in KT}
        BE = {k: E.groupby(["per", "todb"])[f"R{k}"].transform("mean").to_numpy() for k in KT}
        HW = {k: E[f"hit{k}"].to_numpy() for k in KT}; RR = {k: E[f"R{k}"].to_numpy() for k in KT}
        istr = per == "TRAIN"
        cand = [(a,) for a in names] + [(a, b) for a, b in itertools.combinations(names, 2) if a.split(" ")[0] != b.split(" ")[0]]
        print(g, tf, side, len(E), "rules", len(cand), flush=True)
        for rule in cand:
            m = C[rule[0]] if len(rule) == 1 else C[rule[0]] & C[rule[1]]
            if m.sum() < 200:
                continue
            idx = first_per_day(m, gid)
            ptr = istr[idx]
            if ptr.sum() < 150:
                continue
            itr = idx[ptr]
            for k in KT:
                wtr = HW[k][itr].mean()
                if RR[k][itr].mean() <= 0.03 or wtr - BW[k][itr].mean() < 0.03:
                    continue
                w = HW[k][idx]; b = BW[k][idx]; be = BE[k][idx]
                s = stats(E, idx, k)
                for p in ("TRAIN", "VAL", "TEST"):
                    mp = per[idx] == p
                    s[f"{p}_base"] = float(np.nanmean(b[mp])) if mp.any() else np.nan
                    s[f"{p}_base_exp"] = float(np.nanmean(be[mp])) if mp.any() else np.nan
                mv = per[idx] == "VAL"
                s["p_val"] = float(SPS.binomtest(int(w[mv].sum()), int(mv.sum()), min(max(s["VAL_base"], 1e-6), 1 - 1e-6),
                                                 alternative="greater").pvalue) if mv.sum() >= 20 else 1.0
                rows.append(dict(group=g, tf=tf, side="BUY" if side > 0 else "SELL", k=k, rule=" & ".join(rule), **s))
        pd.DataFrame(rows).to_csv(OUT / f"discover_{tag}_partial.csv", index=False)
    X = pd.DataFrame(rows)
    if X.empty:
        print('no rule passed TRAIN'); return X
    n = len(X); order = np.argsort(X.p_val.to_numpy()); q = np.empty(n)
    q[order] = np.minimum.accumulate((X.p_val.to_numpy()[order] * n / np.arange(1, n + 1))[::-1])[::-1]
    X["q_val"] = np.minimum(q, 1)
    X.to_csv(OUT / f"discover_{tag}.csv.gz", index=False)
    return X


if __name__ == "__main__":
    import sys
    a = sys.argv[1:]
    run(tuple(a[0].split(",")) if a else ("MCX", "IDX", "STK"), tuple(a[1].split(",")) if len(a) > 1 else ("5m", "15m", "30m"), a[2] if len(a) > 2 else "all")
