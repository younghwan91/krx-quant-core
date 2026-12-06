# `src/krx_quant_core/data/intraday.py` — 심층 리뷰

> 기준 커밋 c25c58d · 450줄 · 하루치 장중 데이터(틱·호가·분봉)를 종목별 CSR 열 배열로 읽고, 닫힌 날은 열 단위 mmap 캐시에 둔다.

## 1. 역할과 위치

- **층**: `data` 패키지의 장중 로더다. 아래로 `data.db`(COPY·리터럴), `data.store`(ColumnStore), `market.session.KST` 를 쓴다(`intraday.py:33-35`).
- **왜 있나**(`intraday.py:1-18`): scalp-it 에 같은 로더가 9벌 있었다. 하루치를 `pd.read_sql` 로 읽고 `dict(tuple(df.groupby("code")))` 로 종목별 프레임을 복사해 최대 메모리가 2배였고 object 열을 썼다. 이 모듈은 하루를 한 번의 COPY 로 읽어 `(code, ts[, seq])` 정렬 그대로 열 배열로 두고, 종목 `i` 의 행을 `ptr[i]:ptr[i+1]` 로 잘라 복사 없이 쓴다. 독스트링 기준 틱 하루 190만 행이 `read_sql` 223MB → 약 65MB 다.
- **누가 import 하나**:
  - `data/__init__.py:26-40` — 공개 이름 13개.
  - `data/daily.py:51` — `REGULAR_FIRST_BAR`, `REGULAR_LAST_BAR`, `TS_UNIT`, `_today_kst`(비공개 이름을 모듈 밖에서 쓴다).
  - `backtest/ticktime.py:9` — 독스트링에서 `CodeDay.sec` 를 입력 형식으로 언급한다(import 는 없다).
  - 테스트: `tests/data/test_data_layer.py`, `tests/data/test_data_review_fixes.py`, `tests/data/test_regular_session.py`, `tests/data/test_pg_integration.py`.

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `DatasetSpec` | `@dataclass(frozen)(name, table, columns, order=("code","ts"), version=1)` | — | — | `.names` 속성(`intraday.py:54-66`) |
| `TICKS` | `DatasetSpec` | 8열, `order=("code","ts","seq")` | — | `intraday.py:69-78` |
| `QUOTES` | `DatasetSpec` | 10단계 × 4 + 총잔량 2 = 42열 | — | `intraday.py:80-91` |
| `MINUTE_BARS` | `DatasetSpec` | OHLC int32, volume int64, trade_value f8 | — | `intraday.py:93-100` |
| `REGULAR_FIRST_BAR` | `time(9,0)` | — | — | `intraday.py:104` |
| `REGULAR_LAST_BAR` | `time(15,32)` | 봉 시작 시각, 포함 | — | `intraday.py:108` |
| `TS_UNIT` | `str` | pandas ≥3 이면 `"us"`, 아니면 `"ns"` | — | `__all__` 밖, daily 가 쓴다(`intraday.py:116`) |
| `is_closed_day` | `(day, *, today=None) -> bool` | `day < (today or KST 오늘)` | `TypeError`(str day) | `intraday.py:123-125` |
| `CodeDay` | `@dataclass(frozen)(dataset, day, codes, ptr, cols)` | — | `ValueError`(ptr·열 길이) | `intraday.py:128-235` |
| `load_day` | `(spec, day, *, codes=None, columns=None, conn=None, store=None, mmap=True, today=None, refresh=False) -> CodeDay` | 하루치 CSR | `TypeError`, `KeyError`(열), `ValueError`/`OverflowError`(데이터 검사), 접속 예외 | `intraday.py:306-377` |
| `load_ticks` | `(day, **kwargs) -> CodeDay` | — | 위와 같음 | `intraday.py:403-405` |
| `load_quotes` | `(day, *, levels=10, **kwargs) -> CodeDay` | — | `ValueError`(levels) | `intraday.py:408-419` |
| `regular_session` | `(bars: CodeDay) -> CodeDay` | 09:00~15:32 행만(복사) | — | `intraday.py:422-434` |
| `load_minute_bars` | `(day, *, session="all", **kwargs) -> CodeDay` | — | `ValueError`(session) | `intraday.py:437-450` |

