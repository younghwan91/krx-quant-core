# `src/krx_quant_core/data/db.py` — 심층 리뷰

> 기준 커밋 c25c58d · 183줄 · 공용 DB(TimescaleDB `kr_quant`) DSN 해석·접속·SQL 리터럴 검증·`COPY … TO STDOUT` CSV 고속 읽기.

## 1. 역할과 위치

- **층**: `data` 패키지의 가장 아래 I/O 층이다. 다른 `data` 모듈은 모두 이 모듈로만 DB 를 읽는다.
- **왜 있나**(`db.py:1-10`): 세 소비 레포가 `KR_QUANT_DB` 를 각자 찾았고(.env 파서 3벌) `pd.read_sql` 로 행 튜플을 만들었다. 이 모듈은 Postgres 면 `COPY (SELECT …) TO STDOUT (FORMAT csv)` 결과를 pandas C 파서에 바로 넘긴다. 독스트링 기준으로 하루치 틱 190만 행에서 7.6s → 4.5s 이고, object 열을 만들지 않는다. sqlite 등 그 밖의 DB-API 연결은 커서 경로로 읽는다(테스트용).
- **누가 import 하나**:
  - `data/__init__.py:25` — `connect, fetch_frame, is_postgres, resolve_dsn, sql_literal`. `code_list` 는 다시 내보내지 않는다.
  - `data/daily.py:50` — `code_list, connect, fetch_frame, sql_literal`.
  - `data/intraday.py:34` — `code_list, connect, fetch_frame, is_postgres, sql_literal`.
  - `data/risk_inputs.py:38` — `connect, fetch_frame, sql_literal`.
  - 테스트: `tests/data/test_data_layer.py`(`resolve_dsn`, `sql_literal`), `tests/data/test_data_review_fixes.py`(가짜 PG 연결 `_FakePg`, numpy 리터럴), `tests/data/test_pg_integration.py`(`resolve_dsn`, `connect`).

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `DSN_ENV` | `str` | `"KR_QUANT_DB"` | — | `db.py:29` |
| `ENV_FILE_ENV` | `str` | `"KQC_ENV_FILE"` | — | `db.py:31` |
| `resolve_dsn` | `(dsn=None, *, search_from=None) -> str` | DSN 문자열 | `RuntimeError`(못 찾음) | `.env` 파일을 읽는다(`db.py:48-75`) |
| `connect` | `(dsn=None, **kwargs) -> Any` | psycopg(3) 또는 psycopg2 연결 | `ImportError`(드라이버 없음), `RuntimeError`(DSN), 드라이버 접속 예외 | `db.py:78-93` |
| `is_postgres` | `(conn) -> bool` | 연결 클래스 모듈이 `psycopg*` 인가 | — | `db.py:96-99` |
| `sql_literal` | `(value) -> str` | SQL 리터럴 문자열 | `ValueError` | 날짜·시각·정수·유한 실수·6자리 코드만(`db.py:102-119`) |
| `code_list` | `(codes) -> str` | `('005930','000660')` | `ValueError`(빈 목록·잘못된 코드) | `__all__` 에 있으나 패키지 `data` 에서는 다시 내보내지 않는다(`db.py:122-126`) |
| `fetch_frame` | `(conn, sql, columns, *, dtypes=None, timestamps=()) -> pd.DataFrame` | 열 이름이 `columns` 인 프레임 | 드라이버·파서 예외 | `db.py:143-183` |

## 3. 함수별 상세

### 3.1 모듈 상수(`db.py:29-34`)

- `_DSN_LINE = re.compile(r"^\s*(?:export\s+)?KR_QUANT_DB\s*=\s*(.+?)\s*$", re.M)`(`:33`). 줄 머리에서 시작하고 `export` 접두를 허용한다. 값은 줄 끝까지 비탐욕으로 잡은 뒤 뒤 공백을 뗀다.
- `_CODE = re.compile(r"^[0-9A-Z]{6}$")`(`:34`). 대문자·숫자 6자다. 영문 포함 신규 코드(예: `0001A0`)도 받는다.

### 3.2 `_dsn_from_env_file(path)` (`db.py:37-45`)

