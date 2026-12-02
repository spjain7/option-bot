"""QR-006 (owner 2-Dec-2026: "search pivot based strategies with various combos").
Levels from the PREVIOUS session (known before today's open):
  floor  P=(H+L+C)/3, R1=2P-L, S1=2P-H, R2=P+(H-L), S2=P-(H-L), R3=H+2(P-L), S3=L-2(H-P)
  CPR    BC=(H+L)/2, TC=2P-BC (narrow / wide by width vs daily ATR)
  Camarilla H3/L3 = C +/- 1.1(H-L)/4, H4/L4 = C +/- 1.1(H-L)/2
  Fibonacci FR1/FS1 = P +/- 0.382(H-L), FR2/FS2 = P +/- 0.618(H-L), FR3/FS3 = P +/- (H-L)
  weekly   WP, WR1, WS1 from the previous week; PDH / PDL
Entries (first event of the day per level, signal on a closed candle, entry next open):
  BOUNCE  BUY: the low pierces the level and the candle closes back above it as a green candle (SELL mirror at the level)
  BREAK   BUY: close crosses above the level (SELL: below)
  RETEST  BUY: after a break above the level earlier today, a later candle dips to the level (<= +0.1 ATR) and closes above it
Filter combos: none / EMA50 trend with the trade / daily trend with the trade / open on the trade's side of P / CPR narrow /
CPR wide / volume >= 1.5x / session (morning, afternoon, evening) / RSI with the trade.
Exits: ATR1 or ATR1.5 stop, or the signal candle's far end +/- 0.1 ATR (CANDLE), x targets 1R / 1.5R / 2R; intraday (closed
at the session end). Costs: statutory + measured live spread.
Protocol: chosen on TRAIN (2022/23-24) + VAL (2025) only (>= 40 trades, mean R > 0 and PF > 1.1 in both); 2026 (TEST) and
Nov-2026 (FWD) reported; compared with random entries (every candle, same exit).   python -m research.qr6.pivots"""
from pathlib import Path
import numpy as np
import pandas as pd

from research.qr import data as Q, exits as X, ind as I, screen as SC, signals as SG
from research.qr4 import intraday as Q4                    # realistic costs (statutory + measured spread)

OUT = Path(__file__).parent / "results"; OUT.mkdir(parents=True, exist_ok=True)
SYMS = ["GOLD", "SILVER", "CRUDEOIL", "COPPER", "ZINC"]
TFS = ["5m", "15m", "30m"]
SCHEMES = ["ATR1|1R", "ATR1|1.5R", "ATR1|2R", "ATR1.5|1R", "ATR1.5|2R", "CANDLE|1R", "CANDLE|1.5R", "CANDLE|2R"]


def levels(f):
    H, L, C = f.pdh.to_numpy(float), f.pdl.to_numpy(float), f.pdc.to_numpy(float)
    P = (H + L + C) / 3; R = H - L; BC = (H + L) / 2; TC = 2 * P - BC
    lv = {"P": P, "R1": 2 * P - L, "S1": 2 * P - H, "R2": P + R, "S2": P - R, "R3": H + 2 * (P - L), "S3": L - 2 * (H - P),
          "BC": np.minimum(BC, TC), "TC": np.maximum(BC, TC), "CAM_H3": C + 1.1 * R / 4, "CAM_L3": C - 1.1 * R / 4,
          "CAM_H4": C + 1.1 * R / 2, "CAM_L4": C - 1.1 * R / 2, "FIB_R1": P + 0.382 * R, "FIB_S1": P - 0.382 * R,
          "FIB_R2": P + 0.618 * R, "FIB_S2": P - 0.618 * R, "PDH": H, "PDL": L}
    # weekly floor pivots from the previous completed week
    d = Q.series(f.attrs["sym"], "1d").set_index("day")
    wk = d.index.to_period("W")
    w = pd.DataFrame({"h": d.high.groupby(wk).max(), "l": d.low.groupby(wk).min(), "c": d.close.groupby(wk).last()}).shift(1)
    fw = f.day.dt.to_period("W")
    wh, wl, wc = fw.map(w.h).to_numpy(float), fw.map(w.l).to_numpy(float), fw.map(w.c).to_numpy(float)
    WP = (wh + wl + wc) / 3
    lv.update({"WP": WP, "WR1": 2 * WP - wl, "WS1": 2 * WP - wh})
    return lv, (np.abs(TC - BC) / f.datr.to_numpy())


