# `src/krx_quant_core/backtest/lob/queue.py` — 심층 리뷰

> 기준 커밋 c25c58d · 351줄 · 초 격자 10단계 호가 스냅샷과 초·가격별 체결량으로 지정가 주문의 "내 앞 잔량"을 추적해 체결량·평균가·상태를 내는 대기열 위치 시뮬레이터(numba 커널 1개 + 파이썬 진입점 1개)

## 1. 역할과 위치

- 층: `backtest.lob`(초 격자 호가 리플레이) 안의 **체결 가정 엔진**. 같은 패키지의 `sim.py`(`simulate_exits`)가 1호가 경로만으로 청산을 흉내 낸다면, 이 모듈은 지정가 **진입**이 실제로 몇 주, 언제, 얼마에 체결되는지를 대기열 모델로 추정한다.
- 존재 이유: `backtest.fills` 의 `touch`(`fills.py:43-51`, 체결가 ≤ 지정가 + EPS)·`through`(체결가 < 지정가 − EPS)는 대기열 위치를 모른다는 전제의 두 극단이다. 가이드(`docs/guide.md` "체결 가정 (`backtest.lob`)")의 실데이터 점검에서 touch 는 체결률 87%·마크아웃 +3.2bp, `risk_averse` 는 70%·−4.6bp 로 **touch 가 역선택을 지운다**는 것이 드러났고, 그 사이를 메우는 hftbacktest(nkaz001) L2 대기열 모델을 이식했다(`queue.py:5-13`).
- 입력은 `book.py` 의 `BookGrid`(`build_book_grid`, 스냅샷 없는 초는 직전 유효 스냅샷으로 전방채움 `book.py:92-101`)와 `LevelTrades`(`build_level_trades`, 초·가격별 매수/매도 주도 체결 CSR, `side` 0·결측은 양쪽에 다 넣음 `book.py:127,137-138`)다.
- 누가 import 하나(`grep`, src/tests/scripts):
  - `src/krx_quant_core/backtest/lob/__init__.py:206-215` — `QUEUE_MODELS`·`STATUS_*`·`LimitFillResult`·`QueueModel`·`simulate_limit_orders` 재수출.
  - `tests/backtest/lob/test_lob_queue.py` — 손으로 만든 장면 + 모델 간 순서 불변식.
  - `tests/backtest/lob/test_lob_numba_parity.py:36-49` — numba 대 폴백 대조(서브프로세스).
  - src 안의 다른 모듈·`scripts/` 에서는 쓰지 않는다. 소비 레포(scalp-it 등)가 연구용으로 부른다. `docs/superpowers/specs/2026-09-16-shared-engines-design.md:24` 에 "격자 연구엔 기존 `lob.queue`" 로 역할이 기록돼 있다.

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `QueueModel` | `Literal["touch","through","risk_averse","prob_power","prob_log"]` (`:56`) | — | — | 타입 별칭 |
| `QUEUE_MODELS` | `tuple[str, ...]` (`:57`) | — | — | 순서가 커널 정수 코드(`_M_*`, `:58`)와 1:1. `QUEUE_MODELS.index(...)` 로 변환(`:338`) — **순서를 바꾸면 커널 분기가 어긋난다** |
| `STATUS_NOT_PLACED` | `0` (`:60`) | — | — | 도착 초가 격자 밖이거나 도착 초 양쪽 1호가 중 하나가 nan |
| `STATUS_FILLED` | `1` (`:61`) | — | — | `filled >= qty` |
| `STATUS_PARTIAL` | `2` (`:62`) | — | — | 대기 끝에 일부만 |
| `STATUS_CANCELED` | `3` (`:63`) | — | — | 한 주도 못 받음 |
| `LimitFillResult` | frozen dataclass (`:66-75`) | — | — | 필드: `filled_qty` f64, `avg_price` f64(체결 없으면 nan), `taker_qty` f64, `first_fill_sec` i64(없으면 −1), `done_sec` i64, `status` i8 — 모두 길이 `m` |
| `simulate_limit_orders` | `(side, price, qty, place_sec, book, trades, *, max_wait, latency=1, queue_model="risk_averse", power=2.0)` (`:289-301`) | `LimitFillResult` | `ValueError`: 모르는 `queue_model`(`:315-316`), `max_wait < 0`(`:317-318`), `trades.ptr` 길이 ≠ `book.n+1`(`:319-320`), `side ∉ {−1,+1}`(`:326-327`), `latency < 0`(`:329-330`), 벡터 길이 불일치(`_vec`, `:284-285`) | 주문끼리 독립(대기열을 다투지 않음). 비용은 빼지 않음(`:30`) |

