"""V2 Phase 1 – HIT80 re-run with the two corrections; everything else (data, signals, filters, stops) unchanged.
  1. every target (0.5R, 1R, 2R, gross 0.5R) selects its OWN non-overlapping trades from its own exits
  2. purge: a TRAIN trade whose exit falls on/after the split date is dropped (no outcome leaks across the split)
Output research/v2/results/hit80_fixed_by_year.csv.gz + comparison with the original combos.  python -m research.v2.hit80_fixed"""
import itertools
from pathlib import Path
import numpy as np
import pandas as pd
from research.search import hit80_search as HS
from research.v2.ref_sim import sequential

OUT = Path(__file__).parent / "results"
KEYS = [0.5, 1.0, 2.0, "g05"]


def main():
    agg = {}
    rng = np.random.default_rng(7)
    for seg, tf, name, df in HS.datasets():
        df = df.reset_index(drop=True)
        if len(df) < 400:
            continue
        F = HS.features(df, tf); t = df["time"].to_numpy(); years = df["time"].dt.year.values; H = HS.MAXH[tf]
        for side, stop in itertools.product((1, -1), HS.STOPS):
            valid, res = HS.outcomes(df, F, side, stop, H)
            for ent, flt in itertools.product(HS.ENTRIES, HS.FILTERS):
                if ent == "random" and flt != "none":
                    continue
                sig = (F["L"] if side > 0 else F["S"])[ent] & HS.flt_mask(F, flt, side) & valid
                if ent == "random":
                    sig = sig & (rng.random(len(sig)) < 0.1)
                for key in KEYS:
                    ids = sequential(sig, res[key]["ex"])
                    if not len(ids):
                        continue
                    ent_t = t[ids]; ex_t = t[np.clip(res[key]["ex"][ids], 0, len(t) - 1)]
                    keep = ~((ent_t < np.datetime64(HS.SPLIT)) & (ex_t >= np.datetime64(HS.SPLIT)))
                    ids = ids[keep]
                    w = res[key]["win"][ids].astype(float); r = res[key]["r"][ids]
                    for y in np.unique(years[ids]):
                        m = years[ids] == y
                        k = (seg, tf, side, stop, ent, flt, str(key), int(y))
                        v = np.array([m.sum(), w[m].sum(), r[m].sum(), (r[m] ** 2).sum()])
                        agg[k] = agg[k] + v if k in agg else v
        print(seg, tf, name, len(agg), flush=True)
    A = pd.DataFrame([(*k, *v) for k, v in agg.items()],
                     columns=["seg", "tf", "side", "stop", "entry", "filter", "target", "year", "n", "wins", "r", "r2"])
    A.to_csv(OUT / "hit80_fixed_by_year.csv.gz", index=False)


if __name__ == "__main__":
    main()
