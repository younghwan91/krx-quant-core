# `src/krx_quant_core/data/risk_inputs.py` — 심층 리뷰

> 기준 커밋 c25c58d · 564줄 · 위험모델 입력(수익률·시총·ADV·업종·TTM 순이익·시장수익률)을 "그 시점에 알던 값"으로 만든 code×date 패널과 스타일 원천 패널(size·beta·momentum·resid_vol·liquidity·value).

## 1. 역할과 위치

- **층**: `data` 패키지에서 가장 상위의 로더다. `daily.load_daily_bars`·`daily_panel` 위에 `db.fetch_frame` 으로 여러 표를 더 읽어 `risk.factor_model` 이 받는 `code × date` 입력을 만든다(`risk_inputs.py:1-5`).
- **시점 규약**(`:4-5`, `:7-21`): 날짜 t 열은 t 장 마감까지 알 수 있던 정보만 쓴다. 노출을 전일 마감 기준(`X[:, t-1]`)으로 쓰는 것은 소비자 몫이다.
- **애프터마켓 가드**(`:23-24`, `:340-344`): `end ≥ 2026-09-14` 면 거부한다. 정규장 보정 경로를 아직 쓰지 않는다.
- **누가 import 하나**:
  - `scripts/validate_risk_model.py:25` — `STYLE_NAMES, load_risk_inputs, style_panels`(`:63` 에서 `load_risk_inputs("2019-01-02", END)`).
  - `tests/data/test_risk_inputs.py:11`.
  - `data/__init__.py` 는 이 모듈을 import 하지 않는다. 패키지 import 비용과 의존을 늘리지 않으려는 것으로, 서브모듈 경로로만 쓴다.
  - src 안의 `risk/factor_model.py` 는 이 모듈을 import 하지 않는다(배열만 받는다). `cap_src` 를 쓰는 곳도 src 에 없다(grep).

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `STYLE_NAMES` | `tuple[str, ...]` | `("size","beta","momentum","resid_vol","liquidity","value")` | — | `:52` |
| `CAP_SOURCES` | `tuple[str, ...]` | `("daily_bars_raw","supply_demand","daily_bars_adjusted")` | — | `cap_src` 0·1·2, −1 = 없음(`:54`) |
| `SHARE_EVENT_KINDS` | `tuple[str, ...]` | `("split","reverse_split","rights_ex","capital_reduction")` | — | `:57` |
| `SHARES_BASES` | `tuple[str, ...]` | `("knowledge_date","first_public")` | — | `:60` |
| `MERGER_GAP_MIN_RATIO` | `float` | `1.2` | — | `:64` |
| `RiskInputs` | `@dataclass(frozen)` 11필드 | — | — | `:81-103` |
| `RiskInputs.sector_at` | `(t) -> NDArray[object]` | `sector[:, t]` | `IndexError` | `:102-103` |
| `load_risk_inputs` | `(start, end, *, conn=None, warmup_days=400, shares_basis="knowledge_date") -> RiskInputs` | 패널 묶음 | `ValueError`(basis·애프터마켓), `AssertionError`(생존편향), DB 예외 | `:320-352` |
| `style_panels` | `(x: RiskInputs) -> dict[str, NDArray]` | 표준화 전 스타일 6개 | — | `:505-516` |
| 창 상수 | `BETA_WINDOW=252, BETA_HALF_LIFE=63, BETA_MIN_OBS=126, MOM_LONG=252, MOM_SKIP=21, RESID_WINDOW=63, ADV_WINDOW=20, LIQ_WINDOWS, WARMUP_DAYS=400, MARKET_INDEX="001"` | — | — | `__all__` 밖(`:67-78`) |

## 3. 함수·클래스별 상세

### 3.1 `RiskInputs` (`:81-103`)

모두 `(n_codes, n_dates)` 배열이고 금액은 원이다.

