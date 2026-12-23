"""Every live data call the screen makes.  No sample or cached market numbers:
when a call fails the caller gets a FeedError and the panel shows the failure.

Sources
  quotes   Yahoo Finance batch quote, through yfinance's own session
           (fallback: OpenBB's yfinance quote)
  history  OpenBB  obb.yfinance.*.price.historical   (fallback: yfinance)
  US 10Y   OpenBB  obb.fred.economy.fred_series("DGS10") with your FRED key
           (fallback: FRED's REST API, then Yahoo ^TNX)
  crypto   ccxt public endpoints of the first reachable exchange in
           config.CRYPTO_EXCHANGES, no key
  news     public RSS feeds, parsed with feedparser
"""

from __future__ import annotations

import calendar
import datetime as dt
import html
import json
import logging
import os
import queue
import re
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from . import config as C
from . import tagger

UTC = dt.timezone.utc

# yfinance reports rate limits through logging; keep that off the screen.
logging.getLogger("yfinance").setLevel(logging.CRITICAL)


class FeedError(Exception):
    """A live call failed.  The message never contains a key."""


def _scrub(text: str) -> str:
    key = os.environ.get("FRED_API_KEY")
    if key:
        text = text.replace(key, "***")
    return " ".join(text.split())[:300]


@dataclass
class Quote:
    symbol: str                 # the source's own symbol
    last: float | None
    change: float | None
    pct: float | None
    ts: float | None            # epoch seconds of the last trade / observation
    source: str
    name: str | None = None
    state: str | None = None
    ts_is_fetch_time: bool = False   # the source gives no trade time
    daily: bool = False              # a daily series: show the date, not a clock
    open: float | None = None        # today's session, when the source gives it
    high: float | None = None
    low: float | None = None
    volume: float | None = None
    gmtoff: float = 0.0              # exchange offset from UTC, seconds


# ---------------------------------------------------------------------------
# OpenBB helper process
# ---------------------------------------------------------------------------
class ObbClient:
    """Talks to desk/obb_worker.py over stdin/stdout, one JSON line each way."""

    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None
        self.ready = threading.Event()
        self.failed: str | None = None
        self.version: str | None = None
        self.has_fred_key = False
        self._lock = threading.Lock()
        self._lines: queue.Queue = queue.Queue()
        self._next_id = 0

    def start(self) -> None:
        if self.proc is not None:
            return
        C.CACHE_DIR.mkdir(exist_ok=True)
        self._err = open(C.CACHE_DIR / "obb_worker.log", "w", encoding="utf-8")
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "desk.obb_worker"], cwd=str(C.ROOT),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self._err,
            text=True, encoding="utf-8", bufsize=1)
        threading.Thread(target=self._reader, daemon=True).start()
        threading.Thread(target=self._await_ready, daemon=True).start()

    def _reader(self) -> None:
        assert self.proc and self.proc.stdout
        for line in self.proc.stdout:
            line = line.strip()
            if line.startswith("{"):
                try:
                    self._lines.put(json.loads(line))
                except ValueError:
                    pass
        self._lines.put({"eof": True})

    def _await_ready(self) -> None:
        try:
            msg = self._lines.get(timeout=300)
        except queue.Empty:
            msg = {"ready": False, "error": "OpenBB did not finish loading in 5 minutes"}
        if msg.get("ready"):
            self.version = msg.get("openbb")
            self.has_fred_key = bool(msg.get("fred_key"))
        else:
            self.failed = msg.get("error") or "OpenBB helper stopped"
        self.ready.set()

    def call(self, op: str, timeout: float = 60, **kw) -> dict:
        if self.proc is None:
            self.start()
        if not self.ready.wait(timeout=300):
            raise FeedError("OpenBB is still loading")
        if self.failed:
            raise FeedError(f"OpenBB unavailable: {self.failed}")
        with self._lock:
            assert self.proc and self.proc.stdin
            self._next_id += 1
            rid = self._next_id
            try:
                self.proc.stdin.write(json.dumps({"id": rid, "op": op, **kw}) + "\n")
                self.proc.stdin.flush()
            except (BrokenPipeError, OSError) as exc:
                self.failed = "OpenBB helper stopped"
                raise FeedError(self.failed) from exc
            deadline = time.time() + timeout
            while True:
                try:
                    msg = self._lines.get(timeout=max(0.1, deadline - time.time()))
                except queue.Empty:
                    raise FeedError(f"OpenBB {op} timed out after {timeout:.0f}s") from None
                if msg.get("eof"):
                    self.failed = "OpenBB helper stopped"
                    raise FeedError(self.failed)
                if msg.get("id") == rid:
                    if not msg.get("ok"):
                        raise FeedError(_scrub(str(msg.get("error"))))
                    return msg
                if time.time() > deadline:
                    raise FeedError(f"OpenBB {op} timed out after {timeout:.0f}s")

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.stdin.close()  # type: ignore[union-attr]
                self.proc.terminate()
            except OSError:
                pass


