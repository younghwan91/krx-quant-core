# `src/krx_quant_core/backtest/panels.py` — 심층 리뷰

> 기준 커밋 c25c58d · 60줄 · 긴(long) 가격 프레임 → `code × date` 패널 변환 헬퍼(키움 부호 가격 abs 관례 포함)

## 1. 역할과 위치

swing-it `engine/panels.py` 에서 시장 공통인 것만 수치 동일로 옮겼다(`panels.py:1-11`). 키움은 종가를 **부호 붙여**(부호 = 등락 방향) 저장하므로
피벗할 때 `abs()` 로 가격 수준을 되찾는다 — 이 관례를 레포마다 따로 기억하지 않게 한 곳에 둔다. 옮기지 않은 것: PEAD 전용 `yoy_panels`·
`resolve_signal`, 세션 전역 캐시(`PanelCache`·`price_arrays` — 소비자 프로세스가 소유).

사용처: `backtest/__init__.py:18` 재수출. `crosssectional` 의 입력 패널을 만드는 쪽(`crosssectional.py:7-8` docstring). `data/daily.py:899-900`
docstring 이 `panel_pivot` 과 같은 abs 관례를 따른다고 적는다(코드 의존은 없음). 테스트 `tests/backtest/test_backtest_panels.py`,
`tests/test_vectorize_parity.py`.

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `panel_pivot` | `(prices: DataFrame, value: str)` | `DataFrame`(index=code, columns=date) abs | `KeyError`(열 없음) | |
| `forward_returns` | `(df, base_date: str, eval_date: str)` | `Series` 이름 `fwd_ret` | `KeyError`(날짜 열 없음) | |
| `lookup_panel` | `(panel, value, codes, dates)` | `ndarray` float (len(codes), len(dates)) | `KeyError` | abs 안 함 |
| `adv_panel` | `(prices, *, window=20)` | 긴 `DataFrame[code, date, adv]` | `KeyError` | |

`__all__`(`panels.py:18`) 4개, `backtest` 재수출 O.

## 3. 함수·클래스별 상세

### `panel_pivot(prices, value)` — `panels.py:21-23`

`pivot_table(index="code", columns="date", values=value, aggfunc="first").abs()`.
- `aggfunc="first"`: 같은 `(code, date)` 중복이면 그룹의 첫 **비결측** 값(pandas `first` 는 nan 을 건너뛴다).
- `pivot_table` 기본 `dropna=True` 라 **모든 값이 nan 인 날짜 열은 패널에서 사라진다** — 위치 기반으로 열을 쓰는 하류(`crosssectional` 의 `dates`)는
  날짜 목록을 패널 열에서 다시 받아야 한다.
- 값 열이 숫자가 아니면 `abs` 에서 `TypeError`.
- 복잡도 O(N log N)(그룹·정렬).

### `forward_returns(df, base_date, eval_date)` — `panels.py:26-32`

`close` 를 code×date 로 피벗·abs 후 `piv[eval]/piv[base] − 1`, 이름 `fwd_ret`(`:31-32`).
- `base_date`/`eval_date` 는 **열 라벨과 같은 타입**이어야 한다(타입 힌트는 `str` 이지만 `date` 열이 datetime 이면 Timestamp 가 필요). 없으면 `KeyError`.
- 0 가격 → inf, nan → nan.

### `lookup_panel(panel, value, codes, dates)` — `panels.py:35-40`

긴 프레임 → 피벗 → `reindex(index=codes, columns=dates)` → float ndarray. 없는 칸 nan, **abs 하지 않는다**(시그널·나이 같은 비가격 값용).
`to_numpy(float)` 라 숫자 아닌 값이 있으면 오류.

### `adv_panel(prices, *, window=20)` — `panels.py:43-60`

