"""MCX-INTRA-003 (02-Dec-2026, owner: "check with OI build-up also and find a winning setup"). Every intraday setup of
mcx_intraday.py (and the RAND baseline) split by YESTERDAY'S OI build-up from the MCX bhavcopy (total OI of all contracts,
near-contract price change; switch days excluded): LB long build-up (price up, OI up) · SB short build-up (down, up) ·
SC short covering (up, OI down) · LU long unwinding (down, OI down). Intraday OI history does not exist for 2022-26 (Angel
serves none for MCX; our own 1-min OI archive starts 30-Oct-2026), so yesterday's label is the OI information a live rule can use.
OI conditions: any · BUILD (LB for BUY, SB for SELL) · PRICE (yesterday's price on the trade side: LB/SC BUY, SB/LU SELL) ·
OIUP (OI rose, any price) · OIDN · BIG (BUILD with |OI change| >= 1 %).
Robust = positive in all 3 periods, >= 4 of 5 commodities positive, >= 80 trades, and >= 0.10R above the RAND baseline
with the same OI condition. Every combination counted (multiple-testing check).   python research/program/mcx_intraday_oi.py"""
import sys
from pathlib import Path
import numpy as np
import pandas as pd
ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "research/program/results"
SYMS = ["GOLD", "SILVER", "CRUDEOIL", "COPPER", "ZINC"]

T = pd.read_parquet(OUT / "mcx_intraday_trades.parquet")
lab = []
for s in SYMS:
    o = pd.read_parquet(f"/home/claude/rd/oilab_{s}.parquet"); o["day"] = pd.to_datetime(o["next"]).dt.normalize(); o["sym"] = s
    lab.append(o[["sym", "day", "lab", "doi"]])
L = pd.concat(lab)
T["day"] = pd.to_datetime(T.day).dt.normalize()
T = T.merge(L, on=["sym", "day"], how="left")
T = T[T.lab.notna()]
b = T.side > 0
C = {"any": T.R.notna(),
     "BUILD": (b & (T.lab == "LB")) | (~b & (T.lab == "SB")),
     "PRICE": (b & T.lab.isin(["LB", "SC"])) | (~b & T.lab.isin(["SB", "LU"])),
     "OIUP": T.doi > 0, "OIDN": T.doi < 0,
     "BIG": ((b & (T.lab == "LB")) | (~b & (T.lab == "SB"))) & (T.doi.abs() >= 0.01)}
F = {"any": T.R.notna(), "ALIGN": T.dtr == T.side, "NOTAGAINST": T.dtr != -T.side}
rows = []
for cn, cm in C.items():
    for fn, fm in F.items():
        X = T[cm & fm]
        for (st, sd, tg), g in X.groupby(["setup", "side", "tgt"]):
            r = dict(setup=st, side="BUY" if sd > 0 else "SELL", oi=cn, flt=fn, tgt=tg, n=len(g), win=round(100 * (g.R > 0).mean()), R=round(g.R.mean(), 3))
            r.update({p: round(g[g.per == p].R.mean(), 3) if (g.per == p).any() else np.nan for p in ("P1", "P2", "P3")})
            r.update({s: round(g[g.sym == s].R.mean(), 2) if (g.sym == s).any() else np.nan for s in SYMS})
            rows.append(r)
S = pd.DataFrame(rows)
B = S[S.setup == "RAND"].set_index(["side", "oi", "flt", "tgt"]).R
S["base"] = [B.get(k) for k in zip(S.side, S.oi, S.flt, S.tgt)]
S["edge"] = (S.R - S.base).round(3)
S["syms+"] = (S[SYMS] > 0).sum(axis=1)
S["ROBUST"] = (S[["P1", "P2", "P3"]].min(axis=1) > 0) & (S["syms+"] >= 4) & (S.n >= 80) & (S.edge >= 0.10) & (S.setup != "RAND")
S.to_csv(OUT / "mcx_intraday_oi_summary.csv", index=False)
pd.set_option("display.width", 260); pd.set_option("display.max_rows", 200)
real = S[S.setup != "RAND"]
print(f"combinations tested: {len(real)} · robust: {int(S.ROBUST.sum())} · expected by chance at this bar ≈ a few")
print("\nRAND baseline by OI condition (EOD):\n", S[(S.setup == "RAND") & (S.tgt == "EOD") & (S.flt == "any")][["side", "oi", "n", "win", "R", "P1", "P2", "P3"]].to_string(index=False))
print("\nROBUST:\n", S[S.ROBUST].sort_values(["side", "R"], ascending=[True, False]).to_string(index=False))
