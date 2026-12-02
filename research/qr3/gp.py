"""QR-003 symbolic regression / genetic programming with strict complexity limits (gplearn SymbolicClassifier, programs of
depth <= 4, strong parsimony penalty, 12 interpretable inputs). One formula per commodity x side x trade setting, evolved on
DISC only; the trading threshold (probability) is chosen on DISC, then the rule must hold on VAL. TEST / FWD reported.
python -m research.qr3.gp"""
from pathlib import Path

import numpy as np
import pandas as pd

from research.qr3 import data as D, discover as DS

RES = Path("/home/claude/rd/qr3")
COLS = ["r5", "r20", "r60", "pos20", "pos250", "compress", "d_sma50", "slope20", "accel", "clv", "z20", "rsi"]
SETTINGS = [("NEXT", 1.0, 1.0, 3), ("NEXT", 1.0, 1.0, 10), ("LIMIT25", 1.0, 1.0, 5), ("LIMIT50", 1.0, 1.0, 10),
            ("NEXT", 1.5, 1.0, 15), ("REJECT", 1.0, 1.0, 5)]


def run():
    from gplearn.genetic import SymbolicClassifier
    rows = []
    for sym in D.SYMS:
        d, F, a, oc = DS.prepare(sym)
        split = d.split.to_numpy(); disc = split == "DISC"
        Xf = F[COLS].to_numpy(float); ok = ~np.isnan(Xf).any(1)
        mu, sd_ = Xf[disc & ok].mean(0), Xf[disc & ok].std(0); Z = np.nan_to_num((Xf - mu) / sd_)
        for side in (1, -1):
            R, X = oc[side]
            for e, k, rr, h in SETTINGS:
                p = DS.CFG.index((DS.E.ENTRIES.index(e), k, rr, h))
                tr = disc & ok & ~np.isnan(R[p])
                if tr.sum() < 300:
                    continue
                y = (R[p][tr] > 0).astype(int)
                m = SymbolicClassifier(population_size=600, generations=15, tournament_size=20, init_depth=(1, 3), parsimony_coefficient=0.005,
                                       function_set=("add", "sub", "mul", "max", "min", "neg"), feature_names=COLS, max_samples=0.8,
                                       random_state=1, n_jobs=1).fit(Z[tr], y)
                if m._program.length_ > 15:
                    continue
                pr = np.full(len(d), np.nan); pr[ok] = m.predict_proba(Z[ok])[:, 1]
                for q in (0.6, 0.7, 0.8, 0.9):
                    th = np.nanquantile(pr[tr], q)                 # trade the top (1-q) share of DISC days
                    mask = ok & (pr >= th)
                    ev = DS.evaluate(mask, R[p], X[p], split, d.time)
                    if DS.passes(ev):
                        idx, r_ = ev.pop("trades")
                        rows.append(dict(method="GP", sym=sym, side="BUY" if side > 0 else "SELL",
                                         rule=f"score = {m._program} (inputs standardised on 2006-16) >= {th:.3f}", cfg=p, entry=e, stop_atr=k, rr=rr,
                                         hold_days=h, trade_idx=idx.tolist(), **ev))
        print(f"[gp] {sym}: {sum(r['sym'] == sym for r in rows)} rules passed DISC+VAL", flush=True)
    G = pd.DataFrame(rows); G.to_parquet(RES / "found_gp.parquet")
    return G


if __name__ == "__main__":
    run()
