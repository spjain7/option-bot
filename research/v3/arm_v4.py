"""Owner's TradingView strategy "ARM Sniper V4 - Asymmetric Sniper" (Pine v6) re-implemented bar for bar in Python and run on
MCX SILVER 5-minute futures (front month, roll-adjusted, Jul-2023 -> Dec-2026) with the 15-minute higher timeframe.

Pine semantics reproduced: signals on confirmed bar closes; strategy.entry fills at the NEXT bar's open (process_orders_on_close
= false); stop / limit levels computed from the signal close; one position at a time; 5-bar cooldown from the entry bar; entry
session 09:00-23:15, square-off on the first bar of 23:15-23:30 at its close; HTF values = previous completed 15-minute bar
(close[1] / ema[1] with lookahead_on, the non-repainting idiom); ta.vwap(hlc3) resets every session; ta.dmi(14, 14) Wilder;
commission 0.02 % per side, slippage 2 ticks (SILVER tick = Rs 1) on every fill. Same-bar stop + target: TradingView's broker
emulator assumes the path open -> nearer extreme -> farther extreme -> close; reported both that way ("TV") and stop-first
("conservative").  python -m research.v3.arm_v4"""
import numpy as np
import pandas as pd

from research.qr8 import data as D

P = dict(enableBuyPB=True, enableBuyBO=False, enableSellPB=False, enableSellBO=True, cooldown=5,
         buyRR=0.75, sellRR=0.75, buyADX=23, sellADX=23, buyHTF=True, sellHTF=True, buyPBVol=1.0, sellPBVol=1.0, buyBOVol=1.8,
         sellBOVol=1.8, buyMaxRisk=4.0, sellMaxRisk=4.0, fastLen=20, slowLen=50, pullbackLen=5, breakoutLen=20, atrLen=14,
         swingLen=8, minRiskATR=0.8, comm=0.0002, slip_ticks=2, tick=1.0)


def rma(x, n):
    return pd.Series(x).ewm(alpha=1 / n, adjust=False).mean().to_numpy()


def ema(x, n):
    return pd.Series(x).ewm(span=n, adjust=False).mean().to_numpy()


def indicators(d, p):
    o, h, l, c, v = (d[k].to_numpy(float) for k in ("open", "high", "low", "close", "volume"))
    pc = np.r_[np.nan, c[:-1]]
    tr = np.nanmax(np.c_[h - l, np.abs(h - pc), np.abs(l - pc)], axis=1)
    I = dict(o=o, h=h, l=l, c=c, v=v)
    I["atr"] = rma(tr, p["atrLen"])
    I["ef"], I["es"] = ema(c, p["fastLen"]), ema(c, p["slowLen"])
    day = d.time.dt.normalize().to_numpy()
    tp = (h + l + c) / 3
    g = pd.Series(day)
    I["vwap"] = pd.Series(tp * v).groupby(day).cumsum().to_numpy() / np.maximum(pd.Series(v).groupby(day).cumsum().to_numpy(), 1e-9)
    up, dn = h - np.r_[np.nan, h[:-1]], np.r_[np.nan, l[:-1]] - l
    pdm = np.where((up > dn) & (up > 0), up, 0.0); mdm = np.where((dn > up) & (dn > 0), dn, 0.0)
    atr14 = rma(tr, 14)
    I["dip"] = 100 * rma(pdm, 14) / atr14; I["dim"] = 100 * rma(mdm, 14) / atr14
    dx = 100 * np.abs(I["dip"] - I["dim"]) / np.maximum(I["dip"] + I["dim"], 1e-9)
    I["adx"] = rma(dx, 14)
    I["rvol"] = v / pd.Series(v).rolling(20).mean().to_numpy()
    rng = np.maximum(h - l, p["tick"]); I["rng"] = rng
    I["body"] = np.abs(c - o) / rng
    clv = (2 * c - h - l) / rng
    I["press"] = pd.Series(clv * v).rolling(5).sum().to_numpy() / np.maximum(pd.Series(v).rolling(5).sum().to_numpy(), 1e-9)
    # HTF 15-minute: previous completed 15m bar's close and EMAs, as seen by each 5m bar
    k = d.time.dt.floor("15min")
    h15 = d.assign(k=k).groupby("k").close.last()
    hc, hf, hs = h15.to_numpy(), ema(h15.to_numpy(), p["fastLen"]), ema(h15.to_numpy(), p["slowLen"])
    pos = np.searchsorted(h15.index.to_numpy(), k.to_numpy())      # index of the 15m bar the 5m bar belongs to
    prev = pos - 1
    ok = prev >= 0
    I["htfBull"] = ok & (np.where(ok, hc[prev], np.nan) > np.where(ok, hf[prev], np.nan)) & (np.where(ok, hf[prev], np.nan) > np.where(ok, hs[prev], np.nan))
    I["htfBear"] = ok & (np.where(ok, hc[prev], np.nan) < np.where(ok, hf[prev], np.nan)) & (np.where(ok, hf[prev], np.nan) < np.where(ok, hs[prev], np.nan))
    return I


