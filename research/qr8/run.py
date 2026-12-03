"""QR-008 runner: every replicated strategy x instrument x side x variant.
Variants:  ORIG  = source rules as published
           R1    = same entries, exits replaced by a 1:1 bracket (stop = target = 1 x ATR14 of the strategy's timeframe; daily
                   max 10 sessions, intraday session end) -> tests whether the ENTRY has an edge at 1:1
           TREND = source rules, entries only with the trend (daily: close vs SMA200; intraday: yesterday's close vs daily EMA20)
Costs: research/qr8/data.COST (statutory + spread, round trip).  UNSEEN = last 30% of each instrument's history.
python -m research.qr8.run [daily|intraday|stocks]"""
import sys, time, json
from pathlib import Path
from multiprocessing import Pool

import numpy as np
import pandas as pd

from research.qr8 import data as D, ind as I, sim as SIM, strategies as ST

OUT = Path("/home/claude/rd/qr8/out"); OUT.mkdir(parents=True, exist_ok=True)
VARIANTS = ["ORIG", "R1", "TREND"]


def bars(sym, tf):
    if tf == "1d":
        return D.daily(sym)
    m = D.m5(sym)
    return m if tf == "5m" else D.resample(m, {"15m": "15min", "30m": "30min"}[tf])


def ctx(sym, tf, d):
    x = dict(sym=sym, market=D.market(sym), tf=tf)
    if tf != "1d":
        m = D.m5(sym)
        x["daily"] = D.resample(m, "1D"); x["h1"] = D.resample(m, "1h")
    return x


def day_last(d):
    day = d.day.to_numpy(); n = len(day)
    last = np.empty(n, np.int64); j = n - 1
    for i in range(n - 1, -1, -1):
        if i < n - 1 and day[i] != day[i + 1]:
            j = i
        last[i] = j
    return last


def full(v, n):
    a = np.asarray(v, float)
    return np.full(n, float(v)) if a.ndim == 0 else a


def easytrend_sim(d, sp, s, idx, cost):
    """custom exit logic of Steinwealth/EasyTrendline (Pine) on top of the stop-order entry."""
    o, h, l, c = (d[k].to_numpy() for k in ("open", "high", "low", "close")); n = len(c)
    aD, r, e20, upL, loL, epx = sp["aD"], sp["rsi"], sp["e20"], sp["upL"], sp["loL"], sp["epx_full"]
    rows = []; busy = -1
    for i in idx:
        e = i + 1
        if e <= busy or e >= n or np.isnan(epx[i]) or not aD[i] > 0:
            continue
        px = epx[i]
        if s > 0:
            if h[e] < px:
                continue
            px = max(px, o[e])
        else:
            if l[e] > px:
                continue
            px = min(px, o[e])
        A = aD[i]; sl = px - s * 1.5 * A; cnt = 0; xi = min(n - 1, e + 200); xp = c[xi]; why = 4; mfe = mae = 0.0
        for j in range(e, min(n, e + 201)):
            if (s > 0 and l[j] <= sl) or (s < 0 and h[j] >= sl):
                xi = j; xp = (min(sl, o[j]) if s > 0 else max(sl, o[j])) if j > e else sl; why = 1; break
            mfe = max(mfe, (h[j] - px) if s > 0 else (px - l[j])); mae = max(mae, (px - l[j]) if s > 0 else (h[j] - px))
            pa = s * (c[j] - px) / A
            if pa >= 0.5:
                cond = (r[j] < 40 and c[j] < e20[j]) if s > 0 else (r[j] > 60 and c[j] > e20[j])
                cnt = cnt + 1 if cond else 0
                if cnt >= 3:
                    xi = j; xp = c[j]; why = 3; break
            else:
                cnt = 0
            if pa >= 0.8 and ((s > 0 and c[j] < loL[j]) or (s < 0 and c[j] > upL[j])):
                xi = j; xp = c[j]; why = 3; break
            if pa >= 0.7:
                sl = max(sl, px + 0.3 * A) if s > 0 else min(sl, px - 0.3 * A)
            sl = max(sl, c[j] - 2 * A) if s > 0 else min(sl, c[j] + 2 * A)
        rows.append((e, px, xi, xp, why, mfe, mae, 1.5 * A)); busy = xi
    return rows