## 3. 함수·클래스별 상세

### 3.1 `DatasetSpec` (`intraday.py:54-66`)

`name`(캐시 dataset 이름), `table`(DB 표), `columns`(DB 열, 저장 자료형) 튜플, `order`(ORDER BY), `version`(캐시 스키마 버전)을 담는다. `names` 는 열 이름만 낸다. `code`·`ts` 는 `columns` 에 들어가지 않는다. 저장 자료형을 바꾸면 `version` 을 올려야 옛 캐시와 섞이지 않는다(ColumnStore 경로가 `v{version}`).

### 3.2 스펙 상수

- `TICKS`(`:69-78`): `seq` int32, `price` int32, `volume` int64, `side` int8, `strength` float64, `cum_volume` int64, `best_bid` int32, `best_ask` int32. 정렬은 `code, ts, seq` 로 결정적이다.
- `QUOTES`(`:80-91`): `bid1..10`, `bidqty1..10`, `ask1..10`, `askqty1..10`(모두 int32), `total_bid_qty`·`total_ask_qty`(int64). 정렬은 기본 `code, ts` 다. 같은 초에 스냅샷이 여럿이면 순서가 정해지지 않는다(§7 F-5).
- `MINUTE_BARS`(`:93-100`): `open..close` int32, `volume` int64, `trade_value` float64(원 단위).

### 3.3 `_sec(t)` (`intraday.py:111-112`)

`time` → 자정부터의 초. `REGULAR_FIRST_BAR` 는 32400, `REGULAR_LAST_BAR` 는 55920.

### 3.4 `TS_UNIT` (`intraday.py:116`)

`pd.__version__` 의 주 버전으로 정한다. pandas 가 파이썬 `datetime` 을 받을 때 쓰는 단위와 맞춰 `read_sql` 결과와 dtype 이 같도록 한다.

### 3.5 `_today_kst()`·`is_closed_day(day, *, today)` (`intraday.py:119-125`)

`datetime.now(KST).date()` 를 쓴다. 닫힌 날은 KST 오늘보다 **이전**이다. 자정이 지나자마자 전날은 "닫힌 날"이 된다(§7 F-1). `day` 를 str 로 주면 `date` 와 비교하다 `TypeError` 가 난다.

### 3.6 `CodeDay` (`intraday.py:128-235`)

- **필드**: `dataset`, `day`, `codes`(정렬된 `<U6`), `ptr`(int64, 길이 `n_codes+1`), `cols`(열 이름 → 행 길이 배열, `sec` 포함), `_index`(코드 → 위치, `compare=False`).
- **`__post_init__`**(`:141-148`):
  1. `len(ptr) == len(codes)+1` 인지 검사한다.
  2. `n = ptr[-1]` 와 모든 열 길이가 같은지 검사한다.
  3. `_index` 를 채운다. frozen 이지만 dict 를 변경하는 것이라 허용된다.
  - `ptr` 의 단조성, `ptr[0]==0`, `codes` 정렬·유일성은 **검사하지 않는다**. `_from_db`·`subset`·`regular_session` 이 보장하는 생성 계약이다.
