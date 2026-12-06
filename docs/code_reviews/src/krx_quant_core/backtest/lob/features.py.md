# `src/krx_quant_core/backtest/lob/features.py` — 심층 리뷰

> 기준 커밋 c25c58d · 319줄 · scalp-it 80번 초 단위 호가·체결 흐름 특징(v1, 22열)을 한 초 전진 커널 `step` 으로 내고, 배치(`compute_features`)와 실시간(`SecondFeatureStream`)이 그 커널을 같이 쓰게 하는 모듈 + 연구용 미래 라벨(`forward_labels`)

## 1. 역할과 위치

- 층: `backtest.lob` 의 **특징 커널 층**. `grid.py`(틱·호가 DataFrame → 초 격자 원시 입력 `aggregate_seconds`, 특징·경로 조립 `build_second_grid`)가 이 모듈의 커널을 불러 숫자를 만든다(`grid.py:3-5`, `:14`, `:160`, `:171`).
- 존재 이유: scalp-it 80번 `of_build.build_code` 의 특징을 (1) 원본과 같은 숫자로, (2) 실시간에서 초가 닫힐 때마다 O(1) 로 갱신해, (3) 배치와 실시간이 비트 단위로 같게 내려고 만들었다(`features.py:1-11`). 상태를 float 배열 두 개(`state` 16칸, `hist` 7×601 링버퍼)로만 들어 numba 에 그대로 넘긴다(`:6`).
- 누가 import 하나(`grep`, src/tests/scripts):
  - `src/krx_quant_core/backtest/lob/grid.py:14` — `INPUT_COLUMNS`, `STEP_COLUMNS`, `compute_features`, `forward_labels`.
  - `src/krx_quant_core/backtest/lob/__init__.py:179-185` — `INPUT_COLUMNS`, `STEP_COLUMNS`, `SecondFeatureStream`, `compute_features`, `forward_labels` 재수출. `step`·`new_state` 는 `__all__`(`:29-37`)에 있지만 패키지에서 재수출하지 않는다(v2 는 `step_v2`·`new_state_v2` 를 재수출, `__init__.py:195-196`).
  - 테스트: `tests/backtest/lob/test_lob_grid_golden.py`(원본 대조·스트림=배치), `tests/backtest/lob/test_lob_numba_parity.py`(numba=폴백).
  - `src/krx_quant_core/backtest/ticktime.py:113` 의 `forward_labels_all` 은 이름만 비슷한 별개 함수다(이 모듈을 import 하지 않음). `scripts/` 에서는 쓰지 않는다.

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `INPUT_COLUMNS` | `tuple[str, ...]` 10개 (`:48-51`) | — | — | `buy, sell, cnt, bid, ask, strength, bidqty1, askqty1, bid_depth3, ask_depth3` |
| `STEP_COLUMNS` | `tuple[str, ...]` 22개 (`:54-58`) | — | — | 커널 출력 열 순서(§3.4 카탈로그) |
| `RING` | `601` (`:72`) | — | — | `__all__` 밖이지만 모듈 공개 이름 |
| `new_state()` | `() -> (state, hist)` (`:77-83`) | `state` f64 `(16,)`, `hist` f64 `(7, 601)` | — | 장 시작 전 빈 상태 |
| `step(x, state, hist, out, bounds, ticks, top)` | njit (`:105-211`) | `None`(제자리 갱신) | 없음(numba 는 경계 검사 안 함) | 한 초 전진 |
| `compute_features(inputs, *, tick_table=None)` | (`:230-239`) | f64 `(n, 22)` | `ValueError` — `inputs` 가 2차원 `(n, 10)` 이 아님(`:235-236`) | 격자 전체 배치 |
| `SecondFeatureStream(*, tick_table=None)` | 클래스 (`:242-291`) | — | — | 실시간 누적 갱신 |
| `.seconds` | property (`:256-259`) | `int` | — | 넣은 초 수 = 다음 격자 인덱스 |
| `.update(*, buy=0, sell=0, cnt=0, bid..ask_depth3=nan)` | (`:261-278`) | `dict[str, float]` | — | 새 dict(복사) |
| `.update_array(x)` | (`:280-291`) | f64 `(22,)` — **내부 버퍼** | 없음(모양 검사 없음, §7-1) | 다음 호출에 덮인다(`:281`) |
| `forward_labels(bid, ask, horizons, *, cost)` | (`:294-319`) | `dict[str, f64 (n,)]` — `net{h}`, `mfe{h}` | `ValueError` 는 `forward_extreme` 의 `lo < 0` 뿐(여기선 `lo=2` 고정) | **미래를 본다**, 연구 전용 |

