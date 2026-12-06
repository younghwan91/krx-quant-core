# `src/krx_quant_core/backtest/lob/grid.py` — 심층 리뷰

> 기준 커밋 c25c58d · 190줄 · 틱·호가 DataFrame → 장중 초 격자 원시 입력 → 특징 DataFrame + 리플레이 경로

## 1. 역할과 위치

scalp-it 80번 `scripts/orderflow_80/of_build.py::build_code` 의 이식(`grid.py:1-5`). 특징 계산은 `features` 의 `step` 커널이 하고, 여기서는
틱·호가를 초 단위 원시 입력(`features.INPUT_COLUMNS`, 10열)으로 모으는 일과 결과 조립만 한다. 배치와 실시간이 같은 `step` 커널을 부르는
구조(guide `docs/guide.md:159-161`)의 배치 입구다.

사용처:
- `lob/__init__.py:42-49` 재수출(`FEATURE_COLUMNS`, `PATH_KEYS`, `SESSION_*`, `aggregate_seconds`, `build_second_grid`).
- `lob/book.py:16` — `SESSION_END_SEC`, `SESSION_START_SEC`, `_sec_of_day`(사적 함수 공유).
- `lob/features_v2.py:39` — `SESSION_*`, `_need`, `_sec_of_day`(범위 밖).
- 테스트: `test_lob_grid_golden.py`, `test_lob_numba_parity.py`, `tests/data/test_data_layer.py`.

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `SESSION_START_SEC` | `int = 32400` (09:00:00) | — | — | 하루 00:00 기준 초 |
| `SESSION_END_SEC` | `int = 55200` (15:20:00, 미포함) | — | — | 격자 길이 22,800 |
| `FEATURE_COLUMNS` | 19개 열 이름 튜플 | — | — | 특징 DataFrame 앞 열 순서 |
| `PATH_KEYS` | `("bid","ask","lo","hi","bidval1","bidval3","ofi","strength")` | — | — | 경로 dict 키 |
| `aggregate_seconds` | `(ticks, quotes, *, start_sec, end_sec)` | `(X f64[n,10], {"lo","hi"} f64[n])` | `ValueError`(열 누락) | |
| `build_second_grid` | `(ticks, quotes, *, start_sec, end_sec, warmup_sec=300, tail_sec=600, label_horizons=(), label_cost=None, tick_table=None)` | `(DataFrame, dict[str, f32[n]])` | `ValueError`(라벨 비용·열 누락) | |
| `_sec_of_day`, `_need` | 사적(그러나 book·features_v2 가 import) | | | |

`__all__`(`grid.py:17-24`) 6개.

## 3. 함수·클래스별 상세

### 상수 — `grid.py:26-51`

- `SESSION_START_SEC = 9*3600`, `SESSION_END_SEC = 15*3600 + 20*60`(`:27-28`). 15:20 이후 동시호가는 격자에 없다.
- `FEATURE_COLUMNS`(`:31-35`): `sec, cnt` + `STEP_COLUMNS` 중 17개(`acc … spread_ticks, bid, ask`). 라벨 `net{h}`·`mfe{h}` 는 뒤에 붙는다.
- `PATH_KEYS`(`:38`): 모두 격자 길이 float32.
- `_TICK_COLS`(`:40`): `ts, price, volume, side, strength, best_bid, best_ask`. `_QUOTE_COLS`(`:41-51`): `ts, bid1, ask1, bidqty1..3, askqty1..3`.

### `_sec_of_day(ts, start)` — `grid.py:54-55`

`hour*3600 + minute*60 + second − start`(numpy). 초 미만 절삭. 타임존은 `ts` 가 가진 벽시계 그대로(aware 면 그 tz 의 시각) — KST 로 정규화하지 않는다.
- 엣지: `ts` 에 NaT 가 있으면 pandas 의 `dt.hour` 등이 float64(nan 포함)로 나와 반환이 float 배열이 된다(주석의 `NDArray[int64]` 와 다름) —
  이후 `np.bincount`·정수 인덱싱에서 `TypeError`/`IndexError`(소견 1). 날짜는 보지 않는다 — 여러 날이 섞이면 같은 초로 합쳐진다.
  `ts` 가 datetime dtype 이 아니면 `.dt` 접근에서 `AttributeError`.

### `_need(df, cols, what)` — `grid.py:58-61`

누락 열이 있으면 `ValueError(f"{what} missing columns: [...]")`.

### `aggregate_seconds(ticks, quotes, *, start_sec, end_sec)` — `grid.py:64-122`