- `__len__`(`:150-151`): `ptr[-1]`. `__contains__`·`__iter__`(`:153-157`): `_index` 기반이고 순서는 `codes` 순서다.
- `n_codes`, `columns`(`cols` 키 순서), `nbytes`(열·ptr·codes 바이트, mmap 이면 매핑 크기)(`:159-170`).
- `rows(code)`(`:172-174`): 없는 코드면 `KeyError`.
- `get(code)`(`:176-179`): 열별 슬라이스 뷰. mmap 이면 읽기 전용 뷰다.
- `items()`(`:181-183`): `(code, get(code))` 생성기.
- `ts(sec)`(`:185-192`): `day` 자정(s)에 `sec` 초를 더해 `datetime64[TS_UNIT]` 로 만든다. 시간대 없는 KST 벽시계다.
- `frame(code=None, columns=None)`(`:194-215`):
  1. `names` = 요청 열에서 `sec` 를 뺀 것(`:199`).
  2. `code` 를 주면 그 슬라이스만 쓰고 `code` 열은 없다(`:200-202`). `None` 이면 하루 전체이고, `np.repeat(arange, diff(ptr))` 로 범주형 `code` 열을 만든다(`:203-210`).
  3. `ts` 를 복원한다(`:211`). 정수 열은 `int64` 로 올린다(int32 끼리 곱해 넘치는 일을 막는다). 실수는 그대로 쓴다(`:212-214`).
  - 존재하지 않는 열 이름이면 `KeyError`.
- `subset(codes)`(`:217-235`):
  1. 있는 코드만 정렬·중복 제거한다(`:219`).
  2. 각 범위를 `np.arange` 로 펼쳐 `take` 색인을 만든다(`:220-226`).
  3. `ptr` 을 누적합으로 다시 만든다(`:227-228`).
  4. 열마다 `np.asarray(v)[take]` 로 **복사**한다(mmap → 힙)(`:234`).
  - 없는 코드는 조용히 빠진다. 복잡도는 O(선택 행 수 + 코드 수). 코드 목록 처리는 Python 리스트 컴프리헨션이다.

### 3.7 `_select(spec, day, codes)` (`intraday.py:238-245`)

```
SELECT code, ts, <spec.names> FROM <spec.table>
WHERE ts >= 'YYYY-MM-DD' AND ts < 'YYYY-MM-DD(+1)' [AND code IN ('...',...)]
ORDER BY <spec.order>
```

날짜 리터럴은 timestamp 자정과 비교된다. `ts` 가 naive `timestamp`(KST 벽시계)라는 전제다. 표·열 이름은 스펙 상수이고, 값은 `sql_literal`/`code_list` 로 넣는다.

### 3.8 `_compact(values, dtype, name)` (`intraday.py:248-259`)

- **목적**: int64·float64 로 받은 열을 저장 자료형으로 줄인다. 범위를 넘으면 조용히 wrap 되지 않고 실패하게 한다.
- **알고리즘**: 정수 대상이면 (1) 실수 원본에 NaN 이 있으면 `ValueError`(NULL), (2) `iinfo` 범위를 벗어나면 `OverflowError`, (3) 실수 원본이 정수가 아니면 `ValueError`(`:251-258`). 그다음 `astype` 하고 C 연속 배열로 만든다(`:259`).
- **엣지**: sqlite 경로에서 정수 열에 `None` 이 섞이면 원본이 object dtype 이라 위 검사들을 건너뛰고, `a.min()` 이 `TypeError` 를 낸다. 값이 모두 정수형 Python int 면 object → int 변환이 그대로 된다. 실수 대상(`strength`, `trade_value`)은 검사 없이 `float64` 로 둔다(NaN 허용).

### 3.9 `_from_db(spec, day, codes, conn)` (`intraday.py:262-296`)

