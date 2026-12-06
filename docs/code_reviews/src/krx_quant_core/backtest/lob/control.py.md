# `src/krx_quant_core/backtest/lob/control.py` — 심층 리뷰

> 기준 커밋 c25c58d · 67줄 · 무작위 진입 대조군(같은 종목·날·보유 시간, 진입 초만 무작위)

## 1. 역할과 위치

scalp-it 82번 `common.random_control` 의 이식(사전등록 §6-6)이다(`control.py:1-8`). 전략 거래와 1:1 로 짝지어 "신호가 진입 시점을
고른 값어치"만 떼어 보는 대조군을 만든다 — 보유 시간 분포와 종목·날 구성은 전략과 같다. 난수 소비 순서를 원본과 같게 해서
같은 시드면 같은 대조 수익률이 나온다(`:6-7`).

사용처: `lob/__init__.py:22` 재수출. src 안 다른 호출자는 없다. 테스트 `tests/backtest/lob/test_lob_grid_golden.py:197-223`.
우위 판정 축(guide "우위 판정 축")의 매치드 널(`stats.matched_control`)과는 다른, 에피소드 내부 진입 시점 대조다.

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `DecisionBook` | `Protocol` — 속성 `secs`, `buy`, `sell` | — | — | 구조적 타입(런타임 검사 없음) |
| `random_entry_control` | `(keys, holds, books, *, cost: float, rng=82)` | `NDArray[float64]` (len = 거래 수) | `ValueError`(길이 불일치), `KeyError`(키 없음), `IndexError`(빈 secs) | 재수출 O |

`__all__ = ["DecisionBook", "random_entry_control"]` (`control.py:18`).

## 3. 함수·클래스별 상세

### `DecisionBook` — `control.py:21-29`

- 한 에피소드(종목·날)의 결정 행. 세 배열 길이가 같고 `secs` 는 오름차순이어야 한다(docstring, 검사 없음).
- `secs`: 결정 초(정수). `buy`: 그 행에서 사면 체결가(다음 초 매도1호가). `sell`: 그 행에서 팔면 체결가(다음 초 매수1호가).
- `Protocol` 에 `@runtime_checkable` 이 없어 `isinstance` 검사는 불가 — 순수 정적 타입 힌트.

### `random_entry_control(keys, holds, books, *, cost, rng=82)` — `control.py:32-67`

- 입력:
  - `keys`: 거래별 에피소드 키(예 `(day, code)`), 거래 순서대로.
  - `holds`: 거래별 보유 초(정수로 변환, `:60`).
  - `books`: 키 → `DecisionBook`.
  - `cost`: 왕복 비용률(비율). 원본처럼 수익률에서 한 번 뺀다.
  - `rng`: `np.random.Generator` 또는 시드. 기본 82(원본 시드).
- 알고리즘:
  1. `len(keys) != len(holds)` 면 `ValueError`(`:53-54`).
  2. `gen` = 받은 Generator 그대로, 아니면 `np.random.default_rng(rng)`(`:55`). Generator 를 넘기면 그 상태를 **소비**한다(호출부 상태 변경).
  3. `out` = nan 배열(`:56`).
  4. 거래 `k` 마다(`:57`, `zip(..., strict=True)`):
     1. `book = books[key]`(`:58`) — 없으면 `KeyError`.
     2. `secs = np.asarray(book.secs)`, `hold = int(hold_)`(`:59-60`).
     3. 후보 `cand = nonzero(secs + hold <= secs[-1])`(`:61`) — 진입 후 `hold` 초가 그 에피소드의 마지막 결정 초 안에 드는 행.
     4. 후보가 없으면 건너뜀(**난수를 소비하지 않음**, `:62-63`) — 원본과 같은 소비 순서.
     5. `i = gen.choice(cand)`(`:64`) — 균등 추출 1회.
     6. `j = min(searchsorted(secs, secs[i] + hold), len(secs)-1)`(`:65`) — 진입 후 `hold` 초 이상인 첫 행. 후보 조건상
        `secs[i]+hold <= secs[-1]` 이라 `searchsorted` 결과는 항상 `len-1` 이하이고 `min` 은 방어용이다.
     7. `out[k] = sell[j] / buy[i] - 1 - cost`(`:66`).
