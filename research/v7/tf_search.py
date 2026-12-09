"""TF-SEARCH-001 (9-Dec-2026, owner: "we are not receiving intraday calls – find the best candidate for 15 min or 1 hour").

Instruments: NIFTY, BANKNIFTY (Angel 5m futures, Jul-2022 ->) and 7 MCX futures (research 5m, roll-adjusted, mid-2023 ->).
Timeframes: 15m and 1h bars built from 5m, anchored at the session open (NSE 09:15, MCX 09:00). Signals use completed bars only.
Families (BUY shown, SELL mirrored):
  ORB   first close above the day's opening-range high (first tf bar).            stop = max(OR low, entry - 1.5 ATR)
  PDB   first close above the previous day's high.                                stop = bar low - 0.1 ATR (cap 1.5 ATR)
  DON   close above the prior 20-bar high with volume >= 1.5x its 20-bar mean.     stop = entry - 1.5 ATR
  PB    EMA20 > EMA50, previous bar low <= EMA20, close > EMA20 and > previous high. stop = lowest low of 3 bars - 0.1 ATR
  TRAP  high above the previous day's high, close back below it -> SELL (mirror: PDL -> BUY). stop = bar extreme + 0.1 ATR
Filter: none, or daily trend (previous day's close above / below its 20-day SMA, in the trade direction).
Entry = open of the first 5m bar after the signal bar closes (no fill on the signal bar). Path on 5m bars, stop checked first,
a gap through the stop fills at the open. Exits: FIX 1 / 1.5 / 2 / 3 R or EOD (no target), closed at the session's last bar;
1h also SWING (2R / 3R target, up to 5 sessions, overnight gaps included). ORB / PDB / TRAP: first signal of the day only.
No entry in the last 60 minutes of the session. Rejected: R < 0.2 ATR or round-trip cost > 0.3 R.
Costs: research round-trip cost fraction per instrument (statutory + spread), in R. One position at a time per strategy.
Periods: TRAIN -> Jun-2025 · VAL Jul-2025 -> Feb-2026 · TEST Mar-2026 -> (reported once, never used to choose).
  python -m research.v7.tf_search"""
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats as SPS

from research.qr8 import data as D
from research.v2 import untouched as U

OUT = Path(__file__).resolve().parents[1] / "v2" / "results"
IDX = ["NIFTY", "BANKNIFTY"]
MCX = ["CRUDEOIL", "GOLD", "SILVER", "NATURALGAS", "COPPER", "ZINC", "ALUMINIUM"]
FIX = [1.0, 1.5, 2.0, 3.0]
FAMS = ["ORB", "PDB", "DON", "PB", "TRAP"]


def rma(x, n):
    return pd.Series(x).ewm(alpha=1 / n, adjust=False).mean().to_numpy()


def load5(sym):
    d = (U.load(sym) if sym in IDX else D.m5(sym))[["time", "open", "high", "low", "close", "volume"]].copy()
    d = d.sort_values("time").drop_duplicates("time").reset_index(drop=True)
    d["day"] = d.time.dt.normalize()
    return d


