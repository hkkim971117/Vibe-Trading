"""Order step: sizing from an approved report, Telegram approval, paper-only execution."""

from __future__ import annotations

import httpx
import pytest

from kr_pipeline import orders


def _report(approved: bool = True) -> dict:
    return {
        "as_of": "2026-12-14",
        "approval": {"approved": approved, "checks": []},
        "candidates": [
            {
                "ticker": "005930",
                "name": "삼성전자",
                "weight": 0.2,
                "plan": {"entry": 70_000, "stop": 67_000, "target": 76_000},
            },
            {
                "ticker": "000660",
                "name": "SK하이닉스",
                "weight": 0.15,
                "plan": {"entry": 180_000, "stop": 170_000, "target": 200_000},
            },
            {
                "ticker": "035720",
                "name": "카카오",
                "weight": 0.0,
                "plan": {"entry": 40_000, "stop": 38_000, "target": 44_000},
            },
        ],
        "orders_sent": 0,
    }


def test_order_plan_sizes_whole_shares_at_entry_limit():
    plan = orders.build_order_plan(_report(), equity_krw=10_000_000)
    assert [o["ticker"] for o in plan] == ["005930", "000660"]
    samsung = plan[0]
    assert samsung["side"] == "buy" and samsung["order_type"] == "limit"
    assert samsung["limit_price"] == 70_000
    assert samsung["quantity"] == 28  # floor(2,000,000 / 70,000)
    assert plan[1]["quantity"] == 8  # floor(1,500,000 / 180,000)


def test_order_plan_skips_names_too_expensive_for_one_share():
    plan = orders.build_order_plan(_report(), equity_krw=500_000)
    assert [o["ticker"] for o in plan] == ["005930"]  # 100k for SK hynix < 180k


def test_unapproved_report_gives_no_orders():
    assert orders.build_order_plan(_report(approved=False), equity_krw=10_000_000) == []


def _updates(items):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"ok": True, "result": items})

    return httpx.Client(transport=httpx.MockTransport(handler))


def _msg(chat_id, text, date=1_800_000_000):
    return {"update_id": 1, "message": {"chat": {"id": chat_id}, "text": text, "date": date}}


def test_approval_needs_exact_phrase_from_the_owner_chat():
    client = _updates([_msg(42, "승인 2026-12-14")])
    assert orders.telegram_approved("T", "42", "2026-12-14", client=client) is True


def test_approval_from_another_chat_is_ignored():
    client = _updates([_msg(99, "승인 2026-12-14")])
    assert orders.telegram_approved("T", "42", "2026-12-14", client=client) is False


def test_approval_for_another_date_is_ignored():
    client = _updates([_msg(42, "승인 2026-12-13"), _msg(42, "승인")])
    assert orders.telegram_approved("T", "42", "2026-12-14", client=client) is False


def test_approval_older_than_cutoff_is_ignored():
    client = _updates([_msg(42, "승인 2026-12-14", date=100)])
    assert orders.telegram_approved("T", "42", "2026-12-14", client=client, not_before=200) is False


class _Cfg:
    def __init__(self, paper: bool):
        self.is_paper = paper
        self.profile = "paper" if paper else "live-readonly"


_ONE = [{"ticker": "005930", "side": "buy", "quantity": 1, "order_type": "limit", "limit_price": 1}]


def test_execute_refuses_live_config_unless_enabled_with_a_cap():
    with pytest.raises(orders.OrderError):
        orders.execute(_ONE, _Cfg(False))
    with pytest.raises(orders.OrderError):
        orders.execute(_ONE, _Cfg(False), live_enabled=True)
    with pytest.raises(orders.OrderError):
        orders.execute(_ONE, _Cfg(False), max_total_krw=1_000_000)


def test_live_orders_go_through_live_path_and_respect_cap(monkeypatch):
    sent = []
    monkeypatch.setattr(orders, "_place_order", lambda *a, **k: pytest.fail("paper path used for live"))
    monkeypatch.setattr(orders, "_place_live_order", lambda cfg, **kw: sent.append(kw) or {"status": "ok", **kw})
    plan = orders.build_order_plan(_report(), equity_krw=10_000_000)  # 28 x 70k + 8 x 180k = 3.4M
    results = orders.execute(plan, _Cfg(False), live_enabled=True, max_total_krw=1_000_000)
    total = sum(r["quantity"] * r["limit_price"] for r in results if r["status"] == "ok")
    assert total <= 1_000_000
    assert sent[0]["quantity"] == 14  # floor(1,000,000 / 70,000)
    assert [r["status"] for r in results] == ["ok", "skipped"]


def test_cap_also_applies_to_paper():
    plan = orders.build_order_plan(_report(), equity_krw=10_000_000)
    results = orders.execute(plan, _Cfg(True), dry_run=True, max_total_krw=2_000_000)
    assert sum(r["quantity"] * r["limit_price"] for r in results if r["status"] == "dry_run") <= 2_000_000