## 3. 함수·클래스별 상세

### 3.1 상수·인덱스 (`:39-74`)

- 입력 인덱스 `_BUY.._AD3 = range(10)`(`:61`).
- state 인덱스(`:63-67`): `0..6` 전방채움(bb, ba, stg, bq1, aq1, bd3, ad3), `7..10` 직전 초 bb·ba·bq1·aq1(OFI 용), `11..14` 누적합(`c_buy`, `c_tot`, `c_e`, `c_dep`), `15` 경과 초 `t`. `_N_STATE = 16`.
- hist 행(`:69`): `0..3` 누적합 4개(롤링 합을 누적합 차로 내려고), `4` v600, `5` mid, `6` strength(지연 조회용). 열은 링버퍼 `t % 601`.
- `RING = 601`(`:72`): 가장 긴 창 `v600` 이 `c[t-600]` 을 읽어서(`_roll_sum` 의 `j = t − 600`) 601칸이다. 같은 초에 쓰는 슬롯 `t % 601` 과 읽는 슬롯 `(t−600) % 601 = (t+1) % 601` 이 겹치지 않는다.
- `_DEPTH_WIN = 60`(`:74`): `ofi10` 분모의 호가 두께 평균 창.

### 3.2 `new_state()` (`:77-83`)

- `state` 를 0 으로 만들고 전방채움 7칸(`:80`)과 직전 초 4칸(`:81`)을 nan 으로 둔다. 누적합·`t` 는 0.
- `hist` 는 전부 nan(`:82`).
- 매 호출 새 배열. 부수효과 없음.

### 3.3 `_lag(hist, row, t, k)` (`:86-92`), `_roll_sum(hist, row, total, t, w)` (`:95-102`)

- `_lag`: `t−k < 0` 이면 nan, 아니면 `hist[row, (t−k) % RING]`. `k ≤ 600` 이어야 링버퍼가 덮지 않았다는 보장이 있다(실제 호출 `k ∈ {10, 30, 60, 300}`).
- `_roll_sum`: 원본 `roll_sum` = `c[t+1] − c[t+1−w]`. **창이 다 차기 전(`t < w−1`)에는 nan**(`:98-99`). `t = w−1` 이면 `j = −1` → `prev = 0`(`:101`) → 부분합이 아니라 정확히 `w` 초 합이다. `total` 은 이번 초까지의 누적합(아직 hist 에 쓰기 전 값)이다.
- 둘 다 O(1).

### 3.4 `step(x, state, hist, out, bounds, ticks, top)` (`:105-211`, njit)

입력: `x` f64 `(10,)`(`INPUT_COLUMNS`), `state` `(16,)`, `hist` `(7, 601)`, `out` `(22,)` 쓰기 대상, `bounds/ticks/top` 호가단위 표(`ticks.py:90-120`). 반환 없음, `state`·`hist`·`out` 을 제자리 갱신한다.

알고리즘:

