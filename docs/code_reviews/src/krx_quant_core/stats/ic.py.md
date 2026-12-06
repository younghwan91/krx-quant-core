# `src/krx_quant_core/stats/ic.py` — 심층 리뷰

> 기준 커밋 c25c58d · 176줄 · 알파 모니터링: 지평별 순위 IC 감쇠(`ic_decay`), 겹치지 않는 표본의 이동 IC·ICIR(`rolling_ic`), 상위 분위 구성 교체율(`signal_turnover`). IC 계산은 `backtest.crosssectional.rank_ic` 를 그대로 부르는 얇은 층.

## 1. 역할과 위치

- 검증 통계층의 모니터링 도구. `ic_decay`·`rolling_ic` 는 `rank_ic` 를 **다시 구현하지 않고 부른다**(`ic.py:3-6`) — 적격 필터(ADV 하한·20종목 하한·`start_index`), 선행수익 정의(`t+1` 진입 → `t+1+h` 청산), HAC lag = `h` 가 전부 `rank_ic` 의 것이다.
- 입력 규약은 `backtest.crosssectional` 과 같다: `code × date` numpy 패널, `dates` 는 열 라벨(`:8-9`).
- `trade_value` 를 안 주면 ADV 하한을 끈다; `trade_value` 없이 `adv_floor > 0` 이면 `ValueError`(`:11-13`).
- ICIR 은 **일별 IC 기준**(`ic_mean / ic_sd`, 연환산 안 함, `:15`). 판정 키 없음.
- 의존: numpy, pandas, 지연 import `..backtest.crosssectional.rank_ic` (`:42`).
- 사용처: `stats/__init__.py:29`. src 의 다른 모듈은 쓰지 않는다.
- 하류 의존 확인: `rank_ic`(`backtest/crosssectional.py:252-325`)는 `return_series=True` 일 때 `ic`(ndarray)·`ic_dates`(list)를 덧붙이고, 기본 반환 키·값은 그대로다(`:272-273`). `n_days = len(ic)`, `ic_mean, ic_nw_t = newey_west_t(ic, horizon)` (`:307,318`).

## 2. 공개 API 표

`__all__ = ["ic_decay", "rolling_ic", "signal_turnover"]` (`:28`)

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `ic_decay` | `(signal, close, dates, horizons=DEFAULT_HORIZONS, *, trade_value=None, **rank_ic_kwargs) -> DataFrame` (`:64`) | `[h, ic_mean, ic_sd, icir, nw_t, n]` | `ValueError`, `TypeError` | 지평마다 `rank_ic` 1회 |
| `rolling_ic` | `(signal, close, dates, *, horizon, window=12, trade_value=None, **rank_ic_kwargs) -> DataFrame` (`:92`) | `[date, ic, ic_mean, ic_sd, icir, n]` | `ValueError`(window<2) | 비겹침 표본 |
| `signal_turnover` | `(signal, *, top_q=0.2, dates=None) -> Series` (`:146`) | `name="turnover"` | `ValueError` | 열 = 기간 |
| `DEFAULT_HORIZONS` | `(1, 5, 10, 20, 40, 60)` (`:30`) | | | 재수출 안 됨 |
| `_ic_series` / `_sd` / `_ir` / `_top_members` | private (`:33`, `:56`, `:60`, `:136`) | | | |

## 3. 함수·클래스별 상세

### 3.1 `_ic_series(signal, close, dates, horizon, trade_value, rank_ic_kwargs)` (`:33-53`)
- 단계:
  1. 지연 import `rank_ic` (`:42`) — `stats` import 시 backtest 패키지 전체를 끌어오지 않는다.
  2. `horizon`·`return_series` 가 `rank_ic_kwargs` 에 있으면 `TypeError` (`:44-46`) — 이 함수가 정하는 인자.
  3. kwargs 복사(`:47`); `trade_value is None` 이면 `adv_floor > 0` 지정 시 `ValueError` (`:49-50`), 아니면 `adv_floor=0.0` 강제, `trade_value = zeros_like(close)` (`:51-52`) — 하한이 꺼져 쓰이지 않는 자리채움.
  4. `rank_ic(close, trade_value, signal, dates, horizon=…, return_series=True, **kw)` (`:53`).
