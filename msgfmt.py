"""3-Dec-2026 owner: "all calls should follow the same clear pattern".
One presentation layer applied to every outgoing message list just before it is sent (alerts/run.py, cashstock/run.py,
cashstock/swing_run.py). It only changes LAYOUT, never a number, level, rule or the order of messages:

  call card (first line 🟢/🔴 BUY/SELL ...)      -> levels only:  "🟢 BUY GOLD FUT" + ▶️ Entry / 🛑 SL / 🎯 T1 / 🎯 T2 / 📦 Lot / ⏳ Valid
                                                   with the % distance from entry on SL and targets
  the timeframe / strategy label and any 🧪 EXPERIMENTAL line move from the card to the WHY message that follows it
  WHY message ("📌 WHY – X BUY (tf)")            -> "📌 X BUY – why" + "🧾 timeframe · strategy" (+ experimental) + tidy bullets
  one-line follow-ups (T1 HIT, EXIT, CANCELLED…) -> headline on line 1, details as bullets
Messages that do not match these shapes pass through unchanged."""
import re

LINE = "━━━━━━━━━━━━━━"
ICON = {"entry": "▶️", "sl": "🛑", "t1": "🎯", "t2": "🎯", "t3": "🎯", "target": "🎯", "lot": "📦", "qty": "📦", "valid": "⏳",
        "r:r": "⚖️", "risk": "💰", "trigger": "⚡", "contract": "📄", "option": "📄", "premium": "💵", "time": "⏱"}
LABEL = re.compile(r"^(Entry|SL|T1|T2|T3|Target|Lot|Qty|Valid|R:R|Risk|Trigger|Contract|Option|Premium|Time|Setup)\s*:\s?(.*)$")
HEAD = re.compile(r"^(🟢|🔴)\s*(BUY|SELL)\s+(.+?)\s*$")
NUM = re.compile(r"-?\d[\d,]*\.?\d*")
FOLLOW = ("🎯", "✅", "❌", "⏹", "🚫", "⛔", "⚡", "🔁", "⚠️", "ℹ️", "🔔", "➖", "🟡")


def _num(s):
    m = NUM.search(s or "")
    if not m:
        return None
    try:
        return float(m.group(0).replace(",", ""))
    except ValueError:
        return None


def _is_card(lines):
    return bool(lines) and HEAD.match(lines[0]) is not None and sum(LABEL.match(x) is not None for x in lines) >= 2


def _split_head(first):
    """'🟢 BUY  GOLD FUT  ·  4-HOUR · MACD' -> ('🟢 BUY GOLD FUT', '4-HOUR · MACD')."""
    m = HEAD.match(first)
    emo, side, rest = m.group(1), m.group(2), m.group(3)
    sep = r"\s{2,}·\s{2,}|\s+\|\s+" if re.search(r"\s{2,}·\s{2,}", rest) else r"\s+·\s+|\s+\|\s+"
    parts = [p.strip() for p in re.split(sep, rest) if p.strip()]
    inst = parts[0] if parts else rest
    return f"{emo} {side} {inst}", " · ".join(parts[1:])


def card(msg):
    """returns (new_card, moved_label, moved_lines)."""
    lines = msg.split("\n")
    head, label = _split_head(lines[0])
    side = 1 if "BUY" in lines[0][:8] else -1
    entry = None
    for x in lines:
        m = LABEL.match(x)
        if m and m.group(1) == "Entry":
            v = m.group(2)
            mm = re.search(r"\(signal close ([\d,\.]+)\)", v)
            entry = _num(mm.group(1)) if mm else _num(v)
    exch = next((e for e in ("MCX", "NSE", "BSE") if any(LABEL.match(x) and x.startswith("Lot") and e in x for x in lines)), "")
    out, moved = [head + (f"  ·  {exch}" if exch and exch not in head else "")], []
    for x in lines[1:]:
        if x.startswith("🧪") or "EXPERIMENTAL" in x.upper() and not LABEL.match(x):
            moved.append(x); continue
        m = LABEL.match(x)
        if not m:
            out.append(x); continue
        k, v = m.group(1), m.group(2).strip()
        if k == "Setup":                                     # strategy description belongs to the WHY message
            moved.append(f"Setup: {v}"); continue
        if k in ("SL", "T1", "T2", "T3", "Target") and entry and "%" not in v.split("(")[0]:
            p = _num(v)
            if p and abs(p / entry - 1) < 0.5 and re.match(r"^~?[\d,\.]+", v):
                pct = f"{100 * (p / entry - 1):+.1f}%"
                mm = re.match(r"^(~?[\d,\.]+)\s*\((.*)\)\s*$", v)
                v = f"{mm.group(1)}  ({pct} · {mm.group(2)})" if mm else re.sub(r"^(~?[\d,\.]+)", lambda g: f"{g.group(1)}  ({pct})", v, count=1)
        out.append(f"{ICON[k.lower()]} {k:<7} {v}")
    return "\n".join(out), label, moved


def why(msg, label="", moved=()):
    lines = msg.split("\n")
    m = re.match(r"^📌 WHY\s*[–-]\s*(.+?)(?:\s*\(([^)]*)\))?(?:\s*·\s*(.+))?\s*$", lines[0])
    if not m:
        return msg
    who, tf, tag = m.group(1).strip(), m.group(2), m.group(3)
    info = " · ".join(x for x in [label or tf, tag] if x)
    if tf and label and tf.lower() not in label.lower():
        info = f"{tf} · {info}"
    out = [f"📌 {who} – why"]
    if info:
        out.append(f"🧾 {info}")
    out += [x for x in moved if not (x.startswith("Setup: ") and x[7:].lower() in info.lower())]
    body = [x for x in lines[1:] if x != LINE]
    out.append(LINE)
    for x in body:
        b = re.match(r"^•\s*([A-Za-z/ ]{2,20}?)\s*:\s+(.*)$", x)
        out.append(f"• {b.group(1).strip()}: {b.group(2)}" if b else x)
    return "\n".join(out)


def followup(msg):
    if "\n" in msg or len(msg) < 90 or not msg.startswith(FOLLOW):
        return msg
    m = re.match(r"^(.{10,160}?\S):\s+(.+)$", msg)          # headline up to the first ': ' (not inside times like 15:12)
    if not m:
        return msg
    head, rest = m.group(1), m.group(2)
    parts = [p.strip() for p in re.split(r"\s+·\s+|(?<=[a-z0-9%)])\.\s+(?=[A-Z])", rest) if p.strip()]
    return head + "\n" + "\n".join(f"• {p}" for p in parts)


def polish(msgs):
    out = []
    i = 0
    msgs = list(msgs)
    while i < len(msgs):
        m = msgs[i]
        if not isinstance(m, str):
            out.append(m); i += 1; continue
        try:
            lines = m.split("\n")
            if _is_card(lines):
                c, label, moved = card(m)
                nxt = msgs[i + 1] if i + 1 < len(msgs) and isinstance(msgs[i + 1], str) else ""
                if nxt.startswith("📌 WHY"):
                    out.append(c); out.append(why(nxt, label, moved)); i += 2; continue
                # no WHY follows: keep the label and experimental lines on the card
                hl = c.split("\n")
                hl[0] = hl[0] + (f"  ·  {label}" if label else "")
                out.append("\n".join(hl[:1] + list(moved) + hl[1:])); i += 1; continue
            if m.startswith("📌 WHY"):
                out.append(why(m)); i += 1; continue
            out.append(followup(m))
        except Exception as e:                                # layout must never lose a message
            print(f"[msgfmt] kept original ({type(e).__name__}: {e})")
            out.append(m)
        i += 1
    return out
