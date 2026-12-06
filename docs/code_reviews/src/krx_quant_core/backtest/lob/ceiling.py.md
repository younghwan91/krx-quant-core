# `src/krx_quant_core/backtest/lob/ceiling.py` — 심층 리뷰

> 기준 커밋 c25c58d · 212줄 · 오라클 천장 — 사후 완벽한 청산을 골라도 비용을 넘는지 지평×진입방식별로 재는 산술 검사

## 1. 역할과 위치

scalp-it 95번 이식(`ceiling.py:1-18`). 전략이 아니라 산술 검사다: 사후 최적 청산을 골라도 순수익 중앙값이 음수면 그 자리(지평·상품)에는
어떤 모형도 우위를 만들 수 없다. 우위 판정 축 1번("오라클 천장", guide `docs/guide.md:221-224`). `cost` 는 필수 인자다 — 원본 상수 0.0023 을
박지 않고 `round_trip_cost` 결과를 받는다(`:16-18`). 결과는 원본 `scripts/ceiling_95/ceiling.py` 와 비트 단위로 같다(`:18`).

입력: `grid.build_second_grid` 의 `path["bid"]`, `path["ask"]`(float32 초 격자). 사용처: `lob/__init__.py:13-21` 재수출,
테스트 `tests/backtest/lob/test_lob_ceiling_golden.py`. src 안 다른 호출자 없음.

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `DEFAULT_HORIZONS` | `tuple[int,...] = (10, 30, 60, 300, 600, 1800, 3600, 7200)` | — | — | 95번 지평(초) |
| `oracle_long` | `(bid, ask, horizon, *, cost)` | `(taker, maker)` f64[n] 비율 | — | |
| `oracle_short` | `(bid, ask, horizon, *, cost)` | `(taker, maker)` f64[n] | — | |
| `through_fill_second` | `(bid, fill_sec=10)` | int64[n], 없으면 −1 | (폴백) `IndexError` — 소견 2 | njit 커널 래퍼 |
| `window_max` | `(x, h)` | f64[n] | — | 꽉 찬 창만 값 |
| `maker_pessimistic` | `(bid, fill_idx, max_ask, *, cost)` | f64[n] | — | |
| `ceiling_table` | `(paths, *, cost, horizons=DEFAULT_HORIZONS, lo=300, hi=22200, fill_sec=10)` | `DataFrame` | — | |
| `_future_extreme`, `_through_fill_second`, `_stats` | 사적 | | | |

`__all__`(`ceiling.py:31-39`) 7개 전부 패키지에서 재수출된다.

## 3. 함수·클래스별 상세

### `_future_extreme(x, h, *, largest)` — `ceiling.py:45-47`

`forward_extreme(x, 2, h, largest=...)` — `out[t] = extreme(x[t+2 : t+2+h])`, nan 무시, **창이 `n` 에서 잘려도 값**을 낸다(`_window.py:3`).
docstring 은 "원본 fmax/fmin h겹 누적과 같은 값" — 원본도 잘린 창을 썼다는 뜻이다.

### `oracle_long(bid, ask, horizon, *, cost)` — `ceiling.py:50-69`

- 의미: 초 `t` 진입 결정 기준 롱 사후 최적 순수익.
  - 테이커: `t+1` 매도1호가 매수 → `[t+2, t+1+H]` 매수1호가 최댓값 매도 − cost.
  - 메이커(낙관): `t+1` 매수1호가 체결 가정(대기열 무시) → 같은 구간 매도1호가 최댓값 − cost.
- 알고리즘:
  1. float64 변환(`:54-55`).
  2. `best_bid = max(bid[t+2 : t+2+H])`, `best_ask = max(ask[...])`(`:57-58`).
  3. 진입가 `entry_taker[t] = ask[t+1]`, `entry_maker[t] = bid[t+1]`, 마지막 칸 nan(`:59-62`).
  4. `tk = best_bid/entry_taker − 1 − cost`, `mk = best_ask/entry_maker − 1 − cost`, 경고 억제(`:63-65`).
  5. 네 값 중 하나라도 `> 0` 이 아니면(0·음수·nan) **둘 다** nan(`:66-68`) — 원본 규칙. 테이커는 `best_ask` 가 필요 없지만 같이 막는다.
