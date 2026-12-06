# `src/krx_quant_core/runtime/runs.py` — 심층 리뷰

> 기준 커밋 c25c58d · 205줄 · 백테스트 실행 기록 — 호스트·git·OOS 게이트를 통과한 실행의 start/end 행(RUNS.jsonl)과 시행 원장(TRIALS.jsonl)

## 1. 역할과 위치

숫자마다 어디서·어떤 코드로·어떤 데이터로·몇 번째 시도로 나왔는지 기계가 남긴다(docstring `runs.py:1-20`). 게이트 셋
(`runs.py:10-15`): 비 simnode, 추적 파일 미커밋, OOS 잠금. 기록: `<runs_root>/<label>/RUNS.jsonl` 에 start·end 두 줄,
`TRIALS.jsonl` 에 config 지문, 그리고 실패해도 되는 Postgres 색인.

가져다 쓰는 곳:

| 위치 | 사용 |
|---|---|
| `runtime/__init__.py:6` | `DataSpec, Run, read_runs, start_run` 재수출 |
| `runtime/cli.py:39`, `:139` | `kqc runs ls` → `read_runs` |
| `research/sweep.py:47`, `:236-244` | `run_sweep` 이 스윕 전체를 `start_run` 하나로 감쌈 |
| `research/optuna.py:25`, `:89-97` | `optuna_search` 도 같음 |
| 테스트 | `tests/runtime/test_runs.py`, `tests/research/test_sweep.py` |
| 소비 레포 | 가이드 예제(`docs/guide.md` "실행 원장과 OOS 잠금") 의 `with start_run(...) as run:` |

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `DataSpec` | `DataSpec(start: str, end: str, split: str \| None = None)` | frozen dataclass | — | ISO 날짜 양끝 포함. 검증 없음 |
| `Run` | `Run(label, run_id, dir, n_trials, _result={})` | dataclass | — | `log_result(dict)` |
| `start_run` | `(label, config, *, repo_root, data=None, seed=None, final=False, allow_dirty=False, trials_dir=None)` | `Iterator[Run]` (contextmanager) | `RunRefused`, `OOSLocked`, `ValueError`(label·날짜), `TypeError`(원장 직렬화), body 예외 재전파 | |
| `read_runs` | `(label, *, repo_root) -> list[dict]` | run_id 별 병합 dict, 시작 순 | `ValueError`(label) | 손상 줄 건너뜀 |
| `RunRefused` | 재수출 | — | — | `oos.RunRefused` 와 같은 객체 |

## 3. 함수·클래스별 상세

### `DataSpec` — `runs.py:49-56`
`start`, `end`(ISO 문자열), `split`(예 `"train"`). frozen. 형식·순서 검증은 `oos.check` 의 `fromisoformat` 에서만 일어난다 —
`data` 가 있을 때만.

### `Run` / `Run.log_result` — `runs.py:58-68`
`label, run_id, dir(=label_dir), n_trials` 와 내부 `_result`. `log_result` 는 `dict.update` — 여러 번 부르면 합쳐지고 같은 키는
나중 값이 이긴다(`:66-68`). 값은 end 행 작성 때 `_jsonable` 로 직렬화된다.

### `_versions()` — `runs.py:71-78`
`python` 버전 + `krx-quant-core`, `numpy`, `pandas`, `numba` 의 설치 메타데이터 버전. 없는 배포판은 건너뛴다. 키는 `-`→`_`.
editable 설치에서는 메타데이터 버전이 `__version__` 과 다를 수 있다(메타데이터는 설치 시점 값).

### `_jsonable(obj)` — `runs.py:81-82`
`json.loads(json.dumps(obj, default=str, ensure_ascii=False))` — numpy 배열·스칼라 등은 **문자열**로 바뀐다(`np.int64(3)` →
`"3"`, 배열 → `"[1. 2.]"`). 손실 변환이다.