- **알고리즘**:
  1. dtypes: `code` 는 `"category"`(행마다 Python str 을 만들지 않는다). Postgres 면 정수 열은 `int64`, 실수 열은 `float64` 로 받는다(`:269-273`). 주석(`:266-268`)대로 pandas C 파서에 int32·int8 을 바로 주면 범위를 넘을 때 조용히 wrap 된다(3e9 → −1.29e9). int64 로 받으면 NULL 이 파싱 실패로 드러난다.
  2. `fetch_frame(conn, _select(...), names, dtypes, timestamps=("ts",))`(`:274`).
  3. `code`: 범주 → `<U6` 배열 → `cat.codes` 로 펼친다(`:275-277`). NULL 코드면 `cat.codes == -1` 이 마지막 범주를 가리킨다(§7 F-4).
  4. `ts` 를 `datetime64[us]` 로 바꾼 뒤 초 단위로 내린다. 소수 초가 있으면 `ValueError`(`:278-281`).
  5. `sec = ts − day 자정` 을 int64 로 구하고, `[0, 86400)` 밖이면 `ValueError`(`:282-285`).
  6. 코드가 비감소인지 검사한다(`:286-287`). `ts` 의 정렬은 검사하지 않는다(SQL `ORDER BY` 를 믿는다).
  7. 코드가 바뀌는 지점에서 `starts` 를 구해 `codes = code[starts]`, `ptr = [starts, n]` 을 만든다(`:288-291`).
  8. `sec` 를 int32 로, 각 열을 `_compact` 로 줄인다(`:292-295`).
- **출력**: `{"codes": <U6(C), "ptr": int64(C+1), "sec": int32(N), <열>: 저장 자료형(N)}`.
- **엣지**:
  - 0행이면 `starts` 는 빈 배열, `ptr = [0]`. 빈 CodeDay 가 유효하게 만들어진다.
  - tz-aware `ts`(timestamptz)면 UTC 로 바뀌어 `sec` 가 음수가 되거나 범위를 벗어나므로 `rows outside the day` 로 크게 실패한다.
  - Postgres 의 `ORDER BY code` 콜레이션이 numpy 문자열 비교와 다르면 크게 실패한다(조용한 오배치는 아니다).

### 3.10 `_wrap(spec, day, parts, columns)` (`intraday.py:299-303`)

`sec` 와 요청 열만 골라 `CodeDay` 를 만든다. 요청하지 않은 열은 버린다. 캐시에서는 애초에 읽지 않는다.

### 3.11 `load_day(...)` (`intraday.py:306-377`)

- **알고리즘**:
  1. `datetime` 이면 `.date()`(`:333-334`). str 은 변환하지 않는다(§7 F-6).
  2. `codes` 가 str 이면 `TypeError`, 아니면 `list` 로 바꾼다(`:335-338`).
  3. `want` 열을 검증한다. 스펙에 없는 열은 `KeyError`, `sec` 는 빼고 항상 포함한다(`:339-343`).
  4. `codes == []` 면 빈 CodeDay 를 반환하고 DB·캐시를 건드리지 않는다(`:344-345`).
  5. 캐시를 고른다. `store is False` 이거나 **닫힌 날이 아니면** None, `None`·`True` 면 기본 `ColumnStore(spec.name, version)`, 그 밖은 주어진 store(`:346-352`).
  6. 키는 `day.isoformat()` 이고, 필요한 열 `full = codes, ptr, sec, *spec.names` 다(`:353-354`).
  7. `fetch(sel)` 은 `conn` 이 없으면 열고 닫는다(`:356-363`).
  8. 캐시가 없으면 `fetch(codes)`(그 종목만 쿼리)를 `_wrap` 해 반환한다(`:365-366`).
  9. `refresh` 이거나 전체 열이 없으면 `lock` 을 잡고 다시 확인한다(`:367-370`). `fetch(None)` 으로 **하루 전체**를 받고, 0행이면 캐시하지 않고 그대로 반환한다(`:371-374`). 아니면 `_write_day` 로 새 세대를 쓴다(`:375`).
  10. `_read_day` 로 읽어 `_wrap` 하고(`:376`), `codes` 가 있으면 `subset` 을 적용한다(복사)(`:377`).