OBB = ObbClient()


# ---------------------------------------------------------------------------
# Quotes
# ---------------------------------------------------------------------------
_YQ_URL = "https://query1.finance.yahoo.com/v7/finance/quote"


def _yahoo_parse(q: dict, symbol: str | None = None) -> Quote | None:
    last = q.get("regularMarketPrice")
    if last is None:
        return None
    return Quote(
        symbol=symbol or q["symbol"], last=float(last),
        change=q.get("regularMarketChange"), pct=q.get("regularMarketChangePercent"),
        ts=q.get("regularMarketTime"), source="Yahoo batch quote (yfinance)",
        name=q.get("shortName") or q.get("longName"), state=q.get("marketState"),
        open=q.get("regularMarketOpen"), high=q.get("regularMarketDayHigh"),
        low=q.get("regularMarketDayLow"), volume=q.get("regularMarketVolume"),
        gmtoff=(q.get("gmtOffSetMilliseconds") or 0) / 1000)


def _yahoo_batch(symbols: list[str]) -> dict[str, Quote]:
    from yfinance.data import YfData  # yfinance's session: cookie and crumb handled

    out: dict[str, Quote] = {}
    data = YfData()
    global _v7_token_refused
    if _v7_token_refused:
        # yfinance keeps a refused session token for the life of the process;
        # drop it so that this attempt asks Yahoo for a fresh one.
        _v7_token_refused = False
        try:
            data._crumb = None
        except Exception:
            pass

    def get(chunk: list[str]) -> list[dict]:
        r = data.get(url=_YQ_URL, params={"symbols": ",".join(chunk)}, timeout=15)
        if r.status_code == 401:
            raise FeedError("Yahoo quote HTTP 401 (session token refused)")
        if r.status_code != 200:
            raise FeedError(f"Yahoo quote HTTP {r.status_code}")
        return r.json().get("quoteResponse", {}).get("result", [])

    for i in range(0, len(symbols), 90):
        for q in get(symbols[i:i + 90]):
            parsed = _yahoo_parse(q)
            if parsed is not None:
                out[parsed.symbol] = parsed
    # Yahoo sometimes drops a symbol from a large batch or answers under an
    # alias (JPY=X comes back as USDJPY=X).  Ask once more, one at a time.
    missing = [s for s in symbols if s not in out]
    if out and 0 < len(missing) <= 6:
        for sym in missing:
            try:
                res = get([sym])
            except Exception:
                continue
            if len(res) == 1:
                parsed = _yahoo_parse(res[0], symbol=sym)
                if parsed is not None:
                    out[sym] = parsed
    return out


_SPARK_URL = "https://query1.finance.yahoo.com/v8/finance/spark"


