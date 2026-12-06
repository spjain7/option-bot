"""QR-010 stage 2: deep intraday dip / spike entries simulated with exit-on-bounce and ATR brackets (non-overlapping, same session),
plus a random-entry control with the same exits. Selection on DISC+VAL only; HOLD and RECENT reported."""
import numpy as np, pandas as pd
from pathlib import Path
from research.qr8 import sim as SIM
from research.qr10 import m15 as M

ENTRIES = []  # (label, p, k, rsi_n, rsi_t, cons, trend)
for p in (10, 20):
    for k in (1.5, 2, 2.5, 3):
        for rn, rt in ((2, 5), (2, 10), (3, 10), (5, 20), (14, 25), (None, None)):
            for cons in (0, 3):
                for tr in (0, 1, 2):
                    ENTRIES.append((p, k, rn, rt, cons, tr))
EXITS = ["RSIREC", "MAREC", "ATR1/2", "ATR1/1", "ATR0.5/1", "T4", "EOD"]


def sig(F, s, e):
    p, k, rn, rt, cons, tr = e
    c, atr, S, R, n = F["c"], F["atr"], F["S"], F["R"], F["n"]
    m = ((S[p] - c) / atr >= k) if s > 0 else ((c - S[p]) / atr >= k)
    if rn:
        m &= (R[rn] < rt) if s > 0 else (R[rn] > 100 - rt)
    if cons:
        pc = np.r_[np.nan, c[:-1]]; dn = (c < pc) if s > 0 else (c > pc)
        r = pd.Series(dn.astype(int)).groupby((~dn).cumsum()).cumsum().to_numpy(); m &= r >= cons
    if tr == 1:
        m &= (c > S[200]) if s > 0 else (c < S[200])
    elif tr == 2:
        dt = F["dtrend"]; m &= (dt == True) if s > 0 else (dt == False)
    m &= F["pos_end"] >= 2
    return np.nan_to_num(m.astype(float)).astype(bool)


def simulate(F, s, m, ex, p, cst):
    o, h, l, c, n, dl, atr = F["o"], F["h"], F["l"], F["c"], F["n"], F["dlast"], F["atr"]
    idx = np.flatnonzero(m[:-1]); idx = idx[dl[idx + 1] == dl[idx]] if F.get("intraday", True) else idx
    if not len(idx):
        return np.zeros(0), np.zeros(0, int)
    K = len(idx); ent = (idx + 1).astype(np.int64); fill = o[ent]; nan = np.full(K, np.nan)
    stop = nan.copy(); tgt = nan.copy(); xm = np.zeros(n, bool); last = dl[ent].astype(np.int64)
    if ex == "RSIREC":
        r = F["R"][2]; xm = (r > 50) if s > 0 else (r < 50)
    elif ex == "MAREC":
        xm = (c > F["S"][p]) if s > 0 else (c < F["S"][p])
    elif ex.startswith("ATR"):
        t_, s_ = (float(x) for x in ex[3:].split("/")); a = atr[idx]; stop = fill - s * s_ * a; tgt = fill + s * t_ * a
    elif ex == "T4":
        last = np.minimum(idx + 4, dl[ent]).astype(np.int64)
    xm = np.nan_to_num(np.asarray(xm, float)).astype(bool)
    res = SIM.run(o, h, l, c, ent, np.full(K, float(s)), np.zeros(K, np.int64), nan, stop, tgt, last, nan, nan, nan, xm, 0)
    res = res[~np.isnan(res[:, 0])]
    return s * (res[:, 3] / res[:, 1] - 1) - cst, res[:, 0].astype(int)


def run():
    syms = [("MCX", s, False) for s in M.MCX] + [("STOCKS", s, False) for s in M.STK]
    rec = sorted(p.stem[3:] for p in Path("/home/claude/wtS/research/data/m5").glob("eq_*.csv"))
    syms += [("RECENT", s, True) for s in rec]
    rows = []; rng = np.random.default_rng(3)
    for grp, sym, r_ in syms:
        b = M.bars15(sym, r_)
        if len(b) < (200 if r_ else 600):
            continue
        F = M.features(b); per = np.full(len(b), "HOLD") if r_ else M.period(sym, b.time); cst = M.STK_COST if grp != "MCX" else M.cost(sym)
        for s in (1, -1):
            for ei, e in enumerate(ENTRIES):
                m = sig(F, s, e)
                if m.sum() < 3:
                    continue
                for ex in EXITS:
                    ret, eb = simulate(F, s, m, ex, e[0], cst)
                    for p in ("DISC", "VAL", "HOLD"):
                        q = ret[per[eb] == p]
                        if len(q):
                            rows.append((grp if grp != "RECENT" else "STOCKS", "RECENT" if grp == "RECENT" else p, s, ei, ex, len(q), (q > 0).sum(), q.sum()))
            # random control: same count of entries as a typical rule (2% of bars), same exits
            rm = (rng.random(len(b)) < 0.02) & (F["pos_end"] >= 2)
            for ex in EXITS:
                ret, eb = simulate(F, s, rm, ex, 20, cst)
                for p in ("DISC", "VAL", "HOLD"):
                    q = ret[per[eb] == p]
                    if len(q):
                        rows.append((grp if grp != "RECENT" else "STOCKS", "RECENT" if grp == "RECENT" else p, s, -1, ex, len(q), (q > 0).sum(), q.sum()))
        print(grp, sym, flush=True)
    R = pd.DataFrame(rows, columns=["group", "period", "side", "ei", "exit", "n", "wins", "sum"])
    R = R.groupby(["group", "period", "side", "ei", "exit"]).sum().reset_index()
    R.to_parquet(M.RD / "stage2.parquet")
    return R


if __name__ == "__main__":
    run()