- **목적**: `.env` 파일에서 `KR_QUANT_DB` 값을 꺼낸다.
- **알고리즘**:
  1. UTF-8 로 읽는다. `OSError`(없음·권한)면 `None`(`:38-41`).
  2. 정규식의 **첫** 일치를 찾는다(`:42`). 없으면 `None`(`:43-44`).
  3. 값에서 앞뒤 공백과 따옴표 문자(`'`·`"`)를 벗긴다. 빈 값이면 `None`(`:45`).
- **엣지**:
  - `# KR_QUANT_DB=…` 주석 줄은 `#` 때문에 일치하지 않는다.
  - 값 뒤 인라인 주석(`KR_QUANT_DB=postgres://… # prod`)은 값에 그대로 붙는다(§7 F-1).
  - `.strip("'\"")` 는 짝을 맞추지 않고 양 끝의 따옴표 문자를 모두 떼어 낸다.
  - UTF-8 이 아닌 파일은 `UnicodeDecodeError` 가 난다. `OSError` 의 하위 클래스가 아니므로 잡히지 않는다(§7 F-5).
- **복잡도**: 파일 크기에 선형. 부수효과: 파일 읽기(비밀값을 메모리로 올린다).

### 3.3 `resolve_dsn(dsn=None, *, search_from=None)` (`db.py:48-75`)

- **목적**: DSN 을 정한다. 우선순위는 인자 → `$KR_QUANT_DB` → `$KQC_ENV_FILE` 이 가리키는 파일 → `search_from`(기본 cwd)부터 위로 올라가며 디렉터리마다 `.env`, `quant-airflow/.env` 순이다.
- **알고리즘**:
  1. `dsn` 이 참이면 반환한다(`:55-56`).
  2. 환경 변수가 참이면 반환한다(`:57-59`).
  3. `tried = ["$KR_QUANT_DB"]`(`:60`). `KQC_ENV_FILE` 이 있으면 `expanduser` 한 경로를 후보 맨 앞에 넣는다(`:61-62`).
  4. `start = Path(search_from) or cwd`(`:63`). `[start, *start.resolve().parents]` 를 돌며 디렉터리마다 `d/.env`, `d/quant-airflow/.env` 를 넣는다(`:64-66`). 루트까지 올라간다.
  5. 후보를 차례로 `_dsn_from_env_file` 에 넣어 처음 찾은 값을 반환한다(`:67-71`).
  6. 끝까지 못 찾으면 `RuntimeError` 를 낸다. 메시지에는 `tried[:4]` 만 적는다(`:72-75`).
- **엣지**:
  - `KQC_ENV_FILE` 이 가리키는 파일에 키가 없어도 오류 없이 다음 후보로 넘어간다. 명시한 파일이 틀렸다는 신호가 없다.
  - 빈 문자열 `dsn=""` 는 거짓이라 무시된다.
  - `start` 자체는 `resolve()` 하지 않고 넣고, 부모는 `resolve()` 한 경로로 넣는다. 심볼릭 링크 아래에서 시작하면 첫 후보와 부모 체인의 기준이 다를 수 있다.
  - 홈과 루트까지 올라가므로 관련 없는 상위 `.env` 가 잡힐 수 있다(§7 F-4).
- **복잡도**: 깊이 d 에 대해 최대 2d+1 회 파일 읽기 시도.
- **부수효과**: 환경 변수와 파일 읽기. 쓰기는 없다.

### 3.4 `connect(dsn=None, **kwargs)` (`db.py:78-93`)

- **알고리즘**: `resolve_dsn(dsn)`(`:80`) 다음 `import psycopg` 가 되면 `psycopg.connect(target, **kwargs)`(`:81-84`). `ImportError` 면 psycopg2 를 시도하고, 그것도 없으면 안내 메시지와 함께 `ImportError` 를 낸다(`:87-93`).
- **엣지**: psycopg 는 깔렸지만 libpq 가 없어 import 단계에서 `ImportError` 가 나면 psycopg2 로 넘어간다. 접속 실패(`OperationalError`)는 그대로 올라간다. 반환 연결은 autocommit 꺼짐이 드라이버 기본이다. 이 모듈은 autocommit 을 설정하지 않는다.
- **부수효과**: 네트워크 연결.

