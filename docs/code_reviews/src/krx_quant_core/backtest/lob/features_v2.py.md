# `src/krx_quant_core/backtest/lob/features_v2.py` — 심층 리뷰

> 기준 커밋 c25c58d · 844줄 · scalp-it 83·84번의 정책 입력 37열 가운데 종목 하나로 계산되는 35열(+보조 `cumval`·`last`)을, 한 초 전진 커널 `step_v2` 하나로 배치·실시간·장중 재시작 복구가 비트 단위로 같게 내는 모듈. 틱·호가 → 초 격자 집계(`aggregate_seconds_v2`)와 횡단면 순위 편의 함수(`cross_section_ranks_v2`)를 함께 둔다.

## 1. 역할과 위치

- 층: `backtest.lob` 의 **특징 커널 층 v2**. v1(`features.py`, 80번 22열)과 같은 구조다. 상태 배열 두 개(`state` 32칸, `hist` 12×301)를 들고 한 초를 전진하는 njit 커널 `step_v2` 를 배치 루프(`_run_v2`)와 실시간 스트림(`SecondFeatureStreamV2`)이 같이 부른다(`features_v2.py:7-9`).
- 존재 이유: scalp-it 93·94번 강화학습 정책은 83번 `build_code`·84번 `_extra`/`build_day` 가 만든 37열(`scripts/rl_93/features.json`)로 학습했다. 실매매에서 정책이 **학습 때와 같은 숫자**를 받으려면 원본을 "고치지 않고" 재현해야 한다(`:3-5`). 그래서 원본의 연산 순서·nan 처리·pandas 내부 알고리즘(Kahan 롤링 평균)·`np.log1p` 경로까지 그대로 따른다(`:11-22`).
- 원본 사본: `tests/backtest/lob/_lob_golden_v2.py`(scalp-it main 1b443c9 그대로, `:1-11`). `build_code`(`:199-297`), `_extra`(`:338-404`), `features_by_code`(`:409-428`).
- 누가 import 하나(`grep`, src/tests/scripts):
  - `src/krx_quant_core/backtest/lob/__init__.py:186-197` — 공개 이름 10개(`FEATURE_SET_V2`, `FEATURE_SET_V2_EXCLUDED`, `INPUT_COLUMNS_V2`, `STEP_COLUMNS_V2`, `SecondFeatureStreamV2`, `aggregate_seconds_v2`, `compute_features_v2`, `cross_section_ranks_v2`, `new_state_v2`, `step_v2`)를 재수출한다.
  - `tests/backtest/lob/test_lob_features_v2.py` — 원본 대조, 배치=실시간, 재시작 복구, numba=폴백, CSR 검증.
  - src 의 다른 모듈과 `scripts/` 는 쓰지 않는다. 소비자는 scalp-it 실매매·연구 코드이고, 가이드(`docs/guide.md` "체결 가정 (`backtest.lob`)" 의 `<details>` 블록)가 실시간 입력 행을 만드는 규칙을 문서화한다.
- 의존: `._jit.div/njit`(`_jit.py:32-49`), `.grid` 의 `SESSION_START_SEC`/`SESSION_END_SEC`/`_need`/`_sec_of_day`(`grid.py:27-61`, 비공개 이름 `_need`·`_sec_of_day` 를 가져다 쓴다), `.ticks` 의 `TickTable`/`stock_tick_table`/`tick_of`(`ticks.py:90-147`), pandas(`aggregate_seconds_v2` 전용).

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `FEATURE_SET_V2` | `tuple[str, ...]` 35개 (`:57-63`) | — | — | 정본 37열에서 순위 2열을 뺀 **정본 순서** |
| `FEATURE_SET_V2_EXCLUDED` | `("cum_rank", "dayret_rank")` (`:75`) | — | — | 커널이 내지 않는다(0·nan 으로 채우지도 않음) |
| `INPUT_COLUMNS_V2` | 9개 (`:87-90`) | — | — | `bid, ask, strength, bidqty1, askqty1, bid_depth3, ask_depth3, bidqty1_raw, askqty1_raw` |
| `STEP_COLUMNS_V2` | `(*FEATURE_SET_V2, "cumval", "last")` 37개 (`:94`) | — | — | 커널 출력 열 |
| `RING_V2` | `301` (`:163`) | — | — | `__all__` 밖이지만 모듈 공개 이름 |
| `new_state_v2()` | (`:170-176`) | `(state (32,), hist (12, 301))` f64 | — | |
| `step_v2(x, ptr, ptr_t0, price, vol, side, state, hist, out, bounds, ticks, top)` | njit (`:345-514`) | `None` | 없음(경계 검사 안 함) | `out` 의 log 열은 **원값**(`:365`) |
| `compute_features_v2(inputs, trade_ptr, trade_price, trade_volume, trade_side, *, tick_table=None)` | (`:563-591`) | f64 `(n, 37)` | `ValueError`: `inputs` 모양(`:582-583`), CSR(`_check_csr`, `:551-560`) | log1p 적용 완료 |
| `cross_section_ranks_v2(cumval, last, prevclose)` | (`:594-619`) | `(cum_rank, dayret_rank)` f64 | `ValueError`: 모양(`:612-613`) | 1 이 최상위. 순위 대상 집합은 호출부 몫 |
| `SecondFeatureStreamV2(*, tick_table=None)` | 클래스 (`:659-780`) | — | — | 실시간 |
| `.from_history(inputs, trade_ptr, trade_price, trade_volume, trade_side, *, tick_table=None)` | classmethod (`:684-707`) | 스트림 | `ValueError`: 모양·CSR | 장중 재시작 복구 |
| `.seconds` | property (`:709-712`) | `int` | — | 다음 격자 인덱스 |
| `.nbytes` | property (`:714-718`) | `int` | — | 내부 배열 바이트(호가단위 표 제외) |
| `.update_array(x, price=(), volume=(), side=())` | (`:740-758`) | **새** f64 `(37,)` | `ValueError`: `x` 길이(`:751-752`), 체결 배열 길이(`:753-754`) | log1p 적용 완료 |
| `.update(*, bid..askqty1_raw=nan, price=(), volume=(), side=())` | (`:760-780`) | `dict[str, float]` | 위와 같음 | |
| `aggregate_seconds_v2(ticks, quotes, *, start_sec=None, end_sec=None)` | (`:788-844`) | `(X (n, 9), (ptr (n+1,) i64, price, volume, side) f64)` | `ValueError`: 열 누락(`_need`), 틱 정렬(`:813-814`) | 기본 09:00~15:20 |

## 3. 함수·클래스별 상세

### 3.1 상수·레이아웃 (`:55-167`)

**열 집합**

- `FEATURE_SET_V2`(`:57-63`): 정본 37열(`_lob_golden_v2.py:32` `FEATURES_JSON`)에서 `cum_rank`·`dayret_rank` 를 뺀 순서. `test_feature_set_is_canonical`(`test_lob_features_v2.py:63-68`)이 이 관계를 고정한다.
- `_O`(`:96`): 열 이름 → 출력 인덱스. `_O_*` 전역 정수(`:108-144`)는 numba 가 컴파일 때 상수로 굳힌다.
- `_LOG_COLS`(`:99-102`) 12열: `log_cumval, same_size_val10, buyval1, buyval3, buyval10, sellval1, sellval3, sellval5, maxbuy5, sv20, sv60, bv30`. 원본에서 `np.log1p` 가 걸린 열이다. `_LOG_IDX`(`:103`)는 int64 배열이다. `n_tr*`·`sweep*`·`burst_secs10` 은 log 를 걸지 않는다.

