# `src/krx_quant_core/runtime/runindex.py` — 심층 리뷰

> 기준 커밋 c25c58d · 112줄 · RUNS.jsonl 행을 Postgres `kqc_runs` 테이블에 upsert 하는 실패 허용 색인(세 레포 가로 조회용)

## 1. 역할과 위치

정본은 레포의 `RUNS.jsonl` 이고 이 모듈은 **실패해도 된다**(docstring `runindex.py:1-6`). `KR_QUANT_DB` 가 없거나 psycopg 가
없거나 연결이 안 되면 경고만 남기고 `False`. 빠진 행은 `sync` 가 JSONL 에서 다시 채운다.

가져다 쓰는 곳:

| 위치 | 사용 |
|---|---|
| `runtime/runs.py:41`, `:89` | `_append` 가 매 행 `runindex.upsert(row)` |
| `runtime/cli.py:33`, `:149` | `kqc runs sync <repo_root>` → `runindex.sync` |
| `runtime/__init__.py:3` | 모듈 재수출 |
| 테스트 | `tests/runtime/test_runs.py:10`, `:128`(upsert 패치), `:137`(DSN 없음) |

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `DDL` | `str` | — | — | `CREATE TABLE IF NOT EXISTS kqc_runs (...)` (`runindex.py:20-35`) |
| `upsert` | `(row: dict) -> bool` | 성공 True, 건너뜀/실패 False | 없음(전부 삼킴) | 행 하나 |
| `sync` | `(repo_root: Path \| str) -> int` | 쓴 행 수 | `RuntimeError`(DB 없음), psycopg 예외, `OSError` | 전체 재기록 |

테이블 스키마(`runindex.py:21-34`): `run_id text PK, label text NOT NULL, repo, git_sha, host, status, fingerprint text,
started_at, ended_at timestamptz, result, start_row, end_row jsonb`.

## 3. 함수·클래스별 상세

### `_UPSERT_START` / `_UPSERT_END` — `runindex.py:37-50`
- start: `run_id, label, repo, git_sha, host, fingerprint, started_at(=ts), start_row` 삽입, 충돌 시 그 열들만 갱신(`status`·`result`
  는 건드리지 않음).
- end: `run_id, label, status, ended_at(=ts), result, end_row` 삽입, 충돌 시 `status, ended_at, result, end_row` 갱신.
- 순서 무관: end 가 먼저 와도 행이 생기고(`repo` 등 NULL), 뒤의 start 가 나머지를 채운다.

### `_params(row)` — `runindex.py:53-58`
`run_id, label, repo, git_sha, host, fingerprint, ts, status` 를 `row.get` 으로 뽑고, `result` 와 행 전체를 `json.dumps(...,
default=str)` 문자열로 넣는다. start 행은 `result` 키가 없어 `"null"` 문자열이 되지만 start SQL 은 그 파라미터를 안 쓴다.
`ts` 는 ISO+09:00 문자열 → Postgres 가 timestamptz 로 해석.

### `_connect()` — `runindex.py:61-70`
1. `KR_QUANT_DB` 없으면 `None`.
2. psycopg import 실패면 debug 로그 후 `None`.
3. `psycopg.connect(dsn, connect_timeout=3)` — 연결 실패 예외는 **그대로** 올라간다(호출자가 처리).

### `_write(conn, rows)` — `runindex.py:73-79`
커서 하나에서 `DDL` 실행 → 행마다 `event == "start"` 면 start SQL, **그 밖의 모든 행은 end SQL** → `commit`.
- 엣지: `event` 가 없거나 다른 값인 행도 end 로 취급된다. `run_id` 가 없는 행은 PK NULL 로 실패해 트랜잭션 전체가 롤백된다.

### `upsert(row)` — `runindex.py:82-93`
1. `_connect()`; `None` 이면 `False`.
2. `with conn:` (psycopg3: 종료 시 commit/rollback 후 close) 안에서 `_write(conn, [row])`.
3. 어떤 예외든 `log.warning(...)` 후 `False` (`:91-93`).
- 비용: 행마다 새 연결 + DDL 실행 — `start_run` 한 번에 연결 2회.

### `sync(repo_root)` — `runindex.py:96-112`
1. `runs_root(repo_root).glob("*/RUNS.jsonl")` 를 정렬 순으로 읽어 모든 줄을 파싱(손상 줄 건너뜀, `:100-106`).
2. `_connect()` 가 `None` 이면 `RuntimeError` (`:107-109`).
3. `with conn: _write(conn, rows)` — **단일 트랜잭션**.
4. 읽은 행 수 반환.
- 엣지: 행 하나라도 SQL 오류면 전체 롤백 + 예외 전파. 레포의 기록이 많을수록 한 트랜잭션이 커진다. 연결 전에 파일을 다 읽으므로
  DB 가 없을 때도 파일 I/O 는 일어난다.