def _yahoo_spark(symbols: list[str]) -> dict[str, Quote]:
    """Second path: Yahoo's chart feed, which needs no session token.  It has
    the last price, its time and the previous close, but no names."""
    from yfinance.data import YfData

    out: dict[str, Quote] = {}
    data = YfData()
    for i in range(0, len(symbols), 20):
        chunk = symbols[i:i + 20]
        r = data.get(url=_SPARK_URL, params={"symbols": ",".join(chunk), "range": "1d", "interval": "1d"},
                     timeout=15)
        if r.status_code != 200:
            raise FeedError(f"Yahoo chart HTTP {r.status_code}")
        body = r.json()
        if isinstance(body, dict) and "spark" in body:      # older response shape
            body = {x.get("symbol"): (x.get("response") or [{}])[0].get("meta", {}) | {
                "close": ((x.get("response") or [{}])[0].get("indicators", {}).get("quote") or [{}])[0].get("close"),
                "timestamp": (x.get("response") or [{}])[0].get("timestamp")}
                for x in body["spark"].get("result") or []}
        for sym, d in (body or {}).items():
            closes = [c for c in (d.get("close") or []) if c is not None]
            stamps = d.get("timestamp") or []
            if not closes:
                continue
            last = float(closes[-1])
            prev = d.get("chartPreviousClose") or d.get("previousClose")
            chg = last - prev if prev else None
            out[sym] = Quote(sym, last, chg, (chg / prev * 100) if prev and chg is not None else None,
                             float(stamps[-1]) if stamps else None, "Yahoo chart feed (yfinance)")
    return out


_v7_retry_at = 0.0
_v7_pause = 90.0
_v7_token_refused = False


def yahoo_quotes(symbols: list[str]) -> dict[str, Quote]:
    """Last, net change, % change and last-trade time for many symbols at once."""
    global _v7_retry_at, _v7_pause, _v7_token_refused
    symbols = list(dict.fromkeys(symbols))
    errors: list[str] = []
    if time.time() >= _v7_retry_at:
        try:
            out = _yahoo_batch(symbols)
            if out:
                _v7_pause = 90.0
                return out
            errors.append("Yahoo returned no quotes")
        except FeedError as exc:
            errors.append(str(exc))
        except Exception as exc:  # network, JSON, yfinance internals changing
            errors.append(_scrub(f"{type(exc).__name__}: {exc}"))
        # Give Yahoo a pause before asking that way again; longer each time.
        _v7_token_refused = True
        _v7_retry_at = time.time() + _v7_pause
        _v7_pause = min(_v7_pause * 2, 900.0)
    else:
        errors.append("Yahoo quote paused after an error")
    try:
        out = _yahoo_spark(symbols)
        if out:
            return out
        errors.append("Yahoo chart feed returned nothing")
    except FeedError as exc:
        errors.append(str(exc))
    except Exception as exc:
        errors.append(_scrub(f"{type(exc).__name__}: {exc}"))
    # Last resort: OpenBB's quote (no trade time in its output).
    try:
        rows = OBB.call("quote", symbols=symbols, timeout=60)["rows"]
    except FeedError as exc:
        raise FeedError("; ".join(errors + [f"OpenBB: {exc}"])) from None
    now = time.time()
    out = {}
    for sym, r in rows.items():
        last, prev = r.get("last"), r.get("prev")
        if last is None:
            continue
        chg = last - prev if prev else None
        out[sym] = Quote(sym, last, chg, (chg / prev * 100) if prev and chg is not None else None,
                         now, "OpenBB yfinance quote", name=r.get("name"), ts_is_fetch_time=True)
    if not out:
        raise FeedError("; ".join(errors + ["OpenBB returned nothing"]))
    return out


def is_stale(q: Quote, days: float = C.STALE_DAYS) -> bool:
    return q.ts is None or (time.time() - q.ts) > days * 86400


# ---------------------------------------------------------------------------
# US 10-year yield
# ---------------------------------------------------------------------------
_fred_cache: dict = {"at": 0.0, "quote": None, "error": None}


