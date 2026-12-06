# `src/krx_quant_core/risk/dart_db.py` — 심층 리뷰

> 기준 커밋 c25c58d · 89줄 · scalp-it `data/dart.db`(SQLite)에서 종목의 최근 HARD 공시를 읽는 fail-closed 진입 게이트 소스

## 1. 역할과 위치

- 층: `risk/` 의 I/O 어댑터다. 파일 하나(SQLite)를 읽기 전용으로 열고, 분류는 `risk/disclosure.classify_disclosure_severity` 에 맡긴다(`:25`).
- 출처: daytrade-it `infrastructure/external/dart_disclosure_db.py` 를 동작 그대로 옮겼다. 바뀐 것은 import 경로뿐이다(`:1-5`). `KST`·`now_kst` 는 `market/session.py:29`, `:41-43` 에서 온다.
- 왜 이 소스인가(`:7-9`): quant-airflow `kr_quant.disclosures` 는 하루 두 번 수집이라 당일 공시가 없다. scalp-it cron 은 평일 08:40(7일치)과 09:00~15:50 10분마다 갱신한다.
- 설계 원칙(`:11-15`): **fail-closed**. 파일이 없거나, 못 읽거나, 오래됐으면 `DisclosureDataUnavailable` 을 던지고 호출부는 **진입**을 거부한다. 청산은 이 모듈을 보지 않는다.
- 재수출: `risk/__init__.py:3-8`.
- 쓰는 곳(grep `src/ tests/ scripts/`): `tests/risk/test_dart_disclosure_db_core.py` 뿐이다. src 안 호출부는 없다. 소비 레포(daytrade-it·scalp-it 데몬)의 진입 경로가 쓴다고 docstring 은 말하지만, 이 레포 안에서는 확인할 수 없다.

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `DEFAULT_MAX_STALENESS` | `timedelta(minutes=30)` | — | — | 장중 10분 주기의 3배 |
| `DEFAULT_LOOKBACK_DAYS` | `7` | — | — | `rcept_dt ≥ 오늘−7일` (8개 달력일, §7 소견 4) |
| `DisclosureDataUnavailable` | `RuntimeError` 서브클래스 | — | — | 소스가 이 종목을 보증할 수 없음 |
| `DartDisclosureDB` | `(path, *, max_staleness=30분, lookback_days=7, clock=now_kst)` | — | — | 생성 시 I/O 없음 |
| `.hard_disclosure` | `(ticker: str) -> str \| None` | 가장 최근 HARD 제목 또는 None | `DisclosureDataUnavailable`(없음·오래됨·SQLite 오류), 그 밖의 `OSError`·`TypeError` 는 전파 | |

## 3. 함수·클래스별 상세

### 3.1 상수 — `:36-39`

- `DEFAULT_MAX_STALENESS = 30분` (`:36`): 장중 갱신 주기 10분에 느린 실행이나 한 번 건너뛴 실행까지 버티는 값이다. 08:40 실행이 첫 진입(09:00:30)을 이 창 안에 둔다(`:34-35`).
- `DEFAULT_LOOKBACK_DAYS = 7` (`:39`): 주석은 "오늘 포함 달력일"이다(`:38`).

### 3.2 `DisclosureDataUnavailable` — `:42-43`

- `RuntimeError` 서브클래스다. 호출부가 이것만 잡아 진입을 거부하는 것이 계약이다.

### 3.3 `DartDisclosureDB.__init__(path, *, max_staleness, lookback_days, clock)` — `:47-58`

- 경로를 `Path` 로 바꾸고 설정을 보관한다. 파일 존재 여부는 이때 보지 않는다(호출마다 본다).
- `clock` 은 tz-aware KST datetime 을 내야 한다(기본 `now_kst`). naive datetime 을 내는 clock 을 주면 `now − refreshed`(aware)에서 `TypeError` 가 난다(§7 소견 3).
- 입력 검증이 없다(`max_staleness` 음수, `lookback_days` 음수도 받는다).

