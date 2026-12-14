"""Run the KRX funnel end to end and write the daily report."""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import pandas as pd

from kr_pipeline.disclosures import filter_negative_disclosures
from kr_pipeline.flows import filter_by_flow_streak, net_buy_streaks
from kr_pipeline.market_gate import evaluate_gate
from kr_pipeline.plan import CostModel, krx_trade_plan
from kr_pipeline.risk import RiskLimits, approve
from kr_pipeline.sizing import score_weights
from kr_pipeline.snapshot import MarketSnapshot
from kr_pipeline.vcp import vcp_score


@dataclass
class PipelineConfig:
    gate_mode: str = "annotate"  # annotate | block
    flow_mode: str = "either"  # either | both
    flow_min_days: int = 4
    disclosure_window_days: int = 10
    vcp_min_score: float = 60.0
    min_net_rr: float = 1.5
    top_n: int = 5
    invest: float = 0.8
    max_weight: float = 0.20
    max_kosdaq_weight: float = 0.40
    min_avg_value: float = 1_000_000_000.0
    max_price: float | None = None  # skip names whose entry price is above this (small accounts)
    costs: CostModel = field(default_factory=CostModel)


def _avg_values(snapshot: MarketSnapshot, tickers: list[str], days: int = 20) -> dict[str, float]:
    recent = snapshot.bars[snapshot.bars["ticker"].isin(tickers)].groupby("ticker").tail(days)
    return recent.groupby("ticker")["value"].mean().to_dict()


def run_pipeline(snapshot: MarketSnapshot, config: PipelineConfig = PipelineConfig()) -> dict:
    """Screen ``snapshot`` and return stages, candidates, weights and approval.

    No orders are placed here; ``orders_sent`` is always 0.
    """
    stages: list[dict] = []
    names, markets = snapshot.name_of(), snapshot.market_of()

    tickers = sorted(snapshot.universe["ticker"])
    stages.append({"stage": "universe", "count": len(tickers)})

    gate = evaluate_gate(snapshot.bars, snapshot.index_proxies, mode=config.gate_mode)
    if gate["blocked"]:
        tickers = []
    stages.append({"stage": "market_gate", "count": len(tickers)})

    tickers = filter_by_flow_streak(tickers, snapshot.flows, mode=config.flow_mode, min_days=config.flow_min_days)
    stages.append({"stage": "flows", "count": len(tickers)})

    tickers, disclosure_tags = filter_negative_disclosures(
        tickers, snapshot.disclosures, snapshot.as_of, window_days=config.disclosure_window_days
    )
    stages.append({"stage": "disclosures", "count": len(tickers)})

    vcp: dict[str, dict] = {}
    for t in tickers:
        result = vcp_score(snapshot.bars_for(t))
        if result and result["score"] >= config.vcp_min_score:
            vcp[t] = result
    tickers = [t for t in tickers if t in vcp]
    stages.append({"stage": "vcp", "count": len(tickers)})

    plans: dict[str, dict] = {}
    for t in tickers:
        plan = krx_trade_plan(snapshot.bars_for(t), config.costs)
        too_expensive = config.max_price is not None and plan["entry"] > config.max_price
        if plan["net_rr"] >= config.min_net_rr and not plan["limit_locked"] and not too_expensive:
            plans[t] = plan
    tickers = [t for t in tickers if t in plans]
    stages.append({"stage": "plan", "count": len(tickers)})

    liquidity = _avg_values(snapshot, tickers)
    tickers = [t for t in tickers if liquidity.get(t, 0.0) >= config.min_avg_value]
    stages.append({"stage": "liquidity", "count": len(tickers)})

    weights = score_weights(
        {t: vcp[t]["score"] for t in tickers}, top_n=config.top_n, invest=config.invest, cap=config.max_weight
    )
    stages.append({"stage": "sizing", "count": len(weights)})

    avg_values = _avg_values(snapshot, list(weights))
    approval = approve(
        weights,
        markets,
        market_gate_ok=not gate["blocked"],
        avg_values=avg_values,
        limits=RiskLimits(
            max_weight=config.max_weight,
            max_kosdaq_weight=config.max_kosdaq_weight,
            min_avg_value=config.min_avg_value,
        ),
    )

    streaks = net_buy_streaks(snapshot.flows)
    candidates = []
    for t in tickers:
        row = streaks.loc[t] if t in streaks.index else None
        candidates.append(
            {
                "ticker": t,
                "name": names.get(t, ""),
                "market": markets.get(t, ""),
                "vcp": vcp[t],
                "plan": plans[t],
                "weight": round(weights.get(t, 0.0), 4),
                "foreign_streak": int(row["foreign_streak"]) if row is not None else 0,
                "institution_streak": int(row["institution_streak"]) if row is not None else 0,
                "disclosures": disclosure_tags.get(t, {}),
                "avg_value_20d": round(float(avg_values.get(t, 0.0))),
            }
        )
    candidates.sort(key=lambda c: (-c["weight"], -c["vcp"]["score"], c["ticker"]))

    cfg = asdict(config)
    return {
        "as_of": snapshot.as_of.strftime("%Y-%m-%d"),
        "generated_at": int(time.time()),
        "config": cfg,
        "market_gate": gate,
        "stages": stages,
        "candidates": candidates,
        "weights": {t: round(w, 4) for t, w in weights.items()},
        "cash": round(1.0 - sum(weights.values()), 4),
        "approval": approval,
        "notes": list(snapshot.notes),
        "orders_sent": 0,
    }


