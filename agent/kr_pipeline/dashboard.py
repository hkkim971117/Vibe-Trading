"""Single-file, phone-friendly HTML view of one pipeline result.

No external assets or scripts: the file opens offline, inside Telegram's
viewer or any browser. Every value that came from data (names, filing tags)
is HTML-escaped.
"""

from __future__ import annotations

from html import escape

_STAGE_KO = {
    "universe": "종목",
    "market_gate": "시장",
    "flows": "수급",
    "disclosures": "공시",
    "vcp": "VCP",
    "plan": "계획표",
    "liquidity": "거래대금",
    "sizing": "비중",
}
_RISK_KO = {"low": "낮음", "moderate": "보통", "high": "높음", "critical": "위기"}
_FTD_KO = {
    "no_correction": "조정 없음",
    "rally_attempt": "반등 시도",
    "confirmed": "바닥 확인",
    "downtrend": "하락 중",
    "insufficient_data": "데이터 부족",
}

_CSS = """
:root{--bg:#f6f6f4;--card:#fff;--ink:#1d1d1b;--mute:#6b6b66;--line:#e4e3de;
--ok:#1f7a4d;--bad:#b3261e;--warn:#9a6700;--accent:#2f5bd3}
@media (prefers-color-scheme:dark){:root{--bg:#141413;--card:#1f1f1d;--ink:#ecebe6;
--mute:#a3a29b;--line:#33332f;--ok:#5bc48c;--bad:#f2766b;--warn:#e0b44a;--accent:#8aa8ff}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);
font:15px/1.5 -apple-system,BlinkMacSystemFont,"Apple SD Gothic Neo","Malgun Gothic",sans-serif}
main{max-width:720px;margin:0 auto;padding:16px}
h1{font-size:20px;margin:4px 0 2px}h2{font-size:15px;margin:22px 0 8px;color:var(--mute);font-weight:600}
.sub{color:var(--mute);font-size:13px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px;margin:10px 0}
.verdict{display:flex;align-items:center;gap:10px;font-weight:600}
.dot{width:10px;height:10px;border-radius:50%;flex:none}
.ok{color:var(--ok)}.bad{color:var(--bad)}.warn{color:var(--warn)}
.bg-ok{background:var(--ok)}.bg-bad{background:var(--bad)}.bg-warn{background:var(--warn)}
.stats{display:grid;grid-template-columns:repeat(3,1fr);gap:8px}
.stat .v{font-size:20px;font-weight:650;font-variant-numeric:tabular-nums}.stat .k{color:var(--mute);font-size:12px}
.funnel{display:flex;flex-wrap:wrap;gap:4px;align-items:center;font-variant-numeric:tabular-nums}
.funnel span.n{font-weight:650}.funnel span.l{color:var(--mute);font-size:12px;margin-right:2px}
.funnel .arr{color:var(--mute)}
.cand .top{display:flex;justify-content:space-between;align-items:baseline;gap:8px}
.cand .name{font-weight:650}.cand .code{color:var(--mute);font-size:12px}
.cand .w{font-size:18px;font-weight:650;color:var(--accent);font-variant-numeric:tabular-nums}
.grid{display:grid;grid-template-columns:repeat(4,1fr);gap:6px;margin-top:10px;font-variant-numeric:tabular-nums}
.grid div{font-size:13px}.grid .k{display:block;color:var(--mute);font-size:11px}
.tags{margin-top:8px;color:var(--mute);font-size:12px}
ul.checks{list-style:none;padding:0;margin:0}ul.checks li{padding:6px 0;border-top:1px solid var(--line)}
ul.checks li:first-child{border-top:0}
.note{color:var(--mute);font-size:12px}
"""


def _won(v: float) -> str:
    return f"{v:,.0f}"


def _risk_class(level: str) -> str:
    return {"low": "ok", "moderate": "warn"}.get(level, "bad")


