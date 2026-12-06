# `src/krx_quant_core/backtest/drift.py` — 심층 리뷰

> 기준 커밋 c25c58d · 139줄 · 일중·야간 수익 분해와 버킷별 드리프트 요약(평균·음수 월 비율·HAC t)

## 1. 역할과 위치

scalp-it 101번 §1 의 질문 "이 유니버스의 일중은 구조적으로 음수인가"에 답하는 순수 함수 모음이다(`drift.py:1-10`). 한국 주식 수익은 대부분 야간
(전일 종가→시가)에 나고 일중(시가→종가)은 잃는 구간이며, 손실이 거래대금 순위에 비례한다(전일 거래대금 상위 300 의 일중은 121개월 중 120개월
음수, −28bp/일). 롱 일중 전략은 그 역풍 위에 서므로 전략 전에 드리프트부터 잰다. 우위 판정 축 3번(guide `docs/guide.md:230-233`).

판정하지 않는다 — 숫자만(CLAUDE.md). 버킷 열은 호출부가 **전일 정보**로 만들어야 한다(당일 값이면 look-ahead).

사용처: `backtest/__init__.py:14` 재수출. 의존: `stats.metrics.newey_west_t`(`drift.py:20`). 테스트 `tests/backtest/test_drift.py`,
`tests/test_vectorize_parity.py:36-47,90-110`(`rank_buckets` 원본 대조).

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `intraday_overnight` | `(frame, *, open_col="open", close_col="close", prev_close_col="prev_close", code_col="code", date_col="date")` | 복사본 DataFrame + `intraday_bp`, `overnight_bp`, `close_to_close_bp` (+ `prev_close`) | `KeyError`(열 없음) | |
| `drift_summary` | `(frame, value="intraday_bp", *, by=None, date_col="date", hac_lag=5)` | DataFrame(행=버킷 또는 `"all"`) | `KeyError` | |
| `rank_buckets` | `(frame, value, *, date_col="date", n=4, labels=None, ascending=False)` | `Series` float64 버킷(0=가장 큰 쪽) 또는 라벨 | `ValueError`(labels 길이) | |
| `_one` | `(group, value, date_col, hac_lag) -> dict` | 사적 | | |

`__all__`(`drift.py:22`) 3개, `backtest` 재수출 O.

## 3. 함수·클래스별 상세

### `intraday_overnight(frame, ...)` — `drift.py:25-58`

1. `frame.copy()`(`:39`) — 원본 불변.
2. `prev_close` 열이 없으면 `(code, date)` 로 안정 정렬 후 종목별 `close.shift(1)`(`:40-42`). 종목 첫 행은 nan. **이 경우 반환 프레임의 행 순서가 정렬된
   순서로 바뀐다**(인덱스는 보존). `prev_close` 가 있으면 입력 순서 그대로.
3. `o, c, pc` 를 float 배열로(`:43-45`).
4. 경고 억제 하에(`:46`) `intra = (c/o − 1)·1e4`, `over = (o/pc − 1)·1e4`, `cc = (c/pc − 1)·1e4`(`:47-49`).
5. 마스크: `o > 0` 이 아니면 `intra`·`over` nan, `pc > 0` 이 아니면 `over`·`cc` nan(`:50-54`).
6. 세 열을 붙여 반환(`:55-58`).
- 엣지:
  - **`close` 는 마스크하지 않는다** — `c <= 0` 이면 `intra`, `cc` 가 유한한 큰 음수(예 `c = −10,000`, `o = 10,000` → −20,000bp). docstring(`:37`)도
    시가·전일 종가만 말한다. 키움 일봉 가격은 부호를 붙여 저장한다(`panels.py:6-7`, `data/daily.py:899-900` 의 `abs_prices`). abs 하지 않은 키움 원
    프레임을 넣으면 하락일의 시가가 음수라 그 날 `intra`/`over` 가 nan 으로 **조용히 빠지고**(상승·보합일만 남는 표본 편향), 종가만 음수인 행은
    터무니없는 값이 된다(소견 1).
  - 날짜 정렬에 `date` 가 문자열이면 사전식 — ISO 형식이면 같다.
  - `code` 가 nan 인 행은 `groupby` 에서 빠져 `prev_close` 가 nan.
- 복잡도 O(N log N)(정렬 시) / O(N).

### `_one(group, value, date_col, hac_lag)` — `drift.py:61-82`

