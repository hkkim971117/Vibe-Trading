"""In-memory KRX-shaped data builders for the kr_pipeline tests (no network)."""

from __future__ import annotations

import numpy as np
import pandas as pd

from kr_pipeline.snapshot import MarketSnapshot

AS_OF = pd.Timestamp("2026-10-29")


def business_days(n: int, end: pd.Timestamp = AS_OF) -> pd.DatetimeIndex:
    return pd.bdate_range(end=end, periods=n)


def bars_from_closes(ticker: str, closes, volumes=None, end: pd.Timestamp = AS_OF) -> pd.DataFrame:
    closes = np.asarray(closes, dtype=float)
    n = len(closes)
    dates = business_days(n, end)
    if volumes is None:
        volumes = np.full(n, 100_000.0)
    volumes = np.asarray(volumes, dtype=float)
    return pd.DataFrame(
        {
            "date": dates,
            "ticker": ticker,
            "open": closes,
            "high": closes * 1.01,
            "low": closes * 0.99,
            "close": closes,
            "volume": volumes,
            "value": closes * volumes,
        }
    )


def uptrend_vcp_closes(n: int = 260, start: float = 10_000.0) -> np.ndarray:
    """A steady advance that ends in tightening pullbacks just under the high."""
    base = np.linspace(start, start * 2.0, n - 60)
    peak = base[-1]
    # three contractions: -12%, -7%, -3%, each recovering near the peak
    legs = []
    for depth, length in ((0.12, 24), (0.07, 20), (0.03, 16)):
        half = length // 2
        down = np.linspace(peak, peak * (1 - depth), half)
        up = np.linspace(peak * (1 - depth), peak * 0.995, length - half)
        legs.append(np.concatenate([down, up]))
    return np.concatenate([base, *legs])


def downtrend_closes(n: int = 260, start: float = 20_000.0) -> np.ndarray:
    return np.linspace(start, start * 0.5, n)


def flows_frame(ticker: str, foreign, institution, end: pd.Timestamp = AS_OF) -> pd.DataFrame:
    foreign = list(foreign)
    institution = list(institution)
    dates = business_days(len(foreign), end)
    return pd.DataFrame({"date": dates, "ticker": ticker, "foreign_net": foreign, "institution_net": institution})


def make_snapshot(
    universe_rows,
    bars: list[pd.DataFrame],
    flows: list[pd.DataFrame] | None = None,
    disclosures: list[dict] | None = None,
    proxies: dict[str, pd.DataFrame] | None = None,
    as_of: pd.Timestamp = AS_OF,
) -> MarketSnapshot:
    universe = pd.DataFrame(universe_rows, columns=["ticker", "name", "market"])
    flows_df = (
        pd.concat(flows, ignore_index=True)
        if flows
        else pd.DataFrame(columns=["date", "ticker", "foreign_net", "institution_net"])
    )
    disc_df = pd.DataFrame(disclosures or [], columns=["date", "ticker", "title"])
    if not disc_df.empty:
        disc_df["date"] = pd.to_datetime(disc_df["date"])
    return MarketSnapshot(
        as_of=as_of,
        universe=universe,
        bars=pd.concat(bars, ignore_index=True),
        flows=flows_df,
        disclosures=disc_df,
        index_proxies=proxies or {},
    )
