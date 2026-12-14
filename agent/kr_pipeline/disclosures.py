"""Rule-based DART filing title classifier (공시 분류).

Replaces the news / insider-filing analysts of US frameworks. Titles are
matched against keyword lists; ``negative`` beats ``caution`` beats
``positive``, so a title carrying both a dilution and a contract keyword is
treated as negative.
"""

from __future__ import annotations

import pandas as pd

NEGATIVE = (
    "유상증자",
    "전환사채",
    "신주인수권부사채",
    "교환사채",
    "관리종목",
    "상장폐지",
    "거래정지",
    "매매거래정지",
    "의견거절",
    "부적정",
    "한정의견",
    "(한정)",
    "횡령",
    "배임",
    "불성실공시",
    "감자",
    "회생절차",
    "파산",
    "부도",
    "소송등의제기",
    "영업정지",
    "최대주주변경",
)
CAUTION = ("투자주의", "투자경고", "투자위험", "조회공시", "단기과열", "풍문", "공매도과열")
POSITIVE = (
    "공급계약",
    "판매ㆍ공급계약",
    "자기주식취득",
    "자사주취득",
    "자기주식소각",
    "무상증자",
    "현금ㆍ현물배당",
    "현금배당",
    "특허권취득",
    "기술이전",
    "신규시설투자",
)


def classify_title(title: str) -> str:
    """Return ``negative`` / ``caution`` / ``positive`` / ``neutral``."""
    t = str(title).replace(" ", "")
    # 무상증자 is shareholder-friendly; keep it from matching the 감자/증자 rules.
    if "무상증자" in t and "유상증자" not in t:
        return "positive"
    if any(k in t for k in NEGATIVE):
        return "negative"
    if any(k in t for k in CAUTION):
        return "caution"
    if any(k in t for k in POSITIVE):
        return "positive"
    return "neutral"


def filter_negative_disclosures(
    tickers: list[str], disclosures: pd.DataFrame, as_of: pd.Timestamp, window_days: int = 10
) -> tuple[list[str], dict[str, dict[str, int]]]:
    """Drop tickers with a negative filing in the last ``window_days`` calendar days.

    Returns:
        ``(kept_tickers, tags)`` where tags maps ticker -> counts per class for
        every ticker that had filings in the window.
    """
    as_of = pd.Timestamp(as_of).normalize()
    start = as_of - pd.Timedelta(days=int(window_days))
    recent = (
        disclosures[(disclosures["date"] > start) & (disclosures["date"] <= as_of)] if len(disclosures) else disclosures
    )
    tags: dict[str, dict[str, int]] = {}
    for _, row in recent.iterrows():
        cls = classify_title(row["title"])
        bucket = tags.setdefault(str(row["ticker"]), {"positive": 0, "negative": 0, "caution": 0, "neutral": 0})
        bucket[cls] += 1
    kept = [t for t in tickers if tags.get(t, {}).get("negative", 0) == 0]
    return kept, tags