### `_append(path, row)` — `runs.py:85-89`
1. 부모 디렉터리 생성.
2. `open("a")` 로 `json.dumps(row, sort_keys=True, ensure_ascii=False, default=str) + "\n"` 한 줄 쓰기.
3. `runindex.upsert(row)` — 실패해도 `False` 를 돌려줄 뿐 예외를 안 낸다(`runindex.py:82-93`).
- 엣지: `KR_QUANT_DB` 가 있고 DB 가 느리면 행마다 최대 `connect_timeout=3`초 + DDL 시간만큼 지연된다(동기 호출).

### `start_run(...)` — `runs.py:92-174`
알고리즘(순서가 계약이다):
1. `repo_root = Path(repo_root)`; `d = label_dir(repo_root, label)` — label 검증. 나쁜 label 은 **호스트 게이트보다 먼저**
   `ValueError`(`:110-111`).
2. 호스트 게이트: `require_backtest_host()` 의 `RuntimeError` → `RunRefused` (`:112-115`).
3. git: `git_head`, `git_dirty` — 어떤 예외든 `RunRefused("... is not a readable git repository")` (`:116-120`).
4. dirty 이고 `allow_dirty=False` → `RunRefused` (`:121-125`). `allow_dirty=True` 면 `dirty: true` 로 기록된다.
5. `run_id = uuid4().hex[:12]` (48비트) (`:126`).
6. `data` 가 있으면 `oos.check(label, data.start, data.end, final=, run_id=)` — final 겹침 통과 시 여기서 **`FINAL.lock` 이 써진다**
   (`:127-128`).
7. `logs_dir = resolve_trials_dir(repo_root, trials_dir)`; `record_trial(label, config, logs_dir=)` (`:130-131`).
8. `Run(..., n_trials=count_trials(...))` (`:132`).
9. start 행 구성(`:134-151`): `event, run_id, label, ts, host, repo(=repo_root.resolve().name), git_sha, dirty, config(_jsonable),
   fingerprint, data(asdict), seed, final, n_trials, versions, argv`.
10. `_append(RUNS.jsonl, start_row)` (`:152`).
11. `yield run`; `BaseException` 이면 `status="failed"`, `error=format_exception_only(...)` 후 재전파(`:155-160`).
12. `finally`: end 행 `{event:"end", run_id, label, ts, status, error, duration_s(monotonic, 3자리), result(_jsonable)}` 를
    `_append` (`:161-174`).
- 엣지 케이스:
  - 게이트 1~6 중 하나라도 걸리면 파일을 안 쓴다(단, 6이 통과로 끝난 경우 `FINAL.lock` 은 이미 쓰였다).
  - **7·10 단계 실패 시 OOS 소진**: 6에서 `FINAL.lock` 을 쓴 뒤 `record_trial` 이 `TypeError`(아래 소견 1) 를 내거나 `_append` 가
    `OSError` 를 내면, 실행은 시작도 못 했는데 OOS 는 소진되고 RUNS.jsonl 에는 흔적이 없다.
  - body 가 `KeyboardInterrupt` 로 끝나면 `failed` 로 기록하고 재전파한다. `SIGKILL`·OOM 은 end 행이 없다 → `read_runs` 가
    `status: None`.
  - `allow_dirty=True` 여도 `git_head` 의 sha 는 커밋본이다(변경분은 sha 에 없음 — 기록의 `dirty` 플래그로만 구분).
- 복잡도: git subprocess 2회 + TRIALS 원장 전체 읽기 2회(`record_trials` 의 `_fingerprints`, `count_trials`) — 원장 줄 수 N 에 O(N).
- 부수효과: `FINAL.lock`(조건부), `TRIALS.jsonl` append, `RUNS.jsonl` append 2줄, DB upsert 2회.

