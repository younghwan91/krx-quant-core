# `src/krx_quant_core/market/calendar.py` — 심층 리뷰

> 기준 커밋 c25c58d · 170줄 · **관측된 거래일**로만 만드는 불변 거래일 달력 `TradingCalendar` 와, 휴장일 기사를 다음 거래일로 앞으로만 이월하는 `align_to_trading_days`.

## 1. 역할과 위치

- 시장 규칙층의 날짜 축. 휴장일 표를 하드코딩하지 않는다 — 임시공휴일·선거일을 손으로 적으면 조용히 틀리고, 틀린 휴장일 하나가 "전 거래일" 을 밀어 lookahead·라벨 누락을 만든다(`calendar.py:3-6`). 대신 DB 에 가격 행이 있는 날을 달력으로 쓰고, 관측 범위 밖은 추측하지 않고 `LookupError` 를 던진다(`:8-9`).
- 의존: `bisect`, `datetime`, `pandas`.
- 사용처:
  - `data/daily.py:47` → `:954` 이후 `trading_calendar(...)` 가 `SELECT DISTINCT date FROM daily_bars` 결과(`datetime64[D]` 배열)로 `TradingCalendar` 를 만들어 KST 하루 단위로 메모·디스크 캐시한다.
  - `market/__init__.py:3` 재수출(`TradingCalendar`, `align_to_trading_days`).
  - `align_to_trading_days` 는 scalp-it `news/calendar.py` 의 이식(`:136`)으로, src 안의 다른 사용처는 없다(소비 레포 전용).

## 2. 공개 API 표

`__all__ = ["PUBLISHED_COLUMN", "TradingCalendar", "align_to_trading_days"]` (`:20`)

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `TradingCalendar(days)` | `__init__(self, days: Iterable[date|datetime|str])` (`:37`) | 인스턴스 | `_as_date` 변환 실패 시 `ValueError`/`TypeError` | `__slots__`, 불변 |
| `.from_dates` | `classmethod (dates) -> TradingCalendar` (`:42`) | | | 생성자 별칭 |
| `.sessions` | property `-> tuple[date, ...]` (`:48`) | 정렬된 고유 날짜 | | |
| `.first` / `.last` | property `-> date` (`:52`, `:56`) | | 빈 달력 `LookupError` | |
| `__len__`, `__iter__`, `__contains__`, `__repr__` | (`:59-74`) | | `__contains__` 는 예외 없음 | |
| `.is_session(d)` | `-> bool` (`:82`) | | 변환 실패 시 예외 | 범위 밖 False |
| `.previous_session(d)` | `-> date` (`:86`) | `d` 미만 마지막 | `LookupError` | 당일 제외 |
| `.next_session(d)` | `-> date` (`:94`) | `d` 초과 첫 | `LookupError` | 당일 제외, 추측 금지 |
| `.sessions_between(start, end)` | `-> list[date]` (`:102`) | 양끝 포함 | | `start>end` 면 `[]` |
| `.offset(d, n)` | `-> date` (`:111`) | n 거래일 이동 | `ValueError`(비거래일), `LookupError`(범위 밖) | |
| `PUBLISHED_COLUMN` | `"published_date"` (`:130`) | | | 재수출 안 됨 |
| `align_to_trading_days` | `(articles: pd.DataFrame, calendar: pd.Series) -> pd.DataFrame` (`:133`) | 이월된 프레임 | `KeyError`(`date` 열 없음) | 앞으로만 이월 |
| `_as_date` | private (`:23`) | `date` | `ValueError`(파싱 실패) | |

## 3. 함수·클래스별 상세

### 3.1 `_as_date(value)` (`:23-29`)
- 목적: `date`/`datetime`(+`pd.Timestamp`)/ISO 문자열을 `date` 로.
- 단계: `datetime` 이면 `.date()` (`:25-26`, `datetime` 이 `date` 의 하위형이라 먼저 검사해야 한다); `date` 면 그대로(`:27-28`); 그 밖은 `pd.Timestamp(value).date()` (`:29`) — `np.datetime64`, 문자열, 정수(epoch ns) 가 여기로 온다.
- 엣지: tz-aware `datetime` 은 **자기 시간대의** 날짜를 쓴다(KST 로 바꾸지 않음, 소견 1). 파싱 불가 문자열 → `ValueError`(pandas `DateParseError`). `None` → `pd.Timestamp(None)` 이 `NaT` 이고 `NaT.date()` 의 결과가 그대로 흘러간다(검증 없음).
- 복잡도 O(1)이나 `pd.Timestamp` 생성 비용이 있다.

