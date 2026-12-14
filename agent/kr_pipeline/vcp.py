"""Volatility Contraction Pattern score, four components x 25 points.

Mirrors the VCP screener idea (near the high, steady uptrend, shrinking
pullbacks, drying volume) on KRX daily bars. Total is 0-100; the pipeline's
default pass mark is 60.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

MIN_BARS = 200


def _linear(x: float, full_at: float, zero_at: float) -> float:
    """25 when x reaches ``full_at``, 0 at ``zero_at``, linear between."""
    if full_at == zero_at:
        return 0.0
    frac = (x - zero_at) / (full_at - zero_at)
    return float(25.0 * min(max(frac, 0.0), 1.0))


def _near_high(df: pd.DataFrame) -> float:
    high_52w = df["high"].tail(252).max()
    below = 1.0 - df["close"].iloc[-1] / high_52w
    return _linear(below, full_at=0.05, zero_at=0.25)


def _trend(df: pd.DataFrame) -> float:
    close = df["close"]
    ma50, ma150, ma200 = (close.rolling(n).mean() for n in (50, 150, 200))
    last = close.iloc[-1]
    low_52w = df["low"].tail(252).min()
    checks = [
        last > ma50.iloc[-1],
        ma50.iloc[-1] > ma150.iloc[-1],
        ma150.iloc[-1] > ma200.iloc[-1],
        ma200.iloc[-1] > ma200.iloc[-21] if len(ma200.dropna()) > 21 else False,
        last >= 1.3 * low_52w,
    ]
    return 5.0 * sum(bool(c) for c in checks)


def _contraction(df: pd.DataFrame) -> float:
    tail = df.tail(60)
    depths = []
    size = len(tail) // 3
    for k in range(3):
        chunk = tail.iloc[k * size : (k + 1) * size if k < 2 else len(tail)]
        hi, lo = chunk["high"].max(), chunk["low"].min()
        depths.append((hi - lo) / hi if hi > 0 else 0.0)
    d1, d2, d3 = depths
    return 10.0 * (d2 < d1) + 10.0 * (d3 < d2) + 5.0 * (d3 <= 0.08)


def _volume_dryup(df: pd.DataFrame) -> float:
    vol = df["volume"]
    base = vol.tail(50).mean()
    if not base or np.isnan(base):
        return 0.0
    ratio = vol.tail(10).mean() / base
    return _linear(ratio, full_at=0.5, zero_at=1.0)


def vcp_score(bars: pd.DataFrame) -> dict | None:
    """Score one ticker's daily bars; ``None`` when history is too short."""
    df = bars.sort_values("date").reset_index(drop=True)
    if len(df) < MIN_BARS:
        return None
    components = {
        "near_high": round(_near_high(df), 1),
        "trend": round(_trend(df), 1),
        "contraction": round(_contraction(df), 1),
        "volume_dryup": round(_volume_dryup(df), 1),
    }
    return {"score": round(sum(components.values()), 1), "components": components}
