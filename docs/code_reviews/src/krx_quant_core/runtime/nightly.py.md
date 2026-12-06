# `src/krx_quant_core/runtime/nightly.py` — 심층 리뷰

> 기준 커밋 c25c58d · 311줄 · 소비 레포 `research/nightly.toml` 의 job 을 simnode 에서 서로 격리해 순서대로 실행하고, 날짜별 요약을 레포×job 상태표로 읽는다

## 1. 역할과 위치

장 마감 뒤 cron 이 평일마다 돌리는 시뮬레이션 job 자리다(docstring `nightly.py:1-27`). 핵심 설계 셋:
- job 마다 별도 프로세스 그룹(`start_new_session=True`) + 각자 timeout, 타임아웃이면 `os.killpg` 로 그룹째 종료.
- cron PATH(`/usr/bin:/bin`) 에 `~/.local/bin` 등을 **뒤에** 붙여 `cmd[0]` 을 해석하고 자식에게도 넘긴다(daytrade-it job 이
  2026-09-23 부터 rc=127 로 조용히 죽어 있던 사고, `nightly.py:19-23`).
- `read_status` 로 최근 N 일 결과를 표로 만들어 `kqc nightly status` 가 최근 실패 시 exit 1.

가져다 쓰는 곳: `runtime/cli.py:36`(`read_status`, `run_nightly`), 테스트 `tests/runtime/test_nightly.py:12`.
`runtime/__init__.py` 는 재수출하지 않는다.

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `EXTRA_PATH_DIRS` | `tuple[str, ...]` | — | — | `("~/.local/bin", "~/.cargo/bin", "/usr/local/bin")` (`:62`) |
| `Job` | `Job(name, cmd, timeout_min=60, weekdays_only=True)` | frozen dataclass | — | |
| `JobResult` | `JobResult(name, rc, secs, timed_out, skipped=None)` | frozen dataclass | — | 요약 JSON 행 |
| `JobStatus` | `JobStatus(repo, name, by_date={})` | dataclass | — | `latest`, `latest_failed`, `fail_streak` |
| `load_jobs` | `(repo_root) -> list[Job]` | job 목록 | `ValueError`(name/cmd 누락), `TOMLDecodeError` | 파일 없으면 `[]` |
| `augmented_path` | `(base: str \| None = None) -> str` | PATH 문자열 | — | 중복 제거, 순서 유지 |
| `resolve_executable` | `(name, path=None) -> str \| None` | 실행 파일 경로 | — | `shutil.which` |
| `run_nightly` | `(repo_root, *, only=None, dry_run=False, out_root=None, today=None) -> list[JobResult]` | 결과 | `RunRefused`(비 simnode), `ValueError`(repo 없음·`only` 없음), `OSError`(로그 경로) | |
| `read_status` | `(out_root=None, *, days=7, today=None, warn=None) -> list[JobStatus]` | (repo, name) 정렬 | — | 손상 JSON 은 `warn` 후 건너뜀 |

## 3. 함수·클래스별 상세

### `Job` / `JobResult` — `nightly.py:65-79`
`JobResult.rc` 는 skip 이면 `None`, 실행 파일 못 찾음·시작 실패면 127, 그 외 자식 rc(시그널 종료면 음수, 예: SIGKILL → -9).

### `load_jobs(repo_root)` — `nightly.py:82-106`
1. `<repo_root>/research/nightly.toml` 이 파일이 아니면 `[]` (`:87-89`).
2. `tomllib.load`, `data.get("job", [])` 순회(`:90-93`).
3. `name`·`cmd` 누락 시 `ValueError(f"{path}: job[{i}] 에 {key!r} 가 없다")` (`:94-97`).
4. `Job(name=raw["name"], cmd=list(raw["cmd"]), timeout_min=float(...,60), weekdays_only=bool(...,True))` (`:98-105`).
- 엣지: `cmd` 가 **문자열**이면 `list("uv run ...")` 가 글자 단위 리스트가 된다(소견 3). `name` 타입 검증 없음(정수도 통과, 로그 파일명에 그대로).
  `[[job]]` 대신 `[job]` 테이블 하나로 쓰면 `data["job"]` 이 dict 라 순회가 키 문자열(`"name"`, `"cmd"`, ...)을 돌고,
  `key not in raw` 가 부분 문자열 검사가 되어 첫 키 `"name"` 에서 `"cmd" not in "name"` → `ValueError("job[0] 에 'cmd' 가 없다")` 처럼
  원인과 다른 메시지가 나간다.