### 3.2 `TradingCalendar.__init__(days)` (`:37-39`)
- 단계: 모든 값을 `_as_date` → `set` 으로 중복 제거 → `sorted` → `tuple` (`:38`); `frozenset` 사본(`:39`).
- 복잡도 O(N log N) 시간, O(N) 공간. `data.daily` 경로에서는 `np.datetime64` 원소마다 `pd.Timestamp` 를 만든다(N≈4천, 무시 가능).
- `__slots__ = ("_days", "_set")` (`:35`) — 속성 추가 불가. 불변성은 관례(`_days` 를 바꾸지 않음)로 지켜진다.

### 3.3 기본 속성·매직 메서드 (`:47-79`)
- `sessions` 는 내부 튜플 그대로 반환(튜플이라 안전). `first`/`last` 는 `_require_nonempty()` (`:76-79`)로 빈 달력에서 `LookupError("trading calendar is empty")`.
- `__contains__` (`:65-69`) 는 `_as_date` 의 `TypeError`/`ValueError` 를 삼켜 False — 반면 `is_session` (`:82-84`)은 같은 입력에 예외를 던진다(소견 3).
- `__repr__` (`:71-74`): 빈 달력 `TradingCalendar(empty)`, 아니면 `TradingCalendar(first..last, n=N)`.

### 3.4 `previous_session(d)` (`:86-92`)
- `bisect_left(_days, day)` 로 `day` 이상 첫 위치 `i`; `i == 0` 이면 `LookupError`; 아니면 `_days[i-1]` — 당일이 거래일이어도 제외(엄격히 이전).
- 엣지: `d` 가 관측 범위보다 한참 뒤여도 마지막 거래일을 돌려준다(과거 방향은 "관측 안 된 날" 이 없다고 본다). 이것이 `data/daily.py:957-958` 의 "오늘이 아직 달력에 없어도 `previous_session(오늘)` 은 맞다" 의 근거다.

### 3.5 `next_session(d)` (`:94-100`)
- `bisect_right` 로 `day` 초과 첫 위치; 끝이면 `LookupError`(범위 밖을 추측하지 않음, `:95`).

### 3.6 `sessions_between(start, end)` (`:102-109`)
- `bisect_left(a)`·`bisect_right(b)` 로 슬라이스 → `list`. 양끝 포함, `start > end` 면 `lo > hi` 라 빈 목록.

### 3.7 `offset(d, n)` (`:111-125`)
- 단계: `d` 가 거래일이 아니면 `ValueError` (`:120-121`) — 휴장일 기준 이동은 이월 규칙(당일 포함 여부)에 따라 답이 갈리므로 호출부가 먼저 정한다(`:114-116`). `i = bisect_left + n`, 범위 밖이면 `LookupError` (`:122-124`).
- 엣지: `n=0` → `d` 자신. 음수 n 은 과거로.

### 3.8 `align_to_trading_days(articles, calendar)` (`:133-170`)
- 목적: 기사 `date` 를 그날 이후 첫 거래일로(당일이 거래일이면 그대로). 이월은 **앞으로만**(뒤로 당기면 lookahead, `:140-141`). 이 단계가 없으면 주말·공휴일 기사가 `adv=NaN` 으로 유동성 필터에서 조용히 탈락한다(`:136-138`).
- 단계:
  1. `out = articles.copy()` (`:152`); `published_date` 열이 없으면 `date` 를 복사(`:153-154`) — 이미 있으면 그 열을 원 게재일로 쓴다(재실행 멱등).
  2. 빈 프레임이면 그대로 반환(`:156-157`).
  3. `trading_days = pd.Index(pd.to_datetime(pd.Series(calendar)).unique()).sort_values()` (`:159`); 비었으면 0행 반환(`:160-161`).
  4. `published = pd.to_datetime(out["published_date"])` (`:163`), `position = trading_days.searchsorted(published, side="left")` (`:165`) — 거래일이면 자기 위치, 휴장일이면 다음 거래일.
  5. `within = position < len(trading_days)` (`:166`); 범위 밖(마지막 거래일 이후) 기사는 **버린다**(`:149-150`, `:168`).
  6. `out["date"] = trading_days[position[within]]` (`:169`), 인덱스 재설정(`:170`).
- 출력: `date` 가 `datetime64` 타임스탬프(입력이 `date` 객체였어도), `published_date` 원본 보존, 나머지 열 보존.
- 엣지: `published_date` 가 시각을 포함하면(예 `2026-03-02 18:00`) 같은 날 00:00 거래일 타임스탬프보다 커서 **다음 거래일**로 간다(장 마감 후 기사 이월로 보면 합리적이지만 명시되지 않음). 기사와 달력의 tz 가 다르면 `searchsorted` 가 `TypeError`. `NaT` 게재일은 명시 처리 없음 — numpy 정렬 규약상 NaT 는 가장 큰 값으로 취급되어 범위 밖으로 버려지는 것으로 보이나 실행 확인은 안 했다(소견 4).
- 복잡도 O((A + C) log C).

