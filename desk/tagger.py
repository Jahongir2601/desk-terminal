"""Tag a headline with the tickers on this screen that it can move.

Plain keyword rules, so every tag can be explained: `explain(title)` returns
the exact words that produced each ticker.
"""

from __future__ import annotations

import re

# (ticker, category, patterns).  Order matters only for ties.
_RULES: list[tuple[str, str, list[str]]] = [
    # --- your stocks -----------------------------------------------------
    ("NVDA", "equities", [r"\bnvidia\b", r"\bnvda\b", r"jensen huang"]),
    ("TSLA", "equities", [r"\btesla\b", r"\btsla\b", r"\bmusk\b", r"\brobotaxi\b", r"\bcybertruck\b"]),
    ("PLTR", "equities", [r"\bpalantir\b", r"\bpltr\b"]),
    ("AMD", "equities", [r"\bamd\b", r"advanced micro devices"]),
    ("AAPL", "equities", [r"\bapple\b(?!\s+(?:pie|juice|cider|tree))", r"\biphone\b", r"\baapl\b", r"tim cook"]),
    ("MSFT", "equities", [r"\bmicrosoft\b", r"\bmsft\b", r"\bazure\b", r"\bnadella\b"]),
    ("META", "equities", [r"\bmeta platforms\b", r"\bmeta\b", r"\bfacebook\b", r"\binstagram\b",
                          r"\bwhatsapp\b", r"\bzuckerberg\b"]),
    ("GOOGL", "equities", [r"\balphabet\b", r"\bgoogle\b", r"\bgoogl?\b", r"\byoutube\b", r"\bwaymo\b"]),
    ("AMZN", "equities", [r"\bamazon\b", r"\bamzn\b", r"\baws\b", r"\bbezos\b"]),
    ("AVGO", "equities", [r"\bbroadcom\b", r"\bavgo\b"]),
    ("MSTR", "equities", [r"\bmicrostrategy\b", r"\bstrategy inc\b", r"\bmstr\b", r"\bsaylor\b"]),
    ("COIN", "equities", [r"\bcoinbase\b"]),
    # --- crypto ----------------------------------------------------------
    ("BTCUSD", "crypto", [r"\bbitcoin\b", r"\bbtc\b", r"\bcrypto(?:currency|currencies)?\b", r"\bstablecoins?\b"]),
    ("ETHUSD", "crypto", [r"\bether(?:eum)?\b", r"\beth\b", r"\bdefi\b"]),
    ("SOLUSD", "crypto", [r"\bsolana\b", r"\bsol\b"]),
    ("XRPUSD", "crypto", [r"\bxrp\b", r"\bripple\b"]),
    # --- commodities -----------------------------------------------------
    ("GC1", "commodities", [r"\bgold\b", r"\bbullion\b", r"precious metals?"]),
    ("SI1", "commodities", [r"\bsilver\b"]),
    ("CL1", "commodities", [r"\boil\b", r"\bcrude\b", r"\bopec\b", r"\bbrent\b", r"\bwti\b",
                            r"\bgasoline\b", r"\bexxon\b", r"\bchevron\b"]),
    # --- rates and FX ----------------------------------------------------
    ("USGG10YR", "macro", [r"\btreasur(?:y|ies)\b", r"\bbond yields?\b", r"\byields?\b", r"\bfed\b",
                           r"federal reserve", r"\bfomc\b", r"\bpowell\b", r"rate (?:cut|hike)s?",
                           r"interest rates?", r"\binflation\b", r"\bcpi\b", r"\bpayrolls\b", r"jobs report"]),
    ("DXY", "macro", [r"\bdollar\b", r"\bgreenback\b", r"\bdxy\b"]),
    ("EURUSD", "macro", [r"\beuro\b", r"\becb\b", r"\beurozone\b", r"\blagarde\b"]),
    ("USDJPY", "macro", [r"\byen\b", r"bank of japan", r"\bboj\b"]),
    # --- indices ---------------------------------------------------------
    ("NDX", "equities", [r"\bnasdaq\b", r"tech stocks?", r"big tech", r"magnificent (?:seven|7)",
                         r"\bchips?\b", r"\bchipmakers?\b", r"\bsemiconductors?\b", r"\bai\b",
                         r"artificial intelligence", r"data cent(?:er|re)s?"]),
    ("SPX", "equities", [r"wall street", r"s&p 500", r"stock market", r"\bstocks\b", r"\bequities\b",
                         r"\bfed\b", r"federal reserve", r"\bpowell\b", r"\btariffs?\b", r"\brecession\b",
                         r"\binflation\b", r"jobs report", r"\bpayrolls\b", r"u\.s\. economy"]),
    ("INDU", "equities", [r"\bdow\b", r"dow jones industrial", r"wall street", r"stock market"]),
    ("RTY", "equities", [r"russell 2000", r"small[- ]caps?"]),
    ("VIX", "equities", [r"\bvix\b", r"volatility index", r"\bsell-?off\b"]),
    ("DAX", "equities", [r"\bdax\b", r"\bgerman(?:y)?\b", r"\bbundesbank\b", r"\bvolkswagen\b", r"\bsiemens\b",
                         r"european (?:stocks?|shares|markets|indexes|indices|banks)"]),
    ("UKX", "equities", [r"\bftse\b", r"\buk\b", r"\bbritain\b", r"\bbritish\b", r"bank of england",
                         r"\bsterling\b", r"european (?:stocks?|shares|markets|indexes|indices|banks)"]),
    ("N225", "equities", [r"\bnikkei 225\b", r"\bnikkei\b(?! asia)", r"\bjapan(?:ese)?\b", r"\btokyo\b",
                          r"bank of japan", r"\bboj\b", r"\btoyota\b", r"\bsoftbank\b", r"\bsony\b"]),
    ("HSI", "equities", [r"hang seng", r"hong kong", r"\bchina\b", r"\bchinese\b", r"\bbeijing\b",
                         r"\balibaba\b", r"\btencent\b", r"\bbyd\b", r"\bxiaomi\b"]),
    ("KOSPI", "equities", [r"\bkospi\b", r"south korea", r"\bkorean?\b", r"\bseoul\b", r"\bsamsung\b",
                           r"sk hynix", r"\bhyundai\b"]),
]