| 필드 | 의미 |
|---|---|
| `codes` | `<U6` |
| `dates` | `DatetimeIndex`, warmup 포함 |
| `ret` | 종가 대 종가 수익률, 첫 날·결측은 NaN |
| `close` | 수정 종가 |
| `cap` | 원 종가 × as-of 주식수 |
| `cap_src` | int8, `CAP_SOURCES` 색인 또는 −1 |
| `adv_value` | 20일 평균 거래대금 |
| `trade_value` | 일 거래대금(원) |
| `sector` | object, WICS 섹터 코드 또는 None |
| `market_ret` | `(n_dates,)` KOSPI 일수익률 |
| `ttm_netinc` | TTM 순이익 |

frozen 이지만 배열은 변경할 수 있다.

### 3.2 `_day(d)` (`:106-107`)

`pd.Timestamp(d).date()`. `daily._as_day` 와 달리 `"20210104"` 같은 형식도 받는다. tz 가 있는 Timestamp 는 그 시간대의 날짜가 된다.

### 3.3 `_equity_codes(conn)` (`:110-117`)

`SELECT code FROM stocks UNION SELECT code FROM delisted_stocks UNION SELECT code FROM kind_delistings` 전체를 `set[str]` 로 돌려준다. `daily._equity_codes(conn, codes)` 와 이름이 같지만 시그니처가 다르다(코드 목록을 받지 않는다). ETF·ETN 을 빼는 데 쓴다.

### 3.4 `_pivot(frame, value, codes, dates)` (`:120-130`)

NaN 패널에 `(code, date)` 위치로 값을 흩뿌린다. 패널에 없는 코드·날짜는 버린다(`ok` 마스크). `(code,date)` 가 중복이면 numpy 팬시 대입 규칙상 마지막 값이 남는다. O(rows).

### 3.5 `_avail_index(dates, known)` (`:133-135`)

`dates.searchsorted(known, side="right")` 로 "알게 된 날보다 **엄격히 뒤**인 첫 거래일 행"을 구한다. 알게 된 날이 거래일이면 그다음 거래일이다. 공시 당일 장중 정보를 쓰지 않는 보수적 규약이다. 값이 `len(dates)` 면 창 밖이다.

### 3.6 `_asof_shares(sh, codes, dates)` (`:138-169`)

- **목적**: 상장주식수 as-of 패널과, 각 칸이 쓰는 값의 기준일(`ref`, 1970-01-01 부터의 일 수, 없으면 `_NO_DAY`)을 만든다.
- **알고리즘**:
  1. `out`(NaN)과 `ref`(`_NO_DAY = iinfo(int64).min // 2`)를 만든다(`:146-147`). 입력이 비면 그대로 반환한다(`:148-149`).
  2. `a = _avail_index(knowledge_date)`, `d = date` 를 붙인다(`:150`). 창 밖(`a ≥ len(dates)`)은 버리고 `(code, a, d, knowledge_date)` 로 stable 정렬한다(`:151`).
  3. 코드별로 행을 순서대로 본다(`:153-168`). `d ≥ best_d` 일 때만 `out[i, a:] = v`, `ref[i, a:] = days(d)` 로 덮는다. 옛 기준일의 늦은 정정은 더 최신 기준일 값을 덮지 않고, 같은 기준일 정정은 덮는다(`:164`).
- **엣지**:
  - `a = 0` 은 창 시작 전에 이미 알려진 값으로, 처음부터 쓴다.
  - `shares_outstanding` 이 NULL(NaN)인 행도 걸러지지 않아 그 뒤 칸을 NaN 으로 덮는다(§7 F-2).
  - `knowledge_date` 가 NaT 면 `searchsorted` 가 NaT 를 가장 큰 값으로 다뤄 창 밖으로 빠진다. 두 SQL 모두 NULL 을 걸러 실제로는 일어나지 않는다.
- **복잡도**: O(R log R + Σ 코드별 행 × T)(행마다 `a:` 슬라이스에 대입).

### 3.7 `_shares_sql(b, basis)` (`:172-199`)

