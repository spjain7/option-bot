"""MCX news & event context (owner 4-Nov-2026: "connect futures calls with live news and possible impact").

1. enrich(msgs, now)      – every MCX futures CALL message gets a news block: up to 3 headlines from the last 24 h
                            (Google News RSS), a keyword tone tag, and any scheduled event in the next 24 h with its
                            MEASURED typical move.
2. alerts(state, now)     – separate messages: (a) a heads-up ~1-2 h before each scheduled event, (b) a fresh
                            high-impact headline (OPEC, Fed, war, sanctions…) on a commodity, max NEWS_MAX_DAY per day.

Tone tags are keyword matches, NOT a forecast. Event impact numbers are measured on MCX 1-hour candles Jul-2022 to Oct-2026
(average absolute 1-hour move in the event hour vs the same hour on other days; research ICSS-001 branch exp/icss-backtest).
Any failure (no internet, feed change) returns the messages unchanged – news can never block a call.
"""
import re, html
import urllib.request, urllib.parse
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
import pandas as pd

NEWS_ENABLED = True
NEWS_MAX_DAY = 4                      # high-impact headline alerts per day (all commodities together)
EVENT_LEAD_MIN = (45, 120)            # event heads-up sent when the event is this many minutes away

QUERY = {
    "CRUDEOIL": "crude oil price OR OPEC OR Brent",
    "NATURALGAS": "natural gas price OR Henry Hub OR LNG",
    "GOLD": "gold price OR bullion",
    "SILVER": "silver price",
    "COPPER": "copper price OR LME copper",
    "ZINC": "zinc price OR LME zinc",
    "ALUMINIUM": "aluminium price OR aluminum price LME",
}
BULL = {
    "_": ["surge", "jump", "rally", "soar", "record high", "spike", "climb", "gain", "rise", "rises", "higher", "up "],
    "CRUDEOIL": ["output cut", "production cut", "supply disruption", "inventory draw", "stocks fall", "sanction", "attack", "outage", "drawdown"],
    "NATURALGAS": ["cold", "freeze", "storage draw", "lng outage", "heatwave", "supply disruption"],
    "GOLD": ["rate cut", "safe haven", "safe-haven", "geopolitical", "central bank buying", "weak dollar", "dollar falls"],
    "SILVER": ["rate cut", "safe haven", "industrial demand", "solar demand", "weak dollar", "dollar falls"],
    "COPPER": ["stimulus", "supply disruption", "mine strike", "shortage", "china demand"],
}
BEAR = {
    "_": ["slump", "plunge", "tumble", "drop", "fall", "slide", "sink", "lowest", "lower", "down ", "decline", "slips", "eases",
          "crash", "plummet", "sell-off", "selloff", "rout"],
    "CRUDEOIL": ["output hike", "production increase", "inventory build", "stocks rise", "ceasefire", "demand worries", "surplus"],
    "NATURALGAS": ["mild weather", "storage build", "injection", "warm weather", "oversupply"],
    "GOLD": ["rate hike", "strong dollar", "dollar rises", "hawkish", "profit taking", "profit-taking"],
    "SILVER": ["rate hike", "strong dollar", "dollar rises", "hawkish", "profit taking"],
    "COPPER": ["demand worries", "tariff", "slowdown", "surplus", "inventories rise"],
}
RELEVANT = {"CRUDEOIL": ["oil", "crude", "brent", "wti", "opec"], "NATURALGAS": ["gas", "lng", "henry hub"],
            "GOLD": ["gold", "bullion"], "SILVER": ["silver"], "COPPER": ["copper"], "ZINC": ["zinc"],
            "ALUMINIUM": ["aluminium", "aluminum"]}
HIGH_IMPACT = ["opec", "fed ", "federal reserve", "rate cut", "rate hike", "war", "attack", "sanction", "tariff", "ceasefire",
               "hurricane", "strike", "embargo", "missile", "explosion", "outage", "emergency"]