### `augmented_path(base=None)` — `nightly.py:109-120`
현재 PATH(또는 `base`)를 `os.pathsep` 로 쪼개고 `EXTRA_PATH_DIRS` 를 `expanduser` 해 뒤에 붙인다. 빈 성분과 중복을 뺀다(선형 탐색 —
O(n²) 이지만 n 은 작다).

### `resolve_executable(name, path=None)` — `nightly.py:123-125`
`shutil.which(name, path=augmented_path() if path is None else path)`. `name` 에 `/` 가 있으면 `which` 는 경로 자체를 검사한다
(상대경로는 **현재 프로세스 cwd** 기준 — 자식 cwd 인 `repo_root` 가 아님).

### `_run_one(job, *, repo_root, log_path)` — `nightly.py:128-165`
1. 시작 시각, `augmented_path()`, `env = {**os.environ, "PATH": path}` (`:129-131`).
2. 로그 파일을 `wb` 로 연다 — 같은 날 재실행은 덮어쓴다(`:132`).
3. `cmd` 가 비었거나 실행 파일을 못 찾으면 로그에 찾은 PATH 를 적고 rc=127 (`:133-139`).
4. `Popen(["nice", "-n", "10", exe, *cmd[1:]], cwd=repo_root, stdout=log, stderr=STDOUT, start_new_session=True, env=env)` (`:141-148`).
   `nice` 자체는 `Popen` 의 PATH 탐색(부모 PATH)으로 찾는다. `OSError` 면 rc=127 (`:149-153`).
5. `proc.wait(timeout=timeout_min*60)`; 타임아웃이면 `os.killpg(proc.pid, SIGKILL)`(이미 사라졌으면 무시) 후 `wait()` (`:154-163`).
6. `JobResult(rc=proc.returncode, secs, timed_out)` (`:164-165`).
- 엣지: `nice` 는 `exec` 로 자기 자신을 대상 프로그램으로 바꾸므로 `proc.pid` 가 세션·그룹 리더다 — `killpg(proc.pid)` 가 맞다.
  정상 종료한 job 이 남긴 백그라운드 자손은 그룹 kill 대상이 아니다(타임아웃일 때만 죽인다). `timeout_min<=0` 은 즉시 타임아웃.
- 부수효과: 로그 파일, 자식 프로세스 그룹.

### `run_nightly(...)` — `nightly.py:168-218`
1. 호스트 게이트 → `RunRefused` (`:177-180`).
2. `repo_root` 가 디렉터리가 아니면 `ValueError` (`:181-184`) — 없는 경로가 "job 0개 성공" 으로 끝나던 문제를 막는다.
3. `load_jobs`, `only` 필터, `only` 가 있는데 비면 `ValueError` (`:185-188`).
4. `repo_name = repo_root.resolve().name`, `day = today or now_kst().date()`, `out = out_root or ~/.kqc/nightly`, `date_dir` 생성(`:190-194`).
5. 주말(토·일, `:196`) + `weekdays_only` → skip "weekend"; `dry_run` → skip "dry-run"; 아니면 `_run_one` (`:198-211`).
   공휴일은 평일로 친다(KRX 휴장일 판정 없음).
6. `<date_dir>/<repo_name>.json` 에 결과 목록을 `write_text` (`:213-217`) — **같은 날 같은 레포의 이전 요약을 통째로 덮는다**.
- 엣지 케이스:
  - `--dry-run`·`--only` 실행도 요약을 덮는다(소견 1).
  - job 이름에 `/` 가 있으면 로그 경로 부모가 없어 `_run_one` 의 `open` 이 `FileNotFoundError` — 남은 job 과 요약 쓰기가 모두 중단된다(소견 2).
  - job 0개면 빈 리스트 요약을 쓴다.
- 복잡도: job 수 × 각 job 실행 시간(직렬).