**입력 인덱스**(`:147`): `_BB=0, _BA=1, _STG=2, _BQ1=3, _AQ1=4, _BD3=5, _AD3=6, _BQR=7, _AQR=8`.

**state 레이아웃**(`:148-157`, 32칸)

| 인덱스 | 이름 | 내용 | 초기값 |
|---|---|---|---|
| 0 | `_S_T` | 경과 초 `t` | 0 |
| 1..9 | `_S_FF + k` | 입력 9개 전방채움 | nan |
| 10 | `_S_LAST` | 직전 체결가(전방채움) | nan |
| 11..14 | `_S_PB/PA/PBQ/PAQ` | 직전 초 bb·ba·bq1·aq1(OFI) | nan |
| 15..20 | `_S_CNTR/CBUY/CSELL/CE/CBURST/CVAL` | 누적합: 체결 수, 매수대금, 매도대금, OFI, 폭주 초, 총대금 | 0 |
| 21..27 | `_S_RM_*` | pandas `roll_mean` 상태: `nobs, sum_x, compensation_add, compensation_remove, neg_ct, num_consecutive_same_value, prev_value` | 0 |
| 28..31 | `_S_HI_H/HI_T/LO_H/LO_T` | 300초 최고·최저 단조 덱의 머리·꼬리(단조 증가 카운터) | 0 |

**hist 레이아웃**(`:159-161`, 12행 × 301열, 열 = `t % 301`)

| 행 | 이름 | 내용 |
|---|---|---|
| 0..4 | `_H_CNTR/CBUY/CSELL/CE/CBURST` | 누적합(롤링 합 = 누적합 차) |
| 5 | `_H_MID` | mid(지연 조회·덱 값 조회) |
| 6 | `_H_STG` | strength(지연 조회) |
| 7 | `_H_DEP` | 그 초 `dval`(롤링 평균에서 뺄 값) |
| 8 | `_H_SW` | 그 초 `sweep_ticks1` |
| 9 | `_H_MB` | 그 초 최대 단일 매수 체결대금 |
| 10, 11 | `_H_DQHI`, `_H_DQLO` | 덱 저장소: 덱 위치 `p % 301` 에 격자 초 인덱스를 float 로 담는다 |

- `RING_V2 = 301`(`:162-163`): 가장 먼 조회가 `t−300`(`ret300`, 덱 만료)이다. 쓰는 슬롯 `t % 301` 과 읽는 슬롯 `(t−300) % 301 = (t+1) % 301` 이 겹치지 않는다. 다른 창(≤ 60)도 마찬가지다.
- `_EXT_WIN = 300`, `_DEPTH_WIN = 60`, `_SAME_WIN = 10`(`:164-166`). `_FMAX`(`:167`)는 `np.finfo(float64).max` 와 같은 값(`np.nan_to_num` 의 ±inf 대체값)이다.

### 3.2 `new_state_v2()` (`:170-176`)

- `state` 0, 전방채움·`last`(`1..10`, `:173`)와 직전 초 4칸(`11..14`, `:174`)은 nan, `hist` 는 전부 nan. 롤링 평균 상태(21..27)는 0 이고 `t == 0` 분기가 `prev_value` 를 맞춘다(§3.10 단계 7).

### 3.3 `_nan_to_num(v)` (`:179-187`, njit)

- `np.nan_to_num` 스칼라판: nan → 0, +inf → `_FMAX`, −inf → `−_FMAX`. OFI 합(`:430`), 두께(`:457`), 쓸기 틱(`:467`)에 쓴다.

### 3.4 `_rsum(hist, row, total, t, w)` (`:190-195`, njit)

- 원본 `rsum`: `c[t+1] − c[t+1−w]`. v1 `_roll_sum` 과 달리 **앞머리(`t < w`)는 nan 이 아니라 부분합**(`prev = 0.0`, `:194`)이다.
- `w = 1` 도 그 초 값을 직접 쓰지 않고 누적합 차로 낸다 — 원본과 반올림을 맞추려는 의도다(`:13-14`).
- 호출 전에 `hist[row, t % 301]` 에 이번 누적합을 이미 써 두었지만(`:443-447`), `_rsum` 은 `total` 인자와 `t−w` 슬롯만 읽으므로 상관없다.

### 3.5 `_lag(hist, row, t, k)` (`:198-203`, njit)

- `t−k < 0` 이면 nan, 아니면 `hist[row, (t−k) % 301]`. 호출: mid 300(`:479`), stg 2·3·5(`:502-504`).

### 3.6 `_roll_max(hist, row, t, w)` (`:206-217`, njit)

- `pandas.rolling(w, min_periods=1).max` 를 순진하게 O(w) 로 구현한다. 현재 슬롯부터 시작해 `k = 1..w−1` 을 거꾸로 보고 `j < 0` 이면 멈춘다(앞머리 부분 창).
- **전제: 입력에 nan 이 없다**(`:208`). nan 이 있으면 `v > m` 비교가 nan 을 무시하는데, 첫 값 `m` 이 nan 이면 nan 이 그대로 남아 pandas(nan 무시)와 달라진다. 실제 입력 `_H_SW`(`_nan_to_num` 결과, `:467-468`)와 `_H_MB`(초기 0, `v > maxbuy` 비교라 nan 이 못 들어감, `:377`, `:390`)는 nan 이 없어 전제가 성립한다.
- 호출: `sweep_ticks3`(w=3), `maxbuy5`(w=5), `sweep10`(w=10). 복잡도 O(w).

### 3.7 pandas `roll_mean` 에뮬레이션 — `_mean_add`(`:220-236`), `_mean_remove`(`:239-250`), `_mean_value`(`:253-266`)

pandas `_libs/window/aggregations.pyx` 의 `add_mean`/`remove_mean`/`calc_mean` 과 한 줄씩 대응한다.

| pandas | 커널 | 비고 |
|---|---|---|
| `if val == val:` | `:223`, `:242` | nan 은 무시. 여기서는 `dval` 이 `_nan_to_num` 을 거쳐 nan 이 안 들어온다 |
| `nobs += 1` / `-= 1` | `:224`, `:243` | |
| `y = val − comp_add; t = sum + y; comp_add = t − sum − y; sum = t` | `:225-229` | 더하기 보정항 |
| `y = −val − comp_rem; …` | `:244-248` | 빼기 보정항은 **따로** |
| `if signbit(val): neg_ct ±= 1` | `math.copysign(1.0, val) < 0.0` (`:230`, `:249`) | `−0.0` 도 음수로 센다(signbit 과 같다) |
| `if val == prev_value: num_consecutive += 1 else = 1; prev_value = val` | `:232-236` | 더할 때만 |
| `calc_mean`: `nobs >= minp(1)` 이면 `sum/nobs`, `num_consecutive >= nobs` 면 `prev_value`, `neg_ct == 0 ∧ result < 0` 이면 0, `neg_ct == nobs ∧ result > 0` 이면 0 | `:256-266` | `nobs < 1` 이면 nan |

- 고정 창 60·`min_periods=1` 의 pandas 루프는 `i = 0` 에서 "setup"(`prev_value = values[0]`, `num_consecutive = 0`, 합 0)을 한 번 하고, 그다음부터는 `start[i−1]..start[i]` 를 빼고 `end[i−1]..end[i]` 를 더한다. 커널의 `t == 0` 분기(`:458-460`)가 그 setup 이고, `t ≥ 60` 에서 `t−60` 슬롯 값을 빼고(`:461-462`) 매 초 더한다(`:463`). 빼기가 더하기보다 먼저인 순서도 pandas 와 같다.
- numba 는 `fastmath` 없이 컴파일되므로(`_jit.py:39`) Kahan 보정항을 재결합으로 지우지 않는다.

