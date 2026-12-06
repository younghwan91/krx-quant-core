# `src/krx_quant_core/runtime/cli.py` — 심층 리뷰

> 기준 커밋 c25c58d · 282줄 · `kqc` 콘솔 스크립트 — 푸시된 sha 를 simnode 일회용 worktree 에서 실행, 실행 기록·OOS·야간 job·핀 조회

## 1. 역할과 위치

`pyproject.toml:53` `kqc = "krx_quant_core.runtime.cli:main"`. `kqc run` 은 커밋·푸시된 sha 만 돌린다 — simnode 에
`~/.kqc/wt/<repo>-<sha12>` worktree 를 만들고 `uv sync --frozen` 후 명령을 실행하며, 기록은 `KQC_RUNS_ROOT=~/git/<repo>` 로
원래 체크아웃의 `research/runs` 에 남긴다(docstring `cli.py:14-17`).

의존: `oos`(`:33`), `runindex`(`:33`), `gitstate.validate_label`(`:34`), `host.BACKTEST_HOST`(`:35`), `nightly.read_status,
run_nightly`(`:36`), `pins.format_table, read_pins`(`:38`), `runs.read_runs`(`:39`), `market.session.now_kst`(`:31`).
가져다 쓰는 곳: `src/` 안에서는 없음(최상위 진입점). 테스트 `tests/runtime/test_cli.py:10`, `tests/runtime/test_nightly.py:159`,
`:177`, `tests/runtime/test_pins.py:7`.

## 2. 공개 API 표 / 서브커맨드 표

공개 이름(`__all__`, `cli.py:41`): `SSH_TARGET="simnode-local"`(`:44`), `local_ref_check`(`:61`), `remote_script`(`:80`), `main`(`:264`).

| 명령 | 인자 | 핸들러 | exit code |
|---|---|---|---|
| `kqc run <repo> [--ref REF] -- <cmd...>` | `repo`(이름), `--ref`(기본 `HEAD`), `--` 뒤 원격 명령 | `_cmd_run` (`:118`) | 원격 명령의 rc(파이프 앞단), ssh 실패 255, worktree 불일치 2, `set -e` 단계 실패 시 그 rc, 거부·검증 실패 2 |
| `kqc runs ls <label> [--repo-root .]` | label, 레포 루트 | `_cmd_runs_ls` (`:138`) | 0 (label 오류 2) |
| `kqc runs sync <repo_root>` | 레포 루트 | `_cmd_runs_sync` (`:148`) | 0, DB 없음·SQL 오류는 트레이스백 1 |
| `kqc oos define <label> --start S --end E [--repo-root .]` | | `_cmd_oos_define` (`:153`) | 0, 재정의·날짜 오류 2 |
| `kqc prereg lock <label> <doc> [--repo-root .]` | | `_cmd_prereg_lock` (`:158`) | 0, 재잠금 2, 문서 없음 트레이스백 1 |
| `kqc nightly <repo_root> [--only J] [--dry-run]` | | `_cmd_nightly` (`:163`) | 0 모두 성공/skip, 1 실패 1개 이상, 2 거부(비 simnode)·repo 없음·`--only` 없음 |
| `kqc nightly status [--days 7] [--out DIR]` | 위치 인자 `status` | `_cmd_nightly_status` (`:185`) | 0, 1 최근 실행 실패 레포×job 존재 |
| `kqc pins [repos...] [--root ~/git]` | | `_cmd_pins` (`:206`) | 0, 1 뒤처진 레포 존재 |
| (argparse 오류) | | — | 2 (`SystemExit`) |

## 3. 함수·클래스별 상세

### `_ENV_KEYS`, `Runner` — `cli.py:46`, `:48`
원격에 넘기는 키는 `KR_QUANT_DB`, `DART_API_KEY` 만(주문 키 제외). `Runner` 는 테스트 주입용 subprocess 호출 타입.

### `_default_runner(args, **kw)` — `cli.py:51-52`
`subprocess.run(list(args), capture_output=True, text=True, check=False, **kw)`.