1. `t = int(state[15])`(`:116`).
2. **전방채움**(`:118-121`): `x[3..9]` 중 nan 이 아닌 값을 `state[0..6]` 에 덮는다. 원시값 기준이라 `bid = 0` 같은 무효 가격도 **먼저 저장**된다.
3. **0 이하 가격 → nan**(`:122-127`): 저장된 bb·ba 가 0 이하면 지역 변수만 nan. 그래서 원시 0 이 들어오면 이전 유효 가격을 지우고, 다음 유효 가격이 올 때까지 nan 이 이어진다(원본 순서 — `ffill` 뒤 마스킹).
4. `mid = (bb + ba) / 2`(`:133`). 한쪽이라도 nan 이면 nan, 양쪽 > 0 이면 > 0(0 이 될 수 없다).
5. **OFI(Cont, 1호가)**(`:137-151`): `t == 0` 이면 0. 아니면 잔량 4개(bq1, pbq, aq1, paq) 중 하나라도 nan 이면 0(원본이 bool×잔량 네 항을 `nan_to_num` 하므로, `:135-136`). 그 밖엔 `e = bq1·[bb≥pb] − pbq·[bb≤pb] − aq1·[ba≤pa] + paq·[ba≥pa]`. 가격 nan 은 비교가 거짓이라 그 항만 0.
6. 직전 초 값 갱신(`:152-155`) — bb·ba 는 nan 처리된 값으로 저장.
7. `depth = (bq1 + aq1)/2`, nan 이면 0(`:156-158`).
8. **누적합**(`:160-165`): `c_buy += buy`, `c_tot += buy + sell`, `c_e += e`, `c_dep += depth`. `buy`·`sell` 은 nan 검사가 없다(§7-3).
9. 창 합(`:167-169`): `v30`, `v600`, `v10`(`_roll_sum`, 창이 차기 전 nan).
10. `base = lag(v600, 30) / 20`(`:170`): 직전 30초를 뺀 600초 창을 30초 창 20개로 나눈 평균.
11. `dmean`(`:171-173`): 최근 `min(t+1, 60)` 초 `depth` 평균 = `(c_dep − c_dep[t−60]) / min(t+1, 60)`. 원본 `rolling(60, min_periods=1).mean` 은 Kahan 합이라 마지막 한두 ulp 가 다를 수 있다(`:12-13`, v2 는 이것까지 맞췄다).
12. 출력 22열(`:175-197`, 아래 카탈로그).
13. hist 쓰기(`:199-206`) — 지연 조회가 모두 끝난 뒤 `t % 601` 슬롯에 쓴다. state 누적합·`t+1` 저장(`:207-211`).

**특징 카탈로그**(`STEP_COLUMNS`, `t` = 0부터 센 격자 초):

| # | 열 | 식(코드) | 창 | 단위 | nan 정책 |
|---|---|---|---|---|---|
| 0 | `acc` | `v30 / (lag(v600,30)/20 + 1e6)` (`:175`) | 30초 대 [t−629, t−30] 600초 | 무차원 | `t < 629` nan(`v600` 이 `t ≥ 599` 부터, 그 30초 지연) |
| 1 | `v30` | `Σ(buy+sell)` 30초 (`:176`) | 30 | 원(체결대금) | `t < 29` nan |
| 2 | `v600` | 600초 합 (`:177`) | 600 | 원 | `t < 599` nan |
| 3 | `buyshare30` | `Σbuy_30 / (v30 + 1)` (`:178`) | 30 | 비율 | `t < 29` nan |
| 4 | `buyshare10` | `Σbuy_10 / (v10 + 1)` (`:179`) | 10 | 비율 | `t < 9` nan |
| 5 | `ret30` | `mid / mid[t−30] − 1` (`:180`) | 30 | **비율**(bp 아님) | `t < 30` 또는 어느 mid 든 nan → nan |
| 6 | `ret300` | `mid / mid[t−300] − 1` (`:181`) | 300 | 비율 | `t < 300` nan |
| 7 | `ofi10` | `Σe_10 / (dmean + 1)` (`:182`) | 10 / 분모 60 | 주/주 | `t < 9` nan |
| 8 | `imb3` | `div(bd3 − ad3, bd3 + ad3)` (`:183`) | 순간 | [−1, 1] | 첫 유효 스냅샷 전 nan, `0/0` nan |
| 9 | `spread_bp` | `(ba − bb) / mid · 1e4` (`:184`) | 순간 | bp | 한쪽 nan → nan, 교차면 음수 |
| 10 | `strength` | 전방채움 체결강도 (`:185`) | 순간 | % | 첫 틱 전 nan |
| 11-13 | `dstr10/30/60` | `stg − stg[t−k]` (`:186-188`) | 10/30/60 | %p | `t < k` 또는 어느 쪽 nan → nan |
| 14 | `spread_ticks` | `(ba − bb) / tick_of(ba or 1.0)` (`:189`) | 순간 | 틱 | 한쪽 nan → nan |
| 15 | `bid` | 전방채움, ≤0 → nan (`:190`) | — | 원 | 첫 갱신 전 nan |
| 16 | `ask` | 같음 (`:191`) | — | 원 | 같음 |
| 17 | `bidval1` | `bq1 · bb`, nan → 0 (`:192-193`) | 순간 | 원 | **0 으로 메움** |
| 18 | `bidval3` | `bd3`, nan → 0 (`:194`) | 순간 | 원(대금 근사) | 0 으로 메움 |
| 19 | `ofi` | 누적 `c_e` (`:195`) | 장 시작부터 | 주 | 절대 nan 아님(첫 초 0) |
| 20 | `mid` | `(bb + ba)/2` (`:196`) | 순간 | 원 | 한쪽 nan → nan |
| 21 | `book_ok` | `bb, ba 유한 ∧ ba > bb ∧ acc 유한` (`:197`) | — | 0/1 | — |