### 3.5 `is_postgres(conn)` (`db.py:96-99`)

`type(conn).__module__` 이 `psycopg2` 또는 `psycopg` 로 시작하는지 본다. `psycopg` 접두가 `psycopg2` 도 덮으므로 앞의 비교는 중복이다. psycopg_pool 이 내주는 연결은 `psycopg.Connection` 이라 참이다. SQLAlchemy 의 `_ConnectionFairy` 같은 프록시는 모듈이 `sqlalchemy.*` 라 거짓이고, 그러면 COPY 대신 커서 경로로 간다(§7 F-6).

### 3.6 `sql_literal(value)` (`db.py:102-119`)

- **목적**: `COPY` 문에 값을 넣을 리터럴을 만든다. `COPY` 는 서버측 파라미터 바인딩을 받지 않기 때문이다(모듈 독스트링 `:8-9`).
- **분기 순서**(순서가 중요하다):
  1. `bool` → `ValueError`(`:104-105`). `bool` 은 `int` 하위 클래스라 먼저 거른다.
  2. `datetime` → `'YYYY-MM-DD HH:MM:SS[.ffffff][+HH:MM]'`(`:106-107`). `datetime` 은 `date` 하위 클래스라 `date` 보다 먼저 본다.
  3. `date` → `'YYYY-MM-DD'`(`:108-109`).
  4. `int | np.integer` → `str(int(v))`(`:110-111`).
  5. `float | np.floating` → 유한하면 `repr(float(v))`, 아니면 `ValueError`(`:112-116`). `repr` 은 `1e-05` 같은 지수 표기를 낼 수 있는데 Postgres 가 받는다.
  6. `str` 이고 `_CODE` 와 일치하면 `'XXXXXX'`(`:117-118`).
  7. 그 밖(`Decimal`, `np.datetime64`, 소문자 코드, 7자 코드, `None`)은 `ValueError`(`:119`).
- **엣지**: `pd.Timestamp` 는 `datetime` 하위 클래스라 2로 가서 ISO 표기를 얻는다(나노초 부분은 `isoformat` 이 그대로 낸다). `np.datetime64` 는 어느 분기에도 맞지 않아 `ValueError`. tz-aware `datetime` 은 오프셋이 붙으므로 naive `timestamp` 열과 비교하면 서버 세션 시간대로 변환된다.
- **안전성**: 문자열은 `[0-9A-Z]{6}` 만 받으므로 따옴표·세미콜론 주입이 불가능하다. 숫자는 `int()`·`repr(float)` 로 다시 만들어 넣는다.

### 3.7 `code_list(codes)` (`db.py:122-126`)

빈 목록이면 `ValueError`(`:124-125`). 각 원소를 `sql_literal` 로 검증해 `"(" + ",".join(...) + ")"` 를 만든다. 중복을 없애거나 정렬하지 않는다. 호출부(`daily`, `intraday`)가 `sorted(set(...))` 로 넘긴다.

### 3.8 `_copy_bytes(conn, sql)` (`db.py:129-140`)

- **알고리즘**:
  1. `copy_sql = f"COPY ({sql}) TO STDOUT WITH (FORMAT csv)"`(`:131`). 헤더 없음, NULL 은 따옴표 없는 빈 칸, 구분자는 `,`.
  2. psycopg2 면 `cur.copy_expert(copy_sql, buf)`(`:132-134`).
  3. psycopg3 면 `cur.copy(copy_sql)` 의 청크를 `BytesIO` 에 쌓는다(`:135-138`).
  4. `seek(0)` 하고 반환한다(`:139-140`).
- **엣지**: 결과 전체가 메모리 버퍼에 올라간다. 파싱 뒤 DataFrame 까지 합치면 최대 메모리가 대략 CSV 크기 + 프레임이다. `sql` 끝에 세미콜론이 있으면 `COPY (…;)` 구문 오류가 난다(독스트링 `:154` 가 경고). 트랜잭션은 끝내지 않는다.

### 3.9 `fetch_frame(conn, sql, columns, *, dtypes=None, timestamps=())` (`db.py:143-183`)

