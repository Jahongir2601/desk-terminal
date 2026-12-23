"""OpenBB runs in this helper process so that its slow import (and anything it
prints) never touches the screen.  Protocol: one JSON object per line on
stdin, one JSON object per line on stdout.

    {"id": 1, "op": "history", "symbol": "NVDA", "start": "2023-12-01"}
    {"id": 2, "op": "fred", "series": "DGS10"}
    {"id": 3, "op": "quote", "symbols": ["NVDA", "TSLA"]}
"""

from __future__ import annotations

import json
import math
import os
import sys
import warnings

warnings.filterwarnings("ignore")

# Keep the protocol channel clean: everything else that prints goes to stderr.
# Encodings are set explicitly because Windows pipes and logs are not UTF-8 by default.
for _stream, _kw in ((sys.stdout, {"encoding": "utf-8"}), (sys.stderr, {"errors": "replace"})):
    try:
        _stream.reconfigure(**_kw)
    except (AttributeError, ValueError):
        pass
_OUT = sys.stdout
sys.stdout = sys.stderr


def _send(obj: dict) -> None:
    _OUT.write(json.dumps(obj, default=str) + "\n")
    _OUT.flush()


def _scrub(text: str) -> str:
    """Never let a key travel in an error message."""
    key = os.environ.get("FRED_API_KEY")
    if key:
        text = text.replace(key, "***")
    return text[:400]


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) or math.isinf(f) else f


def main() -> None:
    from desk import load_env

    load_env()
    try:
        from openbb import obb  # slow: several seconds, longer on the very first run
        import importlib.metadata as md

        obb.user.preferences.output_type = "dataframe"
        key = os.environ.get("FRED_API_KEY")
        if key:
            obb.user.credentials.fred_api_key = key
        _send({"ready": True, "openbb": md.version("openbb"), "fred_key": bool(key)})
    except Exception as exc:  # pragma: no cover - reported to the parent
        _send({"ready": False, "error": _scrub(f"{type(exc).__name__}: {exc}")})
        return

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except ValueError:
            continue
        rid = req.get("id")
        try:
            op = req.get("op")
            if op == "history":
                sym = req["symbol"]
                router = obb.yfinance.index.price if sym.startswith("^") else obb.yfinance.equity.price
                df = router.historical(sym, start_date=req["start"], interval=req.get("interval", "1d"))
                rows = []
                for idx, r in df.iterrows():
                    c = _num(r.get("close"))
                    if c is None:
                        continue  # Yahoo sometimes returns a half-filled last row
                    rows.append([str(idx)[:10], _num(r.get("open")) or c, _num(r.get("high")) or c,
                                 _num(r.get("low")) or c, c, _num(r.get("volume")) or 0.0])
                _send({"id": rid, "ok": True, "rows": rows, "source": "OpenBB yfinance historical"})
            elif op == "fred":
                df = obb.fred.economy.fred_series(req["series"], limit=req.get("limit", 10))
                col = req["series"] if req["series"] in df.columns else df.columns[-1]
                rows = [[str(idx)[:10], _num(v)] for idx, v in df[col].items() if _num(v) is not None]
                rows.sort()
                _send({"id": rid, "ok": True, "rows": rows, "source": "OpenBB fred_series"})
            elif op == "quote":
                df = obb.yfinance.equity.price.quote(",".join(req["symbols"]))
                rows = {}
                for _, r in df.iterrows():
                    rows[r["symbol"]] = {"last": _num(r.get("last_price")), "prev": _num(r.get("prev_close")),
                                         "name": r.get("name") if isinstance(r.get("name"), str) else None}
                _send({"id": rid, "ok": True, "rows": rows, "source": "OpenBB yfinance quote"})
            elif op == "ping":
                _send({"id": rid, "ok": True})
            else:
                _send({"id": rid, "ok": False, "error": f"unknown op {op!r}"})
        except Exception as exc:
            _send({"id": rid, "ok": False, "error": _scrub(f"{type(exc).__name__}: {exc}")})


if __name__ == "__main__":
    main()