비공개: `_qty_at`·`_trade_vol`·`_qfunc`·`_simulate_limit`(njit), `_vec`(파이썬), 정수 상수 `_M_TOUCH.._M_LOG`.

## 3. 함수·클래스별 상세

### 3.1 상수와 `LimitFillResult` (`:56-75`)

- `_M_TOUCH, _M_THROUGH, _M_RA, _M_POW, _M_LOG = range(5)` (`:58`) — `QUEUE_MODELS` 의 인덱스와 같은 정수. numba 커널은 문자열 대신 이 정수로 분기한다.
- `LimitFillResult` 는 `frozen=True` 지만 필드가 ndarray 라 **배열 내용은 바꿀 수 있다**(얕은 불변). `LimitFillResult(*out)`(`:351`)은 커널 튜플 순서(`:276`)와 필드 선언 순서(`:70-75`)가 같다는 데 기대는 위치 인자 생성이다.

### 3.2 `_qty_at(px, qty, price) -> float` (`:78-83`, njit)

- 목적: 한 초의 한쪽 호가 행(`px`·`qty`, 길이 `levels`)에서 가격 `price` 와 **정확히 같은**(`==`) 단계의 잔량.
- 알고리즘: `k = 0..levels-1` 순회, 처음 일치하는 `qty[k]` 반환(`:80-82`). 없으면 `nan`(`:83`).
- 엣지: `px[k]` 가 nan 이면 일치하지 않는다. 일치했지만 `qty[k]` 가 nan 이면 nan 을 돌려준다(호출부는 "보이지 않음"과 구별하지 못한다). 부동소수 오차가 있는 지정가(예: `1000.0000001`)는 절대 매칭되지 않는다 — docstring 이 "스냅샷 가격과 정확히 같아야" 한다고 요구(`:306`). `fills.py` 는 `EPS=1e-9` 허용을 두지만 여기는 없다.
- 복잡도 O(levels). 부수효과 없음.

### 3.3 `_trade_vol(ptr, tpx, vol, s, price) -> float` (`:86-93`, njit)

- 목적: 초 `s` 의 CSR 행(`ptr[s]:ptr[s+1]`)에서 가격 `price` 의 체결량(`vol` 은 호출부가 `sell_vol`/`buy_vol` 중 고름).
- 알고리즘: 선형 탐색, 첫 일치 반환(`:90-92`), 없으면 `0.0`(`:93`). `build_level_trades` 는 `(sec, price)` 로 groupby 합산하므로(`book.py:141`) 초 안에 같은 가격은 한 행뿐이다 — 첫 일치 = 유일 일치.
- 경계: `s+1 ≤ n` 이어야 한다. 호출부 루프 상한이 `n-1`(`:192`)이고 `ptr` 길이는 진입점에서 `n+1` 로 검사(`:319`)해 안전하다.
- 복잡도 O(그 초의 가격 수).

### 3.4 `_qfunc(x, model, power) -> float` (`:96-102`, njit)

- 목적: 확률 대기열 모델의 가중 함수 `f(x)`. 음수는 0 으로 자른다(`:98-99`).
- `model == _M_POW` 면 `x**power`(`:100-101`), 그 밖(실제로는 `_M_LOG` 만 들어온다)은 `math.log1p(x)`(`:102`).
- 엣지: `x = 0`, `power < 0` 이면 numba 는 `inf`, **파이썬 폴백은 `ZeroDivisionError`** (소견 §7-3). `power = 0` 이면 `f ≡ 1` → `p = 0.5`.

### 3.5 `_simulate_limit(...)` (`:105-276`, njit) — 핵심 커널

입력(모두 contiguous 가정, numba 경로는 경계 검사 없음):