- **목적**: SELECT 결과를 `columns` 이름의 DataFrame 으로 받는다.
- **Postgres 경로**(`:160-168`):
  1. `_copy_bytes` 로 받는다.
  2. 버퍼가 0바이트(0행)면 `dt.get(c, object)` 자료형의 빈 Series 로 프레임을 만든다(`:162-163`).
  3. 아니면 `pd.read_csv(header=None, names=cols, dtype={지정된 열}, engine="c", keep_default_na=False, na_values=[""])`(`:165-168`). `"NA"`·`"null"` 같은 문자열은 NaN 으로 바꾸지 않고, 빈 칸만 NaN 으로 본다.
- **그 밖 경로**(`:169-179`): 커서로 `execute` 와 `fetchall` 을 한 뒤 `cur.close()` 한다. 행 튜플로 DataFrame 을 만들고, `timestamps` 가 아닌 `dtypes` 열은 `astype` 한다.
- **공통**(`:180-182`): `timestamps` 열은 `pd.to_datetime(format="ISO8601")` 로 읽는다. 주석(`:181`)대로 Postgres 가 소수 초 끝의 0을 지워 `…:02` 와 `…:02.5` 가 섞여 나오기 때문에 형식 추론 대신 ISO8601 로 고정했다.
- **엣지**:
  - *NULL*: CSV 경로에서 빈 칸은 NaN 이 된다. 따옴표로 감싼 빈 문자열(`""`)도 pandas C 파서는 NaN 으로 본다. 텍스트 열에서 `''` 와 NULL 을 구분할 수 없다(§7 F-7).
  - *int 지정 열에 NULL*: CSV 경로에서 `read_csv` 가 `ValueError`(Integer column has NA values)를 낸다. intraday 는 이 동작을 의도적으로 쓴다(`intraday.py:266-268`). 커서 경로에서는 `astype(int)` 가 `None` 에 대해 `TypeError` 를 낸다. 같은 결측인데 경로마다 예외 형태가 다르다.
  - *timestamptz*: CSV 텍스트에 `+09` 오프셋이 붙어 tz-aware 로 파싱된다. 현재 SQL 은 naive `timestamp`(KST 벽시계)를 전제한다.
  - *빈 결과 + timestamps*: object 빈 Series 를 `to_datetime` 하면 `datetime64[ns]` 가 된다.
  - *dtypes 에 `"category"`*: 두 경로 모두 지원한다(`read_csv` dtype, `astype`).
  - *부동소수 정밀도*: CSV 텍스트 왕복이라 float8 이 비트 동일한지는 서버 `extra_float_digits` 출력에 달려 있다. 옵트인 통합 테스트 `test_copy_path_matches_read_sql` 가 실DB 에서 `read_sql` 경로와 대조한다.
- **복잡도**: O(바이트). 부수효과는 DB 읽기다. 트랜잭션은 열린 채 남는다(autocommit 꺼짐일 때).

## 4. 데이터 흐름 명세

```
호출부 SQL 조각(상수 표·열 + sql_literal/code_list 값)
   │
   ▼
fetch_frame(conn, sql, columns, dtypes, timestamps)
   ├─ is_postgres? ── 예 ─► _copy_bytes: "COPY (sql) TO STDOUT WITH (FORMAT csv)"
   │                         psycopg2.copy_expert | psycopg3 cursor.copy 청크 → BytesIO
   │                         → pd.read_csv(C 엔진, header=None, names=columns, dtype=dtypes, NA="" 만)
   └─ 아니오 ────────────► cursor.execute → fetchall → DataFrame(rows) → astype(dtypes)
   ▼
timestamps 열: pd.to_datetime(format="ISO8601")
   ▼
pd.DataFrame (열 순서 = columns)
```

- 이 모듈은 캐시 파일을 쓰지 않는다. `.npy`·mmap 은 `store`·`daily`·`intraday` 몫이다.
- DSN 흐름: 인자 → `os.environ["KR_QUANT_DB"]` → `os.environ["KQC_ENV_FILE"]` 파일 → `{cwd 와 그 부모들}/.env`, `{…}/quant-airflow/.env` → `RuntimeError`.

