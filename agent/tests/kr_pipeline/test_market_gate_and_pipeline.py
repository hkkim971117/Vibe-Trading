"""Market gate (breadth / distribution days / top risk) and the end-to-end run."""

from __future__ import annotations

import json

import numpy as np
import pandas as pd

from kr_pipeline.market_gate import breadth, distribution_days, evaluate_gate
from kr_pipeline.pipeline import PipelineConfig, run_pipeline, write_report
from tests.kr_pipeline._fixtures import (
    bars_from_closes,
    downtrend_closes,
    flows_frame,
    make_snapshot,
    uptrend_vcp_closes,
)


def _universe_bars(n_up: int, n_down: int) -> list[pd.DataFrame]:
    out = [bars_from_closes(f"U{i:05d}", uptrend_vcp_closes()) for i in range(n_up)]
    out += [bars_from_closes(f"D{i:05d}", downtrend_closes()) for i in range(n_down)]
    return out


def test_breadth_weak_when_most_names_fall():
    bars = pd.concat(_universe_bars(2, 8), ignore_index=True)
    b = breadth(bars)
    assert b["pct_above_50d"] == 20.0
    assert b["score"] < 40


def test_distribution_days_counts_down_days_on_higher_volume():
    closes = [100.0] * 20 + [99.0, 100.0, 98.5, 99.0, 98.0]
    vols = [100.0] * 20 + [150.0, 90.0, 160.0, 90.0, 170.0]
    assert distribution_days(bars_from_closes("069500", closes, vols), lookback=25) == 3


def test_gate_annotate_mode_never_blocks():
    bars = pd.concat(_universe_bars(1, 9), ignore_index=True)
    proxy = bars_from_closes("069500", downtrend_closes())
    gate = evaluate_gate(bars, {"KOSPI": proxy}, mode="annotate")
    assert gate["blocked"] is False
    assert gate["risk_level"] in {"high", "critical"}


def test_gate_block_mode_blocks_in_bad_market():
    bars = pd.concat(_universe_bars(1, 9), ignore_index=True)
    proxy = bars_from_closes("069500", downtrend_closes())
    gate = evaluate_gate(bars, {"KOSPI": proxy}, mode="block")
    assert gate["blocked"] is True


def _healthy_snapshot():
    bars = _universe_bars(8, 2)
    vols = np.concatenate([np.full(250, 300_000.0), np.full(10, 90_000.0)])
    bars[0] = bars_from_closes("U00000", uptrend_vcp_closes(), vols)
    universe = [(f"U{i:05d}", f"상승{i}", "KOSPI" if i % 2 == 0 else "KOSDAQ") for i in range(8)]
    universe += [(f"D{i:05d}", f"하락{i}", "KOSPI") for i in range(2)]
    flows = [flows_frame(t, [1] * 6, [1] * 6) for t, _, _ in universe]
    disclosures = [{"date": "2026-10-28", "ticker": "U00001", "title": "유상증자결정"}]
    proxy = bars_from_closes("069500", uptrend_vcp_closes())
    return make_snapshot(universe, bars, flows, disclosures, {"KOSPI": proxy, "KOSDAQ": proxy})


def test_pipeline_runs_stages_in_order_and_counts_shrink():
    result = run_pipeline(_healthy_snapshot(), PipelineConfig(min_avg_value=0))
    names = [s["stage"] for s in result["stages"]]
    assert names == ["universe", "market_gate", "flows", "disclosures", "vcp", "plan", "liquidity", "sizing"]
    counts = [s["count"] for s in result["stages"]]
    assert counts == sorted(counts, reverse=True)
    assert counts[0] == 10
    assert "U00001" not in result["weights"]  # dropped by the rights-offering filing
    assert all(t.startswith("U") for t in result["weights"])
    assert result["orders_sent"] == 0


def test_pipeline_block_mode_returns_no_candidates():
    snap = _healthy_snapshot()
    snap.index_proxies = {"KOSPI": bars_from_closes("069500", downtrend_closes())}
    bad = make_snapshot(
        snap.universe.values.tolist(),
        _universe_bars(1, 9),
        proxies=snap.index_proxies,
    )
    result = run_pipeline(bad, PipelineConfig(gate_mode="block", min_avg_value=0))
    assert result["weights"] == {}
    assert result["approval"]["approved"] is False


def test_write_report_emits_json_and_markdown(tmp_path):
    result = run_pipeline(_healthy_snapshot(), PipelineConfig(min_avg_value=0))
    paths = write_report(result, tmp_path)
    data = json.loads(paths["json"].read_text(encoding="utf-8"))
    assert data["as_of"] == "2026-10-29"
    md = paths["markdown"].read_text(encoding="utf-8")
    assert "2026-10-29" in md and "주문" in md


def test_illiquid_names_are_dropped_before_sizing():
    snap = _healthy_snapshot()
    # make the best-scoring name (U00000) illiquid: tiny volume in the last 20 sessions
    mask = (snap.bars["ticker"] == "U00000") & (snap.bars["date"] >= snap.bars["date"].max() - pd.Timedelta(days=40))
    snap.bars.loc[mask, "value"] = 1_000.0
    result = run_pipeline(snap, PipelineConfig(min_avg_value=1_000_000.0))
    assert "U00000" not in result["weights"]
    assert len(result["weights"]) == 5
    liquidity = next(s for s in result["stages"] if s["stage"] == "liquidity")
    plan = next(s for s in result["stages"] if s["stage"] == "plan")
    assert liquidity["count"] == plan["count"] - 1


def test_max_price_drops_expensive_names_before_sizing():
    snap = _healthy_snapshot()
    # every uptrend fixture closes near 19,900; cap below that removes them all
    result = run_pipeline(snap, PipelineConfig(min_avg_value=0, max_price=10_000))
    assert result["weights"] == {}
    result = run_pipeline(snap, PipelineConfig(min_avg_value=0, max_price=50_000))
    assert len(result["weights"]) == 5