| 인자 | 형·shape | 단위/의미 |
|---|---|---|
| `side` | int8 `(m,)` | +1 매수 / −1 매도 |
| `price` | f64 `(m,)` | 지정가(원) |
| `qty` | f64 `(m,)` | 수량(주) |
| `place`, `latency` | int64 `(m,)` | 주문 낸 격자 초, 지연(초) |
| `max_wait` | int | 도착 후 최대 대기 초 |
| `model`, `power` | int, float | `_M_*`, `prob_power` 지수 |
| `bid_px, bid_qty, ask_px, ask_qty` | f64 `(n, levels)` | `BookGrid` |
| `ptr` | int64 `(n+1,)` | `LevelTrades` CSR |
| `tpx, buy_vol, sell_vol` | f64 `(K,)` | 초·가격별 체결량 |
| `lo, hi` | f64 `(n,)` | 초별 체결가 최저·최고(체결 없으면 nan) |

출력: `(filled, avg, taker, first, done, status)` — 각각 길이 `m`, 초기값 `0, nan, 0, −1, −1, 0(NOT_PLACED)`(`:136-141`).

주문 `i` 마다(`:142`) 알고리즘:

1. **도착 초** `e = place[i] + latency[i]`(`:143`). `e < 0` 또는 `e >= n` 이면 건너뜀 → `STATUS_NOT_PLACED`, `done = −1`(`:144-145`).
2. **방향 정렬**(`:146-152`): 매수면 반대편 `opx/oqty = ask`, 내 편 `mpx/mqty = bid`. 매도는 반대.
3. **도착 호가 확인**(`:153-154`): `mpx[e,0]` 또는 `opx[e,0]` 이 nan 이면 건너뜀(NOT_PLACED). 전방채움 격자라 장 초반 첫 유효 스냅샷 전 초만 해당.
4. **도착 스윕(테이커)**(`:158-167`): `k = 0..levels-1` 의 반대 단계 중 내 가격 이내(매수 `p <= P`, 매도 `p >= P`)를 `take = min(Q − filled, oqty[e,k])` 만큼 체결, `notional += take·p`(체결가는 **그 단계 가격**). nan 단계는 건너뜀(`:161-162`). `taker = filled`(`:168`), 체결이 있으면 `first = e`(`:169-170`).
5. **전량 테이커**면 `done = e`(`:172-173`)로 끝.
6. 아니면 **대기열 초기화**(`:175-191`):
   - `prev = _qty_at(mpx[e], mqty[e], P)` — 도착 초 끝 스냅샷의 내 가격 잔량 전부를 내 앞으로(가정 2, `:18-20`).
   - `improves`(내 가격이 내 편 최우선보다 좋음, `:176-177`) 또는 `taker > 0` 이면 `prev = 0`(새 최우선으로 섬, 가정 3).
   - 모델별 `front`: touch → 0·`known`; through → `inf`·`known`; 그 밖은 `prev` 가 수치면 `front = prev`·`known`, nan(10단계 밖 또는 보이는 범위 안 빈 가격)이면 `front = inf`·`known = False`(`:180-191`).
