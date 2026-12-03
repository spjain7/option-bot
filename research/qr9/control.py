"""random-entry control for stage-2 exits: same 146 stocks, same side, same trend filter, same exit type; entry days drawn at
random among days that satisfy the trend filter (uptrend BUY / downtrend SELL), one trade at a time."""
from multiprocessing import Pool
import numpy as np, pandas as pd
from research.qr9 import grid as G, exits as X

RD = G.RD


def one(args):
    sym, side, ti, exs, seed = args
    P = pd.read_parquet(RD / "cash146.parquet", filters=[("symbol", "==", sym)]); d = G.adjusted(P, sym)
    if len(d) < 600:
        return []
    A, B, Cm, t200, atr = G.masks(d, side); rng = np.random.default_rng(seed)
    base = (t200 > 0) if ti else np.ones(len(d), bool)
    base[:210] = False
    out = []
    for ex in exs:
        for rep in range(3):
            sig = base & (rng.random(len(d)) < 0.03)
            T = X.simulate(d, side, sig, ex, 0, 0, atr)
            if T is not None:
                out.append(T.assign(exit_type=ex, side=side, ti=ti)[["period", "ret", "exit_type", "side", "ti"]])
    return out


def run(exs=("RSIREC", "ATR1/2", "MAREC", "FIX3/6", "T10", "T5", "ATR1/1")):
    syms = sorted(pd.read_parquet(RD / "cash146.parquet", columns=["symbol"]).symbol.unique())
    jobs = [(s, side, ti, exs, k) for k, s in enumerate(syms) for side, ti in ((1, 1), (-1, 0), (-1, 1))]
    res = []
    with Pool(8) as p:
        for r in p.imap_unordered(one, jobs):
            res += r
    R = pd.concat(res)
    g = R.groupby(["side", "ti", "exit_type", "period"]).ret.agg(n="size", win=lambda x: (x > 0).mean(), exp="mean").reset_index()
    g.to_csv(G.OUT / "random_control.csv", index=False)
    return g


if __name__ == "__main__":
    print(run().round(4).to_string())