1. 값을 float 로, nan 아닌 행만(`:62-64`). 비면 n=0 과 nan 들(`:65-67`).
2. 날짜 → `daily` = 날짜(자정 정규화)별 평균, 날짜순(`:68-69`) — 종목 간 공통 변동을 한 관측으로 접는다.
3. `monthly` = 월(Period M)별 평균(`:70`).
4. `len(daily) >= 3` 이면 `newey_west_t(daily, lag=min(hac_lag, len(daily) − 1))`(`:71-73`).
5. 반환: `mean_bp`(관측 전체 평균 — 날짜 가중이 아니라 관측 가중), `median_bp`, `n`, `n_days`, `n_months`, `neg_month_share = mean(monthly < 0)`, `t_hac`.
- 엣지:
  - `newey_west_t` 는 `n < lag + 2` 이면 nan 을 돌려준다(`stats/metrics.py:82-83`). 여기서 `lag = min(hac_lag, n_days − 1)` 이므로 `n_days ≤ hac_lag + 1`
    이면 `lag = n_days − 1` 이 되어 **항상** `n_days < n_days + 1` → nan. 즉 `len(daily) >= 3` 가드와 `min()` 클램프는 실제로 아무 효과가 없고,
    기본 `hac_lag=5` 에서 t 는 7일 이상일 때만 나온다(소견 2).
  - 날짜에 NaT 가 있으면 `daily`/`monthly` 그룹에서 빠지지만 `mean_bp`·`n` 에는 들어간다.
  - 값이 inf 면 `notna` 를 통과해 평균이 inf, `newey_west_t` 는 비유한값을 걸러 낸다(`stats/metrics.py:80`).
- 복잡도 O(N log N).

### `drift_summary(frame, value, *, by, date_col, hac_lag)` — `drift.py:85-109`

1. `by is None` → 전체 한 행, 인덱스 `["all"]`(`:99-100`).
2. 아니면 `groupby(keys, sort=True, observed=True, dropna=True)` 로 그룹마다 `_one`(`:101-106`). 키가 하나면 길이 1 튜플을 스칼라로 푼다.
3. `from_dict(orient="index")`, 인덱스 이름은 `by` 가 문자열일 때만(`:107-108`).
- 엣지: `by` 열이 nan 인 행은 빠진다(`dropna=True`). 결과 그룹이 하나도 없으면 열 없는 빈 DataFrame. 다중 키면 튜플 인덱스(이름 없음).
  `by=["bucket"]`(길이 1 리스트)도 인덱스 이름이 None.

### `rank_buckets(frame, value, *, date_col, n, labels, ascending)` — `drift.py:112-139`

1. 빈 프레임이면 빈 float Series(`:126-127`).
2. 날짜별 `rank(method="first", ascending=False)`(큰 값이 1위), 날짜별 비결측 개수 `k`(`:129-131`).
3. `b = floor((r − 1)·n / k)` 를 `[0, n−1]` 로 클립(`:132-133`), float64 로(`:134`, nullable 입력도 float64·nan).
4. `labels` 가 있으면 길이 검사 후 `{0: labels[0], …}` 로 매핑(`:135-138`).
- 의미: 0 = 가장 큰 쪽(기본). 버킷 크기는 `k` 가 `n` 으로 안 나눠지면 고르지 않고, `k < n` 이면 일부 버킷이 빈다.
- 엣지: 값 nan → 순위 nan → 버킷 nan(라벨 매핑 후 nan). 동점은 `method="first"` 라 **행 순서**로 갈린다 — `intraday_overnight` 가 정렬을 했는지에 따라
  같은 데이터의 버킷이 달라질 수 있다. 날짜 nan 행은 그룹에서 빠져 nan. `n <= 0` 은 검사 없음(`n=0` 이면 `clip(upper=−1)`).
- 복잡도 O(N log N).

## 4. 데이터 흐름 명세

```
일봉 긴 프레임: code, date, open, close, (prev_close), turnover_prev(전일 정보) ...   [가격은 abs 된 수준이어야 함]
  └─ intraday_overnight → + intraday_bp, overnight_bp, close_to_close_bp (bp, float64)
       └─ rank_buckets(frame, "turnover_prev", n) → bucket Series (float64, 0 = 큰 쪽)   [호출부가 열로 붙임]
            └─ drift_summary(frame, "intraday_bp", by="bucket")
                 └─ 버킷별: mean_bp, median_bp, n, n_days, n_months, neg_month_share, t_hac
                      (t_hac = Newey-West t on 날짜별 평균열, lag = min(hac_lag, n_days−1))
하류: 소비 레포 사전등록의 판정(이 모듈은 판정 키를 내지 않는다)
```