- 전제: `ticks` 는 `(ts, seq)` 순, `quotes` 는 `ts` 순 정렬 — 같은 초 안 "마지막 값"이 이 순서로 정해진다(`:73-74`, 검사 없음).
- 알고리즘:
  1. 틱 열 검사(`:80`), `n = end − start`, 격자 밖 틱 제거(`:81-85`).
  2. `val = price × volume`(원, `:86`), `side` 원본 dtype(`:87`).
  3. `X = nan (n, 10)`(`:88`). 매수 주도 대금 `X[:,0] = bincount(sec, w=val·[side>0])`, 매도 주도 `X[:,1]`(side<0), 체결 건수 `X[:,2] = bincount(sec)`
     (`:89-91`). 체결 없는 초는 0(nan 아님). `side` 가 0·nan 인 틱은 매수·매도 어디에도 안 들어가지만 건수에는 들어간다.
  4. 틱의 `strength`·`best_bid`·`best_ask` 를 `X[sec, 5/3/4]` 에 대입(`:92-94`) — 같은 초에 여러 틱이면 numpy 반복 인덱스 대입으로 **마지막
     틱 값**이 남는다(nan 이어도 덮는다 — guide `docs/guide.md:181` "nan 이어도 그대로").
  5. `quotes` 가 비어 있지 않으면(`:96`) 열 검사(`:97` — 빈 quotes 는 열 검사도 생략), 격자 밖 제거, 유효 스냅샷 `bid1>0 & ask1>0` 만(`:102-105`):
     - `X[so,3/4] = bid1/ask1` — 틱의 best 값을 덮는다(`:106-107`).
     - `X[so,6/7] = bidqty1/askqty1`(`:108-109`).
     - 3호가 대금 `X[so,8] = (bidqty1+2+3) × bid1`, `X[so,9]` 매도 쪽(`:110-113`). 합은 pandas `sum(axis=1)` 라 nan 잔량은 건너뛰고, 셋 다 nan 이면 0.
     - 같은 초 여러 유효 스냅샷은 마지막이 남는다. 무효 스냅샷은 버려 그 초는 틱 값(또는 nan)이 된다.
  6. 경로용 초당 체결가 `lo/hi` = `groupby(sec).min/max`(`:115-121`), 체결 없는 초 nan.
- 출력: `X` float64 (n, 10) — 열 순서 `buy, sell, cnt, bid, ask, strength, bidqty1, askqty1, bid_depth3, ask_depth3`(`features.py:48-51`).
- 엣지: 가격·수량이 nan 인 틱은 `val` nan → 그 초 `buy`/`sell` 이 nan(bincount 가중치 nan 전파). `price` nan 은 `lo/hi` 에서 무시.
  틱이 0개여도 동작(빈 bincount + `minlength`).
- 복잡도 O(틱 + 호가 + n).

### `build_second_grid(...)` — `grid.py:125-190`

1. `label_horizons` 가 있는데 `label_cost` 가 없으면 `ValueError`(`:156-157`) — 비용 상수 내장 금지.
2. `X, extra = aggregate_seconds(...)`(`:158`), `F = compute_features(X, tick_table=...)`(`:160`) — `STEP_COLUMNS` 22열.
3. 특징 dict: `sec = arange(n)`(int64), `cnt = X[:,2].astype(int64)`, 나머지 17열은 `F` 에서(`:163-168`).
4. 라벨: `forward_labels(F.bid, F.ask, horizons, cost)` 로 `net{h}`·`mfe{h}` 추가(`:169-171`) — **미래를 본다**.
5. 경로 8개를 float32 로(`:173-182`) — 격자 전체 길이. `bid/ask` 는 `step` 이 전방채움한 1호가, `lo/hi` 는 초당 체결가, `bidval1/bidval3`·`ofi`·
   `strength` 는 `F` 의 해당 열.
6. 행 필터 `keep = cnt>0 & warmup_sec ≤ sec ≤ n − tail_sec & book_ok>0`(`:185`). `book_ok` 는 `features.step` 의 `bb, ba` 유효·`ba > bb`·
   `acc` 정의(`features.py:197`). 기본으로 09:05:00~15:10:00(양 끝 포함).
7. float64 열을 float32 로(`:187-189`). `sec`·`cnt` 는 int64 유지.
- 반환 DataFrame 의 인덱스는 격자 초(0..n−1 중 남은 것) — 원본과 같은 인덱스(테스트가 `assert_index_equal`).
- 엣지: `warmup_sec`/`tail_sec` 음수·과대는 검사 없음(빈 결과). `label_horizons` 의 0·음수도 검사 없음(features 쪽 동작).
- 복잡도 O(n · 특징) + 라벨 O(n · 지평 수)(덱 커널).

## 4. 데이터 흐름 명세

