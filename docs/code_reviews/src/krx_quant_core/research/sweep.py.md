# `src/krx_quant_core/research/sweep.py` — 심층 리뷰

> 기준 커밋 c25c58d · 269줄 · config 리스트를 프로세스 풀로 병렬 실행하고, 모두 시행 원장에 적고, git sha·데이터 구간·objective·config 키로 결과를 디스크 캐시한다

## 1. 역할과 위치

`research` 의 기본 탐색 엔진이다(docstring `sweep.py:1-28`). 규칙 넷:
- objective 는 모듈 최상위 함수(피클 가능)여야 한다.
- 스윕 전체를 `start_run` 하나로 감싸고 **모든** config 를 원장에 적는다(DSR N).
- 캐시 키 = git sha + `DataSpec` + config 지문 + `모듈.qualname`. dirty 트리면 캐시 읽기·쓰기 모두 끈다.
- 캐시 값은 JSON 기본형으로 재귀 변환해 저장, 쓰기는 임시 파일 + `os.replace`, 손상 파일은 miss.

가져다 쓰는 곳:

| 위치 | 사용 |
|---|---|
| `research/__init__.py:10` | `SweepResult, grid, run_sweep` 재수출 |
| `research/optuna.py:23` | `SweepResult` |
| `research/evolve/pool.py:23`, `:56` | `_default_n_jobs` (비공개 함수 교차 import) |
| 테스트 | `tests/research/test_sweep.py` |

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `grid` | `(**axes: Sequence) -> list[dict]` | 데카르트 곱, 키 순서 = 인자 순서 | — | 빈 축 → `[]`; 축 없음 → `[{}]` |
| `run_sweep` | `(objective, configs, *, label, repo_root, data, n_jobs=None, cache=True, seed=0, allow_dirty=False, trials_dir=None) -> SweepResult` | | `RunRefused`/`OOSLocked`, `CalledProcessError`(git, 게이트 전), `TypeError`(지표 직렬화·원장 직렬화), `BrokenProcessPool`, `ValueError`(`KQC_MAX_JOBS`·`n_jobs<=0`) | objective 예외는 error 행 |
| `SweepResult` | `SweepResult(frame, n_trials, label, config_keys=())` | dataclass | — | |
| `SweepResult.best` | `(metric, *, returns_key=None, maximize=True) -> dict` | `{"config", metric, "dsr"}` | `KeyError`(열 없음), `ValueError`(후보 없음) | DSR 은 숫자만 |

## 3. 함수·클래스별 상세

### `grid(**axes)` — `sweep.py:56-60`
`itertools.product` 로 조합, `dict(zip(keys, combo, strict=True))`. 값의 타입을 그대로 보존한다 — `grid(hold=np.arange(60, 301, 60))`
는 `np.int64` 값을 가진 config 를 낸다(소견 1 의 트리거). 복잡도 O(∏|축|).

### `_DEFAULT_MAX_JOBS` / `_default_n_jobs()` — `sweep.py:53`, `:63-65`
`int(os.environ.get("KQC_MAX_JOBS", 14))` 와 `cpu_count()-2` 의 최솟값, 최소 1. `KQC_MAX_JOBS` 가 정수가 아니면 `ValueError`.
`EvoPool` 도 같은 상한을 쓴다(`pool.py:55-56`) — simnode 에서 실매매 데몬과 CPU 를 나누기 위한 상한.

### `_objective_id(objective)` — `sweep.py:68-69`
`f"{objective.__module__}.{objective.__qualname__}"`. 스크립트로 직접 실행한 파일의 함수는 `__main__.objective` 가 된다(소견 3).

### `_cache_key(git_sha, data, cfg, objective_id)` — `sweep.py:72-78`
`sha256(json.dumps([git_sha, asdict(data), config_fingerprint(cfg), objective_id], default=str))`. 데이터 **내용**·의존성 판(uv.lock 은
git sha 에 포함)·환경변수·미추적 파일은 키에 없다.

### `_jsonable(value, path="metrics")` — `sweep.py:81-98`
None/str/bool/int/float 그대로; `ndarray` → `tolist()` 재귀; `np.generic` → `.item()` 재귀; dict(키는 str 만, 아니면 `TypeError`);
list/tuple → list; 그 밖은 `TypeError(path 포함)`. NaN·inf 는 float 로 통과하고 `json.dumps` 가 `NaN`/`Infinity` 로 쓴다(표준 JSON 아님,
Python 은 다시 읽음). 튜플은 리스트로 바뀐다.

### `_read_cache(path)` — `sweep.py:101-106`
읽기·디코드·JSON 실패는 `None`(miss). 최상위가 dict 가 아니면 None.