def _fred_rows(series: str) -> tuple[list, str]:
    """[[date, value], ...] oldest first, plus the path that produced it."""
    key = os.environ.get("FRED_API_KEY")
    if not key:
        raise FeedError("no FRED_API_KEY in .env")
    first = None
    if OBB.ready.is_set() and not OBB.failed:
        try:
            msg = OBB.call("fred", series=series, limit=10, timeout=30)
            if msg["rows"]:
                return msg["rows"], "FRED DGS10 (OpenBB)"
            first = "OpenBB returned no rows"
        except FeedError as exc:
            first = str(exc)
    import requests

    try:
        r = requests.get("https://api.stlouisfed.org/fred/series/observations",
                         params={"series_id": series, "api_key": key, "file_type": "json",
                                 "sort_order": "desc", "limit": 10}, timeout=10)
        if r.status_code != 200:
            raise FeedError(f"FRED HTTP {r.status_code}: {_scrub(r.text)[:120]}")
        rows = [[o["date"], float(o["value"])] for o in r.json().get("observations", [])
                if o.get("value") not in (None, ".", "")]
        rows.sort()
        if not rows:
            raise FeedError("FRED returned no observations")
        return rows, "FRED DGS10 (REST)"
    except FeedError as exc:
        raise FeedError(f"{exc}" + (f" (OpenBB: {first})" if first else "")) from None
    except Exception as exc:
        raise FeedError(_scrub(f"{type(exc).__name__}: {exc}")) from None


def us10y(yahoo: dict[str, Quote] | None = None) -> Quote:
    """US 10Y yield: FRED DGS10 with your key (daily), otherwise Yahoo ^TNX."""
    note = None
    recently = time.time() - _fred_cache["at"]
    if os.environ.get("FRED_API_KEY") and _fred_cache["error"] and recently < 600:
        note = _fred_cache["error"]          # FRED refused a moment ago: wait before asking again
    elif os.environ.get("FRED_API_KEY"):
        cached = _fred_cache["quote"]
        if cached is not None and recently < 1800:
            return cached                     # DGS10 is a daily series; twice an hour is plenty
        try:
            rows, src = _fred_rows(C.FRED_SERIES_10Y)
            (d1, v1) = rows[-1]
            prev = rows[-2][1] if len(rows) > 1 else None
            chg = v1 - prev if prev is not None else None
            ts = calendar.timegm(dt.date.fromisoformat(d1).timetuple())
            q = Quote(C.FRED_SERIES_10Y, v1, chg, (chg / prev * 100) if prev else None, ts, src,
                      name="US 10Y Treasury Yield", daily=True)
            _fred_cache.update(at=time.time(), quote=q, error=None)
            return q
        except FeedError as exc:
            note = str(exc)
            _fred_cache.update(at=time.time(), quote=None, error=note)
    q = (yahoo or {}).get(C.YAHOO_10Y)
    if q is None:
        q = yahoo_quotes([C.YAHOO_10Y]).get(C.YAHOO_10Y)
    if q is None:
        raise FeedError("no 10Y quote" + (f" (FRED: {note})" if note else ""))
    src = "Yahoo ^TNX" + (" (FRED failed)" if note else " (no FRED key)")
    return Quote(q.symbol, q.last, q.change, q.pct, q.ts, src, name=q.name, state=q.state)


def fred_error() -> str | None:
    return _fred_cache.get("error")


# ---------------------------------------------------------------------------
# Crypto (ccxt, public endpoints only)
# ---------------------------------------------------------------------------
_ex = None                       # the ccxt exchange in use
_ex_id: str | None = None
_ex_skipped: list[str] = []      # why earlier choices were passed over
_ex_retry_at = 0.0
_ex_last_error = ""
_ex_failures = 0
_ex_lock = threading.RLock()
# Only spot markets are needed; this keeps each exchange to a single host.
_EX_OPTIONS = {"binance": {"options": {"defaultType": "spot", "fetchMarkets": ["spot"]}}}


def _short(exc: Exception) -> str:
    """NetworkError, or ExchangeNotAvailable 451: enough to see why an exchange was skipped."""
    code = re.search(r"\b([45]\d\d)\b", str(exc))
    return type(exc).__name__ + (f" {code.group(1)}" if code else "")


