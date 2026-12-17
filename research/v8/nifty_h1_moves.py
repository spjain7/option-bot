"""Per-call movement after each hourly NIFTY futures signal (owner 17-Dec-2026: "how they move, best profit / loss after
the call"). Research only. Signals as in NIFTY-H1-100 (hourly close 10:15..14:15), entry at the next 5m open, tracked to
the session's last 5m close (no stop, no target). Raw NIFTY points. For every call:
  max_up / max_dn  best and worst move from entry to the close (points, in the call's direction)
  first            which came first: +100 or -100 ('+100', '-100', 'none'); same for 200 ('+200','-200')
  close_pts        move at the session close
  python -m research.v8.nifty_h1_moves -> research/v8/results/nifty_h1_moves.csv"""
import numpy as np
import pandas as pd

from research.v8 import nifty_intraday as N
from research.v8.nifty_h1_100 import hourly


def first_hit(F, A, k):
    """F/A = running favourable / adverse arrays per 5m bar; which of +k / -k is touched first ('-' wins a tie)."""
    a = np.argmax(A >= k) if (A >= k).any() else None
    f = np.argmax(F >= k) if (F >= k).any() else None
    if a is None and f is None:
        return "none"
    if f is None or (a is not None and a <= f):
        return f"-{k}"
    return f"+{k}"


def run(start="2023-03-01"):
    from research.qr8 import data as D
    D._gap_adjust = lambda d, *a, **k: d                                 # intraday only: raw contract prices (real points)
    d = N.load(); d = d[d.time >= pd.Timestamp(start) - pd.Timedelta(days=60)]
    Dd = N.daily(d); rows = []; prevH = None
    for day, g in d.groupby("day"):
        g = g.reset_index(drop=True)
        if day not in Dd.index or len(g) < 40 or g.time.iloc[0].strftime("%H:%M") != "09:15":
            prevH = None; continue
        Dr = Dd.loc[day]; H = hourly(g)
        O, Hh, L, C = (g[c].to_numpy(float) for c in ("open", "high", "low", "close"))
        A_ = pd.concat([prevH, H]) if prevH is not None else H; k0 = len(A_) - len(H)
        c, h, l, o = A_.c.to_numpy(), A_.h.to_numpy(), A_.l.to_numpy(), A_.o.to_numpy()
        e9, e21 = pd.Series(c).ewm(span=9).mean().to_numpy(), pd.Series(c).ewm(span=21).mean().to_numpy()
        dl = np.diff(c, prepend=c[0]); up = pd.Series(np.maximum(dl, 0)).ewm(alpha=1 / 14).mean()
        dn = pd.Series(np.maximum(-dl, 0)).ewm(alpha=1 / 14).mean(); rsi = (100 - 100 / (1 + up / (dn + 1e-9))).to_numpy()
        rg = h - l; avg = pd.Series(rg).rolling(20, min_periods=5).mean().shift().to_numpy()
        fh, fl = H.h.iloc[0], H.l.iloc[0]; done = set()
        for j in range(k0, len(A_)):
            hb = j - k0
            if hb > 4 or day < pd.Timestamp(start):
                continue
            i = int(H.i5.iloc[hb]) + 1
            if i >= len(O):
                continue
            sig = []
            for nm, n in (("10-hour breakout", 10), ("5-hour breakout", 5)):
                if j >= n:
                    if c[j] > h[j - n:j].max(): sig.append((nm, 1))
                    elif c[j] < l[j - n:j].min(): sig.append((nm, -1))
            if hb >= 1:
                if c[j] > fh: sig.append(("First-hour breakout", 1))
                elif c[j] < fl: sig.append(("First-hour breakout", -1))
            if c[j] > Dr.ph: sig.append(("Yesterday high/low break", 1))
            elif c[j] < Dr.pl: sig.append(("Yesterday high/low break", -1))
            if np.isfinite(avg[j]) and rg[j] >= 1.5 * avg[j] and abs(c[j] - o[j]) >= 0.6 * rg[j]:
                sig.append(("Strong hourly candle", int(np.sign(c[j] - o[j]))))
            if j >= 21:
                if e9[j] > e21[j] and e9[j - 1] <= e21[j - 1]: sig.append(("EMA 9/21 cross", 1))
                if e9[j] < e21[j] and e9[j - 1] >= e21[j - 1]: sig.append(("EMA 9/21 cross", -1))
            if j >= 15:
                if rsi[j - 1] < 40 and c[j] > o[j] and c[j] > c[j - 1]: sig.append(("RSI pullback", 1))
                if rsi[j - 1] > 60 and c[j] < o[j] and c[j] < c[j - 1]: sig.append(("RSI pullback", -1))
            for nm, s in sig:
                if (nm, s) in done:
                    continue
                done.add((nm, s)); e = O[i]
                F = np.maximum.accumulate((Hh[i:] - e) if s > 0 else (e - L[i:]))
                Ad = np.maximum.accumulate((e - L[i:]) if s > 0 else (Hh[i:] - e))
                rows.append(dict(date=day.strftime("%Y-%m-%d"), time=g.time.iloc[i].strftime("%H:%M"), setup=nm,
                                 side="BUY" if s > 0 else "SELL", trend=bool(np.nan_to_num(Dr.trend) == s),
                                 entry=round(e, 1), max_up=round(F[-1], 1), max_dn=round(Ad[-1], 1),
                                 close_pts=round((C[-1] - e) * s, 1), f100=first_hit(F, Ad, 100), f200=first_hit(F, Ad, 200)))
        prevH = H
    T = pd.DataFrame(rows); N.OUT.mkdir(parents=True, exist_ok=True); T.to_csv(N.OUT / "nifty_h1_moves.csv", index=False)
    return T


if __name__ == "__main__":
    T = run()
    g = T.groupby(["setup", "side"])
    S = pd.DataFrame(dict(calls=g.size(), up100=g.apply(lambda x: (x.max_up >= 100).mean()),
                          first100=g.apply(lambda x: (x.f100 == "+100").mean()), against100=g.apply(lambda x: (x.f100 == "-100").mean()),
                          up200=g.apply(lambda x: (x.max_up >= 200).mean()), avg_up=g.max_up.mean(), avg_dn=g.max_dn.mean(),
                          close=g.close_pts.mean())).round(2)
    print(len(T), T.date.min(), T.date.max()); print(S.to_string())
