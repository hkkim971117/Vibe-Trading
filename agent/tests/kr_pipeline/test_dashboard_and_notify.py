"""Mobile HTML dashboard and Telegram delivery."""

from __future__ import annotations

import httpx
import pytest

from kr_pipeline import notify
from kr_pipeline.dashboard import render_html
from kr_pipeline.pipeline import PipelineConfig, run_pipeline, write_report
from tests.kr_pipeline.test_market_gate_and_pipeline import _healthy_snapshot


@pytest.fixture()
def result():
    return run_pipeline(_healthy_snapshot(), PipelineConfig(min_avg_value=0))


def test_html_is_self_contained_and_shows_key_facts(result):
    html = render_html(result)
    assert html.startswith("<!DOCTYPE html>")
    assert '<meta name="viewport"' in html
    assert "2026-10-29" in html
    assert "http://" not in html and "https://" not in html  # no external assets
    for c in result["candidates"]:
        assert c["ticker"] in html
    assert "주문" in html


def test_html_escapes_untrusted_names(result):
    result["candidates"][0]["name"] = "<script>alert(1)</script>"
    html = render_html(result)
    assert "<script>alert(1)" not in html
    assert "&lt;script&gt;" in html


def test_html_handles_empty_day(result):
    result["candidates"] = []
    result["weights"] = {}
    assert "후보가 없습니다" in render_html(result)


def test_write_report_also_writes_html(result, tmp_path):
    paths = write_report(result, tmp_path)
    assert paths["html"].name == "kr_pipeline_2026-10-29.html"
    assert paths["html"].read_text(encoding="utf-8").startswith("<!DOCTYPE html>")


def test_summary_text_is_short_and_has_counts(result):
    text = notify.summary_text(result)
    assert "2026-10-29" in text
    assert "→" in text
    assert len(text) < 1500


def test_send_telegram_posts_message_and_document(result, tmp_path):
    paths = write_report(result, tmp_path)
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return httpx.Response(200, json={"ok": True, "result": {}})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    notify.send_telegram("123:ABC", "42", result, paths["html"], client=client)
    assert calls == ["/bot123:ABC/sendMessage", "/bot123:ABC/sendDocument"]


def test_send_telegram_raises_on_api_error_without_leaking_token(result, tmp_path):
    paths = write_report(result, tmp_path)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"ok": False, "description": "Unauthorized"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(notify.NotifyError) as err:
        notify.send_telegram("123:SECRET", "42", result, paths["html"], client=client)
    assert "SECRET" not in str(err.value)
    assert "Unauthorized" in str(err.value)


def test_summary_explains_market_in_words(result):
    text = notify.summary_text(result)
    assert "시장" in text and ("낮음" in text or "보통" in text or "높음" in text or "위기" in text)


def test_summary_tells_both_approval_phrases(result):
    text = notify.summary_text(result)
    if result["approval"]["approved"] and result["candidates"]:
        assert f"승인 {result['as_of']}" in text and f"실전 승인 {result['as_of']}" in text