### 3.4 `hard_disclosure(ticker)` — `:60-89`

1. `now = clock()` (`:62`).
2. 파일이 없으면 `DisclosureDataUnavailable("dart.db not found")` (`:63-64`).
3. 신선도: `refreshed = fromtimestamp(st_mtime, KST)`, `age = now − refreshed`. `age > max_staleness` 면 `"stale"` 예외(`:65-72`). 경계는 **포함**이다(정확히 30분은 신선, `test_exactly_at_staleness_limit_is_still_fresh`). 미래 mtime(시계 어긋남)은 음수 age 라 통과한다.
4. `since = (now.date() − lookback_days일).strftime("%Y%m%d")` (`:73`).
5. `sqlite3.connect(f"file:{path}?mode=ro", uri=True)` 로 읽기 전용 연결을 연다(`:75`). 쿼리는 다음과 같다(`:77-81`).
   ```sql
   SELECT report_nm FROM disclosures WHERE code = ? AND rcept_dt >= ?
   ORDER BY rcept_dt DESC, rcept_no DESC
   ```
   파라미터 바인딩 `(ticker, since)` 이라 SQL 주입이 없다. `rcept_dt` 는 `YYYYMMDD` TEXT 라 사전순 비교가 날짜 비교와 같다. `fetchall` 뒤 `finally` 로 닫는다(`:82-83`).
6. `sqlite3.Error` 는 `"unreadable"` 예외로 바꾼다(`:84-85`). 손상 파일, 테이블·열 없음, 잠금 타임아웃이 여기에 해당한다(`test_unreadable_file_is_unavailable`).
7. 최신순으로 돌면서 첫 HARD 제목을 `str` 로 돌려준다. 없으면 `None` (`:86-89`).

- 반환 의미: `None` = "lookback 안에 HARD 공시 없음(소스는 신선함)". 예외 = "모름". 호출부는 둘을 구분해야 한다.
- 복잡도: 해당 종목·기간 행 수 r 에 대해 O(r) 분류. 인덱스 유무는 scalp-it 스키마에 달려 있다(이 레포에서는 확인할 수 없다). 테스트 스키마는 `rcept_no TEXT PRIMARY KEY` 뿐이다(`tests/risk/test_dart_disclosure_db_core.py:30`).
- 부수효과: 파일 `stat` 1회와 읽기 전용 연결 1회. 연결 재사용이 없다(호출마다 연결을 열고 닫는다).

## 4. 데이터 흐름 명세

```
scalp-it cron (평일 08:40 7일치, 09:00~15:50 10분마다) ─► OpenDART ─► ~/git/scalp-it/data/dart.db
                                                                  (disclosures: rcept_no, rcept_dt, code, report_nm)
소비 데몬 진입 경로
   └► DartDisclosureDB(path).hard_disclosure(ticker)
          ├ 파일 없음 / mtime 이 30분 넘게 지남 / sqlite3.Error ─► DisclosureDataUnavailable ─► 진입 거부(fail-closed)
          ├ SELECT report_nm … code=? AND rcept_dt ≥ 오늘−7 ORDER BY 최신
          │     └ 행마다 classify_disclosure_severity → 첫 HARD
          ├ HARD 제목 ─► 진입 거부(사유 로그)
          └ None ─► 다음 가드로
청산 경로: 이 모듈을 보지 않는다
```

## 5. 상태·동시성·I/O