def one(job):
    sym, sid, s = job
    S = ST.REG[sid]; tf = S["tf"]
    try:
        d = bars(sym, tf)
    except Exception as e:
        return []
    if len(d) < 300:
        return []
    x = ctx(sym, tf, d)
    try:
        sp = S["f"](d, s, x)
    except Exception as e:
        print("ERR", sym, sid, s, repr(e)[:200], flush=True); return []
    o, h, l, c = (d[k].to_numpy(float) for k in ("open", "high", "low", "close")); n = len(c)
    intr = tf != "1d"; dl = day_last(d) if intr else None
    a14 = I.atr(h, l, c, 14); cost = D.cost(sym)
    t = d.time.to_numpy(); cut = d.time.iloc[int(len(d) * 0.7)]
    months = max(1.0, (d.time.iloc[-1] - d.time.iloc[0]).days / 30.44)
    if intr:
        dd = x["daily"]; tr = pd.Series(dd.close.to_numpy() > I.ema(dd.close.to_numpy(), 20), index=dd.day).shift(1)
        trend_ok = d.day.map(tr).to_numpy()
        trend_ok = (trend_ok == True) if s > 0 else (trend_ok == False)
    else:
        s200 = I.sma(c, 200); trend_ok = (c > s200) if s > 0 else (c < s200)
    out = []
    for var in VARIANTS:
        sig = np.asarray(sp["sig"], bool) & ~np.isnan(c)
        if var == "TREND":
            sig = sig & trend_ok
        idx = np.flatnonzero(sig[:-1])
        if len(idx) == 0:
            out.append(dict(sym=sym, sid=sid, side=s, var=var, n=0)); continue
        ent = idx + 1
        if intr and sid != "I01":
            keep = d.day.to_numpy()[ent] == d.day.to_numpy()[idx]; idx, ent = idx[keep], ent[keep]
        if len(idx) == 0:
            out.append(dict(sym=sym, sid=sid, side=s, var=var, n=0)); continue
        if sp.get("custom") == "easytrend" and var != "R1":
            rows = easytrend_sim(d, sp, s, idx, cost)
            R = np.array(rows) if rows else np.zeros((0, 8))
            res = R[:, :7] if len(R) else R; risk = R[:, 7] if len(R) else R
        else:
            K = len(idx); et = int(sp.get("etype", 0)) if var != "R1" or sp.get("etype", 0) else 0
            etype = np.full(K, et, np.int64)
            epx = sp["epx_full"][idx] if "epx_full" in sp else np.full(K, np.nan)
            fill = np.where(etype > 0, epx, o[ent])
            if var == "R1":
                sd = a14[idx]; stop = fill - s * sd; tgt = fill + s * sd
                last = dl[ent] if intr else np.minimum(ent + 9, n - 1)
                be = np.full(K, np.nan); bl = be.copy(); trl = be.copy(); xm = np.zeros(n, bool); xmin = 0; risk = sd
            else:
                if "stop_px" in sp:
                    stop = np.asarray(sp["stop_px"], float)[idx]
                elif "stop_d_full" in sp:
                    stop = fill - s * sp["stop_d_full"][idx]
                elif "stop_d" in sp:
                    stop = fill - s * full(sp["stop_d"], n)[idx]
                elif "stop_frac" in sp:
                    stop = fill * (1 - s * sp["stop_frac"])
                else:
                    stop = np.full(K, np.nan)
                if "tgt_px" in sp:
                    tgt = np.asarray(sp["tgt_px"], float)[idx]
                elif "tgt_d_full" in sp:
                    tgt = fill + s * sp["tgt_d_full"][idx]
                elif "tgt_d" in sp:
                    tgt = fill + s * full(sp["tgt_d"], n)[idx]
                elif "tgt_frac" in sp:
                    tgt = fill * (1 + s * sp["tgt_frac"])
                else:
                    tgt = np.full(K, np.nan)
                hold = sp.get("hold")
                if intr:
                    last = dl[ent] if sid != "I01" else np.minimum(ent + 200, n - 1)
                else:
                    last = np.minimum(ent + (hold - 1 if hold else 250), n - 1)
                be = full(sp["be_trig"], n)[idx] if "be_trig" in sp else np.full(K, np.nan)
                bl = full(sp.get("be_lock", 0.0), n)[idx] if "be_trig" in sp else np.full(K, np.nan)
                trl = full(sp["trail"], n)[idx] if "trail" in sp else np.full(K, np.nan)
                xm = np.asarray(sp.get("xmask", np.zeros(n, bool)), bool) & ~np.isnan(c)
                if "xwindow" in sp:                                   # structure-failure rule only within N bars after entry
                    w = np.zeros(n, bool)
                    for e_ in ent:
                        w[e_:min(n, e_ + sp["xwindow"] + 1)] = True
                    xm = xm & w
                xmin = 0
                risk = np.abs(fill - stop)
            res = SIM.run(o, h, l, c, ent.astype(np.int64), np.full(K, float(s)), etype, epx.astype(float), stop.astype(float),
                          tgt.astype(float), last.astype(np.int64), be.astype(float), bl.astype(float), trl.astype(float), xm, xmin)
            okr = ~np.isnan(res[:, 0]); res = res[okr]; risk = np.asarray(risk, float)[okr]
        if len(res) == 0:
            out.append(dict(sym=sym, sid=sid, side=s, var=var, n=0)); continue
        e_i = res[:, 0].astype(int); x_i = res[:, 2].astype(int)
        ret = s * (res[:, 3] - res[:, 1]) / res[:, 1] - cost
        Rm = np.where(risk > 0, (s * (res[:, 3] - res[:, 1]) - cost * res[:, 1]) / risk, np.nan)
        T = pd.DataFrame(dict(sym=sym, sid=sid, side=s, var=var, entry_time=t[e_i], exit_time=t[x_i], entry=res[:, 1], exit=res[:, 3],
                              reason=res[:, 4].astype(int), mfe=res[:, 5] / res[:, 1], mae=res[:, 6] / res[:, 1], ret=ret, R=Rm,
                              risk=risk / res[:, 1], bars=x_i - e_i + 1))
        T["period"] = np.where(T.entry_time >= cut, "UNSEEN", "DEV")
        out.append(dict(sym=sym, sid=sid, side=s, var=var, months=months, cut=str(cut.date()), trades=T))
    return out


