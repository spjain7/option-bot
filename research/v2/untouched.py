"""V2 – untouched test of the frozen index SELL family on NIFTY / BANKNIFTY futures 5-minute data from 1-Mar-2023 to today
(never seen by any V2 step: research data ended 28-Feb-2023). Rules, features and simulation = alerts/v2idx_shadow.py
(the production shadow module, research parity 5,218 trades / 0 differences). Data = Angel front-month stitched 5-minute futures
(research-data branch), roll gaps ratio-adjusted the same way as the research 1-minute series (qr8 data._gap_adjust,
days 20-31, threshold 0.4 %). Warm-up from the first available day; trades counted from 1-Mar-2023 only.
python -m research.v2.untouched <path to shadow module dir> -> results/untouched_trades.csv, untouched_summary.csv"""
import glob
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from research.qr8 import data as D

OUT = Path(__file__).parent / "results"
START = pd.Timestamp("2023-03-01")
RNG = np.random.default_rng(5)


def load(name):
    f = sorted(glob.glob(f"research/data/angel/NFO/{name}*FUT_FIVE_MINUTE.csv"), key=lambda p: Path(p).stat().st_size)[-1]
    d = pd.read_csv(f, parse_dates=["time"])[["time", "open", "high", "low", "close", "volume"]]
    d = d.sort_values("time").drop_duplicates("time")
    t = d.time.dt.strftime("%H:%M"); d = d[(t >= "09:15") & (t < "15:30")]
    d = D._clean(d); d = D._gap_adjust(d, (20, 31), 0.004).reset_index(drop=True)
    d["day"] = d.time.dt.normalize()
    return d


def boot(T, col, B=4000):
    g = T.groupby("day")[col].agg(["sum", "count"]).to_numpy()
    i = RNG.integers(0, len(g), (B, len(g))); s = g[i, 0].sum(1) / g[i, 1].sum(1)
    return float(np.quantile(s, .025)), float(np.quantile(s, .975))


def main(mod_dir):
    sys.path.insert(0, mod_dir)
    import v2idx_shadow as S
    rows = []
    for name in ("NIFTY", "BANKNIFTY"):
        d5 = load(name)
        print(name, d5.time.min(), d5.time.max(), len(d5), flush=True)
        for day in sorted(d5.day.unique()):
            day = pd.Timestamp(day)
            if day < START or (d5.day == day).sum() < 70:
                continue
            for t in S.session_trades(d5, day):
                t.update(sym=name, day=day); rows.append(t)
    T = pd.DataFrame(rows); T["hit"] = (T.outcome == "TARGET").astype(float)
    T["cost_r"] = T.r_gross - T.r_net; T["r_2x"] = T.r_net - T.cost_r
    T.to_csv(OUT / "untouched_trades.csv", index=False)
    S_ = []
    for rid, g in T.groupby("rule"):
        r = g.r_net.to_numpy(); w, l = r[r > 0], r[r <= 0]
        S_.append(dict(rule=rid, n=len(g), per_month=len(g) / max(1, (g.day.max() - g.day.min()).days / 30.4), hit=g.hit.mean(),
                       profitable=(r > 0).mean(), exp=r.mean(), exp_2x=g.r_2x.mean(), pf=w.sum() / -l.sum() if l.sum() < 0 else np.inf,
                       max_dd=float((np.maximum.accumulate(np.r_[0, np.cumsum(r)])[1:] - np.cumsum(r)).max())))
    S_ = pd.DataFrame(S_)
    # research expectations per rule
    import json
    ref = {r["rid"]: r["research"] for r in S.CFG["rules"]}
    S_["research_test_hit"] = S_.rule.map(lambda x: ref[x]["test"][1]); S_["research_test_exp"] = S_.rule.map(lambda x: ref[x]["test"][2])
    S_.to_csv(OUT / "untouched_summary.csv", index=False)
    lo, hi = boot(T, "r_net"); wl, wh = boot(T, "hit")
    print(f"family: {len(T)} trades on {T.day.nunique()} days, hit {T.hit.mean():.3f} [{wl:.3f},{wh:.3f}], exp {T.r_net.mean():+.3f}R "
          f"[{lo:+.3f},{hi:+.3f}], 2x cost {T.r_2x.mean():+.3f}, rules positive {(S_.exp > 0).sum()}/{len(S_)}")
    for y, g in T.groupby(T.day.dt.year):
        print(y, len(g), round(g.hit.mean(), 3), round(g.r_net.mean(), 3))
    print(S_.sort_values("exp", ascending=False).round(3).to_string())


if __name__ == "__main__":
    main(sys.argv[1])