1. `code, date, trade_value` 복사, `trade_value` abs(`:48-49`).
2. `(code, date)` 정렬(`:50`, 여러 키 정렬은 pandas 에서 안정 정렬), 인덱스 리셋(`:52`).
3. `groupby("code", sort=False).rolling(window, min_periods=window).mean()` → 그룹 레벨 제거 → 원래 행 위치로 `reindex`(`:53-59`). 주석(`:51`)대로
   원본 `transform` 처럼 위치로 맞춘다 — 인덱스 중복이나 code 가 nan 인 행도 원본과 같게(nan 키 그룹은 `groupby` 가 버려 `reindex` 에서 nan).
4. `adv` nan 행 제거 후 `code, date, adv` 반환(`:60`).
- 의미: **당일 포함** 직전 `window` 행 평균(as-of 당일, docstring `:44`). `crosssectional._trailing_adv`(당일 제외)와 정의가 다르다.
- `window` 개의 **행** 기준이다 — 거래일 결측(정지일)이 있으면 달력상 더 긴 기간이 된다. 창 안 nan 이 하나라도 있으면 `min_periods` 미달로 nan.
- `window <= 0` 이면 pandas `rolling` 이 `ValueError`.
- 복잡도 O(N log N).

## 4. 데이터 흐름 명세

```
긴 일봉 프레임: code(str), date, close(부호 있음), trade_value(부호 있을 수 있음), ...
  ├─ panel_pivot(value)        → DataFrame[code × date] |값|     → .to_numpy() → crosssectional 의 close/trade_value 패널
  ├─ forward_returns(base,eval) → Series fwd_ret (code 인덱스)
  ├─ lookup_panel(value, codes, dates) → ndarray[len(codes) × len(dates)] (abs 없음)  → signal/age 패널
  └─ adv_panel(window)          → 긴 DataFrame[code, date, adv] (당일 포함 평균, 첫 window−1 행 제외)
```

## 5. 상태·동시성·I/O

없음. 입력 프레임을 바꾸지 않는다(`adv_panel` 은 `copy()`, 나머지는 새 객체 반환).

## 6. 불변 조건과 계약

- swing-it 원본과 수치 동일(`adv_panel` 은 원본 구현과 `check_exact=True` 대조, `tests/test_vectorize_parity.py:113-128`).
- 가격·거래대금은 abs, 비가격 조회(`lookup_panel`)는 abs 하지 않는다.

## 7. 리뷰 소견

1. [Low] 전부 nan 인 날짜 열의 소실 — `panels.py:23,31`. `pivot_table` 기본 `dropna=True` 로 그 날짜 열이 빠져, 같은 `dates` 목록으로 만든 다른 패널
   (`lookup_panel` 은 `reindex` 로 열을 되살린다)과 열 수가 달라질 수 있다. `crosssectional` 은 열 위치로 날짜를 다루므로 패널 간 열 정렬이 어긋나면
   조용히 다른 날의 값을 짝짓는다. 제안: 호출부에서 공통 `dates` 로 `reindex(columns=dates)` 하라는 경고를 docstring 에 추가(기본 동작 유지).
2. [Info] `adv_panel`(당일 포함)과 `crosssectional._trailing_adv`(당일 제외)의 정의 차이 — `panels.py:44` vs `crosssectional.py:40-45`. 이름이 비슷해
   섞어 쓰면 look-ahead 가 생긴다(당일 거래대금으로 당일 유니버스 결정). 둘 다 docstring 에 적혀 있으나 서로를 참조하지 않는다.
3. [Info] `forward_returns` 의 날짜 인자 타입 힌트 — `panels.py:26`. `str` 로 적혀 있지만 실제로는 열 라벨과 같은 타입이어야 한다.

## 8. 테스트 커버리지

- `tests/backtest/test_backtest_panels.py`: `:22` 피벗 abs·모양, `:29` `lookup_panel` reindex, `:40` `adv_panel` 후행 평균, `:48` `forward_returns` abs 종가.
- `tests/test_vectorize_parity.py:49,113-128` — `adv_panel` 원본(`transform`) 구현과 정확 대조.
- 미검증: 전부 nan 날짜 열, `(code, date)` 중복의 `first` 의미, 결측 거래일이 있는 `adv` 창.
