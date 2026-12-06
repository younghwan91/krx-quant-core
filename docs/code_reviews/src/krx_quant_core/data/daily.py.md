# `src/krx_quant_core/data/daily.py` — 심층 리뷰

> 기준 커밋 c25c58d · 992줄 · 일봉(원본·수정주가) 연도별 지문 캐시 로더, 애프터마켓 오염 정규장 보정, 가격제한 기준가 산정, code×date 패널, 거래일 달력.

## 1. 역할과 위치

- **층**: `krx_quant_core.data` 의 일봉 담당. 아래로 `data.db`(접속·COPY·리터럴 검증), `data.store`(열 단위 mmap 캐시), `data.intraday`(정규장 분봉 경계 상수 `REGULAR_FIRST_BAR`·`REGULAR_LAST_BAR`, `TS_UNIT`, `_today_kst`), `market.calendar.TradingCalendar`, `market.session.REGULAR_CLOSE`(15:30), `market.ticks.tick_size_array` 를 쓴다(`daily.py:47-52`).
- **왜 있나**: 모듈 독스트링(`daily.py:1-31`) 기준으로 swing-it 은 `daily_bars_adjusted` 를 매번 `SELECT *` 로 580만 행 읽고 5~6번 피벗했고, daytrade-it·scalp-it 은 거래일을 005930 일봉이나 `ticks` 전 테이블 스캔으로 찾았다. 이 모듈이 (1) 연도별 지문 검증 캐시, (2) 한 번 피벗하는 방향 명시 패널, (3) 하루 한 번 DB 를 묻는 달력으로 이 셋을 대신한다. 2026-09-14 KRX 애프터마켓 도입 뒤로는 (4) 정규장 보정(`session="regular"`), (5) 가격제한 기준가(`base_price`)도 맡는다. guide.md "KRX 데이터 함정" 절이 이 기능들을 "main, 미릴리스 — 옵트인, 기본 출력 불변"으로 적고 있다.
- **누가 import 하나**(c25c58d 에서 grep):
  - `src/krx_quant_core/data/__init__.py:11-24` — 공개 이름 12개를 다시 내보낸다.
  - `src/krx_quant_core/data/risk_inputs.py:37` — `AFTERMARKET_START`, `TRADE_VALUE_UNIT`, `daily_panel`, `load_daily_bars`.
  - 테스트: `tests/data/test_data_layer.py`, `tests/data/test_data_review_fixes.py`, `tests/data/test_regular_session.py`, `tests/data/test_pg_integration.py`(옵트인). `scripts/` 에서는 `risk_inputs` 를 거쳐 간접으로 쓰인다(`scripts/validate_risk_model.py:25`).
  - src 의 다른 패키지(backtest·risk 등)는 이 모듈을 import 하지 않는다. 소비 레포가 PyPI 핀으로 쓴다.

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `DAILY_COLUMNS` | `tuple[str, ...]` | `("open","high","low","close","volume","trade_value")` | — | `daily.py:72` |
| `TRADE_VALUE_UNIT` | `int` | `1_000_000` | — | 일봉 `trade_value` 는 백만원(`daily.py:76`) |
| `AFTERMARKET_START` | `date` | `date(2026,9,14)` | — | `daily.py:79` |
| `REGULAR_FLAGS` | `tuple[str, ...]` | `("regular_ok","close_ok")` | — | `daily.py:83` |
| `BASE_CLOSE_FROM` | `tuple[str, ...]` | 원천 5개, 앞이 이긴다 | — | `daily.py:86-88` |
| `load_daily_bars` | `(start, end, *, adjusted=True, codes=None, conn=None, store=None, session="all")` | `pd.DataFrame` `code`(Categorical)·`date`(`datetime64[TS_UNIT]`)·`DAILY_COLUMNS`(float64)[·`regular_ok`·`close_ok`] | `TypeError`(codes 가 str), `ValueError`(session·start>end), `RuntimeError`/`ImportError`(접속), `KeyError`/`OSError`(캐시 파일 손상) | `daily.py:167-283` |
| `base_from_change` | `(close, flu_rt)` | `NDArray[float64]` 브로드캐스트 모양 | — (NaN 으로 표시) | `daily.py:289-317` |
| `regular_session_bars` | `(start, end, *, codes=None, conn=None)` | `pd.DataFrame` `code`·`date`·`DAILY_COLUMNS`·`last_ts` | `TypeError`, `ValueError` | 분봉 정규장 집계. 값은 원 가격 보장 없음(`daily.py:532-576`) |
| `base_price` | `(day, codes=None, *, conn=None, sources=BASE_CLOSE_FROM)` | `pd.DataFrame` `code`·`base`·`src`·`prev_date`·`adj` | `TypeError`, `ValueError`(알 수 없는 source) | `RuntimeWarning`(표 엇갈림)(`daily.py:601-732`) |
| `DailyPanel` | `@dataclass(frozen=True)(codes, dates, values)` | — | — | `daily.py:862-886` |
| `DailyPanel.array` | `(field)` | code×date 배열(내부 참조) | `KeyError` | `daily.py:870-872` |
| `DailyPanel.frame` | `(field, *, orient)` | `pd.DataFrame` | `ValueError`(orient), `KeyError` | `orient` 필수(`daily.py:874-882`) |
| `DailyPanel.nbytes` | property | `int` | — | `daily.py:884-886` |
| `daily_panel` | `(bars, fields=("close",), *, dtype=np.float64, abs_prices=True)` | `DailyPanel` | `ValueError`(code 결측), `KeyError`(열 없음) | `daily.py:889-933` |
| `trading_calendar` | `(*, start=date(2010,1,1), conn=None, store=None, today=None)` | `TradingCalendar` | 접속 예외 | 프로세스 memo + 디스크 캐시(`daily.py:948-992`) |

## 3. 함수·클래스별 상세

### 3.1 모듈 상수(`daily.py:69-109`)

- `_IDENTITY_GRIDS = (1000, 500, 100, 50, 10, 5, 1)`(`:92`) — 수급 항등식 기준가를 맞출 격자. 굵은 것부터 쓴다. 독스트링에 적힌 대로 호가단위 **표**가 아니다.
- `_IDENTITY_TOL_BP = 0.5 + 1e-4`(`:95`) — `flu_rt` 는 1bp 해상도로 반올림된 값이라 ±0.5bp 안에서 재현돼야 한다.
- `_TICK_REFORM = date(2023,1,25)`(`:97`) — 현행 호가표로 반올림해도 되는 첫날.
- `_SCALE_TOL = 0.002`(`:102`) — 원천 배율 맞춤 로그 허용 오차(≈0.2%).
- `_LIMIT_BAND = 0.30`(`:104`) — 하루 가격제한 폭.
- `_EQUITY_TABLES = ("stocks","delisted_stocks","kind_delistings")`(`:106`) — 이 셋 어디에도 없으면 ETF·ETN 으로 본다.
- `_PREV_LOOKBACK_DAYS = 40`(`:108`), `_VERSION = 1`(`:109`, ColumnStore 스키마 버전).

### 3.2 `_as_day(d)` (`daily.py:112-117`)

- **목적**: `date | datetime | str` 를 `date` 로 바꾼다.
- **알고리즘**: (1) `datetime` 이면 `.date()`(`:113-114`). `datetime` 이 `date` 의 하위 클래스라 이 순서가 맞다. (2) `date` 면 그대로(`:115-116`). (3) 나머지는 `str(d)[:10]` 를 `date.fromisoformat` 으로 읽는다(`:117`).
- **엣지**: `pd.Timestamp` 는 `datetime` 하위 클래스라 (1)로 간다. `"2026-10-07T09:00"` 처럼 앞 10자가 ISO 날짜면 받는다. 시간대 정보는 버린다(벽시계 날짜만 쓴다). `"20261007"` 는 `ValueError`.
- **복잡도**: O(1). 부수효과 없음.

### 3.3 `_with_conn(conn, fn)` (`daily.py:120-127`)

- **목적**: 호출자가 연결을 주지 않았으면 `connect()` 로 열고, `fn(c)` 를 부른 뒤 닫는다.
- **알고리즘**: `own = conn is None`(`:121`) → `c = connect()`(`:122`) → `try: return fn(c)` → `finally` 에서 `own` 일 때만 `c.close()`(`:125-127`).
- **엣지**: 호출자가 준 연결은 닫지 않고 commit/rollback 도 하지 않는다. psycopg·psycopg2 기본값(autocommit 꺼짐)에서는 SELECT 뒤로 트랜잭션이 열린 채 남는다(§7 F-9). 직접 연 연결은 `close()` 할 때 암묵 롤백된다.
- **부수효과**: DSN 해석(`resolve_dsn` — 환경 변수와 `.env` 파일을 읽는다), 연결을 연다.

### 3.4 `_fingerprint(conn, table, lo, hi)` (`daily.py:130-144`)