# measured on MCX 1h candles (Jul-2022 – Oct-2026): (avg % move in the event hour, same hour other days, 90th pct)
IMPACT = {
    "NG_STORAGE": {"NATURALGAS": (1.28, 0.74, 2.54), "CRUDEOIL": (0.59, 0.54, 1.33)},
    "EIA_CRUDE": {"CRUDEOIL": (0.59, 0.54, 1.22)},
    "US_JOBS": {"SILVER": (0.66, 0.37, 1.57), "GOLD": (0.26, 0.18, 0.64), "COPPER": (0.33, 0.21, 0.73),
                "CRUDEOIL": (0.59, 0.48, 1.19), "NATURALGAS": (0.88, 1.00, 1.84)},
}
AFFECTS = {"EIA_CRUDE": ["CRUDEOIL"], "NG_STORAGE": ["NATURALGAS"],
           "US_JOBS": ["GOLD", "SILVER", "COPPER", "CRUDEOIL"], "US_CPI": ["GOLD", "SILVER", "COPPER", "CRUDEOIL"],
           "FOMC": ["GOLD", "SILVER", "COPPER", "CRUDEOIL", "NATURALGAS", "ZINC", "ALUMINIUM"]}
LABEL = {"EIA_CRUDE": "EIA crude inventory (US)", "NG_STORAGE": "EIA natural-gas storage (US)", "US_JOBS": "US jobs report (NFP)",
         "US_CPI": "US CPI inflation", "FOMC": "US Fed (FOMC) rate decision"}
# dated events, US Eastern clock time. Owner: add / check dates here (BLS CPI schedule, federalreserve.gov FOMC calendar).
DATED = [("US_CPI", "2026-11-10 08:30"), ("FOMC", "2026-12-09 14:00"), ("US_CPI", "2026-12-10 08:30")]


def _us_dst(d):
    y = d.year
    m = pd.Timestamp(y, 3, 8); start = m + pd.Timedelta(days=(6 - m.weekday()) % 7)
    n = pd.Timestamp(y, 11, 1); end = n + pd.Timedelta(days=(6 - n.weekday()) % 7)
    return start <= pd.Timestamp(d).normalize() < end


def _et_to_ist(day, hhmm):
    """US Eastern clock time on `day` -> IST (naive). EDT = UTC-4 -> +9:30; EST = UTC-5 -> +10:30."""
    t = pd.Timestamp(f"{pd.Timestamp(day):%Y-%m-%d} {hhmm}")
    return t + pd.Timedelta(hours=9, minutes=30) + (pd.Timedelta(0) if _us_dst(t) else pd.Timedelta(hours=1))


def events(now, hours=24):
    """Scheduled events from now to now+hours: list of (key, ist_time)."""
    now = pd.Timestamp(now).tz_localize(None) if pd.Timestamp(now).tzinfo else pd.Timestamp(now)
    out = []
    for k in range(-1, 3):
        d = (now - pd.Timedelta(hours=12)).normalize() + pd.Timedelta(days=k)    # ET date ≈ IST date - ~10 h
        wd = d.weekday()
        if wd == 2:
            out.append(("EIA_CRUDE", _et_to_ist(d, "10:30")))
        if wd == 3:
            out.append(("NG_STORAGE", _et_to_ist(d, "10:30")))
        if wd == 4 and d.day <= 7:
            out.append(("US_JOBS", _et_to_ist(d, "08:30")))
    for key, et in DATED:
        t = pd.Timestamp(et)
        out.append((key, _et_to_ist(t.normalize(), f"{t:%H:%M}")))
    out = sorted({(k, t) for k, t in out if now <= t <= now + pd.Timedelta(hours=hours)}, key=lambda x: x[1])
    return out


def impact_line(key, name):
    v = IMPACT.get(key, {}).get(name)
    if v:
        x = v[0] / v[1] if v[1] else 1
        return f"usually moves {name} {v[0]:.2f}% in that hour ({x:.1f}× a normal hour; 1 in 10 times > {v[2]:.1f}%)"
    if key in ("US_CPI", "FOMC"):
        return "high-volatility event – expect a sharp move either way; SL may slip"
    return "no measured effect on this commodity"


