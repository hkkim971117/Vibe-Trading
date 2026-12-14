"""Data sources (pykrx, OpenDART) with fakes, snapshot round trip, and the CLI."""

from __future__ import annotations

import json
import types

import httpx
import pandas as pd
import pytest

from kr_pipeline import sources
from kr_pipeline.__main__ import main
from kr_pipeline.snapshot import MarketSnapshot, load_snapshot, save_snapshot
from tests.kr_pipeline._fixtures import AS_OF, bars_from_closes, flows_frame, make_snapshot, uptrend_vcp_closes


# --------------------------------------------------------------------------- #
# OpenDART
# --------------------------------------------------------------------------- #
def _dart_transport(pages: dict[int, dict], seen: list):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(dict(request.url.params))
        page = int(request.url.params["page_no"])
        return httpx.Response(200, json=pages[page])

    return httpx.MockTransport(handler)


def test_dart_fetch_pages_and_keeps_listed_companies_only():
    pages = {
        1: {
            "status": "000",
            "total_page": 2,
            "list": [
                {
                    "stock_code": "005930",
                    "report_nm": "단일판매ㆍ공급계약체결",
                    "rcept_dt": "20261028",
                    "corp_cls": "Y",
                },
                {"stock_code": "", "report_nm": "비상장사 공시", "rcept_dt": "20261028", "corp_cls": "E"},
            ],
        },
        2: {
            "status": "000",
            "total_page": 2,
            "list": [{"stock_code": "247540", "report_nm": "유상증자결정", "rcept_dt": "20261027", "corp_cls": "K"}],
        },
    }
    seen: list = []
    client = httpx.Client(transport=_dart_transport(pages, seen))
    df = sources.fetch_dart_disclosures("KEY", AS_OF - pd.Timedelta(days=10), AS_OF, client=client)
    assert list(df["ticker"]) == ["005930", "247540"]
    assert df["date"].dtype.kind == "M"
    assert seen[0]["bgn_de"] == "20261019" and seen[0]["end_de"] == "20261029"
    assert seen[0]["page_count"] == "100"


def test_dart_no_data_status_returns_empty_frame():
    client = httpx.Client(transport=_dart_transport({1: {"status": "013", "message": "조회된 데이타가 없습니다."}}, []))
    df = sources.fetch_dart_disclosures("KEY", AS_OF, AS_OF, client=client)
    assert df.empty and list(df.columns) == ["date", "ticker", "title"]


def test_dart_error_status_raises_with_message():
    client = httpx.Client(
        transport=_dart_transport({1: {"status": "020", "message": "요청 제한을 초과하였습니다."}}, [])
    )
    with pytest.raises(sources.SourceError, match="020"):
        sources.fetch_dart_disclosures("KEY", AS_OF, AS_OF, client=client)


# --------------------------------------------------------------------------- #
# pykrx
# --------------------------------------------------------------------------- #
def _fake_pykrx(sessions: list[pd.Timestamp]):
    calls = {"ohlcv": 0, "flows": 0}

    def get_market_ticker_list(date, market="KOSPI"):
        return {"KOSPI": ["005930", "123450"], "KOSDAQ": ["247540"]}[market]

    names = {"005930": "삼성전자", "123450": "하나스팩10호", "247540": "에코프로비엠"}

    def get_market_ticker_name(ticker):
        return names[ticker]

    def get_market_ohlcv(date, market="ALL"):
        calls["ohlcv"] += 1
        i = [s.strftime("%Y%m%d") for s in sessions].index(date)
        idx = pd.Index(["005930", "247540", "123450"], name="티커")
        px = 50_000 + 100 * i
        return pd.DataFrame(
            {
                "시가": px,
                "고가": px + 500,
                "저가": px - 500,
                "종가": px,
                "거래량": 1000,
                "거래대금": px * 1000,
                "등락률": 0.1,
            },
            index=idx,
        )

    def get_market_net_purchases_of_equities(fromdate, todate, market="ALL", investor="개인"):
        calls["flows"] += 1
        sign = 1 if investor == "외국인" else -1
        return pd.DataFrame(
            {"종목명": ["삼성전자", "에코프로비엠"], "순매수거래대금": [sign * 10, 5]},
            index=pd.Index(["005930", "247540"], name="티커"),
        )

    def get_market_ohlcv_by_date(fromdate, todate, ticker, adjusted=True):
        dates = [s for s in sessions if fromdate <= s.strftime("%Y%m%d") <= todate]
        return pd.DataFrame(
            {"시가": 30_000, "고가": 30_100, "저가": 29_900, "종가": 30_000, "거래량": 10, "거래대금": 300_000},
            index=pd.DatetimeIndex(dates, name="날짜"),
        )

    module = types.SimpleNamespace(
        get_market_ticker_list=get_market_ticker_list,
        get_market_ticker_name=get_market_ticker_name,
        get_market_ohlcv=get_market_ohlcv,
        get_market_net_purchases_of_equities=get_market_net_purchases_of_equities,
        get_market_ohlcv_by_date=get_market_ohlcv_by_date,
    )
    return module, calls