### `read_runs(label, *, repo_root)` — `runs.py:177-205`
1. `RUNS.jsonl` 이 없으면 `[]`.
2. 줄마다 JSON 파싱, 실패·`run_id` 없음은 건너뜀(`:183-190`).
3. `merged.setdefault(rid, {"status": None})` — dict 삽입 순서 = 처음 본 순서(보통 start 순).
4. start: `event` 를 뺀 모든 키 + `started_at=ts` (`:192-194`). end: `status, error, duration_s, result, ended_at` (`:195-204`).
- 엣지: start 행이 잘리고 end 만 남은 run 은 `started_at` 키가 없다 → `kqc runs ls` 가 `'?'` 로 찍는다(`cli.py:142`).
  같은 `run_id` 의 start 가 두 번이면 뒤 값이 덮는다.
- 복잡도 O(파일 줄 수).

## 4. 데이터 흐름 명세

```
소비 스크립트 ──start_run(label, config, data, final, trials_dir)──┐
                                                                  ▼
  label_dir ─ validate ─> host gate ─> git head/dirty ─> oos.check ──(final&겹침)──> FINAL.lock
                                                                  │
                                       resolve_trials_dir ──> record_trial ──> <logs_dir>/<label>/TRIALS.jsonl
                                                                  │                         │
                                                                  │                  count_trials → Run.n_trials (DSR N)
                                                                  ▼
                                <runs_root>/<label>/RUNS.jsonl ← start 행 ──> runindex.upsert ──> Postgres kqc_runs (선택)
                                                                  │
                                              yield Run ── body: run.log_result({...})
                                                                  │
                                <runs_root>/<label>/RUNS.jsonl ← end 행(status, error, duration_s, result) ──> runindex.upsert
read_runs(label) ── RUNS.jsonl ── run_id 병합 ──> kqc runs ls
```

## 5. 상태·동시성·I/O

- 파일: `RUNS.jsonl`(append, 줄 단위, 잠금 없음), `TRIALS.jsonl`(`stats.trials` 가 append), `FINAL.lock`(oos).
  여러 프로세스가 같은 label 로 동시에 쓰면 한 줄 `write` 가 대개 원자적이지만 보장은 없다(대형 config 행).
- subprocess: `git rev-parse HEAD`, `git status --porcelain ...`, (oos) `git rev-parse HEAD`.
- 환경변수: `KQC_RUNS_ROOT`(경로), `KR_QUANT_DB`(색인).
- 시각: `now_kst()` (ts), `time.monotonic()` (duration).
- RNG: `uuid.uuid4()` — OS 난수, 시드와 무관.
- `sys.argv` 를 그대로 기록한다 — 명령행에 비밀값을 넣으면 git 추적 파일에 남는다.

## 6. 불변 조건과 계약

- 게이트를 통과하지 못하면 RUNS/TRIALS 파일을 쓰지 않는다(`tests/runtime/test_runs.py:41`).
- 통과한 실행은 정확히 start 1줄과(정상 종료·예외 시) end 1줄을 남긴다. 예외는 기록 후 재전파한다.
- `Run.n_trials` 는 이 실행의 config 까지 포함한 distinct 지문 수다.
- 파일이 정본이고 색인 실패는 실행을 막지 않는다(`test_runs.py:128`).

## 7. 리뷰 소견

1. **[High] `FINAL.lock` 을 쓴 뒤 원장 기록이 실패하면 OOS 가 흔적 없이 소진된다** — `runs.py:127-128` → `:131`, `:152`;
   원인 `stats/trials.py:81`.
   트리거: `start_run("L", {"hold": np.int64(300)}, data=oos_range, final=True)`. `oos.check` 가 `FINAL.lock` 을 쓰고 통과한 뒤,
   `record_trial` → `record_trials` 의 `json.dumps(row, sort_keys=True, ensure_ascii=False)`(`default` 없음)가 `np.int64` 에서
   `TypeError` 를 낸다(`config_fingerprint` 는 `default=str` 이라 통과하므로 지문 계산 단계에서는 안 걸린다). `np.bool_`, 정수·문자열
   키가 섞인 config(`sort_keys` 비교 실패)도 같다. 결과: RUNS.jsonl 에 start/end 가 없고 `FINAL.lock` 만 남아 같은 label 의 최종
   평가는 영구히 거부된다(되돌리려면 사람이 git 에서 삭제). 비final 실행에서도 같은 config 는 매번 `TypeError` 로 죽는다. 제안(동작
   보존): `oos.check` 호출 **전에** `json.dumps(config, sort_keys=True)` 로 직렬화 가능성을 먼저 검증하고, `FINAL.lock` 쓰기를
   start 행 append 직후로 옮기거나(`check(..., write_final=False)` + 별도 `oos.consume_final()`), 최소한 실패 시 start 행에
   `"final_lock_written": true` 를 남길 수 있도록 순서를 바꾼다.