- `knowledge_date`: `SELECT code, date, shares_outstanding, knowledge_date FROM shares_outstanding_history WHERE knowledge_date <= 'b'`. 도장이 없는 키움 행(NULL)은 빠지고, DART 도장은 **마지막 정정본** 접수일이라 늦다(독스트링 017670 사례).
- `first_public`: 본표에서 `coalesce(knowledge_date, date) <= b` 인 행과 `shares_original_filing(code, date, shares_original, first_public_date)` 에서 `first_public_date <= b` 인 행을 `UNION ALL` 한다. 원본 값은 첫 공시일부터, 정정 값은 정정일부터 쓴다.
- 그 밖은 `ValueError`(`:199`). 하한이 없어 `b` 이전의 모든 이력을 읽는다.

### 3.8 `_merger_gap_mask(ref, events, codes, dates, min_ratio=1.2)` (`:202-234`)

- **목적**: 큰 합병·인적분할 뒤, 사건 날 이후 기준일의 주식수가 아직 공개되지 않은 칸을 True 로 표시한다(그 칸의 시총을 비운다).
- **알고리즘**: `|log1p(upd_rt/100)| ≥ log(1.2)` 인 사건만 고른다(`:224-225`). 사건마다 `out[i] |= (day ≥ e) & (ref[i] < e)`(`:228-233`). 패널에 없는 코드는 건너뛴다.
- **엣지**: ±방향 모두 해당한다(`test_big_merger_either_direction`). 사건 날 이후 기준일 행이 공개되면 그날부터 False 가 된다. `first_public` 일 때만 쓰인다.
- **복잡도**: O(E·T).

### 3.9 `_days(d)` (`:237-238`)

`np.datetime64(d, "D")` 를 int64 일 수로 바꾼다.

### 3.10 `_roll_events(shares, ref, events, codes, dates)` (`:241-273`)

- **목적**: 주식수 기준일 뒤, t 까지 일어난 분할·병합·권리락·감자를 주식수에 반영한다.
- **알고리즘**: 코드별로 사건을 날짜순 정렬한다(`:263-267`). `cum = [0, cumsum(−log1p(upd_rt/100))]` 이다. 가격 계수 `1+upd_rt/100` 의 역수가 주식수 배수다(`:269`). `k_t = searchsorted(사건일, day, "right")`(t 이하 사건 수), `k_r = searchsorted(사건일, ref[i], "right")`(기준일 이하 사건 수)를 구해 `out[i] = shares[i] × exp(cum[k_t] − cum[k_r])`(`:270-272`).
- **엣지**:
  - 사건일 == 기준일이면 그 사건을 이미 반영된 것으로 본다(`side="right"`).
  - `ref = _NO_DAY` 칸은 `shares` 가 NaN 이라 결과도 NaN.
  - 합병(`merger`)은 제외한다. 가격 계수와 주식수 변화가 달라서다(017670 −82.75% vs ×3.04).
  - 유상 권리락은 이론가 기준이라 근사다(독스트링 `:255`).
  - `upd_rt ≤ −100` 은 SQL 에서 거른다(`:406`).
- **복잡도**: O(Σ 사건 코드 × T log E).

### 3.11 `_ttm_panel(earn, codes, dates)` (`:276-301`)·`_ttm(state)` (`:304-317`)

- `_ttm_panel`: `a = _avail_index(known)`(`known = GREATEST(avail_date, 정기보고서 최초 접수일)`). 창 밖은 버리고 `(code, a, known)` 로 정렬한다(`:283-284`). 코드별로 `state[(연, 분기)] = (netinc, netinc_prior)` 를 누적하고, 행마다 `out[i, a:] = _ttm(state)` 로 덮는다(`:290-300`). `period` 는 `per[:4]`, `per[-1]` 을 정수로 바꿀 수 있어야 하고, 아니면 그 행을 건너뛴다(`:295-298`).
- `_ttm`:
  1. 가장 최근 `(y, q)` 를 고른다(`:305`).
  2. Q4 면 연간 값(`:306-307`).
  3. 아니면 직전 연간(`(y−1, 4)`)이 없거나 NaN 이면 NaN(`:308-310`).
  4. 올해 1..q 분기 중 하나라도 없거나 NaN 이면 **직전 연간을 그대로** 낸다(`:312-315`).
  5. 아니면 `annual + Σ(당기 − 전년 동기)`(`:316-317`).
