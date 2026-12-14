"""KRX trade plan (tick grid, limits, costs), score-weighted sizing, risk checklist."""

from __future__ import annotations

import numpy as np
import pytest

from backtest.engines.korea_equity import krx_tick_size
from kr_pipeline.plan import CostModel, krx_trade_plan
from kr_pipeline.risk import RiskLimits, approve
from kr_pipeline.sizing import score_weights
from tests.kr_pipeline._fixtures import bars_from_closes


def _on_grid(price: float) -> bool:
    return abs(price / krx_tick_size(price) - round(price / krx_tick_size(price))) < 1e-9


def test_plan_prices_are_on_tick_grid_and_ordered():
    closes = np.linspace(48_000, 50_250, 40)
    plan = krx_trade_plan(bars_from_closes("AAA", closes), CostModel())
    for key in ("entry", "stop", "target", "breakeven", "upper_limit", "lower_limit"):
        assert _on_grid(plan[key]), key
    assert plan["lower_limit"] <= plan["stop"] < plan["entry"] < plan["breakeven"] < plan["target"]
    assert plan["target"] <= plan["upper_limit"]


def test_plan_uses_krx_limit_procedure():
    # KRX worked example: base 9,980 -> upper 12,970 / lower 6,990
    closes = [9_900.0] * 30 + [9_980.0]
    plan = krx_trade_plan(bars_from_closes("AAA", closes), CostModel())
    assert plan["upper_limit"] == 12_970
    assert plan["lower_limit"] == 6_990


def test_breakeven_covers_round_trip_costs():
    costs = CostModel(brokerage=0.00015, sell_tax=0.0020)
    plan = krx_trade_plan(bars_from_closes("AAA", [10_000.0] * 30), costs)
    entry, be = plan["entry"], plan["breakeven"]
    assert be * (1 - costs.brokerage - costs.sell_tax) >= entry * (1 + costs.brokerage)


def test_net_reward_risk_is_after_costs():
    closes = np.linspace(9_000, 10_000, 40)
    plan = krx_trade_plan(bars_from_closes("AAA", closes), CostModel())
    gross = (plan["target"] - plan["entry"]) / (plan["entry"] - plan["stop"])
    assert plan["net_rr"] < gross


def test_limit_locked_close_is_flagged():
    closes = [10_000.0] * 30 + [13_000.0]  # +30% from 10,000 = locked at upper limit
    plan = krx_trade_plan(bars_from_closes("AAA", closes), CostModel())
    assert plan["limit_locked"] is True


def test_score_weights_proportional_capped_and_cash_reserved():
    weights = score_weights({"A": 90, "B": 80, "C": 70, "D": 60, "E": 50, "F": 40}, top_n=5, invest=0.8, cap=0.2)
    assert set(weights) == {"A", "B", "C", "D", "E"}
    assert sum(weights.values()) == pytest.approx(0.8)
    assert max(weights.values()) <= 0.2 + 1e-12
    assert weights["A"] >= weights["E"]


def test_score_weights_with_few_names_leaves_more_cash():
    weights = score_weights({"A": 90, "B": 10}, top_n=5, invest=0.8, cap=0.2)
    assert weights == {"A": pytest.approx(0.2), "B": pytest.approx(0.2)}


def test_risk_rejects_kosdaq_concentration():
    weights = {"A": 0.2, "B": 0.2, "C": 0.2, "D": 0.1, "E": 0.1}
    markets = {"A": "KOSDAQ", "B": "KOSDAQ", "C": "KOSDAQ", "D": "KOSPI", "E": "KOSPI"}
    result = approve(weights, markets, market_gate_ok=True, avg_values={k: 5e9 for k in weights}, limits=RiskLimits())
    assert result["approved"] is False
    assert any(c["name"] == "kosdaq_weight" and not c["passed"] for c in result["checks"])


def test_risk_rejects_when_market_gate_blocks():
    result = approve({"A": 0.2}, {"A": "KOSPI"}, market_gate_ok=False, avg_values={"A": 5e9}, limits=RiskLimits())
    assert result["approved"] is False


def test_risk_rejects_illiquid_name():
    result = approve({"A": 0.2}, {"A": "KOSPI"}, market_gate_ok=True, avg_values={"A": 1e8}, limits=RiskLimits())
    assert result["approved"] is False


def test_risk_approves_clean_book():
    weights = {"A": 0.2, "B": 0.2, "C": 0.2, "D": 0.2}
    markets = {"A": "KOSPI", "B": "KOSPI", "C": "KOSDAQ", "D": "KOSPI"}
    result = approve(weights, markets, market_gate_ok=True, avg_values={k: 5e9 for k in weights}, limits=RiskLimits())
    assert result["approved"] is True
    assert len(result["checks"]) == 5
