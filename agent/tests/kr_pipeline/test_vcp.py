"""VCP 4 x 25-point score on daily bars."""

from __future__ import annotations

import numpy as np

from kr_pipeline.vcp import vcp_score
from tests.kr_pipeline._fixtures import bars_from_closes, downtrend_closes, uptrend_vcp_closes


def test_tightening_uptrend_scores_high():
    closes = uptrend_vcp_closes()
    vols = np.concatenate([np.full(len(closes) - 10, 200_000.0), np.full(10, 60_000.0)])
    result = vcp_score(bars_from_closes("AAA", closes, vols))
    assert result is not None
    assert result["score"] >= 60
    assert set(result["components"]) == {"near_high", "trend", "contraction", "volume_dryup"}
    assert all(0 <= v <= 25 for v in result["components"].values())


def test_downtrend_scores_low():
    result = vcp_score(bars_from_closes("BBB", downtrend_closes()))
    assert result is not None
    assert result["score"] < 40


def test_short_history_returns_none():
    assert vcp_score(bars_from_closes("CCC", [100.0] * 50)) is None


def test_volume_dryup_rewards_quiet_recent_volume():
    closes = uptrend_vcp_closes()
    loud = vcp_score(bars_from_closes("A", closes, np.full(len(closes), 100_000.0)))
    vols = np.concatenate([np.full(len(closes) - 10, 100_000.0), np.full(10, 30_000.0)])
    quiet = vcp_score(bars_from_closes("A", closes, vols))
    assert quiet["components"]["volume_dryup"] > loud["components"]["volume_dryup"]
