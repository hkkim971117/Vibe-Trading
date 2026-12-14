"""Snapshot look-ahead guard and investor-flow streak filter."""

from __future__ import annotations

import pandas as pd
import pytest

from kr_pipeline.flows import net_buy_streaks, filter_by_flow_streak
from tests.kr_pipeline._fixtures import AS_OF, bars_from_closes, flows_frame, make_snapshot


def test_snapshot_drops_rows_after_as_of():
    bars = bars_from_closes("000001", [100.0] * 5, end=AS_OF + pd.offsets.BDay(2))
    snap = make_snapshot([("000001", "A", "KOSPI")], [bars])
    assert snap.bars["date"].max() <= AS_OF


def test_snapshot_refuses_disclosure_after_as_of_but_keeps_earlier():
    bars = bars_from_closes("000001", [100.0] * 5)
    snap = make_snapshot(
        [("000001", "A", "KOSPI")],
        [bars],
        disclosures=[
            {"date": "2026-10-28", "ticker": "000001", "title": "공급계약체결"},
            {"date": "2026-10-30", "ticker": "000001", "title": "유상증자결정"},
        ],
    )
    assert list(snap.disclosures["title"]) == ["공급계약체결"]


def test_net_buy_streak_counts_trailing_positive_days():
    flows = flows_frame("000001", foreign=[5, -1, 3, 4, 2], institution=[-1, 1, 1, -2, 1])
    streaks = net_buy_streaks(flows)
    row = streaks.loc["000001"]
    assert row["foreign_streak"] == 3
    assert row["institution_streak"] == 1
    assert row["joint_streak"] == 1


def test_zero_net_breaks_a_streak():
    flows = flows_frame("000001", foreign=[1, 1, 0, 1], institution=[0, 0, 0, 0])
    assert net_buy_streaks(flows).loc["000001", "foreign_streak"] == 1


def test_filter_either_mode_keeps_one_sided_streak():
    flows = pd.concat(
        [
            flows_frame("AAA", foreign=[1] * 5, institution=[-1] * 5),
            flows_frame("BBB", foreign=[1, -1, 1, -1, 1], institution=[-1, 1, -1, 1, -1]),
        ]
    )
    kept = filter_by_flow_streak(["AAA", "BBB"], flows, mode="either", min_days=4)
    assert kept == ["AAA"]


def test_filter_both_mode_needs_joint_buying():
    flows = pd.concat(
        [
            flows_frame("AAA", foreign=[1] * 5, institution=[-1] * 5),
            flows_frame("CCC", foreign=[1] * 5, institution=[1] * 5),
        ]
    )
    kept = filter_by_flow_streak(["AAA", "CCC"], flows, mode="both", min_days=3)
    assert kept == ["CCC"]


def test_ticker_without_flow_data_is_dropped_not_kept():
    flows = flows_frame("AAA", foreign=[1] * 5, institution=[1] * 5)
    assert filter_by_flow_streak(["AAA", "ZZZ"], flows, mode="either", min_days=4) == ["AAA"]


def test_unknown_mode_is_rejected():
    with pytest.raises(ValueError):
        filter_by_flow_streak([], flows_frame("A", [1], [1]), mode="maybe", min_days=1)
