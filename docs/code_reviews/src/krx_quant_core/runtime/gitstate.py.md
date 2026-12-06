# `src/krx_quant_core/runtime/gitstate.py` — 심층 리뷰

> 기준 커밋 c25c58d · 83줄 · 실행 기록이 쓰는 git 상태(HEAD·dirty)와 기록 경로(`research/runs`, `KQC_RUNS_ROOT`, 시행 원장 폴더) 계산

## 1. 역할과 위치

`runtime` 층의 가장 아래 헬퍼다. git 을 subprocess 로 부르고, label 을 경로로 바꾸며, `KQC_RUNS_ROOT` 환경변수로 기록 루트를
바꾼다(docstring `gitstate.py:1-5`). `kqc run` 은 일회용 worktree 에서 코드를 돌리되 기록은 원래 체크아웃에 남기려고 이 변수를
넘긴다(`runtime/cli.py:107`).

가져다 쓰는 곳:

| 위치 | 이름 |
|---|---|
| `runtime/runs.py:42` | `git_dirty, git_head, label_dir, resolve_trials_dir` |
| `runtime/oos.py:25` | `git_head, label_dir` |
| `runtime/cli.py:34` | `validate_label` (레포 이름 검증에 재사용) |
| `runtime/runindex.py:98` | `runs_root` (함수 안 지연 import) |
| `research/sweep.py:46` | `git_dirty, git_head, resolve_trials_dir` |
| `research/optuna.py:24` | `resolve_trials_dir` |
| `research/evolve/protocol.py:36` | `git_dirty, git_head` |
| 테스트 | `tests/runtime/test_runs.py:11`, `test_cli.py:11`, `test_oos.py:10`, `tests/research/test_sweep.py:14` (`label_dir`·`runs_root`) |

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `validate_label` | `(label: str) -> str` | 입력 그대로 | `ValueError` | `^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$` 이고 `..` 없음 |
| `git_head` | `(repo: Path \| str) -> str` | 40자 sha | `CalledProcessError`, `FileNotFoundError`(git 없음) | `git rev-parse HEAD` |
| `git_dirty` | `(repo: Path \| str) -> bool` | 추적 파일 변경 여부 | 같음 | 미추적·`research/runs` 무시 |
| `runs_root` | `(repo_root) -> Path` | `<KQC_RUNS_ROOT or repo_root>/research/runs` | — | 환경변수를 매 호출 읽음 |
| `label_dir` | `(repo_root, label) -> Path` | `runs_root/label` | `ValueError` | label 검증 포함 |
| `resolve_trials_dir` | `(repo_root, trials_dir) -> Path` | 시행 원장 폴더 | — | `None` → `runs_root`, 상대경로 → `repo_root` 기준 |

## 3. 함수·클래스별 상세

### `_LABEL` — `gitstate.py:23`
첫 글자 영숫자, 이후 영숫자·`.`·`_`·`-` 최대 99자(총 100자). `/`, 공백, 비ASCII 는 막힌다.

### `validate_label(label)` — `gitstate.py:26-30`
1. 정규식 불일치이거나 `".." in label` 이면 `ValueError`(`gitstate.py:28-29`).
2. 통과하면 입력을 그대로 돌려준다(체이닝용).
- 엣지: `"a..b"` 처럼 경로 조작이 아닌 이름도 `..` 포함이라 거부된다. `"."` 로 시작하는 이름은 정규식이 막는다.
- 복잡도 O(len). 부수효과 없음.

### `_git(repo, *args)` — `gitstate.py:33-37`
`subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True)` 의 stdout.
- 엣지: 레포가 아니면 `CalledProcessError`(rc 128), git 바이너리가 없으면 `FileNotFoundError`. 타임아웃이 없다 — git 이 잠금
  (`index.lock`)이나 느린 파일시스템에서 멈추면 호출자도 멈춘다.

### `git_head(repo)` — `gitstate.py:40-42`
`rev-parse HEAD` 결과의 공백 제거. 커밋이 하나도 없는 레포는 `CalledProcessError`.

### `git_dirty(repo)` — `gitstate.py:45-59`
1. `git status --porcelain --untracked-files=no -- . ':(exclude)research/runs'` (`gitstate.py:50-58`).
2. 출력이 비어 있지 않으면 `True`.
- 의미: 추적 파일의 스테이징·워킹트리 변경만 본다. 새 미추적 파일은 무시한다(테스트
  `tests/runtime/test_runs.py:59` `test_untracked_files_do_not_make_dirty` 가 의도로 고정).