- 엣지: `adv_floor=None` 을 kwargs 로 주면 `None > 0` 에서 `TypeError`. `trade_value` 를 주면 `rank_ic` 기본 `adv_floor=5000.0`(단위는 넘긴 `trade_value` 와 같다)이 적용된다.
- 비용: `trade_value=None` 이면 지평마다 `close` 크기 0 배열을 새로 만들고 `rank_ic` 내부 `_trailing_adv` 가 그 위에서 계산한다(낭비, 소견 3).

### 3.2 `_sd(ic)` (`:56-57`), `_ir(mean, sd)` (`:60-61`)
- `_sd`: 길이 ≥2 면 `std(ddof=1)`, 아니면 NaN. `_ir`: `sd` 가 유한하고 양수면 `mean/sd`, 아니면 NaN.

### 3.3 `ic_decay(...)` (`:64-89`)
- 지평 `h` 마다 `_ic_series` → `ic_sd = _sd(res["ic"])`, `icir = _ir(ic_mean, ic_sd)`, `nw_t = res["ic_nw_t"]`, `n = res["n_days"]` 한 행(`:83-88`). 열 순서 고정(`:89`).
- 엣지: `n_days ≥ 2` 지만 `< h + 2` 이면 `rank_ic` 의 `newey_west_t` 가 `(nan, nan)` 을 내므로 `ic_mean`·`nw_t`·`icir` 는 NaN 인데 `ic_sd` 와 `n` 은 값이 있다(소견 2). 얇은 유니버스는 NaN 행(오류 아님, `tests/stats/test_stats_ic.py:81`).
- 복잡도: 지평 수 × `rank_ic` 비용(O(T · N log N)).

### 3.4 `rolling_ic(...)` (`:92-133`)
- 단계:
  1. `window < 2` → `ValueError` (`:112-113`).
  2. `_ic_series(..., horizon)` (`:114`).
  3. `pos = {d: i}` 로 날짜 위치(`:115`). IC 날짜를 순회하며 첫 날, 그리고 직전 표본보다 위치가 `horizon` 이상 뒤인 첫 날을 차례로 고른다(`:119-124`) — 선행수익 창이 겹치지 않게; 20종목 미만이라 빠진 날은 건너뛴다.
  4. 표본열 `s` 에 `rolling(window, min_periods=window)` 평균·표준편차(ddof=1), `icir = mean/sd` (`sd>0` 일 때만, `:125-129`); `n = rolling(window, min_periods=1).count()` (`:130`) — 창 안 표본 수.
  5. `DataFrame[date, ic, ic_mean, ic_sd, icir, n]` (`:131-133`).
- 엣지: `horizon ≤ 0` 검증 없음 — `p - last >= 0` 이 항상 참이라 모든 IC 날이 표본이 된다(단, `rank_ic` 에서 h=0 이면 선행수익 0 으로 IC 가 생기지 않는다). `dates` 에 중복 라벨이 있으면 `pos` 가 마지막 위치를 쓴다. IC 날이 하나도 없으면 빈 프레임.
- 복잡도 O(T) + `rank_ic`.

### 3.5 `_top_members(col, top_q)` (`:136-143`)
- 유한값 위치 `ok`; 비면 빈 배열; `k = max(1, floor(top_q · |ok|))` (`:140`); `argsort(-col[ok], kind="stable")` 로 큰 값 우선·동점은 행 순서(`:142`); 앞 k 개.
- 엣지: `top_q · n` 의 부동소수 오차로 `floor` 가 한 개 적게 나올 수 있다(예 `0.29 × 100 = 28.999999999999996` → 28, 소견 1).

### 3.6 `signal_turnover(signal, *, top_q=0.2, dates=None)` (`:146-176`)
- 목적: 상위 분위 구성의 기간 간 교체율 `1 − |A_t ∩ A_{t−1}| / |A_{t−1}|`.
- 단계: `top_q ∈ (0, 1]` 검사(`:161-162`); 2차원 검사(`:164-165`); `dates` 길이 검사(`:167-168`); 열마다 `_top_members` 집합 → 직전 집합과 둘 다 비어 있지 않으면 교체율(`:171-175`); Series(인덱스 = `dates` 또는 열 위치, `:176`).
- 엣지: 첫 열과 어느 한쪽이 빈 열은 NaN. 빈 열 다음 열도 `prev` 가 빈 집합이라 NaN. 유니버스 크기가 바뀌면 `|A_t| ≠ |A_{t−1}|` 이고 분모는 직전 크기.
- 복잡도 O(T · N log N).