### `_validate_repo(repo)` — `cli.py:55-58`
빈 값·`/` 포함·`.` 시작·`validate_label` 불통과 → `ValueError`. 주의: `validate_label` 은 실패 시 자체 `ValueError`
(`invalid run label`)를 먼저 던지므로 `not validate_label(repo)` 분기는 사실상 도달하지 않는다 — 메시지가 "invalid run label" 로
나간다.

### `local_ref_check(repo_dir, ref, runner=_default_runner)` — `cli.py:61-77`
1. `git status --porcelain --untracked-files=no` — rc≠0 이면 `RunRefused("not a git repository")` (`:64-66`).
2. 출력이 있고 `ref == "HEAD"` 면 `RunRefused("uncommitted changes")` (`:67-68`). 다른 ref 는 dirty 여도 통과(커밋을 가리키므로).
3. `git rev-parse --verify <ref>^{commit}` — 실패면 `RunRefused("unknown ref")` (`:69-72`).
4. `git fetch -q origin` — **rc 를 보지 않는다**(`:73`).
5. `git branch -r --contains <sha>` — 실패 또는 빈 출력이면 `RunRefused("not on origin")` (`:74-76`).
6. sha 반환.
- 엣지: fetch 실패(오프라인) 시 오래된 원격 추적 ref 로 판정한다 — 포스 푸시로 origin 에서 사라진 sha 가 통과할 수 있고,
  그러면 원격 스크립트의 `git worktree add` 가 sha 를 못 찾아 실패한다(`set -e`).

### `remote_script(repo, sha, cmd)` — `cli.py:80-115`
검증: `_validate_repo`, sha 는 길이 ≥ 7 이고 16진수(`:83-84`), cmd 비어 있지 않음(`:85-86`). 명령 인자는 `shlex.quote` (`:89`).
생성되는 bash(`set -euo pipefail`) 단계:
1. `REPO=$HOME/git/<repo>`, `WT=$HOME/.kqc/wt/<repo>-<sha12>`, `LOGDIR=$HOME/.kqc/logs` (`:91-94`).
2. `cd $REPO; git fetch -q origin` (`:95-96`).
3. `WT` 가 없을 때만 `git worktree add -q --detach $WT <sha>` (`:97`) — 있으면 재사용.
4. worktree HEAD 가 `<sha>^{commit}` 과 다르면 exit 2 (`:99-101`).
5. `uv sync -q --frozen --all-extras 2>/dev/null || uv sync -q --frozen` (`:102`).
6. `~/git/quant-airflow/.env` 가 읽히면 `grep -E '^(KR_QUANT_DB|DART_API_KEY)='` 결과를 `eval` (`:103-106`).
7. `export KQC_RUNS_ROOT="$REPO"` (`:107`).
8. 명령을 `2>&1 | tee $LOG` 로 실행, `PIPESTATUS[0]` 을 exit code 로(`:110-114`).
- 엣지: 짧은 sha(7~11자)도 받는다 — 그 경우 `short` 가 그대로 디렉터리 이름이 되어 같은 커밋이 길이별로 다른 worktree 를 만든다.
  worktree 를 지우는 코드는 없다(소견 3).

### `_cmd_run(a)` — `cli.py:118-135`
1. repo 검증, cmd 비면 `ValueError(usage)` (`:119-122`).
2. `~/git/<repo>` 가 있으면 `local_ref_check` 로 sha 확정(`:123-125`). 없으면 `--ref` 가 7자 이상·`HEAD` 아님일 때 그대로 sha 로
   사용(`:126-127`), 아니면 `RunRefused` (`:128-129`).
3. `remote_script` 생성. simnode 면 `bash -s`, 아니면 `ssh -o BatchMode=yes simnode-local bash -s` (`:131-134`).
4. 스크립트를 stdin 으로 보내 rc 반환(`:135`). 출력은 캡처하지 않는다(터미널로 흐름).
- 엣지: 로컬 체크아웃이 없을 때 `--ref main-branch` 같은 비16진 ref 는 `remote_script` 의 sha 검증에서 `ValueError` → exit 2.

