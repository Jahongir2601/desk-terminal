# Desk terminal

A Bloomberg-style market screen that runs on your own machine, in a terminal or
in your browser. Every number on it comes from a live call; nothing is sample
data. It only reads prices and news: it cannot place an order and never asks for
a broker or exchange key.

## Setup (once)

You need Python 3.12 and git.

macOS / Linux:

```bash
./setup.sh
```

Windows (Command Prompt or PowerShell, inside the project folder; the two `.bat`
files were written from the tested Linux scripts and have not been run on Windows yet):

```bat
setup.bat
```

Setup creates `.venv`, installs the packages in `requirements.txt` at the exact
versions pinned in `constraints.txt` (the set that was tested together), clones the
Kronos model code into `vendor/Kronos`, and runs `feedcheck.py`, which calls
every feed once and prints a table (panel, source, symbol, last value, time).
The first run is slow: OpenBB builds itself (about a minute) and PyTorch is a
large download.

## Run

```bash
./run.sh
```

On Windows: `run.bat`.

Then open http://localhost:8000. To run it directly in a terminal instead:
`.venv/bin/python app.py` (on Windows `.venv\Scripts\python.exe app.py`, in
Windows Terminal); a window of about 200 x 48 characters fits the layout.

## Using it

- **Command line** (top): type a ticker, then `GP`, then Enter. `NVDA GP` opens
  two years of daily candles with the 50 and 200 day averages. Screen tickers
  work too (`SPX GP`, `BTCUSD GP`, `GC1 GP`); anything else is passed to Yahoo
  as typed. In the chart: `1` 3 months, `2` 6 months, `3` 1 year, `4` 2 years.
  To go back to the main screen press `Esc` or click `BACK` at the top left.
- **Clickable tabs**: World Map / Equity Move / Currency Move / Commodity Move;
  1D / 5D / 1M / 6M / YTD / 1Y on the BTC chart; All News / Equities / Macro /
  Commodities / Crypto, and `More ▸` for the next page of news.
- The top menu bar (QuickTake, Markets, ...) is there to match the reference
  screen; those items do nothing.

## Your FRED key (optional)

Put it in `.env` (copy `.env.example`): `FRED_API_KEY=...`. The US 10Y row then
reads FRED series DGS10 through OpenBB. Without a key, or if FRED refuses it,
the row reads Yahoo's `^TNX` and the panel title says so. The key is never
printed or logged.

## Where each number comes from

| Panel | Source | Refresh |
|---|---|---|
| World indices, your stocks, gold, oil, silver, dollar, EUR, JPY, world map | Yahoo Finance batch quote through yfinance; if Yahoo refuses the session token, its chart feed; last resort OpenBB's quote | 30 s |
| US 10Y | FRED `DGS10` via OpenBB with your key, else Yahoo `^TNX` | 30 s (FRED: twice an hour, it is a daily series) |
| BTC, ETH, SOL, XRP | ccxt, public endpoints of the first exchange that answers from your network (Kraken, Bitstamp, Binance, OKX, Bybit, in that order), no key | 5 s |
| BTC chart | ccxt candles (5m for 1D, 30m, 4h, 1d for the longer ranges) | 30 s |
| Kronos forecast | Kronos-small on the last 400 closed five-minute candles, 44 candles ahead, 100 separate paths | each new five-minute candle |
| `GP` candles | OpenBB `obb.yfinance.*.price.historical` (fallback: yfinance) | on demand |
| News | Public RSS: MarketWatch, WSJ Markets / Business / World / Tech, BBC Business / Technology, Nikkei Asia, Cointelegraph | 2 min |

Times are GMT. A date instead of a clock time (`22 Dec`) means the last trade
was not today. Free quotes can be delayed by the exchange (typically 15
minutes) and Yahoo occasionally serves a stale session for an index; the Time
column shows which session a number belongs to.

### Crypto exchange

Some exchanges are blocked in some countries or by some networks, so the
screen tries Kraken, Bitstamp, Binance, OKX and Bybit in that order and uses
the first whose public API answers. The BTC panel title shows the one in use,
for example `okx BTC/USDT`, and `feedcheck.py` prints why earlier ones were
skipped. To choose yourself, put its ccxt name in `.env`:
`DESK_CRYPTO_EXCHANGE=okx` (a comma-separated list also works).

Kraken and Bitstamp quote in USD. Binance, OKX and Bybit have no USD markets,
so their USDT markets are used. The change columns are what each exchange
reports: since midnight UTC on Kraken and Bitstamp, over the last 24 hours on
the others.

Nikkei Asia's feed carries no timestamps, so its stories show the time this
screen first saw them, marked `~`.

## News tags

`desk/tagger.py` tags each headline with the tickers on your screen that it can
move, using plain keyword rules you can read and edit. Market Impact shows the
live % change of the first tag. `tagger.explain("headline")` returns the words
that produced each tag.

## The Kronos forecast

The worker (`desk/kronos_worker.py`) runs as its own process. On start it
compares its cached sampling loop with Kronos's own `decode_s1`/`decode_s2` on
the same tokens; if the logits differ it falls back to Kronos's unmodified
`predict_batch`. On a 4-core CPU the cached loop takes about 25 seconds per
forecast and the original about 11 minutes. `python -m desk.kronos_worker
--once --slow` runs the original path once. It is a model's sample of possible
paths, not a prediction to trade on.

## Changing things

Everything you are likely to change is in `desk/config.py`: your stocks, the
index list, the country-to-index map, refresh intervals, news feeds, the order
of crypto exchanges, and colours.

## Files

```
app.py              entry point
feedcheck.py        calls every feed once and prints the table
desk/config.py      symbols, intervals, feeds, colours
desk/feeds.py       every live data call
desk/obb_worker.py  OpenBB in a helper process
desk/ui.py          the screen
desk/chart.py       BTC chart with the forecast fan
desk/worldmap.py    country shapes -> terminal cells
desk/tagger.py      headline -> tickers
desk/kronos_worker.py, desk/kronos_fast.py   the forecast
data/countries_110m.geojson   Natural Earth country shapes (public domain)
```
