"""Confirmation filters (causal), each as (mask for BUY, mask for SELL). Side-relative where it has a direction
('with' = on the trade's side). Redundant pairs are not combined (same group -> never two filters of one group)."""
import numpy as np
import pandas as pd

from research.qr import ind as I


def build(f):
    """-> dict name -> (group, buy_mask, sell_mask)."""
    o, h, l, c, v = (f[x].to_numpy(float) for x in ("open", "high", "low", "close", "volume"))
    a = f["atr"].to_numpy(); n = len(c)
    F = {}

    def add(name, grp, b, s=None):
        b = np.nan_to_num(np.asarray(b, float)).astype(bool)
        s = b if s is None else np.nan_to_num(np.asarray(s, float)).astype(bool)
        F[name] = (grp, b, s)
    dtr = f["dtr"].to_numpy()
    add("DT_with", "daily trend", dtr == 1, dtr == -1)
    add("DT_neutral", "daily trend", dtr == 0)
    add("DT_notagainst", "daily trend", dtr != -1, dtr != 1)
    for nm, (x, y) in (("H4T", (80, 200)), ("H1T", (20, 50))):
        if f["tf"].iat[0] in ("4h", "1d") and nm == "H1T":
            continue
        mult = {"3m": 20 if nm == "H1T" else 80, "5m": 12 if nm == "H1T" else 48, "10m": 6 if nm == "H1T" else 24,
                "15m": 4 if nm == "H1T" else 16, "30m": 2 if nm == "H1T" else 8, "1hI": 1 if nm == "H1T" else 4,
                "1h": 1 if nm == "H1T" else 4, "2h": 1 if nm == "H1T" else 2, "4h": 1, "1d": 1}[f["tf"].iat[0]]
        ex, ey = I.ema(c, 20 * mult), I.ema(c, 50 * mult)
        up_, dn_ = (ex > ey) & (c > ey), (ex < ey) & (c < ey)
        add(f"{nm}_with", f"{nm} trend", up_, dn_)
    for x, y in ((9, 21), (20, 50), (50, 200)):
        ex, ey = f[f"e{x}"].to_numpy(), f[f"e{y}"].to_numpy()
        add(f"EMA{x}_{y}_with", "EMA alignment", ex > ey, ex < ey)
    r = f["rsi"].to_numpy()
    add("RSI50_with", "RSI", r > 50, r < 50)
    add("RSI60_with", "RSI", r > 60, r < 40)
    add("RSI_mid", "RSI", (r >= 40) & (r <= 60))
    add("RSI_against_ext", "RSI", r < 40, r > 60)                         # buying weakness / selling strength
    ad = f["adx"].to_numpy()
    for t in (15, 20, 25, 30, 35):
        add(f"ADX{t}", "ADX", ad >= t)
    add("ADX_low20", "ADX", ad < 20)
    m_, sg, hist = I.macd(c)
    add("MACD_with", "MACD", m_ > sg, m_ < sg)
    add("MACD0_with", "MACD", m_ > 0, m_ < 0)
    ar = a / pd.Series(a).rolling(100, min_periods=50).median().to_numpy()
    add("VOL_low", "volatility", ar < 0.8); add("VOL_mid", "volatility", (ar >= 0.8) & (ar <= 1.2)); add("VOL_high", "volatility", ar > 1.2)
    add("VOL_expand", "volatility", ar > I.shift(ar, 5) * 1.15); add("VOL_compress", "volatility", ar < I.shift(ar, 5) * 0.85)
    vx = f["volx"].to_numpy()
    for k in (1.0, 1.5, 2.0, 3.0):
        add(f"RVOL{k:g}", "relative volume", vx >= k)
    lab, doi = f["oilab"].to_numpy(), f["doi"].to_numpy(float)
    for L in ("LB", "SB", "SC", "LU"):
        add(f"OI_{L}", "previous-day OI", lab == L)
    add("OI_build_with", "previous-day OI", lab == "LB", lab == "SB")
    add("OI_price_with", "previous-day OI", np.isin(lab, ["LB", "SC"]), np.isin(lab, ["SB", "LU"]))
    add("OI_up", "previous-day OI", doi > 0); add("OI_down", "previous-day OI", doi < 0)
    add("OI_up1", "previous-day OI", doi >= 0.01)
    if f["tf"].iat[0] != "1d":
        vw = f["vwap"].to_numpy()
        add("VWAP_with", "VWAP", c > vw, c < vw)
    pdh, pdl = f["pdh"].to_numpy(), f["pdl"].to_numpy()
    add("ROOM1", "support/resistance", (pdh - c >= a) | (c > pdh), (c - pdl >= a) | (c < pdl))
    hh20, ll20 = I.roll_max(h, 20), I.roll_min(l, 20)
    add("ROOM20", "support/resistance", (hh20 - c) >= 1.5 * a, (c - ll20) >= 1.5 * a)
    add("NEAR_SUPPORT", "support/resistance", (c - ll20) <= a, (hh20 - c) <= a)
    from research.qr.ind import pivots
    sh1, _, sh2, _, sl1, _, sl2, _ = pivots(h, l, 3)
    add("STRUCT_with", "market structure", (sh1 > sh2) & (sl1 > sl2), (sh1 < sh2) & (sl1 < sl2))
    tm = f["tmin"].to_numpy()
    if f["tf"].iat[0] != "1d":
        add("SES_morning", "session", tm < 13 * 60); add("SES_afternoon", "session", (tm >= 13 * 60) & (tm < 17 * 60))
        add("SES_evening", "session", tm >= 17 * 60)
    dw = f["dow"].to_numpy()
    for k, nm in enumerate(("Mon", "Tue", "Wed", "Thu", "Fri")):
        add(f"DOW_{nm}", "day of week", dw == k)
    pdc, pdo = f["pdc"].to_numpy(), f["pdo"].to_numpy()
    add("PDC_with", "previous-day candle", pdc > pdo, pdc < pdo)
    add("PDC_against", "previous-day candle", pdc < pdo, pdc > pdo)
    gp = f["gap"].to_numpy()
    add("GAP_with", "gap", gp >= 0.2, gp <= -0.2); add("GAP_against", "gap", gp <= -0.2, gp >= 0.2); add("GAP_none", "gap", np.abs(gp) < 0.2)
    add("REG_trend", "regime", ad >= 25); add("REG_sideways", "regime", ad < 20); add("REG_volatile", "regime", ar > 1.3)
    return F
