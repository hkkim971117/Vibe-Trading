# kr_pipeline — 국내장(KRX) 일일 후보 파이프라인

코스피·코스닥 종목을 매일 장 마감 후 아래 순서로 걸러 후보 리포트를 만듭니다.
TradingAgents, Kronos, Vibe-Trading, claude-trading-skills, day-trader-skill의
아이디어를 한국장 규칙(호가 단위, ±30% 가격제한, 2026년 거래세 0.20%, 외국인·기관
수급, DART 공시)에 맞게 다시 구현했습니다.

| 단계 | 하는 일 | 기본값 |
| --- | --- | --- |
| 종목 가져오기 | KRX 코스피+코스닥, 스팩 제외 (ETF는 원래 목록에 없음) | |
| 시장 게이트 | 시장폭, 분배일(KODEX 200 / KODEX 코스닥150), 바닥 확인(FTD), 천장 위험 점수 | `annotate` (표시만). `block`이면 위험 high 이상일 때 0종목 |
| 수급 연속 | 외국인·기관 연속 순매수 일수 | `either` 4일 / `both` 3일 |
| 공시 분류 | OpenDART 최근 10일 공시 제목을 호재/악재/주의로 분류, 악재 제외 | 키 없으면 건너뜀 |
| VCP | 고점 근접, 추세, 변동성 수축, 거래량 감소 각 25점 | 60점 이상 |
| KRX 계획표 | 다음 거래일 상·하한가, 손절(ATR×1.5), 목표(2R), 본전, 비용 후 손익비 | 1.5 이상, 상하한가 마감 제외 |
| 비중 | 상위 5종목 점수 비례 80%, 현금 20%, 종목당 20% 상한 | |
| 리스크 승인 | 시장 게이트, 종목 비중, 코스닥 비중 40%, 20일 평균 거래대금 10억, 종목 수 | 모두 통과해야 승인 |

**이 모듈은 주문을 보내지 않습니다.** 결과의 `orders_sent`는 항상 0입니다.
주문 단계는 다음 작업에서, 승인된 리포트만 한국투자증권 **모의투자** 계좌로,
사람이 확인한 뒤에 나가도록 따로 붙입니다.

## 설치

```bash
pip install -e .          # vibe-trading 자체
pip install "pykrx>=1.2"  # KRX 데이터
```

## 키 설정 (본인 PC의 `agent/.env`에만)

```
KRX_ID=data.krx.co.kr 아이디
KRX_PW=data.krx.co.kr 비밀번호
OPENDART_API_KEY=OpenDART 인증키   # 선택
```

`agent/.env`는 git에 올라가지 않습니다. 키를 채팅이나 커밋에 넣지 마세요.

## 실행 (`agent/` 폴더에서)

```bash
# 오늘 기준 (휴장일이면 직전 거래일)
python -m kr_pipeline --out reports/kr

# 날짜 지정, 시장이 나쁘면 0종목, 외국인·기관 동반 매수만
python -m kr_pipeline --as-of 2026-12-14 --gate-mode block --flow-mode both

# 저장된 스냅샷으로 네트워크 없이 다시 돌리기
python -m kr_pipeline --snapshot reports/kr/snapshot_2026-12-14
```

결과는 `reports/kr/kr_pipeline_<날짜>.md`와 `.json`에 저장되고, 그날 쓴 데이터는
`reports/kr/snapshot_<날짜>/`에 남아 같은 결과를 다시 만들 수 있습니다.
첫 실행은 약 260거래일 시세를 받느라 몇 분 걸리고, 이후에는 하루치만 받습니다.

## 알려진 한계

- 시세는 KRX 일별 시세(수정주가 아님)라 최근 액면분할·병합 종목은 VCP 점수가 틀릴 수 있습니다.
- 공시 분류는 제목 키워드 규칙이라 본문 내용은 보지 않습니다.
- 시장 게이트 점수 기준은 미국 스킬의 개념을 옮긴 것으로, 한국장에서 따로 검증하지 않았습니다.
- 교육·연구용이며 투자 권유가 아닙니다.