- **엣지**: 늦은 정정이 예전 분기를 다시 보고해도 `max(state)` 가 최신 분기를 유지하므로 TTM 이 다시 계산된다. 분기가 빠졌을 때 직전 연간으로 떨어지는 것은 의도된 동작이다(`test_ttm_rules`).

### 3.12 `load_risk_inputs(start, end, *, conn, warmup_days, shares_basis)` (`:320-352`)

basis 를 검증하고(DB 접촉 전), 애프터마켓 가드를 적용한다. `lo = start − warmup_days`(달력일, 기본 400 ≈ 270 거래일). 연결을 열거나 받아 `_load` 를 부르고, 직접 연 연결만 닫는다.

### 3.13 `_load(conn, lo, a, b, shares_basis)` (`:355-466`)

단계(모두 같은 연결):
1. `equities = _equity_codes(conn)`(`:358`).
2. `bars = load_daily_bars(lo, b, adjusted=True, conn=conn)` 를 부른다. **기본 디스크 캐시**를 쓴다(`:359`). 주식만 남기고 `code` 를 str 로 바꾼다(`:360-361`).
3. `panel = daily_panel(bars, ("close","trade_value"))`. abs 를 적용하고 float64 다(`:362`). `codes, dates, close`, `tv = trade_value × 1e6`(원)(`:363-365`).
4. `ret[:, 1:] = close[:,1:]/close[:,:-1] − 1`(`:367-368`). 전일이 NaN(거래정지)이면 재개일 수익률도 NaN 이 되고, 정지 구간 전체 수익률이 사라진다.
5. `adv = rolling(20, min_periods=10).mean()` 을 날짜축으로(`:369`).
6. 원 종가 후보 셋(`:371-393`):
   - `daily_bars_raw.close`, `abs(supply_demand.close)`(NOT NULL), 수정 종가를 차례로 본다.
   - 아직 비어 있고 유한하며 0보다 큰 칸만 채우고 `cap_src` 에 원천 번호를 적는다.
7. 주식수(`:395-401`): `_shares_sql` 결과를 `_asof_shares` 에 넣는다.
8. 사건(`:402-411`): `corporate_actions` 에서 `kind IN (SHARE_EVENT_KINDS) AND upd_rt <> 0 AND upd_rt > -100 AND date <= b` 를 읽어 `_roll_events` 에 넣는다.
9. `cap = px × shares`(`:412`). `first_public` 이면 합병 사건(`kind='merger'`)으로 `_merger_gap_mask` 칸을 NaN 으로 만든다(`:413-422`). `cap_src[~isfinite(cap)] = -1`(`:423`).
10. 업종(`:425-430`): `wics_membership(code, date, sector_cd)` 중 구간 `[lo, b]` 이고 NOT NULL 인 행을 `_sector_panel` 에 넣는다.
11. 시장(`:432-437`): `sector_index` 에서 `code='001'` 이고 구간 안인 `close` 를 `dates` 로 reindex 하고 `pct_change(fill_method=None)`.
12. 실적(`:439-451`): `earnings e LEFT JOIN (earnings_disclosures 중 kind='periodic' 의 (code, period) 별 min(rcept_dt)) p` 에서 `known = GREATEST(e.avail_date, p.per_dt) <= b` 인 행을 읽는다. `NULLIF(netinc,'NaN')` 으로 numeric NaN 을 NULL 로 바꾼다. 그다음 `_ttm_panel`.
13. `_assert_delisted(conn, codes, a, b)`(`:453`).
14. `RiskInputs` 를 만든다(`:454-466`).

