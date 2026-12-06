# `src/krx_quant_core/data/__init__.py` — 심층 리뷰

> 기준 커밋 c25c58d · 76줄 · `data` 패키지의 공개 표면. `daily`·`db`·`intraday`·`store` 에서 이름 32개를 다시 내보낸다.

## 1. 역할과 위치

- **층**: `krx_quant_core.data` 패키지 진입점. 독스트링(`__init__.py:1-9`)에 따르면 패키지는 공용 데이터 층(DB COPY 읽기, 열 단위 mmap 캐시, 하루치 장중 CSR, 일봉 패널, 거래일 달력)이다. 세 소비 레포의 로더(scalp-it 9벌, daytrade-it 4벌, swing-it 전 스크립트)를 대신하되 옵트인이다. 기존 어댑터를 깨지 않고 하나씩 갈아 끼운다.
- **드라이버**: `pip install "krx-quant-core[db]"`(psycopg) 또는 이미 깔린 psycopg2(`:4-5`). pyproject 의 `db` 추가 의존은 `psycopg[binary]>=3.1` 이다.
- **캐시 정책 요약**(`:7-8`): 위치는 `$KQC_DATA` 또는 `~/.kqc/data`. 장중은 닫힌 날만, 일봉은 지문이 같을 때만 캐시를 쓴다.
- **누가 import 하나**: 테스트가 `from krx_quant_core import data as D` 로 쓴다(`tests/data/test_data_layer.py:12`, `test_data_review_fixes.py:13`, `test_pg_integration.py:18`, `test_regular_session.py:16`). guide.md 의 예제도 `from krx_quant_core import data as D` 다. 최상위 `krx_quant_core/__init__.py` 에는 `data` 라는 문자열이 없다(grep), 즉 import 하지 않는다. 그래서 `import krx_quant_core` 만으로는 이 패키지가 로드되지 않는다.

## 2. 공개 API 표(`__all__`, `:43-76`)

| 이름 | 출처 | 종류 | 비고 |
|---|---|---|---|
| `AFTERMARKET_START` | `daily` | `date` 상수 | 2026-09-14 |
| `BASE_CLOSE_FROM` | `daily` | 튜플 | `base_price` 원천 우선순위 |
| `DAILY_COLUMNS` | `daily` | 튜플 | 일봉 값 6열 |
| `REGULAR_FLAGS` | `daily` | 튜플 | `regular_ok`, `close_ok` |
| `TRADE_VALUE_UNIT` | `daily` | int | 1,000,000(백만원) |
| `DailyPanel` | `daily` | 클래스 | code×date |
| `base_from_change` | `daily` | 함수 | 수급 항등식 기준가 |
| `base_price` | `daily` | 함수 | 가격제한 기준가 표 |
| `daily_panel` | `daily` | 함수 | 긴 프레임 → 패널 |
| `load_daily_bars` | `daily` | 함수 | 연도 지문 캐시 일봉 |
| `regular_session_bars` | `daily` | 함수 | 분봉 정규장 일봉 |
| `trading_calendar` | `daily` | 함수 | 관측 거래일 달력 |
| `connect` | `db` | 함수 | psycopg → psycopg2 |
| `fetch_frame` | `db` | 함수 | COPY CSV / 커서 |
| `is_postgres` | `db` | 함수 | |
| `resolve_dsn` | `db` | 함수 | `.env` 탐색 |
| `sql_literal` | `db` | 함수 | 허용 목록 리터럴 |
| `MINUTE_BARS`·`QUOTES`·`TICKS` | `intraday` | `DatasetSpec` | |
| `REGULAR_FIRST_BAR`·`REGULAR_LAST_BAR` | `intraday` | `time` | 09:00, 15:32(포함) |
| `CodeDay` | `intraday` | 클래스 | 종목별 CSR |
| `DatasetSpec` | `intraday` | 클래스 | |
| `is_closed_day` | `intraday` | 함수 | |
| `load_day`·`load_ticks`·`load_quotes`·`load_minute_bars` | `intraday` | 함수 | |
| `regular_session` | `intraday` | 함수 | |
| `ColumnStore` | `store` | 클래스 | |
| `default_root` | `store` | 함수 | |

- `__all__` 은 알파벳순(대문자 상수 → 클래스 → 함수)이고 `import` 목록과 정확히 같다. 32개 모두 import 되고, import 된 이름이 모두 `__all__` 에 있다.
- **다시 내보내지 않는 이름**:
  - `db.code_list`: `db.__all__` 에는 있지만 패키지에서 빠진다.
  - `db.DSN_ENV`, `db.ENV_FILE_ENV`, `store.ROOT_ENV`, `intraday.TS_UNIT`.
  - `risk_inputs` 모듈 전체. `scripts/validate_risk_model.py:25` 와 테스트는 `krx_quant_core.data.risk_inputs` 로 직접 import 한다.

## 3. 함수·클래스별 상세

이 파일에는 함수나 클래스 정의가 없다. 실행되는 문장은 import 4개(`:11-41`)와 `__all__` 할당(`:43-76`)뿐이다.

