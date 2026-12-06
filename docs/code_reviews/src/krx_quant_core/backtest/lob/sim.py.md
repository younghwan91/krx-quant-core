# `src/krx_quant_core/backtest/lob/sim.py` — 심층 리뷰

> 기준 커밋 c25c58d · 204줄 · 초 격자 경로 위 롱 에피소드 시뮬레이터(시장가 진입, 익절·손절·체결강도 꺾임·최대보유 청산)

## 1. 역할과 위치

scalp-it 82번 `dataset._strength_exit_labels`, 81번 `exit_at/trade`, 80-2번 `of_scratch.sim` 의 청산 판정을 한 njit 커널로 합쳤다
(`sim.py:1-5`). 기본값(지연 1초, 체결강도 꺾임 + 최대 보유, 손절·익절 없음)은 82번 라벨과 같은 숫자를 낸다. 체결 가정은 원본 그대로
**낙관적**이다(`sim.py:7-13`): 진입은 `t+latency` 초 매도1호가 전량, 청산은 판정 초 매수1호가, 익절만 지정가(그 초 체결 최고가가 목표가를
넘어야 목표가 체결), 호가 잔량·충격 무시.

위치: `backtest.lob` 의 소비 단계. 입력은 `grid.build_second_grid` 의 `path`(bid/ask/strength/hi). 비용은 `costs.model.round_trip_cost`.
사용처: `lob/__init__.py:60-68` 재수출, 테스트 `test_lob_grid_golden.py`, `test_lob_numba_parity.py`. src 안 다른 호출자 없음.

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `EXIT_NONE`/`EXIT_STRENGTH`/`EXIT_TIME`/`EXIT_STOP`/`EXIT_TAKE` | int 상수 0/1/2/3/4 | — | — | `SimResult.reason` 코드 |
| `SimResult` | frozen dataclass(`net`, `hold`, `reason`, `entry_price`, `exit_price`) | — | — | |
| `simulate_exits` | `(entry_secs, bid, ask, strength=None, *, max_hold, latency=1, strength_drop=None, stop_ticks=0, take_ticks=0, hi=None, cost=None, trade_date=None, market=None, tick_table=None)` | `SimResult` | `ValueError` 다수(아래) | 재수출 O |
| `_simulate` | njit 커널 | 5-튜플 배열 | — | 사적 |
| `_f64` | `(a, name, n)` | f64[n] | `ValueError` | 사적 |

`__all__`(`sim.py:30-38`)은 상수 5개 + `SimResult` + `simulate_exits`.

## 3. 함수·클래스별 상세

### 청산 사유 상수 — `sim.py:41-45`

| 코드 | 이름 | 의미 |
|---|---|---|
| 0 | `EXIT_NONE` | 진입 불가(격자 끝·호가 없음) 또는 청산가 없음 → `net` nan |
| 1 | `EXIT_STRENGTH` | 진입 뒤 체결강도 최고치 − `strength_drop` 이하 |
| 2 | `EXIT_TIME` | 최대 보유(또는 격자 끝) |
| 3 | `EXIT_STOP` | 매수1호가 ≤ 진입가 − `stop_ticks` 틱 |
| 4 | `EXIT_TAKE` | 체결 최고가 > 진입가 + `take_ticks` 틱 → 목표가 체결 |

numba 는 모듈 전역 int 를 컴파일 시 상수로 굳힌다. 값을 바꾸면 캐시 무효화가 필요하다(5절).

### `SimResult` — `sim.py:48-56`

신호마다 한 칸. dtype: `net` f64, `hold` int32, `reason` int8, `entry_price` f64, `exit_price` f64. frozen 이지만 배열은 쓰기 가능.

### `_simulate(secs, bid, ask, stg, hi, latency, sdrop, max_hold, stop_ticks, take_ticks, cost, bounds, ticks, top)` — `sim.py:59-134` (`@njit`)

- 입력 단위: `secs` 격자 인덱스(int64, 초), 가격은 원, `stg` 체결강도(%, 무차원), `cost` 비율, `sdrop` 강도 포인트(nan = 규칙 끔),
  `stop_ticks/take_ticks` 틱 수(float, 0 = 끔), `latency/max_hold` 초.