- 복잡도 O(전체 행 수) 메모리·쿼리.

## 4. 데이터 흐름 명세

```
runs._append(row) ──> upsert(row) ──> _connect(KR_QUANT_DB, psycopg) ──> DDL; INSERT .. ON CONFLICT ──> kqc_runs
                                           │ 없음/실패
                                           └──> False (+ warning)  — 실행 계속
kqc runs sync <repo> ──> sync() ──> <runs_root>/*/RUNS.jsonl 전부 ──> 한 트랜잭션 upsert ──> "synced N rows"
```

## 5. 상태·동시성·I/O

- 환경변수: `KR_QUANT_DB` (DSN).
- 선택 의존성: `psycopg`(`[db]` extra, `pyproject.toml` `db = ["psycopg[binary]>=3.1"]`). CI 는 `[dev,fast,portfolio]`·`[dev]` 만
  설치하므로 DB 경로는 CI 에서 실행되지 않는다.
- 네트워크: 행마다 연결, `connect_timeout=3`. 쿼리 타임아웃은 없다.
- 동시성: 여러 프로세스가 동시에 upsert 해도 PK 충돌은 `ON CONFLICT` 가 처리한다. 동시 `CREATE TABLE IF NOT EXISTS` 는 Postgres 에서
  드물게 고유 제약 위반을 낼 수 있으나 `upsert` 가 삼킨다.

## 6. 불변 조건과 계약

- `upsert` 는 절대 예외를 내지 않는다 — 실행 경로(`runs._append`)를 막지 않는 것이 계약이다.
- `sync` 는 반복 실행해도 같은 결과(멱등 upsert).
- 색인은 JSONL 의 사본일 뿐이며 판정·게이트에 쓰이지 않는다.

## 7. 리뷰 소견

1. **[Low] `sync` 는 행 하나의 결함으로 전체가 롤백된다** — `runindex.py:73-79`, `:110-111`.
   트리거: RUNS.jsonl 에 `run_id` 없는 줄(수작업 편집, 다른 도구가 붙인 메모 줄 `{"event":"note"}`)이 있으면 PK NULL 위반으로
   `kqc runs sync` 가 아무것도 못 쓰고 트레이스백으로 끝난다(cli 는 psycopg 예외를 안 잡는다, `cli.py:276`). `read_runs` 는 같은 줄을
   건너뛴다(`runs.py:188-190`) — 두 독자가 다르게 동작한다. 제안: `sync` 에서 `run_id` 없는 행과 `event not in {"start","end"}` 행을
   건너뛰고 건너뛴 수를 돌려주거나 경고한다.
2. **[Low] `event` 가 start 가 아니면 무조건 end SQL** — `runindex.py:77`.
   트리거: 향후 RUNS.jsonl 에 `"event": "progress"` 같은 행이 추가되면 `status`·`ended_at` 이 그 행 값(대개 NULL)으로 덮여 완료된
   실행이 미완료로 보인다. 제안: `elif row.get("event") == "end"` 로 명시하고 나머지는 건너뛴다.
3. **[Info] 행마다 새 연결 + DDL** — `runindex.py:85-89`, `:75`. 스키마 생성 권한이 없는 읽기·쓰기 역할이면 매 upsert 가
   `CREATE TABLE` 권한 오류로 경고만 남기고 색인이 영구히 비게 된다(실행은 계속). DDL 을 `sync` 에서만 하거나 실패 시
   `INSERT` 만 시도하는 순서로 바꾸면 권한이 좁은 역할도 쓸 수 있다.
4. **[Info] 쿼리 타임아웃 없음** — `runindex.py:70`. 연결 후 잠금 대기 등으로 쿼리가 멈추면 `start_run` 의 `_append` 가 그만큼
   멈춘다. `options="-c statement_timeout=5000"` 를 연결 인자로 줄 수 있다.

## 8. 테스트 커버리지

- `tests/runtime/test_runs.py:128` — `upsert` 를 `False` 반환으로 패치해 실행이 계속되는지.
- `tests/runtime/test_runs.py:137` — DSN 없음 → `False`.
- 미검증: 실제 psycopg 경로(`_write`, SQL 문법, `sync`) 전부. CI 에 psycopg·Postgres 가 없어 SQL 은 한 번도 실행되지 않는다.
  `pytest-postgresql` 같은 픽스처나 SQL 문자열 스냅샷 정도는 둘 수 있다.