### `_write_cache(path, metrics)` — `sweep.py:109-118`
같은 폴더에 `mkstemp` → 쓰기 → `os.replace`. 실패 시 임시 파일 삭제 후 재전파. `fsync` 는 하지 않는다(정전 시 빈 파일 가능 → 다음에
손상으로 miss 처리되므로 안전).

### `_run_one(objective, cfg, *, git_sha, data, cache_dir)` — `sweep.py:121-149`
자식 프로세스에서 그대로 실행된다.
1. `cache_dir` 가 있으면 키 계산 → `_read_cache` → 적중이면 `{**cfg, **cached}` (`:134-140`).
2. `objective(cfg)` — `Exception` 이면 `{**cfg, "error": repr(exc)}` (`:141-144`). 오류는 캐시하지 않는다.
3. 캐시가 켜져 있으면 `_jsonable(metrics)` 로 변환(`TypeError` 는 삼키지 않음) 후 `_write_cache` (`:145-148`).
4. `{**cfg, **metrics}` (`:149`).
- 엣지: 캐시가 꺼져 있으면(dirty 또는 `cache=False`) **원래 타입** 지표를 돌려주고, 켜져 있으면 변환된 지표를 돌려준다 — 같은 objective 라도
  dirty 여부에 따라 frame 의 열 dtype 이 달라질 수 있다(예: 튜플 vs 리스트). docstring(`:22-25`)은 "캐시가 켜져 있으면" 이라고 범위를 밝힌다.
  `BaseException`(예: `SystemExit`, `KeyboardInterrupt`)은 잡지 않는다. 자식이 segfault·OOM 으로 죽으면 부모 `fut.result()` 가
  `BrokenProcessPool`.

### `SweepResult` / `SweepResult.best` — `sweep.py:152-193`
- `n_trials` = 원장 distinct 지문 수 = 개별 config distinct 수 + 1(스윕 요약 config) (`:156-161`).
- `config_keys` = `configs[0]` 의 키(`:167-171`, `:268`).
- `best` 단계: 열 확인(`:182-183`) → `notna` 후보(`:184-186`) → `idxmax`/`idxmin` (`:187`, 동률이면 첫 행) → `candidates.loc[idx]` →
  `config_keys` 로 config 재구성(`:189`) → `returns_key` 가 있으면 `deflated_sharpe_from_sample(np.asarray(row[returns_key]), n_trials)` (`:191-192`).
- 엣지: 행 `Series` 는 열 dtype 을 섞어 만들어지므로, 모든 열이 숫자(int config + float metric)면 `float64` 로 올라가 int config 가
  `300.0` 이 된다(소견 5). error 행은 metric 이 NaN 이라 후보에서 빠진다. `returns_key` 행이 NaN(에러 행)일 일은 위 필터로 없다.

### `run_sweep(...)` — `sweep.py:196-269`
1. `configs = list(configs)`; `n_jobs` 기본 `_default_n_jobs()`; `logs_dir = resolve_trials_dir(...)` (`:221-225`).
2. `cache and not git_dirty(repo_root)` 면 `cache_dir = expanduser(KQC_CACHE or "~/.kqc/cache") / label` (`:226-229`) — **`start_run` 게이트
   전에** git 을 부른다. 레포가 아니면 여기서 `CalledProcessError`(RunRefused 아님).
3. `sweep_config = {sweep_n, configs_fp(=config_fingerprint({"c": configs})), seed}` (`:231-235`).
4. `with start_run(label, sweep_config, ..., trials_dir=trials_dir) as run:` (`:236-244`).
5. `record_trials(label, configs, logs_dir=)` — 모든 config 를 실행 **전에** 원장에(`:245`).
6. `git_sha = git_head(repo_root)` (`:247`).
7. `n_jobs == 1` 또는 config ≤ 1 개면 직렬, 아니면 `ProcessPoolExecutor(max_workers=n_jobs)` 로 전부 submit, **제출 순서**로 `result()`
   (`:248-261`) — frame 행 순서가 결정적이다.
8. `count_trials`, error 행 수, `run.log_result({n, errors, n_trials})` (`:263-265`).
9. `SweepResult(DataFrame(rows), n_trials, label, config_keys)` (`:267-269`).
- 엣지 케이스:
  - 빈 grid: 원장에 요약 config 만, `rows=[]`, 빈 frame, `best()` 는 `KeyError`.
  - 워커 크래시: `fut.result()` 의 `BrokenProcessPool` 이 `with` 를 빠져나가 `start_run` 이 `failed` 로 기록. 이미 끝난 config 의 캐시는 남는다.
    원장에는 모든 config 가 이미 적혀 있어 N 은 보존된다.
  - 캐시 적중: objective 를 부르지 않는다. 적중/미적중 행 모양은 같다(캐시 켜짐 기준).
  - dirty 트리: `allow_dirty=False` 면 `start_run` 이 거부, `True` 면 캐시 없이 실행.
  - 지표 `TypeError`(직렬화 불가): 자식에서 올라와 스윕 전체가 실패(`tests/research/test_sweep.py:260`).
