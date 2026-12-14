"""Foreign / institutional consecutive net-buying (수급 연속 순매수).

Stands in for the "sentiment analyst" of multi-agent research frameworks and
for congressional-trade tracking in US day-trading kits: on KRX, whether
foreigners and institutions are actually buying is the more honest signal.
"""

from __future__ import annotations

import pandas as pd


def _trailing_positive(values: pd.Series) -> int:
    count = 0
    for v in reversed(values.tolist()):
        if pd.notna(v) and v > 0:
            count += 1
        else:
            break
    return count


def net_buy_streaks(flows: pd.DataFrame) -> pd.DataFrame:
    """Trailing consecutive net-buy days per ticker.

    Returns:
        Frame indexed by ticker with ``foreign_streak``, ``institution_streak``
        (each side alone) and ``joint_streak`` (both sides on the same day),
        plus ``foreign_sum`` / ``institution_sum`` over those streak days.
    """
    rows = []
    for ticker, grp in flows.sort_values("date").groupby("ticker"):
        f, i = grp["foreign_net"], grp["institution_net"]
        joint = (f > 0) & (i > 0)
        fs, is_ = _trailing_positive(f), _trailing_positive(i)
        rows.append(
            {
                "ticker": ticker,
                "foreign_streak": fs,
                "institution_streak": is_,
                "joint_streak": _trailing_positive(joint.astype(int)),
                "foreign_sum": float(f.tail(fs).sum()) if fs else 0.0,
                "institution_sum": float(i.tail(is_).sum()) if is_ else 0.0,
            }
        )
    cols = ["foreign_streak", "institution_streak", "joint_streak", "foreign_sum", "institution_sum"]
    if not rows:
        return pd.DataFrame(columns=cols)
    return pd.DataFrame(rows).set_index("ticker")[cols]


def filter_by_flow_streak(
    tickers: list[str], flows: pd.DataFrame, mode: str = "either", min_days: int = 4
) -> list[str]:
    """Keep tickers whose investors have been net buyers for ``min_days``.

    Args:
        mode: ``either`` = foreigners OR institutions each for ``min_days``;
            ``both`` = both on the same days for ``min_days``.
    """
    if mode not in ("either", "both"):
        raise ValueError(f"mode must be 'either' or 'both', got {mode!r}")
    streaks = net_buy_streaks(flows)
    kept = []
    for t in tickers:
        if t not in streaks.index:
            continue
        row = streaks.loc[t]
        ok = (
            row["joint_streak"] >= min_days
            if mode == "both"
            else max(row["foreign_streak"], row["institution_streak"]) >= min_days
        )
        if ok:
            kept.append(t)
    return kept