def _fetch(q, timeout=8):
    url = "https://news.google.com/rss/search?" + urllib.parse.urlencode(
        {"q": f"{q} when:1d", "hl": "en-IN", "gl": "IN", "ceid": "IN:en"})
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (option-bot alerts)"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        root = ET.fromstring(r.read())
    out = []
    for it in root.iter("item"):
        title = html.unescape(it.findtext("title") or "").strip()
        try:
            ts = parsedate_to_datetime(it.findtext("pubDate")).astimezone(tz=None)
            ts = pd.Timestamp(ts).tz_convert("Asia/Kolkata").tz_localize(None)
        except Exception:
            ts = None
        out.append(dict(title=title, link=it.findtext("link") or "", time=ts))
    out.sort(key=lambda x: x["time"] or pd.Timestamp(0), reverse=True)
    return out


_CACHE = {}


def headlines(name, now, hours=24):
    if name not in QUERY:
        return []
    if name not in _CACHE:
        try:
            _CACHE[name] = _fetch(QUERY[name])
        except Exception as e:
            print(f"[news] {name}: fetch failed {type(e).__name__}")
            _CACHE[name] = []
    lo = pd.Timestamp(now).tz_localize(None) - pd.Timedelta(hours=hours) if pd.Timestamp(now).tzinfo else pd.Timestamp(now) - pd.Timedelta(hours=hours)
    rel = RELEVANT.get(name, [])
    return [h for h in _CACHE[name] if (h["time"] is None or h["time"] >= lo)
            and any(w in h["title"].lower().split(" - ")[0] for w in rel)                       # headline is about it
            and not (name != "GOLD" and "gold" in h["title"].lower().split(" - ")[0][:25])]  # gold stories leak into others


def tone(name, title):
    t = " " + re.sub(r"\s+-\s+[^-]{2,40}$", "", title).lower() + " "        # publisher name excluded
    hit = lambda w: re.search(r"(?<![a-z])" + re.escape(w.strip()) + r"(?:s|es|ed|d|ing)?(?![a-z])", t) is not None   # whole words ('crises' is not 'rise')
    b = sum(hit(w) for w in BULL["_"] + BULL.get(name, []))
    s = sum(hit(w) for w in BEAR["_"] + BEAR.get(name, []))
    return "▲ bullish words" if b > s else "▼ bearish words" if s > b else "• neutral"


def _publisher(title):
    m = re.search(r"\s+-\s+([^-]{2,40})$", title)
    return m.group(1).strip() if m else ""


_STORY = {}


def story(title, timeout=8):
    """2-3 line summary of the story behind a headline: the publisher's snippet from Bing News RSS for the same headline
    (best word overlap >= 50 %). Returns '' when nothing matches – the alert then says so instead of guessing."""
    head = re.sub(r"\s+-\s+[^-]{2,40}$", "", title)
    if head in _STORY:
        return _STORY[head]
    words = re.findall(r"[a-z0-9$]+", head.lower())
    out = ""
    try:
        q = " ".join(words[:12])
        url = "https://www.bing.com/news/search?" + urllib.parse.urlencode({"q": q, "format": "rss"})
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (option-bot alerts)"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            root = ET.fromstring(r.read())
        best = 0.0
        for it in root.iter("item"):
            t = set(re.findall(r"[a-z0-9$]+", html.unescape(it.findtext("title") or "").lower()))
            ov = len(t & set(words)) / max(1, len(set(words)))
            desc = re.sub(r"<[^>]+>", "", html.unescape(it.findtext("description") or "")).strip()
            if ov > best and ov >= 0.5 and len(desc) > 40:
                best, out = ov, desc
    except Exception as e:
        print(f"[news] story lookup failed {type(e).__name__}")
    out = re.sub(r"\s+", " ", out)
    out = re.sub(r"^[^()]{0,80}?\((?:Reuters|Bloomberg|AP|AFP|PTI|IANS|ANI)\)\s*[-–]\s*", "", out)   # drop "By X HOUSTON, Dec 2 (Reuters) - "
    if len(out) > 300:
        cut = out[:300].rsplit(". ", 1)[0]
        out = (cut + ".") if len(cut) > 120 else out[:299] + "…"
    _STORY[head] = re.sub(r"[*_`\[\]]", "", out)
    return _STORY[head]