def _resolve(ex, pair: str) -> str | None:
    """BTC/USD as this exchange lists it: the USD market, else USDT, else USDC."""
    base = pair.split("/")[0]
    for quote in dict.fromkeys((pair.split("/")[1], "USD", "USDT", "USDC")):
        market = ex.markets.get(f"{base}/{quote}")
        if market and market.get("spot", True) and market.get("active") is not False:
            return f"{base}/{quote}"
    return None


def _exchange():
    """The first exchange in config.CRYPTO_EXCHANGES that answers from this network."""
    global _ex, _ex_id, _ex_skipped, _ex_retry_at, _ex_last_error, _ex_failures
    with _ex_lock:
        if _ex is not None:
            return _ex
        if time.time() < _ex_retry_at:
            raise FeedError(_ex_last_error)
        import ccxt

        skipped: list[str] = []
        for ex_id in C.CRYPTO_EXCHANGES:
            if not hasattr(ccxt, ex_id):
                skipped.append(f"{ex_id}: not a ccxt exchange")
                continue
            try:
                # No apiKey / secret is ever set: read-only market data.
                ex = getattr(ccxt, ex_id)({"enableRateLimit": True, "timeout": 10000,
                                           "requests_trust_env": True, **_EX_OPTIONS.get(ex_id, {})})
                ex.load_markets()
                if _resolve(ex, C.BTC_PAIR) is None:
                    skipped.append(f"{ex_id}: no BTC market")
                    continue
            except Exception as exc:
                skipped.append(f"{ex_id}: {_short(exc)}")
                continue
            _ex, _ex_id, _ex_skipped, _ex_failures = ex, ex_id, skipped, 0
            return ex
        _ex_skipped = skipped
        _ex_last_error = "no crypto exchange reachable (" + "; ".join(skipped) + ")"
        _ex_retry_at = time.time() + 60          # do not hammer them; try the list again in a minute
        raise FeedError(_ex_last_error)


def crypto_exchange() -> tuple[str | None, list[str]]:
    """(exchange in use, reasons earlier choices were skipped)."""
    return _ex_id, list(_ex_skipped)


def _crypto_call(what: str, fn):
    """Run one request on the chosen exchange; after three failures in a row, choose again."""
    global _ex, _ex_id, _ex_failures
    with _ex_lock:
        ex = _exchange()
        try:
            out = fn(ex)
            _ex_failures = 0
            return out
        except FeedError:
            raise
        except Exception as exc:
            src = f"ccxt {_ex_id}"
            _ex_failures += 1
            if _ex_failures >= 3:
                _ex, _ex_id = None, None
            raise FeedError(_scrub(f"{src} {what}: {type(exc).__name__}: {exc}")) from None


def crypto_tickers(pairs: list[str]) -> dict[str, Quote]:
    """Keyed by the pair as configured (BTC/USD); Quote.symbol is the market actually read."""
    def fetch(ex):
        actual = {p: _resolve(ex, p) for p in pairs}
        symbols = [m for m in actual.values() if m]
        if ex.has.get("fetchTickers"):
            raw = ex.fetch_tickers(symbols)
        else:
            raw = {m: ex.fetch_ticker(m) for m in symbols}
        return actual, raw, f"ccxt {_ex_id}"

    actual, raw, src = _crypto_call("tickers", fetch)
    now = time.time()
    out = {}
    for pair, market in actual.items():
        t = raw.get(market) if market else None
        if not t:
            continue
        last = t.get("last") or t.get("close")
        if last is None:
            continue
        ts = t.get("timestamp")
        out[pair] = Quote(market, float(last), t.get("change"), t.get("percentage"),
                          ts / 1000 if ts else now, src, ts_is_fetch_time=not ts)
    if not out:
        raise FeedError(f"{src}: no tickers returned")
    return out