- **엣지**:
  - *오늘*: 매번 DB 를 읽는다. `codes` 를 주면 그 종목만 쿼리한다.
  - *닫힌 날 캐시 미스*: `codes` 가 있어도 하루 전체를 받아 저장한다(독스트링 `:321`).
  - *빈 날*: 캐시하지 않는다. 다음에 다시 묻는다(백필이 보인다).
  - *부분 날*: 행이 1개라도 있으면 캐시하고 그 뒤로 DB 를 보지 않는다(§7 F-1).
  - *`refresh=True` + DB 가 빔*: 빈 결과를 반환하지만 기존 캐시는 그대로 둔다. 다음 일반 호출은 옛 캐시를 다시 낸다.
  - *손상 캐시*: `_read_day` 예외가 그대로 올라간다. `refresh=True` 로만 복구된다.
- **부수효과**: 디스크 쓰기, flock, DB 연결.
- **복잡도**: 미스면 하루 전체 COPY 와 O(N) 변환, 적중이면 열마다 mmap 열기. `codes` 를 주면 O(선택 행) 복사가 더해진다.

### 3.12 `_empty(spec)` (`intraday.py:380-387`)

빈 `codes`(`<U6`), `ptr=[0]`, 빈 `sec`(int32)와 스펙 자료형의 빈 열들.

### 3.13 `_write_day(cache, key, parts)` (`intraday.py:390-394`)

행 열(`sec` + 스펙 열)은 `columns` 로, `codes`·`ptr` 는 `aux` 로 넣어 `replace=True, locked=True` 로 쓴다.

### 3.14 `_read_day(cache, key, want, *, mmap)` (`intraday.py:397-400`)

`codes`·`ptr` 는 힙으로 읽고(첫 `read`), `sec`·`want` 는 mmap 으로 읽는다(두 번째 `read`). 두 호출이 각자 메타를 읽어 세대가 섞일 수 있다(§7 F-2).

### 3.15 `load_ticks`·`load_quotes`·`load_minute_bars` (`intraday.py:403-450`)

- `load_ticks`: `load_day(TICKS, ...)`.
- `load_quotes`: `levels ∉ [1,10]` 이면 `ValueError`. `columns` 를 주지 않았으면 `bid/bidqty/ask/askqty` 의 1..levels 를 요청한다(`:413-419`). `total_*_qty` 는 기본 요청에 들어가지 않는다. 호출자가 `columns` 를 주면 `levels` 는 조용히 무시된다. 캐시는 10단계 전체를 저장한다.
- `load_minute_bars`: `session` 을 검증한 뒤 `load_day(MINUTE_BARS)` 를 부르고, `"regular"` 면 `regular_session` 을 적용한다(`:447-450`). 캐시는 하루 전체(애프터마켓 포함)를 저장한다.

### 3.16 `regular_session(bars)` (`intraday.py:422-434`)

- **알고리즘**: `keep = 32400 ≤ sec ≤ 55920`(`:429-430`). `cs = [0, cumsum(keep)]` 로 `ptr` 를 남은 행 기준으로 옮긴다(`:431-432`). 열마다 `[keep]` 으로 복사한다(`:433`). 원 `codes` 를 그대로 유지하므로 정규장 행이 없는 종목도 0행으로 남는다(테스트의 777777 사례).
- **엣지**: `sec` 는 봉 **시작** 시각이다. 15:32 봉은 포함하고 15:35 장후 시간외와 16:00~ 애프터마켓은 뺀다. 09:00 이전 봉(장전 시간외 08:30~08:40 등)도 뺀다. 틱·호가에 쓰면 15:32:59 까지 포함된다. 함수가 데이터셋을 가리지 않는다(분봉 의미로 설계됐다).
- **복잡도**: O(N).

## 4. 데이터 흐름 명세

### 4.1 DB → 캐시 → 반환

