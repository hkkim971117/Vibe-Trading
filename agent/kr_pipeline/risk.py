"""Risk-manager checklist: every check must pass before anything may be ordered."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RiskLimits:
    max_weight: float = 0.20
    max_kosdaq_weight: float = 0.40
    min_avg_value: float = 1_000_000_000.0  # 20-day average 거래대금, KRW (10억)
    max_positions: int = 10


def approve(
    weights: dict[str, float],
    markets: dict[str, str],
    market_gate_ok: bool,
    avg_values: dict[str, float],
    limits: RiskLimits = RiskLimits(),
) -> dict:
    """Run the five checks and return ``{approved, checks}``."""
    kosdaq = sum(w for t, w in weights.items() if markets.get(t) == "KOSDAQ")
    thin = sorted(t for t in weights if avg_values.get(t, 0.0) < limits.min_avg_value)
    heaviest = max(weights.values(), default=0.0)
    checks = [
        {
            "name": "market_gate",
            "passed": bool(market_gate_ok),
            "detail": "시장 게이트 통과" if market_gate_ok else "시장 위험으로 차단",
        },
        {
            "name": "max_weight",
            "passed": heaviest <= limits.max_weight + 1e-9,
            "detail": f"최대 종목 비중 {heaviest:.1%} (한도 {limits.max_weight:.0%})",
        },
        {
            "name": "kosdaq_weight",
            "passed": kosdaq <= limits.max_kosdaq_weight + 1e-9,
            "detail": f"코스닥 비중 {kosdaq:.1%} (한도 {limits.max_kosdaq_weight:.0%})",
        },
        {
            "name": "liquidity",
            "passed": not thin,
            "detail": "유동성 부족: " + ", ".join(thin) if thin else "20일 평균 거래대금 충족",
        },
        {
            "name": "position_count",
            "passed": 1 <= len(weights) <= limits.max_positions,
            "detail": f"종목 수 {len(weights)} (1~{limits.max_positions})",
        },
    ]
    return {"approved": all(c["passed"] for c in checks), "checks": checks}
