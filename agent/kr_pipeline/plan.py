"""KRX trade plan: tick grid, +/-30% limits, costs, stop / target / breakeven.

Reuses the tick and limit arithmetic of ``backtest.engines.korea_equity`` so
the plan and the backtester can never disagree about a price.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from backtest.engines.korea_equity import krx_price_limits, krx_round_down, krx_round_up

PRICE_LIMIT = 0.30


@dataclass(frozen=True)
class CostModel:
    """Per-side brokerage plus sell-side transaction tax (2026 rate: 0.20%)."""

    brokerage: float = 0.00015
    sell_tax: float = 0.0020

    @property
    def buy_factor(self) -> float:
        return 1.0 + self.brokerage

    @property
    def sell_factor(self) -> float:
        return 1.0 - self.brokerage - self.sell_tax


def _atr(df: pd.DataFrame, n: int = 14) -> float:
    prev_close = df["close"].shift(1)
    tr = pd.concat(
        [df["high"] - df["low"], (df["high"] - prev_close).abs(), (df["low"] - prev_close).abs()], axis=1
    ).max(axis=1)
    return float(tr.tail(n).mean())


def krx_trade_plan(
    bars: pd.DataFrame, costs: CostModel = CostModel(), atr_mult: float = 1.5, reward_mult: float = 2.0
) -> dict:
    """Build a next-session plan for buying at the last close.

    Returns:
        Dict with ``entry, stop, target, breakeven, upper_limit, lower_limit``
        (all on the KRX tick grid, KRW), ``atr``, ``net_rr`` (reward/risk after
        brokerage and tax) and ``limit_locked`` (closed at today's limit).
    """
    df = bars.sort_values("date").reset_index(drop=True)
    entry = krx_round_down(float(df["close"].iloc[-1]))
    atr = _atr(df)
    upper, lower = krx_price_limits(entry, PRICE_LIMIT)

    stop = max(krx_round_down(entry - atr_mult * atr), lower)
    if stop >= entry:
        stop = krx_round_down(entry - 1)
    target = min(krx_round_up(entry + reward_mult * (entry - stop)), upper)
    breakeven = krx_round_up(entry * costs.buy_factor / costs.sell_factor)

    cost_in = entry * costs.buy_factor
    risk = cost_in - stop * costs.sell_factor
    reward = target * costs.sell_factor - cost_in
    net_rr = reward / risk if risk > 0 else 0.0

    locked = False
    if len(df) >= 2:
        prev = krx_round_down(float(df["close"].iloc[-2]))
        today_upper, today_lower = krx_price_limits(prev, PRICE_LIMIT)
        locked = entry >= today_upper or entry <= today_lower

    return {
        "entry": entry,
        "stop": stop,
        "target": target,
        "breakeven": breakeven,
        "upper_limit": upper,
        "lower_limit": lower,
        "atr": round(atr, 1),
        "net_rr": round(net_rr, 2),
        "limit_locked": bool(locked),
    }