```
DB 표 ticks | quotes | minute_bars   (ts: naive timestamp, KST 벽시계)
   │  _select: SELECT code, ts, <열> WHERE ts∈[day, day+1) [AND code IN] ORDER BY code, ts[, seq]
   ▼
fetch_frame → COPY CSV → read_csv(code=category, 정수=int64, 실수=float64) → ts=to_datetime(ISO8601)
   ▼
_from_db: code(<U6), sec=int32(ts−자정), 소수 초·하루 밖·코드 정렬 검사, starts→codes/ptr,
          _compact(범위·NULL·정수성 검사 후 int32/int8/int64/float64)
   ▼  (닫힌 날 && 행>0)
ColumnStore(spec.name, v{spec.version}) key="YYYY-MM-DD"
   meta.json + g{n}/ sec.npy(int32,N) <열>.npy(N) codes.npy(<U6,C) ptr.npy(int64,C+1)
   ▼
_read_day: codes, ptr(heap) + sec, want(mmap "r")
   ▼
CodeDay(dataset, day, codes, ptr, cols={sec, want...})  → subset(codes)(복사) → regular_session(복사)
```

### 4.2 열 자료형(저장 = 반환)

| 데이터셋 | 열 | dtype | 모양 |
|---|---|---|---|
| 공통 | `sec` | int32 | (N,) |
| 공통 | `codes` / `ptr` | `<U6` / int64 | (C,) / (C+1,) |
| ticks | `seq, price, best_bid, best_ask` / `volume, cum_volume` / `side` / `strength` | int32 / int64 / int8 / float64 | (N,) |
| quotes | `bid*, bidqty*, ask*, askqty*` / `total_bid_qty, total_ask_qty` | int32 / int64 | (N,) |
| minute_bars | `open, high, low, close` / `volume` / `trade_value` | int32 / int64 / float64 | (N,) |

### 4.3 캐시 키와 무효화

- 키는 날짜 하나다. 범위·종목 부분집합은 키가 되지 않는다(항상 하루 전체 저장).
- 무효화 조건은 `refresh=True` 하나다. 스키마를 바꾸면 `DatasetSpec.version` 을 올린다. 자동 지문은 없다.
- 오늘(KST)은 캐시하지 않는다. 행이 0인 날도 캐시하지 않는다.

## 5. 상태·동시성·I/O

- **환경 변수**: 직접 읽지 않는다. 간접으로 `KQC_DATA`(store), `KR_QUANT_DB`/`KQC_ENV_FILE`(conn 이 없을 때 db) 를 쓴다.
- **잠금**: 캐시 미스 때 키 잠금 안에서 다시 확인하므로 16개 워커가 같은 날을 동시에 DB 에서 받지 않는다(`:367-375`).
- **원자성**: 새 세대에 다 쓴 뒤 메타를 교체한다(store). 읽기는 두 번의 `read` 로 나뉘어 있다(§7 F-2).
- **DB 연결**: `conn` 이 없으면 미스일 때만 열고 닫는다(`:356-363`). 캐시가 적중하면 DB 를 건드리지 않는다(`test_ticks_cache_and_parity` 가 `_no_db` 로 확인).
- **SQL 안전성**: 표·열 이름은 `DatasetSpec` 상수다. 단 `DatasetSpec` 은 공개 클래스라 호출자가 임의의 `table`/`columns` 로 만든 스펙을 넘기면 그 문자열이 그대로 SQL 에 들어간다. 날짜·코드는 `sql_literal` 로 넣는다.
- **메모리**: mmap 열은 페이지 캐시를 공유한다. `subset`·`regular_session`·`frame` 은 힙 복사를 만든다.

## 6. 불변 조건과 계약