### 3.14 `_sector_panel(wics, codes, dates)` (`:469-484`)

`pivot_table(index=date, columns=code, values=sector_cd, aggfunc="first")` 로 넓힌다(`:475`). 각 패널 날짜에서 `≤ 그 날짜` 인 마지막 스냅샷 위치를 `searchsorted(side="right") − 1` 로 구한다(`:478`). 스냅샷 날짜 당일부터 쓴다. 코드 축은 `codes` 로 reindex 하고, 스냅샷 이전 날짜(`pos < 0`)는 None 이다. NaN 은 None 으로 바꾼다(`:483`). 구간 `[lo, b]` 의 스냅샷만 읽으므로 창 머리에서는 첫 스냅샷 전까지 전 종목이 None 이다(§7 F-5).

### 3.15 `_assert_delisted(conn, codes, a, b)` (`:487-502`)

`delisted_stocks` 에서 `last_trade_date` 가 `YYYY-MM-DD` 형식이고 `[a, b]` 안인 코드 중 95% 이상이 패널에 있어야 한다. 아니면 `AssertionError`. v1 은 1개만 있어도 통과했다(독스트링). warmup 구간 `[lo, a)` 의 폐지 종목은 검사하지 않는다.

### 3.16 `style_panels(x)` (`:505-516`)

- `size = log(cap)`.
- `liquidity = _liquidity(trade_value, cap)`.
- `value = ttm / cap`.
- `momentum[:, t] = log close[t−21] − log close[t−252]`(t ≥ 252). 슬라이스 길이는 모두 `T−252` 이고, T < 252 면 둘 다 빈 슬라이스다.
- `beta, resid_vol = _beta_resid_vol(ret, market_ret)`.
- 모두 표준화 전이다. t 열은 t 마감까지의 정보만 쓴다.

### 3.17 `_beta_resid_vol(ret, mkt)` (`:519-553`)

- t = 252..T−1 마다 창 `[t−251, t]`(252일)를 잡는다. 가중치는 반감기 63일 지수가중(최신 1)이다.
- 관측 마스크 `ok`(종목·시장 모두 유한)를 쓴 가중 평균·공분산·분산으로 `b = cov/var` 를 구하고, `nobs < 126` 이면 NaN(`:527-543`).
- 잔차는 창의 마지막 63일에서 `r − b·m` 을 구하고, 평균을 뺀 표본표준편차(`cnt−1`)를 쓴다. `cnt < 31` 이면 NaN(`:544-552`). 절편은 평균 제거로 흡수된다.
- 열 251 은 계산하지 않는다(루프가 `BETA_WINDOW` 부터 시작).
- **복잡도**: O(T·N·252) 벡터 연산. 10년 × 2,500 종목이면 수십억 원소 연산이다.

### 3.18 `_liquidity(tv, cap)` (`:556-564`)

회전율 `tv/cap` 에 대해 창 (21, 0.35)·(63, 0.35)·(252, 0.30) 의 rolling 평균(min_periods = 창/2)을 구하고, `Σ wt · ln(21 × 평균)` 을 낸다. 한 창이라도 NaN 이면 NaN 이다. 평균이 0이면(거래대금 0 행만 있는 창) `−inf`(§7 F-4).

## 4. 데이터 흐름 명세

### 4.1 읽는 표·열(SQL 텍스트 기준)