- **목적**: 연도 캐시가 아직 유효한지 판정할 지문 `[count, max(date), Σround(close×100), Σvolume]` 을 구한다.
- **SQL**(`:133-137`): `SELECT count(*), max(date), sum(CAST(round(close * 100) AS BIGINT)), sum(CAST(volume AS BIGINT)) FROM {table} WHERE date >= '{lo}' AND date <= '{hi}'`. `table` 은 `load_daily_bars` 가 고른 상수 두 개 중 하나이고, 날짜는 `sql_literal` 로 넣는다.
- **알고리즘**: COPY 가 아니라 커서로 실행한다(`:138-143`). `None` 은 0 으로 바꾸고, `max(date)` 는 `str()` 로 정규화한다(`:144`).
- **설계 근거**: 독스트링(`:131-132`)이 밝히듯 float 합은 PG 병렬 집계 순서에 따라 마지막 자리가 흔들려 캐시가 매번 무효가 됐다. 정수 합으로 바꿔 결정적으로 만들었다.
- **엣지**:
  - 빈 연도 → `[0, None, 0, 0]`. 이 값도 캐시된다.
  - `close` NULL 은 합에서 빠지므로 NULL↔값 변화는 합으로 드러난다.
  - **덮지 못하는 범위**: `open`·`high`·`low`·`trade_value` 만 바뀐 정정, 그리고 서로 상쇄되는 `close` 변화는 지문이 같게 나온다(§7 F-2).
  - 모듈 독스트링(`:9`)은 지문을 `(count, max(date), sum(close), sum(volume))` 로 적어 실제 구현(반올림 정수 합)과 표기가 조금 다르다.
- **복잡도**: 해당 연도 행을 서버에서 한 번 스캔한다(독스트링 기준 전 기간 합 0.7s).

### 3.5 `_fetch(conn, table, lo, hi)` (`daily.py:147-164`)

- **목적**: 한 연도(또는 캐시를 쓰지 않을 때는 요청 구간)의 일봉을 열 배열 dict 로 받는다.
- **SQL**(`:148-151`): `SELECT code, date, open, high, low, close, volume, trade_value FROM {table} WHERE date >= lo AND date <= hi ORDER BY code, date`.
- **알고리즘**:
  1. `fetch_frame` 을 dtypes `code: str`, 값 6열 `float64`, `date` 를 timestamp 로 해서 부른다(`:152-155`). Postgres 에서는 COPY CSV 로 받는다.
  2. `np.unique(code as "<U6", return_inverse=True)` 로 정렬된 고유 코드와 역색인을 얻는다(`:156`).
  3. `parts = {codes: <U6, code_idx: int32, date: datetime64[D]}` 에 값 6열을 float64 로 붙인다(`:157-163`).
- **출력 계약**: 행 순서는 SQL 의 `(code, date)` 정렬 그대로다. `code_idx` 는 `codes` 를 가리키는 색인이다.
- **엣지**: 결과가 0행이면 빈 배열들이 나오고, 캐시에는 `rows=0` 으로 저장된다. NULL 값은 NaN(`fetch_frame` 의 `na_values=[""]`). 7자 이상 코드는 `<U6` 로 잘려 다른 코드와 합쳐질 수 있다(실제 KRX 코드는 6자다).
- **복잡도**: 행 수 N 에 대해 O(N log N)(np.unique). 연도당 약 60만 행.

### 3.6 `load_daily_bars(...)` (`daily.py:167-283`)

- **목적**: `[start, end]` 일봉 긴 프레임을 연도별 지문 검증 캐시를 거쳐 돌려준다. `session="regular"` 를 주면 애프터마켓 오염을 보정한다.
- **입력 검증**(`:214-220`): `codes` 가 `str` 이면 `TypeError`. 문자 단위로 순회하는 사고를 막는다. `session` 은 `{"all","regular"}` 만 받는다. `a > b` 면 `ValueError`.
- **테이블 선택**(`:221`): `adjusted=True` → `daily_bars_adjusted`, 아니면 `daily_bars`. 독스트링(`:183-186`)이 경고하듯 `daily_bars` 도 원 종가가 아니다(이후 분할이 소급돼 있다).
- **캐시 선택**(`:222-228`): `store is False` → 캐시 없음. `None`·`True` → `ColumnStore(table, version=1)`(기본 루트 `$KQC_DATA`). ColumnStore 를 직접 주면 그것을 쓴다. 이때 데이터셋 이름은 호출자 몫이라 adjusted/raw 를 같은 store 에 섞으면 같은 연도 키를 두고 번갈아 덮어쓴다(지문이 달라 결과는 맞지만 매번 다시 받는다).
- **연도 루프 `run(c)`**(`:231-258`). 각 연도 `y ∈ [a.year, b.year]` 에 대해:
  1. 요청 구간과 연도를 교차해 `lo, hi` 를 구한다(`:234`).
  2. 캐시를 쓰지 않으면 `_fetch(c, table, lo, hi)` 로 요청 구간만 받는다(`:235-237`).
  3. 캐시를 쓰면 키는 `str(y)` 이고, 지문은 **연도 전체** `[y-01-01, y-12-31]` 로 구한다(`:238-240`).
  4. `meta = cache.meta(key) or {}`(`:241`).
  5. 필요한 열 `want + codes` 가 다 있고 지문이 같으면 캐시를 쓴다(`:242-244`).
  6. 아니면 `cache.lock(key)`(flock)을 잡고 메타를 다시 읽는다(`:245-246`). **지문만** 다시 비교하고(`:247`), 다르면 `_fetch` 로 연도 전체를 받아 `replace=True, locked=True` 로 새 세대를 쓴다(`:248-254`). `codes` 는 길이가 달라 `aux` 로 가고, `info.fingerprint = fp` 가 붙는다.
  7. 캐시 읽기: `want`(`code_idx`·`date`·값 6열)는 mmap 으로, `codes` 는 힙으로 읽는다(`:255-256`). 두 번의 `cache.read` 가 각자 `meta.json` 을 따로 읽는다(§7 F-1).
- **결합**(`:260-280`):
  1. `_with_conn(conn, run)` 으로 연도별 parts 목록을 얻는다(`:260`).
  2. `allcodes` = 모든 연도 `codes` 의 합집합(정렬)(`:261`).
  3. 연도별 `code_idx` 를 `searchsorted(allcodes, p.codes)[code_idx]` 로 전역 색인 `gidx`(int64)로 옮긴다(`:262-264`).
  4. `dt` 를 이어 붙이고(`:265`) `keep = (dt ≥ a) & (dt ≤ b)` 를 만든다(`:266`). 연도 캐시는 연도 전체라 잘라내야 한다.
  5. `codes` 를 주었으면 `np.isin(allcodes, codes as <U6)[gidx]` 로 거른다(`:267-269`). `<U6` 변환이 긴 문자열을 조용히 자른다(§7 F-8).
  6. 합성 키 `(gidx << 20) | (days − days.min())` 를 stable argsort 해 `(code, date)` 순서로 맞춘다(`:271-272`). 날짜 오프셋이 2^20 일(약 2,870년)보다 작다는 전제다. 그 뒤 `keep` 로 거른다(`:273`).
  7. 남은 코드만 범주로 쓴다: `np.unique(gidx[order], return_inverse)` → `Categorical.from_codes(..., categories=allcodes[used])`(`:274-277`). 범주는 정렬돼 있다.
  8. `date` 는 `datetime64[TS_UNIT]`(pandas 3 이면 `us`, 2 면 `ns`)로 바꾸고(`:278`), 값 열마다 연도 배열을 이어 붙여 `order` 로 고른다(`:279-280`). 이 단계에서 mmap 배열이 힙으로 복사된다. 연도 전체를 이어 붙인 뒤에 고르므로 하루만 요청해도 그 연도 전체 열이 잠깐 힙에 올라온다.
- **session 분기**(`:281-283`): `"all"` 은 그대로 반환한다. `"regular"` 는 **새 연결**로 `_to_regular(c, out, a, b, restrict=codes is not None, raw_table=not adjusted)` 를 부른다. `conn=None` 이면 연결을 두 번 연다.
- **엣지 케이스**:
  - *빈 결과*: 연도마다 0행이어도 `np.concatenate` 는 빈 배열을 받는다. `days.min()` 은 `len(days)` 로 막아 두었다(`:272`). 빈 Categorical·float64 열 프레임이 나간다.
  - *캐시 없음*: 첫 호출에 연도마다 지문 쿼리, 잠금, 전체 `_fetch`, 쓰기를 한다.
  - *부분 캐시*: 연도 단위로 판단하므로 한 해만 바뀌면 그 해만 다시 받는다(`test_daily_years_partition_and_order` 가 확인).
  - *열 일부 누락*: `has` 가 거짓이고 지문이 같으면 잠금 안에서는 지문만 비교하므로(`:247`) 다시 받지 않는다. 그러면 `cache.read` 가 `FileNotFoundError` 를 낸다(§7 F-6).
  - *손상 파일*: `meta.json` 이 손상되면 `meta()` 가 `None` 을 돌려 다시 받고 스스로 복구된다. `.npy` 가 손상되면 `np.load` 예외가 그대로 올라가고 자동 복구 경로가 없다(store 리뷰 참조).
  - *NULL*: 값 열 NaN 이 그대로 나간다.
  - *거래정지일*: 테이블에 행이 없으면 프레임에도 행이 없다.
  - *권리락 기준가*: 이 함수는 기준가를 다루지 않는다. `base_price` 를 쓴다.
  - *오늘*: 일봉 캐시는 닫힌 날 제한이 없다. 오늘 행도 지문이 같으면 캐시에서 나간다. 지문이 매 호출 DB 를 보므로 정합성은 지문에 달려 있다.