## 4. 데이터 흐름 명세

```
DB daily_bars DISTINCT date (datetime64[D]) ─→ data.daily.trading_calendar ─→ TradingCalendar(_days: tuple[date])
                                                                            ├→ previous_session/next_session/offset (date)
                                                                            └→ sessions_between (list[date])
기사 DataFrame[date(+published_date), …] + 거래일 Series ─→ align_to_trading_days
     └→ DataFrame[date=datetime64 거래일, published_date=원 게재일, …]  (범위 밖 행 제거)
```

타입 주의: 달력 메서드는 `datetime.date` 를 돌려주고, `align_to_trading_days` 는 `datetime64[ns]` 열을 만든다 — 둘을 섞어 비교하면 pandas 버전에 따라 동작이 다르다.

## 5. 상태·동시성·I/O

- 인스턴스 상태는 생성 후 바뀌지 않는다(`__slots__` + 튜플/frozenset). 스레드 안전.
- I/O 없음(달력 데이터 조달은 `data.daily` 몫).

## 6. 불변 조건과 계약

- **관측 범위 밖을 추측하지 않는다**: `next_session` 은 마지막 관측일 뒤에서 `LookupError`. 주말 건너뛰기 같은 추론을 넣으면 안 된다(`:8-9`).
- `offset` 은 비거래일 입력을 거부한다(이월 규칙은 호출부 결정).
- `align_to_trading_days` 는 **앞으로만** 이월하고 범위 밖 기사는 버린다. scalp-it 원본과 결과가 같아야 한다(정확한 이식, `:136`).

## 7. 리뷰 소견

1. **[Low] tz-aware 타임스탬프를 자기 시간대 날짜로 자른다** — `calendar.py:25-26`. 트리거: `cal.is_session(pd.Timestamp("2026-03-02 23:30", tz="UTC"))` 는 KST 로 03-03 08:30 이지만 `2026-03-02` 로 판정된다. `previous_session`·`offset` 도 하루 어긋난다. 이 패키지는 `market.session` 에서 "naive=KST" 를 규약으로 삼으므로, tz-aware 값은 `value.astimezone(KST).date()` 로 맞추는 편이 일관적이다. naive·date 입력의 결과는 바뀌지 않는다.
2. **[Info] 반환 날짜 타입 불일치** — 달력 메서드는 `datetime.date`(`:38`), `align_to_trading_days` 는 `datetime64` (`:169`). 같은 모듈의 두 API 결과를 직접 비교·조인하면 타입이 갈린다. docstring 에 출력 dtype 을 명시하면 충분하다(이식 동작 보존).
3. **[Info] `__contains__` 와 `is_session` 의 예외 처리 불일치** — `calendar.py:65-69` vs `:82-84`. `"garbage" in cal` 은 False, `cal.is_session("garbage")` 는 `ValueError`. 의도(연산자는 안전, 메서드는 엄격)라면 docstring 에 적는다.
4. **[Info] `NaT` 게재일 처리 미정** — `calendar.py:163-169`. NaT 행이 버려지는지, 어떤 날로 가는지 코드·docstring·테스트 어디에도 정해져 있지 않다. 조용히 사라지는 기사는 이 함수가 막으려던 바로 그 실패 유형이다(`:136-138`). 제안: NaT 행을 명시적으로 제거하고 개수를 `out.attrs` 에 남기거나 `ValueError`.
5. **[Info] 시각 포함 게재일은 다음 거래일로** — `calendar.py:165`. `side="left"` 는 같은 날 자정 타임스탬프보다 큰 값을 다음 거래일로 보낸다. 장중 기사(10:00)도 다음 거래일로 밀린다 — 보수적(lookahead 없음)이지만 docstring 의 "당일이 거래일이면 그대로" 와 다르다. 원본 동작이면 문서만 보강한다.

## 8. 테스트 커버리지

- `tests/market/test_trading_calendar.py` — 혼합 타입·중복·정렬(`:21`), Series 입력(`:31`), `is_session`(`:36`), 엄격한 이전/이후·범위 밖 `LookupError`(`:45,54`), 양끝 포함(`:63`), `offset`(`:71`), 빈 달력(`:83`); 기사 이월: 거래일 유지(`:114`), 토·일 → 월(`:120,126`), 주말 기사 합류(`:131`), 마지막 거래일 이후 제거(`:139`), 앞으로만(`:144`), 빈 입력(`:149`), 열 보존(`:155`), 빈 달력(`:162`).
- 미검증: tz-aware 입력, NaT 게재일, 시각 포함 게재일, `published_date` 가 이미 있는 재실행, `__contains__` 의 예외 삼킴.
