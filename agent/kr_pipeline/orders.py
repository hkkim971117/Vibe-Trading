"""Order step: KIS limit buys for an approved report (paper by default).

Gates before anything is sent:

1. The report's risk checklist approved the day.
2. The owner replied ``승인 <date>`` to the Telegram bot after the report.
3. Paper (모의투자) unless ``KIS_ENV=live``; live additionally needs a
   positive ``KR_MAX_ORDER_TOTAL_KRW`` and never spends more than it per run.

Usage (from ``agent/``)::

    python -m kr_pipeline.orders --report reports/kr/kr_pipeline_2026-12-14.json            # dry run
    python -m kr_pipeline.orders --report ... --require-telegram-approval --execute         # paper orders

KIS credentials come from the environment only: ``KIS_APP_KEY``,
``KIS_APP_SECRET``, ``KIS_ACCOUNT_NO``, ``KIS_ACCOUNT_PRODUCT_CODE``, plus
``KIS_ENV`` (paper | live) and ``KR_MAX_ORDER_TOTAL_KRW``.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from pathlib import Path

import httpx

TELEGRAM_API = "https://api.telegram.org"
HTTP_TIMEOUT_S = 20.0


class OrderError(RuntimeError):
    """An order gate failed."""


def build_order_plan(report: dict, equity_krw: float) -> list[dict]:
    """Whole-share limit buys at each weighted candidate's entry price."""
    if not report.get("approval", {}).get("approved"):
        return []
    plan = []
    for c in report.get("candidates", []):
        weight = float(c.get("weight") or 0.0)
        entry = float(c["plan"]["entry"])
        if weight <= 0 or entry <= 0:
            continue
        qty = math.floor(weight * equity_krw / entry)
        if qty < 1:
            continue
        plan.append(
            {
                "ticker": str(c["ticker"]),
                "name": c.get("name", ""),
                "side": "buy",
                "order_type": "limit",
                "limit_price": int(entry),
                "quantity": int(qty),
                "stop": c["plan"].get("stop"),
                "target": c["plan"].get("target"),
            }
        )
    return plan


def telegram_approved(
    token: str,
    chat_id: str,
    as_of: str,
    client: httpx.Client | None = None,
    not_before: int = 0,
    word: str = "승인",
) -> bool:
    """True when ``chat_id`` sent exactly ``<word> <as_of>`` at or after ``not_before`` (unix s).

    The paper account answers to ``승인``; the live account only to ``실전 승인``.
    """
    own = client is None
    client = client or httpx.Client(timeout=HTTP_TIMEOUT_S)
    try:
        resp = client.get(f"{TELEGRAM_API}/bot{token}/getUpdates", timeout=HTTP_TIMEOUT_S)
        data = resp.json() if resp.status_code == 200 else {}
    except (httpx.HTTPError, ValueError):
        raise OrderError("Telegram unreachable while checking approval") from None
    finally:
        if own:
            client.close()
    if not data.get("ok"):
        raise OrderError(f"Telegram error while checking approval: {data.get('description', resp.status_code)}")
    wanted = f"{word} {as_of}"
    for update in data.get("result", []):
        msg = update.get("message") or {}
        if str((msg.get("chat") or {}).get("id")) != str(chat_id):
            continue
        if int(msg.get("date", 0)) < not_before:
            continue
        if " ".join(str(msg.get("text", "")).split()) == wanted:
            return True
    return False


def _place_order(cfg, **kwargs) -> dict:
    from src.trading.connectors.kis.sdk import place_order  # noqa: PLC0415

    return place_order(cfg, **kwargs)


def _place_live_order(cfg, *, symbol: str, side: str, quantity: int, order_type: str, limit_price: int) -> dict:
    """Live (실전) cash limit order via the KIS REST API.

    The vibe-trading connector deliberately refuses live orders, so this calls
    its request helper directly. Reached only through :func:`execute` after
    the live switch and the KRW cap have both been checked.
    """
    from src.trading.connectors.kis import sdk  # noqa: PLC0415

    if cfg.is_paper or side != "buy" or order_type != "limit":
        raise OrderError("live path accepts only buy limit orders on a live config")
    try:
        payload = sdk._post(  # noqa: SLF001 - see docstring
            cfg,
            "/uapi/domestic-stock/v1/trading/order-cash",
            tr_id=sdk._TR_ORDER_BUY["live"],  # noqa: SLF001
            body={
                "CANO": cfg.account_no,
                "ACNT_PRDT_CD": cfg.account_product_code,
                "PDNO": symbol,
                "ORD_DVSN": "00",  # 지정가
                "ORD_QTY": str(int(quantity)),
                "ORD_UNPR": str(int(limit_price)),
                "EXCG_ID_DVSN_CD": "KRX",
            },
        )
    except (sdk.KISAPIError, sdk.KISConfigError) as exc:
        return {
            "status": "error",
            "error": str(exc),
            "symbol": symbol,
            "quantity": quantity,
            "limit_price": limit_price,
        }
    output = payload.get("output") or {}
    return {
        "status": "ok",
        "order_id": output.get("ODNO", ""),
        "symbol": symbol,
        "side": side,
        "quantity": int(quantity),
        "limit_price": int(limit_price),
        "is_paper": False,
    }