- 복잡도: config 수 C 에 대해 objective C 회(캐시 미적중분) + 원장 읽기 O(N). 메모리: 모든 행을 부모에 모은다.
- 부수효과: TRIALS/RUNS 기록, `~/.kqc/cache/<label>/<sha256>.json`, 자식 프로세스.

## 4. 데이터 흐름 명세

```
configs ──list──┐
                ├─ git_dirty(repo) ── clean & cache ──> cache_dir = $KQC_CACHE/<label>
                └─ start_run(label, {sweep_n, configs_fp, seed}) ── 게이트·OOS·TRIALS(+1)·RUNS start
                     record_trials(label, configs) ──> TRIALS.jsonl (모든 config, 실행 전)
                     git_head ──> sha
                     ┌──────────── ProcessPoolExecutor(n_jobs) / 직렬 ─────────────┐
                     │ _run_one(cfg): key=sha256(sha, DataSpec, fp(cfg), mod.qualname)│
                     │   hit  ──> {**cfg, **cached}                                 │
                     │   miss ──> objective(cfg) ─ex─> {**cfg, error}               │
                     │                └─ok─> _jsonable ─> tmp+os.replace ─> cache   │
                     └──────────── 제출 순서로 rows ───────────────────────────────┘
                     count_trials ──> run.log_result({n, errors, n_trials}) ── RUNS end
SweepResult(frame, n_trials, label, config_keys) ── best(metric, returns_key) ── deflated_sharpe_from_sample(n_trials)
```

## 5. 상태·동시성·I/O

- 환경변수: `KQC_MAX_JOBS`(병렬 상한), `KQC_CACHE`(캐시 루트, 기본 `~/.kqc/cache`), 간접 `KQC_RUNS_ROOT`, `KR_QUANT_DB`.
- 프로세스 풀: `ProcessPoolExecutor` 기본 시작 방식(Linux Python 3.11–3.13 은 `fork`). `EvoPool` 은 `spawn` 을 명시하는데
  (`pool.py:68`) 여기는 아니다 — 부모가 numba 스레드 풀을 이미 띄운 뒤 fork 하면 자식의 스레드 상태가 불완전할 수 있다. 스레드 환경변수
  (`NUMBA_NUM_THREADS` 등)도 제한하지 않아 `n_jobs × BLAS/numba 스레드` 과구독 가능.
- 파일: 캐시 쓰기는 원자적(`os.replace`). 두 스윕이 같은 키를 동시에 쓰면 마지막 replace 가 이긴다(내용이 같아야 정상).
- git: `status --porcelain`(게이트 전), `rev-parse HEAD` ×2(start_run, `:247`).
- RNG: 이 모듈은 난수를 쓰지 않는다. `seed` 는 기록용으로만 `start_run`·요약 config 에 들어간다 — objective 에 전달되지 않는다.

## 6. 불변 조건과 계약

- 실행되는 모든 config 는 실행 전에 원장에 있다(`:245`).
- frame 행 순서 = `configs` 순서(병렬이어도). `n_jobs=1` 과 `2` 의 frame 이 같다(`test_sweep.py:75`).
- 캐시는 clean 트리에서만 읽고 쓴다(`test_sweep.py:233`).
- 통계는 숫자만 낸다(`best` 의 `dsr` 은 판정 키 없음 — CLAUDE.md 규칙).

## 7. 리뷰 소견

1. **[Medium] numpy 정수 값이 든 grid 는 스윕을 시작하자마자 죽인다** — `sweep.py:245` → `stats/trials.py:81`.
   트리거: `grid(hold=np.arange(60, 301, 60), thr=[0.5])` → config 값이 `np.int64`. `start_run` 은 통과(요약 config 는 문자열 지문)하고
   RUNS start 행까지 쓴 뒤 `record_trials` 의 `json.dumps(row, sort_keys=True, ensure_ascii=False)`(default 없음)가 `TypeError` →
   스윕이 `failed` 로 기록되고 objective 는 한 번도 안 돈다. `config_fingerprint` 는 `default=str` 이라 지문 계산에서는 안 걸려 원인이
   늦게 드러난다. 제안: `grid` 에서 `np.generic` 을 `.item()` 으로 바꾸는 새 옵션(`native=True`) 또는 `run_sweep` 진입 시 직렬화 가능성
   선검사로 `start_run` 전에 `TypeError` 를 낸다. 기존 정상 입력의 지문은 바뀌지 않는다(`np.int64(60)` 의 `default=str` 지문 `"60"` 과 int
   `60` 의 지문은 다르므로, 변환 옵션은 기본 off 로).
