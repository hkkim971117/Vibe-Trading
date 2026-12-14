"""Telegram delivery of the daily result: a short summary plus the HTML file.

Uses the Bot API directly (``sendMessage`` then ``sendDocument``). The bot
token is never included in raised errors or logs.
"""

from __future__ import annotations

from pathlib import Path

import httpx

TELEGRAM_API = "https://api.telegram.org"
HTTP_TIMEOUT_S = 30.0


class NotifyError(RuntimeError):
    """Telegram refused or could not be reached."""


def summary_text(result: dict) -> str:
    gate = result["market_gate"]
    counts = " → ".join(f"{s['count']:,}" for s in result["stages"])
    lines = [
        f"국내장 후보 {result['as_of']}",
        f"천장 위험 {gate['top_risk']} ({gate['risk_level']}) · 시장폭 {gate['breadth']['score']}"
        + (" · 차단됨" if gate["blocked"] else ""),
        f"종목 수: {counts}",
    ]
    for c in result["candidates"][:5]:
        p = c["plan"]
        lines.append(
            f"- {c['name']}({c['ticker']}) {c['weight']:.0%} 진입 {p['entry']:,.0f} 손절 {p['stop']:,.0f} 목표 {p['target']:,.0f}"
        )
    if not result["candidates"]:
        lines.append("오늘은 후보가 없습니다.")
    lines.append("리스크 승인: " + ("통과" if result["approval"]["approved"] else "안 됨"))
    lines.append("주문은 보내지 않았습니다. 자세한 내용은 첨부 파일을 여세요.")
    return "\n".join(lines)


def _check(resp: httpx.Response) -> None:
    try:
        data = resp.json()
    except ValueError:
        data = {}
    if resp.status_code != 200 or not data.get("ok"):
        raise NotifyError(f"Telegram error {resp.status_code}: {data.get('description', 'unknown')}")


def send_telegram(token: str, chat_id: str, result: dict, html_path: Path, client: httpx.Client | None = None) -> None:
    """Send the summary text and attach the HTML dashboard."""
    own = client is None
    client = client or httpx.Client(timeout=HTTP_TIMEOUT_S)
    base = f"{TELEGRAM_API}/bot{token}"
    try:
        try:
            _check(client.post(f"{base}/sendMessage", data={"chat_id": chat_id, "text": summary_text(result)}))
            with open(html_path, "rb") as fh:
                _check(
                    client.post(
                        f"{base}/sendDocument",
                        data={"chat_id": chat_id},
                        files={"document": (Path(html_path).name, fh, "text/html")},
                    )
                )
        except httpx.HTTPError as exc:
            raise NotifyError(f"Telegram unreachable: {type(exc).__name__}") from None
    finally:
        if own:
            client.close()