### `JobStatus` — `nightly.py:221-253`
- `by_date`: ISO 날짜 → 상태. `read_status` 가 날짜 오름차순으로 채우므로 삽입 순서 = 날짜 순.
- `latest` (`:230-232`): 마지막 값. src·tests 어디서도 쓰지 않는다.
- `latest_failed` (`:234-241`): 뒤에서부터 skip 을 건너뛴 첫 상태가 `ok` 가 아니면 True.
- `fail_streak` (`:243-253`): 뒤에서부터 skip 건너뛰며 `ok` 를 만날 때까지 실패 수.

### `_status_of(row)` — `nightly.py:256-261`
`skipped` → `skipped:<why>`, `timed_out` → `timeout`, `rc == 0` → `ok`, 그 외 `rc=<rc>`.

### `read_status(out_root=None, *, days=7, today=None, warn=None)` — `nightly.py:264-303`
1. `out` 이 디렉터리가 아니면 `[]`.
2. 이름이 ISO 날짜이고 `today` 이하인 디렉터리만 정렬(`:280-283`). 문자열 비교(`d.name <= limit`).
3. 마지막 `days` 개(`days<=0` 이면 전부) — **달력 일수가 아니라 기록이 있는 날짜 디렉터리 수**다(`:284`).
4. 각 `*.json` 을 읽어 리스트가 아니면 건너뜀, 읽기 실패는 `warn` (`:286-295`).
5. 파일 stem 을 repo 로, 행마다 `(repo, name)` 키로 `by_date[d.name] = _status_of(row)` (`:296-302`).
6. 키 정렬 순 반환.
- 호스트 가드 없음 — 읽기 전용이라 어디서나 본다(`:274-275`).

### `_is_iso_date(name)` — `nightly.py:306-311`
`date.fromisoformat` 성공 여부. Python 3.11+ 는 `20261206` 같은 기본 표기도 받지만, 그 이름은 `d.name <= limit` 문자열 비교에서
대부분 걸러진다(`'2026120…' > '2026-12-…'`).

## 4. 데이터 흐름 명세

```
cron ──> kqc nightly ~/git/R ──> run_nightly(today=KST 날짜)
   research/nightly.toml ──load_jobs──> [Job...] ──(only 필터)──> 순서대로
      주말 & weekdays_only ─> JobResult(skipped="weekend")
      dry_run              ─> JobResult(skipped="dry-run")
      else ─ _run_one: PATH 보강 → which(cmd[0]) → nice -n 10 exe args (새 세션, cwd=R)
                        stdout/stderr ─> ~/.kqc/nightly/<date>/R-<job>.log
                        timeout ─> killpg(SIGKILL)
   [JobResult...] ──> ~/.kqc/nightly/<date>/R.json  (덮어쓰기)
   cli: 줄마다 "<date>  job  status  secs", 실패 시 stderr FAILED 줄, exit 0/1

kqc nightly status ──> read_status: ~/.kqc/nightly/<최근 days 개 날짜>/*.json ──> JobStatus(repo, job, by_date)
                     ──> 표 + streak, latest_failed 있으면 exit 1
```

## 5. 상태·동시성·I/O

- 파일: `<out>/<date>/<repo>-<job>.log`(`wb` 덮어쓰기), `<out>/<date>/<repo>.json`(`write_text` 덮어쓰기, 비원자적).
- subprocess: `nice -n 10 <exe> ...`, `start_new_session=True`, 환경 = 부모 환경 + 보강 PATH.
- 시그널: 타임아웃 시 `SIGKILL` 을 프로세스 그룹에.
- 환경변수: `PATH`(읽기·자식에 전달). 부모의 `KQC_RUNS_ROOT` 등도 그대로 상속된다.
- 동시성: job 은 직렬. 두 `kqc nightly` 가 같은 레포로 동시에 돌면 로그·요약이 서로 덮인다(잠금 없음).

## 6. 불변 조건과 계약

- job 하나의 실패·시작 실패·타임아웃이 다음 job 을 막지 않는다(`test_nightly.py:58`, `:109`).
- 요약 JSON 행 스키마: `name, rc, secs, timed_out, skipped`.
- `kqc nightly status` 의 exit 1 은 "가장 최근 **실행된** 날이 실패인 레포×job 이 있다" 는 뜻이다(skip 은 건너뜀).
- simnode 에서만 실행된다.

## 7. 리뷰 소견