엣지:
- **교차 호가**(`ba ≤ bb`): `spread_bp`·`spread_ticks` 가 0 이하, `book_ok = 0`.
- **체결 없는 초**: 입력 `buy = sell = 0` 이면 모든 창 합이 정상 갱신된다.
- **호가 갭(스냅샷 없음)**: 전방채움이라 마지막 값 유지. OFI 는 같은 값끼리 비교 → `e = bq1 − pbq − aq1 + paq = 0`.
- 파이썬 폴백 0 나눗셈: 날 수 있는 `/` 의 분모는 `base + 1e6`, `v30 + 1`, `v10 + 1`, `dmean + 1`, `mid`, `min(t+1,60)`, `tick_of(...)` 다. 입력이 음수가 아니면 모두 0 이 아니거나 nan 이다. `imb3` 만 `div`(`_jit.py:42-49`)로 0/0 을 nan 으로 처리한다.
- 복잡도 O(1). 부수효과: `state`·`hist`·`out` 변경.

### 3.5 `_run(X, state, hist, bounds, ticks, top)` (`:214-227`, njit)

- `out = np.empty((n, 22))` 를 할당하고 `i = 0..n−1` 마다 `step(X[i], ..., out[i], ...)`. 행 뷰에 쓰므로 복사가 없다. O(n).

### 3.6 `compute_features(inputs, *, tick_table=None)` (`:230-239`)

1. `X = ascontiguousarray(inputs, float64)`(`:234`).
2. 2차원·열 10개 검사(`:235-236`).
3. `tt = tick_table or stock_tick_table()`(`:237`). `TickTable` 은 `__bool__`/`__len__` 이 없는 dataclass 라 언제나 참이다.
4. `new_state()` 로 새 상태(`:238`), `_run`(`:239`).
- `n = 0` 이면 `(0, 22)` 빈 배열.

### 3.7 `SecondFeatureStream` (`:242-291`)

- `__init__`(`:249-254`): 호가단위 표를 펼쳐 들고, `new_state()`, 입력 버퍼 `_x`(10), 출력 버퍼 `_out`(22)을 둔다. 인스턴스 메모리 ≈ 16·8 + 7·601·8 + 32·8 ≈ 34 KB.
- `seconds`(`:256-259`): `int(state[15])`.
- `update(**kw)`(`:261-278`): 키워드 10개를 `_x` 에 채우고(`:277`) `update_array` 를 부른 뒤 `dict(zip(STEP_COLUMNS, out.tolist(), strict=True))` — `tolist()` 라 반환 dict 는 버퍼와 독립이다. 기본값은 `buy/sell/cnt = 0`, 나머지 nan(`INPUT_COLUMNS` 주석 `:39` 과 일치).
- `update_array(x)`(`:280-291`): `ascontiguousarray(x, float64)` 를 그대로 `step` 에 넘기고 `self._out` 을 **그대로** 반환한다. 모양 검사가 없다(§7-1). 반환 배열은 다음 호출에 덮인다(§7-2).
- 계약(docstring `:245-246`): 체결·호가가 없는 초도 빠짐없이 넣어야 한다. 창 길이가 "초 개수"라 한 초라도 건너뛰면 배치와 달라진다. 장중 재시작 복구(`from_history`)는 v1 에 없다 — 그날 격자를 처음부터 `update_array` 로 다시 넣어야 한다.

