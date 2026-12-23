"""The BTC intraday chart with the Kronos fan.

Drawn on a braille canvas (2 x 4 dots per terminal cell).  Unlike a general
plotting library, overlapping lines are merged dot by dot, so 100 forecast
paths show up as a dense fan instead of overwriting each other.
"""

from __future__ import annotations

import colorsys
import datetime as dt
import math

from rich.text import Text
from textual.widget import Widget

from . import config as C

UTC = dt.timezone.utc

# braille dot bits by (row, column) inside a cell
_BITS = ((0x01, 0x08), (0x02, 0x10), (0x04, 0x20), (0x40, 0x80))

VIEWS = {  # label -> (candle timeframe, candles shown; 0 = since 1 January)
    "1D": ("5m", 108),      # the last nine hours of five-minute candles
    "5D": ("30m", 240),
    "1M": ("4h", 180),
    "6M": ("1d", 183),
    "YTD": ("1d", 0),
    "1Y": ("1d", 365),
}


def nice_ticks(lo: float, hi: float, target: int = 5) -> list[float]:
    """Round price levels inside [lo, hi]: the widest round step that still gives `target` labels."""
    span = max(hi - lo, 1e-9)
    mag = 10 ** math.floor(math.log10(span))
    steps = sorted((m * mag * f for f in (0.01, 0.1, 1) for m in (1, 2, 2.5, 5)), reverse=True)
    best: list[float] = []
    for step in steps:
        out, v = [], math.ceil(lo / step - 1e-9) * step
        while v <= hi + 1e-9:
            out.append(round(v, 10))
            v += step
        best = out
        if len(out) >= target:
            break
    return best


class Canvas:
    def __init__(self, cols: int, rows: int) -> None:
        self.cols, self.rows = cols, rows
        self.w, self.h = cols * 2, rows * 4
        self.bits = [[0] * cols for _ in range(rows)]
        self.colour: list[list[str | None]] = [[None] * cols for _ in range(rows)]
        self.prio = [[-1] * cols for _ in range(rows)]
        self.seen: dict[tuple[int, int], tuple[int, int]] = {}    # cell -> (paths so far, last path)

    def dot(self, px: int, py: int, colour: str, prio: int) -> None:
        if 0 <= px < self.w and 0 <= py < self.h:
            cx, cy = px >> 1, py >> 2
            self.bits[cy][cx] |= _BITS[py & 3][px & 1]
            if prio >= self.prio[cy][cx]:
                self.prio[cy][cx] = prio
                self.colour[cy][cx] = colour

    def fan_dot(self, px: int, py: int, colour: str, path: int) -> None:
        """A dot of one forecast path.  Where many paths cross a cell, the cell
        takes the colour of one of them picked evenly (and repeatably)."""
        if 0 <= px < self.w and 0 <= py < self.h:
            cx, cy = px >> 1, py >> 2
            self.bits[cy][cx] |= _BITS[py & 3][px & 1]
            if self.prio[cy][cx] > 1:
                return
            n, last = self.seen.get((cx, cy), (0, -1))
            if last != path:
                n += 1
                self.seen[(cx, cy)] = (n, path)
                if ((cx * 73856093) ^ (cy * 19349663) ^ (path * 83492791)) % n == 0:
                    self.colour[cy][cx] = colour
                self.prio[cy][cx] = 1

    def line(self, x0: int, y0: int, x1: int, y1: int, colour: str, prio: int, path: int = -1,
             thick: bool = False) -> None:
        dx, dy = abs(x1 - x0), -abs(y1 - y0)
        sx, sy = (1 if x0 < x1 else -1), (1 if y0 < y1 else -1)
        err = dx + dy
        while True:
            if path >= 0:
                self.fan_dot(x0, y0, colour, path)
            else:
                self.dot(x0, y0, colour, prio)
                if thick:
                    self.dot(x0, y0 + 1, colour, prio)
            if x0 == x1 and y0 == y1:
                break
            e2 = 2 * err
            if e2 >= dy:
                err += dy
                x0 += sx
            if e2 <= dx:
                err += dx
                y0 += sy

    def count(self, cx0: int, cy0: int, cx1: int, cy1: int) -> int:
        """How many cells in the rectangle already hold dots."""
        return sum(1 for cy in range(max(0, cy0), min(self.rows, cy1))
                   for cx in range(max(0, cx0), min(self.cols, cx1)) if self.bits[cy][cx])