### 3.8 `_extreme(hist, state, dq_row, s_head, s_tail, x, t, want_max)` (`:269-302`, njit)

- 목적: 원본 `_roll_extreme(mid, 300, ·)`(단조 덱)의 한 걸음. **최근 300초(현재 포함, `[t−299, t]`)** 의 nan 아닌 mid 의 최댓값/최솟값을 낸다.
- 알고리즘:
  1. 머리·꼬리 카운터를 state 에서 읽는다(`:281-282`).
  2. 만료 제거: 머리 원소의 격자 초가 `≤ t−300` 이면 버린다(`:285-286`). 원본은 넣은 뒤 버리지만 먼저 버려도 남는 원소는 같다(`:283-284`). 덱 크기가 299 이하가 된 뒤 하나를 넣으므로 최대 300 < 301 이라 덱 저장소가 링버퍼를 넘치지 않는다.
  3. `x` 가 nan 이 아니면 꼬리에서 `x` 보다 나쁘거나 같은 값(최대 덱이면 `last <= x`)을 빼고(`:288-293`) `t` 를 넣는다(`:294-295`). 값 비교는 `hist[_H_MID, idx % 301]` 로 한다 — `idx ≥ t−299` 라 링버퍼가 아직 덮지 않았다. 같은 값이면 최신 것을 남긴다.
  4. 두 번째 만료 루프(`:296-297`)는 방금 넣은 `t` 가 만료될 수 없어 실질적으로 아무것도 하지 않는다(무해).
  5. 머리 원소의 mid 를 돌려주고, 덱이 비면 nan(`:300-302`).
- 엣지: `x` nan(빈 호가창)이면 넣지 않는다. 창 안에 유효 mid 가 하나도 없으면 nan 이다(pandas `min_periods=1` 이 nan 이 아닌 관측을 세는 것과 같다).
- `_H_MID[t % 301]` 은 `step_v2` 가 `_extreme` 호출 **전에** 쓴다(`:448`) — 3단계가 방금 넣은 `t` 의 값을 읽을 수 있어야 하기 때문이다.
- 복잡도: 상각 O(1). 카운터는 하루 최대 22,800 이라 float 로 정확히 담긴다.

### 3.9 `_same_size_val(ptr, ptr_t0, price, vol, side, t)` (`:305-342`, njit)

- 목적: 83번 `_window_trade_stats` 의 `same_val`. 최근 10초(`[max(0, t−9), t]`) **매수 주도** 체결 중 가장 많이 반복된 수량(동률이면 작은 수량) × 반복 횟수 × 창 안 마지막 매수 체결가.
- 알고리즘: `lo = ptr[max(0,t−9) − ptr_t0]`, `hi = ptr[t+1 − ptr_t0]`(`:316-317`). 비면 0(`:318-319`). 매수 체결 수량을 모으고 마지막 매수 가격을 기록한다(`:320-327`). 2건 미만이면 0(`:328-329`). 정렬 후 연속 구간의 최장 길이를 찾는다 — `run > best` 가 엄격 비교라 동률에서는 먼저 나온(= 작은) 수량이 남는다(`:330-341`). `best · bestv · last_px` 를 돌려준다(`:342`).
- 엣지: 매수가 2건 이상인데 수량이 전부 다르면 `best = 1`, `bestv = 최소 수량`이라 `1 × 최소수량 × 가격` 이 된다(0 이 아니다 — 원본 정의). nan 수량은 정렬에서 맨 뒤로 가고 `nan == nan` 이 거짓이라 연속 구간을 만들지 못한다. 마지막 매수 가격이 nan 이면 결과도 nan 이다.
- 복잡도: O(k log k), k = 10초 창 체결 수. **매 초 `np.empty(hi − lo)` 를 할당**한다(`:320`).

### 3.10 `step_v2(...)` (`:345-514`, njit) — 핵심 커널

입력:

| 인자 | 형·shape | 의미 |
|---|---|---|
| `x` | f64 `(9,)` | `INPUT_COLUMNS_V2` 한 행(갱신 없으면 nan) |
| `ptr`, `ptr_t0` | int64 CSR, int | 초 `s` 의 체결 = `[ptr[s − ptr_t0], ptr[s+1 − ptr_t0])` |
| `price`, `vol`, `side` | f64 | 체결가(원), 수량(주), 방향(+1 매수 주도, −1 매도 주도, 0 모름) |
| `state`, `hist`, `out` | §3.1 | 제자리 갱신·출력 |
| `bounds`, `ticks`, `top` | `TickTable` | 호가단위 |

알고리즘(번호는 실행 순서):

1. `t = int(state[0])`(`:367`). 입력 9개 전방채움(`:368-371`) — 원시값 기준(0 가격도 저장).
2. **그 초 체결 집계 — 83번 `_per_second`**(`:373-397`): `ntr` 건수(방향 무관), `buy`/`sell` 대금(`price·vol`, 방향 ±만), `nbuy`, `maxbuy`(최대 단일 매수 대금), `bhi`/`blo`(**매수 체결만**의 최고·최저가). `side == 0` 체결은 `ntr` 에만 들어간다.
3. 마지막 체결가(`:398-401`): 그 초에 체결이 있고 마지막 체결가가 nan 이 아니면 `state[10]` 갱신(원본 `ffill(last_px)` — 마지막 값이 nan 이면 이전 값 유지).
4. 전방채움 값 읽기, **0 이하 가격 → nan**(`:404-409`). `mid = (bb + ba)/2`(`:417`).
5. **호가단위**(`:418-421`): `pt = ba`(nan 이면 1000), `< 1` 이면 1, `tick = tick_of(pt)`. 원본 `_tick_np` 는 `tick_size(Decimal(int(max(p, 1))))`(`_lob_golden_v2.py:50-55`)로 `int` 절삭을 한다. 커널은 절삭하지 않지만, 호가단위 경계가 정수이고 `p ≥ 1` 이면 `p < b ⇔ int(p) < b` 이라 결과가 같다(`ticks.py` 가 경계 ±0.5 를 정본과 대조, `ticks.py:132-138`).
6. **OFI — 83번**(`:424-434`): `e = nan_to_num([bb≥pb]·bq1 − [bb≤pb]·pbq − [ba≤pa]·aq1 + [ba≥pa]·paq)`. 첫 초는 `pbq`·`paq` 가 nan 이라 `0·nan = nan` → `e = 0`. 잔량 하나라도 nan 이면 0(v1 의 명시적 검사와 결과가 같다). 직전 값을 갱신한다.
7. **누적합·hist 기록**(`:436-454`): `c_ntr, c_buy, c_sell, c_e, c_burst(+[nbuy ≥ 5]), c_val(+buy+sell)`. hist 에 누적합 5개와 mid 를 `t % 301` 에 쓴다. `c_val` 은 hist 에 두지 않는다(창 합이 필요 없어서).
8. **ofiw 분모 — 84번**(`:456-465`): `dval = nan_to_num((bqr + aqr)/2)`(원시 잔량, 유효성 무관). §3.7 의 pandas 롤링 평균 갱신 뒤 `depth = mean + 1`.
9. **쓸기 틱**(`:467-469`): `sw = nan_to_num((bhi − blo)/tick)`(매수 체결이 없으면 0). `hist[_H_SW]`·`hist[_H_MB]` 에 기록.
10. **300초 극값**(`:471-472`): `hv`, `lv`(§3.8).
11. **출력 37열**(`:474-511`, 카탈로그 아래).
12. `hist[_H_STG, slot] = stg`(`:513`) — 지연 조회 뒤에 쓴다. `state[0] = t + 1`(`:514`).