### 3.8 `forward_labels(bid, ask, horizons, *, cost)` (`:294-319`)

- 목적: 원본 80번 라벨. 진입은 **1초 지연 매도1호가** `ask_e[t] = ask[t+1]`(`:309-310`), 청산은 `h` 초 뒤 매수1호가 `bid[t+1+h]`(`:313-315`).
- `net{h} = bid[t+1+h] / ask[t+1] − 1 − cost`(`:316`). `t ≥ n−1−h` 는 nan.
- `mfe{h} = nanmax(bid[t+2 .. t+1+h]) / ask[t+1] − 1 − cost`(`:318`). `_window.forward_extreme(bb, 2, h, largest=True)`(`_window.py:57-64`)는 단조 덱 O(n) 으로 원본 O(n·h) 와 비트 동일하다.
- 입력: 보통 `compute_features` 출력의 `bid`(15)·`ask`(16) 열(0 이하는 이미 nan). `cost` 는 `costs.round_trip_cost` 의 왕복 비용률.
- 엣지: `n = 0`·`1` 에서도 슬라이스가 비어 안전하다. `h = 0` 이면 `net0 = bid[t+1]/ask[t+1] − 1 − cost`, `mfe0` 는 전부 nan(`forward_extreme` 의 `h <= 0`). **`h < 0` 은 검증하지 않는다**: `h = −1` 이면 `exit_b[:n] = bb[0:]`, 곧 `net-1 = bid[t]/ask[t+1] − 1 − cost` 라는 의미 없는 열이 오류 없이 나온다(§7-6).
- 복잡도 O(n·|horizons|). numpy 벡터 연산이라 numba 와 무관하다.

## 4. 데이터 흐름 명세

```
ticks(ts, price, volume, side, strength, best_bid, best_ask)  quotes(ts, bid1, ask1, bidqty1..3, askqty1..3)
        │                                                        │
        └──────────────► grid.aggregate_seconds (grid.py:64-122) ◄┘
                          - 세션 09:00:00~15:20:00 → n = 22,800 초
                          - buy/sell = bincount(가격×수량, side>0 / side<0), cnt = 틱 수
                          - bid/ask/strength = 그 초 마지막 틱 → 유효 스냅샷(bid1>0∧ask1>0)이 있으면 1호가로 덮음
                          - bidqty1/askqty1/bid_depth3/ask_depth3 = 유효 스냅샷에서만
                          - extra: lo/hi = 초별 체결가 min/max
                                  │ X (n, 10)
                                  ▼
             features.compute_features ──► _run ──► step × n   (실시간: SecondFeatureStream.update_array(X[t]) 초마다 1회)
                                  │ F (n, 22) float64
                                  ▼
             grid.build_second_grid (grid.py:125-190)
               - features DataFrame: sec, cnt, FEATURE_COLUMNS[2:] (+ forward_labels → net{h}, mfe{h})
                 keep = cnt>0 ∧ 300 ≤ sec ≤ n−600 ∧ book_ok  → float32
                 (book_ok 가 acc 유한을 요구해 실제 첫 행은 sec 629 = 09:10:29)
               - path: bid, ask, lo, hi, bidval1, bidval3, ofi, strength → float32 (격자 전체)
                                  │
                                  ▼
             sim.simulate_exits(feat.sec, path["bid"], path["ask"], path["strength"], ...)
             ceiling.*, control.random_entry_control, 소비 레포(scalp-it 80~82번 계열 연구)
```

**v1 대 v2 차이**(이 모듈 대 `features_v2.py`):