def crypto_ohlcv(pair: str, timeframe: str, limit: int = 400) -> list[list[float]]:
    """[[ms, open, high, low, close, volume], ...] oldest first; the last row is still forming."""
    def fetch(ex):
        market = _resolve(ex, pair)
        if market is None:
            raise FeedError(f"ccxt {_ex_id}: no market for {pair}")
        rows = ex.fetch_ohlcv(market, timeframe, limit=limit)
        if len(rows) >= limit - 2:
            return rows[-limit:]
        # The exchange caps one request (OKX: 300 candles).  Read forward from the start in pages.
        step = ex.parse_timeframe(timeframe) * 1000
        merged = {r[0]: r for r in rows}
        since = ex.milliseconds() - limit * step
        for _ in range(12):
            chunk = ex.fetch_ohlcv(market, timeframe, since=since, limit=min(limit, 300))
            if not chunk:
                break
            for r in chunk:
                merged[r[0]] = r
            nxt = chunk[-1][0] + step
            if nxt <= since or nxt >= ex.milliseconds():
                break
            since = nxt
        return sorted(merged.values())[-limit:]

    rows = _crypto_call(f"{timeframe} candles", fetch)
    if not rows:
        raise FeedError(f"no {timeframe} candles for {pair}")
    return rows


# ---------------------------------------------------------------------------
# Daily history (for the GP chart)
# ---------------------------------------------------------------------------
def _with_latest_session(symbol: str, rows: list[list]) -> list[list]:
    """Yahoo's daily candles can lag the latest session (its close arrives
    empty).  The live quote has that session's open/high/low/last, so add it."""
    try:
        q = _yahoo_batch([symbol]).get(symbol)
    except Exception:
        return rows
    if q is None or q.ts is None or q.last is None:
        return rows
    day = dt.datetime.fromtimestamp(q.ts + q.gmtoff, UTC).date().isoformat()
    row = [day, q.open or q.last, max(q.high or q.last, q.last), min(q.low or q.last, q.last),
           q.last, q.volume or 0.0]
    if not rows or rows[-1][0] < day:
        rows.append(row)
    elif rows[-1][0] == day:
        rows[-1] = row
    return rows


def daily_history(symbol: str, start: dt.date) -> tuple[list[list], str]:
    """[[YYYY-MM-DD, open, high, low, close, volume], ...] from `start`, oldest first."""
    first = None
    try:
        msg = OBB.call("history", symbol=symbol, start=start.isoformat(), timeout=60)
        if msg["rows"]:
            return _with_latest_session(symbol, msg["rows"]), msg["source"]
        first = "OpenBB returned no rows"
    except FeedError as exc:
        first = str(exc)
    try:
        import yfinance as yf

        df = yf.Ticker(symbol).history(start=start.isoformat(), interval="1d", auto_adjust=False)
        rows = []
        for idx, r in df.iterrows():
            c = r.get("Close")
            if c is None or c != c:
                continue
            rows.append([str(idx)[:10], float(r["Open"]), float(r["High"]), float(r["Low"]), float(c),
                         float(r.get("Volume") or 0)])
        if rows:
            return _with_latest_session(symbol, rows), "yfinance history (OpenBB failed)"
        raise FeedError("no rows")
    except FeedError:
        raise FeedError(f"no daily history for {symbol} ({first})") from None
    except Exception as exc:
        raise FeedError(_scrub(f"{symbol}: {type(exc).__name__}: {exc} ({first})")) from None


# ---------------------------------------------------------------------------
# News
# ---------------------------------------------------------------------------
@dataclass
class Story:
    id: str
    ts: float                   # epoch seconds
    source: str
    title: str
    link: str
    category: str
    tickers: list[str] = field(default_factory=list)
    weight: int = 1
    ts_first_seen: bool = False  # the feed has no timestamps: this is when we first saw it


_SEEN_FILE = C.CACHE_DIR / "news_seen.json"
_seen: dict[str, float | None] | None = None
_seen_lock = threading.Lock()


