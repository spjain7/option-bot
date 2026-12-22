"""DTC-ALL-001 – owner 22-Dec-2026: "find that type [day-trend continuation] of winning intraday setup". Research only.
Same rule family as IDX-DTC-002 on NIFTY, BANKNIFTY (real contract prices) and MCX CRUDEOIL, NATURALGAS, GOLD, SILVER, COPPER,
ZINC (front-month 5m). NSE checkpoints 10:15..14:15, exit 15:20; MCX checkpoints 11:00..21:00 (2-hourly), exit 23:00.
Variant = checkpoint x min move from open {0.2,0.3,0.5 ATR} x stop {0.3,0.5,0.8 ATR} x target {none,1R,2R} x trend on/off x
VWAP on/off x side {BUY, SELL}. Kept only if positive in EVERY calendar year 2023..2026 with >= 6 trades each year.
Luck baseline: the same count after giving every event a random direction (3 seeds). Results in R (risk units) and points."""
import itertools
import numpy as np
import pandas as pd
from research.v8 import nifty_intraday as N

NB = 220
SESS = {"NSE": dict(cps=("10:15", "11:15", "12:15", "13:15", "14:15"), exit="15:20"),
        "MCX": dict(cps=("11:00", "13:00", "15:00", "17:00", "19:00", "21:00"), exit="23:00")}
KO = (0.2, 0.3, 0.5); SL = (0.3, 0.5, 0.8); TG = (0, 1, 2)


def load(sym):
    from research.qr8 import data as D
    if sym in ("NIFTY", "BANKNIFTY"):
        D._gap_adjust = lambda d, *a, **k: d
        d = N.load(sym); return d[d.time >= "2022-10-01"], "NSE"
    d = D.m5(sym)[["time", "open", "high", "low", "close"]].copy()
    d = d[(d.time.dt.strftime("%H:%M") >= "09:00")]; d["day"] = d.time.dt.normalize()
    return d.reset_index(drop=True), "MCX"


def events(sym):
    d, ex = load(sym); P = SESS[ex]; Dd = N.daily(d)
    h1 = d.set_index("time").close.resample("60min", offset="15min" if ex == "NSE" else "0min").last().dropna()
    rows, F, A, Cz = [], [], [], []
    for day, g in d.groupby("day"):
        if day < pd.Timestamp("2023-01-01") or day not in Dd.index or len(g) < 40:
            continue
        a = Dd.at[day, "atr"]; t = g.time.dt.strftime("%H:%M").to_numpy()
        O, H, L, C = (g[c].to_numpy(float) for c in ("open", "high", "low", "close"))
        vw = np.cumsum((H + L + C) / 3) / np.arange(1, len(C) + 1)
        last = np.where(t >= P["exit"])[0]; last = last[0] if len(last) else len(C) - 1
        for cp in P["cps"]:
            k = np.where(t == (pd.Timestamp(cp) - pd.Timedelta(minutes=5)).strftime("%H:%M"))[0]
            if not len(k) or k[0] + 1 > last:
                continue
            k = k[0]; upto = g.time.iloc[k] + pd.Timedelta(minutes=5)
            hh = h1[(h1.index + pd.Timedelta(minutes=60) <= upto) & (h1.index >= upto - pd.Timedelta(days=20))]
            if len(hh) < 60:
                continue
            e20, e50, cl = hh.ewm(span=20).mean().iloc[-1], hh.ewm(span=50).mean().iloc[-1], hh.iloc[-1]
            tr = 1 if (e20 > e50 and cl > e50) else -1 if (e20 < e50 and cl < e50) else 0
            mv = (C[k] - O[0]) / a; s = int(np.sign(mv))
            if s == 0:
                continue
            i = k + 1; e = O[i]; n = min(last + 1 - i, NB)
            f = np.full(NB, np.nan); b = np.full(NB, np.nan); cz = np.full(NB, np.nan); seg = slice(i, i + n)
            f[:n] = np.maximum.accumulate((H[seg] - e) * s) / a; b[:n] = np.maximum.accumulate((e - L[seg]) * s) / a
            cz[:n] = (C[seg] - e) * s / a
            rows.append(dict(sym=sym, day=day, cp=cp, sdir=s, dist=abs(mv), tr=tr, vwap_ok=((C[k] - vw[k]) * s > 0), entry=e, atr=a, n=n))
            F.append(f); A.append(b); Cz.append(cz)
    return pd.DataFrame(rows), np.array(F), np.array(A), np.array(Cz)