| 표 | 열·조건 | 단계 |
|---|---|---|
| `stocks`, `delisted_stocks`, `kind_delistings` | `code` | 주식 집합 |
| `daily_bars_adjusted`(`load_daily_bars` 경유, 연도 캐시) | `code, date, close, trade_value(백만원)` | 수익률·수정 종가·거래대금 |
| `daily_bars_raw` | `code, date, close` · `date BETWEEN lo AND b` | 원 종가 1순위 |
| `supply_demand` | `code, date, abs(close)` · `close IS NOT NULL` | 원 종가 2순위 |
| `shares_outstanding_history` | `code, date, shares_outstanding, knowledge_date` | 주식수 |
| `shares_original_filing` | `code, date, shares_original, first_public_date` | `first_public` 만 |
| `corporate_actions` | `code, date, upd_rt` · `kind IN (...)` / `kind='merger'` | 주식수 굴리기·합병 공백 |
| `wics_membership` | `code, date, sector_cd` | 업종 |
| `sector_index` | `date, close` · `code='001'` | 시장수익률 |
| `earnings` | `code, period, avail_date, netinc, netinc_prior` | TTM |
| `earnings_disclosures` | `code, period, rcept_dt` · `kind='periodic'` | 공시 시점 |
| `delisted_stocks` | `code, last_trade_date`(텍스트) | 생존편향 가드 |

### 4.2 흐름도

```
load_risk_inputs(start,end)  [end < 2026-09-14]
  lo = start − 400d
  load_daily_bars(lo,end, adjusted) ─► $KQC_DATA/daily_bars_adjusted/v1/{YYYY} (지문 캐시)
     → 주식만 → daily_panel(close, trade_value) → codes, dates, close, tv(원)
     → ret, adv(20)
  px = first_valid(daily_bars_raw.close, |supply_demand.close|, adj close)  → cap_src 0/1/2
  shares = _asof_shares(shares SQL, next-trading-day 규약) → _roll_events(split 등, ref 뒤)
  cap = px × shares  [first_public: 큰 merger 뒤 ref<사건일 칸 NaN]
  sector = WICS 스냅샷 forward-fill
  market_ret = sector_index('001').pct_change
  ttm = _ttm_panel(earnings, known=GREATEST(avail, 첫 정기보고서) → 다음 거래일)
  _assert_delisted(≥95%)
  → RiskInputs ─► style_panels → {size, beta, momentum, resid_vol, liquidity, value}
```

- 이 모듈 자체는 캐시를 쓰지 않는다. 일봉만 `load_daily_bars` 의 기본 캐시(`store=None`)를 거치며, 그 결과 `$KQC_DATA` 에 연도 파일이 생긴다.

## 5. 상태·동시성·I/O

- **환경 변수**: 간접으로만 쓴다. `KR_QUANT_DB`·`KQC_ENV_FILE`(`conn=None` 일 때), `KQC_DATA`(일봉 캐시).
- **DB 연결**: 하나의 연결로 쿼리 약 10회와 `load_daily_bars` 연도별 지문을 실행한다. `conn` 을 넘기면 닫지 않고 트랜잭션도 끝내지 않는다. 각 쿼리는 서로 다른 스냅샷을 볼 수 있다(READ COMMITTED). 실행 중 ETL 이 돌면 표들이 서로 다른 시점일 수 있다.
- **SQL 안전성**: 값은 `sql_literal`. `kinds` 는 상수 튜플을 `'…'` 로 직접 감싸고(`:402`), `MARKET_INDEX` 도 상수를 직접 넣는다(`:433`). 둘 다 사용자 입력이 아니다.
- **메모리**: code×date float64 패널 9개 정도와 object 섹터 패널. 2019~2026(약 1,900일) × 약 3,000 종목이면 패널당 약 45MB.
- **결정성**: 정렬은 모두 `kind="stable"` 이거나 키가 완전하다. `_pivot` 의 중복 처리(마지막 값)만 입력 행 순서에 기댄다. `fetch_frame` SQL 들에 `ORDER BY` 가 없어 `(code,date)` 중복이 있으면 결과가 비결정적이다.

## 6. 불변 조건과 계약