- 엣지: `n == 0` → `entry_*[: -1] = ask[1:]` 가 빈 대입으로 통과, 빈 배열 반환. `n == 1` → 전부 nan. `horizon <= 0` → `forward_extreme` 가
  전부 nan → 전부 nan. **장 마감 근처는 창이 잘려** 실제 지평이 `min(H, n−t−2)` 이다(소견 3).
- 복잡도 O(n).

### `oracle_short(bid, ask, horizon, *, cost)` — `ceiling.py:72-91`

대칭: 테이커는 `t+1` 매수1호가에 팔고 창 안 매도1호가 최솟값에 되산다(`e_taker/lo_ask − 1 − cost`), 메이커는 `t+1` 매도1호가에 팔고 창 안
매수1호가 최솟값에 되산다(`e_maker/lo_bid − 1 − cost`)(`:79-87`). nan 규칙은 롱과 같다(`:88-90`). 비용은 같은 왕복 비용(공매도 대차비용 없음).

### `_through_fill_second(bid, fill_sec)` — `ceiling.py:94-106` (`@njit`)

1. `e` = −1 배열(int64, `:97`).
2. `t = 0 .. n − fill_sec − 4`(`range(n - fill_sec - 3)`, `:98`): 지정가 `p = bid[t+1]`, `p > 0` 아니면 건너뜀(`:99-101`).
3. `s = t+2 .. t+1+fill_sec` 에서 `0 < bid[s] < p` 인 첫 초를 `e[t]` 에 기록(`:102-105`) — "뚫려서 내려온" 체결.
- 엣지: 루프 상한 때문에 창이 배열 안에 들어가는 마지막 두 `t`(`n−fill_sec−3`, `n−fill_sec−2`)도 −1 로 남는다(원본 경계). `fill_sec <= 0`
  이면 안쪽 루프가 비어 전부 −1. `fill_sec <= −3` 이면 바깥 루프가 `n` 이상까지 돌아 `bid[t+1]` 이 범위를 넘는다(소견 2).
- 복잡도 O(n·fill_sec).

### `through_fill_second(bid, fill_sec=10)` — `ceiling.py:109-114`

float64 연속 변환 + `int(fill_sec)` 후 커널 호출. t 당 한 번, 보유 지평과 무관(`:112`).

### `window_max(x, h)` — `ceiling.py:117-125`

`w[i] = nanmax(x[i : i+h])`, 뒤가 모자라면 nan. `n <= h` 면 전부 nan(`:121-122`), 아니면 `forward_extreme(x, 0, h)` 후 `out[n−h+1:] = nan`
(`:123-124`) — 꽉 찬 창(`i + h <= n`)만 남긴다. `h <= 0` 은 `forward_extreme` 가 전부 nan.

### `maker_pessimistic(bid, fill_idx, max_ask, *, cost)` — `ceiling.py:128-148`

1. 체결된 `t`(`fill_idx >= 0`)만 고른다(`:138`). 체결 초 다음 `nxt = fill_idx + 1`, `nxt < n` 만(`:139-141`).
2. 진입가 `p = bid[t+1]`(그 지정가), 청산 `best = max_ask[nxt]`(`:142-143`) — `max_ask` 는 `window_max(ask, H)` 라 `[nxt, nxt+H−1]` 매도1호가 최댓값.
3. `r = best/p − 1 − cost`, `p` 또는 `best` 가 양수 아니면 nan(`:144-146`). 미체결 `t` 는 nan(`:137`).
- 엣지: `fill_idx` 가 numpy 배열이어야 한다(`fill_idx >= 0` 비교). `max_ask` 길이가 `n` 보다 짧으면 `IndexError`. `window_max` 가 꽉 찬 창만
  값을 내므로 **장 마감까지 H 초가 안 남은 체결은 nan** — 미체결과 구분되지 않는다(소견 1).