def signals(I, p):
    o, h, l, c, ef, es, atr = I["o"], I["h"], I["l"], I["c"], I["ef"], I["es"], I["atr"]
    sh = lambda x, n=1: np.r_[np.full(n, np.nan), x[:-n]]
    bull = (ef > es) & (c > I["vwap"]) & (ef > sh(ef, 3)) & (I["adx"] >= p["buyADX"]) & (I["dip"] > I["dim"])
    bear = (ef < es) & (c < I["vwap"]) & (ef < sh(ef, 3)) & (I["adx"] >= p["sellADX"]) & (I["dim"] > I["dip"])
    pbl = pd.Series(l - ef).rolling(p["pullbackLen"]).min().to_numpy(); pbh = pd.Series(h - ef).rolling(p["pullbackLen"]).max().to_numpy()
    pr = I["press"]
    S = {}
    S["BUY-PB"] = bull & (pbl <= 0) & (c > ef) & (c > sh(h)) & (c > o) & (pr > 0) & (pr > sh(pr)) & (I["rvol"] >= p["buyPBVol"])
    S["SELL-PB"] = bear & (pbh >= 0) & (c < ef) & (c < sh(l)) & (c < o) & (pr < 0) & (pr < sh(pr)) & (I["rvol"] >= p["sellPBVol"])
    ph = sh(pd.Series(h).rolling(p["breakoutLen"]).max().to_numpy()); pl = sh(pd.Series(l).rolling(p["breakoutLen"]).min().to_numpy())
    S["BUY-BO"] = bull & (c > ph) & (c > o) & (I["rvol"] >= p["buyBOVol"]) & (I["body"] >= 0.65) & (I["rng"] <= 2.5 * atr) & (pr > 0.25)
    S["SELL-BO"] = bear & (c < pl) & (c < o) & (I["rvol"] >= p["sellBOVol"]) & (I["body"] >= 0.65) & (I["rng"] <= 2.5 * atr) & (pr < -0.25)
    swl = pd.Series(l).rolling(p["swingLen"]).min().to_numpy(); swh = pd.Series(h).rolling(p["swingLen"]).max().to_numpy()
    bsl = np.minimum(swl - 0.15 * atr, c - p["minRiskATR"] * atr); ssl = np.maximum(swh + 0.15 * atr, c + p["minRiskATR"] * atr)
    return S, bsl, ssl