- 알고리즘(신호 `i` 마다, `:90`):
  1. 진입 초 `e = secs[i] + latency`(`:91`). `e < 0` 또는 `e >= L-1` 이면 건너뜀(`:92-93`) — 격자 마지막 초에는 진입하지 않는다
     (청산할 초가 없으므로).
  2. 진입가 `a = ask[e]`. `a > 0` 이 아니면(0·음수·nan) 건너뜀(`:94-96`).
  3. 호가단위 `tk = tick_of(a, ...)`(진입가 밴드, `:97`), 익절가 `tp = a + take_ticks·tk`, 손절가 `stop = a − stop_ticks·tk`(`:98-99`).
  4. 강도 최고치 초기값 `peak = stg[e]`(`:100`, nan 일 수 있음).
  5. 기본 청산: `end = min(e + max_hold, L-1)`, `px = bid[end]`, `xs = end`, `why = EXIT_TIME`(`:101-104`).
  6. `s = e+1 .. end` 를 순서대로(`:105`), 한 초 안 판정 순서는 **익절 → 손절 → 강도**:
     - 익절(`take_ticks > 0`): `hi[s]` 가 nan 아니고 `> tp` 면 `px = tp`, 종료(`:106-112`). 같으면 체결 아님(넘어야 함).
     - 손절(`stop_ticks > 0`): `bid[s] <= stop` 이면 `px = bid[s]`, 종료(`:113-117`). `bid[s]` nan 이면 비교 False.
     - 강도(`use_stg` = `sdrop` 가 nan 아님, `:89`): `v = stg[s]` 가 nan 아니면 peak 갱신(`peak` 가 nan 이거나 `v > peak`) 뒤
       `v <= peak - sdrop` 이면 `px = bid[s]`, 종료(`:118-127`).
  7. `epx[i] = a` 는 항상 기록(`:128`). `px > 0` 일 때만 `net = px/a − 1 − cost`, `hold = xs − e`, `reason = why`, `xpx = px`(`:129-133`).
- 경계·엣지:
  - 청산가 `px` 가 nan(예: `bid[end]` nan) → `net` nan, `reason` 0, `hold` 0 이지만 **`entry_price` 는 기록**된다. `SimResult` docstring
    (`:50`)의 "진입 불가면 net·가격은 nan" 과 달리 "청산가 없음"인 경우 entry_price 만 값이 있다(`EXIT_NONE` 주석 `:41` 은 이 경우를 포함).
  - `max_hold` 가 격자 끝을 넘으면 `end = L-1` 에서 `EXIT_TIME` — 실제 보유가 `max_hold` 보다 짧다.
  - `sdrop = 0` 이면 강도가 처음 관측되는 초(peak 갱신 직후 `v <= v`)에 즉시 청산, 음수면 더 빨리. 래퍼가 부호를 검사하지 않는다.
  - 진입 초 `e` 자체에서는 어떤 청산 판정도 하지 않는다(루프가 `e+1` 부터).
  - 익절가 `tp` 는 `take_ticks` 가 정수가 아니면 호가 격자 밖 가격이 된다(검사 없음).
  - 손절은 `bid[s]` 로 체결 — 갭 하락이면 손절가보다 낮게 체결(현실적). 익절은 `tp` 로 체결 — 갭 상승의 초과분은 버린다(보수적).
- 복잡도: O(신호 수 × min(max_hold, L)). 신호가 겹쳐도 각자 독립.
- 부수효과: 없음.

### `_f64(a, name, n)` — `sim.py:137-141`

`np.ascontiguousarray(a, float64)`; 모양이 `(n,)` 이 아니면 `ValueError`. `None` 을 넣으면 0-d nan 배열이 되어 모양 오류로 걸린다
(래퍼는 `None` 을 미리 분기).

### `simulate_exits(...)` — `sim.py:144-204`

1. 비용: `cost is None` 이면 `trade_date`·`market` 둘 다 필요(없으면 `ValueError`), `round_trip_cost(trade_date, market)`(`:178-181`) —
   기본 슬리피지 0(`costs/model.py:198`). 스프레드는 bid/ask 경로가 이미 낸다.
2. `max_hold < 1` 또는 `latency < 0` 이면 `ValueError`(`:182-183`).
3. `bid` → f64 연속, 1-D 검사(`:184-187`). `ask` 는 `_f64` 로 같은 길이 검사(`:188`).
4. `strength_drop` 이 주어졌는데 `strength` 가 None 이면 `ValueError`(`:189-191`). `strength` 는 있으면 `_f64`, 없으면 nan 배열(`:192`).
5. `take_ticks > 0` 인데 `hi` 가 None 이면 `ValueError`(`:193-194`). `hi` 도 같은 방식(`:195`).
6. `entry_secs` → int64 연속 1-D(`reshape(-1)`, `:196`). float 신호 초는 0 방향 절삭, 다차원은 평탄화.
7. 표: `tick_table or stock_tick_table()`(`:197`).
8. `_simulate` 호출. `strength_drop` 없으면 `sdrop = nan`(`:200`).
- 검사하지 않는 것: `strength_drop` 부호, `stop_ticks`·`take_ticks` 음수(음수면 `> 0` 조건이 거짓이라 꺼짐), `cost` 범위.

## 4. 데이터 흐름 명세