def _candidate(c: dict) -> str:
    p = c["plan"]
    tags = []
    if c.get("foreign_streak") or c.get("institution_streak"):
        tags.append(f"외국인 {c.get('foreign_streak', 0)}일 · 기관 {c.get('institution_streak', 0)}일 연속 순매수")
    disc = c.get("disclosures") or {}
    if disc.get("positive"):
        tags.append(f"호재 공시 {disc['positive']}건")
    if disc.get("caution"):
        tags.append(f"주의 공시 {disc['caution']}건")
    return (
        '<div class="card cand"><div class="top"><div>'
        f'<span class="name">{escape(str(c.get("name", "")))}</span> '
        f'<span class="code">{escape(str(c["ticker"]))} · {escape(str(c.get("market", "")))}</span></div>'
        f'<div class="w">{c.get("weight", 0):.1%}</div></div>'
        '<div class="grid">'
        f'<div><span class="k">진입</span>{_won(p["entry"])}</div>'
        f'<div><span class="k">손절</span><span class="bad">{_won(p["stop"])}</span></div>'
        f'<div><span class="k">목표</span><span class="ok">{_won(p["target"])}</span></div>'
        f'<div><span class="k">본전</span>{_won(p["breakeven"])}</div>'
        f'<div><span class="k">VCP</span>{c["vcp"]["score"]}</div>'
        f'<div><span class="k">손익비</span>{p["net_rr"]}</div>'
        f'<div><span class="k">상한가</span>{_won(p["upper_limit"])}</div>'
        f'<div><span class="k">하한가</span>{_won(p["lower_limit"])}</div>'
        "</div>" + (f'<div class="tags">{escape(" · ".join(tags))}</div>' if tags else "") + "</div>"
    )


def render_html(result: dict) -> str:
    """Return a complete HTML document for ``result`` from ``run_pipeline``."""
    gate = result["market_gate"]
    b = gate["breadth"]
    approved = result["approval"]["approved"]
    level = gate["risk_level"]

    funnel = []
    for i, s in enumerate(result["stages"]):
        if i:
            funnel.append('<span class="arr">→</span>')
        funnel.append(
            f'<span class="l">{_STAGE_KO.get(s["stage"], escape(s["stage"]))}</span><span class="n">{s["count"]:,}</span>'
        )

    ftd = " · ".join(
        f"{escape(k)} {_FTD_KO.get(v.get('status', ''), escape(str(v.get('status', ''))))}"
        for k, v in gate.get("follow_through", {}).items()
    )
    dist = " · ".join(f"{escape(k)} {v}일" for k, v in gate.get("distribution_days", {}).items())

    verdict_cls = "ok" if approved else "bad"
    verdict = "리스크 승인 통과" if approved else "승인 안 됨 (오늘은 매수 후보 없음)"
    if gate["blocked"]:
        verdict = "시장 위험으로 차단됨"

    picked = [c for c in result["candidates"] if c.get("weight", 0) > 0]
    reserve = [c for c in result["candidates"] if c.get("weight", 0) <= 0]
    cands = "".join(_candidate(c) for c in picked) or '<div class="card">오늘은 후보가 없습니다.</div>'
    if reserve:
        items = " · ".join(
            f'{escape(str(c.get("name", "")))} <span class="code">{escape(str(c["ticker"]))}</span>' for c in reserve
        )
        cands += f'<h2>예비 후보 (비중 밖)</h2><div class="card note">{items}</div>'
    checks = "".join(
        f'<li><span class="{"ok" if c["passed"] else "bad"}">{"통과" if c["passed"] else "실패"}</span> '
        f"{escape(str(c['detail']))}</li>"
        for c in result["approval"]["checks"]
    )
    notes = "".join(f"<li>{escape(str(n))}</li>" for n in result.get("notes", []))

    return f"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>국내장 후보 {escape(result["as_of"])}</title><style>{_CSS}</style></head>
<body><main>
<h1>국내장 후보 리포트</h1>
<div class="sub">{escape(result["as_of"])} 종가 기준 · 주문 없음</div>

<div class="card verdict"><span class="dot bg-{verdict_cls}"></span><span class="{verdict_cls}">{verdict}</span></div>

<h2>시장 상태</h2>
<div class="card"><div class="stats">
<div class="stat"><div class="v {_risk_class(level)}">{gate["top_risk"]}</div><div class="k">천장 위험 ({_RISK_KO.get(level, escape(level))})</div></div>
<div class="stat"><div class="v">{b["score"]}</div><div class="k">시장폭 점수</div></div>
<div class="stat"><div class="v">{b["pct_above_50d"]}%</div><div class="k">50일선 위 종목</div></div>
</div>
<div class="note" style="margin-top:10px">분배일 {dist or "-"} · {ftd or "-"} · 신고가 {b["new_highs"]} / 신저가 {b["new_lows"]}</div></div>

<h2>단계별 종목 수</h2>
<div class="card funnel">{"".join(funnel)}</div>

<h2>후보 · 현금 {result["cash"]:.0%}</h2>
{cands}

<h2>리스크 승인</h2>
<div class="card"><ul class="checks">{checks}</ul></div>

{f'<h2>데이터 메모</h2><div class="card"><ul class="note">{notes}</ul></div>' if notes else ""}
<p class="note">이 리포트는 주문을 보내지 않습니다. 주문은 승인된 날만, 모의투자 계좌로, 사람이 확인한 뒤에 나갑니다.
교육·연구용 결과이며 투자 권유가 아닙니다.</p>
</main></body></html>
"""