| 항목 | v1 (`features.py`) | v2 (`features_v2.py`) |
|---|---|---|
| 원본 | scalp-it 80번 `of_build.build_code` | 83번 `build_code` + 84번 `_extra`·`build_day` |
| 체결 입력 | 초별 집계(`buy`, `sell`, `cnt`)를 `x` 에 | 개별 체결 CSR(가격·수량·방향) — 커널이 직접 집계 |
| 출력 | 22열(+`book_ok`) | 35열 + 보조 `cumval`·`last` |
| 롤링 합 앞머리 | 창이 차기 전 **nan** | **부분합**(nan 아님) |
| 수익률 단위 | `ret30/300` 비율 | `ret300`·`dist_*`·`micro_dev` bp(×1e4) |
| 호가 두께 평균 | 누적합 차(ulp 차이 허용) | pandas `roll_mean` Kahan 상태 그대로(비트 동일) |
| 두께 원천 | 유효 스냅샷 잔량(전방채움) | 유효성 무관 원시 잔량(`*_raw`) |
| OFI nan 처리 | 잔량 nan 이면 명시적 0 | bool×잔량 합에 `nan_to_num` (결과는 같다) |
| 호가단위 nan 대체 | `ba` nan → 1.0 | `ba` nan → 1000.0, `max(·,1)` |
| log 변환 | 없음 | 커널 밖 `np.log1p` 12열 |
| 링버퍼 | 601(600초 창) | 301(300초 지연·덱) |
| 실시간 반환 | 내부 버퍼(덮임) | 매번 새 배열 |
| 실시간 입력 검증 | 없음 | 길이 검사(`features_v2.py:751-754`) |
| 장중 재시작 | 없음 | `from_history` |

## 5. 상태·동시성·I/O

- 모듈 전역 가변 상태 없음. `stock_tick_table()` 은 import 시점에 kiwoom-client 정본과 대조한 읽기 전용 싱글턴이다(`ticks.py:123-147`).
- `SecondFeatureStream` 인스턴스는 `_state`·`_hist`·`_x`·`_out` 을 제자리에서 바꾸므로 **스레드 안전하지 않다**. 인스턴스 하나를 두 스레드에서 부르면 안 된다. 종목별 인스턴스를 스레드마다 나누는 것은 괜찮다(`step` 은 `nogil=True`).
- `update()` 는 공유 `_x` 버퍼에 쓴 뒤 `update_array` 를 부른다 — 같은 인스턴스에 재진입하면 깨진다.
- I/O 없음.
- numba 캐시: `step` 은 다른 파일의 `tick_of`(`ticks.py:110`)·`div`(`_jit.py:42`)를 부른다. CLAUDE.md 경고대로 그 피호출 커널만 바뀌면 `step` 의 디스크 캐시가 무효화되지 않을 수 있다.

## 6. 불변 조건과 계약

- **원본 대비 수치 동일성**: `test_lob_grid_golden.py:49-67` 이 `build_second_grid` 를 원본 `build_code` 와 대조한다. `ofi10` 만 pandas Kahan 평균 때문에 마지막 ulp 가 다를 수 있다고 docstring 이 허용한다(`:12-13`). 원본 `np.roll` wrap-around 행은 nan 으로 바뀌지만 `keep` 으로 버려지는 행이라 결과는 같다(`:14-15`).
- **배치 == 실시간**: 같은 `step` 을 같은 순서로 부르므로 비트 동일하다. `test_lob_grid_golden.py:81-95` 가 전 격자 `assert_array_equal` 과 dict API 700초를 검사한다.
- **numba == 폴백**: `test_lob_numba_parity.py:28-35`(`compute_features`·`forward_labels`). 폴백은 커널을 파이썬으로 그대로 돌리므로 `/` 의 분모가 0 이면 `ZeroDivisionError` 가 난다. 현재 분모는 모두 0 이 될 수 없다(§3.4 엣지).
- **호출 계약**: (a) 장중 모든 초를 빠짐없이 순서대로 넣는다. (b) `buy`/`sell`/`cnt` 는 체결이 없으면 0 이다(nan 아님). (c) 가격 입력은 원시값 그대로 넣는다 — 0 가격을 nan 으로 바꿔 넣으면 전방채움 결과가 배치와 달라진다(배치는 원시 0 을 저장한 뒤 nan 으로 만든다). (d) `tick_table` 은 배치·실시간이 같아야 한다.
- **상태 크기 불변**: `state`·`hist` 길이는 하루 내내 고정이다.