### `_cmd_runs_ls(a)` — `cli.py:138-145`
`read_runs` 결과를 한 줄씩: 시작 시각 19자, run_id, status 6칸, sha 10자, trials, result JSON. `started_at` 이 없으면 `'?'`.

### `_cmd_runs_sync(a)` — `cli.py:148-150`
`runindex.sync` 반환 수를 찍는다. `RuntimeError`(DB 없음)는 `main` 이 안 잡는다.

### `_cmd_oos_define(a)` / `_cmd_prereg_lock(a)` — `cli.py:153-160`
`oos.define_oos` / `oos.lock_prereg` 의 경로를 찍는다.

### `_cmd_nightly(a)` — `cli.py:163-182`
1. `repo_root == "status"` 면 status 로 분기(`:164-165`) — 위치 인자 문자열 비교라 이름이 `status` 인 실제 디렉터리는 돌릴 수 없다.
2. `today = now_kst().date()` 를 한 번 정해 `run_nightly(..., today=today)` 와 출력 줄 접두에 같이 쓴다(`:169-171`).
3. 결과마다 `"{day}  {name:20}  {status:10}  {secs:8.1f}s"` (`:173-175`). status = skipped 사유 / `timeout` / `ok` / `rc=N`.
4. 실패(비skip 이고 timeout 또는 rc≠0)가 있으면 stderr 에 `"{day}  kqc nightly: {repo} FAILED ..."` (`:176-181`).
5. `min(len(failed), 1)` 반환.
- `--out` 은 이 경로에서 무시된다(`run_nightly` 에 `out_root` 를 안 넘김) — 실행은 항상 `~/.kqc/nightly` 에 쓴다.

### `_cmd_nightly_status(a)` — `cli.py:185-203`
`read_status(a.out, days=a.days, warn=stderr)`. 없으면 "기록 없음" exit 0. 날짜 열(MM-DD)·셀 7자 자름·`streak` 열(`{n}d FAIL`).
`latest_failed` 개수 > 0 이면 1.

### `_cmd_pins(a)` — `cli.py:206-210`
`read_pins(Path(a.root).expanduser(), a.repos or None)` → `format_table` → 뒤처진 수 > 0 이면 1.

### `_parser()` — `cli.py:213-261`
서브파서 구성. `run` 은 `cmd=[]` 기본값(`:220`). `nightly` 는 실행·status 공용 옵션을 한 파서에 둔다(`:246-255`).

### `main(argv=None)` — `cli.py:264-278`
1. `--` 가 있으면 첫 `--` 에서 잘라 뒤를 원격 명령으로(`:268-270`) — argparse 가 `--ref` 같은 원격 인자를 먹지 않게.
2. `parse_args`; `run` 이면 `a.cmd = cmd`.
3. `RunRefused`·`ValueError` 만 잡아 `kqc: <msg>` stderr + exit 2 (`:274-278`). 그 밖의 예외는 트레이스백(exit 1).

## 4. 데이터 흐름 명세

```
[trader/로컬] kqc run R --ref X -- cmd...
   main ── split at "--" ──> _cmd_run
      ~/git/R 존재? ── yes ─> local_ref_check: status → rev-parse → fetch → branch -r --contains ─> sha
                     └ no ──> --ref 를 sha 로
      remote_script(R, sha, cmd) ──stdin──> [ssh simnode-local] bash -s   (simnode 이면 로컬 bash -s)
          cd ~/git/R; git fetch; worktree add ~/.kqc/wt/R-sha12 (없을 때만); HEAD 검증
          uv sync --frozen [--all-extras]; eval KR_QUANT_DB/DART_API_KEY from ~/git/quant-airflow/.env
          KQC_RUNS_ROOT=~/git/R ──> cmd (소비 스크립트) ──> start_run ──> ~/git/R/research/runs/<label>/RUNS.jsonl
          출력 ──tee──> ~/.kqc/logs/R-sha12-YYYYmmdd-HHMMSS.log
kqc runs ls/sync ──> runs.read_runs / runindex.sync
kqc oos define / prereg lock ──> oos.define_oos / oos.lock_prereg ──> <runs_root>/<label>/*.json|lock
kqc nightly <repo> ──> nightly.run_nightly ──> ~/.kqc/nightly/<date>/<repo>.json + 로그; stdout 줄마다 날짜
kqc nightly status ──> nightly.read_status ──> 표 + exit 1(최근 실패)
kqc pins ──> pins.read_pins/format_table ──> 표 + exit 1(뒤처짐)
```

