"""IDX-DTC-002 – variants of the MCX day-trend continuation rule on NIFTY / BANKNIFTY futures (owner 22-Dec-2026: "let's try
and find best profit/loss, give me artifact for index"). Research only. Raw contract prices (real points), Mar-2023..Dec-2026.
Per day and checkpoint (hourly closes 10:15..14:15): 60-min trend (EMA20/50 on completed hourly closes), side of VWAP, distance
from the day's open in daily-ATR units. Entry next 5m open, exit at stop / target / 15:20. Cost 0.025 % + 1 pt per side.
Variant = checkpoint x min distance from open {0.2,0.3,0.5} x stop {0.3,0.5,0.8 ATR} x target {none, 1R, 2R} x trend filter
on/off x VWAP filter on/off x side {both, BUY, SELL}. PICK Mar-23..Jun-25, CHECK Jul-25..Dec-26 (not used for picking)."""
import itertools
import numpy as np
import pandas as pd
from research.v8 import nifty_intraday as N

CPS = ("10:15", "11:15", "12:15", "13:15", "14:15"); KO = (0.2, 0.3, 0.5); SL = (0.3, 0.5, 0.8); TG = (0, 1, 2)
PICK = ("2023-03-01", "2025-06-30"); CHECK = ("2025-07-01", "2026-12-31"); NB = 80


def events(sym):
    from research.qr8 import data as D
    D._gap_adjust = lambda d, *a, **k: d
    d = N.load(sym); d = d[d.time >= "2022-10-01"]; Dd = N.daily(d); rows = []; F = []; A = []; Cz = []
    h1all = d.set_index("time").close.resample("60min", offset="15min").last().dropna()
    for day, g in d.groupby("day"):
        if day < pd.Timestamp("2023-03-01") or day not in Dd.index or len(g) < 40:
            continue
        a = Dd.at[day, "atr"]; t = g.time.dt.strftime("%H:%M").to_numpy()
        O, H, L, C = (g[c].to_numpy(float) for c in ("open", "high", "low", "close"))
        vw = np.cumsum((H + L + C) / 3) / np.arange(1, len(C) + 1)
        last = np.where(t >= "15:20")[0]; last = last[0] if len(last) else len(C) - 1
        for cp in CPS:
            k = np.where(t == (pd.Timestamp(cp) - pd.Timedelta(minutes=5)).strftime("%H:%M"))[0]
            if not len(k) or k[0] + 1 > last:
                continue
            k = k[0]; upto = g.time.iloc[k] + pd.Timedelta(minutes=5)
            hh = h1all[(h1all.index + pd.Timedelta(minutes=60) <= upto) & (h1all.index >= upto - pd.Timedelta(days=30))]
            if len(hh) < 60:
                continue
            e20, e50, cl = hh.ewm(span=20).mean().iloc[-1], hh.ewm(span=50).mean().iloc[-1], hh.iloc[-1]
            tr = 1 if (e20 > e50 and cl > e50) else -1 if (e20 < e50 and cl < e50) else 0
            mv = (C[k] - O[0]) / a; s = int(np.sign(mv))
            if s == 0:
                continue
            i = k + 1; e = O[i]
            f = np.full(NB, np.nan); b = np.full(NB, np.nan); cz = np.full(NB, np.nan)
            seg = slice(i, last + 1); n = last + 1 - i
            f[:n] = np.maximum.accumulate((H[seg] - e) * s) / a; b[:n] = np.maximum.accumulate((e - L[seg]) * s) / a
            cz[:n] = (C[seg] - e) * s / a
            rows.append(dict(day=day, cp=cp, side="BUY" if s > 0 else "SELL", dist=abs(mv), trend_ok=(tr == s),
                             vwap_ok=((C[k] - vw[k]) * s > 0), entry=e, atr=a, n=n))
            F.append(f); A.append(b); Cz.append(cz)
    return pd.DataFrame(rows), np.array(F), np.array(A), np.array(Cz)


def outcome(Ev, F, A, Cz, sl, tg):
    """net points per event for stop sl ATR / target tg R (0 = none)."""
    hitA = np.where(np.nan_to_num(A, nan=-1) >= sl, np.arange(NB), NB).min(1)
    hitF = np.where(np.nan_to_num(F, nan=-1) >= tg * sl, np.arange(NB), NB).min(1) if tg else np.full(len(F), NB)
    lastz = Cz[np.arange(len(Cz)), Ev.n.to_numpy() - 1]
    r = np.where((hitA <= hitF) & (hitA < NB), -sl, np.where(hitF < NB, tg * sl, lastz))
    return r * Ev.atr.to_numpy() - (N.COST * Ev.entry.to_numpy() + 2 * N.SLIP)


def grid(sym):
    Ev, F, A, Cz = events(sym); out = []; P = {}
    for sl, tg in itertools.product(SL, TG):
        P[(sl, tg)] = outcome(Ev, F, A, Cz, sl, tg)
    pk = ((Ev.day >= PICK[0]) & (Ev.day <= PICK[1])).to_numpy(); ck = ((Ev.day >= CHECK[0]) & (Ev.day <= CHECK[1])).to_numpy()
    for cp, ko, sl, tg, tf, vf, sd in itertools.product(CPS, KO, SL, TG, (True, False), (True, False), ("both", "BUY", "SELL")):
        m = (Ev.cp == cp).to_numpy() & (Ev.dist >= ko).to_numpy()
        if tf: m &= Ev.trend_ok.to_numpy()
        if vf: m &= Ev.vwap_ok.to_numpy()
        if sd != "both": m &= (Ev.side == sd).to_numpy()
        v = P[(sl, tg)]; a, b = v[m & pk], v[m & ck]
        out.append(dict(sym=sym, checkpoint=cp, min_move=ko, stop_atr=sl, target_R=tg or "none", trend=tf, vwap=vf, side=sd,
                        pick_n=len(a), pick_pts=a.mean() if len(a) else np.nan, pick_win=(a > 0).mean() if len(a) else np.nan,
                        chk_n=len(b), chk_pts=b.mean() if len(b) else np.nan, chk_win=(b > 0).mean() if len(b) else np.nan,
                        chk_total=b.sum()))
    return pd.DataFrame(out), Ev, P


if __name__ == "__main__":
    allS = []
    for sym in ("NIFTY", "BANKNIFTY"):
        S, Ev, P = grid(sym); allS.append(S)
        Ev.to_pickle(N.OUT / f"idx_dtc_events_{sym}.pkl"); pd.to_pickle(P, N.OUT / f"idx_dtc_pnl_{sym}.pkl")
    S = pd.concat(allS); S.round(3).to_csv(N.OUT / "idx_dtc_grid.csv", index=False)
    ok = S[(S.pick_n >= 40) & (S.chk_n >= 20)]
    print(len(S), "variants;", len(ok), "with enough trades;", int(((ok.pick_pts > 0) & (ok.chk_pts > 0)).sum()), "positive in both")
    best = ok[ok.pick_pts > 0].sort_values("pick_pts", ascending=False).head(25)
    print(best.round(2).to_string(index=False))