### `_stats(x)` — `ceiling.py:151-163`

유한값만 남겨 bp(×1e4)로: `n`, `median_bp`, `mean_bp`, `p90_bp`(`np.quantile` 기본 linear), `frac_pos`(> 0 비율). 비면 n=0·나머지 nan.

### `ceiling_table(paths, *, cost, horizons, lo, hi, fill_sec)` — `ceiling.py:166-212`

1. 지평별·kind 별 누적 리스트(`:182-184`). 진입 허용 구간 `sl = slice(lo, hi)`(기본 300~22200 = 09:05~15:10, `:185`).
2. 경로마다(`:186`): float64 변환, `e_fill = through_fill_second(bid, fill_sec)` 1회(`:189`).
3. 지평마다(`:190`): `oracle_long` → `ok = isfinite(tk[sl]) & isfinite(mk[sl])`(`:191-192`), `oracle_short`, `maker_pessimistic(…, window_max(ask, h))`
   (`:193-194`). 다섯 배열 모두 `arr[sl][ok]` 로 같은 초 집합을 잘라 쌓는다(`:195-196`).
4. 지평×kind 로 연결 후 `_stats`. `maker_pessimistic` 행에는 `fill_rate = isfinite(x).sum() / max(len(x), 1)`(`:209-210`).
5. 행 = (horizon, kind), kind ∈ {taker, maker, maker_pessimistic, short_taker, short_maker}.
- 엣지: `paths` 가 비면 모든 행 `n=0`, 통계 nan, **`fill_rate=0.0`**(nan 아님, `:210`). `horizons` 가 비면 열 없는 빈 DataFrame.
  `horizons` 에 중복이 있으면 같은 dict 키에 두 번 쌓여 표본이 두 배가 되고 같은 행이 두 번 나온다. 경로 길이가 `hi` 보다 짧으면
  `sl` 이 잘린다.
- 복잡도: O(경로 × 지평 × n) + `through_fill_second` 의 O(n·fill_sec).

## 4. 데이터 흐름 명세

```
paths: [(bid f32/f64[n], ask[n]), ...]  (n = 22800 for 09:00~15:20, 전방채움 호가, 없음 = nan)
cost: round_trip_cost(date, market, slippage_one_way=0.0) (비율; 스프레드는 호가가 낸다)
  per path:
    e_fill[n] = through_fill_second(bid, fill_sec)         (지평 무관)
    per H:
      oracle_long  → tk, mk  (t+1 진입, [t+2, t+1+H] 극값, 창은 n 에서 잘림)
      oracle_short → stk, smk
      window_max(ask,H) → max_ask (꽉 찬 창만) → maker_pessimistic → mp
      ok = finite(tk[lo:hi]) & finite(mk[lo:hi])  → 5종 모두 같은 초 집합
  → concat → _stats (bp) → DataFrame[horizon, kind, n, median_bp, mean_bp, p90_bp, frac_pos, (fill_rate)]
하류: 소비 레포 사전등록 문서의 판정(이 함수는 판정하지 않는다)
```

## 5. 상태·동시성·I/O

상태 없음. `_through_fill_second` 는 numba `cache=True`·`nogil=True`. `forward_extreme` 은 다른 파일(`_window.py`) 커널이지만 파이썬 래퍼를 거쳐
호출되므로 교차 파일 캐시 무효화 문제와 무관하다.

## 6. 불변 조건과 계약

- 원본 95번과 비트 동일(`test_oracles_match_original`, `test_fill_second_window_max_pessimistic_match_original`).
- `cost` 는 필수 — 상수 내장 금지(guide `docs/guide.md:241`).
- 판정 키 없음(숫자만) — CLAUDE.md "통계 함수는 숫자만".
- `through_fill_second` numba/폴백 동일(하위 프로세스 테스트).
- 모든 kind 가 같은 초 집합(`ok`)을 본다(`:180`).

## 7. 리뷰 소견

