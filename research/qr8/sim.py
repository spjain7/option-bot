"""QR-008 generic trade simulator (numba). One position at a time per instrument/strategy/side; signals that arrive while a trade
is open are skipped (as in all replicated sources). Fills:
  entry  : etype 0 = market at OPEN of bar ent[k]; etype 1 = stop order / 2 = limit order at epx[k], valid on bar ent[k] only (gap -> open)
  stop   : checked on every bar's high/low from the entry bar; a gap through the stop fills at the open
  target : limit; when stop and target are inside the same bar the STOP is assumed first (conservative)
  be     : once favourable excursion >= be_trig, stop moves to entry + be_lock (from the next bar)
  trail  : stop trails at trail distance behind the best CLOSE (from the next bar)
  xmask  : exit at the bar's CLOSE when True (signal exits: indicator crosses, channel breaks, time-of-day, session end)
  last   : forced exit at the close of bar last[k] (time stop / end of day)
returns per trade: entry bar, entry px, exit bar, exit px, reason (1 stop 2 target 3 signal/close 4 time/last 5 be/trail stop), mfe, mae"""
import numpy as np
from numba import njit


@njit(cache=True)
def run(o, h, l, c, ent, side, etype, epx, stop, tgt, last, be_trig, be_lock, trail, xmask, xmask_min_bars):
    n = len(c); K = len(ent)
    out = np.full((K, 7), np.nan)
    busy = -1
    for k in range(K):
        e = ent[k]
        if e <= busy or e >= n:
            continue
        s = side[k]
        if etype[k] == 1:
            px = epx[k]
            if s > 0:
                if h[e] < px:
                    continue
                px = max(px, o[e])
            else:
                if l[e] > px:
                    continue
                px = min(px, o[e])
        elif etype[k] == 2:
            px = epx[k]
            if s > 0:
                if l[e] > px:
                    continue
                px = min(px, o[e])
            else:
                if h[e] < px:
                    continue
                px = max(px, o[e])
        else:
            px = o[e]
        sl = stop[k]; tp = tgt[k]; L = min(last[k], n - 1)
        best = px; mfe = 0.0; mae = 0.0; moved = False
        xi = L; xp = c[L]; why = 4.0
        for j in range(e, L + 1):
            # stop
            if not np.isnan(sl):
                if s > 0 and l[j] <= sl:
                    xi = j; xp = min(sl, o[j]) if j > e else sl; why = 5.0 if moved else 1.0
                    mae = max(mae, px - l[j]); break
                if s < 0 and h[j] >= sl:
                    xi = j; xp = max(sl, o[j]) if j > e else sl; why = 5.0 if moved else 1.0
                    mae = max(mae, h[j] - px); break
            if not np.isnan(tp):
                if s > 0 and h[j] >= tp:
                    xi = j; xp = max(tp, o[j]) if j > e else tp; why = 2.0; mfe = max(mfe, h[j] - px); break
                if s < 0 and l[j] <= tp:
                    xi = j; xp = min(tp, o[j]) if j > e else tp; why = 2.0; mfe = max(mfe, px - l[j]); break
            if s > 0:
                mfe = max(mfe, h[j] - px); mae = max(mae, px - l[j])
            else:
                mfe = max(mfe, px - l[j]); mae = max(mae, h[j] - px)
            if xmask[j] and j - e >= xmask_min_bars:
                xi = j; xp = c[j]; why = 3.0; break
            # updates for the next bar
            if not np.isnan(be_trig[k]) and mfe >= be_trig[k]:
                nb = px + s * be_lock[k]
                if np.isnan(sl) or (s > 0 and nb > sl) or (s < 0 and nb < sl):
                    sl = nb; moved = True
            if not np.isnan(trail[k]):
                best = max(best, c[j]) if s > 0 else min(best, c[j])
                nt = best - s * trail[k]
                if np.isnan(sl) or (s > 0 and nt > sl) or (s < 0 and nt < sl):
                    sl = nt; moved = True
        out[k, 0] = e; out[k, 1] = px; out[k, 2] = xi; out[k, 3] = xp; out[k, 4] = why; out[k, 5] = mfe; out[k, 6] = mae
        busy = xi
    return out


def nanarr(n):
    return np.full(n, np.nan)