```
entry_secs int[m] (격자 인덱스; build_second_grid features.sec)
path: bid f32/f64[L], ask [L], strength [L], hi [L] (초 격자, 전방채움 호가; 없는 초 nan)
cost: 직접 또는 round_trip_cost(trade_date(매도일), market)
tick_table: stock_tick_table() | etf_tick_table() | 사용자 표
   └─ simulate_exits: 형 변환·검사 → _simulate (njit)
        e = sec + latency ; a = ask[e] ; tick_of(a) → tp/stop
        s ∈ (e, min(e+max_hold, L-1)] : take(hi>tp) → stop(bid≤stop) → strength(peak-drop)
   └─ SimResult{net f64[m] (비율), hold int32[m] (초), reason int8[m], entry_price f64[m], exit_price f64[m]}
하류: 소비 레포 라벨/에피소드 평가, 무작위 대조(control) 와의 비교
```

## 5. 상태·동시성·I/O

- 전역: 사유 상수(컴파일 상수). numba `cache=True`, `nogil=True`.
- **교차 파일 캐시 함정**: `_simulate` 는 `ticks.tick_of` 를 호출한다. `tick_of` 를 고쳐도 `sim` 의 캐시(`__pycache__/sim._simulate-*.nbi|nbc`)는
  무효화되지 않는다(CLAUDE.md). `EXIT_*` 값 변경도 같은 문제.
- I/O·환경변수 없음(`HAVE_NUMBA` 는 import 시 고정).

## 6. 불변 조건과 계약

- 기본값에서 82번 라벨과 같은 숫자(`net` 은 float32 로 내린 값 기준, `hold` 는 정확히) — `test_lob_grid_golden.py:120-131`.
- numba ↔ 폴백 비트 동일: 커널 안 나눗셈은 `px / a` 하나이고 `a > 0`, `px > 0` 검사 뒤라 0 나눗셈이 없다 — `div` 없이도 두 경로가 같다.
- 비용은 정확히 한 번 차감(`test_cost_is_subtracted_once`).
- 판정 순서(익절 → 손절 → 강도)는 원본 `of_scratch` 순서 — 바꾸면 숫자가 바뀐다.

## 7. 리뷰 소견

1. [Low] `strength_drop` 부호 미검증 — `sim.py:189-200`. `strength_drop=0` 이나 음수는 강도가 관측되는 첫 초에 바로 청산해, "체결강도
   꺾임" 규칙의 의미와 다른 결과를 조용히 낸다. 제안: `strength_drop is not None and strength_drop <= 0` 이면 `ValueError`(유효 입력 출력 불변).
2. [Low] 청산가 없음일 때 `entry_price` 만 채워짐 — `sim.py:128-133` vs docstring `:50`. "진입 불가면 net·가격은 nan" 이라는 서술과
   "진입은 했으나 청산가(bid) 가 nan" 경우가 구분되지 않는다. 동작을 바꾸면 기존 출력이 달라지므로, docstring 을 "청산가 없음이면
   `entry_price` 만 값이 있고 `reason=EXIT_NONE`" 으로 고치는 쪽을 제안.
3. [Info] `latency=0` 허용 — `sim.py:182`. 초 격자 값은 그 초가 끝난 시점의 스냅샷이라, 신호를 만든 같은 스냅샷의 매도1호가로 진입하게
   된다(초 안 순서 무시 → 낙관). 원본 기본값 1 이 안전하다. docstring 에 "0 은 같은 스냅샷 체결 — 낙관" 경고를 추가할 만하다.
4. [Info] 익절가 격자 이탈 — `sim.py:98`. `take_ticks` 가 정수가 아니면 `tp` 가 호가 격자 밖 가격이다. 정수 틱 사용이 전제라면 docstring 에 명시.

## 8. 테스트 커버리지

- `tests/backtest/lob/test_lob_grid_golden.py`
  - `:120-131` 82번 라벨 원본 대조(`strength_exit_labels`), 사유 ⊆ {0,1,2}.
  - `:134-148` 지연·경계(`e >= L-1`, 음수 진입, 격자 끝 시간청산 1초).
  - `:151-158` 비용 1회 차감, `trade_date` 누락 예외.
  - `:161-182` 익절(넘어야 체결)·익절 우선·손절·`hi` 누락 예외.
  - `:185-190` 진입가 밴드 기준 손절 틱(2,000원 → 5원).
- `tests/backtest/lob/test_lob_numba_parity.py:34-35,76` — 손절·익절·강도·지연 2 조합으로 numba/폴백 `net/hold/reason` 비트 대조, 사유
  {1,2,3,4} 모두 등장 확인.
- 미검증: `tick_table=etf_tick_table()`, `strength_drop<=0`, 청산가 nan 경로의 `entry_price`, `entry_price/exit_price` 의 numba 대조
  (parity 스크립트는 `net/hold/reason` 만 저장, `test_lob_numba_parity.py:50-51`).
