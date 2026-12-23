"""BTC forecast paths from Kronos (github.com/shiyu-coder/Kronos).

Runs as its own process so the model never slows the screen down.  Every time
a five-minute candle closes it takes the last KRONOS_LOOKBACK closed candles,
samples KRONOS_PATHS separate futures of KRONOS_HORIZON candles, and writes
them to cache/kronos_btc.json for the screen to draw.

    python -m desk.kronos_worker          # loop forever
    python -m desk.kronos_worker --once   # one forecast, then exit

How the paths are separate: Kronos averages `sample_count` samples inside one
series, so instead the same series is passed KRONOS_PATHS times to its public
`predict_batch` with sample_count=1.  Each copy is sampled on its own.
"""

from __future__ import annotations

import json
import os
import sys
import time
import warnings

warnings.filterwarnings("ignore")
# Download the model files over plain HTTPS: it needs only huggingface.co and
# its CDN, where the newer "Xet" transfer needs extra hosts some networks block.
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")

from desk import config as C  # noqa: E402


def log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} kronos: {msg}", file=sys.stderr, flush=True)


_STATUS_FILE = C.KRONOS_FILE.with_suffix(".status.json")
_last_status: dict = {}


def _replace(tmp, target) -> bool:
    """Move a finished file into place.  On Windows this fails while the screen
    happens to be reading the target, so try a few times instead of giving up."""
    for _ in range(20):
        try:
            os.replace(tmp, target)
            return True
        except OSError:
            time.sleep(0.1)
    return False


def write_status(**kw) -> None:
    """State for the screen to show; `at` doubles as a heartbeat."""
    global _last_status
    if kw:
        _last_status = kw
    try:
        C.CACHE_DIR.mkdir(exist_ok=True)
        tmp = C.KRONOS_FILE.with_suffix(f".status.{os.getpid()}.tmp")
        tmp.write_text(json.dumps({"at": time.time(), "pid": os.getpid(), **_last_status}), encoding="utf-8")
        _replace(tmp, _STATUS_FILE)
    except OSError:
        pass                                   # a missed heartbeat is harmless


