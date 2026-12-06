# `src/krx_quant_core/backtest/lob/book.py` — 심층 리뷰

> 기준 커밋 c25c58d · 156줄 · 지정가 대기열 시뮬레이터 입력 — 초 격자 10단계 호가창(`BookGrid`)과 초·가격별 체결량 CSR(`LevelTrades`)

## 1. 역할과 위치

키움 수집 데이터는 시각이 1초 단위(초 절삭)이고 호가는 종목·초당 스냅샷 하나(`PRIMARY KEY (code, ts)`)라, 초 안 순서를 알 수 없다. 그래서 구조도
초 단위로 만들고 스냅샷은 그 초가 **끝났을 때**의 호가창으로 본다(`book.py:1-5`). 이 둘이 `queue.simulate_limit_orders`(hftbacktest L2 방식의
내 앞 잔량 추적, guide `docs/guide.md:194-204`)의 입력이다.

사용처: `lob/queue.py:43`(`BookGrid`, `LevelTrades` 타입), `lob/__init__.py:12` 재수출, 테스트 `tests/backtest/lob/test_lob_queue.py`.
의존: `grid.SESSION_*`, `grid._sec_of_day`(`book.py:16`).

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `BookGrid` | frozen dataclass(`bid_px`, `bid_qty`, `ask_px`, `ask_qty`: f64[n, L]) + `n`, `levels` 속성 | — | — | |
| `LevelTrades` | frozen dataclass(`ptr` i64[n+1], `price`, `buy_vol`, `sell_vol` f64[m], `lo`, `hi` f64[n]) | — | — | CSR |
| `build_book_grid` | `(quotes, *, levels=10, start_sec=32400, end_sec=55200)` | `BookGrid` | `ValueError`(열 누락) | |
| `build_level_trades` | `(ticks, *, start_sec, end_sec)` | `LevelTrades` | `ValueError`(열 누락) | |

`__all__`(`book.py:18`) 4개, 패키지 재수출 O.

## 3. 함수·클래스별 상세

### `BookGrid` — `book.py:21-39`

- `(n초, levels)` 호가창. 스냅샷이 없는 초는 직전 유효 스냅샷으로 채운다(장 초반 첫 유효 스냅샷 전은 nan). `bid_px[s, 0]` 이 매수1호가,
  잔량은 주 단위 float(`:23-26`).
- `n` = 행 수, `levels` = 열 수(`:33-39`). 네 배열 모양이 같은지 검사하지 않는다(생성자 직접 호출 시).

### `LevelTrades` — `book.py:42-56`

- 초 `s` 의 행은 `ptr[s]:ptr[s+1]`, 가격 오름차순. `buy_vol` = 매수 주도(매도호가를 친) 주수, `sell_vol` = 매도 주도 주수. `side` 가 0·결측이면
  양쪽 모두에 넣는다(어느 대기열을 줄였는지 모름, `:46-47`). `lo/hi` 는 그 초 체결가 최저·최고, 없으면 nan.

### `build_book_grid(quotes, *, levels, start_sec, end_sec)` — `book.py:59-107`

1. `n = end − start`, 필요한 열 `bid1..L, bidqty1..L, ask1..L, askqty1..L` + `ts`, 누락 시 `ValueError`(`:71-75`).
2. `out = nan (4, n, L)`(`:76`). `quotes` 가 비면 전부 nan 으로 반환.
3. 격자 초 계산·범위 밖 제거(`:78-81`), 값 행렬을 `(행, 4, L)` 로 reshape(`:82`) — 축 1 의 순서는 `cols` 생성 순서(bid, bidqty, ask, askqty).
4. 유효 스냅샷 `bid1 > 0 & ask1 > 0` 만(`:83-85`) — `grid.aggregate_seconds` 와 같은 기준.
5. 가격이 0 이하(또는 nan)인 깊은 단계는 가격·잔량 모두 nan(`:86-90`) — `vals[:, side, :]` 는 기본 슬라이스(뷰)라 불리언 대입이 원본에 반영된다.
6. `out[:, sec, :] = vals.T(1,0,2)`(`:91`) — 같은 초 여러 스냅샷은 numpy 반복 인덱스 대입으로 **마지막**이 남는다(입력이 ts 정렬일 때만 "그 초 마지막").
7. 전방채움: 스냅샷 있는 초 `have`, `idx = where(have, arange, 0)` 의 누적 최댓값 = 직전 스냅샷 초(`:92-95`), `filled = out[:, idx, :]`(`:96`).
   첫 스냅샷 전은 nan 으로 되돌린다(`:97-98`). 유효 스냅샷이 하나도 없으면 전부 nan(`:99-100`).
- 엣지:
  - 무효 스냅샷(1호가 한쪽이 0)은 그 초를 "스냅샷 없음"으로 보아 **직전 유효 호가창을 그대로 끌고 온다**. 한쪽 호가가 실제로 빈(상·하한가 등)
    상황에서도 이전 호가창이 남는다 — `aggregate_seconds` 의 1호가 처리(그 초 틱 best 값)와는 다르다.
  - 깊은 단계 가격은 있는데 잔량이 0·nan 인 경우는 그대로 둔다.
  - `levels` 가 데이터의 단계 수보다 크면 열 누락 `ValueError`.
  - NaT `ts` 는 `grid._sec_of_day` 가 float 를 내 `out[:, sec, :]` 정수 인덱싱에서 `IndexError`(grid 리뷰 소견 1과 같은 원인).