- **복잡도**: DB 왕복은 연도 Y 개당 지문 쿼리 1회, 미스면 fetch 1회. 결합은 O(N log N)(argsort). 메모리는 요청에 걸린 연도 전체 × 8열.
- **부수효과**: `$KQC_DATA/{table}/v1/{YYYY}/` 아래 파일 쓰기, flock, DB 연결.

### 3.7 `base_from_change(close, flu_rt)` (`daily.py:289-317`)

- **목적**: 수급표 `(close, flu_rt)` 에서 **그날** 가격제한 기준가를 역산한다. 기준가는 보통 전일 정규장 종가이고, 기준가 재산정일에는 조정 기준가다.
- **입력**: 브로드캐스트 가능한 배열 둘. `flu_rt` 는 등락률(%)×100(bp). `close` 는 키움 부호 관례를 따르므로 절댓값을 쓴다.
- **알고리즘**:
  1. `c = |close|`, `r = flu_rt` 를 float64 로 브로드캐스트한다(`:305-307`). 출력은 NaN 으로 초기화한다(`:308`).
  2. `b0 = c / (1 + r/1e4)`(`:310`). `todo = isfinite(b0) & b0 > 0 & c > 0`(`:311`).
  3. 격자 `g` 를 굵은 것부터 돈다(`:312-316`). `v = round(b0/g)·g` 로 놓고 `|(c/v − 1)·1e4 − r| ≤ 0.5001` 이면 채택한다. 채택한 원소는 `todo` 에서 뺀다.
- **출력**: float64 배열. 재현되는 격자가 없거나 `c ≤ 0`, NaN, `r = −10000`(분모 0 → inf)이면 NaN.
- **엣지**:
  - 굵은 격자가 먼저 이긴다. 같은 0.5bp 창 안에 굵은 배수가 있으면 고가주에서는 그 값이 채택된다. 독스트링(`:302-303`)은 호가/가격이 1bp 보다 작은 종목(10만 원대 ETF 의 5원 호가, 개편 전 KOSDAQ 100만 원대의 100원 호가)에서 한 틱 어긋날 수 있다고 한계를 밝힌다.
  - 권리락일에는 조정 기준가가 나온다. 가격제한 계산에는 이 값이 맞다.
- **복잡도**: O(7n) 벡터 연산. 부수효과 없음.

### 3.8 `_round_tick(price, etf=False)` (`daily.py:323-332`)

- **목적**: 가격을 그 가격대의 **현행** 호가단위로 반올림한다. `_TICK_REFORM` 이후 날짜에만 써야 한다.
- **알고리즘**: 행마다 `etf` 이면 `tick_size_array(p, etf=True)`(ETF 밴드 `((2000,), (1,5))`), 아니면 주식 밴드를 쓴다(`kiwoom_client.tick_size` 정본). 결과는 `round(p/t)·t`(`:328-332`).
- **엣지**: `tick_size_array` 가 0 이하·NaN 에 NaN 을 주므로 결과도 NaN(`market/ticks.py:141,150`). `etf` 는 스칼라나 배열이 될 수 있고 `np.where` 로 둘 다 계산한다.
- **복잡도**: O(n log B). B 는 밴드 수.

### 3.9 `_equity_codes(conn, codes)` (`daily.py:335-348`)

- **목적**: 애프터마켓 대상인 주식 코드를 가린다. 나머지는 ETF·ETN 으로 본다.
- **SQL**(`:347`): `SELECT code FROM stocks WHERE code IN (...) UNION SELECT code FROM delisted_stocks WHERE ... UNION SELECT code FROM kind_delistings WHERE ...`. IN 목록은 `code_list(sorted(set(map(str, codes))))` 로 만들어 각 코드를 정규식으로 검증한다(`:343-346`).
- **엣지**: 빈 입력은 `set()` 을 돌려주고 DB 를 묻지 않는다(`:344-345`). 새로 상장했지만 아직 `stocks` 에 없는 주식은 ETF 로 잘못 분류된다. 독스트링(`:340-341`)이 인정하는 한계다. 6자 `[0-9A-Z]` 가 아닌 코드가 섞이면 `sql_literal` 이 `ValueError` 를 낸다.
- **복잡도**: 서버 쪽 IN 조회 3회. 전 종목이면 IN 리터럴이 수천 개다.

### 3.10 `_ca_events(conn, codes, after)` (`daily.py:351-378`)

- **목적**: `corporate_actions` 에서 `after` **초과** 날짜의 `upd_rt ≠ 0` 사건을 `{code: (dates[D], factors)}` 로 읽는다. 날짜순이다.
- **SQL**(`:361-368`): `SELECT code, date, upd_rt FROM corporate_actions WHERE date > 'after' AND upd_rt IS NOT NULL AND upd_rt <> 0 [AND code IN (...)] ORDER BY code, date`.
- **알고리즘**: 계수 `f = 1 + upd_rt/100` 을 만든다(`:373`). 같은 `(code, date)` 의 여러 행은 곱한다(`:374`). 코드별로 날짜 배열과 계수 배열을 묶는다(`:376-377`).
- **엣지**: `codes=[]` 면 즉시 `{}`(`:359-360`). `codes=None` 이면 전 종목 사건을 읽는다(과거 날짜라면 수년치). 상한이 없으므로 `after` 이후 **모든** 미래 사건이 들어온다. 소급 배율 후보를 만들 때는 이것이 의도된 동작이다.
- **복잡도**: 사건 수 E 에 대해 O(E log E)(groupby).

### 3.11 `_snap_retro(obs, codes, days, events)` (`daily.py:381-409`)

- **목적**: 관측 배율(분봉 첫 봉 시가 / 원주가 시가)을 "소급 없음(1)" 또는 "그날 **뒤** 사건 계수의 앞쪽부터 누적 곱" 가운데 가장 가까운 후보로 맞춘다. 맞는 후보가 없으면 NaN.
- **알고리즘**:
  1. `lr = log(obs)`. 0 이하·비유한 값은 NaN(`:390-393`).
  2. `|lr| ≤ 0.002` 이면 먼저 1.0 으로 둔다(`:396`).
  3. 유한한 각 행 `i` 에 대해 Python 루프를 돈다(`:397-408`). 그 코드의 사건 중 `ed > d[i]`(그날 뒤, 같은 날은 제외)만 고르고, 후보를 `[1, cumprod(later)]` 로 만든다. 로그 거리가 가장 작은 후보가 허용 오차 안이면 그 값, 아니면 NaN.
- **엣지**: 사건이 없는 코드는 2단계 결과를 유지한다(1.0 이거나 NaN). 그날 사건(`ed == d`)은 후보가 아니다. 그날 가격은 이미 새 기준이기 때문이다. 동률이면 `argmin` 이 첫 후보, 곧 1.0 을 고른다.
- **복잡도**: O(n·E_code) Python 루프. 전 종목을 `session="regular"` 로 몇 달 돌리면 루프 횟수가 사건 보유 행 수만큼 늘어난다.

### 3.12 `_unscale(value, scale, etf)` (`daily.py:412-440`)

- **목적**: 소급 배율 `scale` 이 곱해진 뒤 원 단위로 반올림된 값을 원 가격(호가 반올림)으로 되돌린다. 답이 유일할 때만 되돌린다.
- **알고리즘**:
  1. `out = x.copy()`. `scale` 이 비유한이면 NaN(`:424-426`). `scale == 1` 이면 값을 그대로 둔다.
  2. `todo`(유한하고 ≠1)에 대해 `v = _round_tick(x/s, etf)` 를 구한다. `tick` 은 **v 의 가격대** 호가단위다(`:431-432`).
  3. `slack = 0.5 + 1e-4·|x| + 1e-9`(`:433`). `fits(p) = |p·s − x| ≤ slack`(`:435-436`).
  4. `good = fits(v) & ~fits(v − tick) & ~fits(v + tick)`(`:438`). 이웃 틱이 재현되지 않을 때만 채택한다.
