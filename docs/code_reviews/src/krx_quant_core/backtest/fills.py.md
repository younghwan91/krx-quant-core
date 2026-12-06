# `src/krx_quant_core/backtest/fills.py` — 심층 리뷰

> 기준 커밋 c25c58d · 62줄 · 틱 체결가로 내 지정가 체결 여부를 판정하는 순수 함수(`touch` 낙관 vs `through` 보수)

## 1. 역할과 위치

scalp-it 은 같은 판정을 가상 포지션 회계(`realtime/risk_guard.py` `RiskGuard._advance`)와 dry-run 주문 실행기(`realtime/order_executor.py`
`_is_buy_filled`·`_check_sell_fill`) 두 곳에 들고 있다가 기준이 갈려 같은 틱열에서 서로 다른 체결을 기록했다(2026-08-25 사고). 그래서 판정식을
순수 함수 하나로 올렸다(`fills.py:1-7`). 호가 큐 위치는 모른다 — 대기열 모델은 `backtest.lob.queue` 몫이다.

사용처:
- `execution/paper.py:33` — `PaperBroker` 가 시세마다 판정(리플레이·페이퍼 체결의 정본).
- `backtest/replay.py:38` — `FillBasis` 타입.
- `backtest/__init__.py:15` 재수출.
- 테스트 `tests/backtest/test_backtest_fills.py`.

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `FillBasis` | `Literal["through", "touch"]` | — | — | 타입 |
| `FILL_BASES` | `tuple[str, ...] = ("through", "touch")` | — | — | 허용 값 |
| `EPS` | `1e-9` | — | — | scalp-it `_EPS` 와 같은 값 |
| `limit_buy_filled` | `(limit: float, trade_price: float, basis="through") -> bool` | bool | `ValueError`(알 수 없는 basis) | |
| `limit_sell_filled` | `(limit, trade_price, basis="through") -> bool` | bool | `ValueError` | |
| `_check` | `(basis: str) -> None` | — | `ValueError` | 사적 |

`__all__`(`fills.py:29`) 5개, 전부 `backtest` 에서 재수출.

## 3. 함수·클래스별 상세

### `_check(basis)` — `fills.py:38-40`

`basis not in FILL_BASES` 면 `ValueError`. 원본은 알 수 없는 문자열을 실행기는 through 로, 회계는 touch 로 조용히 읽어 **서로 반대**였다 —
여기서는 예외로 바꿨다. 두 원본 모두 CLI `choices` 로 막혀 있어 유효 입력에서는 동일(`:20-22`).

### `limit_buy_filled(limit, trade_price, basis="through")` — `fills.py:43-51`

- through(기본): `trade_price < limit − EPS` — 체결가가 내 매수가 **아래로 관통**해야 체결(그 가격 대기열이 다 비워졌다는 가정).
- touch: `trade_price <= limit + EPS` — 닿기만 하면 체결(큐 맨 앞 가정).
- 여유 `EPS` 방향: through 는 더 엄격하게(−), touch 는 더 너그럽게(+)(`:17-18`).
- 엣지: nan(어느 쪽이든) → 비교가 모두 False → **미체결**. inf 는 일반 비교. 단위는 원(가격) — EPS 1e-9 는 원 단위 부동소수 오차 흡수용이고,
  호가 단위(≥1원)보다 훨씬 작아 판정에 실질 영향이 없다. `basis` 검사가 매 호출마다 일어난다(튜플 멤버십, 상수 비용).
- 복잡도 O(1).

### `limit_sell_filled(limit, trade_price, basis="through")` — `fills.py:54-62`

매수와 대칭: through `trade_price > limit + EPS`, touch `trade_price >= limit − EPS`. nan → 미체결.

## 4. 데이터 흐름 명세

```
지정가 limit (원, float) ─┐
틱 체결가 trade_price (원) ─┼─> limit_{buy,sell}_filled ─> bool (체결 간주 여부)
basis ∈ {"through","touch"} ┘
상류: execution.paper.PaperBroker (Trade/Bar/Quote 이벤트의 가격), scalp-it 실시간 회계·실행기
하류: PaperBroker 의 Fill 생성 → OrderManager.sync → PositionBook
```

## 5. 상태·동시성·I/O

없음. 순수 함수, 스레드 안전.

## 6. 불변 조건과 계약

- `through ⇒ touch`(through 로 체결이면 touch 로도 체결) — 테스트 `test_through_implies_touch`.
- EPS 값과 비교 방향은 scalp-it 원본과 같아야 한다(수치 동일성).
- 기본값은 through(scalp-it 감사의 "through 를 실전 기대로" 요구, `:13-15`).

## 7. 리뷰 소견

1. [Info] nan 가격의 조용한 미체결 — `fills.py:50-51,61-62`. 체결가나 지정가가 nan 이면 예외 없이 False 다. 상류(PaperBroker)가 nan 을 걸러낸다면
   무해하고, 미체결 쪽이 보수적이다. 판정 함수 계약으로 docstring 에 한 줄 적어 둘 만하다.

## 8. 테스트 커버리지

- `tests/backtest/test_backtest_fills.py`
  - `:17`, `:27` 매수·매도 basis 별 진리표(파라미터화).
  - `:32` 기본 basis through, `:37` EPS 경계(scalp-it 값), `:47` through ⇒ touch, `:55` 알 수 없는 basis 예외.
- 간접: `tests/backtest/test_replay.py:141`(`test_bar_replay_resting_limit_needs_close_through`)가 PaperBroker 경유로 through 판정을 확인.
- 미검증: nan 입력.
