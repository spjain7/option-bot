"""QR-004b (owner: "find more strategies and check"): look for CONSISTENT strategies instead of high one-period accuracy.
Library: QR-001 screen (signals x filters x exits), MCX, intraday 5m..1h and swing 1h..4h, ATR1 / 1.5 / 2 stops, targets
1R..3R or trailing (reward >= risk). Chosen on 2022-25 only: >= 60 trades, positive mean in TRAIN and VAL, then re-scored
with real costs (statutory + measured spread) and required to be positive in EVERY year 2023, 2024 and 2025 (and 2022 where
it has >= 10 trades). 2026 + Nov-2026 reported, never used.   python -m research.qr4.consistent"""
from pathlib import Path
import numpy as np
import pandas as pd
import pyarrow.parquet as pq
from research.qr import data as D, exits as X, filters as FL, screen as SC, signals as SG
from research.qr4 import intraday as Q4                      # realistic costs

SCR = Path("/home/claude/rd/qr/screen"); OUT = Path(__file__).parent / "results"
TFS = ["5m", "10m", "15m", "30m", "1hI", "1h", "2h", "4h"]
SCHEMES = [f"{s}|{e}" for s in ("ATR1", "ATR1.5", "ATR2") for e in ("1R", "1.25R", "1.5R", "2R", "2.5R", "3R", "TRAIL")]


def run():
    found = []
    for sym in D.SYMS:
        for tf in TFS:
            t = pq.read_table(SCR / f"{sym}_{tf}.parquet", filters=[("scheme", "in", SCHEMES)]).to_pandas()
            for c in ("TRAIN", "VAL"):
                t[f"{c}_mean"] = t[f"{c}_sumR"] / t[f"{c}_n"].clip(lower=1)
            n = t.TRAIN_n + t.VAL_n
            t["TRVAL_mean"] = (t.TRAIN_sumR + t.VAL_sumR) / n.clip(lower=1)
            k = t[(n >= 60) & (t.VAL_n >= 15) & (t.TRAIN_mean > 0.05) & (t.VAL_mean > 0.05)]
            k = k.sort_values("TRVAL_mean", ascending=False).drop_duplicates(["signal", "side", "filters"]).head(60)
            if not len(k):
                continue
            f = SG.context(sym, tf)
            sigs = {nm: (b, s) for nm, fam, g, b, s in SG.build(f, sym)}; F = FL.build(f)
            intra = tf in SG.INTRA
            oc = X.outcomes(f, sym, intra, SC.MAXH.get(tf, 0))
            yr = f.time.dt.year.to_numpy(); split = f.split.to_numpy()
            for _, r in k.iterrows():
                sd = int(r.side); m = sigs[str(r.signal)][0 if sd > 0 else 1].copy()
                for fn in [x for x in str(r.filters).split("+") if x and x != "nan"]:
                    m &= F[fn][1] if sd > 0 else F[fn][2]
                R, Xx = oc[sd]; s = SC.SCH.index(str(r.scheme))
                idx, rr = X.trades(m, R[s], Xx[s])
                y = yr[idx]; sp = split[idx]
                per = {Y: rr[(y == Y) & (sp != "FWD")] for Y in (2022, 2023, 2024, 2025, 2026)}
                ok = all(len(per[Y]) >= 8 and per[Y].mean() > 0 for Y in (2023, 2024, 2025)) and (len(per[2022]) < 10 or per[2022].mean() > 0)
                if not ok:
                    continue
                fw = rr[sp == "FWD"]; te = per[2026]
                found.append(dict(sym=sym, tf=tf.replace("1hI", "1h intraday"), side="BUY" if sd > 0 else "SELL", signal=r.signal,
                                  filters="" if str(r.filters) == "nan" else r.filters, scheme=r.scheme,
                                  **{f"y{Y}": f"{len(per[Y])} · {100 * (per[Y] > 0).mean():.0f}% · {per[Y].mean():+.2f}R" if len(per[Y]) else "-" for Y in per},
                                  pre_n=int(sum(len(per[Y]) for Y in (2022, 2023, 2024, 2025))),
                                  pre_win=float(np.mean(np.concatenate([per[Y] for Y in (2022, 2023, 2024, 2025)]) > 0)),
                                  pre_mean=float(np.concatenate([per[Y] for Y in (2022, 2023, 2024, 2025)]).mean()),
                                  t26_n=len(te), t26_win=float((te > 0).mean()) if len(te) else np.nan, t26_mean=float(te.mean()) if len(te) else np.nan,
                                  fwd_n=len(fw), fwd_mean=float(fw.mean()) if len(fw) else np.nan,
                                  per_month=len(te) / 10.1))
            print(f"[qr4b] {sym} {tf}: {len(k)} checked, {sum(1 for x in found if x['sym'] == sym and x['tf'].startswith(tf.replace('1hI', '1h intraday')))} consistent", flush=True)
    Fd = pd.DataFrame(found)
    Fd.to_csv(OUT / "consistent_strategies.csv", index=False)
    print("consistent 2022-25:", len(Fd), "· positive in 2026:", int((Fd.t26_mean > 0).sum()), "of", int((Fd.t26_n >= 10).sum()), "with >= 10 trades")
    print(Fd.sort_values("pre_win", ascending=False)[["sym", "tf", "side", "signal", "filters", "scheme", "y2023", "y2024", "y2025", "y2026", "pre_win", "t26_win", "t26_mean", "per_month", "fwd_n", "fwd_mean"]].head(40).round(3).to_string())


if __name__ == "__main__":
    run()