- **엣지**: 저가주(1원 호가) × 0.8 처럼 소급 값의 원 단위 반올림이 원 호가보다 거칠면 이웃도 맞으므로 NaN 이 된다(독스트링 009730 사례). 가격대 **경계 바로 위**의 `v` 에서는 아래 이웃을 `v − tick(v)` 로 잡는다. 아래 밴드의 실제 이웃 `v − tick(v−ε)` 은 검사하지 않는다(§7 F-3).
- **복잡도**: O(n).

### 3.13 `_midnight(d)` (`daily.py:443-444`)

`date` 를 같은 날 00:00 의 naive `datetime` 으로 바꾼다. `minute_bars.ts` 범위 리터럴에 쓴다.

### 3.14 `_prev_session(conn, day)` (`daily.py:447-480`)

- **목적**: `day` 의 직전 거래일을 구한다. 세 표(`daily_bars`·`supply_demand`·`minute_bars`) 각각의 `day` 전 마지막 날 중 가장 늦은 날이다.
- **SQL**(`:457-467`):
  - `SELECT max(date) FROM daily_bars WHERE date < 'day'`. 하한이 없다.
  - `SELECT max(date) FROM supply_demand WHERE date < 'day' AND date >= 'day-40'`
  - `SELECT max(ts) FROM minute_bars WHERE ts < 'day 00:00:00' AND ts >= 'day-40 00:00:00'`
- **알고리즘**: `_scalar_day` 로 세 값을 얻는다. 모두 `None` 이면 `None`(`:468-470`). `prev = max(seen)`(`:471`). `prev` 보다 이른 표가 있으면 `RuntimeWarning` 을 낸다(`stacklevel=5`)(`:472-479`).
- **엣지**: 세 표가 모두 하루 늦으면 이틀 전이 조용히 직전 거래일이 된다(독스트링이 인정). `minute_bars.ts` 는 KST 벽시계 naive timestamp 라는 전제다(intraday 독스트링 "tz 없음 — DB 와 같은 KST 벽시계"). `str(max(ts))[:10]` 로 날짜를 얻는다. `day` 가 미래(장 전 오늘 포함)면 적재된 마지막 날이 나온다.
- **부수효과**: 경고.

### 3.15 `_SESSION_SQL`·`_SESSION_COLUMNS` (`daily.py:486-494`)

분봉 하루 정규장 집계 SQL 이다. 서브쿼리 `a` 가 `code` 별 `min(ts)`·`max(ts)`·`max(high)`·`min(low)`·`sum(volume)`·`sum(trade_value)` 를 구한다. 첫 봉 `f`(open)와 끝 봉 `l`(close)을 `(code, ts)` 로 다시 조인한다. 조인에도 같은 시각 범위(`{f_span}`·`{l_span}`)를 거는데, TimescaleDB 청크 배제 때문이다(`:504-505` 주석, 50s → 0.3s). `(code, ts)` 가 유일하지 않으면 조인에서 행이 늘어난다. PK 를 전제한다.

### 3.16 `_session_day(conn, day, codes)` (`daily.py:497-513`)

- **목적**: 하루 분봉 정규장(09:00~15:32 봉 시작 시각, 양 끝 포함) 집계 프레임을 만든다.
- **알고리즘**: `lo = day 09:00`, `hi = day 15:32`(`:498-499`)로 `span` 템플릿을 만든다(`:500`). 집계 `where` 에만 `code IN` 을 붙인다(`:502-503`). `fetch_frame` 은 값 6열 float64, `code` str, `last_ts` timestamp 로 받는다(`:506-511`). 두 번째 열에 `date`(=`day`)를 넣는다(`:512`).
- **출력 열**: `code, date, open, high, low, close, volume, trade_value(원), last_ts`.
- **엣지**: 분봉이 없는 종목은 행이 없다. `trade_value` 는 아직 원 단위다(백만원 변환은 `regular_session_bars` 몫). `base_price` 는 이 함수를 직접 부르므로 원 단위 그대로 받지만 `trade_value` 를 쓰지 않는다.

### 3.17 `_session_days(conn, a, b)` (`daily.py:516-529`)

- **목적**: 분봉을 물을 날을 정한다. `daily_bars ∪ supply_demand` 에 있는 날에, 두 표의 마지막 날 뒤 `b` 까지의 평일을 더한다.
- **SQL**(`:521-524`): `SELECT DISTINCT date FROM daily_bars WHERE span UNION SELECT DISTINCT date FROM supply_demand WHERE span`.
- **엣지**: 두 표가 모두 비면 `[a, b]` 의 모든 평일을 묻는다(공휴일 포함, 빈 결과). `b` 가 먼 미래면 미래 평일마다 빈 쿼리가 나간다. 두 표에 있는 날은 주말이어도 포함된다.

### 3.18 `regular_session_bars(start, end, *, codes, conn)` (`daily.py:532-576`)

- **목적**: 분봉 정규장 일봉. 공개 함수다.
- **알고리즘**:
  1. `codes` 가 str 이면 `TypeError`, `a>b` 면 `ValueError`(`:556-560`).
  2. `sel = sorted(set(codes))`(`:561`).
  3. `sel == []` 이면 DB 를 열지 않는다(`:566`). 아니면 `_session_days` 의 각 날짜에 `_session_day` 를 부른다(`:563-564`).
  4. 결과를 concat 한다. 비었으면 float64 빈 열과 `code` str, `last_ts` datetime 열로 프레임을 만든다(`:568-573`).
  5. `date` 를 `datetime64[TS_UNIT]` 로 바꾸고, `trade_value /= 1e6`(백만원)(`:574-575`).
- **출력 계약**: `code, date, open, high, low, close, volume, trade_value(백만원), last_ts`. 날짜 순 다음 코드 순이다(날짜별 쿼리마다 `ORDER BY a.code`).
- **엣지**: 값이 원 가격이라는 보장이 없다. 소급 재수집이 섞여 있다(독스트링 `:550-554`, 2025-08~2026-10 종목-일의 6.5%). `last_ts < 15:30` 이면 종가 단일가가 없었다는 뜻이다. 오늘을 넣으면 수집 중인 부분 집계가 나온다(캐시하지 않으므로 무해하다).
- **복잡도**: 거래일 D 개마다 서버 집계 쿼리 1회.

### 3.19 `_rows_on(conn, table, day, cols, codes)` (`daily.py:579-588`)

`SELECT code, {cols} FROM {table} WHERE date = 'day' AND col IS NOT NULL ... [AND code IN (...)] ORDER BY code`. `table` 과 `cols` 는 모듈 상수만 받는다는 계약이다(독스트링). 값 열은 float64 로 받는다.

### 3.20 `_scalar_day(conn, sql)` (`daily.py:591-598`)

커서로 한 값을 읽어 `_as_day(str(v))` 를 돌려준다. 행이 없거나 NULL 이면 `None`.

### 3.21 `base_price(day, codes=None, *, conn, sources)` (`daily.py:601-732`)

- **목적**: `day` 의 가격제한 기준가 표를 만든다. 열은 `code, base, src, prev_date, adj`. `market.limits.limit_up_price(base)` 의 입력이다.
- **검증**(`:641-648`): `codes` 가 str 이면 `TypeError`. `sources` 에 알 수 없는 이름이 있으면 `ValueError`. `use = [s for s in BASE_CLOSE_FROM if s in sources]`. **사용자가 준 순서는 버리고** 고정 우선순위를 쓴다(§7 F-7).
- **`part()`**(`:650-652`): `code`(object)·`src`·`base`(float64)·`adj`(기본 1.0) 프레임을 만든다.
- **`run(c)` 단계**:
  1. `sel == []` 이면 `(None, [])`(`:655-656`). 연결은 이미 열린 뒤다(`_with_conn` 이 먼저 연결한다, §7 F-10).
  2. `prev = _prev_session(c, d)`(`:657`).
  3. **원천 1 `supply_demand_identity`**(`:659-661`): `day` 당일 수급 행 `(close, flu_rt)` 로 `base_from_change` 를 부른다. `adj` 는 1.0 이다. 재산정일이라 기준가가 조정됐어도 1.0 이다(§7 F-11). `prev` 와 무관하게 먼저 계산한다.
  4. `prev is None` 이면 원천 1만 반환한다(`:662-663`).
  5. `events = _ca_events(c, sel, prev)` — `prev` 초과 사건(`:664`).
  6. **원천 2 `minute_bars`**(`:666-680`):
     - `_session_day(c, prev, sel)` 에서 마지막 봉 시각이 15:30(`REGULAR_CLOSE`) 이상인 행만 남긴다(`:667-670`). 종가 단일가가 있었던 종목이다.
     - `daily_bars_raw` 의 `prev` 시가를 붙인다(`:671-672`).
     - `scale = _snap_retro(분봉 시가 / 원주가 시가, ..., prev, events)`(`:673-675`).
     - `etf = ~isin(_equity_codes(...))`(`:676`).
     - `base = _unscale(분봉 종가, scale, etf)`(`:677`).
     - `prev ≥ 2023-01-25` 면 호가가 아닌 값을 NaN 으로 만든다(`:678-679`, 스팩 2,073 사례).
  7. **원천 3~5 `supply_demand`·`daily_bars_raw`·`daily_bars`**(`:681-689`): `prev` 의 `close` 를 읽는다. `prev ≥ AFTERMARKET_START` 이면 주식 코드는 빼고 ETF·ETN 만 남긴다(`:683-687`). 값은 `|close|`.
  8. **재산정일 조정**(`:691-712`): 원천 2~5 각 part 에 대해 `prev < 사건일 ≤ day` 사건 계수의 곱 `f` 를 행마다 구한다(`:694-702`). `f ≠ 1` 인 행은, `day < 2023-01-25` 이거나 원천이 `daily_bars`(이미 소급됐는지 알 수 없다)면 NaN, 아니면 `_round_tick(base × f, etf)` 로 바꾼다. `p["adj"] = f` 를 적는다(`:703-712`).