# 31-Dec-2026 owner: "don't switch off – improve with detailed impact and news". Each topic: keywords, the commodities it
# moves, direction for each (+1 up / -1 down) and WHY in plain words. Rule of thumb from how these markets usually react –
# not a forecast; the card also shows how the benchmark actually moved since the headline.
PLAYBOOK = [
    ("tariff", ["tariff", "import duty", "duties"],
     {"COPPER": -1, "ZINC": -1, "ALUMINIUM": -1, "SILVER": -1, "CRUDEOIL": -1, "GOLD": 1},
     "Tariffs make metal dearer inside the US and slow world trade. Traders often ship metal into the US BEFORE a tariff "
     "starts; once it starts that rush ends, US buying slows and LME / MCX prices usually soften, while the US (COMEX) "
     "price holds a premium. Gold tends to gain as a trade-war hedge."),
    ("opec cut", ["output cut", "production cut", "opec+ cut", "cuts output", "extend cuts"], {"CRUDEOIL": 1},
     "Less oil supply from OPEC+ supports crude prices."),
    ("opec hike", ["output hike", "production increase", "raise output", "boost output", "unwind cuts"], {"CRUDEOIL": -1},
     "More OPEC+ oil on the market usually pushes crude lower."),
    ("stock draw", ["inventory draw", "stocks fall", "drawdown", "storage draw", "inventories fall"],
     {"CRUDEOIL": 1, "NATURALGAS": 1}, "Stockpiles falling means demand is beating supply – supportive for prices."),
    ("stock build", ["inventory build", "stocks rise", "storage build", "inventories rise", "injection"],
     {"CRUDEOIL": -1, "NATURALGAS": -1}, "Stockpiles rising means supply is beating demand – pressure on prices."),
    ("fed dovish", ["rate cut", "cuts rates", "dovish", "easing"], {"GOLD": 1, "SILVER": 1, "COPPER": 1, "CRUDEOIL": 1},
     "Lower US rates weaken the dollar and lower the cost of holding gold and silver – usually bullish for metals."),
    ("fed hawkish", ["rate hike", "raises rates", "hawkish", "higher for longer"], {"GOLD": -1, "SILVER": -1, "COPPER": -1},
     "Higher US rates strengthen the dollar – usually bearish for gold, silver and base metals."),
    ("conflict", ["war", "attack", "missile", "strike on", "drone", "sanction", "embargo", "explosion"],
     {"CRUDEOIL": 1, "GOLD": 1, "SILVER": 1, "NATURALGAS": 1},
     "Conflict or sanctions raise supply risk for oil and gas and send money into gold as a safe haven."),
    ("peace", ["ceasefire", "peace deal", "truce", "sanctions lifted"], {"CRUDEOIL": -1, "GOLD": -1},
     "Less conflict risk takes the risk premium out of oil and gold."),
    ("china stimulus", ["stimulus", "china demand", "pboc", "infrastructure spending"],
     {"COPPER": 1, "ZINC": 1, "ALUMINIUM": 1, "CRUDEOIL": 1}, "China is the biggest buyer of metals and oil – stimulus lifts demand."),
    ("supply hit", ["mine strike", "outage", "supply disruption", "shutdown", "force majeure", "smelter"],
     {"COPPER": 1, "ZINC": 1, "ALUMINIUM": 1, "CRUDEOIL": 1, "NATURALGAS": 1}, "Lost supply tightens the market – supportive."),
    ("weather cold", ["cold", "freeze", "winter storm", "arctic", "heatwave"], {"NATURALGAS": 1},
     "Extreme weather lifts gas demand for heating / power."),
    ("weather mild", ["mild weather", "warm weather", "warmer"], {"NATURALGAS": -1}, "Mild weather cuts gas demand."),
    ("hurricane", ["hurricane", "tropical storm"], {"CRUDEOIL": 1, "NATURALGAS": 1},
     "Gulf of Mexico storms can shut oil and gas output and LNG terminals."),
    ("dollar up", ["dollar rises", "strong dollar", "dollar jumps"], {"GOLD": -1, "SILVER": -1, "COPPER": -1, "CRUDEOIL": -1},
     "A stronger dollar makes commodities dearer abroad – usually bearish."),
    ("dollar down", ["dollar falls", "weak dollar", "dollar slides"], {"GOLD": 1, "SILVER": 1, "COPPER": 1, "CRUDEOIL": 1},
     "A weaker dollar usually lifts commodity prices."),
]
BENCH = {"COPPER": ("HG=F", "COMEX copper"), "CRUDEOIL": ("CL=F", "WTI crude"), "NATURALGAS": ("NG=F", "Henry Hub gas"),
         "GOLD": ("GC=F", "COMEX gold"), "SILVER": ("SI=F", "COMEX silver"), "ALUMINIUM": ("ALI=F", "COMEX aluminium")}


