"""Ensembles of validated finalists (members chosen by TRAIN+VAL only; TEST and FWD stay out-of-sample).
Per commodity x side x timeframe with >= 3 finalists:
  2of3 / 3of5      a vote = member signal in the last 3 candles; enter when >= k members vote
  THEME_TMV        best trend + best breakout/reversal ('momentum') + best volume/OI member all voting
  THEME_TPO        best trend + best price-action + best volume/OI member all voting
  SCORE_xx         weighted score = sum of voting members' TRAIN mean R / sum of all members' (0-100); enter at >= xx
                   for xx in 60 65 70 75 80 85 90. The score is a ranking number, NOT a probability of winning.
Exit = the most common exit scheme among the members.   python -m research.qr.ensemble"""
import json
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd

from research.qr import exits as X
from research.qr import filters as FL
from research.qr import screen as SC
from research.qr import signals as SG

RES = Path("/home/claude/rd/qr")


def member_masks(f, sym, rows, sd):
    sigs = {nm: (bm, sm) for nm, fam, g, bm, sm in SG.build(f, sym)}
    F = FL.build(f)
    out = []
    for r in rows:
        m = sigs[r["signal"]][0 if sd > 0 else 1].copy()
        for fn in [x for x in str(r["filters"]).split("+") if x and x != "nan"]:
            m &= F[fn][1] if sd > 0 else F[fn][2]
        out.append(m)
    return out


def recent(m, w=3):
    return pd.Series(m.astype(float)).rolling(w, min_periods=1).max().to_numpy().astype(bool)


def run():
    D = pd.read_csv(RES / "finalists_detail.csv")
    D = D[(D.TRAIN_mean > 0) & (D.VAL_mean > 0)]
    rows = []
    for (sym, side, tf), g in D.groupby(["sym", "side", "tf"]):
        if len(g) < 3:
            continue
        sd = 1 if side == "BUY" else -1
        g = g.assign(sel=(g.TRAIN_mean * np.sqrt(g.TRAIN_n) + g.VAL_mean * np.sqrt(g.VAL_n))).sort_values("sel", ascending=False).head(5)
        f = SG.context(sym, tf)
        mem = g.to_dict("records")
        M = member_masks(f, sym, mem, sd)
        V = np.array([recent(m) for m in M])
        scheme = Counter(g.scheme).most_common(1)[0][0]
        oc = X.outcomes(f, sym, tf in SG.INTRA, SC.MAXH.get(tf, 0), sides=(sd,))
        R, Xx = oc[sd]; s = SC.SCH.index(scheme)
        split = f.split.to_numpy()
        trig = np.array([m for m in M]).any(0)                    # enter only on a bar where some member fires now
        ens = {}
        votes = V.sum(0)
        if len(M) >= 3:
            ens["2of3"] = trig & (V[:3].sum(0) >= 2)
        if len(M) >= 5:
            ens["3of5"] = trig & (votes >= 3)
        grp = {k: [i for i, r in enumerate(mem) if r["family"] and _grp(r["signal"]) == k] for k in ("trend", "mom", "pa", "voi")}
        if grp["trend"] and grp["mom"] and grp["voi"]:
            ens["THEME_TMV"] = trig & V[grp["trend"][0]] & V[grp["mom"][0]] & V[grp["voi"][0]]
        if grp["trend"] and grp["pa"] and grp["voi"]:
            ens["THEME_TPO"] = trig & V[grp["trend"][0]] & V[grp["pa"][0]] & V[grp["voi"][0]]
        wts = np.clip(g.TRAIN_mean.to_numpy(), 0, None); wts = wts / wts.sum() if wts.sum() > 0 else np.ones(len(M)) / len(M)
        score = (V * wts[:, None]).sum(0) * 100
        for th in (60, 65, 70, 75, 80, 85, 90):
            ens[f"SCORE_{th}"] = trig & (score >= th)
        for nm, m in ens.items():
            idx, rr = X.trades(m, R[s], Xx[s])
            sp = split[idx] if len(idx) else np.array([])
            r = dict(sym=sym, side=side, tf=tf, ensemble=nm, members=" | ".join(f"{x['signal']}[{x['filters']}]" for x in mem), scheme=scheme)
            for k in ("TRAIN", "VAL", "TEST", "FWD"):
                x = rr[sp == k] if len(idx) else np.array([])
                r[f"{k}_n"] = len(x); r[f"{k}_win"] = (x > 0).mean() if len(x) else np.nan; r[f"{k}_mean"] = x.mean() if len(x) else np.nan
            rows.append(r)
    E = pd.DataFrame(rows)
    E.to_csv(RES / "ensembles.csv", index=False)
    return E


def _grp(signal):
    s = signal.split("_")[0]
    if s in ("EMAX", "EMAPB", "ST", "ADXC", "MACDX", "MACDH", "ICHI", "HA", "DON", "MTF"):
        return "trend"
    if s in ("ORB", "PDHL", "PWHL", "INSIDE", "NR4", "NR7", "BBSQ", "TTM", "CPR", "VOLBO", "CONS", "RSI", "BB", "STO", "WR", "CCI", "ATREX", "Z", "LINREG", "VWAPMR"):
        return "mom"
    if s in ("PIN", "ENGULF", "STAR", "DOUBLE", "TRIPLE", "HS", "SWEEP", "FALSEBO", "BOS", "CHOCH", "FVG", "FIB", "SRREJ", "GAPFILL"):
        return "pa"
    if s in ("OI", "PODIV", "OBV", "MFI", "VP", "AVWAP", "VCLX"):
        return "voi"
    return "other"


if __name__ == "__main__":
    print(run().round(3).to_string())