- **결합**(`:715-732`):
  1. concat 한 뒤 `base` 가 유한하고 0보다 큰 행만 남긴다(`:717-719`).
  2. `drop_duplicates("code", keep="first")` 로 parts 순서, 곧 `use` 순서에 따라 우선순위를 적용하고 코드순으로 정렬한다(`:720`).
  3. parts 가 비었으면 빈 프레임을 만든다(`:721-724`).
  4. `codes` 를 주었으면 그 순서(중복 허용)로 `reindex` 한다. 못 찾은 코드는 `base` NaN, `src` None, `adj` NaN(`:726-727`).
  5. `prev_date` 는 모든 행에 같은 `Timestamp(prev)` 이고 없으면 NaT(`:730`). 원천 1 행에도 `prev_date` 가 들어간다.
- **엣지**:
  - *장 전*: 그날 수급 행이 없어 원천 1이 비고 원천 2가 주력이 된다. 그날 사건이 아직 `corporate_actions` 에 없으면 조정 전 값이 나온다(독스트링 207940 사례).
  - *거래정지 전일*: 분봉 행이 없으므로 수급·일봉 원천으로 넘어간다. 애프터마켓 뒤의 주식이면 NaN 이 될 수 있다.
  - *원주가 결측*(`daily_bars_raw` 백필 전): `o_r` 가 NaN 이라 원천 2 전부가 탈락한다.
  - *권리락 기준가*: 원천 1이 KRX 조정 기준가를 직접 재현한다. 원천 2~4는 `round_tick(종가×f)` 로 근사한다(독스트링: 2025-06~2026-09 사건 506건이 항등식과 전부 일치).
  - *ETF 분류 오류*: 신규 상장 주식이 ETF 로 분류돼 수급 종가(애프터마켓 혼입)가 채택될 수 있다(`_equity_codes` 한계).
- **복잡도**: 쿼리 약 6~10회(직전일 3, 수급 1, 사건 1, 분봉 집계 1, 원주가 1, 주식 마스터 1~2, 원천 3~5 각 1). `_snap_retro` 는 Python 루프.
- **부수효과**: `RuntimeWarning`, DB 연결.

### 3.22 `_restore_close(conn, codes, days, closes, end)` (`daily.py:735-785`)

- **목적**: 분봉을 쓸 수 없는 행의 정규장 종가를 복원한다. 복원값 = 다음 거래일 수급 항등식 × (행 종가 / 같은 날 수급 종가).
- **알고리즘**:
  1. `lo = min(days)`, `hi = end + 20일`(연휴 여유)(`:745-747`).
  2. `sessions = DISTINCT date FROM supply_demand` 를 구간 안에서 구한다(`:748-751`). 수급표가 거래일 달력 노릇을 한다.
  3. 해당 코드들의 수급 행 `(code, date, close, flu_rt)` 중 NULL 이 아닌 것을 읽는다(`:752-760`). 둘 중 하나라도 비면 전부 NaN(`:761-762`).
  4. `pos = searchsorted(sessions, d, "right")` 로 다음 거래일 `nxt` 와 `has_next` 를 구한다(`:766-768`).
  5. `same`·`after` 를 `(code, d)`·`(code, nxt)` 로 reindex 한다(`:770-771`). `(code,date)` 가 중복이면 pandas 가 `ValueError` 를 낸다(PK 전제).
  6. `base = base_from_change(after.close, after.flu_rt)`, `ratio = |closes| / |same.close|`, `val = base × ratio`(`:772-775`).
  7. 밴드 검사 `val/|closes| ∈ [0.7/1.3, 1.3/0.7]`(`:776-777`).
  8. `nxt` 가 그 코드의 사건일(`_ca_events(conn, sel, lo)`)이면 `reset` 으로 거부한다(`:778-782`). 항등식이 조정 기준가이기 때문이다.
  9. `ok = has_next & finite & >0 & band & ~reset` 인 행만 채운다(`:783-784`).
- **엣지**: 다음 날 그 종목이 거래정지면 `after` 가 NaN 이라 복원하지 않는다. `end` 가 오늘이면 다음 거래일이 없다. `same` 결측(수급 당일 행 없음)이면 NaN.
- **복잡도**: 쿼리 3회. reindex 는 O(n).

### 3.23 `_to_regular(conn, out, a, b, restrict, raw_table)` (`daily.py:788-859`)

- **목적**: `load_daily_bars(session="regular")` 보정을 적용하고 `regular_ok`·`close_ok` 를 붙인다.
- **알고리즘**:
  1. 두 플래그를 모두 True 로 시작한다(`:793-794`). 대상은 `date ≥ 2026-09-14` 인 행(`:795`).
  2. 대상 행 중 주식만 남긴다(`_equity_codes`). ETF·ETN 은 테이블 값이 곧 정규장 값이라 플래그 True 를 유지한다(`:796-801`).
  3. `vals` 는 값 6열의 float64 복사본이다(`:803`). `sess = regular_session_bars(max(a, 09-14), b, codes=want)` — `restrict` 이면 해당 주식만, 아니면 전 종목(`:805-807`).
  4. `daily_bars_raw` 시가를 읽는다(`:808-816`). `want` 가 비면 IN 절을 생략한다.
  5. `m = DataFrame(code, date)` 를 `sess`·`raw` 와 left merge 한다(`:817-821`). `(code,date)` 가 유일하다는 전제다. 중복이 있으면 `m` 이 `idx` 보다 길어져 이후 위치 대응이 깨진다.
  6. `kt = |테이블 시가| / |원주가 시가|`(테이블 배율)(`:827`). `scale = _snap_retro(분봉 시가 / 원주가 시가, ..., 사건 ≥ lo)`(`:828`).
  7. `hit = isfinite(kt) & scale == 1 & 분봉 종가가 호가`(`:832`).
  8. hit 행: 고가·저가·종가는 `분봉값 × kt`, 거래량은 `분봉 합 / kt`, 거래대금은 분봉 합(백만원)(`:833-837`). `raw_table` 이고 `kt ≠ 1` 이면 고가·저가·종가·거래량을 원 단위 정수로 반올림한다(`:838-842`).
  9. miss 행: 두 플래그를 False 로 하고 `_restore_close` 를 부른다. 복원된 행은 종가를 바꾸고 `close_ok=True`(`raw_table` 이면 반올림)(`:843-854`).
  10. 고가·저가·종가·거래량·거래대금을 `out` 에 되쓴다(`:855-856`). 시가는 오염되지 않았으므로 그대로 둔다.
- **엣지**:
  - `kt` 는 사건 계수로 스냅하지 않는다. 테이블 시가와 원주가 시가가 사건 없이 달라도 그 비율이 그대로 곱해진다(§7 F-4).
  - 분봉은 있지만 원주가 행이 없으면 `kt`·`scale` 가 NaN 이라 miss 로 간다.
  - 수정주가 테이블에서는 `kt` 가 그날의 조정계수다.
  - 보정 결과는 캐시하지 않는다. 매 호출 DB 집계를 한다.
- **복잡도**: `regular_session_bars` 의 거래일 수만큼 쿼리, 그리고 원주가·사건·주식 마스터·`_restore_close`(3) 쿼리.

### 3.24 `DailyPanel` (`daily.py:862-886`)

- `frozen=True` dataclass(`codes: NDArray[str_]`, `dates: DatetimeIndex`, `values: dict[str, NDArray]`). 필드 재할당만 막는다. dict 와 배열 자체는 변경할 수 있다.
- `array(field)` 는 내부 배열 참조를 그대로 준다(`:870-872`). 호출자가 고치면 패널이 바뀐다.
- `frame(field, *, orient)`(`:874-882`):
  - `code_x_date` → `DataFrame(a, index=codes, columns=dates)`.
  - `date_x_code` → `DataFrame(a.T, index=dates, columns=codes)`.
  - 그 밖은 `ValueError`. `orient` 는 키워드 전용이고 기본값이 없다. swing-it 의 `.T` 누락 버그를 막으려는 설계다.
  - pandas 2(Copy-on-Write 기본 꺼짐)의 `DataFrame(ndarray)` 는 복사하지 않을 수 있어 프레임 수정이 패널로 번질 수 있다.
