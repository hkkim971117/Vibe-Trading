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


_LEVEL_KO = {"low": "낮음", "moderate": "보통", "high": "높음", "critical": "위기"}
_LEVEL_ADVICE = {
    "low": "분위기 양호, 평소대로",
    "moderate": "무난한 편, 비중은 평소대로",
    "high": "조심할 때, 비중을 줄이는 편이 좋음",
    "critical": "위험 신호 많음, 신규 매수는 쉬는 편이 좋음",
}
_FTD_KO = {
    "confirmed": "반등 확인됨",
    "rally_attempt": "반등 시도 중",
    "downtrend": "하락 추세",
    "no_correction": "큰 조정 없음",
}
_PROXY_KO = {"069500": "KOSPI", "229200": "KOSDAQ"}


def market_lines(gate: dict) -> list[str]:
    """Describe the market in plain Korean for the Telegram summary."""
    level = gate.get("risk_level", "")
    lines = [
        f"시장 상태: {_LEVEL_KO.get(level, level)} (천장 위험 {gate['top_risk']}/100) · {_LEVEL_ADVICE.get(level, '')}",
        f"시장폭 {gate['breadth']['score']}/100 (높을수록 오르는 종목이 많음)",
    ]
    parts = []
    for code, ftd in (gate.get("follow_through") or {}).items():
        status = _FTD_KO.get(ftd.get("status", ""))
        if status:
            dist = (gate.get("distribution_days") or {}).get(code)
            extra = f", 매도 우위일 {dist}일" if dist is not None else ""
            parts.append(f"{_PROXY_KO.get(code, code)} {status}{extra}")
    if parts:
        lines.append(" · ".join(parts))
    if gate.get("blocked"):
        lines.append("시장 위험이 커서 오늘은 종목 선별을 멈췄습니다.")
    return lines


def summary_text(result: dict) -> str:
    gate = result["market_gate"]
    counts = " → ".join(f"{s['count']:,}" for s in result["stages"])
    lines = [f"국내장 후보 {result['as_of']}", *market_lines(gate), f"종목 수: {counts}"]
    for c in result["candidates"][:5]:
        p = c["plan"]
        lines.append(
            f"- {c['name']}({c['ticker']}) {c['weight']:.0%} 진입 {p['entry']:,.0f} 손절 {p['stop']:,.0f} 목표 {p['target']:,.0f}"
        )
    if not result["candidates"]:
        lines.append("오늘은 후보가 없습니다.")
    lines.append("리스크 승인: " + ("통과" if result["approval"]["approved"] else "안 됨"))
    if result["approval"]["approved"] and result["candidates"]:
        lines.append(
            f"주문하려면 이 봇에 보내세요 (다음 날 08:40 지정가): 모의 '승인 {result['as_of']}' / "
            f"실전 '실전 승인 {result['as_of']}'. 앱에서 종목을 골라 승인해도 됩니다."
        )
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