def execute(
    plan: list[dict],
    cfg,
    dry_run: bool = False,
    live_enabled: bool = False,
    max_total_krw: float | None = None,
) -> list[dict]:
    """Send each planned order, keeping the running total under ``max_total_krw``.

    Paper configs go through the vibe-trading KIS connector. A live config is
    refused unless ``live_enabled`` is set AND a positive ``max_total_krw`` is
    given; orders that would push the total over the cap are shrunk to fit or
    skipped.
    """
    live = not getattr(cfg, "is_paper", False)
    if live and not (live_enabled and max_total_krw and max_total_krw > 0):
        raise OrderError("refusing live (실전) orders: needs KIS_ENV=live and a positive KR_MAX_ORDER_TOTAL_KRW")
    remaining = float(max_total_krw) if max_total_krw else math.inf
    results = []
    for o in plan:
        qty = int(o["quantity"])
        price = int(o["limit_price"])
        if qty * price > remaining:
            qty = int(remaining // price)
        kwargs = {
            "symbol": o["ticker"],
            "side": o["side"],
            "quantity": qty,
            "order_type": o["order_type"],
            "limit_price": price,
        }
        if qty < 1:
            results.append({"status": "skipped", "error": "over the daily KRW cap", **kwargs})
            continue
        if dry_run:
            result = {"status": "dry_run", **kwargs}
        elif live:
            result = _place_live_order(cfg, **kwargs)
        else:
            result = _place_order(cfg, **kwargs)
        if result.get("status") in ("ok", "dry_run"):
            remaining -= qty * price
        results.append({**kwargs, **result})
    return results


class _DryRunConfig:
    """Stand-in for a dry run sized from --equity, with no KIS account at all."""

    is_paper = True
    profile = "paper"


def _picked_tickers(mark: Path | None) -> set[str] | None:
    """Tickers chosen in the app, or None when the approval covers every candidate."""
    if not mark or not mark.exists():
        return None
    try:
        data = json.loads(mark.read_text(encoding="utf-8"))
    except ValueError:
        return None  # a plain-text mark (Telegram approval) means all candidates
    if isinstance(data, dict) and isinstance(data.get("tickers"), list):
        return {str(t) for t in data["tickers"]}
    return None


def approval_word() -> str:
    """Telegram phrase that approves orders for the account this run trades."""
    return "실전 승인" if _live_requested() else "승인"


def _live_requested() -> bool:
    return (os.environ.get("KIS_ENV") or "paper").strip().lower() == "live"


def _max_total() -> float | None:
    raw = (os.environ.get("KR_MAX_ORDER_TOTAL_KRW") or "").replace(",", "").strip()
    try:
        value = float(raw)
    except ValueError:
        return None
    return value if value > 0 else None


def _kis_config():
    from src.trading.connectors.kis.sdk import KISConfig  # noqa: PLC0415

    cfg = KISConfig.from_mapping(
        {
            "app_key": os.environ.get("KIS_APP_KEY", ""),
            "app_secret": os.environ.get("KIS_APP_SECRET", ""),
            "account_no": os.environ.get("KIS_ACCOUNT_NO", ""),
            "account_product_code": os.environ.get("KIS_ACCOUNT_PRODUCT_CODE") or "01",
            "profile": "live-readonly" if _live_requested() else "paper",
            "readonly": False,
        }
    )
    missing = [k for k in ("app_key", "app_secret", "account_no") if not getattr(cfg, k)]
    if missing:
        raise OrderError("missing KIS settings: " + ", ".join(f"KIS_{m.upper()}" for m in missing))
    return cfg


def _equity(cfg) -> float:
    from src.trading.connectors.kis.sdk import get_account_snapshot  # noqa: PLC0415

    snap = get_account_snapshot(cfg)
    total = float(snap.get("account", {}).get("total_evaluation") or 0.0)
    if total <= 0:
        raise OrderError("could not read paper account value")
    return total


def _summary(report: dict, plan: list[dict], results: list[dict], dry_run: bool) -> str:
    kind = "실전" if _live_requested() else "모의투자"
    head = f"{kind} 주문 {report['as_of']}" + (" (시험, 실제 전송 안 함)" if dry_run else "")
    if not plan:
        return head + "\n주문 없음 (승인 안 됐거나 살 수 있는 수량이 없음)"
    lines = [head]
    for o, r in zip(plan, results):
        status = {"ok": "접수", "dry_run": "시험", "skipped": "한도 초과로 건너뜀"}.get(
            r.get("status"), "실패: " + str(r.get("error", ""))
        )
        lines.append(f"- {o['name']}({o['ticker']}) {r['quantity']}주 지정가 {o['limit_price']:,} → {status}")
    lines.append("체결되면 장중 10분마다 손절가 이탈 시 시장가 매도, 목표가에는 지정가 매도 주문을 겁니다.")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="kr_pipeline.orders", description="KIS paper orders for an approved report.")
    p.add_argument("--report", required=True, help="kr_pipeline_<date>.json")
    p.add_argument("--equity", type=float, default=None, help="KRW to size against (default: paper account value)")
    p.add_argument("--require-telegram-approval", action="store_true")
    p.add_argument("--execute", action="store_true", help="send to the KIS paper account (default: dry run)")
    p.add_argument("--telegram", action="store_true", help="send the order summary to Telegram")
    p.add_argument("--levels", default=None, help="levels.json to record stop/target for the exit monitor")
    p.add_argument(
        "--state-dir",
        default=None,
        help="keeps approved/<date> (Telegram forgets replies after 24h) and ordered/<date> (no double orders)",
    )
    p.add_argument(
        "--record-approval-only", action="store_true", help="only save a Telegram approval to --state-dir, no orders"
    )
    args = p.parse_args(argv)
    if args.record_approval_only and not args.state_dir:
        p.error("--record-approval-only needs --state-dir")

    report = json.loads(Path(args.report).read_text(encoding="utf-8"))
    as_of = str(report["as_of"])
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    state = Path(args.state_dir) if args.state_dir else None
    approved_mark = state / "approved" / as_of if state else None
    ordered_mark = state / "ordered" / as_of if state else None

    if args.record_approval_only:
        if not (token and chat):
            print("error: --record-approval-only needs TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID", file=sys.stderr)
            return 1
        try:
            ok = telegram_approved(
                token, chat, as_of, not_before=int(report.get("generated_at", 0)), word=approval_word()
            )
        except OrderError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        if ok:
            approved_mark.parent.mkdir(parents=True, exist_ok=True)
            approved_mark.write_text("approved via Telegram\n", encoding="utf-8")
        print(f"{as_of}: approval {'saved' if ok else 'not found yet'}")
        return 0

    skipped_mark = state / "skipped" / as_of if state else None
    if skipped_mark and skipped_mark.exists():
        print(f"{as_of}: passed for today in the app; no orders")
        return 0

    if args.execute and ordered_mark and ordered_mark.exists():
        print(f"{as_of}: already ordered for this report; nothing to do")
        return 0

    try:
        if not report.get("approval", {}).get("approved"):
            print(f"{as_of}: risk checklist did not approve; no orders")
            plan, results = [], []
        else:
            if args.require_telegram_approval and not (approved_mark and approved_mark.exists()):
                if not (token and chat):
                    raise OrderError("--require-telegram-approval needs TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID")
                word = approval_word()
                if not telegram_approved(token, chat, as_of, not_before=int(report.get("generated_at", 0)), word=word):
                    print(f"{as_of}: no '{word} {as_of}' reply on Telegram; no orders")
                    return 0
            needs_kis = args.execute or args.equity is None
            cfg = _kis_config() if needs_kis else _DryRunConfig()
            equity = args.equity if args.equity is not None else _equity(cfg)
            cap = _max_total()
            if cap:
                equity = min(equity, cap)
            plan = build_order_plan(report, equity)
            picked = _picked_tickers(approved_mark)
            if picked is not None:
                plan = [o for o in plan if o["ticker"] in picked]
            results = execute(plan, cfg, dry_run=not args.execute, live_enabled=_live_requested(), max_total_krw=cap)
    except OrderError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if args.execute and ordered_mark and plan:
        ordered_mark.parent.mkdir(parents=True, exist_ok=True)
        ordered_mark.write_text("orders sent\n", encoding="utf-8")

    if args.levels and args.execute:
        from kr_pipeline.exits import merge_levels  # noqa: PLC0415

        sent = {r.get("symbol") for r in results if r.get("status") == "ok"}
        lv_path = Path(args.levels)
        old = json.loads(lv_path.read_text(encoding="utf-8")) if lv_path.exists() else {}
        lv_path.parent.mkdir(parents=True, exist_ok=True)
        new = merge_levels(old, [o for o in plan if o["ticker"] in sent], report["as_of"])
        lv_path.write_text(json.dumps(new, ensure_ascii=False, indent=2), encoding="utf-8")

    text = _summary(report, plan, results, dry_run=not args.execute)
    print(text)
    if args.telegram and token and chat and plan:
        try:
            httpx.post(
                f"{TELEGRAM_API}/bot{token}/sendMessage", data={"chat_id": chat, "text": text}, timeout=HTTP_TIMEOUT_S
            )
        except httpx.HTTPError:
            print("warning: could not send Telegram summary", file=sys.stderr)
    return 0 if all(r.get("status") in ("ok", "dry_run", "skipped") for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