## 4. 데이터 흐름 명세

```
signal (code×date float 패널) ─┐
close  (code×date 가격 패널) ───┼─ _ic_series(h) ─(지연 import)→ backtest.crosssectional.rank_ic(return_series=True)
trade_value (code×date)        │        └→ {ic: 일별 IC ndarray, ic_dates, ic_mean, ic_nw_t(HAC lag=h), n_days}
  | None → zeros + adv_floor=0 ─┘
ic_decay: horizons 순회 ─→ DataFrame[h, ic_mean, ic_sd(ddof=1), icir=mean/sd, nw_t, n]
rolling_ic: 위치 간격 ≥ h 인 IC 날만 ─→ rolling(window) ─→ DataFrame[date, ic, ic_mean, ic_sd, icir, n]
signal ─→ 열별 상위 floor(top_q·n) 집합 ─→ signal_turnover Series[turnover]
```

## 5. 상태·동시성·I/O

순수 함수. 지연 import 는 첫 호출 시 `backtest` 패키지를 로드한다(이후 캐시). I/O 없음.

## 6. 불변 조건과 계약

- `rank_ic` 를 다시 구현하지 않는다 — 같은 인자면 `rank_ic` 와 같은 `ic_mean`·`nw_t`·`n` (`tests/stats/test_stats_ic.py:36,49`).
- `rank_ic` 의 기본(`return_series=False`) 반환은 불변(`tests/stats/test_stats_ic.py:63`).
- `trade_value` 없이 `adv_floor > 0` 은 거부(하한을 조용히 무시하지 않음).
- 판정 키·bool 열 없음(`tests/stats/test_stats_ic.py:134`).

## 7. 리뷰 소견

1. **[Low] `top_q · n` 의 부동소수 오차로 상위 구성 크기가 한 개 줄어든다** — `ic.py:140`. 트리거: `top_q=0.29`, 유한 종목 100개 → `0.29*100 = 28.999999999999996` → `floor` 28(기대 29). `top_q=0.57, n=100` 도 56. 교체율 분모·분자가 모두 바뀐다. 제안: `int(np.floor(top_q * n + 1e-9))` — 정확한 곱(0.2×N 등)에서는 결과 불변. 이 함수는 이식이 아닌 신규 코드라 수치 동일성 부담이 작다.
2. **[Info] `ic_decay` 행의 `n` 과 `ic_mean` 의 표본 조건이 다르다** — `ic.py:85-88`. `n_days` 가 `2 ≤ n < h+2` 이면 `ic_mean`·`nw_t`·`icir` 는 NaN, `ic_sd` 와 `n` 은 값이 있다(`newey_west_t` 의 `n < lag + 2` 조건, `metrics.py:82`). "n 이 있는데 왜 평균이 NaN?" 이라는 혼동을 막으려면 docstring 에 조건을 적는다.
3. **[Info] `trade_value=None` 경로가 지평마다 0 패널을 새로 만든다** — `ic.py:52`. `ic_decay` 기본 6지평이면 `close` 크기 배열을 6번 할당하고 `rank_ic` 가 매번 그 위에서 trailing ADV 를 계산한다. 대형 패널(수천 종목 × 수천 일)에서 메모리·시간 낭비. 제안: `ic_decay` 에서 한 번 만들어 재사용(결과 불변).
4. **[Info] `rolling_ic` 의 `horizon` 검증 없음** — `ic.py:121`. `horizon ≤ 0` 이면 "비겹침" 의미가 사라진다. `horizon < 1` 이면 `ValueError` 를 추가해도 정상 입력 결과는 불변.

## 8. 테스트 커버리지

- `tests/stats/test_stats_ic.py` — h=40 행 = `rank_ic`(`:36`), 모든 지평 일치·ICIR=mean/sd(`:49`), `rank_ic` 기본 출력 불변(`:63`), `adv_floor` 거부(`:73`), 얇은 유니버스 NaN(`:81`), 비겹침 표본(`:88`), 교체율 상수·재배치·알려진 교환·NaN(`:108,116,126`), 판정 키·bool 열 없음(`:134`).
- 미검증: `top_q·n` 부동소수 경계, `horizon ≤ 0`, `rank_ic_kwargs` 에 `horizon` 을 넣었을 때의 `TypeError`, 중복 `dates`.
