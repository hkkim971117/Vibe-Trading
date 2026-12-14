"""Stop / target exit monitor: pure decisions plus a fake broker."""

from __future__ import annotations

import pytest

from kr_pipeline import exits

LEVELS = {"005930": {"stop": 67_000, "target": 76_000, "as_of": "2026-12-14"}}


def _pos(qty=10):
    return [{"symbol": "005930", "quantity": qty}]


def test_places_target_sell_when_none_is_resting():
    actions = exits.decide_actions(_pos(), [], {"005930": 70_000}, LEVELS)
    assert actions == [{"kind": "target", "ticker": "005930", "quantity": 10, "price": 76_000}]


def test_does_nothing_when_target_already_covers_holding():
    resting = [{"symbol": "005930", "side": "sell", "remaining_quantity": 10, "order_id": "9", "order_branch": "1"}]
    assert exits.decide_actions(_pos(), resting, {"005930": 70_000}, LEVELS) == []


def test_replaces_target_when_holding_grew():
    resting = [{"symbol": "005930", "side": "sell", "remaining_quantity": 4, "order_id": "9", "order_branch": "1"}]
    actions = exits.decide_actions(_pos(10), resting, {"005930": 70_000}, LEVELS)
    assert [a["kind"] for a in actions] == ["cancel", "target"]
    assert actions[1]["quantity"] == 10


def test_stop_cancels_resting_sells_then_sells_at_market():
    resting = [{"symbol": "005930", "side": "sell", "remaining_quantity": 10, "order_id": "9", "order_branch": "1"}]
    actions = exits.decide_actions(_pos(), resting, {"005930": 66_900}, LEVELS)
    assert actions == [
        {"kind": "cancel", "ticker": "005930", "order_id": "9", "order_branch": "1"},
        {"kind": "stop", "ticker": "005930", "quantity": 10},
    ]


def test_ignores_holdings_without_levels_and_missing_quotes():
    pos = [{"symbol": "000660", "quantity": 3}, {"symbol": "005930", "quantity": 10}]
    assert exits.decide_actions(pos, [], {}, LEVELS) == []
    assert exits.decide_actions(pos[:1], [], {"000660": 1}, LEVELS) == []


def test_buy_orders_are_not_treated_as_exits():
    resting = [{"symbol": "005930", "side": "buy", "remaining_quantity": 5, "order_id": "1", "order_branch": "1"}]
    actions = exits.decide_actions(_pos(), resting, {"005930": 70_000}, LEVELS)
    assert [a["kind"] for a in actions] == ["target"]


def test_prune_levels_drops_names_no_longer_held():
    levels = {**LEVELS, "000660": {"stop": 1, "target": 2, "as_of": "2026-12-10"}}
    assert set(exits.prune_levels(levels, _pos(), pending_buys={"035720"})) == {"005930"}
    levels["035720"] = {"stop": 1, "target": 2, "as_of": "2026-12-14"}
    assert set(exits.prune_levels(levels, _pos(), pending_buys={"035720"})) == {"005930", "035720"}


def test_merge_levels_from_order_plan():
    plan = [{"ticker": "000660", "stop": 170_000, "target": 200_000}]
    merged = exits.merge_levels(LEVELS, plan, "2026-12-15")
    assert merged["000660"] == {"stop": 170_000, "target": 200_000, "as_of": "2026-12-15"}
    assert merged["005930"] == LEVELS["005930"]


class FakeBroker:
    def __init__(self, live=False):
        self.is_paper = not live
        self.calls = []

    def cancel(self, order_id, order_branch):
        self.calls.append(("cancel", order_id))
        return {"status": "ok"}

    def sell_limit(self, ticker, quantity, price):
        self.calls.append(("sell_limit", ticker, quantity, price))
        return {"status": "ok"}

    def sell_market(self, ticker, quantity):
        self.calls.append(("sell_market", ticker, quantity))
        return {"status": "ok"}


def test_apply_runs_actions_in_order():
    broker = FakeBroker()
    actions = [
        {"kind": "cancel", "ticker": "005930", "order_id": "9", "order_branch": "1"},
        {"kind": "stop", "ticker": "005930", "quantity": 10},
        {"kind": "target", "ticker": "000660", "quantity": 2, "price": 200_000},
    ]
    results = exits.apply_actions(broker, actions)
    assert broker.calls == [("cancel", "9"), ("sell_market", "005930", 10), ("sell_limit", "000660", 2, 200_000)]
    assert all(r["status"] == "ok" for r in results)


def test_apply_refuses_live_broker_unless_enabled():
    with pytest.raises(exits.ExitError):
        exits.apply_actions(FakeBroker(live=True), [{"kind": "stop", "ticker": "005930", "quantity": 1}])
    assert exits.apply_actions(FakeBroker(live=True), [], live_enabled=True) == []


def test_dry_run_calls_nothing():
    broker = FakeBroker()
    results = exits.apply_actions(broker, [{"kind": "stop", "ticker": "005930", "quantity": 1}], dry_run=True)
    assert broker.calls == [] and results[0]["status"] == "dry_run"


def test_holdings_snapshot_for_the_app():
    from kr_pipeline.exits import holdings_snapshot

    positions = [
        {"symbol": "005930", "name": "삼성전자", "quantity": 3, "average_cost": 70000, "current_price": 71000},
        {"symbol": "000660", "name": "SK하이닉스", "quantity": 0, "average_cost": 0, "current_price": 0},
    ]
    levels = {"005930": {"stop": 67000, "target": 76000, "as_of": "2026-12-14"}}
    snap = holdings_snapshot(positions, levels, now=1_700_000_000)
    assert snap["updated_at"] == 1_700_000_000
    assert snap["positions"] == [
        {
            "ticker": "005930",
            "name": "삼성전자",
            "quantity": 3,
            "average_cost": 70000,
            "last": 71000,
            "stop": 67000,
            "target": 76000,
        }
    ]