7. **대기 루프** `s = e+1 .. end`, `end = min(e + max_wait, n−1)`(`:192-193`). 매 초:
   1. **관통**(`:195-210`): 매수는 `lo[s] < P` 또는 `opx[s,0] <= P`, 매도는 `hi[s] > P` 또는 `opx[s,0] >= P`. 참이면 남은 전량을 **내 가격 `P`** 로 체결, `done = s`, 종료. 모든 모델(touch 포함)에 적용.
   2. **내 가격 체결량**(`:211-229`): `tv = _trade_vol(..., sell_vol if buy else buy_vol, s, P)` — 매수 주문은 매도 주도 체결만 대기열을 줄인다. `tv > 0` 이고 모델이 through 가 아니고 `known` 일 때만:
      - touch: `ex = min(rem, tv)`(앞 잔량 0).
      - RA/확률: `front -= tv`; 음수가 되면 넘친 만큼 `ex = min(rem, −front)`, `front = 0`.
      - `ex > 0` 이면 `P` 로 체결, 전량이면 `done = s`·종료.
   3. **스냅샷 잔량 변화**(`:230-261`): `new = _qty_at(mpx[s], mqty[s], P)`. nan 인데 내 가격이 그 초 최우선보다 좋으면(`P > b` 매수) `new = 0`(`:232-235`). RA/확률 모델만(`:236`) `new` 가 수치일 때:
      - `not known` → 처음 보인 잔량 전부를 앞으로(`front = new`, 가정 5, `:238-240`).
      - RA 또는 `prev` 가 nan → `front = min(front, new)`(`:241-242`) — 잔량이 줄면 앞도 그 이하로.
      - 확률 모델: `chg = prev − new − tv`(체결로 설명 안 되는 감소 = 취소, `:244`). `chg < 0`(순증)이면 `front = min(front, new)`. 아니면 `back = max(prev − tv − front, 0)`(직전 스냅샷 기준 내 뒤 잔량, `:249-251`), `pr = f(back)/(f(back)+f(front))`(분모 0 이면 1, 비유한이면 1, `:254-256`), `est = front − (1−pr)·chg + min(back − pr·chg, 0)`(hftbacktest 식, `:257`), 음수면 0, `front = min(est, new)`(`:260`).
      - 루프 끝에 `prev = new`(`:261`) — 모든 모델에서 실행.
8. 루프가 `done` 없이 끝나면 `done = end`(`:262-263`). `max_wait = 0` 이거나 `e = n−1` 이면 루프 0회, `done = e`.
9. 결과 기록(`:264-275`): `avg = notional / filled`(체결 있을 때만), 상태는 `filled >= Q` → FILLED, `> 0` → PARTIAL, 아니면 CANCELED.

경계·엣지:

- **빈 호가 단계 nan 잔량**: `oqty[e,k]` 가 nan 이고 가격이 유효하면 `take = min(Q − filled, nan)`. 파이썬 `min(a, nan)` 은 비교 `nan < a` 가 거짓이라 `a` 를 돌려준다 → 그 단계 하나로 남은 전량을 테이커 체결(소견 §7-4).
- **교차(crossed) 스냅샷**: 도착 시 `opx[e,0] <= P` 면 스윕 후 대기, 다음 초도 같은 스냅샷(전방채움)이면 관통으로 즉시 전량(소견 §7-1).
- **`Q <= 0`**: 스윕은 `take <= 0` 이라 건너뛰고 `filled(0) >= Q` → `done = e`, `STATUS_FILLED`, `avg = nan`(소견 §7-5). **`Q = nan`**: 모든 비교가 거짓 → 루프 진입, 관통 시 `filled = nan` → `STATUS_CANCELED` 에 `filled_qty = nan`.
- **세션 끝 절단**: `end = n−1` 로 잘리면 `max_wait` 보다 짧게 기다리고도 PARTIAL/CANCELED — 상태로 구별되지 않는다.
- **체결가**: 테이커는 단계 가격, 그 외(관통·대기열 소진)는 언제나 `P`. 관통 초에 `lo[s]` 가 `P` 보다 훨씬 낮아도 가격 개선은 없다(지정가 대기 주문 관점에선 맞다).
- 복잡도: 주문당 O(levels + max_wait·(levels + 초당 가격 수)), 전체 O(m·max_wait·levels). 메모리 O(m).
- 부수효과: 없음(출력 배열만 새로 할당).

### 3.6 `_vec(a, m, dtype, name)` (`:279-286`)

- 스칼라(0차원)면 길이 `m` 으로 채움(`:281-282`), 아니면 `reshape(-1)` 로 평탄화해 길이 `m` 확인(`:283-285`).
- `np.asarray(a, dtype=dtype)` 라 형변환이 조용하다: `side=1.7` → int8 `1`, `place_sec=3.9` → int64 `3`.

### 3.7 `simulate_limit_orders(...)` (`:289-351`)

