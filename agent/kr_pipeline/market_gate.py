"""Market environment gate: breadth, distribution days, follow-through, top risk.

KRX index series carry no volume, so distribution days and the follow-through
check run on ETF proxies (KODEX 200 for KOSPI, KODEX KOSDAQ150 for KOSDAQ).
Breadth is computed directly from the KRX universe.
"""

from __future__ import annotations

import pandas as pd


def breadth(bars: pd.DataFrame) -> dict:
    """Share of names above their 50d / 200d averages and up over 20 days."""
    above50 = above200 = up20 = highs = lows = total = 0
    for _, df in bars.groupby("ticker"):
        df = df.sort_values("date")
        if len(df) < 50:
            continue
        close = df["close"]
        last = close.iloc[-1]
        total += 1
        above50 += last > close.tail(50).mean()
        above200 += len(df) >= 200 and last > close.tail(200).mean()
        up20 += len(df) > 20 and last > close.iloc[-21]
        highs += last >= df["high"].tail(252).max() * 0.99
        lows += last <= df["low"].tail(252).min() * 1.01
    if not total:
        return {
            "names": 0,
            "pct_above_50d": 0.0,
            "pct_above_200d": 0.0,
            "pct_up_20d": 0.0,
            "new_highs": 0,
            "new_lows": 0,
            "score": 0.0,
        }
    p50, p200, p20 = (round(100.0 * x / total, 1) for x in (above50, above200, up20))
    return {
        "names": total,
        "pct_above_50d": p50,
        "pct_above_200d": p200,
        "pct_up_20d": p20,
        "new_highs": int(highs),
        "new_lows": int(lows),
        "score": round(0.4 * p50 + 0.3 * p200 + 0.3 * p20, 1),
    }


def distribution_days(proxy: pd.DataFrame, lookback: int = 25, min_drop: float = 0.002) -> int:
    """Down >= 0.2% on volume above the prior session, within ``lookback`` bars."""
    df = proxy.sort_values("date").tail(lookback + 1).reset_index(drop=True)
    chg = df["close"].pct_change()
    heavier = df["volume"] > df["volume"].shift(1)
    return int(((chg <= -min_drop) & heavier).sum())


def follow_through(proxy: pd.DataFrame, correction: float = 0.08, min_gain: float = 0.015) -> dict:
    """Has a corrected market printed a follow-through day after its low?"""
    df = proxy.sort_values("date").tail(252).reset_index(drop=True)
    if len(df) < 30:
        return {"status": "insufficient_data"}
    peak = df["high"].max()
    last = df["close"].iloc[-1]
    drawdown = 1.0 - df["low"].min() / peak
    if drawdown < correction:
        return {"status": "no_correction", "drawdown_pct": round(100 * drawdown, 1)}
    low_idx = int(df["low"].tail(60).idxmin())
    after = df.iloc[low_idx:].reset_index(drop=True)
    rally_day = len(after) - 1
    chg = after["close"].pct_change()
    heavier = after["volume"] > after["volume"].shift(1)
    ftd = [i for i in range(4, min(13, len(after))) if chg.iloc[i] >= min_gain and heavier.iloc[i]]
    if ftd:
        status = "confirmed"
    elif last > after["low"].iloc[0]:
        status = "rally_attempt"
    else:
        status = "downtrend"
    return {
        "status": status,
        "drawdown_pct": round(100 * drawdown, 1),
        "rally_day": rally_day,
        "bounce_pct": round(100 * (last / after["low"].iloc[0] - 1), 1),
    }


def _risk_level(score: float) -> str:
    if score < 40:
        return "low"
    if score < 60:
        return "moderate"
    if score < 75:
        return "high"
    return "critical"


def evaluate_gate(bars: pd.DataFrame, proxies: dict[str, pd.DataFrame], mode: str = "annotate") -> dict:
    """Score the market and decide whether screening may continue.

    Args:
        mode: ``annotate`` attaches the scores and never blocks; ``block``
            stops the funnel when top risk is ``high`` or ``critical``.
    """
    if mode not in ("annotate", "block"):
        raise ValueError(f"mode must be 'annotate' or 'block', got {mode!r}")
    b = breadth(bars)
    dist = {k: distribution_days(v) for k, v in proxies.items() if len(v)}
    ftd = {k: follow_through(v) for k, v in proxies.items() if len(v)}
    below50 = [k for k, v in proxies.items() if len(v) >= 50 and v["close"].iloc[-1] < v["close"].tail(50).mean()]

    dist_part = min(5.0 * max(dist.values(), default=0), 30.0)
    breadth_part = 0.4 * (100.0 - b["score"])
    ma_part = 30.0 * len(below50) / len(proxies) if proxies else 0.0
    top_risk = round(dist_part + breadth_part + ma_part, 1)
    level = _risk_level(top_risk)
    return {
        "mode": mode,
        "breadth": b,
        "distribution_days": dist,
        "follow_through": ftd,
        "proxies_below_50d": below50,
        "top_risk": top_risk,
        "risk_level": level,
        "blocked": mode == "block" and level in ("high", "critical"),
    }