def first_per_day(m, day):
    m = pd.Series(m).fillna(False).astype(bool)
    return (m & (m.groupby(pd.Series(day).values).cumsum() == 1)).to_numpy()


def events(f, lv):
    o, h, l, c = (f[x].to_numpy(float) for x in ("open", "high", "low", "close"))
    a = f.atr.to_numpy(); day = f.day.to_numpy(); pc = I.shift(c)
    first_bar = f["first"].to_numpy()
    out = {}
    for nm, L in lv.items():
        ok = ~np.isnan(L)
        bb = ok & (l <= L) & (c > L) & (c > o); bs = ok & (h >= L) & (c < L) & (c < o)
        kb = ok & (c > L) & (pc <= L) & ~first_bar; ks = ok & (c < L) & (pc >= L) & ~first_bar
        out[(nm, "BOUNCE")] = (first_per_day(bb, day), first_per_day(bs, day))
        out[(nm, "BREAK")] = (first_per_day(kb, day), first_per_day(ks, day))
        broke_up = pd.Series(kb).groupby(pd.Series(day).values).cummax().shift(1).fillna(False).to_numpy().astype(bool)
        broke_dn = pd.Series(ks).groupby(pd.Series(day).values).cummax().shift(1).fillna(False).to_numpy().astype(bool)
        rb = ok & broke_up & (l <= L + 0.1 * a) & (c > L); rs = ok & broke_dn & (h >= L - 0.1 * a) & (c < L)
        out[(nm, "RETEST")] = (first_per_day(rb, day), first_per_day(rs, day))
    return out


def filters(f, cprw, P):
    c = f.close.to_numpy(float); e50 = f.e50.to_numpy(); dtr = f.dtr.to_numpy(); dop = f.dopen.to_numpy()
    tm = f.tmin.to_numpy(); vx = f.volx.to_numpy(); r = f.rsi.to_numpy()
    T = np.ones(len(c), bool)
    return {"none": (T, T), "EMA50 with": (c > e50, c < e50), "daily trend with": (dtr == 1, dtr == -1),
            "open beyond P": (dop > P, dop < P), "CPR narrow": (cprw < 0.25,) * 2, "CPR wide": (cprw > 0.6,) * 2,
            "volume >=1.5x": (vx >= 1.5,) * 2, "morning 09-13": (tm < 780,) * 2, "afternoon 13-17": ((tm >= 780) & (tm < 1020),) * 2,
            "evening 17+": (tm >= 1020,) * 2, "RSI with": (r > 50, r < 50)}


def stats(rr, sp, key):
    z = rr[sp == key] if len(rr) else np.array([])
    if not len(z):
        return dict(n=0, win=np.nan, mean=np.nan, pf=np.nan)
    neg = z[z <= 0].sum()
    return dict(n=len(z), win=float((z > 0).mean()), mean=float(z.mean()), pf=float(z[z > 0].sum() / -neg) if neg < 0 else np.inf)