- `research/runs` 는 실행 기록 자신이라 제외한다 — 기록이 append 되어도 다음 실행이 막히지 않게(`test_runs.py:65`).
- pathspec `.`·`research/runs` 는 `-C repo` 기준 상대경로다. `repo_root` 가 더 큰 git 레포의 하위 디렉터리면 그 하위
  트리만 보고, 제외 경로도 `<하위>/research/runs` 가 된다.
- 복잡도: git status 한 번(파일 수에 비례).

### `runs_root(repo_root)` — `gitstate.py:62-64`
`os.environ.get("KQC_RUNS_ROOT") or str(repo_root)` 에 `research/runs` 를 붙인다. 빈 문자열 변수는 없음으로 친다(`or`).

### `label_dir(repo_root, label)` — `gitstate.py:67-68`
`runs_root(repo_root) / validate_label(label)`. 디렉터리를 만들지는 않는다.

### `resolve_trials_dir(repo_root, trials_dir)` — `gitstate.py:71-83`
1. `trials_dir is None` → `runs_root(repo_root)` (`KQC_RUNS_ROOT` 존중, `gitstate.py:78-79`).
2. 아니면 `Path(trials_dir)`; 상대경로면 **`repo_root`** 기준으로 붙인다(`gitstate.py:80-83`) — 이 가지는
   `KQC_RUNS_ROOT` 를 보지 않는다.
- docstring(`gitstate.py:72-77`)대로 `start_run`·`run_sweep`·`optuna_search` 가 같은 계산을 공유하려는 단일 지점이다.

## 4. 데이터 흐름 명세

```
               KQC_RUNS_ROOT (env, kqc run 이 원격 스크립트에서 export: cli.py:107)
                     │
repo_root ──┬──> runs_root() ──> <root>/research/runs ──> label_dir(label) ──> OOS.json / PREREG.lock / FINAL.lock / RUNS.jsonl
            │                         ▲
            │     trials_dir=None ────┘ (TRIALS.jsonl = <runs_root>/<label>/TRIALS.jsonl)
            └──> trials_dir 상대경로 ──> <repo_root>/<trials_dir>  (KQC_RUNS_ROOT 무시)
repo_root ──> git -C repo rev-parse HEAD / status --porcelain ──> sha, dirty ──> runs.start_row, sweep 캐시 키, provenance
```

## 5. 상태·동시성·I/O

- subprocess: `git -C <repo> rev-parse HEAD`, `git -C <repo> status --porcelain --untracked-files=no -- . :(exclude)research/runs`.
  타임아웃 없음, `check=True`.
- 환경변수: `KQC_RUNS_ROOT` (매 호출 조회, 프로세스 전역).
- 파일 쓰기 없음. 스레드 안전(공유 상태 없음).

## 6. 불변 조건과 계약

- label 은 단일 경로 성분이다(`/`·`..` 불가) — 기록 경로가 `runs_root` 밖으로 못 나간다.
- `trials_dir=None` 일 때 TRIALS 원장과 RUNS 원장은 같은 `<runs_root>/<label>/` 폴더에 있다.
- dirty 판정은 "추적 파일 변경"만이다. 결과가 git sha 로 재현된다는 보장은 미추적 파일까지는 덮지 않는다.

## 7. 리뷰 소견

1. **[Medium] 명시적 `trials_dir` 상대경로는 `KQC_RUNS_ROOT` 를 무시해 `kqc run` 에서 원장이 일회용 worktree 로 간다** —
   `gitstate.py:80-83` (대비: `:78-79`).
   트리거: swing-it 처럼 `start_run(..., trials_dir="research/logs")` 를 쓰는 스크립트를 `kqc run swing-it -- ...` 로 돌린다.
   원격 스크립트는 `cd "$WT"`(`cli.py:98`) 후 실행하므로 소비자의 `repo_root` 는 `~/.kqc/wt/<repo>-<sha12>` 이고,
   RUNS.jsonl 은 `KQC_RUNS_ROOT=$REPO` 덕에 원래 체크아웃에 가지만 TRIALS.jsonl 은 worktree 안
   `research/logs/<label>/TRIALS.jsonl` 에 붙는다. 다음 `kqc run` 이 다른 sha 면 새 worktree 가 커밋된 원장 사본에서 시작하므로
   앞 실행의 시행이 빠져 `run.n_trials`(DSR 의 N)가 **조용히 줄어든다**. 제안: `KQC_RUNS_ROOT` 가 설정돼 있으면 상대
   `trials_dir` 를 그 루트 기준으로 푸는 새 가지를 추가하거나(변수가 없을 때 동작은 그대로), 최소한 둘이 갈라질 때 경고한다.