## 5. 상태·동시성·I/O

- **환경 변수**: `KR_QUANT_DB`(DSN 그 자체), `KQC_ENV_FILE`(`.env` 경로). 이 모듈은 둘 다 읽기만 한다.
- **파일 읽기**: `.env` 파일들. 비밀값을 담고 있으므로 이 모듈은 값을 로그로 남기지 않고, 오류 메시지에도 경로만 적는다(`:72-75`).
- **연결 수명**: `connect()` 는 연결을 돌려주기만 한다. 닫는 것은 호출부(`daily._with_conn`, `intraday.load_day.fetch`, `risk_inputs.load_risk_inputs`) 몫이다. `fetch_frame` 은 커서는 닫지만 트랜잭션은 commit/rollback 하지 않는다.
- **동시성**: 모듈 전역의 가변 상태가 없다. 같은 연결을 여러 스레드가 함께 쓰는 경우는 드라이버 규칙을 따른다.
- **SQL 구성 안전성**: 값 주입은 `sql_literal` 이 허용 목록 방식으로 막는다. 다만 `fetch_frame(sql=…)` 자체는 공개 API 라 원문 SQL 을 그대로 실행한다. 신뢰할 수 없는 문자열을 넘기지 않는 것은 호출자 책임이다(모듈 독스트링 `:8` "SQL 은 이 패키지 안에서만 만들고").

## 6. 불변 조건과 계약

1. `sql_literal` 출력은 숫자 리터럴이거나, 작은따옴표로 감싸고 내부에 따옴표가 없는 문자열이다(날짜·시각·`[0-9A-Z]{6}`).
2. `fetch_frame` 결과의 열 순서와 이름은 `columns` 와 같다. Postgres 경로와 커서 경로가 같은 이름과 같은 자료형(지정한 열)을 낸다.
3. 0행 결과도 열 이름과 지정 자료형을 갖춘 빈 프레임이다(Postgres 경로).
4. `resolve_dsn` 은 DSN 을 못 찾으면 반드시 예외를 낸다. 빈 문자열을 돌려주지 않는다(`_dsn_from_env_file` 의 `or None`).

## 7. 리뷰 소견

**F-1 [Low] `.env` 값 뒤 인라인 주석이 DSN 에 섞인다**
- 위치: `db.py:33`, `:45`.
- 문제: `KR_QUANT_DB=postgresql://u:p@h/db  # simnode` 는 정규식 `(.+?)\s*$` 가 `postgresql://u:p@h/db  # simnode` 를 잡는다. 따옴표만 벗기므로 주석이 남고, 드라이버가 DSN 파싱 오류나 엉뚱한 옵션 오류를 낸다. 메시지에 DSN 이 노출될 수도 있다.
- 제안: 따옴표가 없는 값은 `\s+#` 이후를 버린다(python-dotenv 규칙). 테스트에 인라인 주석 사례를 넣는다.

**F-2 [Low] 호출자가 준 연결의 트랜잭션을 끝내지 않는다**
- 위치: `db.py:129-140`, `:160-183`.
- 문제: psycopg·psycopg2 기본값에서 COPY/SELECT 뒤 연결이 "idle in transaction" 으로 남는다. 장기 연결을 쥔 데몬에서는 읽은 표마다 AccessShareLock 이 유지되어, 같은 표의 DDL·TRUNCATE·`VACUUM` 정리가 막히거나 지연될 수 있다.
- 제안: 독스트링에 책임 소재를 적는다. 또는 `fetch_frame(..., end_txn=True)` 옵션을 두어 psycopg3 에서는 `conn.info.transaction_status` 가 INTRANS 이고 이 호출이 시작한 트랜잭션이면 rollback 한다.

**F-3 [Low] `KQC_ENV_FILE` 이 틀려도 조용히 다른 `.env` 로 넘어간다**
- 위치: `db.py:61-62`, `:67-71`.
- 문제: 명시 파일이 없거나 키가 없으면 cwd 상위 `.env` 탐색으로 넘어간다. 운영자가 "이 파일을 써라"고 지정했는데 다른 DB 에 붙을 수 있다(예: 개발 `.env` 가 상위에 있는 경우).
- 제안: `KQC_ENV_FILE` 이 설정돼 있으면 그 파일에서 못 찾을 때 바로 `RuntimeError` 를 낸다.