def another_worker_alive() -> bool:
    try:
        st = json.loads(_STATUS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return st.get("pid") != os.getpid() and time.time() - st.get("at", 0) < 45 and st.get("state") != "error"


def exit_when_parent_goes() -> None:
    """The screen starts this worker with a pipe on stdin; when the screen
    closes, the pipe closes and the worker stops instead of lingering."""
    import threading

    def watch() -> None:
        try:
            sys.stdin.read()
        except Exception:
            pass
        os._exit(0)

    if sys.stdin is not None and not sys.stdin.isatty():
        threading.Thread(target=watch, daemon=True).start()


def load_model():
    if not (C.KRONOS_DIR / "model" / "kronos.py").exists():
        raise RuntimeError(f"Kronos code not found in {C.KRONOS_DIR} (run setup, it clones the repo there)")
    sys.path.insert(0, str(C.KRONOS_DIR))
    import torch
    from model import Kronos, KronosPredictor, KronosTokenizer

    torch.set_num_threads(max(1, (os.cpu_count() or 2) - 1))
    tokenizer = KronosTokenizer.from_pretrained(C.KRONOS_TOKENIZER)
    model = Kronos.from_pretrained(C.KRONOS_MODEL)
    tokenizer.eval()
    model.eval()
    predictor = KronosPredictor(model, tokenizer, max_context=512)
    return predictor, str(predictor.device)


def _exchange_name() -> str:
    from desk import feeds

    return feeds.crypto_exchange()[0] or "?"


def _inputs(predictor, rows):
    """The arrays Kronos's predict() builds from a candle table (same normalisation)."""
    import numpy as np
    import pandas as pd
    import torch
    from model.kronos import calc_time_stamps

    step_ms = rows[-1][0] - rows[-2][0]
    df = pd.DataFrame(rows, columns=["ms", "open", "high", "low", "close", "volume"])
    x_df = df[["open", "high", "low", "close", "volume"]].astype("float32")
    x_ts = pd.Series(pd.to_datetime(df["ms"], unit="ms"))
    y_ts = pd.Series(pd.to_datetime([rows[-1][0] + step_ms * (i + 1) for i in range(C.KRONOS_HORIZON)], unit="ms"))
    full = x_df.copy()
    full["amount"] = full["volume"] * full[["open", "high", "low", "close"]].mean(axis=1)
    x = full.to_numpy(dtype=np.float32)
    mean, std = x.mean(axis=0), x.std(axis=0)
    x_norm = np.clip((x - mean) / (std + 1e-5), -predictor.clip, predictor.clip)
    dev = predictor.device
    tensors = (torch.from_numpy(x_norm[None]).to(dev),
               torch.from_numpy(calc_time_stamps(x_ts).to_numpy(dtype=np.float32)[None]).to(dev),
               torch.from_numpy(calc_time_stamps(y_ts).to_numpy(dtype=np.float32)[None]).to(dev))
    return x_df, x_ts, y_ts, mean, std, step_ms, tensors


def check_fast_path(predictor, candles) -> tuple[bool, str]:
    """Is the cached sampling loop identical to Kronos's own on this model?"""
    rows = candles[-C.KRONOS_LOOKBACK:]
    if len(rows) + C.KRONOS_HORIZON > predictor.max_context:
        return False, "history + horizon exceeds the model window"
    try:
        from desk import kronos_fast

        *_rest, tensors = _inputs(predictor, rows)
        ok, worst = kronos_fast.self_check(predictor.model, predictor.tokenizer, *tensors)
        return ok, f"largest logit difference {worst:.2e}"
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"[:200]


def forecast(predictor, candles: list[list[float]], fast: bool = False) -> dict:
    """candles: closed five-minute candles [[ms, o, h, l, c, v], ...], oldest first."""
    import numpy as np

    rows = candles[-C.KRONOS_LOOKBACK:]
    if len(rows) < C.KRONOS_LOOKBACK:
        raise RuntimeError(f"need {C.KRONOS_LOOKBACK} closed candles, have {len(rows)}")
    x_df, x_ts, y_ts, mean, std, step_ms, tensors = _inputs(predictor, rows)
    n = C.KRONOS_PATHS
    t0 = time.time()
    if fast:
        from desk import kronos_fast

        z, _tokens = kronos_fast.sample_paths(predictor.model, predictor.tokenizer, *tensors, n_paths=n,
                                              pred_len=C.KRONOS_HORIZON, clip=predictor.clip, T=1.0, top_p=0.9)
        paths = z[:, :, 3].cpu().numpy().astype("float64") * (std[3] + 1e-5) + mean[3]     # close column
    else:
        preds = predictor.predict_batch([x_df] * n, [x_ts] * n, [y_ts] * n, pred_len=C.KRONOS_HORIZON,
                                        T=1.0, top_p=0.9, sample_count=1, verbose=False)
        paths = np.stack([p["close"].to_numpy(dtype="float64") for p in preds])            # (paths, horizon)
    last = float(rows[-1][4])
    ends = paths[:, -1]
    return {
        "generated_at": time.time(),
        "seconds": round(time.time() - t0, 1),
        "sampler": "cached loop (checked against Kronos)" if fast else "Kronos predict_batch",
        "model": C.KRONOS_MODEL,
        "pair": C.BTC_PAIR,
        "exchange": _exchange_name(),
        "lookback": len(rows),
        "horizon": C.KRONOS_HORIZON,
        "step_ms": step_ms,
        "last_candle_ms": rows[-1][0],
        "last_close": last,
        "median_end": float(np.median(ends)),
        "p10_end": float(np.percentile(ends, 10)),
        "p90_end": float(np.percentile(ends, 90)),
        "share_up": float((ends > last).mean()),
        "paths": [[round(float(v), 2) for v in p] for p in paths],
    }


def main() -> int:
    once = "--once" in sys.argv
    for stream in (sys.stdout, sys.stderr):    # Windows consoles and logs are not UTF-8 by default
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    from desk import feeds

    if not once:
        if another_worker_alive():
            log("another forecast worker is already running; leaving it to it")
            return 0
        exit_when_parent_goes()
    write_status(state="loading", note="loading Kronos model")
    try:
        predictor, device = load_model()
    except Exception as exc:
        write_status(state="error", note=f"{type(exc).__name__}: {exc}"[:300])
        log(f"cannot load model: {exc}")
        return 1
    log(f"model loaded on {device}")
    last_done = None
    fast = None                                 # decided on the first set of candles
    while True:
        try:
            candles = feeds.crypto_ohlcv(C.BTC_PAIR, C.KRONOS_TIMEFRAME, C.KRONOS_LOOKBACK + 20)
            closed = candles[:-1]               # the last row is still forming
            if fast is None and "--slow" in sys.argv:
                fast = False
            if fast is None and closed:
                fast, why = check_fast_path(predictor, closed)
                log(("cached loop matches Kronos: " if fast else "using Kronos's own loop: ") + why)
            if closed and closed[-1][0] != last_done:
                write_status(state="running", note="sampling paths", device=device)
                result = forecast(predictor, closed, fast=bool(fast))
                result["device"] = device
                tmp = C.KRONOS_FILE.with_suffix(".tmp")
                tmp.write_text(json.dumps(result), encoding="utf-8")
                if not _replace(tmp, C.KRONOS_FILE):
                    raise OSError("could not write the forecast file")
                last_done = closed[-1][0]
                write_status(state="ok", note=f"{len(result['paths'])} paths in {result['seconds']}s", device=device)
                log(f"{len(result['paths'])} paths x {result['horizon']} in {result['seconds']}s, "
                    f"last {result['last_close']:.0f} median end {result['median_end']:.0f}")
        except Exception as exc:
            write_status(state="error", note=f"{type(exc).__name__}: {exc}"[:300])
            log(f"error: {exc}")
            if once:
                return 1
        if once:
            return 0
        # sleep until a few seconds after the next five-minute boundary,
        # touching the status file so the screen knows the worker is alive
        wake = time.time() + (max(5.0, 300 - (time.time() % 300) + 4) if last_done else 20)
        while time.time() < wake:
            time.sleep(min(10.0, max(0.5, wake - time.time())))
            write_status()


if __name__ == "__main__":
    sys.exit(main())