2. **[Medium] 추적 중인 `trials_dir` 원장은 `git_dirty` 제외 목록에 없다** — `gitstate.py:57` (`:(exclude)research/runs` 만).
   트리거: `trials_dir` 가 `research/logs` 이고 `research/logs/<label>/TRIALS.jsonl` 이 git 추적 파일이면, `start_run` 이
   `record_trial` 로 그 파일에 줄을 붙인 순간(`runs.py:131`) 트리가 dirty 가 되어 같은 세션의 다음 `start_run`·`run_sweep` 이
   `RunRefused`(`runs.py:121-125`)로 막히고, `run_sweep` 은 캐시를 끈다(`sweep.py:228`). 제안: `git_dirty` 에 추가 제외
   pathspec 인자(`extra_exclude: Sequence[str] = ()`)를 두고 `start_run` 이 해석된 `trials_dir` 를 넘긴다 — 기본값이 빈 튜플이면
   기존 호출은 그대로다.
3. **[Medium] 미추적 파일 무시 — sha 로 재현 안 되는 결과가 "clean" 으로 기록된다** — `gitstate.py:54`.
   트리거: 새 전략 모듈 `strategy_v2.py` 를 만들고 커밋하지 않은 채 objective 가 import 한다. `git_dirty` 는 `False` 라
   `start_run` 은 `dirty=False` 로 기록하고(`runs.py:142`), `run_sweep` 은 그 sha 키로 결과를 캐시한다(`sweep.py:228`,
   `:72-78`). 나중에 파일이 다른 내용으로 커밋되면 같은 sha 의 기록은 재현 불가다. 테스트(`test_runs.py:59`)가 현재 동작을
   의도로 고정하므로, 기본값 변경 대신 start 행에 `untracked` 목록(예: `git ls-files --others --exclude-standard -- '*.py'`)을
   남기거나 `strict_untracked=True` 옵션을 추가하는 쪽을 제안한다.
4. **[Low] `KQC_RUNS_ROOT` 는 프로세스 전역이라 다른 레포 기록을 섞을 수 있다** — `gitstate.py:63`.
   트리거: 사용자가 셸에서 `export KQC_RUNS_ROOT=~/git/scalp-it` 를 남긴 채 daytrade-it 스크립트를 돌리면 daytrade-it 의
   RUNS·TRIALS·OOS 파일이 scalp-it 체크아웃에 쓰인다. OOS 잠금도 그쪽에서 읽으므로 같은 label 이면 다른 레포의 잠금이
   적용된다. 제안: start 행에 해석된 `runs_root` 절대경로를 남기고, `runs_root` 가 `repo_root` 와 다른 레포 이름을 가리키면
   경고한다(동작 불변).
5. **[Info] git 호출에 타임아웃이 없다** — `gitstate.py:34-36`. NFS·잠금 상황에서 `start_run` 이 무기한 멈출 수 있다.
   `timeout=` 인자를 두고 `TimeoutExpired` 를 호출자(`runs.py:119`)가 `RunRefused` 로 바꾸게 할 수 있다.

## 8. 테스트 커버리지

- `tests/runtime/test_runs.py` — dirty 거부/허용(`:49`), 미추적 무시(`:59`), `research/runs` 제외(`:65`),
  `trials_dir` 상대경로(`:153` `test_trials_dir_keeps_existing_ledger`).
- `tests/runtime/test_oos.py:87` (`test_runs_root_env_override`), `:95` (`test_bad_label_rejected`).
- `tests/runtime/test_cli.py:31` 이 `validate_label` 을 레포 이름 검증 경로로 간접 확인.
- 미검증: `KQC_RUNS_ROOT` 와 명시적 `trials_dir` 의 조합(소견 1), 추적 중인 `trials_dir` 원장(소견 2), 하위 디렉터리
  `repo_root`, git 미설치.