def test_pykrx_snapshot_shapes_and_excludes_spac(tmp_path):
    sessions = list(pd.bdate_range(end=AS_OF, periods=5))
    fake, calls = _fake_pykrx(sessions)
    src = sources.PykrxSource(cache_dir=tmp_path, stock_api=fake, sessions=lambda start, end, n: sessions[-n:])
    snap = src.build_snapshot(AS_OF, history_days=5, flow_days=3, dart_key=None)
    assert set(snap.universe["ticker"]) == {"005930", "247540"}
    assert dict(zip(snap.universe["ticker"], snap.universe["market"])) == {"005930": "KOSPI", "247540": "KOSDAQ"}
    assert snap.bars["ticker"].nunique() == 2 and len(snap.bars) == 10
    samsung = snap.flows[snap.flows["ticker"] == "005930"]
    assert len(samsung) == 3 and (samsung["foreign_net"] == 10).all() and (samsung["institution_net"] == -10).all()
    assert set(snap.index_proxies) == {"KOSPI", "KOSDAQ"}
    assert any("OPENDART_API_KEY" in n for n in snap.notes)

    # second build hits the per-day cache, not pykrx
    before = dict(calls)
    src.build_snapshot(AS_OF, history_days=5, flow_days=3, dart_key=None)
    assert calls == before


# --------------------------------------------------------------------------- #
# Snapshot round trip + CLI
# --------------------------------------------------------------------------- #
def _small_snapshot() -> MarketSnapshot:
    universe = [("A00001", "알파", "KOSPI"), ("B00002", "베타", "KOSDAQ")]
    bars = [bars_from_closes("A00001", uptrend_vcp_closes()), bars_from_closes("B00002", uptrend_vcp_closes())]
    flows = [flows_frame("A00001", [1] * 5, [1] * 5), flows_frame("B00002", [1] * 5, [-1] * 5)]
    proxy = bars_from_closes("069500", uptrend_vcp_closes())
    snap = make_snapshot(
        universe, bars, flows, [{"date": "2026-10-28", "ticker": "B00002", "title": "공급계약체결"}], {"KOSPI": proxy}
    )
    snap.notes.append("test")
    return snap


def test_snapshot_round_trip(tmp_path):
    snap = _small_snapshot()
    save_snapshot(snap, tmp_path / "snap")
    back = load_snapshot(tmp_path / "snap")
    assert back.as_of == snap.as_of
    assert back.universe["ticker"].tolist() == snap.universe["ticker"].tolist()
    assert back.bars["ticker"].iloc[0] == "A00001"
    assert len(back.bars) == len(snap.bars)
    assert set(back.index_proxies) == {"KOSPI"}
    assert back.notes == ["test"]


def test_tickers_keep_leading_zeros_after_round_trip(tmp_path):
    universe = [("005930", "삼성전자", "KOSPI")]
    snap = make_snapshot(universe, [bars_from_closes("005930", [100.0] * 5)])
    save_snapshot(snap, tmp_path / "s")
    assert load_snapshot(tmp_path / "s").universe["ticker"].iloc[0] == "005930"


def test_cli_offline_snapshot_writes_report(tmp_path, capsys):
    save_snapshot(_small_snapshot(), tmp_path / "snap")
    code = main(["--snapshot", str(tmp_path / "snap"), "--out", str(tmp_path / "out"), "--min-avg-value", "0"])
    assert code == 0
    data = json.loads((tmp_path / "out" / "kr_pipeline_2026-10-29.json").read_text(encoding="utf-8"))
    assert data["orders_sent"] == 0
    assert data["notes"] == ["test"]
    assert "kr_pipeline_2026-10-29.md" in capsys.readouterr().out


def test_cli_reports_missing_pykrx_on_stderr(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sources, "_import_pykrx_stock", lambda: (_ for _ in ()).throw(ImportError("no pykrx")))
    code = main(["--as-of", "2026-10-29", "--out", str(tmp_path)])
    assert code == 2
    assert "pip install pykrx" in capsys.readouterr().err