1. `ptr[0] == 0`, `ptr` 비감소, `ptr[-1] == len(cols[*])`. `codes` 는 정렬된 고유 `<U6` 이다(생성 경로가 보장하고, `__post_init__` 은 길이만 검사한다).
2. 종목 `i` 의 행은 `ts`(틱은 `seq` 까지) 오름차순이다. SQL `ORDER BY` 에 기댄다.
3. `sec ∈ [0, 86400)` 이고 정수 초다. 소수 초가 있으면 거부한다.
4. 정수 열 값은 DB 값과 같다. 범위를 넘거나 NULL 이면 거부한다. 실수 열(`strength`)은 DB 값과 비트 동일하다(독스트링 "피처 골든", 옵트인 PG 테스트가 대조).
5. 캐시 경로와 비캐시 경로의 결과가 같다(`test_ticks_cache_and_parity`).
6. mmap 결과는 읽기 전용이다.

## 7. 리뷰 소견

**F-1 [Medium] "닫힌 날" 캐시에 완전성 검사가 없어 부분 수집일이 영구 고정된다**
- 위치: `intraday.py:123-125`, `:347`, `:367-375`.
- 문제: 자정(KST)이 지나면 전날이 바로 "닫힌 날"이 되고, 행이 1개라도 있으면 하루 전체를 캐시한다. 그 뒤로는 DB 를 다시 보지 않는다. 수집기가 장중에 죽었다가 다음 날 백필하거나, 자정 직후 재처리가 진행 중이거나, guide.md 가 적은 분봉 소급 재수집이 일어나면, 그 전에 읽은 워커가 만든 부분 캐시가 `refresh=True` 를 누군가 부를 때까지 남는다. 빈 날은 캐시하지 않는 방어(M1)가 "부분 날"은 덮지 못한다. 결과는 조용히 틀린 백테스트 입력이다.
- 제안: 일봉처럼 가벼운 지문(`count(*), max(ts)`)을 메타 `info` 에 저장하고, 옵션(`verify=True`, 또는 저장 후 N일 동안만)으로 다시 대조한다. 또는 "닫힌 날"을 `day < today − 1` 이나 수집 완료 마커 뒤로 늦춘다. 정책을 바꾸는 것이라 기본값 변경 대신 옵션으로 낸다.

**F-2 [Low] `_read_day` 가 `codes/ptr` 와 열 데이터를 서로 다른 세대에서 읽을 수 있다**
- 위치: `intraday.py:397-400`.
- 문제: 두 번의 `cache.read` 가 각자 메타를 읽는다. 다른 프로세스가 `refresh=True` 로 같은 날을 교체하는 순간에 읽으면 `ptr` 는 옛 세대, `sec`·열은 새 세대에서 온다. 행 수가 다르면 `__post_init__` 이 `ValueError` 로 막는다. 행 수가 같고 종목 경계만 다르면(일부 종목 행이 재수집으로 이동) 조용히 잘못 잘린다.
- 제안: store 에 한 스냅샷 다중 모드 읽기를 추가하고(store 리뷰 F-2), 여기서 한 번에 읽는다.

**F-3 [Low] 손상 캐시에서 자동 복구되지 않는다**
- 위치: `intraday.py:367`, `:376`.
- 문제: `has` 는 메타만 본다. 열 파일이 잘렸거나 없으면 `_read_day` 가 매 호출 예외를 낸다. `refresh=True` 를 알고 있어야 복구할 수 있다.
- 제안: `_read_day` 예외 때 잠금을 잡고 한 번 다시 받는 경로를 둔다. 아니면 오류 메시지에 `refresh=True` 를 안내한다.

**F-4 [Low] `code` NULL 행이 마지막 종목으로 조용히 합쳐진다**
- 위치: `intraday.py:275-276`.
- 문제: `cat.codes` 의 `-1` 이 `np.asarray(categories)[-1]`, 곧 사전순 마지막 코드로 색인된다. Postgres `ORDER BY code` 는 NULL 을 끝에 두므로(ASC 기본 NULLS LAST) 정렬 검사(`:286`)도 통과한다. 결과적으로 NULL 행이 마지막 종목의 행으로 붙는다. 스키마에서 `code` 가 NOT NULL 이면 일어나지 않지만, 코드는 그것을 검사하지 않는다.
- 제안: `if (cat.codes < 0).any(): raise ValueError("NULL code")`.