- `nbytes`: 값 배열 바이트 합(`:884-886`).

### 3.25 `daily_panel(bars, fields, *, dtype, abs_prices)` (`daily.py:889-933`)

- **목적**: 긴 프레임을 code×date 패널로 바꾼다. 피벗은 한 번이다.
- **알고리즘**:
  1. `code` 가 Categorical 이면 범주를 `<U6` 로, 코드를 int64 로 쓴다. `-1`(결측)이면 `ValueError`(`:903-907`). Categorical 이 아니면 결측 검사 뒤 `np.unique(astype(str), return_inverse)`(`:908-911`).
  2. `day` = `date` 의 일 수(int64)(`:912`). 키는 `(ci << 20) | (day − day.min())`(`:913`).
  3. 키가 엄격 증가가 아니면(정렬 안 됨 또는 중복) `np.unique(key, return_index=True)` 로 각 키의 **첫 등장** 행을 키 순으로 고른다(`:914-918`). 정렬돼 있으면 `slice(None)`(`:919-920`).
  4. 쓰인 코드만 다시 색인하고(`:921-922`), 날짜는 고유 정렬한다(`:923-924`).
  5. 필드마다 NaN 으로 채운 `(n_codes, n_dates)` 배열(`dtype`)에 값을 흩뿌린다. `abs_prices` 면 open·high·low·close·trade_value 에 `abs` 를 쓴다(volume 은 제외)(`:926-932`).
- **엣지**: 빈 프레임이면 `(0,0)` 배열. `date` 에 NaT 가 있으면 int64 최솟값이 `day.min()` 이 되어 키가 오버플로·오염된다(검사 없음, §7 F-12). 정수형 `code`(예: 5930)는 `"5930"` 이 된다(0 패딩 없음). `float32` 는 1,677만 원까지 정수 가격을 정확히 표현한다(독스트링).
- **복잡도**: O(N log N) + O(F·C·D) 메모리.

### 3.26 `_CAL_MEMO`·`_STALE_TTL`·`_previous_weekday` (`daily.py:936-945`)

- `_CAL_MEMO: dict[(start, today), (TradingCalendar, 만료 monotonic)]` — 프로세스 전역이고 지우지 않는다(키가 하루 하나씩 늘어난다).
- `_STALE_TTL = 600` 초.
- `_previous_weekday(d)`: `d` 직전 월~금. 공휴일은 모른다.

### 3.27 `trading_calendar(*, start, conn, store, today)` (`daily.py:948-992`)

- **목적**: `daily_bars` 에 관측된 날짜로 `TradingCalendar` 를 만든다.
- **알고리즘**:
  1. `s = _as_day(start)`, `t = today or _today_kst()`(`:963-964`).
  2. memo 가 있고 만료 전이면 그것을 반환한다(`:965-967`).
  3. 캐시 선택은 `load_daily_bars` 와 같다(`ColumnStore("calendar", v1)`)(`:968-974`). 키는 `"{s}@{t}"` 라서 날마다 새 디렉터리가 생긴다(`:975`).
  4. 캐시에 `date` 가 있으면 힙으로 읽고 `fresh=True`(`:976-978`).
  5. 없으면 `SELECT DISTINCT date FROM daily_bars WHERE date >= s ORDER BY 1` 을 실행한다(상한 없음)(`:981-986`). `fresh = 날짜가 있고 마지막 날 ≥ 직전 평일`(`:987`). fresh 일 때만 디스크에 쓴다(`:988-989`).
  6. `TradingCalendar(DatetimeIndex(days).date)`(`:990`)를 memo 에 넣는다. fresh 면 영구, 아니면 600초 뒤 만료(`:991`).
- **엣지**:
  - 직전 평일이 휴장일이면 그날은 하루 종일 디스크에 캐시되지 않고 10분마다 다시 묻는다(독스트링이 인정).
  - `today` 를 과거 날짜로 주어도 쿼리는 `t` 로 자르지 않는다. `t` 이후 날짜가 달력에 들어간다(§7 F-13).
  - 오늘 일봉이 장 마감 뒤 들어와도 같은 `t` 키의 캐시나 memo 에는 오늘이 들어가지 않는다(독스트링: `previous_session(오늘)` 은 그래도 맞다).
- **부수효과**: 디스크 쓰기(`write` 가 내부에서 잠금), 프로세스 memo.

## 4. 데이터 흐름 명세

### 4.1 읽는 DB 표·열(SQL 텍스트 기준)

| 표 | 열 | 쓰는 곳 |
|---|---|---|
| `daily_bars_adjusted` / `daily_bars` | `code, date, open, high, low, close, volume, trade_value` · 지문 `count(*), max(date), round(close*100), volume` | `_fetch:149`, `_fingerprint:134-136` |
| `daily_bars` | `max(date)`, `DISTINCT date`, `close` | `_prev_session:458`, `_session_days:522`, `trading_calendar:982`, `base_price`(원천 5) |
| `daily_bars_raw` | `open`, `close` | `base_price:671`, `_to_regular:810`, 원천 4 |
| `supply_demand` | `close, flu_rt`, `DISTINCT date`, `max(date)` | `base_price:660`, `_restore_close:749,755`, `_session_days:523`, `_prev_session:460` |
| `minute_bars` | `code, ts, open, high, low, close, volume, trade_value`, `max(ts)` | `_SESSION_SQL:487-492`, `_prev_session:464` |
| `corporate_actions` | `code, date, upd_rt` | `_ca_events:362` |
| `stocks`·`delisted_stocks`·`kind_delistings` | `code` | `_equity_codes:347` |

### 4.2 캐시 레이아웃(연도 일봉)

```
$KQC_DATA (기본 ~/.kqc/data)
└── daily_bars_adjusted | daily_bars        (ColumnStore dataset = table)
    └── v1                                   (_VERSION)
        └── 2025                             (key = str(year))
            ├── .lock                        (flock)
            ├── meta.json   {"gen": n, "columns": {code_idx:"<i4", date:"<M8[D]", open..trade_value:"<f8"},
            │                "aux": {codes:"<U6"}, "rows": N, "info": {"fingerprint": [cnt, "YYYY-MM-DD", Σc, Σv]}}
            ├── g{n-1}/                      (직전 세대 — 이미 메타를 읽은 독자를 위해 남긴다)
            └── g{n}/
                ├── code_idx.npy  int32  (N,)
                ├── date.npy      datetime64[D] (N,)
                ├── open|high|low|close|volume|trade_value.npy  float64 (N,)
                └── codes.npy     <U6 (C,)   ← aux, 길이 C
```

달력: `$KQC_DATA/calendar/v1/{start}@{today}/g0/date.npy`(`datetime64[D]`, 정렬, 고유).

### 4.3 흐름도

```
load_daily_bars(start,end)
  for year y:
    _fingerprint(table, y-01-01..y-12-31) ──► fp
    meta.info.fingerprint == fp && has(cols)?
       ├─ 예 ─────────────────────────────────────────┐
       └─ 아니오 → flock(key) → 다시 확인 → _fetch(COPY CSV → read_csv → np.unique)
                     → ColumnStore.write(replace=True) : g{n+1}/*.npy + meta.json(os.replace)
    read(want, mmap) + read(codes, heap)  ◄──────────┘   (meta 를 두 번 읽음)
  concat → gidx(searchsorted) → keep[a,b] ∩ codes → argsort((gidx<<20)|day) → Categorical
  └─ session="regular" → _to_regular:
        equity filter(_equity_codes) → regular_session_bars(DB 집계/일) + daily_bars_raw.open
        → kt, scale=_snap_retro(corporate_actions) → hit: 분봉×kt / miss: _restore_close(수급 다음날 항등식)
        → regular_ok, close_ok
```

### 4.4 무효화 규칙

- **연도 일봉**: 매 호출, 연도마다 지문 쿼리를 한다. 지문이 다르면 그 해 전체를 다시 받고 새 세대로 교체한다. 지문은 `close`·`volume`·행 수·최대 날짜만 본다. 버전 `_VERSION` 을 올리면 `v2/` 로 옮겨 가고 옛 캐시는 지우지 않는다.
- **달력**: 키에 `today` 가 들어가므로 KST 날짜가 바뀌면 새 키를 만든다. 옛 키는 지우지 않는다. fresh 가 아니면 쓰지 않는다.
- **보정(`session="regular"`)·`base_price`·`regular_session_bars`**: 캐시하지 않는다. 매번 DB 를 읽는다.

