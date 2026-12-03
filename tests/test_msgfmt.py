"""msgfmt.polish: layout only – levels-first cards, label/experimental moved to WHY, readable follow-ups; numbers untouched."""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import msgfmt as F

CARD = """🟢 BUY  GOLD FUT  ·  4-HOUR · MACD momentum
━━━━━━━━━━━━━━
Entry   : 1,30,450  (no chase beyond 1,30,900)
SL      : 1,29,600
T1      : 1,31,300  (1R – book HALF, move SL to cost 1,30,450)
T2      : 1,31,725  (1.5R – exit the rest)
R:R     : 1:1.5 · risk ₹85,000 per lot
Lot     : 100  ·  Feb expiry  ·  MCX
Valid   : enter by 03-Dec 17:00"""
WHY = """📌 WHY – GOLD BUY (4-hour)
• Signal  : 03-Dec 13:00 candle – MACD crossed up with price above EMA200
• Numbers : close 1,30,450 · ATR 560 · RSI 61 · ADX 27
• Exit    : half at T1 (stop then moves to cost), rest at T2 or SL · time exit after 12 candles (~2 sessions)
• Strength: tier A – 211 backtest trades, 58% won, +0.21R avg after real MCX costs (backtest, not a guarantee)
Alert only – no auto trade. Not investment advice."""
DTC = """🔴 SELL  SILVER FUT  ·  INTRADAY · 🧪 EXPERIMENTAL – day-trend continuation
━━━━━━━━━━━━━━
Entry   : 1,52,300  (now; skip if price has moved more than 450 further)
SL      : 1,54,600  (0.5 × daily ATR)
Target  : none – hold to the 23:00 square-off (exit alert follows)
Lot     : 30  ·  Mar expiry  ·  MCX"""
DTCW = """📌 WHY – SILVER SELL (intraday)
━━━━━━━━━━━━━━
• Chart   : 13:30 checkpoint – 15-min close 1,52,300
• Record  : BACKTEST ONLY – 542 trades 2023-26, +0.18R avg after costs (GOLD / SILVER only). No live record yet → EXPERIMENTAL, small size.
Alert only – no auto trade. Not investment advice."""
T1 = "🎯 T1 HIT – GOLD FUT BUY (4-hour) at 1,31,300: book HALF (+1R, +₹42,500 per lot on the half) · SL for the rest moved to cost 1,30,450 · T2 1,31,725"
EXIT = "❌ EXIT – SILVER FUT SELL (intraday day-trend, EXPERIMENTAL) at 1,54,600: stop-loss · −1.00R · −₹69,000 per lot before costs"
CASHNEW = "🟢 BUY AETHER  ·  NSE cash\n━━━━━━━━━━━━━━\n▶️ Entry   tomorrow's open  (ref. 1,917.60)\n🛑 SL      1,691.10   (-11.8%)"


def nums(s):
    return sorted(re.findall(r"\d[\d,]*\.?\d*", s))


def test_card_levels_only_and_why_gets_label():
    c, w = F.polish([CARD, WHY])
    assert c.split("\n")[0] == "🟢 BUY GOLD FUT  ·  MCX" and "MACD" not in c
    assert "▶️ Entry" in c and "🛑 SL" in c and "🎯 T1" in c and "📦 Lot" in c
    assert "(-0.7%)" in c and "(+0.7% · 1R" in c and "(+1.0% · 1.5R" in c                   # distance from entry
    assert w.startswith("📌 GOLD BUY – why") and "🧾" in w and "4-HOUR · MACD momentum" in w
    for x in re.findall(r"\d[\d,]*\.?\d*", CARD + WHY):                           # no number lost
        assert x in c + w


def test_experimental_moves_to_why():
    c, w = F.polish([DTC, DTCW])
    assert "EXPERIMENTAL" not in c and c.split("\n")[0] == "🔴 SELL SILVER FUT  ·  MCX"
    assert "INTRADAY · 🧪 EXPERIMENTAL – day-trend continuation" in w
    assert "(+1.5% · 0.5" in c                                                         # SELL: stop above entry


def test_followups_readable():
    a, b = F.polish([T1, EXIT])
    assert a.split("\n")[0] == "🎯 T1 HIT – GOLD FUT BUY (4-hour) at 1,31,300" and a.count("\n• ") == 3
    assert b.split("\n")[0].startswith("❌ EXIT – SILVER FUT SELL") and "• −1.00R" in b


def test_untouched_messages_pass_through():
    assert F.polish([CASHNEW, "plain note"]) == [CASHNEW, "plain note"]
    assert F.polish([CARD])[0].split("\n")[0] == "🟢 BUY GOLD FUT  ·  MCX  ·  4-HOUR · MACD momentum"   # no WHY after it: label kept


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for f in fns:
        f()
    print(f"{len(fns)} checks passed")
    for m in F.polish([CARD, WHY, DTC, DTCW, T1, EXIT]):
        print(m); print("-----")