1. `queue_model` 검증(`:315-316`), `max_wait >= 0`(`:317-318`), 격자 일치 `trades.ptr.shape[0] == book.n + 1`(`:319-320`).
2. 길이 `m = max(len(side), len(price), len(place_sec), len(qty))`(`:321-324`) — `np.atleast_1d(...).shape[0]` 기준. **`latency` 는 `m` 계산에 안 들어간다**(소견 §7-7).
3. `side` 를 int8 로, `±1` 만 허용(`:325-327`). `latency` int64, `>= 0`(`:328-330`).
4. 커널 호출: `price`·`qty` f64, `place_sec` int64, 모델 정수, `float(power)`, `BookGrid`·`LevelTrades` 배열 그대로(`:331-350`). `book.*`·`trades.lo/hi` 의 dtype·연속성·길이는 검사하지 않는다 — `build_*` 가 만든 객체를 전제.
5. `LimitFillResult(*out)`(`:351`).

검증하지 않는 것: `qty > 0`, `price` 유한·호가단위 정합, `power` 범위, `place_sec` 범위(음수는 NOT_PLACED 로 흡수), `lo/hi` 길이.

## 4. 데이터 흐름 명세

```
quotes(ts, bid1..10, bidqty1..10, ask1..10, askqty1..10)  ticks(ts, price, volume, side)
        │ build_book_grid (book.py:59-107)                       │ build_level_trades (book.py:110-156)
        │  - bid1>0 且 ask1>0 스냅샷만, 같은 초는 마지막            │  - (sec, price) groupby 합 → CSR ptr
        │  - 가격≤0 단계는 px·qty nan                              │  - side>=0 → buy_vol, side<=0 → sell_vol (0·nan 은 양쪽)
        │  - 전방채움, 첫 스냅샷 전은 nan                          │  - lo/hi = 초별 체결가 min/max
        ▼                                                        ▼
  BookGrid (n, L) ×4 ───────────────┐      ┌──────────── LevelTrades(ptr(n+1), price, buy_vol, sell_vol, lo(n), hi(n))
                                    ▼      ▼
  주문 (side, price, qty, place_sec, latency) ─► simulate_limit_orders ─► _simulate_limit (njit)
                                                    │ 주문 i: e = place + latency
                                                    │  e초: 반대편 스윕(taker) → 앞 잔량 초기화(e초 끝 스냅샷)
                                                    │  s=e+1..e+max_wait: ①관통 ②내 가격 체결로 앞 소진 ③스냅샷 Δ로 앞 갱신
                                                    ▼
                         LimitFillResult(filled_qty, avg_price, taker_qty, first_fill_sec, done_sec, status)
                                                    │
                                                    ▼
                  소비자: 마크아웃·체결률 연구, taker_qty 로 수수료 구분, 비용은 호출부가 뺀다(:30)
```

- 시간 해상도는 1초. 같은 초 안의 순서(체결 대 스냅샷)는 모르므로 "스냅샷 = 초 끝 상태", "판정은 `e+1` 초부터"로 고정한다(`:17-20`).
- `features.py`/`features_v2.py` 의 초 격자(`grid.py`·`aggregate_seconds_v2`)와는 **입력 구조가 다르다**(여기는 10단계 전 호가, 저쪽은 1~3호가 요약). 시작·끝 초는 같은 `SESSION_START_SEC`/`SESSION_END_SEC`(`book.py:16`)라 격자 인덱스는 호환된다.

## 5. 상태·동시성·I/O

- 전역 가변 상태 없음. 모듈 상수만 있다. I/O 없음.
- 커널은 `njit(cache=True, error_model="numpy", nogil=True)`(`_jit.py:39`)라 GIL 을 놓는다 — 여러 스레드에서 서로 다른 입력으로 동시에 불러도 안전(입력 배열을 쓰지 않는다).
- numba 디스크 캐시(`cache=True`): 이 커널은 다른 파일의 커널을 부르지 않으므로(같은 파일의 `_qty_at`·`_trade_vol`·`_qfunc` 만) 교차 파일 캐시 무효화 문제(CLAUDE.md 경고)의 영향은 없다.

## 6. 불변 조건과 계약

