"""QR-004 (owner 2-Dec-2026: "intraday BUY / SELL winning strategy 65-70 %, commodity first").
Source: the QR-001 screen of ~5 M signal x filter x exit combinations, intraday timeframes only (5m, 10m, 15m, 30m, 1h
session-bound), stops ATR1 / ATR1.5 / ATR2 only (no tiny candle / swing stops), fixed targets 0.5R..1.5R.
1. choose on TRAIN (2022-24) + VAL (2025) only: >= 80 trades, win >= 65 % overall and >= 62 % in each, mean R > 0 in each
2. re-score the chosen ones with the corrected engine and REALISTIC costs (statutory + measured live bid-ask spread)
3. compare with random entries (every bar, same commodity / timeframe / side / stop / target) - the level a strategy must beat
4. report 2026 (TEST) and Nov-2026 (FWD); never used for a choice.   python -m research.qr4.intraday"""
from pathlib import Path
import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from research.qr import data as D, exits as X, filters as FL, screen as SC, signals as SG

SCR = Path("/home/claude/rd/qr/screen")
OUT = Path(__file__).parent / "results"; OUT.mkdir(exist_ok=True)
TFS = ["5m", "10m", "15m", "30m", "1hI"]
SPREAD_TICKS = {"GOLD": 33, "SILVER": 56, "CRUDEOIL": 2, "COPPER": 7, "ZINC": 6}
SCHEMES = [f"{s}|{e}" for s in ("ATR1", "ATR1.5", "ATR2") for e in ("0.5R", "0.75R", "1R", "1.25R", "1.5R")]
D.cost_frac = lambda sym, price: D.STAT + SPREAD_TICKS[sym] * D.TICK[sym] / np.asarray(price, float)   # realistic costs


def select():
    rows = []
    for sym in D.SYMS:
        for tf in TFS:
            t = pq.read_table(SCR / f"{sym}_{tf}.parquet", filters=[("scheme", "in", SCHEMES)]).to_pandas()
            for c in ("TRAIN", "VAL"):
                t[f"{c}_win"] = t[f"{c}_w"] / t[f"{c}_n"].clip(lower=1); t[f"{c}_mean"] = t[f"{c}_sumR"] / t[f"{c}_n"].clip(lower=1)
            n = t.TRAIN_n + t.VAL_n
            t["TRVAL_win"] = (t.TRAIN_w + t.VAL_w) / n.clip(lower=1); t["TRVAL_mean"] = (t.TRAIN_sumR + t.VAL_sumR) / n.clip(lower=1)
            k = t[(n >= 80) & (t.TRVAL_win >= 0.65) & (t.TRAIN_win >= 0.62) & (t.VAL_win >= 0.62) & (t.TRAIN_mean > 0) & (t.VAL_mean > 0) & (t.VAL_n >= 20)]
            k = k.sort_values("TRVAL_mean", ascending=False).drop_duplicates(["signal", "side", "filters"]).groupby("side").head(25)
            rows.append(k[["sym", "tf", "signal", "side", "scheme", "filters", "TRAIN_n", "TRAIN_win", "VAL_n", "VAL_win", "TRVAL_win", "TRVAL_mean"]].astype({"sym": str, "tf": str, "signal": str, "scheme": str, "filters": str}))
            print(f"[qr4] {sym} {tf}: {len(t):,} intraday combos, {len(k)} chosen on 2022-25", flush=True)
    S = pd.concat(rows, ignore_index=True); S.to_csv(OUT / "chosen_on_2022_25.csv", index=False)
    return S


def stats(rr, sp):
    o = {}
    for k in ("TRAIN", "VAL", "TEST", "FWD"):
        z = rr[sp == k]
        o[f"{k}_n"] = len(z); o[f"{k}_win"] = float((z > 0).mean()) if len(z) else np.nan; o[f"{k}_mean"] = float(z.mean()) if len(z) else np.nan
        if k == "TEST" and len(z):
            neg = z[z <= 0].sum(); o["TEST_pf"] = float(z[z > 0].sum() / -neg) if neg < 0 else np.inf
            eq = np.cumsum(z); o["TEST_maxdd"] = float(np.max(np.maximum.accumulate(np.r_[0, eq]) - np.r_[0, eq]))
    return o


