"""trade lists (2026 + Nov) of the consistent-every-year shortlist (owner: check in our old way)."""
from research.qr4 import tradelist as TL
C = [("GOLD", "4h", 1, "PWHL", "RSI60_with", "ATR1|3R", "4h · breaks the previous week's high, RSI > 60"),
     ("GOLD", "4h", 1, "EMAPB_20", "EMA9_21_with+VWAP_with", "ATR1|TRAIL", "4h · pullback to EMA20 in an up-trend, EMA9 > EMA21, above VWAP"),
     ("SILVER", "4h", 1, "HA_2", "STRUCT_with+MACD0_with", "ATR1|TRAIL", "4h · 2 green Heikin-Ashi after red, higher highs/lows, MACD > 0"),
     ("SILVER", "30m", 1, "ST_14_2", "RSI60_with+RVOL1.5", "ATR1|TRAIL", "30m · Supertrend (14, 2) flips up, RSI > 60, volume ≥ 1.5×"),
     ("ZINC", "4h", 1, "EMAPB_9", "EMA9_21_with+PDC_against", "ATR1.5|3R", "4h · pullback to EMA9, EMA9 > EMA21, previous day red"),
     ("ZINC", "1h", 1, "EMAPB_50", "RVOL1+RSI50_with", "ATR1|TRAIL", "1h · pullback to EMA50 in an up-trend, volume ≥ average, RSI > 50"),
     ("CRUDEOIL", "1h", -1, "MACDX_12_26", "DT_neutral+PDC_against", "ATR1|TRAIL", "1h · MACD crosses down, daily trend flat, previous day green"),
     ("CRUDEOIL", "30m", 1, "ST_10_3", "VOL_expand", "ATR1|2.5R", "30m · Supertrend (10, 3) flips up while volatility expands")]
if __name__ == "__main__":
    TL.run(C, "consistent_tradelist.json")