- **numba == 파이썬 폴백**: `tests/backtest/lob/test_lob_numba_parity.py:36-49` 가 5개 모델 × 300주문(주문별 `latency` 0~2, `power=1.5`)의 6개 출력 전부를 `assert_array_equal` 로 대조한다. 커널에 `/` 가 두 곳(`:254`, `:269`) 있는데 둘 다 분모 0 을 막아 두어 `ZeroDivisionError` 경로가 없다. 예외는 `x**power` 한 곳(§7-3).
- **모델 순서 불변식**(테스트 `test_lob_queue.py:193-215`): 주문별로 `touch ≥ prob_* ≥ risk_averse ≥ through` 체결량, 그리고 `filled_qty ≤ qty`, 체결가 양수. 코드 근거: touch 는 앞 0, RA 는 `front` 를 체결·`min(front,new)` 로만 줄임, 확률 모델은 `est ≤ front`(`chg ≥ 0` 일 때 `−(1−pr)·chg ≤ 0`, `min(·,0) ≤ 0`)이고 `min(est, new)` 로 RA 의 `min(front, new)` 이하, through 는 관통만.
- **주문 독립**: 내 주문끼리, 그리고 내 주문과 시장 사이의 상호작용이 없다(가정 7, `:28`). 그래서 한 주문의 테이커 체결이 다음 초 호가에서 빠지지 않는다 — §7-1 의 원인.
- **상태 값의 결정성**: 입력이 같으면 출력이 같다(난수 없음).
- 이 모듈은 "배치 == 실시간" 계약의 대상이 아니다(실시간 스트림 없음).

## 7. 리뷰 소견

1. **[Medium] 도착 스윕한 반대 호가를 다음 초 관통 판정이 다시 쓴다(유동성 이중 계산)** — `queue.py:158-167`, `:196-210`.
   - 문제: 도착 초 `e` 에 반대 호가 `≤ P` 단계를 스냅샷 잔량만큼 테이커로 먹고 남은 수량은 `P` 에 선다. 그런데 `e+1` 초 스냅샷(전방채움이면 같은 스냅샷)에서 `opx[s,0] <= P` 가 여전히 참이면 관통으로 **남은 전량**을 `P` 에 체결한다. 내가 이미 다 먹은 잔량이 데이터상으로는 그대로 보이기 때문이다.
   - 구체적 촉발: `tests/backtest/lob/test_lob_queue.py:126-134` — 매도 1,001×3·1,002×4 만 보이는데 매수 1,002×10 이 2초에 전량 체결(평균가 `(3·1001+4·1002+3·1002)/10`)된다. 보이는 유동성은 7주뿐이다. 실제 대량 공격 매수(Q ≫ 보이는 잔량)일수록 체결량·체결 속도를 부풀린다.
   - 의도: 테스트가 이 동작을 고정해 두었으므로 모델링 선택이다. 다만 docstring 가정 3·4(`:21-24`)는 "스윕 뒤 잔량은 앞 0 으로 선다"고만 하고, 바로 다음 초에 같은 유동성으로 관통 체결된다는 결과는 적혀 있지 않다.
   - 제안(미적용): 기본값은 유지하고 옵션(`sweep_consumes=True` 등)을 추가한다. 이 옵션은 도착 초에 먹은 단계별 수량을 기억해 두고, `opx[s,0] <= P` 관통을 "반대 1호가가 내 가격보다 **엄격히** 좋아졌거나(`<` P), 그 단계 잔량이 내가 먹은 양보다 늘었을 때"로 좁힌다. 적어도 docstring 가정 3 에 이 귀결을 한 줄 적는다.

2. **[Low] 보이는 10단계 **안의** 빈 가격도 "모름"(앞 = ∞)으로 처리한다** — `queue.py:175`, `:186-191`, `:231-235`.
   - 문제: `_qty_at` 는 정확히 일치하는 단계가 없으면 nan 이다. 매수 `P` 가 `bid_px[e,0] > P > bid_px[e,9]` 범위에 있는데 그 가격에 주문이 없어 단계가 비어 있으면(KRX 10단계는 잔량이 있는 가격만 보여 줄 수 있다), `improves` 도 거짓이라 `known = False`, `front = inf` 다. RA/확률 모델은 그 가격에 누가 들어와 잔량이 보일 때까지 관통으로만 체결되고, 보이는 순간 그 잔량 **전부가 내 앞**으로 잡힌다(`:238-240`) — 내가 먼저 섰는데도. docstring 가정 5(`:25-26`)는 "10단계 밖(더 깊음)"만 말한다.
   - 촉발: 호가가 듬성한 저유동 종목, 또는 `P = bid1 − 2틱` 인데 `bid1 − 1틱` 만 있고 `bid1 − 2틱` 은 빈 경우.
   - 방향: 보수 쪽(체결 과소)이라 위험은 낮다.
   - 제안: 내 편 보이는 가격 범위 안(`mpx[s, last_valid] < P < mpx[s,0]`, 매수 기준)인데 일치 단계가 없으면 `new = 0` 으로 보는 옵션을 둔다. 적어도 docstring 가정 5 에 "보이는 범위 안의 빈 가격도 모름으로 친다"를 적는다.