**F-4 [Info] 상위 디렉터리를 루트까지 탐색한다**
- 위치: `db.py:64-66`.
- 문제: `~/.env`, `/.env` 까지 후보가 된다. 공유 머신에서는 의도하지 않은 DSN 이 잡힐 여지가 있다.
- 제안: 홈이나 `.git` 이 있는 디렉터리에서 탐색을 멈춘다.

**F-5 [Low] 비 UTF-8 `.env` 가 `UnicodeDecodeError` 로 탐색 전체를 중단시킨다**
- 위치: `db.py:38-41`.
- 문제: `except OSError` 만 잡는다. 상위 어딘가에 비 UTF-8 `.env`(예: CP949 로 저장된 파일)가 있으면 그 뒤 후보를 보지 못하고 예외가 올라간다.
- 제안: `except (OSError, UnicodeDecodeError)`.

**F-6 [Info] `is_postgres` 가 래퍼 연결을 Postgres 로 보지 않는다**
- 위치: `db.py:96-99`.
- 문제: SQLAlchemy raw connection 프록시 등은 커서 경로로 간다. 결과는 같지만 느리고(행 튜플), int 열 NULL 의 예외 형태가 다르다(§3.9).
- 제안: `hasattr(conn, "cursor")` 이고 `cursor().copy`/`copy_expert` 가 있는지 보는 덕 타이핑을 쓰거나, `driver_connection` 을 꺼내 쓴다.

**F-7 [Info] CSV 경로에서 텍스트 `''` 와 NULL 을 구분하지 못한다**
- 위치: `db.py:165-168`.
- 문제: `na_values=[""]` 와 C 파서 동작 때문에 따옴표 빈 문자열도 NaN 이 된다. 현재 읽는 텍스트 열(`code`, `sector_cd`, `period`)은 이 구분이 필요 없지만, 일반 API 로서의 제약이다.
- 제안: 독스트링에 명시한다.

**F-8 [Info] COPY 결과 전체를 메모리에 버퍼링한다**
- 위치: `db.py:130-139`.
- 문제: 하루 틱 190만 행이면 CSV 버퍼와 파싱 프레임이 동시에 산다. 대용량 범위 쿼리(일봉 10년)에서 최대 메모리가 커진다.
- 제안: 필요해지면 psycopg3 `copy` 청크를 `read_csv(chunksize)` 스트림으로 넘긴다.

## 8. 테스트 커버리지

- `tests/data/test_data_layer.py::test_resolve_dsn`: `.env` 상위 탐색, 환경 변수 우선, 인자 우선.
- `tests/data/test_data_layer.py::test_sql_literal_rejects_injection`: 날짜·코드 허용, 주입 문자열 거부.
- `tests/data/test_data_review_fixes.py::test_sql_literal_numpy_and_nonfinite`: numpy 스칼라, NaN·inf 거부.
- `tests/data/test_data_review_fixes.py::test_pg_path_reads_int64_then_range_checks`: `_FakePg`(모듈명이 `psycopg` 인 가짜)로 COPY 경로와 int64 파싱 후 범위 검사를 확인한다.
- `tests/data/test_pg_integration.py`(옵트인 `KQC_PG_TESTS=1`): psycopg·psycopg2 두 드라이버로 COPY 경로와 `read_sql` 을 대조한다.
- 그 밖의 `data` 테스트는 sqlite 연결이라 **커서 경로**만 탄다.
- **테스트되지 않은 경로**:
  - `KQC_ENV_FILE` 분기, `quant-airflow/.env` 형제 탐색, `export` 접두, 따옴표·인라인 주석 값.
  - `connect` 의 psycopg2 대체와 드라이버 부재 `ImportError`.
  - `fetch_frame` CSV 경로의 0바이트 결과(가짜 PG 로도 확인하지 않는다), 소수 초가 섞인 ISO8601.
  - 비 UTF-8 `.env`.