# Themes that pull in specific stocks in addition to the index above.
_THEMES: list[tuple[list[str], list[str]]] = [
    ([r"\bchips?\b", r"\bchipmakers?\b", r"\bsemiconductors?\b", r"\btsmc\b"], ["NVDA", "AMD", "AVGO"]),
    ([r"\bai\b", r"artificial intelligence", r"data cent(?:er|re)s?"], ["NVDA", "MSFT"]),
    ([r"\bbitcoin\b", r"\bbtc\b"], ["MSTR", "COIN"]),
]

_COMPILED = [(t, cat, [re.compile(p, re.I) for p in pats]) for t, cat, pats in _RULES]
_THEMES_C = [([re.compile(p, re.I) for p in pats], ts) for pats, ts in _THEMES]

# Shown in the news columns the way the reference screen shows them.
DISPLAY = {"BTCUSD": "BTC", "ETHUSD": "ETH", "SOLUSD": "SOL", "XRPUSD": "XRP"}

_SPECIFIC = {t for t, cat, _ in _RULES if cat in ("crypto", "commodities")} | {
    "NVDA", "TSLA", "PLTR", "AMD", "AAPL", "MSFT", "META", "GOOGL", "AMZN", "AVGO", "MSTR", "COIN"}


def explain(title: str) -> list[tuple[str, str, int]]:
    """Return (ticker, matched words, position) for every rule that fires."""
    hits: list[tuple[str, str, int]] = []
    seen: set[str] = set()
    for ticker, _cat, pats in _COMPILED:
        best = None
        for p in pats:
            m = p.search(title)
            if m and (best is None or m.start() < best.start()):
                best = m
        if best is not None and ticker not in seen:
            seen.add(ticker)
            hits.append((ticker, best.group(0), best.start()))
    for pats, tickers in _THEMES_C:
        for p in pats:
            m = p.search(title)
            if m:
                for t in tickers:
                    if t not in seen:
                        seen.add(t)
                        hits.append((t, m.group(0) + " (theme)", m.start() + 1000))
                break
    return hits


def tag(title: str, default_category: str = "equities", known: set[str] | None = None,
        limit: int = 3) -> tuple[list[str], str]:
    """Return (tickers, category) for a headline.

    Tickers named directly (a company, a coin, a commodity) come first, in the
    order they appear; index and theme tags follow.  `known` restricts the
    result to tickers that are actually on the screen.
    """
    hits = explain(title)
    if known is not None:
        hits = [h for h in hits if h[0] in known]
    hits.sort(key=lambda h: (0 if h[0] in _SPECIFIC and h[2] < 1000 else 1, h[2]))
    tickers = [h[0] for h in hits][:limit]
    cats = {cat for t, cat, _ in _RULES if t in tickers}
    if "crypto" in cats:
        category = "crypto"
    elif "commodities" in cats:
        category = "commodities"
    elif "macro" in cats and not (set(tickers) & _SPECIFIC):
        category = "macro"
    elif tickers:
        category = "equities" if cats & {"equities"} else default_category
    else:
        category = default_category
    return tickers, category


def show(ticker: str) -> str:
    return DISPLAY.get(ticker, ticker)