**특징 카탈로그**(`STEP_COLUMNS_V2` 순서. "원" 단위 열은 커널 밖에서 `log1p` 를 건 뒤 "log 원". 앞머리는 롤링 합이 부분합이라 nan 이 아니다)

| # | 열 | 식(코드 위치) | 창 | 단위 | nan 정책 |
|---|---|---|---|---|---|
| 0 | `sec` | `float(t)` (`:474`) | — | 격자 초(0 = 시작 초) | 없음 |
| 1 | `log_cumval` | `log1p(c_val)` (`:475`, 밖 `:590`/`:757`) | 장 시작부터 | log 원 | 체결값에 nan 이 한 번 섞이면 그 뒤 계속 nan(§7-3) |
| 2 | `spread_bp` | `div(ba − bb, mid)·1e4` (`:476`) | 순간 | bp | 한쪽 nan → nan, 교차면 음수 |
| 3 | `n_tr10` | `rsum(c_ntr, 10)` (`:477`) | 10 | 건 | 없음 |
| 4 | `dist_lo300` | `(div(mid, lv) − 1)·1e4` (`:478`) | `[t−299, t]` | bp(≥ 0) | mid nan 또는 창 안 유효 mid 없음 → nan |
| 5 | `ret300` | `(div(mid, mid[t−300]) − 1)·1e4` (`:479`) | 300 지연 | bp | `t < 300` 또는 어느 mid 든 nan → nan |
| 6 | `same_size_val10` | `log1p(_same_size_val)` (`:480`) | 10 | log 원 | 매수 2건 미만이면 0 |
| 7 | `sweep_ticks3` | `max(sw, 3초)` (`:481`) | 3 | 틱 | 없음 |
| 8 | `dist_hi300` | `(div(mid, hv) − 1)·1e4` (`:482`) | `[t−299, t]` | bp(≤ 0) | `dist_lo300` 과 같음 |
| 9 | `micro_dev` | `micro = div(bb·aqr + ba·bqr, bqr + aqr)`; `(div(micro, mid) − 1)·1e4` (`:483-484`) | 순간 | bp | 원시 잔량 nan(첫 스냅샷 전)·합 0(`0/0`)·mid nan → nan |
| 10 | `imb3` | `div(bd3 − ad3, bd3 + ad3)` (`:485`) | 순간 | [−1, 1] | 첫 유효 스냅샷 전 nan, `0/0` nan |
| 11 | `ntr60` | `rsum(c_ntr, 60)` (`:486`) | 60 | 건 | 없음 |
| 12 | `n_tr5` | `rsum(c_ntr, 5)` (`:487`) | 5 | 건 | 없음 |
| 13 | `buyval3` | `log1p(rsum(c_buy, 3))` (`:488`) | 3 | log 원 | nan 체결값 전파 |
| 14 | `n_tr1` | `rsum(c_ntr, 1)` (`:489`) | 1 | 건 | 없음 |
| 15 | `burst_secs10` | `rsum(c_burst, 10)` (`:490`) | 10 | 초 수(매수 5건 이상인 초) | 없음 |
| 16 | `buyval1` | `log1p(rsum(c_buy, 1))` (`:491`) | 1 | log 원 | nan 전파 |
| 17 | `sv20` | `log1p(rsum(c_sell, 20))` (`:492`) | 20 | log 원 | nan 전파 |
| 18 | `bv30` | `log1p(rsum(c_buy, 30))` (`:493`) | 30 | log 원 | nan 전파 |
| 19 | `buyval10` | `log1p(rsum(c_buy, 10))` (`:494`) | 10 | log 원 | nan 전파 |
| 20 | `sv60` | `log1p(rsum(c_sell, 60))` (`:495`) | 60 | log 원 | nan 전파 |
| 21 | `sellval5` | `log1p(rsum(c_sell, 5))` (`:496`) | 5 | log 원 | nan 전파 |
| 22 | `sellval3` | `log1p(rsum(c_sell, 3))` (`:497`) | 3 | log 원 | nan 전파 |
| 23 | `maxbuy5` | `log1p(max(maxbuy, 5초))` (`:498`) | 5 | log 원 | 없음 |
| 24 | `sweep10` | `max(sw, 10초)` (`:499`) | 10 | 틱 | 없음 |
| 25 | `sellval1` | `log1p(rsum(c_sell, 1))` (`:500`) | 1 | log 원 | nan 전파 |
| 26 | `sweep_ticks1` | `sw` (`:501`) | 1 | 틱 | 없음(0 대체) |
| 27 | `dstr3` | `stg − stg[t−3]` (`:502`) | 3 | %p | `t < 3` 또는 stg nan → nan |
| 28 | `dstr5` | `stg − stg[t−5]` (`:503`) | 5 | %p | 같음 |
| 29 | `dS2` | `stg − stg[t−2]` (`:504`) | 2 | %p | 같음 |
| 30 | `ofiw20` | `rsum(c_e, 20)/depth` (`:505`) | 20 / 분모 60 | 주/주 | 없음(`e`·`depth` 유한) |
| 31 | `ofiw30` | `rsum(c_e, 30)/depth` (`:506`) | 30 | 주/주 | 없음 |
| 32 | `ofiw60` | `rsum(c_e, 60)/depth` (`:507`) | 60 | 주/주 | 없음 |
| 33 | `ofiw1` | `rsum(c_e, 1)/depth` (`:508`) | 1 | 주/주 | 없음 |
| 34 | `ofiw2` | `rsum(c_e, 2)/depth` (`:509`) | 2 | 주/주 | 없음 |
| 35 | `cumval` | `c_val` (`:510`) | 장 시작부터 | 원(**원값**, log 아님) | nan 전파 |
| 36 | `last` | 직전 체결가 전방채움 (`:511`) | — | 원 | 첫 체결 전 nan |

엣지 동작 요약:

- **빈 호가창(장 초반)**: bb·ba nan → `mid`, `spread_bp`, `dist_*`, `ret300`, `micro_dev` 가 nan. `tick` 은 1000원 가격대 단위. OFI 0. `depth` 는 원시 잔량에 따라 정해진다.
- **체결 없는 초**: 집계 0, `last` 유지, `sw = 0`. 롤링 합은 정상 진행.
- **교차·잠김 호가**: v2 는 `book_ok` 같은 게이트가 없다. `spread_bp ≤ 0` 이 그대로 나간다(원본과 같다).
- **무효 스냅샷(bid1 = 0)**: `bid/ask/bq1/aq1/bd3/ad3` 는 그 초 틱 값 또는 전방채움이 쓰이지만 `*_raw` 는 그 무효 스냅샷 잔량으로 갱신된다 — `micro_dev`·`ofiw` 분모가 유효성 필터 없이 원시 잔량을 쓰는 84번 동작을 그대로 따른다(`:84-86`).
- **0 나눗셈**: 비율은 `div` 로 numpy 의미(`x/0 = ±inf`, `0/0 = nan`)를 따른다. 직접 쓰는 `/` 는 `(bhi − blo)/tick`(tick > 0)과 `/ depth`(`mean + 1`, 원시 잔량이 음수가 아니면 ≥ 1) 두 곳뿐이다.
- 복잡도: O(그 초 체결 수 + 10초 창 체결 수·log + 상수). 할당은 `_same_size_val` 의 임시 배열 하나.

### 3.11 `_run_v2(...)` (`:517-534`, njit)

- `out = empty((n, 37))`, 각 초에 `step_v2(X[i], ptr, 0, ...)` — 배치는 하루치 CSR 전체를 `ptr_t0 = 0` 으로 넘긴다.