## 7. 리뷰 소견

1. **[Medium] `SecondFeatureStream.update_array` 가 입력 길이를 검사하지 않는다 — numba 경로에서 범위 밖 읽기** — `features.py:280-291`.
   - 문제: `x` 를 `ascontiguousarray` 만 하고 바로 `step` 에 넘긴다. `step` 은 `x[3..9]` 를 읽는데(`:118-119`, `:160-161`) numba 는 경계 검사를 하지 않으므로, 길이가 10보다 짧으면 버퍼 뒤 메모리를 읽어 **조용히 틀린 특징**을 낸다(폴백은 `IndexError`). 길이가 더 길면 앞 10개만 쓰고 넘어간다.
   - 촉발: v2 입력 행(`INPUT_COLUMNS_V2`, 9열)을 v1 스트림에 잘못 넣는 경우 — 두 모듈의 열 이름(`bid`, `ask`, …)이 겹쳐서 헷갈리기 쉽다.
   - v2 는 같은 자리에서 `xa.shape != (9,)` 를 막는다(`features_v2.py:751-752`). `features_v2.py:547-549` 주석도 "numba 경로는 경계 검사를 하지 않아 … 조용히 틀어진다"고 경고한다.
   - 제안(미적용): `if xa.shape != (len(INPUT_COLUMNS),): raise ValueError`. 출력 수치에는 영향이 없다.

2. **[Low] `update_array` 가 내부 버퍼를 돌려준다** — `features.py:281`, `:291`.
   - 문제: 반환값을 리스트에 모으면 모든 원소가 마지막 초 값이 된다. docstring 에 적혀 있긴 하지만, v2 docstring(`features_v2.py:663-664`)이 "v1 실데이터 대조에서 겪었다"며 v2 는 새 배열을 돌려주게 바꿨다 — 실제 사고 이력이 있는 함정이다.
   - 제안: 기본 동작은 유지하고(호환) `update_array(x, copy=True)` 옵션을 두거나, 새 메서드를 추가한다. 숫자는 같다.

3. **[Low] 실시간 `buy`/`sell` 에 nan 이 한 번 들어가면 그날 남은 창 합 전체가 nan 이 된다** — `features.py:160-165`.
   - 문제: `c_buy`·`c_tot` 는 누적합이라 nan 이 한 번 더해지면 영구 nan 이다. 그러면 `v30`·`v600`·`buyshare*`·`acc` 가 그날 끝까지 nan 이 되고, `book_ok = 0` 이라 신호가 꺼진다. 배치(`grid.py:89-90` `bincount`)는 nan 을 만들지 않으므로 이 경로는 실시간에서만 생긴다. `INPUT_COLUMNS` 주석(`:39`)은 "갱신이 없으면 nan(buy·sell·cnt 는 0)"이라 하는데, 앞 절반("nan")만 읽고 체결 없는 초에 nan 을 넣는 실수가 쉽다.
   - 촉발: 소비자가 "이 초엔 갱신 없음"을 모든 열 nan 으로 표현하는 경우.
   - 제안: `update_array` 에서 `x[0:3]` 의 nan 을 거부한다(`ValueError`). 커널은 그대로 두어 동일성을 유지한다.

4. **[Info] 가이드의 "09:05~15:10 특징 행" 은 실제로는 09:10:29 부터다** — `features.py:170`, `:197`, `grid.py:185`, `docs/guide.md:167`.
   - `acc` 는 `lag(v600, 30)` 이 필요하고 `v600` 은 `t ≥ 599` 부터 유한하므로 `t ≥ 629` 부터 정의된다. `book_ok` 가 `acc` 유한을 요구하고 `build_second_grid` 가 `book_ok > 0` 으로 거르므로, `warmup_sec=300` 과 상관없이 첫 특징 행은 sec 629(09:10:29)다. 원본과 같은 동작이라(골든 테스트가 인덱스까지 대조, `test_lob_grid_golden.py:49-67`) 숫자는 맞다. 다만 `warmup_sec` 을 줄여도 효과가 없다는 점과 가이드 주석이 오해를 부른다.
   - 제안: 가이드·`build_second_grid` docstring 에 "acc 정의상 실질 시작은 09:10:29" 를 적는다.