```
ticks DataFrame: ts(datetime, 1초 절삭), price, volume, side(+1/−1/0/nan), strength, best_bid, best_ask   [(ts,seq) 정렬]
quotes DataFrame: ts, bid1, ask1, bidqty1..3, askqty1..3                                             [ts 정렬, 비어도 됨]
   │ _sec_of_day (벽시계 초 − 32400) ; [0, 22800) 밖 제거
   ▼
aggregate_seconds → X f64[22800, 10] (buy원, sell원, cnt, bid, ask, strength, bq1, aq1, bid_depth3원, ask_depth3원)
                    extra: lo/hi f64[22800]
   ▼ features.compute_features(X, tick_table)  (= step 커널 루프; 실시간 SecondFeatureStream 과 같은 커널)
F f64[22800, 22] (STEP_COLUMNS)
   ├─> features DataFrame: [sec int64, cnt int64, 17 특징 f32, (net{h}, mfe{h} f32)] — keep 행만
   └─> path dict: 8 × f32[22800] — 격자 전체
하류: ceiling.ceiling_table(path bid/ask), sim.simulate_exits(path bid/ask/strength/hi), 소비 레포 학습 데이터
```

## 5. 상태·동시성·I/O

상태·I/O 없음. 커널 캐시는 `features` 쪽. pandas/numpy 연산만.

## 6. 불변 조건과 계약

- **원본 `build_code` 와 같은 숫자**: 열 순서·dtype·인덱스·값. 단 `ofi10` 은 pandas `rolling.mean`(보정합) 대 누적합 차이로 상대 1e-6
  허용(`test_lob_grid_golden.py:35-36,60-63`). 빈 quotes 경로는 특징 전체를 `rtol=1e-6` 로 대조(`:70-78`) — 이 두 곳은 비트 동일이 아니다.
- **배치 == 실시간**: `compute_features(X)` 와 `SecondFeatureStream.update_array(X[t])` 가 비트 동일(`test_stream_equals_batch_bit_for_bit`).
  그러려면 실시간 쪽이 `aggregate_seconds` 와 같은 규칙으로 `X[t]` 를 만들어야 한다(guide `docs/guide.md:174-192` 의 V2 규칙).
- 같은 초 "마지막 값" 규칙은 입력 정렬과 numpy 반복 인덱스 대입 동작에 기댄다.

## 7. 리뷰 소견

1. [Low] NaT 하나로 하루 전체가 불친절한 예외 — `grid.py:54-55,82-91`. `ticks.ts` 에 NaT 가 있으면 `_sec_of_day` 가 float 배열을 내고,
   마스크로 NaT 행을 지운 뒤에도 dtype 이 float 라 `np.bincount(sec_t, …)` 가 `TypeError`, `X[sec_t, 5]` 가 `IndexError` 를 낸다. 같은 함수를
   쓰는 `book.build_book_grid`·`build_level_trades` 도 동일. 제안: `_sec_of_day` 에서 NaT 를 검출해 `ValueError("ts has NaT")`(replay 의
   `_frame_events` 처럼, `replay.py:76-80`) 또는 마스크 후 `astype(np.int64)`. 유효 입력 출력 불변.
2. [Low] 타임존 비정규화 — `grid.py:55`. tz-aware UTC 시각을 넣으면 시각이 9시간 어긋나 장중 틱이 대부분 격자 밖으로 조용히 버려진다(예외 없음,
   빈/희소 특징). replay 는 naive→KST 를 명시하지만 여기는 규칙이 없다. 제안: aware 면 `tz_convert(KST)` 후 계산(naive 입력 출력 불변).
3. [Info] 정렬 전제 미검증 — `grid.py:73-74`. 정렬되지 않은 입력은 "마지막 값"이 바뀌어 다른 숫자를 낸다. 검사 비용이 작다면
   `ts.is_monotonic_increasing` 경고를 제안.
4. [Info] side 0/nan 처리 차이 — `grid.py:89-90` vs `book.py:137-138`. 여기서는 매수·매도 어디에도 안 넣고, `build_level_trades` 는 양쪽 모두에
   넣는다. 용도(특징 대 대기열 소진)가 달라 의도일 수 있으나 두 모듈 docstring 어디에도 차이가 적혀 있지 않다.

## 8. 테스트 커버리지

- `tests/backtest/lob/test_lob_grid_golden.py`
  - `:49-67` 원본 `build_code` 대조(시드 3개, 라벨 포함, 경로 8개 비트 동일).
  - `:70-78` 빈 quotes.
  - `:81-95` 배치 == 실시간(배열·dict API).
  - `:98-101` 라벨 비용 필수, `:104-107` 열 누락.
- `tests/backtest/lob/test_lob_numba_parity.py:29-31` — `aggregate_seconds → compute_features → forward_labels` numba/폴백 비트 대조.
- `tests/data/test_data_layer.py:137-138` — 데이터 층 프레임과 참조 프레임으로 만든 격자가 같은지(`warmup_sec=0, tail_sec=0`).
- 미검증: NaT, tz-aware 입력, 비정렬 입력, 무효 스냅샷만 있는 초.