### 3.12 `_f64(a)` (`:537-538`)

- `np.ascontiguousarray(a, dtype=np.float64)`. 0차원 입력은 1차원으로 올라간다.

### 3.13 `_check_csr(n, ptr, price, vol, side)` (`:541-560`)

- 검사: `ptr.shape == (n+1,)`(`:551-552`), 체결 배열 세 개의 길이가 같음(`:553-554`), `ptr[0] == 0`(`:555-556`), `ptr[-1] ≤ len(price)`(`:557-558`), `n > 0` 이면 `ptr` 비감소(`:559-560`).
- 의도(`:545-549`): numba 경로는 경계 검사가 없어 깨진 CSR 이 "조용히 엉뚱한 메모리"를 읽는다 — 장중 재시작 복구에서 특히 위험하다.
- `ptr[-1] < len(price)` 는 허용한다. `from_history(X[:cut], ptr[:cut+1], price, vol, side)` 처럼 전체 체결 배열과 잘린 `ptr` 를 같이 넘기는 사용(`test_lob_features_v2.py:210`)이 이 허용에 기댄다.

### 3.14 `compute_features_v2(...)` (`:563-591`)

1. `X = _f64(inputs)`, 2차원·9열 검사(`:581-583`).
2. `ptr` 를 int64 contiguous 로(`:584`). 실수 배열이면 조용히 절삭된다.
3. 체결 배열을 f64 로 바꾸고 `_check_csr`(`:585-586`).
4. 호가단위 표, 새 상태, `_run_v2`(`:587-589`).
5. `F[:, _LOG_IDX] = np.log1p(F[:, _LOG_IDX])`(`:590`) — 팬시 인덱스라 `(n, 12)` 연속 복사본에 ufunc 를 건 뒤 되돌려 쓴다.
- 반환: float64 `(n, 37)`. 원본 학습 캐시는 이것을 float32 로 저장했다. 정책 입력이 필요하면 받는 쪽에서 `.astype(np.float32)` 를 한다(`:24-27`).

### 3.15 `cross_section_ranks_v2(cumval, last, prevclose)` (`:594-619`)

- 목적: 84번 `build_day` 의 순위 두 열을 원본 식 그대로 옮긴 편의 함수(`_lob_golden_v2.py:416-418` 과 같은 줄).
- 입력: `cumval`·`last` 는 `(종목,)` 또는 `(종목, n)`, `prevclose` 는 `(종목,)`(`:612-613`).
- 알고리즘:
  1. `rank = (−cum).argsort(0).argsort(0) + 1`(`:614`) — 누적대금 내림차순 순위. nan 은 `−nan` 이 정렬 끝으로 가서 최하위가 된다.
  2. `pc` 를 브로드캐스트 모양으로 바꾼다(`:615`).
  3. `dayret = (last/pc − 1)·100`(`:616-617`, 0 나눗셈 경고 억제).
  4. `dayret_rank = (−nan_to_num(dayret, nan=−1e9)).argsort(0).argsort(0) + 1`(`:618`) — nan 은 −1e9 로 바뀌어 최하위다. **±inf 는 `nan_to_num` 이 ±1.797e308 로 바꾼다**(§7-5).
  5. 둘 다 float 로 반환(`:619`).
- 동점: `argsort` 기본 `kind="quicksort"`(불안정)다. docstring 은 "종목코드 정렬이어야 동점 순위가 같다"고 하지만, 같은 입력 순서에서도 동점 처리는 numpy 정렬 구현에 달려 있다(§7-1).
- 순위 대상 집합: 원본은 "그날 틱 500건 이상" 종목(`_lob_golden_v2.py:413` `features_by_code` 의 `len(g) >= 500`)인데, 이 집합은 장이 끝나야 정해진다(미래 정보). 집합 선택은 호출부 몫이다(`:66-69`, `:606-607`).
- 복잡도: O(종목 log 종목 × n).

### 3.16 `_push_trades(ptr, pbuf, vbuf, sbuf, t, price, vol, side)` (`:622-656`, njit)

- 목적: 실시간 체결 버퍼를 최근 10초로 유지하고 초 `t` 의 체결을 붙인다.
- 불변식(docstring `:635-636`):
  - 호출 전: `ptr[k]` = 초 `max(0, t−10) + k` 의 시작(`ptr[0] = 0`), `ptr[min(t, 10)]` = 버퍼 끝.
  - 호출 뒤: `ptr[k]` = 초 `max(0, t−9) + k` 의 시작, `ptr[min(t, 9) + 1]` = 끝.
- 알고리즘: `t ≥ 10` 이면 초 `t−10` 의 체결(`[0, ptr[1])`)을 버리도록 `[ptr[1], ptr[10])` 을 앞으로 당기고(`:640-645`, 목적지가 원본보다 앞이라 오름차순 제자리 복사가 안전하다) `ptr` 를 한 칸 밀며 `base` 를 뺀다(`:646-647`). `m = 9`. `t < 10` 이면 `m = t`. 초 `t` 의 체결을 `ptr[m]` 뒤에 붙이고 `ptr[m+1]` 을 설정한다(`:651-656`).
- 검증(손으로 따라감): `t = 9 → 10` 전환에서 `t = 9` 호출 뒤 `ptr[0..9]` = 초 0..9 시작, `ptr[10]` = 끝이고, 이것이 `t = 10` 의 호출 전 불변식(`t−10+k = k`)과 맞는다.
- 용량 확인은 호출부(`_advance`) 몫이다(`:637`).

### 3.17 `SecondFeatureStreamV2` (`:659-780`)

- **`__init__`**(`:674-682`): 호가단위 표, 새 상태, 출력 버퍼 `(37,)`, `_ptr` `(11,)` 0, 체결 버퍼 3개 × 256(`_INIT_TRADES`, `:672`).
- **`from_history`**(`:684-707`): `X`·CSR 을 검증하고(`:697-702`, `ptr` 는 `np.asarray` — 연속성은 커널로 넘기지 않으니 상관없다) 새 스트림에서 초마다 `_advance(X[t], price[a:b], ...)` 를 부른다(`:704-706`). 출력·log1p·복사를 건너뛰어 빠르다. 결과 상태는 같은 초 수만큼 `update_array` 를 부른 것과 같다(같은 `_advance` 경로). 다음 호출은 초 `len(inputs)` 다.
- **`seconds`**(`:709-712`), **`nbytes`**(`:714-718`): `state` 256 + `hist` 28,896 + `out` 296 + `ptr` 88 + 체결 버퍼 3 × 2,048 = **35,680 바이트**(초기). 테스트 상한은 100,000(`test_lob_features_v2.py:180`).
- **`_advance(x, price, vol, side)`**(`:720-738`):
  1. `t = seconds`, `k = len(price)`.
  2. `need` = 남길 체결 수(`ptr[min(t,10)] − (ptr[1] if t ≥ 10 else 0)`) + `k`(`:727`). 넘치면 용량을 `max(2·len, need)` 로 키우고 현재 쓰인 `[0, ptr[min(t,10)])` 를 복사한다(`:728-734`). 버퍼는 늘기만 하고 줄지 않는다(10초 창 최대 체결 수까지).
  3. `_push_trades`(`:735`).
  4. `t0 = max(0, t−9)` 로 `step_v2`(`:736-738`). 커널은 `p0 = ptr[t − t0]`, `p1 = ptr[t+1 − t0]`, 창 시작 `ptr[max(0,t−9) − t0] = ptr[0]` 을 읽는다 — §3.16 불변식과 맞는다.