3. **[Low] `power <= 0` 검증이 없고, `power < 0` 이면 numba 와 폴백이 다르게 동작한다** — `queue.py:96-102`, `:339`.
   - 문제: `_qfunc` 의 `x**power` 에서 `x = 0`(뒤 또는 앞 잔량 0 — 흔하다), `power < 0` 이면 파이썬 float 는 `ZeroDivisionError("0.0 cannot be raised to a negative power")` 를 던지고, numba(LLVM `pow`)는 `inf` 를 낸다. `_jit.py:3-6` 이 지키려는 "같은 함수·같은 숫자" 계약이 이 한 곳에서 깨진다. `power = 0` 은 `f ≡ 1` 이라 조용히 `p = 0.5` 가 된다.
   - 촉발: `simulate_limit_orders(..., queue_model="prob_power", power=-1.0)` 에서 대기 중 `back` 이 0 이 되는 순간.
   - 제안: 진입점에서 `if queue_model == "prob_power" and not (power > 0): raise ValueError` 를 둔다. 커널 출력은 바뀌지 않는다.

4. **[Low] 가격은 있는데 잔량이 nan 인 반대 단계는 남은 전량을 테이커로 체결한다** — `queue.py:164`.
   - 문제: `take = min(Q - filled, oqty[e, k])` 에서 `oqty` 가 nan 이면 파이썬 `min` 은 첫 인자를 돌려준다(`nan < a` 가 거짓). 그래서 그 단계 하나에서 남은 수량을 전부 체결한다. `build_book_grid` 는 가격이 0 이하인 단계만 잔량까지 nan 으로 만들고(`book.py:87-90`), 원천 `askqtyK` 가 결측이고 가격은 유효한 행은 그대로 통과시킨다.
   - numba 쪽 `min` 의 nan 처리는 이 리뷰에서 실행해 확인하지 않았다. 패리티 테스트(`test_lob_numba_parity.py`)의 무작위 장면에는 nan 잔량이 없다.
   - 제안: 진입점이나 `build_book_grid` 에서 "가격 유효·잔량 nan" 단계를 잔량 0 또는 단계 없음(nan 가격)으로 정규화한다. 아니면 커널에서 `q = oqty[e,k]; if q != q: continue` 로 건너뛴다(새 출력이 생기므로 기존 데이터에 nan 잔량이 없음을 먼저 확인한다).

5. **[Low] `qty <= 0`·nan 을 받아 `STATUS_FILLED`/`nan` 체결량을 낸다** — `queue.py:172-173`, `:270-271`, `:334`.
   - `qty=0` 이면 `filled(0) >= Q(0)` 이라 `done = e`, `STATUS_FILLED`, `filled_qty = 0`, `avg_price = nan` 이 된다. 체결률 집계에서 `status == FILLED` 로 세면 과대 계상된다. `qty=nan` 은 관통 시 `filled_qty = nan`, `STATUS_CANCELED` 가 된다.
   - 제안: 진입점에서 `qty` 가 유한하고 `> 0` 인지 확인한다.

6. **[Info] 세션 끝 절단으로 대기 시간이 짧아진 주문이 상태로 구별되지 않는다** — `queue.py:192`, `:262-263`. `place_sec + latency + max_wait > n−1` 인 주문은 실제로 `max_wait` 초를 다 기다리지 못하고 CANCELED/PARTIAL 이 된다. `done_sec == n−1` 로만 간접 식별된다. 연구에서 체결률 분모에 넣을 때 주의가 필요하다. 제안: docstring 의 `done_sec` 설명에 "세션 끝에서 잘릴 수 있다"를 적는다.

