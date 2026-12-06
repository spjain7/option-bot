"""V2 Phase 1 – reference trade simulator, written independently of every earlier engine (one trade, plain loop).

Rules (same as HIT80's stated rules so the two can be reconciled):
  entry  = open of bar i+1 (signal on completed bar i)
  stop   = entry - side*R ; target = entry + side*(k+cost)*R   (net +kR after cost)
  bar order: stop checked before target on the same bar (conservative); from bar i+2 on a gap through the stop
  fills at the open, a gap through the target fills at the open
  contract switch on a bar -> exit at previous close ; max hold H bars -> exit at close of bar i+H
  session_end (optional bool array): intraday mode, exit at the close of the session's last bar.
Returns (win, exit_idx, r_net)."""
import numpy as np


def trade(o, h, l, c, i, side, R, k, cost, H, sw=None, session_last=None):
    n = len(o)
    e = o[i + 1]; st = e - side * R; tg = e + side * (k + cost) * R
    for j in range(1, H + 1):
        b = i + j
        if b >= n:
            return False, n - 1, side * (c[n - 1] - e) / R - cost
        if sw is not None and sw[b]:
            return False, b - 1, side * (c[b - 1] - e) / R - cost
        if j > 1 and ((o[b] <= st) if side > 0 else (o[b] >= st)):
            return False, b, side * (o[b] - e) / R - cost
        if (l[b] <= st) if side > 0 else (h[b] >= st):
            return False, b, side * (st - e) / R - cost
        if j > 1 and ((o[b] >= tg) if side > 0 else (o[b] <= tg)):
            return True, b, side * (o[b] - e) / R - cost
        if (h[b] >= tg) if side > 0 else (l[b] <= tg):
            return True, b, side * (tg - e) / R - cost
        if session_last is not None and session_last[b]:
            return False, b, side * (c[b] - e) / R - cost
        if j == H:
            return False, b, side * (c[b] - e) / R - cost


def sequential(sig, exit_of):
    out, nxt = [], -1
    for i in np.flatnonzero(sig):
        if i > nxt:
            out.append(i); nxt = exit_of[i]
    return np.array(out, int)
