"""DART disclosure title classification and the negative-filing filter."""

from __future__ import annotations

import pandas as pd
import pytest

from kr_pipeline.disclosures import classify_title, filter_negative_disclosures


@pytest.mark.parametrize(
    "title,expected",
    [
        ("주요사항보고서(유상증자결정)", "negative"),
        ("전환사채권발행결정", "negative"),
        ("관리종목지정", "negative"),
        ("감사보고서제출(의견거절)", "negative"),
        ("횡령ㆍ배임혐의발생", "negative"),
        ("단일판매ㆍ공급계약체결", "positive"),
        ("자기주식취득결정", "positive"),
        ("무상증자결정", "positive"),
        ("투자주의종목지정", "caution"),
        ("조회공시요구(현저한시황변동)", "caution"),
        ("임원ㆍ주요주주특정증권등소유상황보고서", "neutral"),
    ],
)
def test_classify_title(title, expected):
    assert classify_title(title) == expected


def test_free_share_issue_is_not_mistaken_for_rights_offering():
    # 무상증자 contains 증자 but is shareholder-friendly; 유상증자 is dilution.
    assert classify_title("무상증자결정") == "positive"
    assert classify_title("유상증자결정") == "negative"


def test_filter_drops_tickers_with_negative_in_window():
    as_of = pd.Timestamp("2026-10-29")
    disc = pd.DataFrame(
        [
            {"date": pd.Timestamp("2026-10-27"), "ticker": "AAA", "title": "유상증자결정"},
            {"date": pd.Timestamp("2026-10-28"), "ticker": "BBB", "title": "단일판매ㆍ공급계약체결"},
            {"date": pd.Timestamp("2026-09-01"), "ticker": "CCC", "title": "유상증자결정"},
        ]
    )
    kept, tags = filter_negative_disclosures(["AAA", "BBB", "CCC", "DDD"], disc, as_of, window_days=10)
    assert kept == ["BBB", "CCC", "DDD"]
    assert tags["AAA"]["negative"] == 1
    assert tags["BBB"]["positive"] == 1


def test_caution_only_is_kept_but_counted():
    as_of = pd.Timestamp("2026-10-29")
    disc = pd.DataFrame([{"date": as_of, "ticker": "AAA", "title": "투자주의종목지정"}])
    kept, tags = filter_negative_disclosures(["AAA"], disc, as_of, window_days=10)
    assert kept == ["AAA"]
    assert tags["AAA"]["caution"] == 1
