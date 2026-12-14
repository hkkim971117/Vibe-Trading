"""Point-in-time market data bundle the pipeline reads.

Every frame is cut at ``as_of`` on construction, so no stage can read a bar,
flow or filing dated after the decision day (the look-ahead trap the theme
example in the source video warns about).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

BAR_COLUMNS = ["date", "ticker", "open", "high", "low", "close", "volume", "value"]
FLOW_COLUMNS = ["date", "ticker", "foreign_net", "institution_net"]
DISCLOSURE_COLUMNS = ["date", "ticker", "title"]


def _cut(frame: pd.DataFrame, as_of: pd.Timestamp, columns: list[str]) -> pd.DataFrame:
    if frame is None or frame.empty:
        return pd.DataFrame(columns=columns)
    out = frame.copy()
    out["date"] = pd.to_datetime(out["date"]).dt.normalize()
    if "ticker" in out.columns:
        out["ticker"] = out["ticker"].astype(str)
    out = out[out["date"] <= as_of]
    return out.sort_values([c for c in ("ticker", "date") if c in out.columns]).reset_index(drop=True)


@dataclass
class MarketSnapshot:
    """Data as known at the close of ``as_of``.

    Attributes:
        as_of: Decision date (KST trading day).
        universe: ``ticker, name, market`` with market in {KOSPI, KOSDAQ}.
        bars: Long daily OHLCV, columns ``BAR_COLUMNS`` (value = 거래대금, KRW).
        flows: Daily net purchase value by investor, ``FLOW_COLUMNS``.
        disclosures: DART filings, ``DISCLOSURE_COLUMNS``.
        index_proxies: Board -> daily bars of an ETF used as the index proxy
            (KRX index series carry no volume, so KODEX 200 / KODEX KOSDAQ150
            stand in for distribution-day and follow-through checks).
    """

    as_of: pd.Timestamp
    universe: pd.DataFrame
    bars: pd.DataFrame
    flows: pd.DataFrame = field(default_factory=lambda: pd.DataFrame(columns=FLOW_COLUMNS))
    disclosures: pd.DataFrame = field(default_factory=lambda: pd.DataFrame(columns=DISCLOSURE_COLUMNS))
    index_proxies: dict[str, pd.DataFrame] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.as_of = pd.Timestamp(self.as_of).normalize()
        self.universe = self.universe.copy()
        self.universe["ticker"] = self.universe["ticker"].astype(str)
        self.bars = _cut(self.bars, self.as_of, BAR_COLUMNS)
        if "value" not in self.bars.columns or self.bars["value"].isna().all():
            self.bars["value"] = self.bars["close"] * self.bars["volume"]
        self.flows = _cut(self.flows, self.as_of, FLOW_COLUMNS)
        self.disclosures = _cut(self.disclosures, self.as_of, DISCLOSURE_COLUMNS)
        self.index_proxies = {k: _cut(v, self.as_of, BAR_COLUMNS) for k, v in (self.index_proxies or {}).items()}

    def bars_for(self, ticker: str) -> pd.DataFrame:
        return self.bars[self.bars["ticker"] == ticker]

    def market_of(self) -> dict[str, str]:
        return dict(zip(self.universe["ticker"], self.universe["market"]))

    def name_of(self) -> dict[str, str]:
        return dict(zip(self.universe["ticker"], self.universe["name"]))


def save_snapshot(snapshot: MarketSnapshot, directory: str | Path) -> Path:
    """Write the snapshot as CSV files plus ``meta.json`` (re-runnable offline)."""
    d = Path(directory)
    d.mkdir(parents=True, exist_ok=True)
    snapshot.universe.to_csv(d / "universe.csv", index=False)
    snapshot.bars.to_csv(d / "bars.csv", index=False)
    snapshot.flows.to_csv(d / "flows.csv", index=False)
    snapshot.disclosures.to_csv(d / "disclosures.csv", index=False)
    for board, frame in snapshot.index_proxies.items():
        frame.to_csv(d / f"proxy_{board}.csv", index=False)
    meta = {
        "as_of": snapshot.as_of.strftime("%Y-%m-%d"),
        "proxies": sorted(snapshot.index_proxies),
        "notes": list(snapshot.notes),
    }
    (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return d


def _read(path: Path, columns: list[str]) -> pd.DataFrame:
    if not path.exists() or path.stat().st_size == 0:
        return pd.DataFrame(columns=columns)
    frame = pd.read_csv(path, dtype={"ticker": str})
    if "date" in frame.columns:
        frame["date"] = pd.to_datetime(frame["date"])
    return frame


def load_snapshot(directory: str | Path) -> MarketSnapshot:
    """Read a snapshot written by :func:`save_snapshot`."""
    d = Path(directory)
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    return MarketSnapshot(
        as_of=pd.Timestamp(meta["as_of"]),
        universe=pd.read_csv(d / "universe.csv", dtype={"ticker": str}),
        bars=_read(d / "bars.csv", BAR_COLUMNS),
        flows=_read(d / "flows.csv", FLOW_COLUMNS),
        disclosures=_read(d / "disclosures.csv", DISCLOSURE_COLUMNS),
        index_proxies={b: _read(d / f"proxy_{b}.csv", BAR_COLUMNS) for b in meta.get("proxies", [])},
        notes=list(meta.get("notes", [])),
    )