- 인스턴스 상태는 불변 설정뿐이다. 캐시도 연결 풀도 없다.
- **파일 I/O**: `Path.exists`, `Path.stat`, SQLite 읽기 전용 URI 연결. 쓰기는 없다.
- **신선도 기준은 파일 mtime** 이다. "마지막 성공 수집 시각"이 아니라 "파일이 마지막으로 바뀐 시각"이다. 수집기가 OpenDART 오류로 아무 행도 쓰지 못하면 mtime 이 그대로라 30분 뒤 fail-closed 가 된다(안전한 쪽). SQLite 가 WAL 모드면 쓰기가 `-wal` 파일에 쌓여 본 파일 mtime 이 체크포인트 전까지 늦게 바뀔 수 있다. scalp-it 쪽 저널 모드는 이 레포에서 확인할 수 없다. 이 경우에도 결과는 거짓 stale(진입 거부) 쪽이다.
- **잠금**: `sqlite3.connect` 의 기본 `timeout` 은 5초다. 수집기가 쓰기 잠금을 쥐고 있으면(롤백 저널 모드) 이 호출이 최대 5초 막힌 뒤 `OperationalError` 를 거쳐 `DisclosureDataUnavailable` 이 된다. 호출부가 진입 직전 핫패스라면 지연이 생긴다.
- **SQL 안전성**: 바인딩 파라미터만 쓴다. URI 문자열은 경로를 그대로 끼워 넣는다(§7 소견 2).
- 환경변수: 없다. 경로는 호출부가 준다.
- 동시성: 인스턴스를 스레드 사이에 공유해도 안전하다(호출마다 새 연결).

## 6. 불변 조건과 계약

1. **fail-closed**: 데이터를 보증할 수 없으면 반드시 `DisclosureDataUnavailable` 이다. `None` 은 "확인했고 없음"일 때만 나온다.
2. **청산 무관**: 이 모듈의 결과로 청산하지 않는다(진입 게이트 전용).
3. **동작 동일성**: daytrade-it 원본과 같다(기본값 `test_defaults_match_daytrade_it`, 메시지 형식 `test_stale_message_format`).
4. 분류는 `disclosure.py` 의 단일 분류기를 쓴다(26,551건 동일 검증, guide.md:22).

## 7. 리뷰 소견

1. **[Low] fail-closed 가 데이터 소스 실패에만 걸려 있고 입력 형식 실패에는 걸려 있지 않다 — 잘못된 ticker 는 조용히 `None`(통과)이다** — `dart_db.py:77-81`, `:89`
   - 문제: 테이블에 없는 형식의 ticker(정수 `5930`, `"A005930"`, 앞자리 0 누락 `"5930"`)를 넣으면 행이 0개라 `None` 이 나오고, 호출부는 "HARD 없음"으로 진입을 허용한다. 정수 `5930` 은 TEXT 친화 열과 비교될 때 `'5930'` 으로 바뀌어 비교되므로 앞자리 0 이 있는 `'005930'` 과 맞지 않는다.
   - 트리거: `db.hard_disclosure(5930)`, `db.hard_disclosure("A005930")` → `None`.
   - 제안: `re.fullmatch(r"\d{6}", ticker)` 가 아니면 `ValueError`(또는 `DisclosureDataUnavailable`)를 낸다. 정상 6자리 입력에는 출력이 바뀌지 않는다.

2. **[Low] URI 에 경로를 그대로 끼워 넣어 `?`·`#`·`%` 가 들어간 경로에서 잘못 열린다** — `dart_db.py:75`
   - 문제: `f"file:{self._path}?mode=ro"` 는 경로를 퍼센트 인코딩하지 않는다. 경로에 `#` 이 있으면 이후가 프래그먼트로, `?` 가 있으면 쿼리로 해석된다. 엉뚱한 경로를 열거나 `mode=ro` 가 빠진다. 대개는 존재하지 않는 파일이 되어 `sqlite3.Error` → Unavailable(안전한 쪽)이다. `mode=ro` 가 무시되면 쓰기 가능 연결이 되지만 쿼리는 SELECT 뿐이다.
   - 트리거: `DartDisclosureDB(Path("/data/run#1/dart.db"))`.
   - 제안: `self._path.resolve().as_uri() + "?mode=ro"` (pathlib 이 퍼센트 인코딩한다)를 쓴다.