def rescore(S):
    out = []
    for (sym, tf), g in S.groupby(["sym", "tf"]):
        f = SG.context(sym, tf)
        sigs = {nm: (b, s) for nm, fam, gg, b, s in SG.build(f, sym)}
        F = FL.build(f)
        split = f.split.to_numpy(); tmin = f.time.to_numpy()
        months = (D.TEST_END - D.VAL_END).days / 30.44
        oc = X.outcomes(f, sym, True, 0)
        base_cache = {}
        for _, r in g.iterrows():
            sd = 1 if int(r.side) > 0 else -1
            m = sigs[r.signal][0 if sd > 0 else 1].copy()
            for fn in [x for x in str(r.filters).split("+") if x and x not in ("nan", "")]:
                m &= F[fn][1] if sd > 0 else F[fn][2]
            R, Xx = oc[sd]; s = SC.SCH.index(r.scheme)
            idx, rr = X.trades(m, R[s], Xx[s])
            o = stats(rr, split[idx] if len(idx) else np.array([]))
            key = (sd, s)
            if key not in base_cache:                      # random entries: every bar, same setting
                bi, br = X.trades(np.ones(len(f), bool), R[s], Xx[s])
                base_cache[key] = stats(br, split[bi])
            b = base_cache[key]
            out.append(dict(sym=sym, tf=tf.replace("1hI", "1h (intraday)"), side="BUY" if sd > 0 else "SELL", signal=r.signal,
                            filters="" if str(r.filters) in ("nan", "") else r.filters, scheme=r.scheme, **o,
                            TEST_per_month=o["TEST_n"] / months, **{f"rand_{k}_win": b[f"{k}_win"] for k in ("TRAIN", "VAL", "TEST")},
                            **{f"rand_{k}_mean": b[f"{k}_mean"] for k in ("TRAIN", "VAL", "TEST")}))
        print(f"[qr4] re-scored {sym} {tf}: {len(g)}", flush=True)
    Rz = pd.DataFrame(out)
    Rz["lift_TEST"] = Rz.TEST_win - Rz.rand_TEST_win
    Rz.to_csv(OUT / "intraday_rescored.csv", index=False)
    return Rz


def report(Rz):
    pre = (Rz.TRAIN_win >= 0.62) & (Rz.VAL_win >= 0.62) & (Rz.TRAIN_mean > 0) & (Rz.VAL_mean > 0)        # still holds with real costs
    Rz["holds_2022_25_real_costs"] = pre
    ok = Rz[pre & (Rz.TEST_n >= 30)]
    print(f"chosen {len(Rz)} · still pass 2022-25 with real costs {pre.sum()} · with >= 30 trades in 2026 {len(ok)}")
    print("2026: win >= 65 % and mean > 0:", ((ok.TEST_win >= 0.65) & (ok.TEST_mean > 0)).sum(), "· beat random entries:", (ok.lift_TEST > 0).mean().round(3))
    b = ok[(ok.TEST_mean > 0) & (ok.TEST_win >= 0.65)].copy()
    b["bucket"] = pd.cut(b.TEST_win, [0.65, 0.70, 0.75, 0.80, 1.0001], right=False, labels=["65-70%", "70-75%", "75-80%", "80%+"])
    b = b.sort_values("TEST_win", ascending=False)
    b.to_csv(OUT / "intraday_2026_buckets.csv", index=False)
    top = ok.assign(pre=np.minimum(ok.TRAIN_win, ok.VAL_win)).sort_values("pre", ascending=False).groupby("sym").head(10)
    top.to_csv(OUT / "intraday_top10_per_commodity.csv", index=False)
    cols = ["sym", "tf", "side", "signal", "filters", "scheme", "TRAIN_win", "VAL_win", "TEST_n", "TEST_win", "rand_TEST_win", "TEST_mean", "TEST_pf", "TEST_per_month", "FWD_n", "FWD_win", "FWD_mean"]
    print(b.bucket.value_counts().sort_index().to_dict())
    print(b[cols].round(3).head(40).to_string())


if __name__ == "__main__":
    S = select(); Rz = rescore(S); report(Rz)