def playbook(name, title):
    """-> (topic, direction, why) for the first topic whose words are in the headline and that moves this commodity."""
    t = " " + re.sub(r"\s+-\s+[^-]{2,40}$", "", title).lower() + " "
    for topic, words, eff, why in PLAYBOOK:
        if name in eff and any(re.search(r"(?<![a-z])" + re.escape(w) + r"(?:s|es|ed|d|ing)?(?![a-z])", t) for w in words):
            return topic, eff[name], why
    return None, 0, ""


def reaction(name, since, timeout=8):
    """% move of the world benchmark (Yahoo 5-min) from the headline time to now, plus today's move. None if unavailable."""
    if name not in BENCH:
        return None
    sym, label = BENCH[name]
    try:
        import json
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?interval=5m&range=2d"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            res = json.load(r)["chart"]["result"][0]
        if not res.get("timestamp"):
            return None                                   # market shut / no bars: show nothing rather than stale numbers
        ts = pd.to_datetime(res["timestamp"], unit="s") + pd.Timedelta(hours=5, minutes=30)   # IST
        cl = pd.Series(res["indicators"]["quote"][0]["close"], index=ts).dropna()
        if len(cl) < 2:
            return None
        last = float(cl.iloc[-1])
        prev = float(res["meta"].get("chartPreviousClose") or res["meta"].get("previousClose") or 0)
        before = cl[cl.index <= since] if since is not None else cl.iloc[:0]
        mv = (last / float(before.iloc[-1]) - 1) if len(before) else None
        return dict(label=label, last=last, since=mv, day=(last / prev - 1) if prev else None)
    except Exception as e:
        print(f"[news] {name}: benchmark move unavailable {type(e).__name__}")
        return None


_API = {}


def mcx_move(name, now):
    """MCX near-month future from Angel (set by alerts(.., api, master)): last price, % vs yesterday's close, day range."""
    api, master = _API.get("api"), _API.get("master")
    if api is None or master is None:
        return None
    try:
        day = pd.Timestamp(now).normalize()
        m = master[(master["name"] == name) & (master["exch_seg"] == "MCX") & (master["instrumenttype"] == "FUTCOM")
                   & (master["expiry_dt"] > day)].sort_values("expiry_dt")
        if m.empty:
            return None
        tok = str(m.token.iloc[0])
        q = (api.quotes({"MCX": [tok]}) or {}).get(tok) or {}
        lp, pc = float(q.get("ltp") or 0), float(q.get("close") or 0)
        if not lp:
            return None
        return dict(label=f"MCX {name} {m.expiry_dt.iloc[0]:%b} fut", last=lp, day=(lp / pc - 1) if pc else None,
                    since=None, hi=float(q.get("high") or 0), lo=float(q.get("low") or 0))
    except Exception as e:
        print(f"[news] {name}: MCX price unavailable {type(e).__name__}")
        return None


def related(name, h, now, n=3):
    """other headlines of the last 24 h on the same story (>= 2 shared key words)."""
    key = set(w for w in re.findall(r"[a-z]{4,}", _short(h["title"], 300).lower())) - {"price", "prices", "market", "says", "with", "from"}
    out = []
    for o in headlines(name, now, hours=24):
        if o["title"] == h["title"]:
            continue
        if len(key & set(re.findall(r"[a-z]{4,}", o["title"].lower()))) >= 2:
            out.append(o)
        if len(out) >= n:
            break
    return out