def test_execute_sends_each_order_to_paper(monkeypatch):
    sent = []

    def fake_place_order(cfg, **kw):
        sent.append(kw)
        return {"status": "ok", "order_id": "1", "is_paper": True, **kw}

    monkeypatch.setattr(orders, "_place_order", fake_place_order)
    plan = orders.build_order_plan(_report(), equity_krw=10_000_000)
    results = orders.execute(plan, _Cfg(True))
    assert [r["status"] for r in results] == ["ok", "ok"]
    assert sent[0] == {"symbol": "005930", "side": "buy", "quantity": 28, "order_type": "limit", "limit_price": 70_000}


def test_dry_run_sends_nothing(monkeypatch):
    monkeypatch.setattr(orders, "_place_order", lambda *a, **k: pytest.fail("must not send"))
    plan = orders.build_order_plan(_report(), equity_krw=10_000_000)
    results = orders.execute(plan, _Cfg(True), dry_run=True)
    assert all(r["status"] == "dry_run" for r in results)


def _write_report(tmp_path, approved=True):
    import json

    path = tmp_path / "kr_pipeline_2026-12-14.json"
    path.write_text(json.dumps({**_report(approved), "generated_at": 0}, ensure_ascii=False), encoding="utf-8")
    return path


def test_record_approval_only_saves_the_telegram_yes(tmp_path, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "1")
    monkeypatch.setattr(orders, "telegram_approved", lambda *a, **k: True)
    monkeypatch.setattr(orders, "execute", lambda *a, **k: pytest.fail("must not order"))
    state = tmp_path / "state"
    rc = orders.main(["--report", str(_write_report(tmp_path)), "--state-dir", str(state), "--record-approval-only"])
    assert rc == 0
    assert (state / "approved" / "2026-12-14").exists()


def test_saved_approval_counts_after_telegram_forgets(tmp_path, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "1")
    monkeypatch.setattr(orders, "telegram_approved", lambda *a, **k: False)
    calls = []
    monkeypatch.setattr(orders, "execute", lambda plan, *a, **k: calls.append(plan) or [])
    state = tmp_path / "state"
    (state / "approved").mkdir(parents=True)
    (state / "approved" / "2026-12-14").write_text("ok")
    args = ["--report", str(_write_report(tmp_path)), "--equity", "1000000", "--require-telegram-approval"]
    assert orders.main([*args, "--state-dir", str(state)]) == 0
    assert len(calls) == 1


def test_a_report_is_ordered_only_once(tmp_path, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "1")
    monkeypatch.setattr(orders, "telegram_approved", lambda *a, **k: True)
    monkeypatch.setattr(orders, "_kis_config", lambda: orders._DryRunConfig())
    monkeypatch.setattr(orders, "_place_order", lambda cfg, **kw: {"status": "ok", **kw})
    calls = []
    real = orders.execute
    monkeypatch.setattr(orders, "execute", lambda *a, **k: calls.append(1) or real(*a, **k))
    state = tmp_path / "state"
    args = ["--report", str(_write_report(tmp_path)), "--equity", "1000000", "--execute", "--state-dir", str(state)]
    assert orders.main(args) == 0
    assert (state / "ordered" / "2026-12-14").exists()
    assert orders.main(args) == 0
    assert len(calls) == 1


def _run_with_mark(tmp_path, monkeypatch, folder, content, telegram=False):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "1")
    monkeypatch.setattr(orders, "telegram_approved", lambda *a, **k: telegram)
    calls = []
    monkeypatch.setattr(orders, "execute", lambda plan, *a, **k: calls.append(plan) or [])
    state = tmp_path / "state"
    (state / folder).mkdir(parents=True)
    (state / folder / "2026-12-14").write_text(content, encoding="utf-8")
    args = ["--report", str(_write_report(tmp_path)), "--equity", "10000000", "--require-telegram-approval"]
    assert orders.main([*args, "--state-dir", str(state)]) == 0
    return calls


def test_app_approval_can_pick_some_tickers(tmp_path, monkeypatch):
    calls = _run_with_mark(tmp_path, monkeypatch, "approved", '{"tickers": ["000660"]}')
    assert [o["ticker"] for o in calls[0]] == ["000660"]


def test_app_pass_means_no_orders_even_with_telegram_yes(tmp_path, monkeypatch):
    calls = _run_with_mark(tmp_path, monkeypatch, "skipped", "pass", telegram=True)
    assert calls == []


def test_live_needs_its_own_approval_phrase():
    paper_yes = _updates([_msg(42, "승인 2026-12-14")])
    assert not orders.telegram_approved("t", "42", "2026-12-14", client=paper_yes, word="실전 승인")
    live_yes = _updates([_msg(42, "실전 승인 2026-12-14")])
    assert orders.telegram_approved("t", "42", "2026-12-14", client=live_yes, word="실전 승인")
    live_yes = _updates([_msg(42, "실전 승인 2026-12-14")])
    assert not orders.telegram_approved("t", "42", "2026-12-14", client=live_yes)


def test_approval_word_follows_the_account(monkeypatch):
    monkeypatch.setenv("KIS_ENV", "live")
    assert orders.approval_word() == "실전 승인"
    monkeypatch.setenv("KIS_ENV", "paper")
    assert orders.approval_word() == "승인"