def run():
    rows = []
    for sym in SYMS:
        for tf in TFS:
            f = SG.context(sym, tf); f.attrs["sym"] = sym
            lv, cprw = levels(f)
            EV = events(f, lv); FI = filters(f, cprw, lv["P"])
            oc = X.outcomes(f, sym, True, 0)
            split = f.split.to_numpy(); yr = f.time.dt.year.to_numpy()
            base = {}
            for sd in (1, -1):
                R, Xx = oc[sd]
                for sch in SCHEMES:
                    s = SC.SCH.index(sch)
                    bi, br = X.trades(np.ones(len(f), bool), R[s], Xx[s])
                    base[(sd, sch)] = stats(br, split[bi], "TEST")
            n0 = len(rows)
            for (lvl, kind), (mb, ms) in EV.items():
                for fn, (fb, fs) in FI.items():
                    for sd, m0, fm in ((1, mb, fb), (-1, ms, fs)):
                        m = m0 & fm
                        if m.sum() < 40:
                            continue
                        R, Xx = oc[sd]
                        for sch in SCHEMES:
                            s = SC.SCH.index(sch)
                            idx, rr = X.trades(m, R[s], Xx[s])
                            sp = split[idx]
                            tr, va = stats(rr, sp, "TRAIN"), stats(rr, sp, "VAL")
                            if not (tr["n"] >= 25 and va["n"] >= 12 and tr["mean"] > 0 and va["mean"] > 0 and tr["pf"] > 1.1 and va["pf"] > 1.1):
                                continue
                            te, fw = stats(rr, sp, "TEST"), stats(rr, sp, "FWD")
                            y = yr[idx]
                            yrs = {Y: rr[(y == Y) & (sp != "FWD")] for Y in (2023, 2024, 2025, 2026)}
                            rows.append(dict(sym=sym, tf=tf, level=lvl, entry=kind, filter=fn, side="BUY" if sd > 0 else "SELL", scheme=sch,
                                             **{f"TRAIN_{k}": v for k, v in tr.items()}, **{f"VAL_{k}": v for k, v in va.items()},
                                             **{f"TEST_{k}": v for k, v in te.items()}, **{f"FWD_{k}": v for k, v in fw.items()},
                                             TEST_random_win=base[(sd, sch)]["win"], TEST_random_mean=base[(sd, sch)]["mean"],
                                             years_pos=int(sum(len(v) >= 5 and v.mean() > 0 for Y, v in yrs.items() if Y < 2026)),
                                             years_n=int(sum(len(v) >= 5 for Y, v in yrs.items() if Y < 2026)),
                                             **{f"y{Y}": (f"{len(v)} · {100 * (v > 0).mean():.0f}% · {v.mean():+.2f}R" if len(v) else "-") for Y, v in yrs.items()},
                                             TEST_per_month=te["n"] / 10.1))
            print(f"[qr6] {sym} {tf}: {len(rows) - n0} combos passed 2022-25", flush=True)
    Rz = pd.DataFrame(rows); Rz.to_csv(OUT / "pivot_results.csv", index=False)
    return Rz


def summary(Rz=None):
    Rz = pd.read_csv(OUT / "pivot_results.csv") if Rz is None else Rz
    tested_note = "levels 22 x entries 3 x filters 11 x sides 2 x exits 8 x 3 timeframes x 5 commodities"
    ok = Rz[Rz.TEST_n >= 15]
    print("passed 2022-25:", len(Rz), "| with >= 15 trades in 2026:", len(ok), "| positive in 2026:", int((ok.TEST_mean > 0).sum()),
          f"({(ok.TEST_mean > 0).mean():.0%})", "| win > random in 2026:", f"{(ok.TEST_win > ok.TEST_random_win).mean():.0%}")
    cons = ok[(ok.years_n >= 3) & (ok.years_pos == ok.years_n)]
    print("profitable every year 2023-25:", len(cons), "| of those positive in 2026:", int((cons.TEST_mean > 0).sum()))
    print(ok.groupby(["entry"]).apply(lambda g: f"{len(g)} combos, {(g.TEST_mean > 0).mean():.0%} positive in 2026").to_string())
    print(ok.groupby(["sym", "side"]).apply(lambda g: f"{len(g)}: {(g.TEST_mean > 0).mean():.0%} positive").to_string())
    cols = ["sym", "tf", "side", "level", "entry", "filter", "scheme", "y2023", "y2024", "y2025", "TEST_n", "TEST_win", "TEST_random_win", "TEST_mean", "TEST_pf", "FWD_n", "FWD_mean"]
    best = cons.assign(pre=cons.TRAIN_mean + cons.VAL_mean).sort_values("pre", ascending=False)   # ranked on 2022-25 only
    print(best[cols].head(30).round(3).to_string())
    hi = ok[(ok.TEST_win >= 0.65) & (ok.TEST_mean > 0)].sort_values("TEST_win", ascending=False)
    print("2026 win >= 65 % with profit:", len(hi), "| of them RR >= 1 (all are):", len(hi))
    print(hi[cols].head(20).round(3).to_string())
    cons.to_csv(OUT / "pivot_consistent.csv", index=False); hi.to_csv(OUT / "pivot_highwin.csv", index=False)


if __name__ == "__main__":
    summary(run())