## 5. 상태·동시성·I/O

- subprocess: 로컬 `git status/rev-parse/fetch/branch`(캡처), `ssh`/`bash -s`(stdin 스크립트, 출력 비캡처).
- 원격 파일: `~/.kqc/wt/<repo>-<sha12>`(worktree, 삭제 안 함), 각 worktree 의 `.venv`(`uv sync`), `~/.kqc/logs/*.log`.
- 원격 환경변수: `KR_QUANT_DB`, `DART_API_KEY`(`.env` 에서), `KQC_RUNS_ROOT`(export).
- 같은 sha 로 동시 `kqc run` 두 개: 둘 다 `[ ! -d "$WT" ]` 를 보고 `git worktree add` 를 시도할 수 있어 하나가 실패한다(`set -e`
  → 비0 종료).

## 6. 불변 조건과 계약

- `kqc run` 은 origin 에 있는 커밋만 실행한다(로컬 체크아웃이 있을 때). 로컬 체크아웃이 없으면 그 확인을 건너뛴다(`:126-127`) —
  원격 `git worktree add` 가 sha 존재를 사실상 확인한다.
- 원격 명령의 인자는 셸 해석 없이 전달된다(`shlex.quote`, 테스트 `test_cli.py:17` 이 `"a b; rm -rf /"` 로 확인).
- `kqc nightly` 출력 줄은 모두 실행 날짜로 시작한다(`test_cli.py:144`).
- 거부(`RunRefused`)·입력 오류(`ValueError`)는 exit 2, "볼 것이 있음"(실패·뒤처짐)은 exit 1.

## 7. 리뷰 소견