def news_msg(name, h, now=None):
    """3-Dec-2026: commodity and time up front, headline, source. 31-Dec-2026 owner: detailed impact – what happened, why
    it matters, which way it usually pushes MCX, how the benchmark has actually moved, related coverage, what to watch."""
    now = now if now is not None else (h["time"] or pd.Timestamp.now())
    head = re.sub(r"[*_`\[\]]", "", _short(h["title"], 200))           # no Markdown control characters
    when = f" · {h['time']:%d-%b %H:%M} IST" if h["time"] is not None else ""
    src = _publisher(h["title"])
    st = story(h["title"])
    topic, d, why = playbook(name, h["title"])
    rel = related(name, h, now)
    rx = reaction(name, h["time"])
    L = [f"📰 {name} – HIGH-IMPACT NEWS{when}", "━━━━━━━━━━━━━━", f"“{head}”", *([f"Source: {src}"] if src else []), ""]
    if d:
        L.append(f"🎯 Usual effect on MCX {name}: {'▲ BULLISH' if d > 0 else '▼ BEARISH'} ({topic})")
    else:
        L.append(f"🎯 Usual effect on MCX {name}: unclear – headline tone {tone(name, h['title'])}")
    L += ["", "📝 What happened", st or ("Only the headline is out so far." + (" Related coverage below." if rel else ""))]
    if why:
        L += ["", "💡 Why it matters", why,
              "MCX prices = world price × USD/INR, so a weaker rupee cushions a fall and a stronger rupee adds to it."]
    mx = mcx_move(name, now)
    if mx:
        L += ["", f"📊 {mx['label']} {fp_(mx['last'])}" + (f" · {mx['day']:+.2%} vs yesterday" if mx["day"] is not None else "")
              + (f" · day range {fp_(mx['lo'])}–{fp_(mx['hi'])}" if mx["hi"] and mx["lo"] else "")]
        if d and mx["day"] is not None and abs(mx["day"]) >= 0.002:
            L[-1] += " ✅ moving with the news" if (mx["day"] > 0) == (d > 0) else " ⚠️ not moving with the news yet"
    if rx:
        mv = []
        if rx["since"] is not None:
            mv.append(f"{rx['since']:+.2%} since the headline")
        if rx["day"] is not None:
            mv.append(f"{rx['day']:+.2%} today")
        if mv:
            conf = ""
            if d and rx["since"] is not None and abs(rx["since"]) >= 0.002:
                conf = " ✅ market agrees" if (rx["since"] > 0) == (d > 0) else " ⚠️ market NOT agreeing yet"
            L += ["", f"📈 {rx['label']} {fp_(rx['last'])}: " + " · ".join(mv) + conf]
    if rel:
        L += ["", "🗞 Related coverage (24 h)"] + [f"• {_short(o['title'], 110)}" for o in rel]
    if d:
        L += ["", "👀 What to watch",
              f"• {'PE' if d < 0 else 'CE'} side only if MCX {name} confirms: {'breaks below' if d < 0 else 'breaks above'} "
              f"the day's {'low' if d < 0 else 'high'} / first-30-min range – the watcher flags it.",
              f"• No fresh {'CE' if d < 0 else 'PE'} buys against the news for the next hour."]
    L += ["", "ℹ️ Usual reaction from past behaviour, not a guarantee · always use a stop"]
    return "\n".join(L)


def fp_(x):
    return f"{x:,.0f}" if abs(x) >= 1000 else f"{x:,.2f}"


def _short(title, n=95):
    title = re.sub(r"\s+-\s+[^-]{2,40}$", "", title)       # drop " - Publisher"
    return title if len(title) <= n else title[: n - 1] + "…"