## 5. 상태·동시성·I/O

없음. `intraday_overnight` 는 복사본을 돌려준다.

## 6. 불변 조건과 계약

- 판정 없는 숫자만(`pass`/`fail` 키 없음).
- `rank_buckets` 는 이전 구현(`groupby.apply`)과 수치 동일 — `tests/test_vectorize_parity.py:90-110`.
- look-ahead 방지는 호출부 책임(버킷 열은 전일 정보).

## 7. 리뷰 소견

1. [Medium] 종가 ≤ 0 미마스크 + 키움 부호 가격 비처리 — `drift.py:47-54`. `open` 과 `prev_close` 는 `> 0` 마스크가 있지만 `close` 는 없다. abs 하지 않은
   키움 프레임(하락일 가격에 음수 부호)을 넣으면 하락일 행의 `intraday_bp`/`overnight_bp` 가 nan 으로 빠져 **하락일이 체계적으로 제외된 평균**이 나오고,
   `close` 만 음수인 행은 −20,000bp 수준의 값이 섞인다. 같은 레포의 `panels.py` 는 이 관례 때문에 abs 를 강제하는데 여기는 아무 처리도 경고도 없다.
   기존 출력 불변을 위해 기본은 유지하고, 제안: (a) `close` 도 `> 0` 마스크를 하는 옵션 `mask_close=False`, (b) 음수 가격이 하나라도 있으면
   `ValueError`/경고를 내는 `abs_prices` 키워드(기본 False), (c) docstring 에 "가격은 abs 된 수준" 전제 명시.
2. [Low] `t_hac` 가드가 무력 — `drift.py:72-73` + `stats/metrics.py:82-83`. `lag = min(hac_lag, n_days − 1)` 이면 `n_days ≤ hac_lag + 1` 에서 `newey_west_t` 가
   항상 nan 이다. 코드는 3일 이상이면 t 를 내려는 의도로 보이지만 기본 `hac_lag=5` 에서 3~6일 버킷은 전부 nan. 출력이 nan 이라 틀린 숫자는 아니다.
   제안: 의도가 "lag 를 줄여서라도 t 를 낸다" 라면 `lag=min(hac_lag, n_days − 2)` — 단, 기존 nan 이던 칸이 숫자로 바뀌므로 새 옵션으로. 의도가 아니면
   `len(daily) >= hac_lag + 2` 로 가드를 고쳐 코드와 동작을 일치(출력 불변).
3. [Low] 반환 행 순서가 `prev_close` 유무에 따라 다르다 — `drift.py:40-42`. 열이 없으면 정렬된 순서, 있으면 입력 순서. 인덱스로 정렬해 쓰면 무해하지만,
   그 뒤 `rank_buckets`(`method="first"`)의 동점 처리가 행 순서에 의존하므로 같은 데이터로 두 경로가 다른 버킷을 낼 수 있다. 제안: docstring 에 명시하거나
   끝에 `out = out.loc[frame.index]` 로 입력 순서 복원(출력 행 순서 변경 — 값은 동일).
4. [Info] `mean_bp` 는 관측 가중, `t_hac` 은 날짜 가중 — `drift.py:69,75`. 종목 수가 날마다 크게 다르면 두 통계가 다른 모집단을 본다. docstring 에 적혀 있지
   않다.

## 8. 테스트 커버리지

- `tests/backtest/test_drift.py`
  - `:28-43` 세 수익 정의, `prev_close` shift, 시가 0 → nan, 원본 불변.
  - `:46-50` 주어진 `prev_close` 사용.
  - `:53-68` 전체/버킷 요약, `n_months`, `neg_month_share` 범위, `t_hac < 0`, 버킷 합 = 전체 n.
  - `:71-74` 빈 그룹.
  - `:77-88` `rank_buckets` 날짜별·nan·라벨·길이 오류.
- `tests/test_vectorize_parity.py:90-110` — `rank_buckets` 이전 구현 대조, nullable all-NA 입력.
- 미검증: 음수 종가, `hac_lag` 경계(3~6일), 다중 키 `by`, 동점 순서 의존.