- 경계·엣지:
  - `secs` 가 비면 `secs[-1]` 에서 `IndexError`(`:61`).
  - `hold == 0`: `j` 는 `secs[i]` 이상인 첫 행 = `i`(초가 유일하면) → 같은 행에서 사고 파는 왕복(`sell[i]/buy[i]-1-cost`).
  - `hold < 0`: 모든 행이 후보가 되고 `j` 가 `i` 보다 앞설 수 있다 → **매수보다 앞선 시점에 매도**한 수익. 검사 없음.
  - `secs` 에 같은 초가 여러 번이면 `searchsorted`(left)가 그 초의 첫 행을 고른다.
  - `buy[i]` 가 0/nan 이면 inf/nan(파이썬 float 나눗셈, `buy[i] == 0.0` 이면 `ZeroDivisionError`). `float(book.buy[i])` 로 파이썬 float 로
    바꾼 뒤 나누므로 numpy 의 inf 가 아니라 **예외**다.
  - `holds` 가 float 이면 `int()` 로 0 방향 절삭.
- 복잡도: 거래당 O(len(secs)) (비교 마스크) + O(log) 탐색.
- 부수효과: Generator 상태 소비.

## 4. 데이터 흐름 명세

```
전략 거래 목록 ── keys[k]=(day,code), holds[k]=보유초 ─┐
에피소드별 결정 행 books[key] = {secs int[m], buy f64[m], sell f64[m]} ─┤
cost (round_trip_cost 결과, 비율) ───────────────────────┤
rng seed/Generator ──────────────────────────────────────┴─> random_entry_control
   └─> out f64[len(keys)] : 대조 순수익률(비율), 후보 없음 = nan
하류: 전략 순수익과의 차이(신호의 진입 시점 가치) — 소비 레포 사전등록 통계
```

## 5. 상태·동시성·I/O

- 전역 상태 없음. Generator 를 넘기면 그 객체의 상태가 바뀐다(같은 Generator 를 다른 계산과 공유하면 재현성이 호출 순서에 묶인다).
- 파일·환경변수·numba 없음(순수 파이썬 루프).

## 6. 불변 조건과 계약

- **난수 소비 순서 = 원본**: 거래 순서대로, 후보가 있을 때만 `choice` 1회. 이 순서를 바꾸면(예: 벡터화, 후보 없는 거래도 추출) 같은
  시드에서 결과가 달라진다.
- 비용은 한 번만 뺀다(비율 차감).

## 7. 리뷰 소견

1. [Low] `hold` 음수 미검증 — `control.py:60-66`. `holds` 에 음수가 섞이면(부호 실수·데이터 오염) 매수 이전 시점의 매도가로 수익을
   계산해 조용히 숫자를 낸다. 제안: `if hold < 0: raise ValueError(...)`. 유효 입력에서는 출력·난수 순서가 그대로다.
2. [Low] `buy[i] == 0` 이면 `ZeroDivisionError` — `control.py:66`. 파이썬 float 로 바꾼 뒤 나누어 numpy 의 inf/nan 의미가 아니다.
   DecisionBook 이 호가 없는 초를 0 으로 채우면 전체 호출이 터진다. 원본과 같은 동작인지는 테스트 대조 범위 밖이다. 제안: 호출부 계약
   (buy>0) 을 docstring 에 명시하거나 nan 처리 옵션.
3. [Info] 빈 에피소드(`secs` 길이 0) → `IndexError` — `control.py:61`. 후보 없음과 같게 nan 으로 처리하려면 `len(secs) == 0` 분기 추가
   (난수 미소비라 원본 순서와도 일치).

## 8. 테스트 커버리지

- `tests/backtest/lob/test_lob_grid_golden.py:197-223` — `_Ep` 에피소드로 원본 82번 구현과 같은 값(같은 시드)인지 대조.
- 미검증: `hold <= 0`, 빈 secs, Generator 직접 전달, 중복 초.