def to_tf(d5, sym, tf):
    t0 = pd.Timedelta(hours=9, minutes=15 if sym in IDX else 0); step = pd.Timedelta(minutes=15 if tf == "15m" else 60)
    k = d5.day + t0 + ((d5.time - d5.day - t0) // step) * step
    b = d5.assign(k=k).groupby("k").agg(open=("open", "first"), high=("high", "max"), low=("low", "min"), close=("close", "last"),
                                        volume=("volume", "sum"), day=("day", "first"), last5=("time", "last")).reset_index()
    return b.rename(columns={"k": "time"})


def features(b, d5):
    h, l, c = b.high.to_numpy(float), b.low.to_numpy(float), b.close.to_numpy(float)
    pc = np.r_[c[0], c[:-1]]
    F = dict(atr=rma(np.maximum(h - l, np.maximum(abs(h - pc), abs(l - pc))), 14),
             e20=pd.Series(c).ewm(span=20, adjust=False).mean().to_numpy(), e50=pd.Series(c).ewm(span=50, adjust=False).mean().to_numpy(),
             hh20=pd.Series(h).shift(1).rolling(20).max().to_numpy(), ll20=pd.Series(l).shift(1).rolling(20).min().to_numpy(),
             vr=(b.volume / b.volume.shift(1).rolling(20).mean()).to_numpy())
    dd = d5.groupby("day").agg(high=("high", "max"), low=("low", "min"), close=("close", "last"))
    dd["sma20"] = dd.close.rolling(20).mean()
    prev = dd.shift(1)                                                  # previous completed day, mapped to each bar's day
    F["pdh"] = b.day.map(prev.high).to_numpy(float); F["pdl"] = b.day.map(prev.low).to_numpy(float)
    F["trend"] = np.sign(b.day.map(prev.close - prev.sma20).to_numpy(float))
    first = b.groupby("day").cumcount().to_numpy()
    F["first"] = first
    orh = b.groupby("day").high.transform("first").to_numpy(float); orl = b.groupby("day").low.transform("first").to_numpy(float)
    F["orh"], F["orl"] = orh, orl
    return F


def signals(b, F, side):
    """dict fam -> (bool mask, stop array) for one side (+1 BUY / -1 SELL)."""
    h, l, c = b.high.to_numpy(float), b.low.to_numpy(float), b.close.to_numpy(float); a = F["atr"]
    ph, pl = np.r_[np.nan, h[:-1]], np.r_[np.nan, l[:-1]]
    pl3 = pd.Series(l).rolling(3).min().to_numpy(); ph3 = pd.Series(h).rolling(3).max().to_numpy()
    out = {}
    if side == 1:
        out["ORB"] = ((F["first"] >= 1) & (c > F["orh"]), np.maximum(F["orl"], c - 1.5 * a))
        out["PDB"] = ((c > F["pdh"]), np.maximum(l - 0.1 * a, c - 1.5 * a))
        out["DON"] = ((c > F["hh20"]) & (F["vr"] >= 1.5), c - 1.5 * a)
        out["PB"] = ((F["e20"] > F["e50"]) & (pl <= F["e20"]) & (c > F["e20"]) & (c > ph), pl3 - 0.1 * a)
        out["TRAP"] = ((l < F["pdl"]) & (c > F["pdl"]), l - 0.1 * a)
    else:
        out["ORB"] = ((F["first"] >= 1) & (c < F["orl"]), np.minimum(F["orh"], c + 1.5 * a))
        out["PDB"] = ((c < F["pdl"]), np.minimum(h + 0.1 * a, c + 1.5 * a))
        out["DON"] = ((c < F["ll20"]) & (F["vr"] >= 1.5), c + 1.5 * a)
        out["PB"] = ((F["e20"] < F["e50"]) & (ph >= F["e20"]) & (c < F["e20"]) & (c < pl), ph3 + 0.1 * a)
        out["TRAP"] = ((h > F["pdh"]) & (c < F["pdh"]), h + 0.1 * a)
    return out


def simulate(d5, sym, tf):
    """every signal x exit -> rows with net R."""
    b = to_tf(d5, sym, tf); F = features(b, d5)
    t5 = d5.time.to_numpy(); o5, h5, l5, c5 = (d5[x].to_numpy(float) for x in ("open", "high", "low", "close"))
    dayid = pd.factorize(d5.day)[0]
    day_last = pd.Series(np.arange(len(d5))).groupby(dayid).transform("max").to_numpy()
    day_first = pd.Series(np.arange(len(d5))).groupby(dayid).transform("min").to_numpy()
    uniq_last = np.unique(day_last)
    pos = np.searchsorted(t5, b.last5.to_numpy(), side="right")         # first 5m bar after the signal bar
    cost = D.cost(sym); rows = []
    for side in (1, -1):
        for fam, (m, stop) in signals(b, F, side).items():
            m = np.asarray(m, bool) & np.isfinite(stop) & np.isfinite(F["atr"]) & np.isfinite(F["trend"])
            idx = np.flatnonzero(m)
            if fam in ("ORB", "PDB", "TRAP"):                            # first signal of the day only
                _, first_i = np.unique(b.day.to_numpy()[idx], return_index=True); idx = idx[first_i]
            for i in idx:
                j = pos[i]
                if j >= len(d5) or dayid[j] != dayid[min(pos[i] - 1, len(d5) - 1)]:
                    continue
                if (t5[day_last[j]] - t5[j]) < np.timedelta64(60, "m"):
                    continue
                e = o5[j]; s = stop[i]; R = (e - s) * side
                if R < 0.2 * F["atr"][i] or cost * e / R > 0.3:
                    continue
                k_end = day_last[j]
                res = dict(sym=sym, tf=tf, fam=fam, side=side, time=b.time.iloc[i], trend=F["trend"][i] * side, cost_r=cost * e / R)
                for hold, end in (("D", k_end),) + ((("S", uniq_last[min(np.searchsorted(uniq_last, k_end) + 4, len(uniq_last) - 1)]),) if tf == "1h" else ()):
                    seg = slice(j, end + 1)
                    lo, hi, op, cl = l5[seg], h5[seg], o5[seg], c5[seg]
                    adv = (lo - e) / R if side == 1 else (e - hi) / R      # worst excursion per bar, in R
                    fav = (hi - e) / R if side == 1 else (e - lo) / R
                    so = (op - e) / R * side
                    st = np.flatnonzero(adv <= -1.0)
                    ks = st[0] if len(st) else 10 ** 9
                    stop_r = min(-1.0, so[ks]) if len(st) else None
                    final = (cl[-1] - e) / R * side
                    exits = {"EOD": stop_r if len(st) else final} if hold == "D" else {}
                    for k in (FIX if hold == "D" else [2.0, 3.0]):
                        tg = np.flatnonzero(fav >= k); kt = tg[0] if len(tg) else 10 ** 9
                        if kt < ks:
                            r = max(k, so[kt]) if kt > 0 and so[kt] > k else k
                        elif len(st):
                            r = stop_r
                        else:
                            r = final
                        exits[f"{hold}{k:g}" if hold == "S" else f"FIX{k:g}"] = r
                    for ex, r in exits.items():
                        rows.append({**res, "exit": ex, "R": r - res["cost_r"]})
    return pd.DataFrame(rows), F, b


def nonoverlap(d):
    """one position at a time per strategy: keep a signal only if it is on a later bar than the previous kept one's day/time.
    Intraday exits close the same session, so a strategy may re-enter the next signal after its exit; approximated by allowing
    at most one open trade: next signal must come after the previous signal's session (D) or 5 sessions later (S)."""
    t = d.time.to_numpy(); keep = np.zeros(len(d), bool); last = None
    hold_s = d.exit.iloc[0].startswith("S") if len(d) else False
    for i in range(len(d)):
        if last is None or (t[i] - last) >= (np.timedelta64(5, "D") if hold_s else np.timedelta64(0, "m")):
            if last is None or pd.Timestamp(t[i]).normalize() != pd.Timestamp(last).normalize() or hold_s:
                keep[i] = True; last = t[i]
    return keep


def per(t):
    return np.select([t < np.datetime64("2025-07-01"), t < np.datetime64("2026-03-01")], ["TRAIN", "VAL"], "TEST")


def stats(r):
    r = np.asarray(r, float)
    if not len(r):
        return dict(n=0, exp=np.nan, win=np.nan, pf=np.nan)
    w, ls = r[r > 0].sum(), -r[r <= 0].sum()
    return dict(n=len(r), exp=float(r.mean()), win=float((r > 0).mean()), pf=float(w / ls) if ls > 0 else np.inf)


def evaluate(T):
    T = T.sort_values("time").reset_index(drop=True)
    T["per"] = per(T.time.to_numpy())
    rows = []
    groups = [("INSTR", ["sym", "tf", "fam", "side", "flt", "exit"]), ("POOL", ["grp", "tf", "fam", "side", "flt", "exit"])]
    T["grp"] = np.where(T.sym.isin(IDX), "INDEX", "MCX")
    for flt in ("ALL", "TREND"):
        X = T if flt == "ALL" else T[T.trend > 0]
        X = X.assign(flt=flt)
        for scope, keys in groups:
            for key, d in X.groupby(keys):
                if scope == "INSTR":
                    d = d[nonoverlap(d)]
                else:
                    d = pd.concat([g[nonoverlap(g)] for _, g in d.groupby("sym")])
                r = dict(zip(keys, key)); r["scope"] = scope
                for p in ("TRAIN", "VAL", "TEST"):
                    m = (d.per == p).to_numpy()
                    for k, v in stats(d.R[m]).items():
                        r[f"{p}_{k}"] = v
                    r[f"{p}_exp2x"] = float((d.R - d.cost_r)[m].mean()) if m.any() else np.nan
                    if p == "VAL" and m.sum() >= 20:
                        r["p_val"] = float(SPS.ttest_1samp(d.R[m], 0, alternative="greater").pvalue)
                rows.append(r)
    S = pd.DataFrame(rows)
    nmin = np.where(S.scope == "POOL", 150, 60)
    S["pass_train"] = (S.TRAIN_n >= nmin) & (S.TRAIN_exp >= 0.10) & (S.TRAIN_pf >= 1.3)
    m = (S.pass_train & S.p_val.notna()).to_numpy(); q = np.ones(len(S))
    if m.sum():
        pm = S.p_val.to_numpy()[m]; o = np.argsort(pm); nn = len(pm); qq = np.empty(nn)
        qq[o] = np.minimum.accumulate((pm[o] * nn / np.arange(1, nn + 1))[::-1])[::-1]; q[m] = np.minimum(qq, 1)
    S["q_val"] = q
    S["survived"] = S.pass_train & (S.q_val < 0.10) & (S.VAL_exp > 0)
    return S


def main():
    parts = []
    for sym in IDX + MCX:
        d5 = load5(sym)
        for tf in ("15m", "1h"):
            R, _, _ = simulate(d5, sym, tf); parts.append(R)
            print(sym, tf, len(R), flush=True)
    T = pd.concat(parts, ignore_index=True); T.to_parquet("/home/claude/rd/v7_trades.parquet")
    S = evaluate(T); S.to_csv(OUT / "v7_tf_search.csv.gz", index=False)
    print("strategies", len(S), "pass TRAIN", int(S.pass_train.sum()), "VAL>0 among them", int((S.pass_train & (S.VAL_exp > 0)).sum()),
          "survived BH", int(S.survived.sum()))
    cols = ["scope", "sym", "grp", "tf", "fam", "side", "flt", "exit", "TRAIN_n", "TRAIN_exp", "TRAIN_pf", "VAL_n", "VAL_exp", "q_val",
            "TEST_n", "TEST_exp", "TEST_win", "TEST_exp2x"]
    print(S[S.pass_train].sort_values("VAL_exp", ascending=False)[cols].head(30).round(3).to_string())
    return T, S


if __name__ == "__main__":
    main()