2. **[Low] `kqc run` 으로 돌면 `repo` 필드가 worktree 이름이 된다** — `runs.py:140`.
   트리거: `kqc run scalp-it -- ...` 는 `~/.kqc/wt/scalp-it-<sha12>` 에서 실행된다(`cli.py:92`, `:98`). 소비 스크립트의 `repo_root`
   가 그 경로면 `repo: "scalp-it-0123456789ab"` 로 기록되고 Postgres `kqc_runs.repo` 도 sha 마다 다른 값이 되어 레포별 조회가
   갈라진다. 제안: `KQC_RUNS_ROOT` 가 설정돼 있으면 그 경로의 이름을, 아니면 `git rev-parse --git-common-dir` 의 부모 이름을 쓴다
   (새 필드 `repo_name` 으로 추가하면 기존 `repo` 는 그대로).
3. **[Low] 나쁜 label 이 `RunRefused` 가 아닌 `ValueError` 로, 호스트 게이트보다 먼저 나간다** — `runs.py:111`.
   docstring(`:10`) 은 "하나라도 걸리면 RunRefused" 라고 쓴다. 호출자가 `except RunRefused` 만 하면 label 오류가 빠져나간다.
   제안: docstring 에 예외 종류를 명시하거나 `ValueError` 를 `RunRefused` 로 감싼다(메시지 불변).
4. **[Low] 결과·config 의 numpy 값이 문자열로 기록된다** — `runs.py:81-82`, `:143`, `:172`.
   트리거: `run.log_result({"mean_bp": np.float32(-3.1), "curve": np.array([...])})` → `"-3.1"`, `"[...]"` 문자열. `np.float64` 는
   float 하위라 숫자로 남지만 float32·int64 는 문자열이 되어 Postgres `result` jsonb 집계에서 숫자로 안 읽힌다. 제안: `research/sweep.py`
   의 `_jsonable`(`sweep.py:81-98`)처럼 `.item()`/`tolist()` 재귀 변환을 쓰는 새 헬퍼를 두되, 기존 기록 형식 변경이 소비 레포 비교
   스크립트에 영향이 없는지 확인 후 적용한다.
5. **[Info] 색인 upsert 가 동기라 body 종료 지연을 만든다** — `runs.py:89`. DB 가 응답 없는 경우 `finally` 안 end 행에서 최대
   `connect_timeout` 3초 + 쿼리 시간 대기한다. 실행 결과에는 영향 없음.
6. **[Info] `sys.argv` 가 git 추적 파일에 기록된다** — `runs.py:150`. 비밀값을 인자로 넘기지 않는다는 운영 규칙이 필요하다.

## 8. 테스트 커버리지

- `tests/runtime/test_runs.py` — 비 simnode 무기록(`:41`), dirty 거부/허용(`:49`), 미추적 무시(`:59`), 기록 커밋 후 연속 실행(`:65`),
  start/end 행(`:78`), 원장 distinct 집계(`:95`), 예외 기록·재전파(`:103`), final OOS 경로·1회(`:111`), 색인 실패 무시(`:128`),
  DSN 없는 upsert(`:137`), `read_runs` 병합(`:142`), `trials_dir`(`:153`).
- `tests/research/test_sweep.py` — 스윕·optuna 를 통한 간접 경로.
- 미검증: numpy 타입 config(소견 1), final 통과 후 기록 실패, `KQC_RUNS_ROOT` 아래 `repo` 필드, 동시 append.