def stats(T, months):
    r = T.ret.to_numpy()
    if len(r) == 0:
        return dict(n=0)
    w, lo = r[r > 0], r[r <= 0]; eq = np.cumsum(r); dd = (eq - np.maximum.accumulate(np.r_[0, eq])[1:]).min()
    yr = T.groupby(pd.to_datetime(T.entry_time).dt.year).ret.sum()
    out = dict(n=len(r), win=(r > 0).mean(), avg_win=w.mean() if len(w) else 0.0, avg_loss=lo.mean() if len(lo) else 0.0,
               exp=r.mean(), pf=(w.sum() / -lo.sum()) if lo.sum() < 0 else np.inf, net=r.sum(), maxdd=dd,
               per_month=len(r) / months, yrs_pos=f"{(yr > 0).sum()}/{len(yr)}", avg_bars=T.bars.mean())
    out["rr"] = out["avg_win"] / -out["avg_loss"] if out["avg_loss"] < 0 else np.inf
    return out


def summarize(res):
    rows = []
    for x in res:
        if x.get("n") == 0 or "trades" not in x:
            continue
        T = x["trades"]; base = dict(sym=x["sym"], sid=x["sid"], side="BUY" if x["side"] > 0 else "SELL", var=x["var"], cut=x["cut"])
        st = stats(T, x["months"])
        for per in ("DEV", "UNSEEN"):
            q = T[T.period == per]
            st[f"{per}_n"] = len(q); st[f"{per}_win"] = (q.ret > 0).mean() if len(q) else np.nan; st[f"{per}_exp"] = q.ret.mean() if len(q) else np.nan
        rows.append({**base, **st})
    return pd.DataFrame(rows)


def jobs(kind):
    J = []
    for sid, S in ST.REG.items():
        daily = S["tf"] == "1d"
        if kind == "daily" and daily:
            syms = D.MCX + D.IDX
        elif kind == "stocks" and daily:
            syms = D.stock_universe()
        elif kind == "intraday" and not daily:
            syms = ["GOLD", "SILVER", "CRUDEOIL", "NATURALGAS", "COPPER", "ZINC", "ALUMINIUM", "NIFTY", "BANKNIFTY", "SENSEX"] + D.BOT_STOCKS
        else:
            continue
        if S["only"]:
            syms = [q for q in syms if q in S["only"]]
        J += [(q, sid, s) for q in syms for s in (1, -1)]
    return J


def main(kind):
    J = jobs(kind); t0 = time.time()
    print(kind, len(J), "jobs", flush=True)
    allres = []
    with Pool(8) as p:
        for k, r in enumerate(p.imap_unordered(one, J, chunksize=2)):
            allres += r
            if k % 100 == 0:
                print(k, round(time.time() - t0), flush=True)
    S = summarize(allres); S.to_parquet(OUT / f"summary_{kind}.parquet")
    T = pd.concat([x["trades"] for x in allres if "trades" in x], ignore_index=True)
    T.to_parquet(OUT / f"trades_{kind}.parquet")
    print("done", kind, len(S), "runs", len(T), "trades", round(time.time() - t0), "s", flush=True)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "daily")
