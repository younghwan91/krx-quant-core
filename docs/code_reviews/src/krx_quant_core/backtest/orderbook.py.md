# `src/krx_quant_core/backtest/orderbook.py` — 심층 리뷰

> 기준 커밋 c25c58d · 82줄 · 호가 두께 — 10호가 소진 VWAP, 시장가 왕복충격(bp), 얇은 호가 비중 배수

## 1. 역할과 위치

scalp-it `realtime/pair_detector.py` 의 `_sweep_vwap`·`roundtrip_bp`·`liquidity_size_multiplier` 를 **식 그대로** 옮겼다(`orderbook.py:1-6`).
백테스트 체결 시뮬레이션과 실시간 필터가 같은 충격 추정을 써야 백테에서 통과한 종목을 실시간이 배제하는(또는 반대) 어긋남이 없다.
호가 한 단계는 `(가격, 잔량)` 튜플, 리스트는 최우선부터 바깥쪽(매도 ask1→ask10 오름차순, 매수 bid1→bid10 내림차순)(`:8-10`).

사용처: `backtest/__init__.py:17` 재수출, 테스트 `tests/backtest/test_backtest_orderbook.py`. `lob/sim.py:13` docstring 이 "필요하면 스윕으로 보정"
이라고 이 모듈을 가리킨다. src 안 다른 호출자는 없다(소비 레포가 직접 부른다).

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `Level` | `tuple[float, float]` | — | — | (가격, 잔량) |
| `sweep_vwap` | `(levels: Sequence[Level], krw: float) -> float \| None` | VWAP(원) 또는 None | `TypeError/ValueError`(float 변환 실패) | |
| `liquidity_size_multiplier` | `(bp: float \| None, *, thin_bp: float, thin_multiplier: float) -> float` | 배수 | — | |
| `roundtrip_bp` | `(bids, asks, krw) -> float \| None` | bp, `inf`, None | 위와 같음 | |

`__all__`(`orderbook.py:17`) 4개, `backtest` 재수출 O.

## 3. 함수·클래스별 상세

### `sweep_vwap(levels, krw)` — `orderbook.py:22-43`

- 목적: `krw` 원을 단계 순서대로 소진했을 때의 체결 VWAP. 잔량을 다 긁어도 못 채우면 None(만쥬 §4-1: 즉시 제외).
- 알고리즘:
  1. `krw <= 0` → None(`:29-30`).
  2. `remain = krw`, `shares = 0`(`:31`).
  3. 단계마다 `float()` 변환, 가격·잔량이 0 이하면 건너뜀(빈 슬롯, `:32-35`).
  4. `take = min(px·qty, remain)`, `shares += take/px`, `remain -= take`; `remain <= 0` 이면 중단(`:36-40`). `take == remain` 이면 `remain` 은 정확히 0.
  5. `remain > 0` 또는 `shares <= 0` → None, 아니면 `krw / shares`(`:41-43`).
- 엣지:
  - `krw` nan: `nan <= 0` 이 False 라 진행 → `min(px·qty, nan)` 은 파이썬 `min` 규칙상 첫 인자(`px·qty`)를 돌려주고 `remain` 은 nan 이 된다 →
    `remain > 0` False → `krw/shares` = **nan** 반환(None 아님).
  - 단계 가격·잔량이 nan: `nan <= 0` False 라 건너뛰지 않음 → `take` 가 nan → `shares`·`remain` nan → 결과 nan.
  - 리스트 순서를 검사하지 않는다(비정렬이면 VWAP 의미가 깨짐).
  - 단계 튜플의 원소가 2개가 아니면 언패킹 `ValueError`.
- 복잡도 O(단계 수).

### `liquidity_size_multiplier(bp, *, thin_bp, thin_multiplier)` — `orderbook.py:46-62`

- 만쥬 A-2 Thin Orderbook Restriction: 얇으면 배제가 아니라 **축소**(`:47-55`).
1. `thin_bp <= 0` → 1.0(규칙 끔, `:58-59`).
2. `bp is None`(호가 못 봄) → `thin_multiplier`(모르면 작게, `:60-61`).
3. `bp > thin_bp` → `thin_multiplier`, 아니면 1.0 — 경계 `bp == thin_bp` 는 두꺼운 쪽(`:62`).
- 엣지: `bp` 가 nan 이면 `nan > thin_bp` False → **1.0(두꺼운 쪽)**. None 은 얇은 쪽인데 nan 은 두꺼운 쪽이라 "모르면 작게" 원칙과 어긋난다(소견 2).
  `bp = inf`(roundtrip_bp 의 못 채움) → 얇은 쪽. `thin_multiplier` 범위 검사 없음.