- 복잡도 O(스냅샷 × L + n × L). 메모리: 4 × n × L × 8B = 기본 22,800 × 10 × 32B ≈ 7.3MB(전방채움 시 임시 복사본 1개 추가).

### `build_level_trades(ticks, *, start_sec, end_sec)` — `book.py:110-156`

1. 열 `ts, price, volume, side` 검사(`:117-119`), 격자 초·범위 필터(`:120-124`).
2. `side` 는 nan → 0(`:127`). 체결이 0건이면 `ptr` 0 배열(n+1), 빈 `price/buy/sell`, nan `lo/hi`(`:130-132`).
3. `buy = vol if side >= 0`, `sell = vol if side <= 0`(`:137-138`) — side 0 은 양쪽.
4. `(sec, price)` 그룹 합(정렬, `:141`) → 초별 행 수 `bincount` → `ptr = cumsum`(`:142-144`). 그룹이 `sec`, `price` 오름차순이라 CSR 조건 충족.
5. `lo/hi` = 초별 체결가 min/max(`:145-148`).
- 엣지:
  - `price` 가 nan 인 틱은 `groupby` 키 nan 이라 기본 `dropna=True` 로 CSR 에서 빠지고, `lo/hi` 에서도 무시된다. 그 틱의 수량은 사라진다.
  - `volume` nan 은 합에서 0 취급(pandas `sum` skipna).
  - `side` 가 ±1 이 아닌 값(예 2, −3)도 부호로만 분류된다.
  - 가격은 float 그룹 키 — 같은 가격이 부동소수로 다르게 표현되면 다른 행이 된다(정수 원 가격이면 문제 없음).
- 복잡도 O(T log T)(그룹 정렬).

## 4. 데이터 흐름 명세

```
quotes DataFrame (ts 정렬): ts, bid1..L, bidqty1..L, ask1..L, askqty1..L
   │ 초 격자[0, n) ; 유효(bid1>0 & ask1>0) ; 0 이하 가격 단계 → nan
   │ 같은 초 마지막 ; 직전 유효 스냅샷 전방채움
   ▼
BookGrid: bid_px/bid_qty/ask_px/ask_qty  f64[n=22800, L=10]

ticks DataFrame: ts, price, volume, side(+1 매수주도 / −1 매도주도 / 0·nan 모름)
   │ 초 격자 ; (sec, price) 합 ; side≥0 → buy_vol, side≤0 → sell_vol
   ▼
LevelTrades: ptr i64[n+1], price/buy_vol/sell_vol f64[m], lo/hi f64[n]

BookGrid + LevelTrades ─> queue.simulate_limit_orders(side, price, qty, place_secs, book, trades, …)
```

## 5. 상태·동시성·I/O

상태·I/O 없음. 반환 dataclass 는 frozen 이지만 내부 배열은 쓰기 가능.

## 6. 불변 조건과 계약

- 스냅샷 = 그 초 끝의 호가창, 초 안 순서는 모델링하지 않는다(`book.py:3-5`, guide `docs/guide.md:208`).
- `BookGrid` 의 유효성 기준(`bid1>0 & ask1>0`)은 `grid.aggregate_seconds` 와 같다(`:68`).
- CSR: `ptr[0] == 0`, `ptr[-1] == m`, 각 초 구간 가격 오름차순.

## 7. 리뷰 소견

1. [Low] 무효 스냅샷 초의 호가창 처리 — `book.py:83-85,92-96`. 한쪽 1호가가 0 인 스냅샷(상·하한가에서 반대편 잔량이 비는 경우)은 버려지고 그 초는
   직전 정상 호가창으로 채워진다. 대기열 시뮬레이터는 실제로는 없는 반대편 호가를 보게 된다. `aggregate_seconds` 는 같은 상황에서 그 초 틱의
   best 값을 쓰므로 두 모듈의 "그 초 1호가"가 다를 수 있다. 수치 동일성 때문에 기본 동작은 유지하고, 무효 초를 표시하는 `valid` 마스크(bool[n])
   를 `BookGrid` 에 **추가 필드**로 내 시뮬레이터가 선택적으로 쓰게 하는 것을 제안.
2. [Info] 정렬 전제 미검증 — `book.py:66,91`. "같은 초 마지막 스냅샷"은 입력이 ts 정렬일 때만 의미가 있다. 검사 없음.
3. [Info] nan 가격 체결 수량 소실 — `book.py:141`. `groupby` 기본 `dropna=True` 로 nan 가격 틱이 CSR 에서 빠진다. 데이터 층이 nan 가격을 내지
   않는다면 무해. `dropna` 를 명시해 의도를 드러내는 것을 제안.

## 8. 테스트 커버리지

- `tests/backtest/lob/test_lob_queue.py:218-247` — `build_book_grid(levels=2)`: 첫 스냅샷 전 nan, 같은 초 마지막 스냅샷, 전방채움, 가격 0 단계 nan;
  `build_level_trades`: `ptr`, 가격 오름차순, side 별 수량, `lo/hi`.
- 간접: 같은 파일의 대기열 모델 테스트, `test_lob_numba_parity.py:36-49`(`_random_market` 으로 만든 book/trades 위 numba/폴백 대조).
- 미검증: 무효 스냅샷만 있는 초, 빈 quotes, nan 가격·side 틱, NaT.