def outcome_R(Ev, F, A, Cz, sl, tg):
    """net result in R (risk = sl ATR) per event; cost in R."""
    hitA = np.where(np.nan_to_num(A, nan=-1) >= sl, np.arange(NB), NB).min(1)
    hitF = np.where(np.nan_to_num(F, nan=-1) >= tg * sl, np.arange(NB), NB).min(1) if tg else np.full(len(F), NB)
    lastz = Cz[np.arange(len(Cz)), Ev.n.to_numpy() - 1]
    r = np.where((hitA <= hitF) & (hitA < NB), -sl, np.where(hitF < NB, tg * sl, lastz)) / sl
    cost = (N.COST * Ev.entry.to_numpy() + 2 * N.SLIP * (Ev.sym.isin(["NIFTY", "BANKNIFTY"]).to_numpy())) / (sl * Ev.atr.to_numpy())
    cost += np.where(Ev.sym.isin(["NIFTY", "BANKNIFTY"]), 0, 0.0003 * Ev.entry.to_numpy() / (sl * Ev.atr.to_numpy()))   # MCX ticks
    return r - cost


def scan(Ev, F, A, Cz, flip=None):
    Ev = Ev.copy(); F_, A_, C_ = F, A, Cz
    if flip is not None:                                                # luck baseline: random direction per event
        F_, A_ = np.where(flip[:, None], A, F), np.where(flip[:, None], F, A); C_ = np.where(flip[:, None], -Cz, Cz)
        Ev["sdir"] = np.where(flip, -Ev.sdir, Ev.sdir); Ev["tr"] = np.where(flip, -Ev.tr, Ev.tr)
        Ev["vwap_ok"] = np.where(flip, ~Ev.vwap_ok, Ev.vwap_ok)
    yr = Ev.day.dt.year.to_numpy(); out = []
    R = {(sl, tg): outcome_R(Ev, F_, A_, C_, sl, tg) for sl in SL for tg in TG}
    for (sym, cp), idx in Ev.groupby(["sym", "cp"]).indices.items():
        e = Ev.iloc[idx]
        for ko, tf, vf, sd in itertools.product(KO, (True, False), (True, False), (1, -1)):
            m = (e.dist >= ko).to_numpy() & (e.sdir == sd).to_numpy()
            if tf: m &= (e.tr == e.sdir).to_numpy()
            if vf: m &= e.vwap_ok.to_numpy()
            if m.sum() < 30:
                continue
            y = yr[idx][m]
            for (sl, tg), v in R.items():
                x = v[idx][m]; per = [x[y == k] for k in (2023, 2024, 2025, 2026)]
                if min(len(p) for p in per) < 6:
                    continue
                mm = [p.mean() for p in per]
                out.append(dict(sym=sym, cp=cp, side="BUY" if sd > 0 else "SELL", min_move=ko, trend=tf, vwap=vf, stop=sl,
                                target=tg or "none", n=int(m.sum()), avgR=float(x.mean()), win=float((x > 0).mean()),
                                worst_year=min(mm), **{f"y{k}": round(v_, 3) for k, v_ in zip((2023, 2024, 2025, 2026), mm)}))
    S = pd.DataFrame(out); S["every_year"] = S.worst_year > 0
    return S


if __name__ == "__main__":
    evs = [events(s) for s in ("NIFTY", "BANKNIFTY", "CRUDEOIL", "NATURALGAS", "GOLD", "SILVER", "COPPER", "ZINC")]
    Ev = pd.concat([e[0] for e in evs], ignore_index=True)
    F = np.concatenate([e[1] for e in evs]); A = np.concatenate([e[2] for e in evs]); Cz = np.concatenate([e[3] for e in evs])
    pd.to_pickle((Ev, F, A, Cz), N.OUT / "dtc_all_events.pkl")
    S = scan(Ev, F, A, Cz); S.round(3).to_csv(N.OUT / "dtc_all_rules.csv", index=False)
    print(len(Ev), "events;", len(S), "versions;", int(S.every_year.sum()), "positive every year")
    print("by instrument:", S[S.every_year].groupby("sym").size().to_dict(), "of", S.groupby("sym").size().to_dict())
    rng = np.random.default_rng(1)
    for sd in range(3):
        B = scan(Ev, F, A, Cz, flip=rng.random(len(Ev)) < 0.5)
        print("luck baseline", sd, ":", int(B.every_year.sum()), "positive every year; by instrument", B[B.every_year].groupby("sym").size().to_dict())
