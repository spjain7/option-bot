"""Staged screening on TRAIN only (selection never looks at VAL / TEST / FWD; their statistics are stored alongside for the
later, separate validation step).
  stage 1  every signal x side x 55 exit schemes, no filter
  stage 2  top-3 exit schemes per signal/side (TRAIN mean R, >= 30 trades) x every single filter
  stage 3  top-300 stage-2 candidates per side x a second filter of a different group
  stage 4  top-100 stage-3 candidates per side x a third filter of a different group
Every evaluated candidate is written (sym, tf, signal, side, filters, scheme, n / wins / sumR / sumWin / sumLoss / maxDD /
max losing streak per split).   python -m research.qr.screen [sym ...]"""
import sys
import time
from itertools import combinations
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import pandas as pd
from numba import njit

from research.qr import exits as X
from research.qr import filters as FL
from research.qr import signals as SG

OUT = Path("/home/claude/rd/qr/screen")
TFS = ["3m", "5m", "10m", "15m", "30m", "1hI", "1h", "2h", "4h", "1d"]
MAXH = {"1h": 24, "2h": 24, "4h": 20, "1d": 15}
SPL = {"TRAIN": 0, "VAL": 1, "TEST": 2, "FWD": 3}
MIN_TRAIN = 30
K2, K3 = 300, 100
SCH = X.scheme_names()


@njit(cache=True)
def eval_idx(idx, R, Xx, split, sch):
    """idx: signal bars (sorted). For each scheme row in sch: non-overlapping trades -> stats per split (4 x 7)."""
    out = np.zeros((len(sch), 4, 7))
    for q in range(len(sch)):
        s = sch[q]; busy = -1
        peak = np.zeros(4); eq = np.zeros(4); cl = np.zeros(4)
        for t in range(len(idx)):
            i = idx[t]
            if i <= busy:
                continue
            r = R[s, i]
            if np.isnan(r):
                continue
            p = split[i]
            out[q, p, 0] += 1
            if r > 0:
                out[q, p, 1] += 1; out[q, p, 3] += r; cl[p] = 0
            else:
                out[q, p, 4] += r; cl[p] += 1
                if cl[p] > out[q, p, 6]:
                    out[q, p, 6] = cl[p]
            out[q, p, 2] += r
            eq[p] += r
            if eq[p] > peak[p]:
                peak[p] = eq[p]
            if peak[p] - eq[p] > out[q, p, 5]:
                out[q, p, 5] = peak[p] - eq[p]
            busy = Xx[s, i]
    return out


COLS = [f"{sp}_{m}" for sp in SPL for m in ("n", "w", "sumR", "sumW", "sumL", "dd", "cl")]


def _rows(meta, st):
    flat = st.reshape(len(st), -1)
    d = pd.DataFrame(flat.astype(np.float32), columns=COLS)
    for k, v in meta.items():
        d.insert(0, k, v)
    return d