3. **[Low] `DisclosureDataUnavailable` 로 바뀌지 않는 실패 경로가 있다** — `dart_db.py:62-66`
   - 문제: (a) `exists()` 와 `stat()` 사이에 파일이 교체·삭제되면(수집기가 원자적 교체를 하는 경우) `stat` 의 `FileNotFoundError` 가 그대로 올라간다. (b) naive datetime 을 내는 `clock` 은 `now − refreshed` 에서 `TypeError` 를 낸다. (c) 분류기에 TEXT 가 아닌 `report_nm` 이 들어오면 `TypeError` 가 난다(`disclosure.py.md` 소견 3). 호출부가 `DisclosureDataUnavailable` 만 잡도록 짜였다면 이 예외들은 데몬 루프까지 올라간다. 진입은 일어나지 않으므로 fail-closed 는 유지되지만 프로세스 안정성 문제가 된다.
   - 트리거(a): 수집기가 `os.replace(tmp, dart.db)` 하는 순간의 호출.
   - 제안: `stat` 을 `try` 로 감싸 `OSError` → Unavailable 로 바꾼다. `clock()` 결과의 `tzinfo is None` 을 검사한다. 분류 루프의 `TypeError` 도 Unavailable 로 감싼다.

4. **[Info] lookback 은 실제로 8개 달력일이다(주석은 "오늘 포함 7")** — `dart_db.py:38-39`, `:73`
   - `since = 오늘 − 7일` 이고 `rcept_dt ≥ since` 라 오늘을 포함해 8일이다(예: 09-14 → 09-07~09-14). 테스트 `test_disclosures_older_than_lookback_are_ignored` 가 이 동작(09-07 포함)을 고정한다. 원본 동작 그대로이므로 코드는 두고 주석을 "오늘과 그 앞 7일"로 바로잡는 것이 맞다.

5. **[Info] 연결 타임아웃이 명시되지 않았다** — `dart_db.py:75`
   - 기본 5초 대기가 진입 핫패스에 들어갈 수 있다. 진입 지연 허용치가 짧다면 `timeout=` 을 명시한다(예: 0.5초). 초과 시 Unavailable(진입 거부)로 가므로 안전성은 같다.

## 8. 테스트 커버리지

`tests/risk/test_dart_disclosure_db_core.py` (141줄, `tmp_path` 에 실제 SQLite 파일을 만들고 mtime 을 조작한다):

| 경로 | 테스트 |
|---|---|
| lookback 안 HARD 반환 | `test_returns_hard_disclosure_within_lookback` (`:51`) |
| 일상 공시 → None | `test_routine_disclosures_return_none` (`:56`) |
| 다른 종목 누출 없음 | `test_other_tickers_do_not_leak` (`:67`) |
| lookback 경계(오늘−7 포함, −8 제외) | `test_disclosures_older_than_lookback_are_ignored` (`:72`) |
| 최신 HARD 우선 | `test_most_recent_hard_disclosure_wins` (`:82`) |
| 파일 없음·오래됨·손상 → Unavailable | `:90`, `:96`, `:103` |
| 기본값 = daytrade-it | `test_defaults_match_daytrade_it` (`:113`) |
| stale 메시지 형식 | `test_stale_message_format` (`:118`) |
| 정확히 30분 = 신선 | `test_exactly_at_staleness_limit_is_still_fresh` (`:127`) |
| 같은 날 기계적 정지 뒤 HARD | `test_mechanical_halt_then_hard_filing_same_day` (`:132`) |

테스트하지 않는 경로:
- 잘못된 ticker 형식(소견 1), 특수문자 경로(소견 2), `exists`/`stat` 경합·naive clock(소견 3).
- 쓰기 잠금 중 읽기(타임아웃), WAL 모드 파일의 mtime 동작.
- 미래 mtime(음수 age).