def block(name, now, side=None):
    """News block for one MCX commodity (text) – appended under a futures call."""
    hs = headlines(name, now)[:3]
    ev = [(k, t) for k, t in events(now) if name in AFFECTS.get(k, [])]
    if not hs and not ev:
        return ""
    lines = ["", "📰 News & events (context only, not part of the signal)"]
    tones = []
    for h in hs:
        tg = tone(name, h["title"]); tones.append(tg)
        lines.append(f"• {_short(h['title'])}  [{tg}{', ' + format(h['time'], '%H:%M') if h['time'] is not None else ''}]")
    if side and hs:
        nb, ns = sum("bullish" in t for t in tones), sum("bearish" in t for t in tones)
        if (side == "BUY" and ns > nb) or (side == "SELL" and nb > ns):
            lines.append(f"⚠️ Headline keywords lean AGAINST this {side} – check the news before entering")
        elif (side == "BUY" and nb > ns) or (side == "SELL" and ns > nb):
            lines.append(f"✅ Headline keywords lean WITH this {side}")
    for k, t in ev:
        lines.append(f"🗓 {LABEL[k]} at {t:%a %H:%M} IST – {impact_line(k, name)}")
    return "\n".join(lines)


_CALL = re.compile(r"(BUY|SELL)\b[^\n]*?\b(CRUDEOIL|NATURALGAS|GOLD|SILVER|COPPER|ZINC|ALUMINIUM)\b")


def enrich(msgs, now):
    """Append a news block to every MCX futures call (first line names BUY/SELL + commodity, and it has Entry and SL)."""
    if not NEWS_ENABLED:
        return msgs
    out = []
    for m in msgs:
        try:
            first = m.split("\n", 1)[0]
            g = _CALL.search(first)
            if g and "Entry" in m and "SL" in m and "OPTION" not in first.upper():
                b = block(g.group(2), now, g.group(1))
                if b:
                    m = m + "\n" + b
        except Exception as e:
            print(f"[news] enrich failed {type(e).__name__}")
        out.append(m)
    return out


def alerts(state, now, api=None, master=None):
    """Event heads-ups + high-impact headline alerts. Dedup in state['news']. api/master (optional): MCX price on the card."""
    _API.update(api=api, master=master)
    if not NEWS_ENABLED:
        return []
    now_n = pd.Timestamp(now).tz_localize(None) if pd.Timestamp(now).tzinfo else pd.Timestamp(now)
    ns = state.setdefault("news", {"sent_ev": [], "seen": [], "day": "", "n": 0})
    if ns.get("day") != f"{now_n:%Y-%m-%d}":
        ns.update(day=f"{now_n:%Y-%m-%d}", n=0)
    msgs = []
    for k, t in events(now_n, hours=3):
        mins = (t - now_n).total_seconds() / 60
        key = f"{k}|{t:%Y-%m-%d %H:%M}"
        big = k in ("US_CPI", "FOMC") or any(v[0] >= 1.3 * v[1] for v in IMPACT.get(k, {}).values())
        if big and EVENT_LEAD_MIN[0] <= mins <= EVENT_LEAD_MIN[1] and key not in ns["sent_ev"]:
            ns["sent_ev"] = (ns["sent_ev"] + [key])[-40:]
            mv = []
            for name in AFFECTS[k]:
                v = IMPACT.get(k, {}).get(name)
                mv.append(f"{name} {v[0]:.2f}%" if v else name)
            lines = [f"🗓 {LABEL[k]} at {t:%H:%M} IST (in {int(mins)} min)",
                     "Usual move in that hour: " + " · ".join(mv),
                     "SL may slip · new entries: wait for the candle after the release."]
            msgs.append("\n".join(lines))
    for name in QUERY:
        if ns["n"] >= NEWS_MAX_DAY:
            break
        for h in headlines(name, now_n, hours=1):
            low = " " + h["title"].lower() + " "
            hid = re.sub(r"\W+", "", h["title"].lower())[:80]
            if hid in ns["seen"] or not any(w in low for w in HIGH_IMPACT):
                continue
            ns["seen"] = (ns["seen"] + [hid])[-300:]
            ns["n"] += 1
            msgs.append(news_msg(name, h, now_n))
            break
    return msgs