1. **[Medium] `.env` 값을 `eval` 한다 — DSN 에 셸 메타문자가 있으면 값이 깨지거나 명령이 실행된다** — `cli.py:105`.
   트리거: `~/git/quant-airflow/.env` 에 `KR_QUANT_DB=postgresql://u:p@h/db?sslmode=require&connect_timeout=5` 처럼 따옴표 없는
   `&` 가 있으면 bash 는 `KR_QUANT_DB=...sslmode=require &`(백그라운드 서브셸 할당 — 현재 셸에 반영 안 됨)와 `connect_timeout=5` 로
   쪼개 실행한다 → 원격 실행에서 `KR_QUANT_DB` 가 비어 색인이 조용히 꺼지고 DB 를 읽는 백테스트는 연결 실패. 비밀번호에 `$`·`` ` ``·
   `;` 가 있어도 확장·명령 실행이 일어난다. 제안: `eval` 대신 `while IFS='=' read -r k v; do case "$k" in KR_QUANT_DB|DART_API_KEY)
   export "$k=$v";; esac; done < <(grep -E ...)` 처럼 값을 리터럴로 읽는다(따옴표 제거 규칙은 `.env` 형식에 맞춰 별도 처리).
2. **[Low] `local_ref_check` 가 `git fetch` 실패를 무시한다** — `cli.py:73`.
   트리거: 네트워크 단절 상태에서 `kqc run` — 오래된 `refs/remotes/origin/*` 로 "origin 에 있음" 을 판정한다. origin 에서 포스 푸시로
   지운 커밋이 "origin 에 있음" 으로 통과한다. 이후 simnode 의 `git worktree add`(`:97`)는 그 sha 가 simnode 레포에 없으면 실패하고, 있으면 origin 에
   없는 커밋을 그대로 실행한다 — "푸시된 sha 만 돌린다" 는 계약(docstring `:14`)이 깨진다. 제안: fetch rc≠0 이면 `RunRefused("cannot reach origin")`.
3. **[Low] 일회용이라는 worktree 가 지워지지 않는다** — `cli.py:97` (docstring `:14` "일회용").
   트리거: sha 마다 `~/.kqc/wt/<repo>-<sha12>` 와 그 `.venv`(`uv sync`)가 쌓인다. 디스크가 차면 simnode 의 라이브 데몬·크론도 영향을
   받는다(CLAUDE.md "호스트"). 또 `$REPO` 의 `git worktree list` 가 계속 늘어난다. 제안: 실행 끝에 정리하는 `--keep` 기본 False 옵션,
   또는 `kqc wt prune --older-than 7d` 서브커맨드.
4. **[Low] `main` 이 `RunRefused`·`ValueError` 외 예외를 잡지 않는다** — `cli.py:274-278`.
   트리거: `kqc runs sync` 를 DB 없이 → `runindex.sync` 의 `RuntimeError` 트레이스백(`runindex.py:109`); `kqc prereg lock L missing.md` →
   `FileNotFoundError` 트레이스백(`oos.py:49`); 손상된 `pyproject.toml` 이 있는 레포에서 `kqc pins` → `TOMLDecodeError` 트레이스백.
   exit code 가 1 이 되어 "뒤처짐/실패" 신호(1)와 구분되지 않는다. 제안: `RuntimeError`·`OSError`·`tomllib.TOMLDecodeError` 를 잡아
   `kqc: ...` + exit 2.
5. **[Low] `kqc nightly <repo> --out DIR` 의 `--out` 이 무시된다** — `cli.py:171` (파서 `:254` 는 "status:" 로 표시).
   트리거: 테스트·수동 실행에서 출력 위치를 바꾸려고 `--out` 을 주면 실행 결과는 여전히 `~/.kqc/nightly` 에 쓰여 실제 cron 요약을
   덮는다(nightly 소견 1 과 결합). 제안: 실행 경로에도 `out_root=a.out` 을 넘긴다(기본 None 이면 동작 불변).
6. **[Info] `_validate_repo` 의 `not validate_label(repo)` 는 죽은 분기** — `cli.py:56`. `validate_label` 이 실패 시 예외를 던지므로
   반환값 검사는 의미가 없고, 사용자에게는 "invalid run label" 메시지가 나간다(레포 이름 오류인데 label 이라 표기).
7. **[Info] 원격 PATH 보강이 없다** — `cli.py:102`. `nightly` 는 cron 의 빈약한 PATH 때문에 `EXTRA_PATH_DIRS` 를 붙이지만
   (`nightly.py:62`, `:109-120`), `ssh ... bash -s` 비대화형 셸에서 `uv` 해석은 원격 셸 초기화 파일에 맡겨진다. 같은 계열 실패를 막으려면
   스크립트 앞에 `export PATH="$PATH:$HOME/.local/bin:$HOME/.cargo/bin"` 를 넣는다.

## 8. 테스트 커버리지

- `tests/runtime/test_cli.py` — `remote_script` 형태·인용(`:17`), 나쁜 repo(`:31`), 나쁜 sha·빈 cmd(`:36`), `local_ref_check` 정상(`:57`)·
  dirty/미푸시/모르는 ref(`:61`), `oos`/`prereg`/`runs ls` 서브커맨드(`:70`), `--` 분할(`:95`), cmd 없음 usage(`:108`),
  `nightly status` exit·표(`:113`), 실패 줄 stderr(`:131`), 날짜 접두(`:144`).
- `tests/runtime/test_nightly.py:144`, `:175` — `kqc nightly` exit code. `tests/runtime/test_pins.py:50` — `kqc pins` exit code.
- 미검증: `_cmd_run` 의 실제 ssh/bash 경로(테스트는 `_cmd_run` 자체를 패치, `test_cli.py:102`), 원격 스크립트 실행(bash 문법·`.env`
  eval), `runs sync`, fetch 실패, 로컬 체크아웃 없는 `--ref` 경로.