1. 모든 패널은 `(len(codes), len(dates))` 이고, `market_ret` 은 `(len(dates),)` 다.
2. t 열은 t 마감까지 알 수 있던 정보만 쓴다. 공시·주식수·실적은 "알게 된 날 다음 거래일"부터, 업종은 스냅샷 당일부터, 가격은 t 종가다.
3. `cap_src ∈ {−1, 0, 1, 2}` 이고, `cap` 이 비유한이면 −1 이다.
4. 기본 `shares_basis="knowledge_date"` 출력은 옛 입력과 같다. 수치 동일성 계약 때문에 `first_public` 은 옵트인이다(`:333-335`).
5. 창 안 폐지 종목의 95% 이상이 패널에 있다. 아니면 예외.
6. `end < AFTERMARKET_START`.

## 7. 리뷰 소견

**F-1 [Low] 시총 마지막 대체원(수정 종가)이 시점 규약을 깨고, 소비 쪽이 `cap_src` 를 보지 않는다**
- 위치: `risk_inputs.py:388-393`, `:412`, `:423`.
- 문제: 원주가와 수급 종가가 모두 없으면 `daily_bars_adjusted.close`(이후 분할이 소급된 값)에 as-of 주식수를 곱한다. 그 뒤 분할이 있었다면 시총이 분할 배수만큼 틀린다. `cap_src=2` 로 표시하지만 `src/krx_quant_core/risk/` 어디에서도 `cap_src` 를 참조하지 않는다(grep). 따라서 `size`·`liquidity`·`value` 와 시총 가중에 그대로 들어간다. 독스트링 실측(2021, 원주가에 없는 248종목 중 205가 수급표 종가를 가진다)으로는 약 43종목이 이 경로를 탄다.
- 제안: 기본값은 유지한다(수치 동일성). `cap_fallback_adjusted=False` 옵션을 두거나, `style_panels` 에 `cap_src == 2` 칸을 NaN 으로 만드는 옵션을 추가한다. 독스트링에도 소비자가 걸러야 한다고 명시한다.

**F-2 [Low] 주식수 NULL 행이 앞선 유효 값을 NaN 으로 덮는다**
- 위치: `risk_inputs.py:158-168`, `_shares_sql:185-198`.
- 문제: SQL 이 `shares_outstanding IS NOT NULL` 을 걸지 않는다. NaN 행도 `d ≥ best_d` 면 `out[i, a:] = NaN` 으로 덮어 그 뒤 시총이 비고, 더 최신 행이 올 때까지 이어진다.
- 제안: SQL 에 `AND shares_outstanding IS NOT NULL`(그리고 `shares_original IS NOT NULL`)을 넣거나 루프에서 `np.isfinite(v)` 를 검사한다. 그런 행이 실제로 있으면 기본 출력이 바뀌므로 옵션으로 내거나 먼저 데이터를 확인한다.

**F-3 [Info] 실적 값은 현재 표 값이고, 시점은 첫 정기보고서 기준이다**
- 위치: `risk_inputs.py:439-450`.
- 문제: `known` 은 `min(rcept_dt)`(첫 공시)이지만 `netinc` 는 `earnings` 표의 현재 값이다. 표가 정정 뒤 값으로 덮어쓰는 구조라면 정정값이 원공시일로 소급된다(값의 미래 정보). 이 코드만으로는 표가 정정 이력을 어떻게 보관하는지 알 수 없다.
- 제안: 표 의미를 독스트링에 명시하고, 정정 이력 표가 있으면 `shares_original_filing` 처럼 `first_public` 류 옵션을 낸다.

**F-4 [Low] 거래대금 0만 있는 창에서 유동성이 `−inf` 가 된다**
- 위치: `risk_inputs.py:559-563`.
- 문제: 장기 거래정지인데 일봉 행이 `trade_value=0` 으로 있으면 rolling 평균이 0이고 `ln(0) = −inf` 다. `risk/factor_model.py:77`·`:197` 이 `isfinite` 로 걸러 추정에서는 빠지지만, `style_panels` 를 다른 용도(스크리닝·표준화 통계)로 쓰면 `−inf` 가 퍼진다.
- 제안: `m > 0` 이 아니면 NaN 으로 둔다(기본 출력이 바뀌므로 factor_model 경로에서 결과가 같은지 확인한 뒤 바꾼다).

