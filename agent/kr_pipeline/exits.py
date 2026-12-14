"""Stop / target exits for positions bought by ``kr_pipeline.orders``.

Run during market hours (e.g. every 10 minutes). Each run:

* reads holdings, today's resting orders and last prices from KIS;
* for every held name that has saved levels (``levels.json``):
  - price at or below the stop -> cancel its resting sells, sell at market;
  - otherwise make sure a limit sell for the whole holding rests at the target.

KIS offers no server-side stop orders for domestic cash equities through
this API, so the stop is only as fresh as the last run. Paper by default;
live needs ``KIS_ENV=live`` exactly like the buy step.

Usage (from ``agent/``)::

    python -m kr_pipeline.exits --levels state/levels.json            # dry run
    python -m kr_pipeline.exits --levels state/levels.json --execute
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path


class ExitError(RuntimeError):
    """An exit gate failed."""


# --------------------------------------------------------------------------- #
# Pure decisions
# --------------------------------------------------------------------------- #
def decide_actions(
    positions: list[dict], open_orders: list[dict], quotes: dict[str, float], levels: dict
) -> list[dict]:
    """Return ordered broker actions for the current state."""
    actions: list[dict] = []
    for pos in positions:
        ticker = str(pos["symbol"])
        qty = int(float(pos.get("quantity") or 0))
        lv = levels.get(ticker)
        price = quotes.get(ticker)
        if qty < 1 or not lv or not price:
            continue
        sells = [o for o in open_orders if str(o.get("symbol")) == ticker and o.get("side") == "sell"]
        resting = sum(int(float(o.get("remaining_quantity") or 0)) for o in sells)
        cancels = [
            {
                "kind": "cancel",
                "ticker": ticker,
                "order_id": str(o["order_id"]),
                "order_branch": str(o.get("order_branch", "")),
            }
            for o in sells
        ]
        if price <= float(lv["stop"]):
            actions += cancels
            actions.append({"kind": "stop", "ticker": ticker, "quantity": qty})
        elif resting < qty:
            actions += cancels
            actions.append({"kind": "target", "ticker": ticker, "quantity": qty, "price": int(lv["target"])})
    return actions


def merge_levels(levels: dict, plan: list[dict], as_of: str) -> dict:
    """Add stop/target levels for names in a new buy plan (newest wins)."""
    merged = dict(levels)
    for o in plan:
        if o.get("stop") and o.get("target"):
            merged[str(o["ticker"])] = {"stop": int(o["stop"]), "target": int(o["target"]), "as_of": as_of}
    return merged


def holdings_snapshot(positions: list[dict], levels: dict, now: int) -> dict:
    """What the phone app shows: each holding with its stop and target."""
    rows = []
    for p in positions:
        qty = float(p.get("quantity") or 0)
        if qty <= 0:
            continue
        t = str(p["symbol"])
        lv = levels.get(t, {})
        rows.append(
            {
                "ticker": t,
                "name": p.get("name", ""),
                "quantity": int(qty),
                "average_cost": p.get("average_cost"),
                "last": p.get("current_price"),
                "stop": lv.get("stop"),
                "target": lv.get("target"),
            }
        )
    return {"updated_at": int(now), "positions": rows}


def prune_levels(levels: dict, positions: list[dict], pending_buys: set[str] = frozenset()) -> dict:
    """Keep levels only for names still held or still waiting to be bought."""
    keep = {str(p["symbol"]) for p in positions if float(p.get("quantity") or 0) > 0} | set(pending_buys)
    return {t: v for t, v in levels.items() if t in keep}


def apply_actions(broker, actions: list[dict], dry_run: bool = False, live_enabled: bool = False) -> list[dict]:
    """Carry out ``actions`` on ``broker`` (paper unless live is enabled)."""
    if not getattr(broker, "is_paper", False) and not live_enabled:
        raise ExitError("refusing live (실전) exits: needs KIS_ENV=live")
    results = []
    for a in actions:
        if dry_run:
            results.append({"status": "dry_run", **a})
            continue
        if a["kind"] == "cancel":
            r = broker.cancel(a["order_id"], a["order_branch"])
        elif a["kind"] == "stop":
            r = broker.sell_market(a["ticker"], a["quantity"])
        elif a["kind"] == "target":
            r = broker.sell_limit(a["ticker"], a["quantity"], a["price"])
        else:
            r = {"status": "error", "error": f"unknown action {a['kind']}"}
        results.append({**a, **r})
    return results


# --------------------------------------------------------------------------- #
# KIS broker (paper via the connector, live via its request helper)
# --------------------------------------------------------------------------- #
class KISBroker:
    def __init__(self, cfg):
        from src.trading.connectors.kis import sdk  # noqa: PLC0415

        self.sdk = sdk
        self.cfg = cfg
        self.is_paper = cfg.is_paper

    def positions(self) -> list[dict]:
        return self.sdk.get_positions(self.cfg)["positions"]

    def open_orders(self) -> list[dict]:
        return self.sdk.get_open_orders(self.cfg)["open_orders"]

    def quote(self, ticker: str) -> float | None:
        q = self.sdk.get_quote(ticker, config=self.cfg)
        return q["quote"]["last"] if q.get("status") == "ok" else None

    def _live_post(self, path: str, tr_id: str, body: dict) -> dict:
        try:
            payload = self.sdk._post(self.cfg, path, tr_id=tr_id, body=body)  # noqa: SLF001
        except (self.sdk.KISAPIError, self.sdk.KISConfigError) as exc:
            return {"status": "error", "error": str(exc)}
        return {"status": "ok", "order_id": (payload.get("output") or {}).get("ODNO", "")}

    def _sell(self, ticker: str, quantity: int, price: int | None) -> dict:
        if self.is_paper:
            return self.sdk.place_order(
                self.cfg,
                symbol=ticker,
                side="sell",
                quantity=quantity,
                order_type="limit" if price else "market",
                limit_price=price,
            )
        return self._live_post(
            "/uapi/domestic-stock/v1/trading/order-cash",
            self.sdk._TR_ORDER_SELL["live"],  # noqa: SLF001
            {
                "CANO": self.cfg.account_no,
                "ACNT_PRDT_CD": self.cfg.account_product_code,
                "PDNO": ticker,
                "ORD_DVSN": "00" if price else "01",
                "ORD_QTY": str(int(quantity)),
                "ORD_UNPR": str(int(price)) if price else "0",
                "EXCG_ID_DVSN_CD": "KRX",
            },
        )

    def sell_limit(self, ticker: str, quantity: int, price: int) -> dict:
        return self._sell(ticker, quantity, price)

    def sell_market(self, ticker: str, quantity: int) -> dict:
        return self._sell(ticker, quantity, None)

    def cancel(self, order_id: str, order_branch: str) -> dict:
        if self.is_paper:
            return self.sdk.cancel_order(self.cfg, order_id, order_branch=order_branch)
        return self._live_post(
            "/uapi/domestic-stock/v1/trading/order-rvsecncl",
            self.sdk._TR_ORDER_CANCEL["live"],  # noqa: SLF001
            {
                "CANO": self.cfg.account_no,
                "ACNT_PRDT_CD": self.cfg.account_product_code,
                "KRX_FWDG_ORD_ORGNO": order_branch,
                "ORGN_ODNO": order_id,
                "ORD_DVSN": "00",
                "RVSE_CNCL_DVSN_CD": "02",
                "ORD_QTY": "0",
                "ORD_UNPR": "0",
                "QTY_ALL_ORD_YN": "Y",
                "EXCG_ID_DVSN_CD": "KRX",
            },
        )


def _summary(results: list[dict], dry_run: bool) -> str:
    words = {"stop": "손절 매도(시장가)", "target": "목표가 매도 주문", "cancel": "기존 매도 주문 취소"}
    from kr_pipeline.orders import _live_requested  # noqa: PLC0415

    kind = "실전" if _live_requested() else "모의투자"
    lines = [f"{kind} 손절·목표 관리" + (" (시험)" if dry_run else "")]
    for r in results:
        what = words.get(r["kind"], r["kind"])
        extra = f" {r.get('quantity', '')}주" if r["kind"] != "cancel" else ""
        if r["kind"] == "target":
            extra += f" @ {r['price']:,}"
        ok = r.get("status") in ("ok", "dry_run")
        lines.append(f"- {r['ticker']} {what}{extra} → {'완료' if ok else '실패: ' + str(r.get('error', ''))}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    from kr_pipeline import orders  # noqa: PLC0415 - shares the KIS env handling

    p = argparse.ArgumentParser(prog="kr_pipeline.exits", description="Stop / target exits (paper by default).")
    p.add_argument("--levels", required=True, help="levels.json written by the buy step")
    p.add_argument("--execute", action="store_true", help="send orders (default: dry run)")
    p.add_argument("--telegram", action="store_true", help="send a note to Telegram when something was done")
    p.add_argument("--holdings-out", default=None, help="write holdings + stop/target JSON for the phone app")
    args = p.parse_args(argv)

    path = Path(args.levels)
    levels = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if not levels:
        if args.holdings_out:  # nothing managed any more; don't leave old holdings on the app
            import time  # noqa: PLC0415

            Path(args.holdings_out).write_text(
                json.dumps({"updated_at": int(time.time()), "positions": []}), encoding="utf-8"
            )
        print("no saved levels; nothing to manage")
        return 0
    try:
        broker = KISBroker(orders._kis_config())  # noqa: SLF001
        positions = broker.positions()
        open_orders = broker.open_orders()
        quotes = {
            str(pos["symbol"]): broker.quote(str(pos["symbol"])) for pos in positions if str(pos["symbol"]) in levels
        }
        actions = decide_actions(positions, open_orders, quotes, levels)
        results = apply_actions(broker, actions, dry_run=not args.execute, live_enabled=orders._live_requested())  # noqa: SLF001
    except (ExitError, orders.OrderError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # KIS client errors
        print(f"error: KIS request failed ({type(exc).__name__})", file=sys.stderr)
        return 1

    pending = {str(o["symbol"]) for o in open_orders if o.get("side") == "buy"}
    if args.holdings_out:
        import time  # noqa: PLC0415

        out = Path(args.holdings_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(
            json.dumps(holdings_snapshot(positions, levels, now=time.time()), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    path.write_text(
        json.dumps(prune_levels(levels, positions, pending), ensure_ascii=False, indent=2), encoding="utf-8"
    )

    if not results:
        print("nothing to do")
        return 0
    text = _summary(results, dry_run=not args.execute)
    print(text)
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if args.telegram and token and chat:
        import httpx  # noqa: PLC0415

        try:
            httpx.post(
                f"https://api.telegram.org/bot{token}/sendMessage", data={"chat_id": chat, "text": text}, timeout=20.0
            )
        except httpx.HTTPError:
            print("warning: could not send Telegram note", file=sys.stderr)
    return 0 if all(r.get("status") in ("ok", "dry_run") for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