def backtest(d, p, mode="TV"):
    I = indicators(d, p); S, bsl, ssl = signals(I, p)
    o, h, l, c, atr = I["o"], I["h"], I["l"], I["c"], I["atr"]
    hm = d.time.dt.strftime("%H:%M").to_numpy(); n = len(c)
    insess = (hm >= "09:00") & (hm < "23:15"); exitnow = (hm >= "23:15") & (hm < "23:30")
    day = d.time.dt.normalize().to_numpy()
    slip = p["slip_ticks"] * p["tick"]
    pos = None; last_entry = -10 ** 9; trades = []; pending = None
    for i in range(n):
        # fill a pending entry at this bar's open
        if pending is not None and pos is None:
            side, sid, sl, tp, sig_i = pending; pending = None
            if day[i] == day[sig_i]:
                pos = dict(side=side, id=sid, entry=o[i] + side * slip, sl=sl, tp=tp, i=i, sig=sig_i)
        if pos is not None and i >= pos["i"]:
            s = pos["side"]; sl, tp = pos["sl"], pos["tp"]
            hit_sl = (l[i] <= sl) if s > 0 else (h[i] >= sl); hit_tp = (h[i] >= tp) if s > 0 else (l[i] <= tp)
            ex = None
            if hit_sl and hit_tp:
                if mode == "TV":                    # open -> nearer extreme first
                    high_first = abs(h[i] - o[i]) < abs(o[i] - l[i])
                    tp_first = high_first if s > 0 else not high_first
                    ex = (tp, "TP") if tp_first else (sl, "SL")
                else:
                    ex = (sl, "SL")
            elif hit_sl:
                ex = (sl, "SL")
            elif hit_tp:
                ex = (tp, "TP")
            if ex is not None:
                px = ex[0]
                if ex[1] == "SL" and ((o[i] < sl) if s > 0 else (o[i] > sl)) and i > pos["i"]:
                    px = o[i]                       # gapped through the stop
                if ex[1] == "TP" and ((o[i] > tp) if s > 0 else (o[i] < tp)) and i > pos["i"]:
                    px = o[i]
                pos.update(exit=px - s * slip, why=ex[1], xi=i); trades.append(pos); pos = None
            elif exitnow[i] or (i + 1 < n and day[i + 1] != day[i]):
                pos.update(exit=c[i] - s * slip, why="SQUARE-OFF", xi=i); trades.append(pos); pos = None
        if pos is None and pending is None and insess[i] and not exitnow[i] and i - last_entry >= p["cooldown"] and np.isfinite(atr[i]):
            b = p["enableBuyPB"] and S["BUY-PB"][i] or p["enableBuyBO"] and S["BUY-BO"][i]
            se = p["enableSellPB"] and S["SELL-PB"][i] or p["enableSellBO"] and S["SELL-BO"][i]
            if b and I["htfBull"][i] or (b and not p["buyHTF"]):
                r = c[i] - bsl[i]
                if 0 < r <= p["buyMaxRisk"] * atr[i]:
                    pending = (1, "BUY-PB" if (p["enableBuyPB"] and S["BUY-PB"][i]) else "BUY-BO", bsl[i], c[i] + r * p["buyRR"], i); last_entry = i
            elif se and I["htfBear"][i] or (se and not p["sellHTF"]):
                r = ssl[i] - c[i]
                if 0 < r <= p["sellMaxRisk"] * atr[i]:
                    pending = (-1, "SELL-PB" if (p["enableSellPB"] and S["SELL-PB"][i]) else "SELL-BO", ssl[i], c[i] - r * p["sellRR"], i); last_entry = i
    T = pd.DataFrame(trades)
    if T.empty:
        return T
    T["time"] = d.time.to_numpy()[T.i]; T["exit_time"] = d.time.to_numpy()[T.xi]
    T["pts"] = T.side * (T.exit - T.entry)
    T["comm"] = p["comm"] * (T.entry + T.exit)
    T["net_pts"] = T.pts - T["comm"]
    T["risk"] = T.side * (T.entry - T.sl)
    T["R"] = T.net_pts / T.risk
    T["net_rs_lot"] = T.net_pts * 30                     # SILVER lot = 30 kg, price per kg
    return T


def summary(T):
    if T.empty:
        return dict(trades=0)
    w = T.net_pts > 0; gw, gl = T.net_pts[w].sum(), -T.net_pts[~w].sum()
    eq = T.net_rs_lot.cumsum(); dd = (eq.cummax() - eq).max()
    st = cur = 0
    for x in ~w:
        cur = cur + 1 if x else 0; st = max(st, cur)
    return dict(trades=len(T), accuracy=w.mean(), tp_hit=(T.why == "TP").mean(), net_rs_lot=T.net_rs_lot.sum(), avg_rs=T.net_rs_lot.mean(),
                pf=gw / gl if gl > 0 else np.inf, max_dd_rs=dd, worst_streak=st, avg_R=T.R.mean(),
                per_month=len(T) / max(1, (T.time.max() - T.time.min()).days / 30.4))


def load():
    d = D.m5("SILVER")[["time", "open", "high", "low", "close", "volume"]].sort_values("time").reset_index(drop=True)
    return d


if __name__ == "__main__":
    d = load(); print("SILVER 5m", d.time.min(), d.time.max(), len(d))
    rows = []
    for mode in ("TV", "conservative"):
        T = backtest(d, P, mode)
        T.to_csv(f"research/v2/results/arm_v4_silver_trades_{mode}.csv", index=False)
        rows.append(dict(run=f"default ({mode})", **summary(T)))
        for k, g in T.groupby("id"):
            rows.append(dict(run=f"  {k} ({mode})", **summary(g)))
        for y, g in T.groupby(T.time.dt.year):
            rows.append(dict(run=f"  {y} ({mode})", **summary(g)))
    print(pd.DataFrame(rows).round(3).to_string())