**F-5 [Info] 호가 정렬 키 `(code, ts)` 가 유일하지 않으면 행 순서가 쿼리마다 달라질 수 있다**
- 위치: `intraday.py:80-91`(기본 `order`), `:245`.
- 문제: 틱은 `seq` 로 순서가 결정되지만 호가는 `code, ts` 뿐이다. `(code, ts)` 유일성이 스키마로 보장되지 않으면 같은 초의 스냅샷 순서가 비결정적이다. 그러면 "초당 마지막 호가"처럼 순서에 기대는 피처가 캐시 경로(한 번 고정)와 오늘 경로(매번 쿼리)에서 달라질 수 있다.
- 제안: 표에 순서 열(수신 seq 등)이 있으면 `order` 에 더한다. 없으면 독스트링에 전제를 적는다.

**F-6 [Low] `load_day(day="YYYY-MM-DD")` 가 정규화되지 않는다**
- 위치: `intraday.py:333-334`, `:125`.
- 문제: `daily` 는 `_as_day` 로 str 을 받는데 여기서는 `datetime` 만 변환한다. str 을 주면 `is_closed_day` 에서 `TypeError: '<' not supported` 가 난다. `store=False` 면 `sql_literal("2026-10-07")` 가 `ValueError` 를 낸다. 같은 패키지 안에서 인터페이스가 어긋난다.
- 제안: `daily._as_day` 와 같은 정규화를 쓴다.

**F-7 [Info] `load_quotes(columns=...)` 가 `levels` 를 조용히 무시한다**
- 위치: `intraday.py:415-418`.
- 제안: 둘 다 주면 `ValueError` 를 내거나 문서에 명시한다.

**F-8 [Info] `regular_session` 이 0행 종목을 남기고 데이터셋을 가리지 않는다**
- 위치: `intraday.py:429-434`.
- 문제: `code in bars` 가 참인데 `get(code)` 는 빈 배열이다. 틱이나 호가에 쓰면 15:32:59 까지 포함한다. 설계 의도(종목 순서 유지)와 맞지만 소비자가 놀랄 수 있다.

## 8. 테스트 커버리지

- `tests/data/test_data_layer.py`(sqlite):
  - `test_ticks_cache_and_parity`: 캐시 저장, 적중 시 DB 미접촉, `columns`·`codes` 부분집합, `read_sql` 대조.
  - `test_today_is_not_cached`, `test_quotes_levels_and_grid_parity`, `test_minute_bars`.
  - `test_null_and_fraction_refused`: NULL·소수 값 거부.
- `tests/data/test_data_review_fixes.py`:
  - `test_pg_path_reads_int64_then_range_checks`(`_FakePg`, Postgres dtypes 분기와 `OverflowError`).
  - `test_empty_day_not_cached_and_refresh`(빈 날 미캐시, 백필, `refresh`), `test_subsecond_timestamps_refused`, `test_codes_argument_is_strict`.
- `tests/data/test_regular_session.py::test_regular_session_drops_aftermarket`: 15:35·16:00~ 제거, 애프터마켓 전용 종목은 0행, 잘못된 `session` 거부.
- `tests/data/test_pg_integration.py::test_copy_path_matches_read_sql`(옵트인): psycopg·psycopg2 COPY 경로와 `read_sql` 비트 대조.
- **테스트되지 않은 경로**:
  - 부분 수집일 캐시(F-1), 교체 중 읽기(F-2), 손상 열 파일(F-3), NULL `code`(F-4).
  - 하루 밖 `ts`(`rows outside the day`), 코드 정렬 위반 오류, `subset` 에 없는 코드만 준 경우.
  - `frame(code=None)` 의 범주 열, `CodeDay.__post_init__` 길이 오류.
  - `load_day(day=str)`, `mmap=False` 경로.
