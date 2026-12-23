"""Everything you are likely to change lives in this file: symbols, refresh
intervals, colours and news feeds.  Nothing here is market data; every number
on the screen comes from a live call made in feeds.py."""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
CACHE_DIR = ROOT / "cache"

# --------------------------------------------------------------------------
# Refresh intervals (seconds)
# --------------------------------------------------------------------------
CRYPTO_SECS = 5
QUOTES_SECS = 30
NEWS_SECS = 120

# --------------------------------------------------------------------------
# Panels.  (ticker shown on screen, name shown on screen, Yahoo symbol, country)
# --------------------------------------------------------------------------
INDICES = [
    ("SPX", "S&P 500", "^GSPC", "US"),
    ("CCMP", "Nasdaq Composite", "^IXIC", "US"),
    ("NDX", "Nasdaq 100", "^NDX", "US"),
    ("INDU", "Dow Jones Industrial Avg", "^DJI", "US"),
    ("RTY", "Russell 2000", "^RUT", "US"),
    ("VIX", "CBOE Volatility Index", "^VIX", "US"),
    ("DAX", "DAX", "^GDAXI", "DE"),
    ("UKX", "FTSE 100", "^FTSE", "GB"),
    ("N225", "Nikkei 225", "^N225", "JP"),
    ("HSI", "Hang Seng", "^HSI", "HK"),
    ("KOSPI", "KOSPI Composite", "^KS11", "KR"),
]

# Your stocks.  Add or remove tickers freely; a ticker without a name here
# gets the name Yahoo returns.
STOCKS = [
    ("NVDA", "NVIDIA Corp"),
    ("TSLA", "Tesla Inc"),
    ("PLTR", "Palantir Tech Inc"),
    ("AMD", "Adv Micro Devices"),
    ("AAPL", "Apple Inc"),
    ("MSFT", "Microsoft Corp"),
    ("META", "Meta Platforms"),
    ("GOOGL", "Alphabet Inc"),
    ("AMZN", "Amazon.com Inc"),
    ("AVGO", "Broadcom Inc"),
    ("MSTR", "Strategy Inc"),
    ("COIN", "Coinbase Global"),
]

# (ticker shown, name shown, kind, symbol, country/flag code)
#   kind "crypto" -> ccxt pair on the first reachable of CRYPTO_EXCHANGES, every CRYPTO_SECS
#   kind "yahoo"  -> Yahoo symbol, refreshed every QUOTES_SECS
#   kind "us10y"  -> FRED series DGS10 when FRED_API_KEY is set, else Yahoo ^TNX
MACRO = [
    ("BTCUSD", "Bitcoin (USD)", "crypto", "BTC/USD", "BTC"),
    ("ETHUSD", "Ethereum (USD)", "crypto", "ETH/USD", "ETH"),
    ("SOLUSD", "Solana (USD)", "crypto", "SOL/USD", "SOL"),
    ("XRPUSD", "XRP (USD)", "crypto", "XRP/USD", "XRP"),
    ("GC1", "Gold Fut (USD/oz)", "yahoo", "GC=F", "XAU"),
    ("CL1", "WTI Crude (USD/bbl)", "yahoo", "CL=F", "OIL"),
    ("USGG10YR", "US 10Y Treasury Yield", "us10y", "^TNX", "US"),
    ("DXY", "US Dollar Index", "yahoo", "DX-Y.NYB", "US"),
    ("EURUSD", "EUR / USD", "yahoo", "EURUSD=X", "EU"),
    ("USDJPY", "USD / JPY", "yahoo", "JPY=X", "JP"),
    ("SI1", "Silver Fut (USD/oz)", "yahoo", "SI=F", "XAG"),
]

FRED_SERIES_10Y = "DGS10"
YAHOO_10Y = "^TNX"

# Crypto: public market data through ccxt, no API key used or needed.
# The exchanges are tried in this order and the first one whose public API
# answers from your network is used (some are blocked in some countries).
# To choose yourself, put e.g.  DESK_CRYPTO_EXCHANGE=okx  (or a comma-separated
# list) in .env.  Pairs are written BASE/USD; on an exchange without USD
# markets the USDT (then USDC) market is used and shown as such.
CRYPTO_EXCHANGES = [e.strip().lower() for e in os.environ.get(
    "DESK_CRYPTO_EXCHANGE", "kraken,bitstamp,binance,okx,bybit").split(",") if e.strip()]
BTC_PAIR = "BTC/USD"