## 5. 상태·동시성·I/O

- **파일 쓰기**: `ColumnStore.write`(임시 파일 → `os.replace`, fsync 없음). `load_daily_bars` 는 `cache.lock(key)` 를 잡은 채 다시 확인한 뒤 `write(locked=True)` 로 쓴다. 16개 워커가 같은 해를 동시에 받지 않는다. 읽기는 잠그지 않는다.
- **세대 교체 경합**: 독자가 `meta` 를 두 번 읽는 사이 다른 프로세스가 `replace` 하면 `code_idx` 와 `codes` 가 서로 다른 세대에서 올 수 있다(§7 F-1). 독자가 메타를 읽은 뒤 두 세대가 연달아 바뀌면 `g{n-2}` 가 지워져 `FileNotFoundError` 가 날 수 있다(store 리뷰).
- **환경 변수**: `KQC_DATA`(store.default_root), `KR_QUANT_DB`·`KQC_ENV_FILE`(db.resolve_dsn, `conn=None` 일 때). 이 모듈이 직접 읽는 환경 변수는 없다.
- **DB 연결 수명**: `_with_conn` 이 호출마다 열고 닫는다. `load_daily_bars(session="regular", conn=None)` 는 연결을 두 번 연다(`:260`, `:283`). 호출자가 준 연결에서는 트랜잭션을 끝내지 않는다.
- **SQL 구성 안전성**: 값은 모두 `sql_literal`/`code_list` 로 넣는다(날짜·정수·유한 실수·`^[0-9A-Z]{6}$` 만 받는다). 표·열 이름은 모듈 상수다(`table` 은 `adjusted` 에서 나온 두 값, `_rows_on` 은 상수만, `_EQUITY_TABLES`, `DAILY_COLUMNS`). `_SESSION_SQL.format` 에 들어가는 조각도 검증된 리터럴만으로 만든다. 사용자 문자열이 SQL 에 그대로 들어가는 경로는 없다.
- **프로세스 전역 상태**: `_CAL_MEMO`(무한 증가, 하루 1키).
- **경고**: `_prev_session` 의 `RuntimeWarning`.

## 6. 불변 조건과 계약

1. `session="all"`(기본) 출력은 테이블 값 그대로다. 정규장 보정은 옵트인이다. 수치 동일성 계약이 걸려 있어 `test_daily_default_unchanged` 가 지킨다.
2. `load_daily_bars` 출력은 `(code, date)` 로 정렬되고, `code` 는 범주형(범주 = 결과에 실제로 있는 코드, 정렬), `date` 는 `datetime64[TS_UNIT]`, 값은 float64 다.
3. 연도 캐시 행 순서는 `_fetch` 의 `ORDER BY code, date` 이고, `code_idx` 는 같은 세대의 `codes` 를 가리킨다.
4. `trade_value` 는 백만원이다(`regular_session_bars` 도 `/1e6`). `minute_bars.trade_value` 만 원 단위다.
5. `base_price` 의 `src` 는 `BASE_CLOSE_FROM` 중 하나이거나 None 이고, 우선순위는 그 튜플 순서로 고정된다. `base > 0` 이고 유한하거나 NaN 이다.
6. `DailyPanel.values[f].shape == (len(codes), len(dates))`(code×date). 중복 `(code,date)` 는 첫 행이 이긴다.
7. `base_from_change` 는 판정 없이 숫자만 낸다(NaN = 재현 실패).
8. `REGULAR_FLAGS`: 2026-09-14 이전 행과 ETF·ETN 행은 두 플래그 모두 True 다.

## 7. 리뷰 소견

**F-1 [Medium] 연도 캐시를 두 번 따로 읽어 `code_idx` 와 `codes` 가 서로 다른 세대에서 올 수 있다**
- 위치: `daily.py:255-256`(원인 API: `store.py:82-89` 가 호출마다 `meta()` 를 다시 읽는다).
- 문제: `cache.read(key, want)` 와 `cache.read(key, ["codes"])` 가 각자 `meta.json` 을 읽는다. 두 호출 사이에 다른 프로세스가 같은 해를 `replace=True` 로 다시 쓰면(예: swing-it `price_adjust` 가 수정주가를 다시 계산한 직후, 지문이 새 값인 워커가 그 해를 받는 중) `code_idx` 는 g{n}, `codes` 는 g{n+1} 에서 온다. 새 세대에 신규 상장 코드가 끼면 정렬된 `codes` 의 색인이 밀리고, 행들이 엉뚱한 종목 코드로 **조용히** 라벨링된다. 길이 검사도 없다.
- 제안: 한 번의 메타 스냅샷으로 여러 열을 읽는 API(예: `read(key, cols, mmap=..., heap=("codes",))`, 또는 `read` 가 `gen` 을 돌려주고 다음 읽기가 같은 `gen` 을 강제하는 방식)를 만든다. 최소한 `codes` 를 먼저 읽은 뒤 `code_idx.max() < len(codes)` 와 meta 의 `gen` 이 같은지 검사한다. intraday `_read_day` 도 같은 패턴이다.

**F-2 [Medium] 지문이 `open`·`high`·`low`·`trade_value` 변경을 보지 못한다**
- 위치: `daily.py:130-144`, `:242-247`.
- 문제: 지문은 `count, max(date), Σround(close×100), Σvolume` 뿐이다. ETL 이 한 해의 `trade_value`(예: 단위 정정)나 `high`/`low`/`open` 만 고치면 지문이 같아 옛 캐시를 계속 쓴다. 자동 무효화 경로도 없다. `store=False` 나 캐시 디렉터리 삭제 말고는 방법이 없다. `trade_value` 는 `risk_inputs` 의 ADV·유동성 입력이고, `open` 은 `_to_regular` 의 `kt` 분자다.
- 제안: `Σround(open×100)`·`Σround(high×100)`·`Σround(low×100)`·`Σround(trade_value×k)` 를 같은 쿼리에 더한다(정수 합이라 결정적이다). 또는 테이블 `updated_at` 최댓값을 지문에 넣는다. 지문 형식이 바뀌면 기존 캐시가 한 번 다시 받는 것으로 끝난다. 출력 수치는 바뀌지 않는다.

**F-3 [Low] `_unscale` 가 가격대 경계에서 아래 이웃 틱을 잘못 잡는다**
- 위치: `daily.py:431-438`.
- 문제: `tick = tick_size(v)` 로 아래 이웃을 `v − tick(v)` 로 잡는다. 현행 주식 밴드(2,000원 아래 1원, 위 5원)에서 `_unscale([1200], [0.6], False)` 를 생각한다. `v = 2000`, 아래 이웃 1,995(×0.6=1,197, 불일치)만 검사하고 실제 아래 이웃 1,999(×0.6=1,199.4, `|1199.4−1200| = 0.6 ≤ slack 0.62` 로 `fits`)는 검사하지 않는다. 그래서 "유일"로 판정하고 2,000 을 돌려준다. 함수 스스로 정한 유일성 기준과 어긋난다.
- 제안: 아래 이웃을 `v − tick_size(v − 1e-9)` 로 계산한다(아래 밴드의 틱). 위 이웃도 `v + tick_size(v)` 가 맞는지 대칭으로 검사한다.

**F-4 [Low] `_to_regular` 가 테이블/원주가 시가 비율 `kt` 를 검증 없이 곱한다**
- 위치: `daily.py:827`, `:833-842`.
- 문제: 분봉 배율 `scale` 은 `_snap_retro` 로 사건 계수에 맞추지만 `kt` 는 맞추지 않는다. `adjusted=False` 에서 `daily_bars.open` 과 `daily_bars_raw.open` 이 사건 없이(원천 차이·정정 지연) 한 틱이라도 다르면, 예컨대 `kt=1.0035` 가 고가·저가·종가·거래량에 그대로 곱해지고 정수로 반올림된다(`:838-842`). 호가에도 맞지 않는 값이 `regular_ok=True` 로 나간다.
- 제안: `raw_table` 일 때 `kt` 를 `_snap_retro(kt, codes, days, events)` 로 맞추고, NaN 이면 miss 로 보낸다. 수정주가 테이블에서는 `kt` 가 임의 조정계수라 지금 동작을 유지한다.

**F-5 [Low] 연도 캐시 결합이 요청 범위와 무관하게 연도 전체 열을 힙에 복사한다**
- 위치: `daily.py:279-280`.
- 문제: `np.concatenate([p[col] for p in years])[order]` 는 mmap 배열을 전부 이어 붙인 다음에 고른다. 하루만 요청해도 그 해 약 60만 행 × 6열이 일시적으로 힙에 올라온다. guide.md 의 "필요한 열만 디스크에서" 이점이 결합 단계에서 줄어든다.
- 제안: 연도별로 `keep` 마스크를 먼저 적용하고(`p[col][keep_y]`) 이어 붙인다. 행 순서가 같으므로 출력은 바이트 동일하다.