1. [Medium] `maker_pessimistic` 의 `fill_rate` 가 "장 마감까지 H 초가 안 남은 체결"을 미체결로 센다 — `ceiling.py:194,209-210`, `:123-124`.
   체결 판정(`e_fill`)은 지평과 무관한데(`:112,189`), `mp` 는 `window_max(ask, H)` 가 꽉 찬 창이 아니면 nan 이라 `fill_rate = finite/len`
   의 분자에서 빠진다. 기본 `n=22800`, `lo..hi=300..22200` 에서 `H=7200` 이면 체결 초 `s ≥ 15600` 인 표본(진입 결정 약 15,598초 이후,
   구간의 약 30%)이 전부 미체결로 집계되고, `H=3600` 은 약 14%. 결과적으로 `fill_rate` 가 지평이 길수록 인위적으로 떨어지고, `median_bp`
   등도 이른 시각 진입만의 표본이 된다. 원본과 비트 동일이 계약이라 기존 열은 그대로 두고, 제안: `through_fill_rate`(= `e_fill[sl][ok] >= 0`
   비율)와 `n_truncated` 열을 **추가**해 두 원인을 분리.
2. [Low] `fill_sec` 음수 미검증 — `ceiling.py:98-99,114`. `fill_sec <= −3` 이면 `range(n − fill_sec − 3)` 가 `n` 을 넘어 `bid[t+1]` 이
   범위를 벗어난다. 폴백(파이썬)은 `IndexError`, numba 는 경계 검사가 꺼져 있어 범위 밖 메모리를 읽고 예외 없이 −1 배열을 돌려준다 →
   **numba/폴백 동작이 갈린다**. 제안: 래퍼에서 `if fill_sec < 0: raise ValueError`(유효 입력 출력 불변).
3. [Low] 장 마감 근처 지평 축소 — `ceiling.py:45-47,57-58`. `_future_extreme` 는 창이 `n` 에서 잘려도 값을 내므로, `H=7200` 이면 `t ≥ 15598`
   진입의 테이커/메이커 천장은 실제로 마감까지 남은 시간짜리다. 원본과 같은 동작이고 천장을 낮추는 쪽(보수적)이지만, "지평 H 천장" 표의
   해석에 영향을 준다. 제안: docstring 에 명시하거나, 꽉 찬 창만 쓰는 옵션(`full_window=True`, 기본 False)을 추가.
4. [Low] 빈 입력에서 `fill_rate=0.0` — `ceiling.py:210`. 표본이 없으면 다른 통계는 nan 인데 `fill_rate` 만 0.0 이라 "체결률 0%" 로
   읽힌다. 기존 출력이 바뀌므로 제안은 docstring 명시 또는 새 열로.
5. [Info] `horizons` 중복 시 표본·행 중복 — `ceiling.py:182-184,190,205`. `dict` 키는 하나인데 루프는 두 번 돌아 같은 리스트에 두 번 쌓인다.
   입력 검증(`len(set(horizons)) == len(horizons)`) 제안.

## 8. 테스트 커버리지

- `tests/backtest/lob/test_lob_ceiling_golden.py`
  - `:131` `test_oracles_match_original` — 시드×지평별 `oracle_long/short` 원본 대조.
  - `:144` `test_fill_second_window_max_pessimistic_match_original` — `through_fill_second`, `window_max`, `maker_pessimistic` 원본 대조.
  - `:159-181` 표 모양, taker·maker n 동일, maker > taker, 지평 단조, `0 < fill_rate < 1`, `lo/hi`·같은 초 집합 규칙 직접 재계산.
  - `:184-189` cost 가 정확히 빠지는지.
  - `:192-194` 빈 paths → 5행, n=0, median nan(`fill_rate` 값은 검사하지 않음).
  - `:209-220` `through_fill_second` numba/폴백 하위 프로세스 대조.
- 미검증: 음수 `fill_sec`, 긴 지평에서의 `fill_rate` 왜곡, 중복 horizons, `n < hi`.