2. **[Medium] 캐시 키에 데이터 내용이 없다 — 같은 sha·같은 구간 재실행이 데이터 정정 전 결과를 돌려준다** — `sweep.py:72-78`
   (docstring `:16-17` "코드나 데이터가 바뀌면 키가 바뀌어").
   트리거: 스윕 후 DB 에서 결측 거래일을 백필하거나 수정주가를 고친 뒤 같은 커밋·같은 `DataSpec` 으로 다시 돌린다 → 전부 캐시 적중,
   옛 데이터 결과. docstring 의 "데이터가 바뀌면" 은 구간이 바뀔 때만 참이다. 제안: `run_sweep(..., data_version: str | None = None)` 을
   키에 넣는 새 인자(기본 None 이면 키 불변), docstring 정정. `data` 층의 mmap 캐시 해시가 있으면 그것을 넘기게 안내.
3. **[Medium] `__main__` objective 는 스크립트끼리 캐시를 공유한다** — `sweep.py:68-69`.
   트리거: `scripts/a.py` 와 `scripts/b.py` 가 각각 `def objective(cfg)` 를 갖고 `python scripts/a.py` / `python scripts/b.py` 로 같은 label·
   같은 커밋·같은 DataSpec·같은 config 를 돌린다. 둘 다 `_objective_id == "__main__.objective"` 라 b 가 a 의 결과를 캐시 적중으로 받는다.
   `test_sweep.py:268` 은 서로 다른 이름(`objective_ok`/`objective_other`)만 시험한다. 제안: `__module__ == "__main__"` 이면
   `sys.modules["__main__"].__file__` 의 레포 상대경로를 id 에 붙인다(그 밖의 키는 불변).
4. **[Low] 게이트 전 `git_dirty` 가 `RunRefused` 가 아닌 예외를 낸다** — `sweep.py:228`.
   트리거: `repo_root` 오타·git 레포 아님 → `subprocess.CalledProcessError`. `start_run` 은 같은 상황을 `RunRefused("not a readable git
   repository")` 로 바꾸지만(`runs.py:116-120`) 여기서 먼저 터진다. 호출자의 `except RunRefused` 가 못 잡는다. 제안: try 로 감싸 실패 시
   `cache_dir=None` 으로 두고 판단을 `start_run` 에 맡긴다.
5. **[Low] `best()` 가 정수 config 를 float 로 돌려줄 수 있다** — `sweep.py:188-189`.
   트리거: `grid(hold=[60, 120])` + objective `{"score": float}` → frame 의 모든 열이 숫자라 `candidates.loc[idx]` 가 `float64` Series,
   `best()["config"] == {"hold": 120.0}`. 이 dict 로 `config_fingerprint` 를 다시 내면 원장 지문과 다르다(`"120.0"` vs `"120"`). 제안: 행
   대신 `self.frame.loc[idx, list(config_keys)]` 를 열 dtype 을 보존하는 방식(`.to_dict("records")` 로 해당 행만)으로 읽는다. 반환 키 구조는
   그대로.
6. **[Info] fork 기본 시작 방식과 스레드 과구독** — `sweep.py:254`. `EvoPool` 이 같은 교훈으로 spawn + 스레드 1 을 강제한 것(`pool.py:3-13`)과
   대조된다. 숫자 동일성에는 영향이 없으나 simnode 의 실매매 데몬 CPU 를 뺏을 수 있다. `mp_context` 인자와 스레드 env 제한 옵션을 둘 수 있다.
7. **[Info] `n_jobs<=0` 검증 없음** — `sweep.py:248`, `:254`. `n_jobs=0` 은 `len(configs) > 1` 일 때 `ProcessPoolExecutor(max_workers=0)`
   의 `ValueError` 로, 이미 RUNS start 행을 쓴 뒤 실패한다. 진입 시 검증하면 기록이 깨끗하다.

## 8. 테스트 커버리지

- `tests/research/test_sweep.py` — grid 곱·키 순서(`:65`), n_jobs 1·2 동일 frame(`:75`), 캐시 적중(`:84`), 원장 distinct(`:94`),
  objective 예외 격리(`:103`), `best` + DSR(`:115`)·DSR 없음(`:128`), dirty 시 캐시 끔(`:233`), numpy 지표 JSON 캐시(`:249`), 직렬화 불가
  지표 `TypeError`(`:260`), objective 정체성 키(`:268`), 원자적 쓰기·손상 miss(`:279`).
- 미검증: numpy 정수 config(소견 1), 데이터 버전(소견 2), `__main__` 충돌(소견 3), 비 git `repo_root`, 워커 크래시(`BrokenProcessPool`),
  `best()` dtype 승격, `KQC_MAX_JOBS` 파싱.