- **`update_array(x, price=(), volume=(), side=())`**(`:740-758`): 모두 f64 1차원으로 바꾸고(`:749-750`) `x` 길이 9·체결 세 배열 길이 일치를 검사한다(`:751-754`). `_advance` 뒤 `self._out.copy()` 에 `log1p` 를 걸어 **새 배열**을 반환한다(`:756-758`).
- **`update(**kw)`**(`:760-780`): 키워드 9개 + 체결 배열 → `update_array` → `dict(zip(STEP_COLUMNS_V2, r.tolist(), strict=True))`.
- 계약(docstring `:660-670`): 체결·호가가 없는 초도 빠짐없이 넣는다(입력 nan, 체결 빈 배열). 커널 상태가 그날 09:00 부터의 누적(누적대금·Kahan 합·300초 덱)이라, 장중 재시작은 반드시 `from_history` 로 처음부터 다시 넣는다.

### 3.18 `aggregate_seconds_v2(ticks, quotes, *, start_sec=None, end_sec=None)` (`:783-844`)

1. 기본 `start = SESSION_START_SEC(32,400)`, `end = SESSION_END_SEC(55,200)` → `n = 22,800`(`:805-808`). `end ≤ start` 는 검증하지 않는다(§7-9).
2. `ticks` 열 확인(`_TICK_COLS`, `:783`, `:807`). 초 인덱스를 구하고(`:809`) 장 밖 행을 버린다(`:810-812`).
3. **틱 초 정렬 검사**(`:813-814`): `diff(sec) < 0` 이면 `ValueError`. 같은 초 안의 `seq` 순서는 검사할 수 없다.
4. 체결 배열(`:815-817`): `price`, `vol` f64. `side = to_numpy(int64).astype(float64)` — 원본과 같은 int64 캐스트(`_lob_golden_v2.py:205`, `:350`)(§7-2).
5. `ptr = [0, cumsum(bincount(sec, minlength=n))]`(`:818-819`).
6. `X` 를 nan 으로 채우고(`:821`), 그 초 **마지막 틱**의 `strength`·`best_bid`·`best_ask` 를 넣는다(`:822-824`, 같은 초 중복 인덱스는 마지막 대입이 남는다 — §7-6).
7. 호가가 있으면(`:825`): 열 확인. 장 안 스냅샷의 **원시** `bidqty1/askqty1` 를 유효성 무관하게 `*_raw` 에 넣는다(`:829-831`). 유효(`bid1 > 0 ∧ ask1 > 0`, `:835`) 스냅샷만 `bid/ask`(틱 값을 덮음)·`bidqty1/askqty1`·`bid_depth3 = (qty1+qty2+qty3, nan 건너뛴 합)·bid1` 에 넣는다(`:836-843`). pandas `sum(axis=1)` 은 `skipna=True`, `min_count=0` 이라 세 잔량이 모두 nan 이면 0 이 된다.
8. `(X, (ptr, price, vol, side))` 반환(`:844`).
- `quotes` 의 시간 정렬은 검사하지 않는다(§7-4). `quotes` 가 비어 있으면 열 확인도 건너뛴다(`:825-826`).
- 복잡도 O(틱 + 호가).

## 4. 데이터 흐름 명세

```
[배치 / 연구]
ticks(ts, seq 정렬; price, volume, side, strength, best_bid, best_ask)   quotes(ts 정렬; bid1, ask1, bidqty1..3, askqty1..3)
        │                                                                  │
        └──────────────────► aggregate_seconds_v2 (:788-844) ◄─────────────┘
              X (n, 9):   bid/ask/strength ← 그 초 마지막 틱  → 유효 스냅샷이 있으면 bid/ask 를 1호가로 덮음
                          bidqty1/askqty1/bid_depth3/ask_depth3 ← 그 초 마지막 "유효" 스냅샷
                          bidqty1_raw/askqty1_raw ← 그 초 마지막 스냅샷(유효성 무관)
              CSR:        ptr (n+1), price, volume, side(±1/0)  — 초 s 의 체결 = [ptr[s], ptr[s+1])
                                   │
                                   ▼
              compute_features_v2 → _check_csr → _run_v2 → step_v2 × n (ptr_t0 = 0)
                                   │  F (n, 37) float64, 12열 np.log1p
                                   ▼
              FEATURE_SET_V2 35열 + cumval/last ──► cross_section_ranks_v2(F[:,:,cumval], F[:,:,last], prevclose)
                                                     → cum_rank, dayret_rank (호출부가 종목 집합·종목코드 순서를 정함)
                                   │
                                   ▼  (정책 입력이 필요하면) .astype(np.float32) — 학습 캐시와 같은 변환
                          scalp-it 93·94번 정책 / 연구

[실시간 / 실매매]  초 s 가 닫힐 때(빠짐없이, 체결 없는 초도)
  x(9) = 가이드 규칙대로(docs/guide.md 실시간 블록) — 배치 aggregate_seconds_v2 와 같은 규칙
  그 초 체결 (price[], volume[], side[]) — (ts, seq) 순
        │
        ▼
  SecondFeatureStreamV2.update_array(x, price, volume, side)
        → _advance: 체결 버퍼 10초 유지(_push_trades) → step_v2(ptr_t0 = max(0, s−9))
        → out.copy() + log1p → 새 (37,) 배열
  장중 재시작: SecondFeatureStreamV2.from_history(그날 X[:s], ptr[:s+1], price, vol, side) 로 상태 복구
```

**v1 대 v2**: 자세한 표는 `features.py.md` §4 에 있다. 요지만 다시 적는다.

- 체결 입력: v1 은 초 집계, v2 는 개별 체결 CSR — v2 커널이 `ntr`, `maxbuy`, `bhi/blo`, 10초 창 동일 수량 통계를 직접 계산한다.
- 롤링 앞머리: v1 nan, v2 부분합.
- 수익률·거리 단위: v1 비율, v2 bp.
- 두께 평균: v1 누적합 차(ulp 오차 허용), v2 pandas Kahan 상태 재현(비트 동일).
- log 변환: v2 만, 커널 밖 `np.log1p`(numpy SIMD 경로와 같게 하려고, `:19-20`).
- 실시간 반환: v1 내부 버퍼, v2 새 배열. 입력 검증: v2 만. 재시작 복구: v2 만.
- 게이트(`book_ok`)·라벨: v1 만.

## 5. 상태·동시성·I/O

- 모듈 전역 가변 상태 없음. `_LOG_IDX` 등은 읽기 전용 상수다.
- `SecondFeatureStreamV2` 인스턴스는 `_state`·`_hist`·`_out`·`_ptr`·체결 버퍼를 제자리에서 바꾸고, `_advance` 가 버퍼 속성을 교체한다(`setattr`, `:731-734`). **한 인스턴스를 여러 스레드에서 부르면 안 된다**. 종목별 인스턴스를 스레드마다 나누는 것은 안전하다(`step_v2` 는 `nogil=True`).
- 메모리: 인스턴스당 약 35.7 KB(§3.17)이고, 10초 창 체결 폭주 때만 버퍼가 커진다(줄지 않음). 종목 수천 개 × 36 KB ≈ 수십~백수십 MB 수준이다.
- I/O 없음. pandas 는 `aggregate_seconds_v2` 에서만 쓴다.
- numba 디스크 캐시: `step_v2` 는 다른 파일의 `tick_of`(`ticks.py:110`)·`div`(`_jit.py:42`)를 부른다. CLAUDE.md 경고대로 피호출 커널만 바뀌면 캐시가 무효화되지 않을 수 있다 — `*.nbi`/`*.nbc` 를 지우고 다시 돌린다.

## 6. 불변 조건과 계약

