"""Call every feed the screen uses exactly once and print one table:
panel, source, symbol, last value, time (UTC).

    python feedcheck.py            # prints the table, writes feed-check.md
"""

from __future__ import annotations

import datetime as dt
import sys
import time

from desk import config as C
from desk import feeds

UTC = dt.timezone.utc
rows: list[tuple[str, str, str, str, str, str]] = []   # panel, source, symbol, last, time, status


def when(ts: float | None, daily: bool = False) -> str:
    if ts is None:
        return "-"
    d = dt.datetime.fromtimestamp(ts, UTC)
    return d.strftime("%Y-%m-%d") if daily else d.strftime("%Y-%m-%d %H:%M:%S")


def num(v: float | None) -> str:
    if v is None:
        return "-"
    return f"{v:,.4f}" if abs(v) < 10 else f"{v:,.2f}"


def add(panel, source, symbol, last, time_, status="ok"):
    rows.append((panel, source, symbol, last, time_, status))


def main() -> int:
    try:
        sys.stdout.reconfigure(errors="replace")     # Windows consoles are not UTF-8 by default
    except (AttributeError, ValueError):
        pass
    t0 = time.time()
    print("Loading OpenBB in its helper process (slow the very first time)...", flush=True)
    feeds.OBB.start()

    # --- one Yahoo batch for indices, stocks, macro and the world map --------
    ysyms = [y for _t, _n, y, _c in C.INDICES] + [t for t, _n in C.STOCKS]
    ysyms += [s for _t, _n, kind, s, _c in C.MACRO if kind in ("yahoo", "us10y")]
    ysyms += [y for y, _n in C.MAP_INDICES.values()]
    try:
        yq = feeds.yahoo_quotes(ysyms)
        yerr = None
    except feeds.FeedError as exc:
        yq, yerr = {}, str(exc)

    def yrow(panel, shown, ysym):
        q = yq.get(ysym)
        if q is None:
            add(panel, "Yahoo batch quote (yfinance)", f"{shown} ({ysym})", "-", "-", "FAIL " + (yerr or "no quote"))
        elif feeds.is_stale(q):
            add(panel, q.source, f"{shown} ({ysym})", num(q.last), when(q.ts), "STALE")
        else:
            add(panel, q.source, f"{shown} ({ysym})", num(q.last), when(q.ts))

    for t, _n, y, _c in C.INDICES:
        yrow("World indices", t, y)
    for t, _n in C.STOCKS:
        yrow("Key stocks", t, t)

    # --- crypto ---------------------------------------------------------------
    pairs = [s for _t, _n, kind, s, _c in C.MACRO if kind == "crypto"]
    try:
        cq = feeds.crypto_tickers(pairs)
        cerr = None
    except feeds.FeedError as exc:
        cq, cerr = {}, str(exc)
    ex_id, skipped = feeds.crypto_exchange()
    crypto_src = f"ccxt {ex_id}" if ex_id else "ccxt (" + ", ".join(C.CRYPTO_EXCHANGES) + ")"

    for t, _n, kind, s, _c in C.MACRO:
        if kind == "crypto":
            q = cq.get(s)
            if q is None:
                add("Macro", crypto_src, f"{t} ({s})", "-", "-", "FAIL " + (cerr or "no ticker"))
            else:
                add("Macro", q.source, f"{t} ({q.symbol})", num(q.last),
                    when(q.ts) + (" (fetch time)" if q.ts_is_fetch_time else ""))
        elif kind == "us10y":
            try:
                q = feeds.us10y(yq)
                add("Macro", q.source, f"{t} ({q.symbol})", num(q.last), when(q.ts, q.daily))
            except feeds.FeedError as exc:
                add("Macro", "FRED / Yahoo", t, "-", "-", f"FAIL {exc}")
        else:
            yrow("Macro", t, s)

    for a3, (y, name) in C.MAP_INDICES.items():
        yrow("World map", f"{a3} {name}", y)

    # --- BTC candles (intraday chart + Kronos input) ---------------------------
    need = C.KRONOS_LOOKBACK + 20
    try:
        c5 = feeds.crypto_ohlcv(C.BTC_PAIR, C.KRONOS_TIMEFRAME, need)
        closed = c5[:-1]
        add("BTC intraday", f"{crypto_src} 5m candles", f"{C.BTC_PAIR} x{len(c5)}",
            num(c5[-1][4]), when(c5[-1][0] / 1000) + " (forming)")
        ok = len(closed) >= C.KRONOS_LOOKBACK
        add("Kronos input", f"{crypto_src} 5m candles",
            f"{C.BTC_PAIR} last {C.KRONOS_LOOKBACK} closed", num(closed[-1][4]), when(closed[-1][0] / 1000),
            "ok" if ok else f"FAIL only {len(closed)} closed candles")
    except feeds.FeedError as exc:
        add("BTC intraday", crypto_src, C.BTC_PAIR, "-", "-", f"FAIL {exc}")
        add("Kronos input", crypto_src, f"{C.BTC_PAIR} last {C.KRONOS_LOOKBACK} closed", "-", "-", f"FAIL {exc}")
    for label, tf, count in (("5D", "30m", 300), ("1M", "4h", 300), ("6M/YTD/1Y", "1d", 400)):
        try:
            c = feeds.crypto_ohlcv(C.BTC_PAIR, tf, count)
            add(f"BTC chart {label}", f"{crypto_src} {tf} candles", f"{C.BTC_PAIR} x{len(c)}",
                num(c[-1][4]), when(c[-1][0] / 1000) + " (forming)")
        except feeds.FeedError as exc:
            add(f"BTC chart {label}", crypto_src, C.BTC_PAIR, "-", "-", f"FAIL {exc}")

    # --- daily history for the GP command --------------------------------------
    start = dt.date.today() - dt.timedelta(days=365 * 2 + 320)
    for shown, sym in (("NVDA", "NVDA"), ("SPX", "^GSPC")):
        try:
            hist, src = feeds.daily_history(sym, start)
            add("GP chart", src, f"{shown} daily x{len(hist)}", num(hist[-1][4]), hist[-1][0])
        except feeds.FeedError as exc:
            add("GP chart", "OpenBB yfinance historical", shown, "-", "-", f"FAIL {exc}")

    # --- news -------------------------------------------------------------------
    for name, url, _cat, _w in C.NEWS_FEEDS:
        entries, err = feeds.fetch_feed(name, url)
        short = url.split("//", 1)[1]
        if err:
            add("News", "RSS (feedparser)", f"{name}: {short}", "-", "-", f"FAIL {err}")
            continue
        dated = [e for e in entries if e["ts"]]
        newest = max(dated, key=lambda e: e["ts"]) if dated else entries[0]
        stamp = when(newest["ts"]) if newest["ts"] else "feed has no timestamps"
        add("News", "RSS (feedparser)", f"{name}: {short}", f"{len(entries)} stories", stamp)

    # --- output -----------------------------------------------------------------
    fails = [r for r in rows if r[5].startswith("FAIL")]
    stale = [r for r in rows if r[5] == "STALE"]
    head = ("Panel", "Source", "Symbol", "Last value", "Time (UTC)", "Status")
    widths = [max(len(str(r[i])) for r in rows + [head]) for i in range(6)]
    widths[5] = min(widths[5], 90)
    line = "  ".join(h.ljust(w) for h, w in zip(head, widths))
    print("\n" + line + "\n" + "  ".join("-" * w for w in widths))
    for r in rows:
        print("  ".join(str(c).ljust(w) for c, w in zip(r, widths)))
    ex_id, skipped = feeds.crypto_exchange()
    print("\nCrypto exchange: " + (ex_id or "none reachable")
          + (".  Skipped: " + "; ".join(skipped) if skipped else ""))
    if not ex_id:
        print("  Every exchange in the list refused or could not be reached from this network.\n"
              "  If you use one that works for you, put its ccxt name in .env, e.g.  DESK_CRYPTO_EXCHANGE=okx")
    obb = feeds.OBB
    print(f"\n{len(rows)} feeds called once in {time.time() - t0:.0f}s: {len(rows) - len(fails) - len(stale)} ok, "
          f"{len(stale)} stale, {len(fails)} failed.  OpenBB {obb.version or 'not loaded'}; "
          f"FRED key {'found in .env' if obb.has_fred_key else 'not set (10Y uses Yahoo ^TNX)'}.")
    with open(C.ROOT / "feed-check.md", "w", encoding="utf-8") as fh:
        fh.write(f"# Feed check, {dt.datetime.now(UTC):%Y-%m-%d %H:%M} UTC\n\n")
        fh.write(f"{len(rows)} feeds called once: {len(rows) - len(fails) - len(stale)} ok, "
                 f"{len(stale)} stale, {len(fails)} failed.\n\n")
        fh.write("| " + " | ".join(head) + " |\n|" + "---|" * 6 + "\n")
        for r in rows:
            fh.write("| " + " | ".join(str(c).replace("|", "/") for c in r) + " |\n")
    feeds.OBB.stop()
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