def _load_seen() -> dict:
    global _seen
    if _seen is None:
        try:
            _seen = json.loads(_SEEN_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _seen = {}
    return _seen


def _save_seen() -> None:
    try:
        C.CACHE_DIR.mkdir(exist_ok=True)
        cutoff = time.time() - 14 * 86400
        keep = {k: v for k, v in (_seen or {}).items() if v is None or v > cutoff}
        if len(keep) > 4000:
            keep = dict(list(keep.items())[-4000:])
        _SEEN_FILE.write_text(json.dumps(keep), encoding="utf-8")
    except OSError:
        pass


def _clean(text: str) -> str:
    text = html.unescape(re.sub(r"<[^>]+>", "", text or ""))
    return " ".join(text.split())


def fetch_feed(name: str, url: str) -> tuple[list[dict], str | None]:
    """Return (entries, error).  entries: {id, ts|None, title, link}."""
    import feedparser
    import requests

    try:
        r = requests.get(url, timeout=10, headers={
            "User-Agent": C.NEWS_USER_AGENT,
            "Accept": "application/rss+xml, application/atom+xml, application/xml;q=0.9, */*;q=0.5"})
        if r.status_code != 200:
            return [], f"HTTP {r.status_code}"
        parsed = feedparser.parse(r.content)
    except Exception as exc:
        return [], _scrub(f"{type(exc).__name__}: {exc}")
    out = []
    for e in parsed.entries:
        title = _clean(e.get("title", ""))
        if not title:
            continue
        stamp = e.get("published_parsed") or e.get("updated_parsed")
        ts = float(calendar.timegm(stamp)) if stamp else None
        link = e.get("link", "")
        out.append({"id": e.get("id") or link or title, "ts": ts, "title": title, "link": link})
    if not out:
        return [], "no entries"
    return out, None


def news(known_tickers: set[str] | None = None) -> tuple[list[Story], dict[str, str]]:
    """All feeds merged, newest first, tagged.  Also returns {feed url: error}."""
    errors: dict[str, str] = {}
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda f: fetch_feed(f[0], f[1]), C.NEWS_FEEDS))
    now = time.time()
    oldest = now - C.NEWS_MAX_AGE_HOURS * 3600
    stories: dict[str, Story] = {}
    with _seen_lock:
        seen = _load_seen()
        for (name, url, cat, weight), (entries, err) in zip(C.NEWS_FEEDS, results):
            if err:
                errors[url] = err
                continue
            undated = all(e["ts"] is None for e in entries)
            feed_known = any(e["id"] in seen for e in entries)
            for pos, e in enumerate(entries):
                ts, first_seen = e["ts"], False
                if ts is None:
                    if e["id"] in seen:
                        ts = seen[e["id"]]
                    elif undated and not feed_known and pos >= 3:
                        seen[e["id"]] = None      # backlog of a feed without dates: not shown
                        continue
                    else:
                        ts = now - pos            # keep the feed's own order
                        seen[e["id"]] = ts
                    if ts is None:
                        continue
                    first_seen = True
                if ts > now + 3600 or ts < oldest:
                    continue
                key = re.sub(r"[^a-z0-9]+", " ", e["title"].lower()).strip()
                tickers, category = tagger.tag(e["title"], cat, known_tickers)
                if not tickers and cat == "crypto":
                    tickers = ["BTCUSD"]
                story = Story(e["id"], ts, name, e["title"], e["link"], category, tickers, weight, first_seen)
                old = stories.get(key)
                if old is None or story.weight > old.weight:
                    stories[key] = story
        _save_seen()
    ordered = sorted(stories.values(), key=lambda s: s.ts, reverse=True)
    if not ordered and errors:
        raise FeedError("all news feeds failed: " + "; ".join(sorted(set(errors.values())))[:200])
    return ordered, errors


def top_stories(stories: list[Story], n: int = 10) -> list[Story]:
    """The newest market-moving stories: tagged with at least one ticker on the
    screen, front-page feeds first, at most 3 per source."""
    picked: list[Story] = []
    per_source: dict[str, int] = {}
    for min_weight in (2, 1):
        for s in stories:
            if len(picked) >= n:
                break
            if s in picked or s.weight < min_weight or not s.tickers:
                continue
            if per_source.get(s.source, 0) >= 3:
                continue
            per_source[s.source] = per_source.get(s.source, 0) + 1
            picked.append(s)
    picked.sort(key=lambda s: s.ts, reverse=True)
    return picked[:n]