# --------------------------------------------------------------------------
# World map: country (Natural Earth ADM0_A3 code) -> benchmark index on Yahoo.
# A country whose index returns no fresh quote is drawn in neutral grey.
# (Argentina's ^MERV is left out: Yahoo stopped updating it in October 2026.)
# --------------------------------------------------------------------------
MAP_INDICES = {
    "USA": ("^GSPC", "S&P 500"),
    "CAN": ("^GSPTSE", "S&P/TSX"),
    "MEX": ("^MXX", "IPC"),
    "BRA": ("^BVSP", "Bovespa"),
    "GBR": ("^FTSE", "FTSE 100"),
    "DEU": ("^GDAXI", "DAX"),
    "FRA": ("^FCHI", "CAC 40"),
    "ITA": ("FTSEMIB.MI", "FTSE MIB"),
    "ESP": ("^IBEX", "IBEX 35"),
    "NLD": ("^AEX", "AEX"),
    "BEL": ("^BFX", "BEL 20"),
    "CHE": ("^SSMI", "SMI"),
    "SWE": ("^OMX", "OMXS30"),
    "NOR": ("OSEBX.OL", "OSEBX"),
    "DNK": ("^OMXC25", "OMXC25"),
    "FIN": ("^OMXH25", "OMXH25"),
    "AUT": ("^ATX", "ATX"),
    "PRT": ("PSI20.LS", "PSI"),
    "IRL": ("^ISEQ", "ISEQ"),
    "POL": ("WIG20.WA", "WIG20"),
    "GRC": ("GD.AT", "Athex Composite"),
    "HUN": ("^BUX.BD", "BUX"),
    "CZE": ("FPXAA.PR", "PX"),
    "EST": ("^OMXTGI", "OMX Tallinn"),
    "LVA": ("^OMXRGI", "OMX Riga"),
    "LTU": ("^OMXVGI", "OMX Vilnius"),
    "TUR": ("XU100.IS", "BIST 100"),
    "ISR": ("^TA125.TA", "TA-125"),
    "SAU": ("^TASI.SR", "Tadawul"),
    "KWT": ("^BKP.KW", "Kuwait Premier"),
    "EGY": ("^CASE30", "EGX 30"),
    "ZAF": ("^J203.JO", "JSE All Share"),
    "IND": ("^BSESN", "Sensex"),
    "CHN": ("000001.SS", "Shanghai Comp"),
    "JPN": ("^N225", "Nikkei 225"),
    "KOR": ("^KS11", "KOSPI"),
    "TWN": ("^TWII", "TAIEX"),
    "MYS": ("^KLSE", "KLCI"),
    "IDN": ("^JKSE", "IDX Composite"),
    "THA": ("^SET.BK", "SET"),
    "PHL": ("PSEI.PS", "PSEi"),
    "VNM": ("^VNINDEX.VN", "VN-Index"),
    "AUS": ("^AXJO", "ASX 200"),
    "NZL": ("^NZ50", "NZX 50"),
}
# A quote older than this many days is treated as "no data" (dead symbol).
STALE_DAYS = 6

# --------------------------------------------------------------------------
# Command line: tickers typed on screen -> Yahoo symbols for the GP chart.
# Anything not listed is passed to Yahoo unchanged (e.g. "IBM GP").
# --------------------------------------------------------------------------
ALIASES = {t: y for t, _n, y, _c in INDICES}
ALIASES.update({
    "BTCUSD": "BTC-USD", "ETHUSD": "ETH-USD", "SOLUSD": "SOL-USD", "XRPUSD": "XRP-USD",
    "BTC": "BTC-USD", "ETH": "ETH-USD", "SOL": "SOL-USD", "XRP": "XRP-USD",
    "GC1": "GC=F", "CL1": "CL=F", "SI1": "SI=F", "USGG10YR": "^TNX", "USGG": "^TNX",
    "DXY": "DX-Y.NYB", "EURUSD": "EURUSD=X", "USDJPY": "JPY=X",
})

# --------------------------------------------------------------------------
# News: public RSS feeds, read with a plainly labelled reader.
# (name shown as Source, url, default category, top-stories weight)
# --------------------------------------------------------------------------
NEWS_FEEDS = [
    ("MarketWatch", "https://feeds.content.dowjones.io/public/rss/mw_topstories", "equities", 3),
    ("MarketWatch", "https://feeds.content.dowjones.io/public/rss/mw_bulletins", "equities", 2),
    ("WSJ Markets", "https://feeds.content.dowjones.io/public/rss/RSSMarketsMain", "equities", 3),
    ("WSJ Business", "https://feeds.content.dowjones.io/public/rss/WSJcomUSBusiness", "equities", 1),
    ("WSJ World", "https://feeds.content.dowjones.io/public/rss/RSSWorldNews", "macro", 1),
    ("WSJ Tech", "https://feeds.content.dowjones.io/public/rss/RSSWSJD", "equities", 1),
    ("BBC Business", "https://feeds.bbci.co.uk/news/business/rss.xml", "macro", 2),
    ("BBC Technology", "https://feeds.bbci.co.uk/news/technology/rss.xml", "equities", 1),
    ("Nikkei Asia", "https://asia.nikkei.com/rss/feed/nar", "macro", 1),
    ("Cointelegraph", "https://cointelegraph.com/rss", "crypto", 1),
    ("Cointelegraph", "https://cointelegraph.com/rss/category/markets", "crypto", 2),
]
NEWS_USER_AGENT = "desk-terminal/1.0 (personal RSS reader; python-requests)"
NEWS_MAX_AGE_HOURS = 72

# --------------------------------------------------------------------------
# Kronos forecast (github.com/shiyu-coder/Kronos)
# --------------------------------------------------------------------------
KRONOS_DIR = ROOT / "vendor" / "Kronos"
KRONOS_MODEL = "NeoQuasar/Kronos-small"
KRONOS_TOKENIZER = "NeoQuasar/Kronos-Tokenizer-base"
KRONOS_TIMEFRAME = "5m"
KRONOS_LOOKBACK = 400      # closed five-minute candles fed to the model
KRONOS_HORIZON = 44        # candles forecast ahead
KRONOS_PATHS = 100         # separate sampled paths
KRONOS_FILE = CACHE_DIR / "kronos_btc.json"

# --------------------------------------------------------------------------
# Colours (from the reference photo)
# --------------------------------------------------------------------------
BLACK = "#000000"
AMBER = "#e2b07a"
GREEN = "#8fd68c"
RED = "#dd5a55"
MENU_BAR = "#6e1a1e"
WHITE = "#f2f2f2"
GREY = "#8a8a8a"
DIM = "#5a5a5a"
RULE = "#2b2b2b"
BLUE = "#2f6fed"
TAB_ACTIVE_BG = "#d9a441"
UP_BG = "#14401a"
DOWN_BG = "#5a1512"
PANEL_HEAD_BG = "#0b0b0b"