- **원본 동일성(허용 오차 0)**: `test_batch_matches_original`(`test_lob_features_v2.py:71-95`)이 seed 3개 × 4종목 × 35열을 `np.array_equal(equal_nan=True)` 와 dtype 일치로 대조하고, float32 변환 뒤도 대조한다(`:82-85`). 순위 편의 함수도 원본 식과 2차원·1차원 모두 대조한다(`:86-95`).
- **배치 == 실시간**: 같은 `step_v2`, 같은 체결 순서, 같은 `ptr` 창(§3.16 불변식), 같은 `np.log1p` 를 쓴다. 테스트: `test_stream_equals_batch_bit_for_bit`(`:113-135`, 4종목 동시 진행), `test_stream_returns_fresh_array_each_update`(`:138-160`), 메모리·폭주(`:163-202`).
- **재시작 == 연속**: `test_from_history_resumes_bit_for_bit`(`:205-217`, 9137초에서 끊고 700초).
- **numba == 폴백**: `test_numba_and_fallback_identical_v2`(`:291-298`)가 배치·스트림 모두 대조한다. 폴백이 `ZeroDivisionError` 를 낼 수 있는 `/` 는 두 곳뿐이고(§3.10 엣지) 정상 입력에서는 분모가 0 이 아니다.
- **호출 계약**(입력 쪽에서 지켜야 하는 것):
  1. 모든 초를 순서대로 넣는다. 시작 초는 배치의 `start_sec` 과 같아야 `sec` 열이 같다.
  2. `x` 는 배치 규칙 그대로 넣는다 — 원시 0 가격을 nan 으로 "정리"해 넣으면 전방채움 결과가 달라진다(배치는 원시 0 을 저장한 뒤 nan 으로 만든다, `:368-371` → `:406-409`).
  3. 체결 `side` 는 배치와 같은 정수 의미(+1/−1/0)로 넣는다(§7-2).
  4. `tick_table` 은 배치·실시간이 같아야 한다.
  5. 순위 함수의 종목 순서는 종목코드 정렬이고, 대상 집합은 학습 때 기준과 맞춘다.
- **dtype**: 출력은 언제나 float64 다(`:24-27`). float32 변환은 소비자 몫이다.

## 7. 리뷰 소견

1. **[Medium] `cross_section_ranks_v2` 의 동점 순위가 불안정 정렬 구현에 달려 있다** — `features_v2.py:614`, `:618`.
   - 문제: `argsort(axis=0)` 기본값은 `kind="quicksort"`(불안정)라, 동점 원소의 상대 순서를 보장하지 않는다. docstring(`:601-602`)은 "종목코드 정렬이어야 동점 순위가 같다"고 하지만, 같은 입력 순서에서도 동점 처리는 numpy 버전·CPU 디스패치에 따라 바뀔 수 있다. numpy 1.25 릴리스 노트는 AVX-512 CPU 에서 `np.argsort` 를 x86-simd-sort 로 바꿨다고 밝힌다. 이 리뷰에서 실행해 확인하지는 않았다. `pyproject.toml:35` 는 `numpy>=1.24` 를 허용하고, lock 에는 2.4.6/2.5.3 이 있다.
   - 동점은 드물지 않다: 장 초반 체결 전 종목은 `cumval = 0` 으로 동점이고, `last` 가 nan 이거나 전일 종가가 없으면 `dayret = nan → −1e9` 로 동점이다(테스트 생성기가 일부러 만든다, `test_lob_features_v2.py:108-110`). 정책 입력 `cum_rank`·`dayret_rank` 가 학습 캐시를 만든 머신과 실매매 머신 사이에서 달라질 수 있다.
   - 테스트(`:86-95`)는 원본 식을 **같은 프로세스·같은 numpy** 로 돌려 대조하므로 이 차이를 잡지 못한다.
   - 제안(미적용): (a) 학습 캐시(flow84 pkl)에 저장된 순위로 동점 행을 대조해, 원본이 사실상 어떤 순서였는지 확인한다. (b) 기본값은 그대로 두고 `kind="stable"` 옵션을 추가하거나, 동점 정책을 명시한 새 함수를 낸다. (c) docstring 에 "동점 순서는 numpy 정렬 구현에 달려 있다"를 적는다.

2. **[Low] `side` 가 nan 인 체결을 배치와 실시간이 다르게 분류한다** — `features_v2.py:817` 대 `:750`, `:387-397`.
   - 문제: 배치는 `tk.side.to_numpy(np.int64)` 로 캐스트한다. float nan 을 int64 로 바꾸는 numpy 캐스트는 경고만 내고 정의되지 않은 정수를 만든다(x86 에서는 보통 `INT64_MIN` → 음수 → **매도**로 집계). 실시간 `update_array` 는 `side` 를 float 그대로 받으므로 nan 은 `> 0`·`< 0` 둘 다 거짓이라 **어느 쪽도 아니다**(`ntr` 만 센다). 따라서 같은 체결이 배치와 실시간에서 `sell*`·`cumval`·`log_cumval` 을 다르게 만든다. 원본도 같은 int64 캐스트라(`_lob_golden_v2.py:205`, `:350`) 배치는 원본과 같다.
   - 촉발: 수집기가 방향 미상 체결을 nan 으로 남긴 행. pandas nullable `Int64` 에 `pd.NA` 가 있으면 캐스트가 아예 `ValueError` 로 실패한다.
   - 제안: 두 진입점에서 `side` 가 유한한 정수(−1/0/+1)인지 검사해 거부한다. 숫자를 바꾸지 않고 입력 계약만 강제하는 방법이다.

3. **[Low] 체결가·수량에 nan 이 한 번이라도 있으면 그날 남은 누적 대금 열이 모두 nan 이 된다** — `features_v2.py:384-389`, `:396-397`, `:436-441`.
   - 문제: `v = pr * vol` 이 nan 이면 `buy`/`sell` 이 nan 이 되고, 누적합 `c_buy`·`c_sell`·`c_val` 은 그 뒤로 영구 nan 이다. 그러면 `log_cumval`, `cumval`(→ `cum_rank` 최하위), `buyval*`, `sellval*`, `bv30`, `sv20/60` 의 롤링 합(누적합 차)이 장 끝까지 nan 이 된다. `aggregate_seconds_v2` 도 `update_array` 도 이를 검사하지 않는다. 배치·실시간이 똑같이 망가지므로 패리티 테스트로는 드러나지 않고, 원본도 같은 동작이다.
   - 촉발: 수신 파싱 오류로 가격이나 수량이 빈 체결 한 건.
   - 제안: 두 진입점에서 체결 `price`·`volume` 이 유한하지 않으면 `ValueError` 를 던진다(커널 불변).

4. **[Low] `quotes` 시간 정렬을 검사하지 않는다** — `features_v2.py:825-843`(틱은 `:813-814` 에서 검사).
   - 문제: "같은 초는 마지막 값"(`:801-802`) 규칙은 입력 순서에 기댄다. `quotes` 가 정렬되지 않았으면, 한 초에 스냅샷이 여럿일 때 그 초의 `bid/ask`·잔량·`*_raw` 가 시간상 마지막이 아닌 임의 행이 된다. 오류는 나지 않는다. 장중 재시작에서 DB 조회 순서가 보장되지 않을 때 생기기 쉽다.
   - 제안: 틱과 같은 `np.diff(qs) < 0` 검사를 추가한다.