1. **[Medium] 같은 날 `--dry-run`/`--only` 재실행이 cron 요약을 덮어 실패를 숨긴다** — `nightly.py:213-217`, 판정 `:234-241`.
   트리거: 16:00 cron 에서 job `a` 가 `rc=1` 로 실패 → `<date>/R.json` = `[a: rc=1, b: ok]`. 같은 날 사용자가 확인차
   `kqc nightly ~/git/R --dry-run` 을 돌리면 요약이 `[a: skipped:dry-run, b: skipped:dry-run]` 으로 바뀐다. `kqc nightly status` 는
   그날을 skip 으로 보고 전날 상태로 `latest_failed` 를 판정 — 오늘 실패가 사라진다. `--only b` 재실행도 `a` 행을 지운다.
   이 모듈의 목적("실패를 보이게", `:25-27`)에 정면으로 반한다. 제안: dry-run 은 요약을 쓰지 않거나, 기존 요약을 읽어 job 이름
   단위로 병합(새 결과가 skip 이면 기존 실행 결과를 보존)한다.
2. **[Low] job 이름에 경로 구분자가 있으면 nightly 전체가 중단된다** — `nightly.py:210`, `:132`.
   트리거: `name = "sweep/pair"` → 로그 경로 `<date>/R-sweep/pair.log` 의 부모가 없어 `log_path.open("wb")` 가 `FileNotFoundError`.
   `_run_one` 의 try 밖이라 남은 job 이 안 돌고 요약도 안 쓰여 `status` 에도 안 보인다. 제안: `load_jobs` 에서 `validate_label`
   (`gitstate.py:26`)로 이름을 검증해 `ValueError` 로 명확히 거부.
3. **[Low] `cmd` 를 문자열로 쓰면 글자 단위로 쪼개진다** — `nightly.py:100`.
   트리거: `cmd = "uv run python scripts/x.py"` → `list(...)` = `['u','v',' ',...]` → `resolve_executable('u')` 실패 → rc=127 과
   "executable not found: u" 로그. 원인이 TOML 형식이라는 단서가 없다. 제안: `isinstance(raw["cmd"], str)` 이면 `ValueError(f"job[{i}].cmd 는 배열이어야 한다")`.
4. **[Low] 요약 JSON 쓰기가 비원자적** — `nightly.py:214-217`. 쓰는 중 중단되면 `read_status` 가 그날 파일을 `warn` 후 건너뛰어 그 날의
   실패가 표에서 빠진다. 임시 파일 + `os.replace` 로 바꾼다.
5. **[Info] `read_status(days=N)` 은 달력 일수가 아니다** — `nightly.py:284`. 기록이 없는 날(주말 cron 미실행 등)은 세지 않으므로
   `--days 7` 이 2주 넘는 기간을 덮을 수 있다. CLI 도움말 "how many recent days"(`cli.py:253`)와 의미가 다르다 — 문서화하거나
   `today - timedelta(days)` 기준 필터를 옵션으로 둔다.
6. **[Info] `JobStatus.latest` 미사용** — `nightly.py:230-232`. src·tests 어디서도 참조하지 않는다.
7. **[Info] 휴장일은 평일로 실행된다** — `nightly.py:196`. KRX 휴장일 판정(`market` 모듈)을 쓰지 않는다. 의도라면 docstring 에 적는다.

## 8. 테스트 커버리지

- `tests/runtime/test_nightly.py` — TOML 파싱(`:44`), 파일 없음(`:54`), 성공·실패·타임아웃 격리(`:58`), 주말 skip(`:81`), `only`(`:90`),
  dry-run 미실행(`:99`), 나쁜 실행 파일이 다음 job 을 안 막음(`:109`), `only` 없음(`:137`), CLI exit 1(`:144`, `:175`), 비 simnode(`:168`),
  name/cmd 누락 인덱스(`:208`), repo 없음(`:216`), UTF-8 요약(`:222`), PATH 보강 순서(`:244`), cron PATH 밖 실행 파일(`:252`),
  못 찾을 때 PATH 로그(`:275`), status 그룹·streak(`:295`), days·미래 날짜(`:329`), 디렉터리 없음(`:338`).
- 미검증: 같은 날 재실행 덮어쓰기(소견 1), 이름 경로 구분자(소견 2), 문자열 `cmd`(소견 3), 타임아웃 후 손자 프로세스 정리(그룹 kill
  자체는 `:58` 의 timeout 케이스가 간접 확인).
