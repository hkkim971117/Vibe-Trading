"""Live data for the KRX pipeline: pykrx (KRX) and OpenDART.

Credentials are read from the environment only, never passed on the command
line or logged:

* ``KRX_ID`` / ``KRX_PW`` - free data.krx.co.kr account; pykrx 1.2+ logs in
  with these itself (KRX's data portal requires a login).
* ``OPENDART_API_KEY`` - free OpenDART key; without it the filing filter is
  skipped and the report says so.

Per-day pykrx results are cached as CSV under ``cache_dir`` so a daily run
only fetches the newest session.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Callable

import httpx
import pandas as pd

from kr_pipeline.snapshot import MarketSnapshot

logger = logging.getLogger(__name__)

DART_LIST_URL = "https://opendart.fss.or.kr/api/list.json"
HTTP_TIMEOUT_S = 20.0
INDEX_PROXIES = {"KOSPI": "069500", "KOSDAQ": "229200"}  # KODEX 200, KODEX KOSDAQ150
INVESTORS = {"foreign_net": "외국인", "institution_net": "기관합계"}
_EXCLUDE_NAME_PARTS = ("스팩",)


class SourceError(RuntimeError):
    """A data provider answered with an error."""


def _import_pykrx_stock():
    from pykrx import stock  # noqa: PLC0415 - optional dependency

    return stock


def krx_sessions(start: pd.Timestamp, end: pd.Timestamp, n: int) -> list[pd.Timestamp]:
    """Last ``n`` KRX trading sessions up to ``end`` (exchange_calendars XKRX)."""
    import exchange_calendars as xcals  # noqa: PLC0415

    cal = xcals.get_calendar("XKRX")
    sessions = cal.sessions_in_range(start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d"))
    return [pd.Timestamp(s).tz_localize(None) for s in sessions][-n:]


# --------------------------------------------------------------------------- #
# OpenDART
# --------------------------------------------------------------------------- #
def fetch_dart_disclosures(
    api_key: str, start: pd.Timestamp, end: pd.Timestamp, client: httpx.Client | None = None
) -> pd.DataFrame:
    """All listed-company filings received between ``start`` and ``end``.

    Returns:
        ``date, ticker, title`` for filings with a stock code.
    """
    own = client is None
    client = client or httpx.Client(timeout=HTTP_TIMEOUT_S)
    rows: list[dict] = []
    try:
        page, total = 1, 1
        while page <= total:
            params = {
                "crtfc_key": api_key,
                "bgn_de": pd.Timestamp(start).strftime("%Y%m%d"),
                "end_de": pd.Timestamp(end).strftime("%Y%m%d"),
                "page_no": str(page),
                "page_count": "100",
            }
            resp = client.get(DART_LIST_URL, params=params, timeout=HTTP_TIMEOUT_S)
            resp.raise_for_status()
            data = resp.json()
            status = data.get("status")
            if status == "013":  # no data
                break
            if status != "000":
                raise SourceError(f"OpenDART status {status}: {data.get('message', '')}")
            total = int(data.get("total_page", 1))
            for item in data.get("list", []):
                code = (item.get("stock_code") or "").strip()
                if code:
                    rows.append({"date": item["rcept_dt"], "ticker": code, "title": item.get("report_nm", "")})
            page += 1
    finally:
        if own:
            client.close()
    frame = pd.DataFrame(rows, columns=["date", "ticker", "title"])
    frame["date"] = pd.to_datetime(frame["date"], format="%Y%m%d")
    return frame


# --------------------------------------------------------------------------- #
# pykrx
# --------------------------------------------------------------------------- #
class PykrxSource:
    """Build a :class:`MarketSnapshot` from pykrx with a per-day CSV cache."""

    def __init__(
        self,
        cache_dir: str | Path,
        stock_api=None,
        sessions: Callable[[pd.Timestamp, pd.Timestamp, int], list[pd.Timestamp]] = krx_sessions,
        min_interval_s: float = 1.0,
    ) -> None:
        self.cache_dir = Path(cache_dir)
        self.stock = stock_api if stock_api is not None else _import_pykrx_stock()
        self.sessions = sessions
        self.min_interval_s = min_interval_s if stock_api is None else 0.0
        self._last_call = 0.0

    def _pause(self) -> None:
        wait = self.min_interval_s - (time.monotonic() - self._last_call)
        if wait > 0:
            time.sleep(wait)
        self._last_call = time.monotonic()

    def _cached(self, kind: str, day: str, fetch: Callable[[], pd.DataFrame]) -> pd.DataFrame:
        path = self.cache_dir / kind / f"{day}.csv"
        if path.exists():
            return pd.read_csv(path, dtype={"ticker": str})
        self._pause()
        frame = fetch()
        path.parent.mkdir(parents=True, exist_ok=True)
        frame.to_csv(path, index=False)
        return frame

    def universe(self, day: str) -> pd.DataFrame:
        def fetch() -> pd.DataFrame:
            rows = []
            for market in ("KOSPI", "KOSDAQ"):
                for t in self.stock.get_market_ticker_list(day, market=market):
                    rows.append({"ticker": str(t), "name": self.stock.get_market_ticker_name(t), "market": market})
            return pd.DataFrame(rows, columns=["ticker", "name", "market"])

        frame = self._cached("universe", day, fetch)
        keep = ~frame["name"].astype(str).str.contains("|".join(_EXCLUDE_NAME_PARTS))
        return frame[keep].reset_index(drop=True)

    def day_bars(self, day: str) -> pd.DataFrame:
        def fetch() -> pd.DataFrame:
            raw = self.stock.get_market_ohlcv(day, market="ALL")
            out = raw.rename(
                columns={
                    "시가": "open",
                    "고가": "high",
                    "저가": "low",
                    "종가": "close",
                    "거래량": "volume",
                    "거래대금": "value",
                }
            )
            out = out.reset_index().rename(columns={out.index.name or "index": "ticker"})
            out["ticker"] = out["ticker"].astype(str)
            out["date"] = pd.Timestamp(day)
            return out[["date", "ticker", "open", "high", "low", "close", "volume", "value"]]

        return self._cached("bars", day, fetch)

    def day_flows(self, day: str) -> pd.DataFrame:
        def fetch() -> pd.DataFrame:
            merged = None
            for column, investor in INVESTORS.items():
                self._pause()
                raw = self.stock.get_market_net_purchases_of_equities(day, day, "ALL", investor)
                part = raw[["순매수거래대금"]].rename(columns={"순매수거래대금": column})
                part.index = part.index.astype(str)
                merged = part if merged is None else merged.join(part, how="outer")
            out = merged.fillna(0.0).reset_index().rename(columns={merged.index.name or "index": "ticker"})
            out["date"] = pd.Timestamp(day)
            return out[["date", "ticker", "foreign_net", "institution_net"]]

        return self._cached("flows", day, fetch)

    def proxy(self, ticker: str, start: str, end: str) -> pd.DataFrame:
        self._pause()
        raw = self.stock.get_market_ohlcv_by_date(start, end, ticker)
        out = raw.rename(
            columns={
                "시가": "open",
                "고가": "high",
                "저가": "low",
                "종가": "close",
                "거래량": "volume",
                "거래대금": "value",
            }
        )
        out.index.name = "date"
        out = out.reset_index()
        out["ticker"] = ticker
        if "value" not in out.columns:
            out["value"] = out["close"] * out["volume"]
        return out[["date", "ticker", "open", "high", "low", "close", "volume", "value"]]

    def build_snapshot(
        self, as_of: pd.Timestamp, history_days: int = 260, flow_days: int = 25, dart_key: str | None = None
    ) -> MarketSnapshot:
        as_of = pd.Timestamp(as_of).normalize()
        start = as_of - pd.Timedelta(days=int(history_days * 1.6) + 10)
        days = self.sessions(start, as_of, history_days)
        if not days:
            raise SourceError(f"no KRX sessions on or before {as_of:%Y-%m-%d}")
        keys = [d.strftime("%Y%m%d") for d in days]
        last = keys[-1]
        notes: list[str] = []
        if days[-1] != as_of:
            notes.append(f"{as_of:%Y-%m-%d}은 휴장일이라 직전 거래일 {days[-1]:%Y-%m-%d} 기준으로 계산했습니다.")

        universe = self.universe(last)
        bars = pd.concat([self.day_bars(k) for k in keys], ignore_index=True)
        bars = bars[bars["ticker"].isin(universe["ticker"])]
        flows = pd.concat([self.day_flows(k) for k in keys[-flow_days:]], ignore_index=True)
        proxies = {board: self.proxy(code, keys[0], last) for board, code in INDEX_PROXIES.items()}
        notes.append(
            "가격은 수정주가가 아닌 KRX 일별 시세입니다. 최근 액면분할·병합 종목은 차트 점수가 틀릴 수 있습니다."
        )

        if dart_key:
            disclosures = fetch_dart_disclosures(dart_key, days[-1] - pd.Timedelta(days=14), days[-1])
        else:
            disclosures = pd.DataFrame(columns=["date", "ticker", "title"])
            notes.append("OPENDART_API_KEY가 없어 공시 분류 단계는 건너뛰었습니다.")

        return MarketSnapshot(
            as_of=days[-1],
            universe=universe,
            bars=bars,
            flows=flows,
            disclosures=disclosures,
            index_proxies=proxies,
            notes=notes,
        )
