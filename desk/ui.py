"""The screen: a Textual app laid out like the reference photo.

Every number shown is read from the feeds module; nothing is hard-coded.
"""

from __future__ import annotations

import datetime as dt
import json
import subprocess
import sys
import threading
import time

from rich.cells import cell_len, set_cell_size
from rich.text import Text
from textual import events, on
from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical
from textual.message import Message
from textual.screen import ModalScreen
from textual.widget import Widget
from textual.widgets import Input, Static
from textual_plotext import PlotextPlot

from . import config as C
from . import feeds, tagger
from .chart import VIEWS, BtcChart, nice_ticks
from .feeds import FeedError, Quote, Story
from .worldmap import WorldMap, cells as map_cells

UTC = dt.timezone.utc


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------
def rgb(hex_colour: str) -> tuple[int, int, int]:
    h = hex_colour.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def hexc(c: tuple[int, int, int]) -> str:
    return "#%02x%02x%02x" % c


def fit(text: str, width: int, align: str = "left") -> str:
    """Pad or cut `text` to exactly `width` terminal cells."""
    if width <= 0:
        return ""
    n = cell_len(text)
    if n > width:
        return set_cell_size(text, width - 1) + "…" if width > 1 else set_cell_size(text, width)
    pad = width - n
    if align == "right":
        return " " * pad + text
    if align == "center":
        return " " * (pad // 2) + text + " " * (pad - pad // 2)
    return text + " " * pad


def fmt_num(v: float | None, dec: int) -> str:
    return "--" if v is None else f"{v:,.{dec}f}"


def fmt_chg(v: float | None, dec: int) -> str:
    return "--" if v is None else f"{v:+,.{dec}f}"


def fmt_pct(v: float | None) -> str:
    return "--" if v is None else f"{v:+.2f}%"


def fmt_time(ts: float | None, daily: bool = False, approx: bool = False) -> str:
    """HH:MM (GMT) for today, otherwise the date, e.g. 27 Nov."""
    if ts is None:
        return "--"
    d = dt.datetime.fromtimestamp(ts, UTC)
    if daily or d.date() != dt.datetime.now(UTC).date():
        return f"{d.day} {d:%b}"
    return ("~" if approx else "") + f"{d:%H:%M}"


def sign_style(v: float | None) -> str:
    if v is None or v == 0:
        return C.GREY
    return C.GREEN if v > 0 else C.RED


def pct_colour(p: float | None) -> tuple[int, int, int]:
    """-2% red ... 0 grey ... +2% green, as in the reference legend."""
    if p is None:
        return (56, 56, 58)
    stops = [(-2.0, (200, 40, 40)), (-1.0, (224, 104, 96)), (0.0, (128, 120, 112)),
             (1.0, (118, 188, 122)), (2.0, (44, 160, 66))]
    p = max(-2.0, min(2.0, p))
    for (x0, c0), (x1, c1) in zip(stops, stops[1:]):
        if x0 <= p <= x1:
            t = (p - x0) / (x1 - x0)
            return tuple(int(round(c0[i] + (c1[i] - c0[i]) * t)) for i in range(3))  # type: ignore[return-value]
    return stops[-1][1]


SEA = (9, 20, 36)

# Three-cell flags and asset icons, drawn with block and box characters so they
# look the same in every terminal font (flag emoji do not).
def _halves(*pairs: tuple[str, str]) -> Text:
    """One cell per pair: (top colour, bottom colour)."""
    t = Text()
    for top, bottom in pairs:
        t.append("▀", style=f"{top} on {bottom}")
    return t


def _badge(text: str, fg: str, bg: str, bold: bool = True) -> Text:
    return Text(fit(text, 3, "center"), style=f"{'bold ' if bold else ''}{fg} on {bg}")


def _union_jack() -> Text:
    t = Text()
    t.append("╲", style="#ffffff on #012169")
    t.append("╋", style="bold #e4002b on #012169")
    t.append("╱", style="#ffffff on #012169")
    return t


FLAGS = {
    "US": lambda: _halves(("#3c3b6e", "#b22234"), ("#b22234", "#f5f5f5"), ("#b22234", "#f5f5f5")),
    "DE": lambda: _halves(("#dd0000", "#ffce00"), ("#dd0000", "#ffce00"), ("#dd0000", "#ffce00")),
    "GB": _union_jack,
    "JP": lambda: _badge("●", "#bc002d", "#f5f5f5"),
    "HK": lambda: _badge("✿", "#ffffff", "#de2910"),
    "KR": lambda: _badge("◒", "#0047a0", "#f5f5f5"),
    "EU": lambda: _badge("★", "#ffcc00", "#003399"),
    "BTC": lambda: _badge("B", "#ffffff", "#f7931a"),
    "ETH": lambda: _badge("Ξ", "#ffffff", "#627eea"),
    "SOL": lambda: _badge("≡", "#ffffff", "#9945ff"),
    "XRP": lambda: _badge("X", "#ffffff", "#3c4650"),
    "XAU": lambda: _badge("▬", "#ffd54a", "#3a2c05"),
    "XAG": lambda: _badge("▬", "#e0e0e0", "#333333"),
    "OIL": lambda: _badge("●", "#101010", "#5b7fa6"),
}


def chip(code: str) -> Text:
    make = FLAGS.get(code)
    return make() if make else _badge(code[:2].upper(), "#ffffff", "#333333")


# ---------------------------------------------------------------------------
# panel chrome
# ---------------------------------------------------------------------------
class PanelTitle(Widget):
    """`■ GLOBAL EQUITIES | MAJOR INDICES` plus a feed status on the right."""

    DEFAULT_CSS = "PanelTitle { height: 1; background: #151515; }"

    def __init__(self, *parts: str, **kw) -> None:
        super().__init__(**kw)
        self.parts = parts
        self.status = ""
        self.status_style = C.DIM

    def set_status(self, text: str, style: str = C.DIM) -> None:
        if (text, style) != (self.status, self.status_style):
            self.status, self.status_style = text, style
            self.refresh()

    def render(self) -> Text:
        t = Text(no_wrap=True, overflow="crop")
        t.append(" ■ ", style=f"bold {C.BLUE}")
        for i, part in enumerate(self.parts):
            if i:
                t.append("  |  ", style=C.GREY)
            t.append(part.replace(" ", "  "), style=f"bold {C.WHITE}")
        if self.status:
            room = self.size.width - cell_len(t.plain) - 2
            if room > 6:
                s = fit(self.status, min(room, cell_len(self.status)))
                t.append(" " * (self.size.width - cell_len(t.plain) - cell_len(s) - 1))
                t.append(s, style=self.status_style)
        return t


class TabBar(Widget):
    """A row of clickable labels."""

    DEFAULT_CSS = "TabBar { height: 1; }"

    class Changed(Message):
        def __init__(self, bar: "TabBar", index: int, label: str) -> None:
            super().__init__()
            self.bar, self.index, self.label = bar, index, label

        @property
        def control(self) -> "TabBar":
            return self.bar

    def __init__(self, labels: list[str], active_style: str, inactive_style: str, pad: int = 1,
                 align: str = "left", gap: str = " ", **kw) -> None:
        super().__init__(**kw)
        self.labels = labels
        self.active = 0
        self.active_style, self.inactive_style = active_style, inactive_style
        self.pad, self.align, self.gap = pad, align, gap
        self._spans: list[tuple[int, int]] = []

    def render(self) -> Text:
        body = Text(no_wrap=True, overflow="crop")
        spans = []
        for i, label in enumerate(self.labels):
            if i:
                body.append(self.gap, style=C.RULE)
            start = cell_len(body.plain)
            body.append(" " * self.pad + label + " " * self.pad,
                        style=self.active_style if i == self.active else self.inactive_style)
            spans.append((start, cell_len(body.plain)))
        offset = max(0, self.size.width - cell_len(body.plain) - 1) if self.align == "right" else 0
        self._spans = [(a + offset, b + offset) for a, b in spans]
        if offset:
            return Text(" " * offset) + body
        return body

    def on_click(self, event: events.Click) -> None:
        for i, (a, b) in enumerate(self._spans):
            if a <= event.x < b:
                self.select(i)
                break

    def select(self, index: int, notify: bool = True) -> None:
        self.active = index
        self.refresh()
        if notify:
            self.post_message(self.Changed(self, index, self.labels[index]))


# ---------------------------------------------------------------------------
# quote tables
# ---------------------------------------------------------------------------
class QuoteTable(Widget):
    """Ticker / Name / Last / Net Chg / % Chg / Time."""

    def __init__(self, chip_first: bool = True, **kw) -> None:
        super().__init__(**kw)
        self.chip_first = chip_first
        # each row: dict(chip, ticker, name, last, chg, pct, time, sign, tick)
        self.rows: list[dict] = []

    def set_rows(self, rows: list[dict]) -> None:
        self.rows = rows
        self.refresh()

    def render(self) -> Text:
        w = self.size.width
        # number columns are as wide as their widest value, so names get the rest
        tw = max([len(r["ticker"]) for r in self.rows] + [6]) + 1
        lw = max([len(r["last"]) for r in self.rows] + [4]) + 2
        cw = max([len(r["chg"]) for r in self.rows] + [7]) + 2
        pw = max([len(r["pct"]) for r in self.rows] + [5]) + 2
        tmw = 7
        nw = max(6, w - (1 + 4 + tw + lw + cw + pw + tmw))
        out = Text(no_wrap=True, overflow="crop")
        head = "#cfcfcf on #0c0c0c"
        if self.chip_first:
            out.append(" " + " " * 4 + fit("Ticker", tw) + fit("Name", nw), style=head)
        else:
            out.append(" " + fit("Ticker", tw) + " " * 4 + fit("Name", nw), style=head)
        out.append(fit("Last", lw, "right") + fit("Net Chg", cw, "right") + fit("% Chg", pw, "right")
                   + fit("Time", tmw, "right"), style=head)
        out.append(" " * max(0, w - cell_len(out.plain)), style=head)
        for r in self.rows[: max(0, self.size.height - 1)]:
            out.append("\n ")
            if self.chip_first:
                out.append_text(r["chip"])
                out.append(" ")
                out.append(fit(r["ticker"], tw), style=C.AMBER)
            else:
                out.append(fit(r["ticker"], tw), style=C.AMBER)
                out.append_text(r["chip"])
                out.append(" ")
            out.append(fit(r["name"], nw - 1) + " ", style=C.AMBER)
            tick_bg = {1: f" on {C.UP_BG}", -1: f" on {C.DOWN_BG}"}.get(r.get("tick", 0), "")
            last = r["last"]
            out.append(" " * max(0, lw - len(last) - 1))
            out.append(" " + last if len(last) < lw else last, style=f"bold {C.WHITE}{tick_bg}")
            colour = sign_style(r.get("sign"))
            out.append(fit(r["chg"], cw, "right"), style=colour)
            out.append(fit(r["pct"], pw, "right"), style=colour)
            out.append(fit(r["time"], tmw, "right"), style=C.AMBER)
        return out


# ---------------------------------------------------------------------------
# world map and move bars
# ---------------------------------------------------------------------------
class MapView(Widget):
    """Countries coloured by the % change of their benchmark index."""

    def __init__(self, **kw) -> None:
        super().__init__(**kw)
        self.world = WorldMap(C.DATA_DIR / "countries_110m.geojson")
        self.pct: dict[str, float] = {}          # ADM0_A3 -> % change
        self._cache_key = None
        self._cache: Text | None = None
        self.version = 0

    def set_pct(self, pct: dict[str, float]) -> None:
        self.pct = pct
        self.version += 1
        self.refresh()

    def render(self) -> Text:
        w, h = self.size.width, self.size.height
        key = (w, h, self.version)
        if key == self._cache_key and self._cache is not None:
            return self._cache
        if w < 4 or h < 2:
            return Text("")
        grid = self.world.grid(w * 2, h * 2)
        colours = [pct_colour(self.pct.get(code)) for code in self.world.codes]
        rows = map_cells(grid, colours, SEA)
        legend = [("+2.0%", 2.0), ("+1.0%", 1.0), ("+0.0%", 0.0), ("-1.0%", -1.0), ("-2.0%", -2.0)]
        caption = " Global equity markets (latest session) "
        out = Text(no_wrap=True, overflow="crop")
        for y, row in enumerate(rows):
            if y:
                out.append("\n")
            leg = y - (h - len(legend) - 1)
            start = 0
            if 0 <= leg < len(legend) and w > 30:
                label, value = legend[leg]
                out.append(" ", style="on #000000")
                out.append("■", style=f"{hexc(pct_colour(value))} on #000000")
                out.append(f" {label} ", style=f"{C.WHITE} on #000000")
                start = 9
            end = len(row)
            tail = None
            if y == h - 1 and w > len(caption) + 12:
                end = len(row) - len(caption)
                tail = caption
            # merge runs of identical cells into one styled span
            x = start
            while x < end:
                ch, fg, bg = row[x]
                x2 = x + 1
                run = [ch]
                while x2 < end and row[x2][1] == fg and row[x2][2] == bg:
                    run.append(row[x2][0])
                    x2 += 1
                out.append("".join(run), style=f"{hexc(fg)} on {hexc(bg)}")
                x = x2
            if tail:
                out.append(tail, style=f"{C.WHITE} on #161616")
        self._cache_key, self._cache = key, out
        return out


class MoveBars(Widget):
    """Horizontal % change bars, largest gain first."""

    def __init__(self, **kw) -> None:
        super().__init__(**kw)
        self.items: list[tuple[str, float | None]] = []

    def set_items(self, items: list[tuple[str, float | None]]) -> None:
        self.items = items
        self.refresh()

    def render(self) -> Text:
        w, h = self.size.width, self.size.height
        items = [(n, p) for n, p in self.items if p is not None]
        items.sort(key=lambda it: -it[1])
        out = Text(no_wrap=True, overflow="crop")
        if not items:
            out.append("\n  waiting for quotes", style=C.DIM)
            return out
        top = max(abs(p) for _n, p in items) or 1.0
        name_w, pct_w = 10, 9
        half = max(4, (w - name_w - pct_w - 3) // 2)
        for i, (name, p) in enumerate(items[:h]):
            if i:
                out.append("\n")
            n = max(1, int(round(abs(p) / top * half))) if p else 0
            colour = C.GREEN if p >= 0 else C.RED
            out.append(" " + fit(name, name_w), style=C.AMBER)
            if p >= 0:
                out.append(" " * half + "│", style=C.RULE)
                out.append("█" * n + " " * (half - n), style=colour)
            else:
                out.append(" " * (half - n))
                out.append("█" * n, style=colour)
                out.append("│" + " " * half, style=C.RULE)
            out.append(fit(fmt_pct(p), pct_w, "right"), style=colour)
        return out


# ---------------------------------------------------------------------------
# plot theme for the GP candle chart (the BTC chart lives in chart.py)
# ---------------------------------------------------------------------------
def _register_plot_theme() -> None:
    from plotext._dict import themes

    themes["desk"] = [rgb(C.BLACK), rgb(C.BLACK), rgb(C.AMBER), "default", [rgb(C.WHITE)]]



# ---------------------------------------------------------------------------
# news
# ---------------------------------------------------------------------------
class TopStories(Widget):
    def __init__(self, **kw) -> None:
        super().__init__(**kw)
        self.stories: list[Story] = []
        self.message = "loading news"

    def set_stories(self, stories: list[Story], message: str = "") -> None:
        self.stories, self.message = stories, message
        self.refresh()

    def render(self) -> Text:
        w, h = self.size.width, self.size.height
        out = Text(no_wrap=True, overflow="crop")
        if not self.stories:
            out.append("\n  " + self.message, style=C.DIM)
            return out
        for i, s in enumerate(self.stories[:h]):
            if i:
                out.append("\n")
            bg = " on #1d1a12" if i == 0 else ""
            out.append("▌" if i == 0 else " ", style=C.TAB_ACTIVE_BG + bg)
            out.append(fit(str(i + 1), 3, "right") + "  ", style=f"{C.AMBER}{bg}")
            out.append(fit(s.title, w - 6 - 8) + " ", style=f"{C.AMBER}{bg}")
            out.append(fit(fmt_time(s.ts, approx=s.ts_first_seen), 7, "right"), style=f"{C.WHITE}{bg}")
        return out


class NewsList(Widget):
    """Time / Source / Headline / Market Impact / Related."""

    FILTERS = ["All News", "Equities", "Macro", "Commodities", "Crypto"]

    def __init__(self, **kw) -> None:
        super().__init__(**kw)
        self.stories: list[Story] = []
        self.pct: dict[str, float | None] = {}     # screen ticker -> % change
        self.category = "All News"
        self.page = 0
        self.message = "loading news"

    def set_stories(self, stories: list[Story], pct: dict, message: str = "") -> None:
        self.stories, self.pct, self.message = stories, pct, message
        self.refresh()

    def visible(self) -> list[Story]:
        if self.category == "All News":
            return self.stories
        return [s for s in self.stories if s.category == self.category.lower()]

    def page_size(self) -> int:
        return max(1, self.size.height - 1)

    def next_page(self) -> None:
        self.page += 1
        if self.page * self.page_size() >= len(self.visible()):
            self.page = 0
        self.refresh()

    def render(self) -> Text:
        w = self.size.width
        tw, sw = 8, max(14, min(26, w // 8))
        iw, rw = max(14, min(30, w // 6)), max(12, min(26, w // 7))
        hw = max(10, w - tw - sw - iw - rw - 1)
        head = "#cfcfcf on #0c0c0c"
        out = Text(no_wrap=True, overflow="crop")
        out.append(" " + fit("Time", tw) + fit("Source", sw) + fit("Headline", hw) + fit("Market Impact", iw)
                   + fit("Related", rw), style=head)
        out.append(" " * max(0, w - cell_len(out.plain)), style=head)
        rows = self.visible()
        if not rows:
            out.append("\n  " + (self.message or "no stories in this category"), style=C.DIM)
            return out
        size = self.page_size()
        start = min(self.page * size, max(0, len(rows) - 1))
        for s in rows[start:start + size]:
            out.append("\n ")
            out.append(fit(fmt_time(s.ts, approx=s.ts_first_seen), tw), style=C.AMBER)
            out.append(fit(s.source, sw - 1) + " ", style=C.AMBER)
            out.append(fit(s.title, hw - 1) + " ", style=C.AMBER)
            lead = next((t for t in s.tickers if self.pct.get(t) is not None), None)
            if lead:
                p = self.pct[lead]
                out.append(fit(f"[{tagger.show(lead)}  {fmt_pct(p)}]", iw), style=sign_style(p))
            else:
                out.append(" " * iw)
            rel = Text()
            for i, t in enumerate(s.tickers[:3]):
                if i:
                    rel.append(" | ", style=C.GREY)
                rel.append(tagger.show(t), style=C.AMBER)
            rel.truncate(rw)
            out.append_text(rel)
        return out


# ---------------------------------------------------------------------------
# GP: two years of daily candles with the 50 and 200 day averages
# ---------------------------------------------------------------------------
def sma(values: list[float], n: int) -> list[float | None]:
    out: list[float | None] = []
    total = 0.0
    for i, v in enumerate(values):
        total += v
        if i >= n:
            total -= values[i - n]
        out.append(total / n if i >= n - 1 else None)
    return out


class BackButton(Static):
    """Click to leave the chart (same as Esc)."""

    def on_click(self, event: events.Click) -> None:
        event.stop()
        self.screen.dismiss()


class GPScreen(ModalScreen):
    BINDINGS = [("escape", "close", "Back"), ("q", "close", "Back"), ("backspace", "close", "Back"),
                ("1", "span(91)", "3M"), ("2", "span(182)", "6M"),
                ("3", "span(365)", "1Y"), ("4", "span(730)", "2Y")]
    DEFAULT_CSS = """
    GPScreen { background: #000000; }
    GPScreen #gp-bar { height: 1; layout: horizontal; background: #6e1a1e; }
    GPScreen #gp-back { width: 14; height: 1; background: #d9a441; color: #1a1206; text-style: bold; }
    GPScreen #gp-title { width: 1fr; height: 1; background: #6e1a1e; color: #f2f2f2; }
    GPScreen #gp-info { height: 1; background: #0c0c0c; }
    GPScreen #gp-plot { height: 1fr; }
    GPScreen #gp-help { height: 1; background: #151515; color: #8a8a8a; }
    """

    def __init__(self, shown: str, symbol: str) -> None:
        super().__init__()
        self.shown, self.symbol = shown, symbol
        self.rows: list[list] = []
        self.source = ""
        self.span = 730                       # calendar days on screen: two years

    def compose(self) -> ComposeResult:
        with Horizontal(id="gp-bar"):
            yield BackButton(" ◀ BACK  Esc ", id="gp-back")
            yield Static(f"  {self.shown}  GP    Daily candles · 2 years · 50 and 200 day averages", id="gp-title")
        yield Static(Text(f" loading {self.symbol} daily history through OpenBB ...", style=C.AMBER), id="gp-info")
        _register_plot_theme()
        plot = PlotextPlot(id="gp-plot")
        plot.theme = "desk"                   # type: ignore[assignment]
        yield plot
        yield Static(" Back to the main screen: press Esc or click BACK (top left)      "
                     "Range: 1 = 3 months   2 = 6 months   3 = 1 year   4 = 2 years", id="gp-help")

    def on_mount(self) -> None:
        threading.Thread(target=self._load, daemon=True).start()

    def _load(self) -> None:
        start = dt.date.today() - dt.timedelta(days=365 * 2 + 320)   # extra days so the 200 day average is full
        try:
            rows, source = feeds.daily_history(self.symbol, start)
        except FeedError as exc:
            self.app.call_from_thread(self._failed, str(exc))
            return
        self.app.call_from_thread(self._loaded, rows, source)

    def _failed(self, why: str) -> None:
        self.query_one("#gp-info", Static).update(Text(f" no data for {self.symbol}: {why}", style=C.RED))

    def _loaded(self, rows: list[list], source: str) -> None:
        self.rows, self.source = rows, source
        self.draw()

    def action_close(self) -> None:
        self.dismiss()

    def action_span(self, days: int) -> None:
        self.span = days
        if self.rows:
            self.draw()

    def draw(self) -> None:
        rows = self.rows
        closes = [r[4] for r in rows]
        ma50, ma200 = sma(closes, 50), sma(closes, 200)
        first = (dt.date.fromisoformat(rows[-1][0]) - dt.timedelta(days=self.span)).isoformat()
        n = max(2, min(len(rows), sum(1 for r in rows if r[0] >= first)))
        view = rows[-n:]
        m50, m200 = ma50[-n:], ma200[-n:]
        plot = self.query_one("#gp-plot", PlotextPlot)
        plt = plot.plt
        plt.clear_figure()
        plt.theme("desk")
        xs = list(range(n))
        data = {"Open": [r[1] for r in view], "High": [r[2] for r in view],
                "Low": [r[3] for r in view], "Close": [r[4] for r in view]}
        plt.candlestick(xs, data, colors=[rgb(C.GREEN), rgb(C.RED)])
        for series, colour in ((m50, rgb(C.AMBER)), (m200, (90, 160, 255))):
            pts = [(x, v) for x, v in zip(xs, series) if v is not None]
            if len(pts) > 1:
                plt.plot([p[0] for p in pts], [p[1] for p in pts], marker="braille", color=colour)
        lo, hi = min(data["Low"]), max(data["High"])
        for series in (m50, m200):
            vals = [v for v in series if v is not None]
            if vals:
                lo, hi = min(lo, min(vals)), max(hi, max(vals))
        pad = (hi - lo) * 0.04 or 1.0
        plt.ylim(lo - pad, hi + pad)
        plt.xlim(-1, n)
        ticks = nice_ticks(lo - pad, hi + pad, 8)
        dec = 0 if hi >= 1000 else 2 if hi >= 10 else 4
        plt.yticks(ticks, [f"{t:,.{dec}f}" for t in ticks])
        xt, xl, last_month = [], [], None
        every = 1 if n <= 130 else 2 if n <= 260 else 3
        for i, r in enumerate(view):
            y, m = int(r[0][:4]), int(r[0][5:7])
            if (y, m) != last_month:
                last_month = (y, m)
                if m % every == 0 or every == 1:
                    xt.append(i)
                    xl.append(dt.date(y, m, 1).strftime("%b %y"))
        plt.xticks(xt, xl)
        plot.refresh()
        last, prev = view[-1], (view[-2] if n > 1 else view[-1])
        chg = last[4] - prev[4]
        info = Text(no_wrap=True, overflow="crop")
        dec = 2 if last[4] < 1000 else 2
        info.append(f" {self.shown} ", style=f"bold {C.WHITE}")
        info.append(f"({self.symbol})  ", style=C.GREY)
        info.append(f"{last[0]}  O {last[1]:,.{dec}f}  H {last[2]:,.{dec}f}  L {last[3]:,.{dec}f}  C ", style=C.AMBER)
        info.append(f"{last[4]:,.{dec}f}", style=f"bold {C.WHITE}")
        info.append(f"  {chg:+,.{dec}f} ({chg / prev[4] * 100:+.2f}%)", style=sign_style(chg))
        info.append("    ━ 50d ", style=C.AMBER)
        info.append(fmt_num(m50[-1], dec), style=C.AMBER)
        info.append("   ━ 200d ", style="#5aa0ff")
        info.append(fmt_num(m200[-1], dec), style="#5aa0ff")
        info.append(f"    {n} daily candles · {self.source}", style=C.GREY)
        self.query_one("#gp-info", Static).update(info)


# ---------------------------------------------------------------------------
# the app
# ---------------------------------------------------------------------------
MENU = ["QuickTake", "Markets", "News", "Research ▾", "Analytics ▾", "Portfolios ▾"]


class MenuBar(Widget):
    """One text row plus a half-height row underneath, so the bar is as tall as in the photo."""

    DEFAULT_CSS = "MenuBar { height: 2; }"

    def render(self) -> Text:
        w = self.size.width
        t = Text(no_wrap=True, overflow="crop")
        under = Text(no_wrap=True, overflow="crop")
        first = "  Global  Markets  ▾  "
        t.append(first, style=f"bold #1a1206 on {C.TAB_ACTIVE_BG}")
        under.append("▀" * cell_len(first), style=f"{C.TAB_ACTIVE_BG} on {C.BLACK}")
        for item in MENU:
            label = f"   {item}   "
            t.append("▏", style=f"#000000 on {C.MENU_BAR}")
            t.append(label, style=f"{C.WHITE} on {C.MENU_BAR}")
            under.append("▏", style=f"#000000 on {C.BLACK}")
            under.append("▀" * cell_len(label), style=f"{C.MENU_BAR} on {C.BLACK}")
        right = "Options ▾    ✉  "
        room = max(0, w - cell_len(t.plain) - cell_len(right))
        t.append(" " * room, style=f"on {C.MENU_BAR}")
        t.append(right, style=f"{C.WHITE} on {C.MENU_BAR}")
        under.append("▀" * (room + cell_len(right)), style=f"{C.MENU_BAR} on {C.BLACK}")
        t.append("\n")
        t.append_text(under)
        return t


class Clock(Widget):
    DEFAULT_CSS = "Clock { height: 3; width: 1fr; }"

    def __init__(self, **kw) -> None:
        super().__init__(**kw)
        self.ts: float | None = None

    def set_ts(self, ts: float) -> None:
        self.ts = ts
        self.refresh()

    def render(self) -> Text:
        if self.ts is None:
            return Text("\n" + fit("CONNECTING TO FEEDS ...", self.size.width, "right"), style=C.GREY)
        d = dt.datetime.fromtimestamp(self.ts, UTC)
        txt = f"DATA SNAPSHOT • {d:%d %b %Y}".upper() + f" ▪ {d:%H:%M:%S} GMT "
        return Text("\n" + fit(txt, self.size.width, "right"), style=f"bold {C.WHITE}")


class Rule(Widget):
    """A hairline along the bottom of its row: the top edge of a panel."""

    DEFAULT_CSS = "Rule { height: 1; }"

    def render(self) -> Text:
        return Text("▁" * self.size.width, style="#3d3d3d", no_wrap=True, overflow="crop")


class DeskApp(App):
    TITLE = "Desk terminal"
    ENABLE_COMMAND_PALETTE = False
    CSS = f"""
    Screen {{ background: {C.BLACK}; color: {C.AMBER}; layout: vertical; overflow: hidden; }}
    #cmdrow {{ height: 3; layout: horizontal; }}
    #logo {{ width: 5; height: 3; }}
    #cmdbox {{ width: 62%; height: 3; layout: vertical; }}
    #cmdline {{ height: 1; layout: horizontal; }}
    .edge {{ height: 1; color: {C.BLUE}; }}
    .side {{ width: 1; height: 1; color: {C.BLUE}; }}
    #cmd {{ width: 1fr; height: 1; border: none; padding: 0 1; background: #000000; color: #ffffff; }}
    #cmd:focus {{ border: none; background: #000000; }}
    #top {{ height: 15fr; min-height: 15; layout: horizontal; }}
    #mid {{ height: 15fr; min-height: 14; layout: horizontal; }}
    #bottom {{ height: 12fr; min-height: 6; }}
    .panel {{ height: 100%; layout: vertical; }}
    .left {{ width: 37fr; border-right: solid #2e2e2e; }}
    .centre {{ width: 32fr; border-right: solid #2e2e2e; }}
    .right {{ width: 31fr; }}
    .body {{ height: 1fr; }}
    #newshead {{ height: 1; layout: horizontal; background: #151515; }}
    #newshead PanelTitle {{ width: 1fr; }}
    #newstabs {{ width: 70; background: #151515; }}
    #maptabs {{ background: #0c0c0c; }}
    #btctabs {{ background: #0c0c0c; }}
    .hidden {{ display: none; }}
    """

    def __init__(self) -> None:
        super().__init__()
        self.quotes: dict[str, Quote] = {}
        self.crypto: dict[str, Quote] = {}
        self.tenyear: Quote | None = None
        self.prev_last: dict[str, float] = {}
        self.ticks: dict[str, int] = {}
        self.stories: list[Story] = []
        self.candles: dict[str, list[list[float]]] = {}
        self.kronos: dict | None = None
        self.kronos_mtime = 0.0
        self.kronos_proc: subprocess.Popen | None = None
        self.kronos_note = "KRONOS · starting"
        self.busy: set[str] = set()
        self.btc_view = "1D"
        self.map_tab = 0

    # ---- layout -------------------------------------------------------------
    def compose(self) -> ComposeResult:
        with Horizontal(id="cmdrow"):
            logo = Text(no_wrap=True)
            logo.append("▄▄▄▄\n", style=f"{C.BLUE} on {C.BLACK}")
            logo.append(" ╱  \n", style=f"bold #ffffff on {C.BLUE}")
            logo.append("▀▀▀▀", style=f"{C.BLUE} on {C.BLACK}")
            yield Static(logo, id="logo")
            with Vertical(id="cmdbox"):
                yield Static("▁" * 400, classes="edge")
                with Horizontal(id="cmdline"):
                    yield Static("▕", classes="side")
                    yield Input(placeholder="type a ticker then GP, e.g.  NVDA GP", id="cmd")
                    yield Static("▏", classes="side")
                yield Static("▔" * 400, classes="edge")
            yield Clock(id="clock")
        yield MenuBar()
        with Horizontal(id="top"):
            with Vertical(classes="panel left"):
                yield Rule()
                yield PanelTitle("GLOBAL EQUITIES", "MAJOR INDICES", id="t-indices")
                yield QuoteTable(id="indices", classes="body")
            with Vertical(classes="panel centre"):
                yield Rule()
                yield PanelTitle("GLOBAL EQUITIES", "KEY STOCKS (US)", id="t-stocks")
                yield QuoteTable(chip_first=False, id="stocks", classes="body")
            with Vertical(classes="panel right"):
                yield Rule()
                yield PanelTitle("GLOBAL MARKETS", "MARKET IMPACT", id="t-map")
                yield TabBar(["World Map", "Equity Move", "Currency Move", "Commodity Move"],
                             active_style=f"bold {C.WHITE} on #7d1f24", inactive_style=f"{C.WHITE} on #0c0c0c",
                             pad=1, gap="▏", id="maptabs")
                yield MapView(id="map", classes="body")
                yield MoveBars(id="bars", classes="body hidden")
        with Horizontal(id="mid"):
            with Vertical(classes="panel left"):
                yield Rule()
                yield PanelTitle("GLOBAL MACRO INDICATORS", "RATES • FX • COMMODITIES • CRYPTO", id="t-macro")
                yield QuoteTable(id="macro", classes="body")
            with Vertical(classes="panel centre"):
                yield Rule()
                yield PanelTitle("MARKET MOVE", "INTRADAY (BTC)", id="t-btc")
                yield TabBar(list(VIEWS), active_style=f"bold {C.TAB_ACTIVE_BG} on #1f1a10",
                             inactive_style=f"{C.WHITE} on #0c0c0c", pad=3, gap="", id="btctabs")
                yield BtcChart(id="btcplot", classes="body")
            with Vertical(classes="panel right"):
                yield Rule()
                yield PanelTitle("GLOBAL MARKET THEMES", "TOP STORIES", id="t-top")
                yield TopStories(id="topstories", classes="body")
        with Vertical(id="bottom"):
            yield Rule()
            with Horizontal(id="newshead"):
                yield PanelTitle("LATEST GLOBAL NEWS & MARKET IMPACT", id="t-news")
                yield TabBar(NewsList.FILTERS + ["More ▸"], active_style=f"bold #1a1206 on {C.TAB_ACTIVE_BG}",
                             inactive_style=f"{C.WHITE} on #151515", pad=1, gap="▏", align="right", id="newstabs")
            yield NewsList(id="news", classes="body")

    def on_mount(self) -> None:
        self.query_one("#cmd", Input).focus()
        feeds.OBB.start()
        self.start_kronos()
        for name in ("quotes", "crypto", "news", "candles"):
            self.kick(name)
        self.set_interval(C.CRYPTO_SECS, lambda: self.kick("crypto"))
        self.set_interval(C.QUOTES_SECS, lambda: self.kick("quotes"))
        self.set_interval(C.NEWS_SECS, lambda: self.kick("news"))
        self.set_interval(30, lambda: self.kick("candles"))
        self.set_interval(2, self.poll_kronos)

    def on_unmount(self) -> None:
        feeds.OBB.stop()
        if self.kronos_proc and self.kronos_proc.poll() is None:
            try:
                self.kronos_proc.terminate()
            except OSError:
                pass

    # ---- background fetches ---------------------------------------------------
    def kick(self, name: str) -> None:
        """Run one fetch in a thread unless the previous one is still going."""
        if name in self.busy:
            return
        self.busy.add(name)
        threading.Thread(target=self._run, args=(name,), daemon=True).start()

    def _run(self, name: str) -> None:
        try:
            getattr(self, f"_fetch_{name}")()
        except Exception as exc:  # a bug must not kill the refresh loop
            self._post(self.set_status, {"quotes": ["t-indices", "t-stocks"], "crypto": ["t-macro"],
                                         "news": ["t-news"], "candles": ["t-btc"]}[name],
                       f"● {type(exc).__name__}", C.RED)
        finally:
            self.busy.discard(name)

    def _post(self, fn, *args) -> None:
        try:
            self.call_from_thread(fn, *args)
        except Exception:
            pass                                  # the app is closing

    def _fetch_quotes(self) -> None:
        syms = [y for _t, _n, y, _c in C.INDICES] + [t for t, _n in C.STOCKS]
        syms += [s for _t, _n, kind, s, _c in C.MACRO if kind in ("yahoo", "us10y")]
        syms += [y for y, _n in C.MAP_INDICES.values()]
        try:
            quotes = feeds.yahoo_quotes(syms)
        except FeedError as exc:
            self._post(self.set_status, ["t-indices", "t-stocks", "t-map"], f"● quotes failed: {exc}", C.RED)
            return
        try:
            ten = feeds.us10y(quotes)
        except FeedError:
            ten = None
        self._post(self.apply_quotes, quotes, ten)

    def _fetch_crypto(self) -> None:
        pairs = [s for _t, _n, kind, s, _c in C.MACRO if kind == "crypto"]
        try:
            tick = feeds.crypto_tickers(pairs)
        except FeedError as exc:
            self._post(self.set_status, ["t-macro"], f"● crypto failed: {exc}", C.RED)
            return
        self._post(self.apply_crypto, tick)

    def _fetch_candles(self) -> None:
        tf, count = VIEWS[self.btc_view]
        try:
            rows = feeds.crypto_ohlcv(C.BTC_PAIR, tf, 400 if count == 0 or count > 280 else 300)
        except FeedError as exc:
            self._post(self.set_status, ["t-btc"], f"● candles failed: {exc}", C.RED)
            return
        self._post(self.apply_candles, tf, rows)

    def _fetch_news(self) -> None:
        known = {t for t, *_ in C.INDICES} | {t for t, _ in C.STOCKS} | {m[0] for m in C.MACRO}
        try:
            stories, errors = feeds.news(known)
        except FeedError as exc:
            self._post(self.set_status, ["t-news", "t-top"], f"● news failed: {exc}", C.RED)
            return
        self._post(self.apply_news, stories, errors)

    # ---- applying results (on the UI thread) -----------------------------------
    def set_status(self, title_ids: list[str], text: str, style: str = C.DIM) -> None:
        for tid in title_ids:
            self.query_one(f"#{tid}", PanelTitle).set_status(text, style)

    def _tick(self, key: str, last: float | None) -> int:
        """+1 / -1 when the price moved since the previous refresh."""
        if last is None:
            return 0
        prev = self.prev_last.get(key)
        self.prev_last[key] = last
        if prev is None or last == prev:
            self.ticks[key] = 0
        else:
            self.ticks[key] = 1 if last > prev else -1
        return self.ticks[key]

    def pct_by_ticker(self) -> dict[str, float | None]:
        out: dict[str, float | None] = {}
        for t, _n, y, _c in C.INDICES:
            q = self.quotes.get(y)
            out[t] = q.pct if q else None
        for t, _n in C.STOCKS:
            q = self.quotes.get(t)
            out[t] = q.pct if q else None
        for t, _n, kind, s, _c in C.MACRO:
            q = self.crypto.get(s) if kind == "crypto" else self.tenyear if kind == "us10y" else self.quotes.get(s)
            out[t] = q.pct if q else None
        return out

    def apply_quotes(self, quotes: dict[str, Quote], ten: Quote | None) -> None:
        self.quotes, self.tenyear = quotes, ten
        src = next(iter(quotes.values())).source if quotes else ""
        note = "" if src.startswith("Yahoo batch") else "via " + src.split(" (")[0]
        self.set_status(["t-indices", "t-stocks"], note)
        self.query_one(Clock).set_ts(time.time())

        rows = []
        for t, name, y, country in C.INDICES:
            rows.append(self._row(t, name, quotes.get(y), country, 2, f"y:{y}"))
        self.query_one("#indices", QuoteTable).set_rows(rows)
        rows = []
        for t, name in C.STOCKS:
            q = quotes.get(t)
            rows.append(self._row(t, name or (q.name if q else t), q, "US", 2, f"y:{t}"))
        self.query_one("#stocks", QuoteTable).set_rows(rows)
        self.render_macro(tick=True)

        pct = {}
        for a3, (y, _name) in C.MAP_INDICES.items():
            q = quotes.get(y)
            if q and q.pct is not None and not feeds.is_stale(q):
                pct[a3] = q.pct
        self.query_one("#map", MapView).set_pct(pct)
        self.set_status(["t-map"], f"{len(pct)} markets")
        self.render_bars()
        self.render_news()

    def apply_crypto(self, tick: dict[str, Quote]) -> None:
        self.crypto = tick
        self.set_status(["t-btc"], self.crypto_note())
        self.query_one(Clock).set_ts(time.time())
        self.render_macro(tick=False, crypto_tick=True)
        self.render_btc()

    def _row(self, ticker: str, name: str, q: Quote | None, code: str, dec: int, key: str,
             tick: bool = True) -> dict:
        if q is None:
            return {"chip": chip(code), "ticker": ticker, "name": name, "last": "--", "chg": "--", "pct": "--",
                    "time": "--", "sign": None, "tick": 0}
        t = self._tick(key, q.last) if tick else self.ticks.get(key, 0)
        return {"chip": chip(code), "ticker": ticker, "name": name, "last": fmt_num(q.last, dec),
                "chg": fmt_chg(q.change, dec), "pct": fmt_pct(q.pct), "time": fmt_time(q.ts, q.daily),
                "sign": q.change, "tick": t}

    MACRO_DEC = {"BTCUSD": 0, "ETHUSD": 2, "SOLUSD": 2, "XRPUSD": 4, "USGG10YR": 3, "DXY": 3, "EURUSD": 4}

    def render_macro(self, tick: bool = False, crypto_tick: bool = False) -> None:
        rows = []
        for t, name, kind, s, code in C.MACRO:
            dec = self.MACRO_DEC.get(t, 2)
            if kind == "crypto":
                rows.append(self._row(t, name, self.crypto.get(s), code, dec, f"c:{s}", tick=crypto_tick))
            elif kind == "us10y":
                rows.append(self._row(t, name, self.tenyear, code, dec, "us10y", tick=tick))
            else:
                rows.append(self._row(t, name, self.quotes.get(s), code, dec, f"y:{s}", tick=tick))
        self.query_one("#macro", QuoteTable).set_rows(rows)
        ten = self.tenyear
        note = ""
        if ten is not None and not ten.source.startswith("FRED"):
            note = "10Y: " + ten.source
        self.query_one("#t-macro", PanelTitle).set_status(note)

    def render_bars(self) -> None:
        pct = self.pct_by_ticker()
        if self.map_tab == 1:
            items = [(t, pct.get(t)) for t, *_ in C.INDICES]
        elif self.map_tab == 2:
            items = [(t, pct.get(t)) for t in ("DXY", "EURUSD", "USDJPY", "BTCUSD", "ETHUSD", "SOLUSD", "XRPUSD")]
        else:
            items = [(t, pct.get(t)) for t in ("GC1", "SI1", "CL1")]
        self.query_one("#bars", MoveBars).set_items(items)

    def apply_candles(self, tf: str, rows: list[list[float]]) -> None:
        self.candles[tf] = rows
        self.set_status(["t-btc"], self.crypto_note())
        self.render_btc()

    def crypto_note(self) -> str:
        """Which exchange the crypto numbers come from, e.g. `bitstamp BTC/USD`."""
        ex_id, _skipped = feeds.crypto_exchange()
        q = self.crypto.get(C.BTC_PAIR)
        return f"{ex_id} {q.symbol}" if ex_id and q else (ex_id or "")

    def render_btc(self) -> None:
        tf = VIEWS[self.btc_view][0]
        rows = self.candles.get(tf, [])
        q = self.crypto.get(C.BTC_PAIR)
        live = q.last if q else None
        ref = (q.last - q.change) if q and q.change is not None else None
        k = self.kronos
        fresh = None
        if k and rows and self.btc_view == "1D":
            age_steps = (rows[-1][0] - k["last_candle_ms"]) / k["step_ms"]
            if 0 <= age_steps <= 6:               # drawn while it is at most half an hour old
                fresh = k
        self.query_one("#btcplot", BtcChart).set_data(self.btc_view, rows, live, ref, fresh, self.kronos_note)

    def apply_news(self, stories: list[Story], errors: dict[str, str]) -> None:
        self.stories = stories
        note = f"{len(stories)} stories · {len(C.NEWS_FEEDS) - len(errors)}/{len(C.NEWS_FEEDS)} feeds"
        self.set_status(["t-news"], note, C.RED if errors else C.DIM)
        self.query_one(Clock).set_ts(time.time())
        self.query_one("#topstories", TopStories).set_stories(feeds.top_stories(stories, 12))
        self.render_news()

    def render_news(self) -> None:
        self.query_one("#news", NewsList).set_stories(self.stories, self.pct_by_ticker(),
                                                      "" if self.stories else "loading news")

    # ---- Kronos ---------------------------------------------------------------
    def start_kronos(self) -> None:
        status = self._kronos_status()
        if status and time.time() - status.get("at", 0) < 45 and status.get("state") != "error":
            return                                 # a worker (another browser tab) is already running
        C.CACHE_DIR.mkdir(exist_ok=True)
        try:
            log = open(C.CACHE_DIR / "kronos_worker.log", "w", encoding="utf-8")
            self.kronos_proc = subprocess.Popen([sys.executable, "-m", "desk.kronos_worker"], cwd=str(C.ROOT),
                                                stdin=subprocess.PIPE, stdout=log, stderr=log)
        except OSError as exc:
            self.kronos_note = f"KRONOS · cannot start: {exc}"

    def _kronos_status(self) -> dict | None:
        try:
            return json.loads(C.KRONOS_FILE.with_suffix(".status.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def poll_kronos(self) -> None:
        status = self._kronos_status()
        note = self.kronos_note
        if status:
            state = status.get("state")
            if state == "error":
                note = "KRONOS · " + str(status.get("note", "error"))[:60]
            elif state == "loading":
                note = "KRONOS · loading model"
            elif state == "running" and self.kronos is None:
                note = "KRONOS · sampling first forecast"
            if time.time() - status.get("at", 0) > 120 and (self.kronos_proc is None or self.kronos_proc.poll() is not None):
                self.start_kronos()                # the worker another tab owned has gone
        try:
            mtime = C.KRONOS_FILE.stat().st_mtime
        except OSError:
            mtime = 0.0
        changed = note != self.kronos_note
        self.kronos_note = note
        if mtime and mtime != self.kronos_mtime:
            try:
                self.kronos = json.loads(C.KRONOS_FILE.read_text(encoding="utf-8"))
                self.kronos_mtime = mtime
                changed = True
            except (OSError, ValueError):
                pass
        if changed:
            self.render_btc()

    # ---- interaction ------------------------------------------------------------
    @on(TabBar.Changed, "#maptabs")
    def map_tab_changed(self, event: TabBar.Changed) -> None:
        self.map_tab = event.index
        self.query_one("#map").set_class(event.index != 0, "hidden")
        self.query_one("#bars").set_class(event.index == 0, "hidden")
        self.render_bars()

    @on(TabBar.Changed, "#btctabs")
    def btc_tab_changed(self, event: TabBar.Changed) -> None:
        self.btc_view = event.label
        self.render_btc()
        self.kick("candles")

    @on(TabBar.Changed, "#newstabs")
    def news_tab_changed(self, event: TabBar.Changed) -> None:
        news = self.query_one("#news", NewsList)
        if event.label.startswith("More"):
            event.bar.select(NewsList.FILTERS.index(news.category), notify=False)
            news.next_page()
            return
        news.category, news.page = event.label, 0
        news.refresh()

    @on(Input.Submitted, "#cmd")
    def command(self, event: Input.Submitted) -> None:
        text = event.value.strip().upper()
        event.input.value = ""
        if not text:
            return
        parts = text.split()
        if parts[-1] == "GP" and len(parts) >= 2:
            shown = parts[0]
            self.push_screen(GPScreen(shown, C.ALIASES.get(shown, shown)))
        elif len(parts) == 1 and parts[0] not in ("GP", "HELP"):
            self.notify(f"Add GP to chart it:  {parts[0]} GP", title="Command line", timeout=4)
        else:
            self.notify("Type a ticker, then GP, then Enter.  Example:  NVDA GP", title="Command line", timeout=5)

    def on_key(self, event: events.Key) -> None:
        if event.key == "escape":
            self.query_one("#cmd", Input).value = ""

    def on_click(self, event: events.Click) -> None:
        # the command line keeps the keyboard, wherever the mouse was last used
        if len(self.screen_stack) == 1:
            self.query_one("#cmd", Input).focus()