7. **[Info] 주문별 `latency` 벡터는 다른 인자 하나가 벡터일 때만 받는다** — `queue.py:324`, `:328`. `m` 계산에 `latency` 가 빠져서, `side/price/qty/place_sec` 가 모두 스칼라이고 `latency=[0,1,2]` 면 `_vec(latency, 1, …)` 가 "latency must be scalar or length 1" 을 던진다. 또 `m` 은 `shape[0]` 기준인데 `_vec` 는 `reshape(-1)` 로 평탄화하므로 2차원 입력은 오해를 부르는 오류 메시지를 낸다. 제안: `m` 에 `np.atleast_1d(latency).size` 를 넣고, 모두 `.size` 기준으로 맞춘다.

8. **[Info] 가격 일치에 허용 오차가 없다** — `queue.py:81`, `:91`. `backtest.fills` 는 `EPS = 1e-9`(`fills.py:34`)를 쓰지만 여기는 `==` 다. 소수 계산으로 만든 지정가(예: `mid - 0.5*spread`)는 대기열을 영원히 못 찾고(`known=False`) 관통으로만 체결된다. docstring(`:306`)이 요구 조건으로 적어 두었으니 버그는 아니다. 제안: 진입점에서 `price` 가 그 가격대 호가단위의 정수배인지 검사하거나 경고한다(`ticks.tick_of` 재사용).

## 8. 테스트 커버리지

`tests/backtest/lob/test_lob_queue.py`:

| 테스트 | 덮는 경로 |
|---|---|
| `test_risk_averse_needs_queue_ahead_to_trade_out` (`:61-71`) | RA 의 `front -= tv`·넘침 체결(`:216-221`), 대기 만료 `done = end`(`:262-263`) |
| `test_touch_fills_on_first_trade_at_price_through_does_not` (`:74-86`) | touch `ex = min(rem, tv)`, through 는 내 가격 체결 무시, 관통 `lo < P`(`:197`) — 5개 모델 전부 |
| `test_buy_side_ignores_buyer_initiated_volume` (`:89-92`) | 매수 주문이 `sell_vol` 만 보는 선택(`:212`) |
| `test_cancellations_ahead_only_help_prob_models` (`:95-123`) | RA `min(front,new)`, `prob_power`(power 1·2)의 `chg ≥ 0` 분기와 `back` 계산 |
| `test_marketable_arrival_sweeps_then_rests` (`:126-134`) | 도착 스윕·`taker_qty`·다음 초 `opx ≤ P` 관통(§7-1 의 동작을 고정) |
| `test_latency_and_not_placed` (`:137-146`) | 지연, `e >= n`·`e < 0` NOT_PLACED |
| `test_sell_side_symmetric` (`:149-154`) | 매도 쪽 대칭 |
| `test_validation` (`:157-166`) | `queue_model`·`side`·격자 길이 오류 |
| `test_model_ordering_invariant` ×5 (`:192-215`) | 무작위 장면 모델 간 순서·`filled ≤ qty` |
| `test_build_book_and_trades_from_frames` (`:218-247`) | `book.py` 빌더(이 모듈은 아님) |

`tests/backtest/lob/test_lob_numba_parity.py:36-49` 는 numba 대 폴백 6개 출력 전부를 대조한다(numba 가 없으면 skip).

테스트하지 않는 경로:
- `prob_log` 단독 수치(순서 불변식에만 등장).
- `known = False` → 처음 보이는 초에 `front = new`(`:238-240`), 내 가격이 최우선보다 좋아 `new = 0` 이 되는 분기(`:232-235`).
- 확률 모델의 `chg < 0` 분기(`:245-246`), `back < 0` 자르기(`:250-251`), `pr` 비유한 대체(`:255-256`), `est < 0` 자르기(`:258-259`).
- `max_wait = 0`, `max_wait < 0` 오류(`:317-318`), `latency < 0` 오류(`:329-330`), 벡터 길이 불일치(`:284-285`).
- 도착 초 한쪽 호가 nan → NOT_PLACED(`:153-154`).
- nan 잔량 단계(§7-4), `qty <= 0`(§7-5), `power <= 0`(§7-3), 세션 끝 절단(§7-6).