def run_one(job):
    sym, tf = job
    p = OUT / f"{sym}_{tf}.parquet"
    if p.exists():
        return str(p), 0
    t0 = time.time()
    f = SG.context(sym, tf)
    sigs = SG.build(f, sym)
    F = FL.build(f)
    intraday = tf in SG.INTRA
    oc = X.outcomes(f, sym, intraday, MAXH.get(tf, 0))
    split = f["split"].map(SPL).to_numpy(np.int64)
    allsch = np.arange(len(SCH), dtype=np.int64)
    parts = []; stage2 = {1: [], -1: []}
    for name, fam, grp, bm, sm in sigs:
        for sd, m in ((1, bm), (-1, sm)):
            idx = np.flatnonzero(m).astype(np.int64)
            if len(idx) < 10:
                continue
            R, Xx = oc[sd]
            st = eval_idx(idx, R, Xx, split, allsch)
            parts.append(_rows(dict(stage=1, filters="", scheme=SCH, side=sd, group=grp, family=fam, signal=name, tf=tf, sym=sym), st))
            mr = np.where(st[:, 0, 0] >= MIN_TRAIN, st[:, 0, 2] / np.maximum(st[:, 0, 0], 1), -9)
            top = np.argsort(-mr)[:3]
            top = top[mr[top] > -9].astype(np.int64)
            if not len(top):
                continue
            for fn, (fg, fb, fs) in F.items():
                fm = fb if sd > 0 else fs
                j = idx[fm[idx]]
                if len(j) < 10:
                    continue
                st2 = eval_idx(j, R, Xx, split, top)
                d = _rows(dict(stage=2, filters=fn, scheme=[SCH[k] for k in top], side=sd, group=grp, family=fam, signal=name, tf=tf, sym=sym), st2)
                parts.append(d)
                for q, k in enumerate(top):
                    n_ = st2[q, 0, 0]
                    if n_ >= MIN_TRAIN:
                        stage2[sd].append((st2[q, 0, 2] / n_, name, fn, int(k), fg))
    # stages 3-4: add filters of other groups to the best TRAIN candidates
    sig_by = {(nm, 1): bm for nm, fam_, g_, bm, sm in sigs} | {(nm, -1): sm for nm, fam_, g_, bm, sm in sigs}
    meta_by = {nm: (fam_, g_) for nm, fam_, g_, bm, sm in sigs}
    for sd in (1, -1):
        R, Xx = oc[sd]
        best = sorted(stage2[sd], reverse=True)[:K2]
        s3 = []; seen = set()
        for _, nm, fn, k, fg in best:
            base = sig_by[(nm, sd)] & (F[fn][1] if sd > 0 else F[fn][2])
            for fn2, (fg2, fb2, fs2) in F.items():
                if fg2 == fg or (nm, k, frozenset((fn, fn2))) in seen:
                    continue
                seen.add((nm, k, frozenset((fn, fn2))))
                m = base & (fb2 if sd > 0 else fs2)
                j = np.flatnonzero(m).astype(np.int64)
                if len(j) < 10:
                    continue
                st3 = eval_idx(j, R, Xx, split, np.array([k], np.int64))
                fam, g = meta_by[nm]
                parts.append(_rows(dict(stage=3, filters=f"{fn}+{fn2}", scheme=[SCH[k]], side=sd, group=g, family=fam, signal=nm, tf=tf, sym=sym), st3))
                if st3[0, 0, 0] >= MIN_TRAIN:
                    s3.append((st3[0, 0, 2] / st3[0, 0, 0], nm, fn, fn2, k, {fg, fg2}))
        seen4 = set()
        for _, nm, fn, fn2, k, gs in sorted(s3, reverse=True)[:K3]:
            base = sig_by[(nm, sd)] & (F[fn][1] if sd > 0 else F[fn][2]) & (F[fn2][1] if sd > 0 else F[fn2][2])
            for fn3, (fg3, fb3, fs3) in F.items():
                if fg3 in gs or (nm, k, frozenset((fn, fn2, fn3))) in seen4:
                    continue
                seen4.add((nm, k, frozenset((fn, fn2, fn3))))
                m = base & (fb3 if sd > 0 else fs3)
                j = np.flatnonzero(m).astype(np.int64)
                if len(j) < 10:
                    continue
                st4 = eval_idx(j, R, Xx, split, np.array([k], np.int64))
                fam, g = meta_by[nm]
                parts.append(_rows(dict(stage=4, filters=f"{fn}+{fn2}+{fn3}", scheme=[SCH[k]], side=sd, group=g, family=fam, signal=nm, tf=tf, sym=sym), st4))
    out = pd.concat(parts, ignore_index=True)
    for c_ in ("sym", "tf", "signal", "family", "group", "scheme", "filters"):
        out[c_] = out[c_].astype("category")
    out["side"] = out["side"].astype(np.int8); out["stage"] = out["stage"].astype(np.int8)
    OUT.mkdir(parents=True, exist_ok=True)
    out.to_parquet(p, compression="zstd")
    print(f"[screen] {sym} {tf}: {len(sigs)} signals, {len(F)} filters, {len(out):,} candidates in {time.time() - t0:.0f}s", flush=True)
    return str(p), len(out)


def main(argv):
    syms = argv or ["GOLD", "SILVER", "CRUDEOIL", "COPPER", "ZINC"]
    jobs = [(s, tf) for tf in TFS for s in syms]
    with Pool(2, maxtasksperchild=1) as pool:
        tot = sum(n for _, n in pool.imap_unordered(run_one, jobs))
    print("total candidates", tot)


if __name__ == "__main__":
    main(sys.argv[1:])