5. **[Info] 주석의 열 이름 불일치** — `features.py:53`. "마지막 `keep` 은 0/1" 이라 쓰여 있지만 실제 마지막 열 이름은 `book_ok`(`:57`)다. 제안: 주석을 `book_ok` 로 고친다.

6. **[Info] `forward_labels` 가 `horizons` 를 검증하지 않는다** — `features.py:312-318`. `h < 0` 이면 `net{h}` 가 `bid[t+1+h]` 로 과거·현재 값을 읽는 의미 없는 열이 되고, `mfe{h}` 는 전부 nan 이다. 오류는 나지 않는다. 제안: `if any(h < 0 ...)` 이면 `ValueError`.

7. **[Info] `cnt` 입력은 커널이 쓰지 않는다** — `features.py:61`(`_CNT`)를 `step` 이 읽지 않는다. `grid.py:165`, `:185` 가 `X[:, 2]` 를 직접 쓴다. 실시간 소비자가 `cnt` 를 아무 값으로 넣어도 출력은 같다. 원본 필터(`cnt > 0`)는 호출부 몫이라는 점을 `STEP_COLUMNS` 주석(`:53`)이 "cnt·시각 조건 제외"로 적어 두었다. 버그는 아니다.

8. **[Info] `step`·`new_state` 가 패키지에서 재수출되지 않는다** — `features.py:29-37` 대 `lob/__init__.py:179-185`. v2 는 `step_v2`·`new_state_v2` 를 재수출한다(`__init__.py:195-196`). 커널을 직접 쓰려는 소비자는 `backtest.lob.features` 경로로 import 해야 한다. 제안: 대칭을 맞추거나 `__all__` 에서 빼서 의도를 분명히 한다.

## 8. 테스트 커버리지

- `tests/backtest/lob/test_lob_grid_golden.py`
  - `test_build_second_grid_matches_original` (`:49-67`): `aggregate_seconds` → `compute_features` → `build_second_grid` 의 원본 대조(여러 날, 라벨 포함 여부는 해당 테스트 매개변수에 따름).
  - `test_empty_quotes_matches_original` (`:70-78`): 호가가 없을 때(잔량 nan → OFI 0, `bidval*` 0, `imb3` nan). 비교는 `rtol=1e-6`.
  - `test_stream_equals_batch_bit_for_bit` (`:81-95`): 전 격자 `update_array` = 배치, `update(**dict)` 700초.
- `tests/backtest/lob/test_lob_numba_parity.py:28-35`: `compute_features`·`forward_labels(..., (5, 60))` numba = 폴백(numba 없으면 skip).
- 테스트하지 않는 경로:
  - `update_array` 의 잘못된 길이(§7-1), nan `buy`(§7-3).
  - `forward_labels` 의 `h = 0`·음수, `n ≤ 1`.
  - 0 이하 가격 입력이 이전 유효 가격을 지우는 동작(`:118-127`). v1 합성 생성기(`tests/backtest/lob/_lob_golden.py:206-233`)의 틱 `best_bid`/`best_ask` 는 언제나 양수(`:216-217`)이고, `bid1 = 0` 스냅샷(`:230`)은 유효성 필터에서 걸러지므로 커널에 0 가격이 들어가지 않는다. 교차·잠김 호가(`ask1 = bid1`, `:229`)는 섞여 있어 `book_ok = 0` 경로는 덮인다. v2 생성기는 `best_ask = 0`·`best_bid = nan` 을 섞는다(`_lob_golden_v2.py:459-460`) — 같은 전방채움 규칙이 v2 에서만 검증된다.
  - `tick_table=etf_tick_table()` 로 `spread_ticks` 를 내는 경로.
  - `compute_features` 의 `ValueError`(`:235-236`) — 모양 오류 테스트가 없다.