### `roundtrip_bp(bids, asks, krw)` — `orderbook.py:65-82`

1. 한쪽이라도 비면 None(`:73-74`).
2. `mid = (bids[0].price + asks[0].price) / 2`, `mid <= 0` → None(`:75-77`).
3. `buy = sweep_vwap(asks, krw)`, `sell = sweep_vwap(bids, krw)`(`:78-79`); 하나라도 None → `inf`(호가 튐, `:80-81`).
4. `(buy − sell) / mid × 1e4`(`:82`).
- 엣지:
  - `mid` 는 **첫 단계** 가격으로 계산하는데 `sweep_vwap` 은 0 이하 단계를 건너뛴다. `bids[0]` 이 빈 슬롯(가격 0)이고 `asks[0]` 은 정상이면
    `mid = ask1/2 > 0` 으로 통과해 분모가 절반이 되고 bp 가 약 2배로 부풀려진다(소견 1).
  - `krw <= 0` → 양쪽 None → `inf`(None 이 아님).
  - nan `krw` → 양쪽 nan → nan bp → `liquidity_size_multiplier` 에서 두꺼운 쪽(1.0).
  - 교차 호가(bid1 > ask1)도 그대로 계산(음수 bp 가능).
- 복잡도 O(단계 수).

## 4. 데이터 흐름 명세

```
bids [(px, qty) × ≤10] (bid1→bid10 내림차순), asks [(px, qty) × ≤10] (ask1→ask10 오름차순), krw (원)
   ├─ sweep_vwap(asks, krw) → VWAP_buy | None
   ├─ sweep_vwap(bids, krw) → VWAP_sell | None
   └─ mid = (bid1+ask1)/2
        → roundtrip_bp = (VWAP_buy − VWAP_sell)/mid × 1e4  | inf(못 채움) | None(호가 없음)
             → liquidity_size_multiplier(bp, thin_bp, thin_multiplier) → 비중 배수 (1.0 | thin_multiplier)
상류: 실시간 10호가 스냅샷(scalp-it pair_detector), 백테스트 호가 행
하류: 포지션 크기 결정(소비 레포)
```

## 5. 상태·동시성·I/O

없음. 순수 함수.

## 6. 불변 조건과 계약

- scalp-it 원본과 식 그대로(수치 동일성). 원본에 있던 동작(첫 단계로 mid 계산, nan 처리 없음)도 보존 대상이다.
- 반환 타입 의미: None = 호가 없음(판단 불가), `inf` = 호가로 못 채움(즉시 배제), 유한값 = 충격 bp.

## 7. 리뷰 소견

1. [Low] 빈 1호가 슬롯이 mid 를 왜곡 — `orderbook.py:75-77`. `bids=[(0, 0), (9_990, 100), …]`, `asks=[(10_010, 100), …]` 같은 입력(1호가 슬롯이
   0 으로 들어온 스냅샷)에서 `mid = 5_005` 가 되어 bp 가 약 2배다. `sweep_vwap` 은 같은 슬롯을 "빈 호가"로 건너뛰므로 두 처리 기준이 다르다.
   원본 동작 보존이 계약이라 기본값은 두고, 제안: 첫 **양수** 가격 단계로 mid 를 잡는 옵션(`skip_empty_top=False`) 추가 또는 docstring 에
   "1호가는 양수여야 한다" 전제 명시.
2. [Low] nan 충격이 "두꺼운 호가"로 처리 — `orderbook.py:62`. `bp` 가 nan(예: `krw` nan 또는 nan 잔량)이면 1.0 을 돌려준다. None 을 얇은 쪽으로
   보는 원칙(`:55-56`)과 반대다. 제안: `bp is None or bp != bp` 를 얇은 쪽으로 — 다만 nan 입력의 기존 출력이 바뀌므로 새 키워드(`nan_is_thin=False`)로.
3. [Info] `sweep_vwap` 이 nan 을 None 과 구분 없이 nan 으로 돌려준다 — `orderbook.py:29-43`. 호출부가 `is None` 만 검사하면 nan 이 통과한다.

## 8. 테스트 커버리지

- `tests/backtest/test_backtest_orderbook.py`
  - `:19` 두꺼운 호가 저충격, `:27` 얇은 호가 고충격, `:33` 깊이 부족 → inf, `:39` 호가 없음 → None.
  - `:44` 단계 순서 소진, `:52` 빈 슬롯 건너뜀·0 이하 금액 None.
  - `:66` 얇은 호가 배수(파라미터화), `:70` None → 얇은 쪽, `:74` `thin_bp=0` 끔.
- 미검증: nan 입력, 빈 1호가 슬롯의 mid, 교차 호가.
