"""QR-003 results: combine every method's rules, compare each with the base rate of the SAME trade taken every day (so drift is
not mistaken for skill), remove duplicates, rank on pre-2022 evidence only, and show 2022-26 (TEST) and Nov-2026 (FWD).
python -m research.qr3.report"""
from pathlib import Path

import numpy as np
import pandas as pd

from research.qr3 import data as D, discover as DS

RES = Path("/home/claude/rd/qr3")
OUT = Path(__file__).parent / "results"; OUT.mkdir(exist_ok=True)
ENTRY_TXT = {"NEXT": "buy/sell at the next session's open",
             "LIMIT25": "limit order 0.25 x ATR better than the signal close, valid 2 sessions (skip if not filled)",
             "LIMIT50": "limit order 0.5 x ATR better than the signal close, valid 3 sessions (skip if not filled)",
             "CONFIRM": "wait one session; enter at its close only if it closed in the trade's direction",
             "REJECT": "wait one session; enter at its close only if it first moved >= 0.3 x ATR against the trade and then closed in the trade's direction"}


def load():
    fs = [pd.read_parquet(p) for p in sorted(RES.glob("found_*.parquet"))]
    A = pd.concat([f for f in fs if len(f)], ignore_index=True)
    A = A[A.side.isin(["BUY", "SELL"])]
    return A


def base_rates(A):
    rows = []
    for sym in A.sym.unique():
        d, F, a, oc = DS.prepare(sym)
        split = d.split.to_numpy(); allm = np.ones(len(d), bool)
        for side in ("BUY", "SELL"):
            R, X = oc[1 if side == "BUY" else -1]
            for p in A[(A.sym == sym) & (A.side == side)].cfg.unique():
                ev = DS.evaluate(allm, R[p], X[p], split, d.time); ev.pop("trades")
                rows.append(dict(sym=sym, side=side, cfg=p, **{f"base_{k}": v for k, v in ev.items() if k.endswith(("_win", "_mean"))}))
    return pd.DataFrame(rows)


def jacc(a, b):
    a, b = set(a), set(b)
    return len(a & b) / max(1, len(a | b))


def run():
    A = load()
    n_raw = len(A)
    Bs = base_rates(A)
    A = A.merge(Bs, on=["sym", "side", "cfg"], how="left")
    A["pre_score"] = np.minimum(A.DISC_win, A.VAL_win)
    A["lift_DISC"] = A.DISC_win - A.base_DISC_win; A["lift_VAL"] = A.VAL_win - A.base_VAL_win
    A["lift_TEST"] = A.TEST_win - A.base_TEST_win
    # credible: beats the every-day base rate of the same trade by >= 5 points in BOTH pre-2022 periods
    A["beats_base_pre2022"] = (A.lift_DISC >= 0.05) & (A.lift_VAL >= 0.05)
    # one setting per rule: the best pre-2022 (never TEST)
    A = A.sort_values(["pre_score", "VAL_n"], ascending=False)
    A = A.drop_duplicates(["sym", "side", "rule"])
    # remove rules that trade (almost) the same days as a better pre-2022 rule
    keep = []
    for (sym, side), g in A.groupby(["sym", "side"], sort=False):
        kept = []
        for _, r in g.iterrows():
            if any(jacc(r.trade_idx, k.trade_idx) > 0.6 for k in kept):
                continue
            kept.append(r)
        keep += kept
    U = pd.DataFrame(keep)
    U["entry_how"] = U.entry.map(ENTRY_TXT)
    U["stop"] = U.stop_atr.map(lambda k: f"{k:g} x ATR20 (daily) from the fill")
    U["target"] = [f"{rr:g}R = {rr * k:g} x ATR20" for rr, k in zip(U.rr, U.stop_atr)]
    U["holding"] = U.hold_days.map(lambda h: f"up to {h} session{'s' if h > 1 else ''}, exit at that close")
    cols = ["sym", "side", "method", "rule", "entry", "entry_how", "stop", "target", "holding", "hold_days", "stop_atr", "rr",
            "DISC_n", "DISC_win", "DISC_mean", "VAL_n", "VAL_win", "VAL_mean", "TEST_n", "TEST_win", "TEST_mean", "TEST_pf", "TEST_per_month",
            "FWD_n", "FWD_win", "FWD_mean", "base_DISC_win", "base_VAL_win", "base_TEST_win", "lift_TEST", "beats_base_pre2022", "pre_score"]
    U = U[cols]
    U.to_csv(OUT / "qr3_all_rules.csv", index=False)
    cred = U[U.beats_base_pre2022]
    # top 10 per commodity: ranked by pre-2022 evidence only (credible rules, >= 10 trades in 2022-26 to have something to show)
    top = (cred[cred.TEST_n >= 10].sort_values(["pre_score", "VAL_n"], ascending=False).groupby("sym").head(10))
    top.to_csv(OUT / "qr3_top10_per_commodity.csv", index=False)
    # accuracy buckets on 2022-26 (positive net expectancy, >= 10 trades) – credible rules only
    b = cred[(cred.TEST_mean > 0) & (cred.TEST_n >= 10)].copy()
    b["bucket"] = pd.cut(b.TEST_win, [0.65, 0.70, 0.75, 0.80, 1.0001], right=False, labels=["65-70%", "70-75%", "75-80%", "80%+"])
    b = b[b.bucket.notna()].sort_values("TEST_win", ascending=False)
    b.to_csv(OUT / "qr3_accuracy_buckets.csv", index=False)
    summ = dict(rules_passing_disc_val=n_raw, distinct_rules=len(U), credible_beating_base=len(cred),
                credible_test_beats_base=float((cred.lift_TEST > 0).mean()), credible_test_mean_pos=float((cred.TEST_mean > 0).mean()),
                buckets=b.bucket.value_counts().sort_index().to_dict())
    print(summ)
    print(top[["sym", "side", "method", "rule", "entry", "stop_atr", "rr", "hold_days", "DISC_win", "VAL_win", "TEST_n", "TEST_win", "base_TEST_win",
               "TEST_mean", "TEST_per_month", "FWD_n", "FWD_win"]].round(3).to_string())
    return U, top, b, summ


if __name__ == "__main__":
    run()