class BtcChart(Widget):
    def __init__(self, **kw) -> None:
        super().__init__(**kw)
        self.view = "1D"
        self.candles: list[list[float]] = []
        self.live: float | None = None
        self.ref: float | None = None          # the level today's change is measured from
        self.kronos: dict | None = None
        self.message = "loading BTC candles"

    def set_data(self, view: str, candles: list[list[float]], live: float | None, ref: float | None,
                 kronos: dict | None, message: str = "") -> None:
        self.view, self.candles, self.live, self.ref, self.kronos, self.message = (
            view, candles, live, ref, kronos, message)
        self.refresh()

    # ------------------------------------------------------------------
    def render(self) -> Text:
        W, H = self.size.width, self.size.height
        out = Text(no_wrap=True, overflow="crop")
        _tf, count = VIEWS[self.view]
        rows = self.candles
        if self.view == "YTD" and rows:
            jan1 = dt.datetime(dt.datetime.now(UTC).year, 1, 1, tzinfo=UTC).timestamp() * 1000
            rows = [r for r in rows if r[0] >= jan1]
        elif count:
            rows = rows[-count:]
        if len(rows) < 2 or W < 24 or H < 6:
            out.append("\n  " + (self.message or "no candles"), style=C.DIM)
            return out

        closes = [r[4] for r in rows]
        if self.live is not None:
            closes[-1] = self.live                  # the forming candle follows the live price
        n = len(closes)
        k = self.kronos if self.view == "1D" else None
        anchor = None
        if k and k.get("paths"):
            anchor = next((i for i, r in enumerate(rows) if r[0] == k["last_candle_ms"]), None)
            if anchor is None:
                k = None
        else:
            k = None
        horizon = C.KRONOS_HORIZON if self.view == "1D" else 0
        x_max = max(1, n - 1 + horizon)

        # ---- vertical range -------------------------------------------------
        lo, hi = min(closes), max(closes)
        if k:
            pts = sorted(v for p in k["paths"] for v in p)
            lo = min(lo, pts[int(len(pts) * 0.01)])
            hi = max(hi, pts[int(len(pts) * 0.99) - 1])
        show_ref = (self.view == "1D" and self.ref is not None
                    and lo - (hi - lo) * 0.6 < self.ref < hi + (hi - lo) * 0.6)
        if show_ref:
            lo, hi = min(lo, self.ref), max(hi, self.ref)
        pad = (hi - lo) * 0.07 or max(1.0, hi * 0.001)
        lo, hi = lo - pad, hi + pad

        ticks = nice_ticks(lo, hi, max(4, (H - 2) // 2 - 1))
        dec = 0 if hi >= 1000 else 2
        labels = {t: f"{t:,.{dec}f}" for t in ticks}
        gutter = max(len(s) for s in labels.values()) + 1
        cols, prows = W - gutter - 1, H - 2          # plot area in cells
        if cols < 10 or prows < 3:
            return out
        cv = Canvas(cols, prows)

        def X(i: float) -> int:
            return int(round(i / x_max * (cv.w - 1)))

        def Y(v: float) -> int:
            return int(round((hi - v) / (hi - lo) * (cv.h - 1)))

        # ---- forecast fan (lowest priority), reference line, history ---------
        if k:
            paths = k["paths"]
            for j, path in enumerate(paths):
                r, g, b = colorsys.hsv_to_rgb((j * 0.618034) % 1.0, 0.78, 1.0)
                colour = "#%02x%02x%02x" % (int(r * 255), int(g * 255), int(b * 255))
                px, py = X(anchor), Y(k["last_close"])
                for step, v in enumerate(path, start=1):
                    qx, qy = X(anchor + step), Y(v)
                    cv.line(px, py, qx, qy, colour, 1, path=j)
                    px, py = qx, qy
        if show_ref:
            ry = Y(self.ref)
            for px in range(0, cv.w):
                if (px // 3) % 2 == 0:
                    cv.dot(px, ry, C.AMBER, 2)
        px, py = X(0), Y(closes[0])
        for i in range(1, n):
            qx, qy = X(i), Y(closes[i])
            cv.line(px, py, qx, qy, C.WHITE, 3, thick=True)
            px, py = qx, qy

        # ---- cell grid, then text laid over it ---------------------------------
        grid: list[list[tuple[str, str]]] = []
        for cy in range(prows):
            line = []
            for cx in range(cols):
                b = cv.bits[cy][cx]
                line.append((chr(0x2800 + b), cv.colour[cy][cx] or C.WHITE) if b else (" ", C.WHITE))
            grid.append(line)

        def put(cx: int, cy: int, text: str, style: str) -> None:
            for i, ch in enumerate(text):
                if 0 <= cy < prows and 0 <= cx + i < cols:
                    grid[cy][cx + i] = (ch, style)

        if self.view == "1D":
            tag = f"KRONOS · {len(k['paths'])} PATHS" if k else (self.message or "KRONOS · waiting for forecast")
            tag = tag[: cols - 2]
            put(cols - len(tag) - 1, prows - 1, tag, C.AMBER)
        if k:
            end = k["median_end"]
            chg = end - k["last_close"]
            body = ["KRONOS PATH", f"Last  {end:,.0f}", f"Chg   {chg:+,.0f} ({chg / k['last_close'] * 100:+.2f}%)"]
            chg_style = C.GREEN if chg > 0 else C.RED if chg < 0 else C.GREY
            inner = max(len(t) for t in body)
            # Find the spot that hides the fewest drawn cells: first with a frame,
            # then (if every framed spot would cover part of a line) without one.
            best = None
            for framed in (True, False):
                bw, bh = (inner + 4, 5) if framed else (inner + 2, 3)
                if bw >= cols - 1 or bh >= prows:
                    continue
                for by in range(0, prows - bh):                 # the bottom row keeps the KRONOS tag
                    for bx in range(0, cols - bw):
                        cost = cv.count(bx, by, bx + bw, by + bh)
                        # prefer the top right corner, as in the reference screen
                        rank = (cost, (cols - bw - bx) + by * 3)
                        if best is None or rank < best[0]:
                            best = (rank, bx, by, bw, bh, framed)
                if best is not None and best[0][0] == 0:
                    break
            if best is not None:
                _rank, bx, by, bw, bh, framed = best
                for i in range(bh):
                    put(bx, by + i, " " * bw, C.WHITE)
                top = 0
                if framed:
                    frame = "#5a5a5a"
                    put(bx, by, "┌" + "─" * (bw - 2) + "┐", frame)
                    put(bx, by + bh - 1, "└" + "─" * (bw - 2) + "┘", frame)
                    for i in range(1, bh - 1):
                        put(bx, by + i, "│", frame)
                        put(bx + bw - 1, by + i, "│", frame)
                    top = 1
                tx = bx + (2 if framed else 1)
                put(tx, by + top, body[0], f"bold {C.WHITE}")
                put(tx, by + top + 1, "Last  ", C.WHITE)
                put(tx + 6, by + top + 1, f"{end:,.0f}", f"bold {C.WHITE}")
                put(tx, by + top + 2, "Chg   ", C.WHITE)
                put(tx + 6, by + top + 2, body[2][6:], chg_style)

        # ---- emit: y labels, axis, plot rows, x axis, x labels ------------------
        label_rows = {min(prows - 1, max(0, Y(t) // 4)): s for t, s in labels.items()}
        axis = "#4a4a4a"
        for cy in range(prows):
            if cy:
                out.append("\n")
            lab = label_rows.get(cy)
            out.append((lab.rjust(gutter - 1) if lab else " " * (gutter - 1)), style=C.AMBER)
            out.append("┤" if lab else "│", style=axis)
            cx = 0
            while cx < cols:
                style = grid[cy][cx][1]
                run = [grid[cy][cx][0]]
                cx2 = cx + 1
                while cx2 < cols and grid[cy][cx2][1] == style:
                    run.append(grid[cy][cx2][0])
                    cx2 += 1
                out.append("".join(run), style=style)
                cx = cx2
        # x axis with tick marks under the labels
        marks: list[tuple[int, str]] = []
        prev = None
        for i, r in enumerate(rows):
            d = dt.datetime.fromtimestamp(r[0] / 1000, UTC)
            if self.view == "1D":
                if d.minute == 0 and d.hour % 2 == 0:
                    marks.append((i, d.strftime("%H:%M")))
            elif self.view in ("5D", "1M"):
                gap = 1 if self.view == "5D" else 7
                if d.hour == 0 and d.minute == 0 and (prev is None or (d.date() - prev).days >= gap):
                    marks.append((i, f"{d.day} {d:%b}"))
                    prev = d.date()
            elif d.day == 1 and d.hour == 0 and (len(rows) < 200 or d.month % 2 == 1):
                marks.append((i, d.strftime("%b")))
        if horizon:
            marks.append((n - 1 + horizon // 2, "NEXT"))
        axis_line = ["─"] * cols
        label_line = [" "] * cols
        last_end = -2
        for i, text in marks:
            cx = X(i) // 2
            start = cx - len(text) // 2
            if start <= last_end + 1 or start < 0 or start + len(text) > cols:
                continue
            if text != "NEXT":
                axis_line[cx] = "┬"
            for j, ch in enumerate(text):
                label_line[start + j] = ch
            last_end = start + len(text) - 1
        out.append("\n" + " " * (gutter - 1), style=axis)
        out.append("└" + "".join(axis_line), style=axis)
        out.append("\n" + " " * gutter + "".join(label_line), style=C.AMBER)
        return out