**F-5 [Low] WICS 스냅샷을 구간 `[lo, b]` 안에서만 읽어 창 머리가 None 이 된다**
- 위치: `risk_inputs.py:427`, `:478-482`.
- 문제: `lo` 이전 마지막 스냅샷을 읽지 않는다. 첫 스냅샷 날짜 전까지(주간이면 최대 6일) 전 종목 섹터가 None 이다. warmup 안이라 보통 영향이 없지만, `warmup_days=0` 으로 부르면 시작 직후 며칠이 추정 유니버스에서 빠진다.
- 제안: `date <= b AND date >= (lo 이전 마지막 스냅샷)` 을 서브쿼리로 포함한다.

**F-6 [Info] 거래정지 구간 수익률이 사라진다**
- 위치: `risk_inputs.py:367-368`.
- 문제: `close[t−1]` 이 NaN 이면 재개일 `ret[t]` 가 NaN 이다. 정지 동안 누적된 가격 변화가 어느 날에도 배정되지 않아 베타·잔차변동성 추정에서 빠진다(위험 과소추정 쪽).
- 제안: 필요하면 "직전 유효 종가 대비" 수익률 옵션을 둔다.

**F-7 [Info] `period` 파싱이 `YYYYQk` 형식을 전제한다**
- 위치: `risk_inputs.py:295-298`.
- 문제: `int(per[:4]), int(per[-1])` 만 시도한다. `"202112"` 같은 다른 형식은 예외 없이 `(2021, 2)` 로 잘못 읽힌다.
- 제안: `re.fullmatch(r"(\d{4})Q([1-4])", per)` 로 검증한다.

**F-8 [Info] `_beta_resid_vol` 이 날짜마다 도는 Python 루프(회당 N×252 벡터 연산, 총 O(T·N·252))다**
- 위치: `risk_inputs.py:527-552`.
- 문제: 10년 × 2,500 종목이면 수 분이 걸릴 수 있다. guide.md 의 장중 무거운 작업 회피 원칙과 관련된다. 정확성 문제는 아니다.
- 제안: 필요하면 누적합 기반 지수가중 이동 모멘트로 O(T·N) 에 계산하고, 골든 대조 테스트를 함께 넣는다.

**F-9 [Info] 이 모듈은 `daily._equity_codes` 와 같은 이름의 다른 함수를 갖는다**
- 위치: `risk_inputs.py:110`, `daily.py:335`.
- 문제: 시그니처가 다르다(`(conn)` vs `(conn, codes)`). 읽는 사람이 헷갈릴 수 있다.

## 8. 테스트 커버리지

- `tests/data/test_risk_inputs.py`(DB 없이 순수 함수):
  - `_asof_shares`: 다음 거래일 규약, 옛 기준일 늦은 정정 무시, 원본→정정 덮기.
  - `_shares_sql` 두 basis SQL 문자열, 잘못된 basis 를 DB 전에 거부.
  - `_merger_gap_mask`: 큰 합병, 작은 합병, 양방향, 패널 밖 코드, 기준일이 이미 사건 뒤.
  - `_roll_events`: 기준일 전후 사건.
  - `_ttm` 규칙, `_ttm_panel` 다음 거래일, `_sector_panel` 주간 forward-fill.
  - `_beta_resid_vol`: 알려진 베타 복원과 미래 정보 없음.
  - `load_risk_inputs` 애프터마켓 거부.
- **테스트되지 않은 경로**:
  - `_load` 전체(실DB 필요): 원 종가 대체 순서와 `cap_src`, `_pivot`, `_equity_codes` 필터, 시장수익률 reindex, `_assert_delisted`.
  - `style_panels`·`_liquidity`(−inf 포함), 모멘텀 슬라이스 경계(T < 252, T = 252).
  - NULL 주식수 행, 잘못된 `period` 형식.
  - `scripts/validate_risk_model.py` 가 실DB 로 엔드투엔드 검증을 맡지만 CI 테스트가 아니다.