_STAGE_KO = {
    "universe": "종목 가져오기",
    "market_gate": "시장 게이트",
    "flows": "수급 연속",
    "disclosures": "공시 분류",
    "vcp": "VCP 차트",
    "plan": "KRX 계획표",
    "liquidity": "거래대금",
    "sizing": "비중",
}


def _markdown(result: dict) -> str:
    g = result["market_gate"]
    b = g["breadth"]
    lines = [
        f"# 국내장 후보 리포트 {result['as_of']}",
        "",
        f"시장 게이트: 천장 위험 {g['top_risk']} ({g['risk_level']}), 시장폭 점수 {b['score']}, "
        f"모드 {g['mode']}{', 차단됨' if g['blocked'] else ''}",
        "",
        "| 단계 | 종목 수 |",
        "| --- | --- |",
    ]
    lines += [f"| {_STAGE_KO.get(s['stage'], s['stage'])} | {s['count']:,} |" for s in result["stages"]]
    lines += ["", "## 후보", ""]
    if result["candidates"]:
        lines += [
            "| 종목 | 시장 | 비중 | VCP | 진입 | 손절 | 목표 | 본전 | 순손익비 | 외국인/기관 연속 |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
        for c in result["candidates"]:
            p = c["plan"]
            lines.append(
                f"| {c['name']} ({c['ticker']}) | {c['market']} | {c['weight']:.1%} | {c['vcp']['score']} | "
                f"{p['entry']:,.0f} | {p['stop']:,.0f} | {p['target']:,.0f} | {p['breakeven']:,.0f} | "
                f"{p['net_rr']} | {c['foreign_streak']}/{c['institution_streak']}일 |"
            )
    else:
        lines.append("오늘은 후보가 없습니다.")
    if result.get("notes"):
        lines += ["", "## 데이터 메모", ""] + [f"- {n}" for n in result["notes"]]
    lines += ["", f"현금 비중: {result['cash']:.1%}", "", "## 리스크 승인", ""]
    lines += [f"- {'통과' if c['passed'] else '실패'}: {c['detail']}" for c in result["approval"]["checks"]]
    lines += [
        "",
        f"승인: {'예' if result['approval']['approved'] else '아니오'}",
        "",
        "주문: 이 리포트는 주문을 보내지 않습니다. 주문은 승인된 리포트만, 모의투자 계좌로, 사람이 확인한 뒤에 나갑니다.",
        "",
        "교육·연구용 결과이며 투자 권유가 아닙니다.",
        "",
    ]
    return "\n".join(lines)


def _json_default(obj):
    if isinstance(obj, (pd.Timestamp,)):
        return obj.strftime("%Y-%m-%d")
    if hasattr(obj, "item"):
        return obj.item()
    return str(obj)


def write_report(result: dict, out_dir: str | Path) -> dict[str, Path]:
    """Write ``kr_pipeline_<date>.json``, ``.md`` and ``.html`` under ``out_dir``."""
    from kr_pipeline.dashboard import render_html  # noqa: PLC0415 - keep import light

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    stem = f"kr_pipeline_{result['as_of']}"
    json_path = out / f"{stem}.json"
    md_path = out / f"{stem}.md"
    json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=_json_default), encoding="utf-8")
    md_path.write_text(_markdown(result), encoding="utf-8")
    html_path = out / f"{stem}.html"
    html_path.write_text(render_html(result), encoding="utf-8")
    return {"json": json_path, "markdown": md_path, "html": html_path}