5. **[Low] 전일 종가 0(또는 음수)이 `dayret_rank` 1위를 만든다** — `features_v2.py:617-618`.
   - 문제: `prevclose = 0` 이면 `last/0 = +inf` 이고, `np.nan_to_num` 이 이를 `1.797e308` 로 바꿔 **최상위**가 된다. docstring 은 결측을 nan 으로 넣으라고만 한다(`:603`). DB 결측을 0 으로 채우는 흔한 관행에서 생긴다. 원본 식 그대로라 원본과는 같다.
   - 제안: 진입점에서 `prevclose <= 0` 을 nan 으로 바꾸거나 거부한다. 원본 동일성이 필요하면 경고만 낸다.

6. **[Info] 같은 초 중복 인덱스 대입이 "마지막 값이 남는다"에 기댄다** — `features_v2.py:822-824`, `:830-831`, `:836-843`.
   - `X[sec, col] = values` 에서 `sec` 에 같은 값이 여럿이면 numpy 문서("Assigning values to indexed arrays")는 고급 인덱스 대입의 반복 순서를 일반적으로 보장하지 않는다고 적는다. 1차원 정수 인덱스에서 실제로는 마지막 값이 남고, v1(`grid.py:92-94`)·`book.py:91`·원본이 모두 같은 방식이라 지금은 일관되다. 제안: 명시적으로 하려면 `np.unique(sec[::-1], return_index=True)` 로 초별 마지막 행을 골라 대입한다(결과는 같다).

7. **[Info] log1p 패리티가 numpy SIMD 루프의 길이 무관성에 기댄다** — `features_v2.py:590`, `:757`.
   - 배치는 `(n, 12)` 블록, 실시간은 `(12,)` 벡터에 `np.log1p` 를 건다. 둘 다 연속 배열이라 같은 SIMD 경로를 탄다고 보고, 테스트(`test_lob_features_v2.py:113-135`)가 개발·CI CPU 에서 비트 동일을 확인한다. 다른 CPU(예: 실매매 호스트와 학습 호스트의 SIMD 지원이 다른 경우)에서의 학습 캐시 대비 동일성은 이 테스트가 보장하지 않는다. 제안: 실매매 호스트에서 골든 테스트를 한 번 돌린 기록을 남긴다.

8. **[Info] pandas 버전 결합** — `features_v2.py:15-18`, `pyproject.toml:36`.
   - 커널은 pandas 3.0.x `roll_mean` 을 재현한다. 골든 테스트는 원본을 **설치된 pandas** 로 계산한다(`_lob_golden_v2.py:254`, `:380`). 미래 pandas 가 `roll_mean` 을 바꾸면 테스트가 깨지는데, 그때도 커널은 학습 당시 숫자와 같을 수 있다(또는 반대). `pandas>=2.0` 허용 범위 안에서 이 알고리즘(`num_consecutive_same_value` 보정, pandas 1.5 GH#42064)은 같은 것으로 안다. 제안: 골든 테스트에 pandas 버전을 기록하고, 학습 캐시의 고정 표본 몇 행을 리터럴 골든으로 추가한다.

9. **[Info] `start_sec`/`end_sec` 검증 없음** — `features_v2.py:805-808`, `:818`. `end ≤ start` 면 `n ≤ 0` 이 되어 `np.zeros(n + 1)` 이 음수 길이로 실패하거나(`n < −1`), 빈 격자를 조용히 돌려준다(`n = 0`). v1 `aggregate_seconds` 도 같다. 제안: `if end <= start: raise ValueError`.

10. **[Info] `side == 0` 체결은 `n_tr*` 에만 들어가고 대금 열(`cumval`·`log_cumval`·`buyval*`·`sellval*`)에서는 빠진다** — `features_v2.py:386-397`, `:441`. 원본 `_per_second` 정의 그대로다(`_lob_golden_v2.py:84-108`). 그래서 `cumval` 은 "총 체결대금"이 아니라 "방향이 알려진 체결대금 누적"이다. `cum_rank` 를 다른 데이터 소스(방향 미상이 많은 소스)와 섞을 때 주의가 필요하다. 버그는 아니며 docstring 에 한 줄 적어 두면 좋다.

11. **[Info] `_same_size_val` 가 매 초 임시 배열을 할당한다** — `features_v2.py:320`. 종목 수천 개 × 초당 1회의 작은 할당이다. 숫자에는 영향이 없다. 성능이 문제가 되면 `_advance` 가 가진 버퍼 크기의 작업 배열을 넘겨 재사용한다(numba 시그니처 변경).

## 8. 테스트 커버리지

`tests/backtest/lob/test_lob_features_v2.py`(합성 생성기 `_lob_golden_v2.py:432-489` 는 빈 호가창, 긴 체결 공백, 폭주 매수, `side` 0, nan/0 best 호가, 무효 스냅샷, nan·0 잔량, 2,000원 호가단위 경계, 늦게 첫 체결하는 종목, 전일 종가 없는 종목을 섞는다):

| 테스트 | 덮는 것 |
|---|---|
| `test_feature_set_is_canonical` (`:63-68`) | 열 집합·순서 |
| `test_batch_matches_original` ×3 (`:71-95`) | `aggregate_seconds_v2` + `compute_features_v2` 35열 원본 대조(f64·f32), `cross_section_ranks_v2` 2D·1D |
| `test_synthetic_covers_edge_cases` ×3 (`:98-110`) | 생성기가 엣지(체결 없는 초 > 1000, 빈 호가창, burst, same_size, sweep, micro_dev nan, 순위 동점)를 실제로 만드는지 |
| `test_stream_equals_batch_bit_for_bit` ×3 (`:113-135`) | 다종목 실시간 = 배치 |
| `test_stream_returns_fresh_array_each_update` (`:138-160`) | 새 배열 반환, dict API |
| `test_stream_memory_is_bounded` (`:163-180`) | 버퍼가 256 그대로, `nbytes` 고정 < 100 KB |
| `test_stream_buffer_grows_for_bursts_but_stays_windowed` (`:183-202`) | 초당 1,000건 폭주 시 버퍼 성장(`:728-734`)과 값 일치 |
| `test_from_history_resumes_bit_for_bit` (`:205-217`) | 장중 재시작 |
| `test_micro_dev_zero_depth_is_nan_like_original` (`:220-242`) | 원시 잔량 0 → `micro_dev` nan(배치·재시작) |
| `test_input_validation` (`:245-254`) | `inputs` 모양, `ptr` 길이, 실시간 체결 배열 길이 |
| `test_numba_and_fallback_identical_v2` (`:291-298`) | numba = 폴백(배치·스트림), 스트림 = 배치 |
| `test_batch_and_from_history_reject_malformed_csr` ×5 (`:315-330`) | `_check_csr` 다섯 가지 오류 |
| `test_well_formed_csr_is_accepted_by_both` (`:333-337`) | 정상 CSR |

테스트하지 않는 경로:
- `update_array` 의 `x` 길이 오류(`:751-752`) — `test_input_validation` 은 체결 배열 길이만 본다.
- `aggregate_seconds_v2` 의 틱 정렬 오류(`:813-814`)·열 누락(`_need`)·`quotes` 비어 있음(호가 없는 하루 — v1 은 `test_empty_quotes_matches_original` 이 있지만 v2 는 없다)·`start_sec`/`end_sec` 사용자 지정.
- `cross_section_ranks_v2` 의 모양 오류(`:612-613`), `prevclose = 0`(§7-5), 다른 CPU·numpy 의 동점 순서(§7-1).
- nan `side`·nan 체결가(§7-2·§7-3), 정렬 안 된 `quotes`(§7-4).
- `tick_table=etf_tick_table()` 로 `sweep_ticks*` 를 내는 경로.
- `_extreme` 의 덱이 300원소에 가깝게 차는 단조 증가/감소 300초 구간(합성 랜덤워크로 간접적으로만 덮인다).
