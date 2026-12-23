"""Turns Natural Earth country shapes into a grid of terminal cells.

Each cell holds 2 x 2 "pixels" drawn with quadrant block characters, so a
panel of 56 x 14 cells shows a 112 x 28 pixel map.  shapely does the
point-in-country test once per panel size; colouring is then a table lookup.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import shapely
from shapely.geometry import shape

# Visible window (plate carrée): Antarctica and the empty Pacific edge are cut.
LON_MIN, LON_MAX = -168.0, 190.0
LAT_MIN, LAT_MAX = -56.0, 80.0

# quadrant bits: 1 = top-left, 2 = top-right, 4 = bottom-left, 8 = bottom-right
QUADS = " ▘▝▀▖▌▞▛▗▚▐▜▄▙▟█"


class WorldMap:
    def __init__(self, path: Path) -> None:
        feats = json.loads(Path(path).read_text(encoding="utf-8"))["features"]
        self.codes: list[str] = [f["properties"]["a3"] for f in feats]
        self.names: list[str] = [f["properties"]["name"] for f in feats]
        self.geoms = [shape(f["geometry"]) for f in feats]
        self._grids: dict[tuple[int, int], np.ndarray] = {}

    def grid(self, px_w: int, px_h: int) -> np.ndarray:
        """Country index for every pixel (-1 = sea), shape (px_h, px_w)."""
        key = (px_w, px_h)
        if key in self._grids:
            return self._grids[key]
        lon = LON_MIN + (np.arange(px_w) + 0.5) / px_w * (LON_MAX - LON_MIN)
        lat = LAT_MAX - (np.arange(px_h) + 0.5) / px_h * (LAT_MAX - LAT_MIN)
        out = np.full((px_h, px_w), -1, dtype=np.int16)
        # The window runs past 180°E so that the far east of Russia and New
        # Zealand are not split; shapes are tested at lon and lon - 360.
        for shift in (0.0, -360.0):
            lons = lon + shift
            for idx, geom in enumerate(self.geoms):
                minx, miny, maxx, maxy = geom.bounds
                xs = np.where((lons >= minx) & (lons <= maxx))[0]
                ys = np.where((lat >= miny) & (lat <= maxy))[0]
                if xs.size == 0 or ys.size == 0:
                    continue
                gx, gy = np.meshgrid(lons[xs], lat[ys])
                inside = shapely.contains_xy(geom, gx, gy)
                if inside.any():
                    sub = out[np.ix_(ys, xs)]
                    sub[inside] = idx
                    out[np.ix_(ys, xs)] = sub
        self._grids[key] = out
        return out


def cells(grid: np.ndarray, colours: list[tuple[int, int, int]], sea: tuple[int, int, int]):
    """Yield rows of (char, fg, bg) for a pixel grid whose values index `colours` (-1 = sea)."""
    h, w = grid.shape
    rows = []
    for cy in range(0, h - 1, 2):
        row = []
        for cx in range(0, w - 1, 2):
            px = [grid[cy, cx], grid[cy, cx + 1], grid[cy + 1, cx], grid[cy + 1, cx + 1]]
            cols = [sea if p < 0 else colours[p] for p in px]
            distinct = list(dict.fromkeys(cols))
            if len(distinct) == 1:
                row.append((" ", distinct[0], distinct[0]))
                continue
            if len(distinct) > 2:
                # keep the two most common colours, fold the rest into the nearest
                distinct.sort(key=lambda c: -cols.count(c))
                a, b = distinct[0], distinct[1]

                def near(c, a=a, b=b):
                    da = sum((c[i] - a[i]) ** 2 for i in range(3))
                    db = sum((c[i] - b[i]) ** 2 for i in range(3))
                    return a if da <= db else b

                cols = [c if c in (a, b) else near(c) for c in cols]
            else:
                a, b = distinct
            bits = sum(1 << i for i, c in enumerate(cols) if c == a)
            row.append((QUADS[bits], a, b))
        rows.append(row)
    return rows