**F-6 [Low] 잠금 안 재확인이 지문만 보고 열 존재는 보지 않는다**
- 위치: `daily.py:242-247`.
- 문제: 바깥 조건은 `has(...) and fp 같음` 인데 안쪽은 `fp 다름` 만 본다. 메타에는 지문이 있는데 열 파일이 지워졌거나(수동 정리, 세대 디렉터리 손상) 메타에 열이 빠진 경우 다시 받지 않고 `:255` 에서 `FileNotFoundError`/`KeyError` 가 매 호출 난다.
- 제안: 안쪽 조건을 `not (cache.has(key, ...) and fingerprint == fp)` 로 바깥과 같게 맞춘다.

**F-7 [Low] `base_price(sources=...)` 가 호출자 순서를 무시한다**
- 위치: `daily.py:646`, 독스트링 `:613-615`.
- 문제: `use` 를 `BASE_CLOSE_FROM` 순서로 다시 만든다. `sources=["daily_bars_raw", "minute_bars"]` 를 주면 독스트링의 "앞이 이긴다"를 호출자 순서로 읽은 사용자는 원주가 우선을 기대하지만 분봉이 이긴다. 예외도 경고도 없다.
- 제안: 독스트링에 "순서는 무시하고 `BASE_CLOSE_FROM` 순서로 고른다(부분집합 선택만)"라고 적는다. 또는 순서가 다르면 `ValueError` 를 낸다.

**F-8 [Low] `codes` 필터가 `<U6` 로 잘라 비교한다**
- 위치: `daily.py:268`(그리고 `_fetch:156`, `daily_panel:904`).
- 문제: `np.asarray(list(codes), dtype="<U6")` 은 `"0059301"` 을 `"005930"` 으로 조용히 자른다. 오타가 다른 종목과 맞아 버린다. `5930`(int)처럼 0 패딩이 없는 값은 조용히 0행이 된다.
- 제안: 각 코드를 `db._CODE` 정규식으로 검증하고, 어긋나면 `ValueError` 를 낸다.

**F-9 [Low] 호출자가 준 연결에서 트랜잭션을 닫지 않는다**
- 위치: `daily.py:120-127`(그리고 `db.fetch_frame`).
- 문제: psycopg·psycopg2 기본값(autocommit 꺼짐)에서 SELECT/COPY 뒤 연결이 "idle in transaction" 으로 남는다. 장기 연결을 쥔 데몬이 `base_price(conn=...)` 를 부르면 `daily_bars`·`minute_bars` 등에 AccessShareLock 이 남아, 같은 표에 배타 잠금이 필요한 DDL·TRUNCATE 가 기다리게 된다.
- 제안: 문서에 "호출자가 commit/rollback 책임"을 명시하거나, `_with_conn` 이 남의 연결에서 트랜잭션을 새로 시작한 경우에만 rollback 한다(psycopg3 `conn.info.transaction_status` 확인).

**F-10 [Low] `base_price(codes=[])` 도 DB 에 연결한다**
- 위치: `daily.py:654-656`, `:715`.
- 문제: 빈 목록 단축 경로가 `run` 안에 있어 `_with_conn` 이 먼저 `connect()` 한다. DSN 이 없는 환경이면 빈 입력에도 `RuntimeError` 가 난다. `regular_session_bars` 는 `:566` 에서 연결 전에 단축한다.
- 제안: `if sel == []` 검사를 `_with_conn` 앞으로 옮긴다.

**F-11 [Low] `supply_demand_identity` 행의 `adj` 는 재산정일에도 1.0 이다**
- 위치: `daily.py:661`, `:691`.
- 문제: 조정 루프는 `prev_parts` 에만 돈다. 권리락일에 항등식이 이기면 `base` 는 조정 기준가인데 `adj` 는 1.0 이다. `adj ≠ 1` 로 재산정일을 거르는 소비 코드는 이런 날을 놓친다.
- 제안: 독스트링에 "`adj` 는 원천 2~5에서만 의미가 있다"를 명시한다. 또는 원천 1 행에도 같은 사건 계수 `f` 를 기록만 한다(`base` 는 그대로).

**F-12 [Low] `daily_panel` 이 NaT 날짜를 검사하지 않는다**
- 위치: `daily.py:912-913`.
- 문제: `date` 에 NaT 가 있으면 `day.min()` 이 int64 최솟값이 되어 `day − day.min()` 이 넘치고, 키 정렬과 중복 판정이 깨진다(조용한 오배치). `code` 결측은 검사하는데(`:906-910`) 날짜 결측은 검사하지 않는다.
- 제안: `if np.isnat(...).any(): raise ValueError("bars has missing dates")`.

**F-13 [Low] `trading_calendar(today=과거일)` 가 미래 날짜를 포함하고 캐시 키가 끝없이 쌓인다**
- 위치: `daily.py:975`, `:982`, `:936`.
- 문제: `today` 는 캐시 키·신선도에만 쓰이고 쿼리 상한이 아니다. 과거 시점 재현용으로 `today=` 를 주면 그 뒤 거래일이 들어간다. 또 `"{s}@{t}"` 키 디렉터리와 `_CAL_MEMO` 항목이 날마다 하나씩 늘어나고 지워지지 않는다.
- 제안: 문서에 "`today` 는 달력을 자르지 않는다"를 명시한다(자르기는 소비자가 `previous_session` 으로 한다). 쓸 때 `calendar/v1/{s}@*` 의 옛 키를 정리한다.

**F-14 [Info] 지문 쿼리와 데이터 쿼리가 다른 스냅샷을 본다**
- 위치: `daily.py:240`, `:248`.
- 문제: 지문을 먼저 구하고 데이터를 나중에 받으므로, 사이에 테이블이 바뀌면 새 데이터가 옛 지문과 함께 저장된다. 다음 호출에서 지문이 달라 다시 받으므로 결과는 스스로 바로잡히지만 한 번 더 받게 된다.
- 제안: 필요하면 `REPEATABLE READ` 트랜잭션 안에서 두 쿼리를 실행한다.

**F-15 [Info] `_snap_retro`·`base_price` 조정 루프가 Python 행 루프다**
- 위치: `daily.py:397-408`, `:698-702`.
- 문제: 사건이 있는 행 수에 비례한다. 전 종목 × 수개월 `session="regular"` 에서 병목이 될 수 있다. 정확성 문제는 아니다.

## 8. 테스트 커버리지

- `tests/data/test_data_layer.py`(sqlite):
  - `test_daily_fingerprint_cache`: 캐시 적중 시 `fetch_frame` 미호출, 종가 변경 시 재수신, `codes` 필터.
  - `test_daily_years_partition_and_order`: 연도 경계, read_sql 대조, 바뀐 해만 재수신.
  - `test_daily_panel_orientation`, `test_daily_panel_unsorted_duplicates_keep_first`.
  - `test_trading_calendar_memo`: memo·디스크 캐시 적중.
- `tests/data/test_data_review_fixes.py`:
  - `test_year_cache_survives_new_rows`: 세대 교체, 직전 세대만 남김.
  - `test_codes_argument_is_strict`(str 거부), `test_calendar_not_cached_when_previous_weekday_missing`, `test_panel_rejects_missing_code`.
- `tests/data/test_regular_session.py`(sqlite 픽스처, 애프터마켓·소급 사례):
  - `base_from_change` 격자·왕복, `regular_session_bars` 집계·휴장일 건너뛰기·`codes=[]`.
  - `load_daily_bars(session="regular")` 기본 불변, 수정/원본, 부분집합, ETF, 시가 불일치·소급, `_restore_close` 재산정일·불가능 값.
  - `base_price` 애프터마켓 뒤·전, 소급 분봉 역산, 재산정일 조정, 개편 전 날짜, 직전일 표 엇갈림 경고.
  - `_unscale`·`_snap_retro` 단위 테스트.
- `tests/data/test_pg_integration.py`: `KQC_PG_TESTS=1` 일 때만 돈다. 005930 2026-10-08 정규장, 2026-10 리뷰 사례를 실DB 로 확인한다.
- **테스트되지 않은 경로**:
  - F-1 두 번 읽기 경합(프로세스 간 replace 중 읽기).
  - F-2 지문이 덮지 않는 열 변경.
  - F-3 가격대 경계 `_unscale`.
  - F-6 메타는 있는데 열 파일이 없는 경우.
  - F-8 7자 코드 잘림.
  - F-12 NaT 날짜.
  - `trading_calendar(today=과거)` 상한.
  - `store=ColumnStore` 를 adjusted/raw 에 공유하는 경우.
  - Postgres COPY 경로의 지문 값 형식(psycopg 가 `Decimal`·`date` 를 돌려주는 경우). 옵트인 통합 테스트 밖에서는 확인되지 않는다.
  - `DailyPanel.frame` 이 패널 메모리를 공유하는지.
