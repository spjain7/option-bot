"""QR-003 reality check: would rules with no information produce the same 2022-26 accuracy? Each credible rule's 2022-26 signal
days are shifted by a random number of sessions (circular, within 2022-26), keeping its trade setting and frequency; repeated
20 times. If real rules land in the 65 / 70 / 75 / 80 % buckets no more often than their shifted copies, the buckets are luck.
Also: the selective 'agreement' model - trade only when several different pre-2022-credible rules fire on the same day.
python -m research.qr3.placebo"""
from pathlib import Path
import numpy as np
import pandas as pd
from research.qr3 import discover as DS

OUT = Path(__file__).parent / "results"
RES = Path("/home/claude/rd/qr3")


def run(reps=20):
    U = pd.read_csv(OUT / "qr3_all_rules.csv")
    A = pd.concat([pd.read_parquet(p) for p in RES.glob("found_*.parquet")], ignore_index=True)
    A = A.drop_duplicates(["sym", "side", "rule", "cfg"])
    key = U.set_index(["sym", "side", "rule", "entry", "stop_atr", "rr", "hold_days"]).index
    A["k"] = list(zip(A.sym, A.side, A.rule, A.entry, A.stop_atr, A.rr, A.hold_days))
    A = A[A.k.isin(set(key))]
    A = A.merge(U[["sym", "side", "rule", "beats_base_pre2022"]], on=["sym", "side", "rule"])
    A = A[A.beats_base_pre2022]
    rng = np.random.default_rng(0)
    real, fake = [], []
    agree_rows = []
    for sym, g in A.groupby("sym"):
        d, F, a, oc = DS.prepare(sym)
        split = d.split.to_numpy(); te = np.flatnonzero(split == "TEST")
        for _, r in g.iterrows():
            R, X = oc[1 if r.side == "BUY" else -1]
            idx = np.array(r.trade_idx, int)
            m = np.zeros(len(d), bool); m[idx] = True     # the rule's trade days (non-overlapping)
            mt = m[te]
            ev = DS.evaluate(m, R[r.cfg], X[r.cfg], split, d.time)
            real.append((ev["TEST_n"], ev["TEST_win"], ev["TEST_mean"]))
            for _ in range(reps):
                s = rng.integers(20, len(te) - 20)
                m2 = np.zeros(len(d), bool); m2[te] = np.roll(mt, s)
                e2 = DS.evaluate(m2, R[r.cfg], X[r.cfg], split, d.time)
                fake.append((e2["TEST_n"], e2["TEST_win"], e2["TEST_mean"]))
        # selective agreement: per side & setting, count credible rules firing per day (rule masks rebuilt from trade days is
        # not enough, so use the trade days as the firing days)
        for (side, cfg), h in g.groupby(["side", "cfg"]):
            if len(h) < 3:
                continue
            cnt = np.zeros(len(d))
            for _, r in h.iterrows():
                cnt[np.array(r.trade_idx, int)] += 1
            R, X = oc[1 if side == "BUY" else -1]
            for kmin in (2, 3, 4):
                ev = DS.evaluate(cnt >= kmin, R[cfg], X[cfg], split, d.time); ev.pop("trades")
                e, k, rr, hd = DS.cfg_name(cfg)
                agree_rows.append(dict(sym=sym, side=side, entry=e, stop_atr=k, rr=rr, hold_days=hd, min_rules=kmin, rules=len(h), **ev))
    def bucket(rows):
        x = pd.DataFrame(rows, columns=["n", "win", "mean"]); x = x[(x.n >= 10) & (x["mean"] > 0)]
        tot = len(rows)
        return {f">={t:.0%}": round(float((x.win >= t).sum()) / tot, 4) for t in (0.65, 0.70, 0.75, 0.80)}
    out = dict(rules=len(real), real_share=bucket(real), shifted_share=bucket(fake))
    print(out)
    Ag = pd.DataFrame(agree_rows)
    Ag.to_csv(OUT / "qr3_agreement_model.csv", index=False)
    ok = Ag[(Ag.DISC_n >= 30) & (Ag.DISC_win >= 0.6) & (Ag.VAL_n >= 15) & (Ag.VAL_win >= 0.6)]
    print("agreement models passing DISC+VAL:", len(ok), " with TEST n>=10:", (ok.TEST_n >= 10).sum(),
          " TEST win median", ok[ok.TEST_n >= 10].TEST_win.median())
    print(ok[ok.TEST_n >= 10].sort_values("TEST_win", ascending=False).head(15)[["sym", "side", "entry", "stop_atr", "rr", "hold_days", "min_rules", "rules",
          "DISC_n", "DISC_win", "VAL_n", "VAL_win", "TEST_n", "TEST_win", "TEST_mean"]].round(3).to_string())
    import json; (OUT / "qr3_placebo.json").write_text(json.dumps(out, indent=1))
    return out


if __name__ == "__main__":
    run()