- **import 순서와 부수효과**:
  1. `.daily`(`:11-24`)가 먼저 로드되면서 `.db`, `.intraday`, `.store`, `..market.calendar`, `..market.session`, `..market.ticks` 를 끌어온다(`daily.py:47-52`).
  2. `market.ticks` 는 import 시점에 `kiwoom_client.tick_size` 의 밴드 표를 읽고 경계 값을 대조한다(`market/ticks.py:51-69`). 표가 어긋나면 `RuntimeError` 로 import 가 실패한다. 그래서 `from krx_quant_core import data` 는 `kiwoom-client`(필수 의존 `>=0.4.0`)가 정상이어야 한다.
  3. `intraday` 는 import 시점에 `TS_UNIT` 을 pandas 버전으로 정한다(`intraday.py:116`).
  4. `daily` 는 프로세스 전역 `_CAL_MEMO` 를 만든다(`daily.py:936`).
  - DB 연결, 파일 I/O, 환경 변수 읽기는 import 시점에 일어나지 않는다. psycopg 도 `connect()` 를 부를 때 지연 import 한다(`db.py:81-93`).
- **순환 import**: `daily → intraday → (db, store)`, `daily → (db, store)` 이고 `intraday` 는 `daily` 를 import 하지 않는다. 순환이 없다.

## 4. 데이터 흐름 명세

이 파일 자체는 데이터를 다루지 않는다. 패키지 전체 흐름은 다음과 같다(세부는 각 모듈 리뷰).

```
Postgres(KR_QUANT_DB)  ──COPY CSV──►  db.fetch_frame  ──►  daily / intraday 변환
                                                              │
                         store.ColumnStore ($KQC_DATA/{dataset}/v{n}/{key}/g{gen}/*.npy, meta.json)
                                                              │ mmap(r)
                         DataFrame(load_daily_bars) · DailyPanel · CodeDay · TradingCalendar
```

## 5. 상태·동시성·I/O

- import 시 상태: `_CAL_MEMO`(빈 dict), `TS_UNIT`, 호가 밴드 튜플(`market.ticks`). 쓰기 가능한 전역은 `_CAL_MEMO` 하나다.
- 환경 변수(`KR_QUANT_DB`, `KQC_ENV_FILE`, `KQC_DATA`)는 함수를 호출할 때 읽는다.

## 6. 불변 조건과 계약

1. `__all__` 과 import 목록이 같다. `from krx_quant_core.data import *` 가 정확히 이 32개를 낸다.
2. 공개 이름은 소비 레포가 정확히 핀해서 쓰는 API 다. 이름을 지우거나 바꾸면 릴리스 노트와 핀 올림 PR 이 필요하다(CLAUDE.md 릴리스 절차).
3. `risk_inputs` 를 패키지 import 에서 떼어 두는 것은 계약이다. 추가하면 `data` import 비용과 실패 표면이 늘어난다.

## 7. 리뷰 소견

**F-1 [Info] `code_list` 가 `db.__all__` 에는 있지만 패키지 공개 표면에는 없다**
- 위치: `__init__.py:25`, `db.py:26`.
- 문제: 소비 레포가 같은 검증 규칙으로 IN 목록을 만들려면 `krx_quant_core.data.db.code_list` 로 내부 경로를 써야 한다. `sql_literal` 은 내보내는데 짝인 `code_list` 는 빠져 있어 일관되지 않다.
- 제안: `code_list` 를 다시 내보내거나 `db.__all__` 에서 뺀다. 의도를 하나로 맞춘다.

**F-2 [Info] `TS_UNIT` 을 내보내지 않지만 반환 dtype 이 그것에 달려 있다**
- 위치: `__init__.py:26-40`, `intraday.py:116`.
- 문제: `load_daily_bars` 의 `date`, `CodeDay.ts()`, `regular_session_bars` 의 dtype 이 pandas 주 버전(2 → ns, 3 → us)에 따라 달라진다. 소비 레포가 골든 비교에서 dtype 까지 대조하면 이 값을 알아야 하는데 공개 이름이 아니다.
- 제안: `TS_UNIT` 을 공개하거나 독스트링에 dtype 규칙을 적는다.

**F-3 [Info] 패키지 독스트링이 KRX 데이터 함정 기능을 언급하지 않는다**
- 위치: `__init__.py:1-9`.
- 문제: `base_price`·`regular_session_bars`·`session="regular"` 처럼 애프터마켓 대응 공개 이름이 늘었는데, 독스트링은 v0.7 시점 설명(로더 대체·캐시 위치)에 머물러 있다. guide.md "KRX 데이터 함정" 절로 가는 안내가 없다.
- 제안: 한두 줄과 guide 링크를 더한다.

## 8. 테스트 커버리지

- 위 테스트 파일 4개가 `D.<이름>` 으로 공개 이름 대부분을 직접 호출한다. `D.ColumnStore`, `D.load_*`, `D.daily_panel`, `D.trading_calendar`, `D.base_price`, `D.base_from_change`, `D.regular_session(_bars)`, `D.resolve_dsn`, `D.sql_literal`, `D.connect`(옵트인) 등이다.
- `tests/test_readme_quickstart.py` 에는 `data` 라는 문자열이 없다(grep) — README 빠른 시작은 이 패키지를 실행하지 않는다.
- **테스트되지 않은 경로**:
  - `__all__` 과 import 목록이 일치하는지 검사하는 테스트가 없다(지금은 일치).
  - `D.is_postgres`, `D.is_closed_day`, `D.load_day`(직접), `D.DatasetSpec` 의 사용자 정의 스펙, `D.default_root` 를 공개 경로로 직접 부르는 테스트가 없다(간접 사용만 있다).
