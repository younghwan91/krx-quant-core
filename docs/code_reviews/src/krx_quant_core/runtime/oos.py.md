# `src/krx_quant_core/runtime/oos.py` — 심층 리뷰

> 기준 커밋 c25c58d · 133줄 · label 별 OOS(표본 외) 구간 하드 잠금 — 정의·사전등록 해시·최종 평가 1회 게이트

## 1. 역할과 위치

사전등록 규율을 "부탁이 아니라 게이트로" 만든다(docstring `oos.py:1-13`). label 마다 `<runs_root>/<label>/` 아래 세 파일이
git 에 남는다.

| 파일 | 만든 함수 | 의미 |
|---|---|---|
| `OOS.json` | `define_oos` | 잠근 구간(양끝 포함). 재정의 불가 |
| `PREREG.lock` | `lock_prereg` | 사전등록 문서 sha256 + 상대경로 + git sha |
| `FINAL.lock` | `check(final=True)` | 최종 평가를 **시작한** 기록 — 이후 재시도 불가 |

가져다 쓰는 곳:

| 위치 | 사용 |
|---|---|
| `runtime/runs.py:41`, `:128` | `start_run` 이 `data` 가 있을 때 `oos.check(..., final=, run_id=)` |
| `runtime/runs.py:44` | `RunRefused` 재수출 |
| `runtime/cli.py:33`, `:154`, `:159` | `kqc oos define`, `kqc prereg lock` |
| `runtime/cli.py:37`, `:276` | `RunRefused` 를 exit 2 로 |
| `runtime/nightly.py:47`, `:180` | `RunRefused` (호스트 거부) |
| `runtime/__init__.py:3`, `:5` | 모듈·예외 재수출 |
| 테스트 | `tests/runtime/test_oos.py`, `test_runs.py:111`, `test_cli.py:12`, `:70` |

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `RunRefused` | `class(RuntimeError)` | — | — | 호스트·git·OOS 게이트 거부 공통 |
| `OOSLocked` | `class(RunRefused)` | — | — | 비final 실행이 잠긴 구간과 겹침 |
| `define_oos` | `(label, start, end, *, repo_root) -> Path` | 쓴 `OOS.json` 경로 | `ValueError`(날짜 형식·순서·label), `RunRefused`(이미 있음) | |
| `read_oos` | `(label, *, repo_root) -> dict \| None` | 정의 dict 또는 None | `JSONDecodeError`(손상), `ValueError`(label) | |
| `lock_prereg` | `(label, doc, *, repo_root) -> Path` | `PREREG.lock` 경로 | `FileNotFoundError`(문서 없음), `RunRefused`(이미 있음) | |
| `check` | `(label, start, end, *, repo_root, final=False, run_id=None) -> None` | None | `OOSLocked`, `RunRefused`, `ValueError`, `KeyError`(손상 lock) | final 통과 시 `FINAL.lock` 작성 |

## 3. 함수·클래스별 상세

### `RunRefused` / `OOSLocked` — `oos.py:30-35`
`OOSLocked` 가 `RunRefused` 의 하위라서 `except RunRefused` 하나로 둘 다 잡힌다(cli `:276`).

### `_write_new(path, payload, what)` — `oos.py:38-45`
1. `path.exists()` 면 `RunRefused(f"{what} already exists: ...")` (`oos.py:39-40`).
2. 부모 디렉터리 생성(`:41`).
3. `json.dumps(payload, sort_keys=True, ensure_ascii=False, indent=2) + "\n"` 를 `write_text` (`:42-44`).
- 엣지: 존재 확인과 쓰기 사이에 잠금이 없다(소견 1). `write_text` 는 원자적이지 않다(소견 2).
- 복잡도 O(payload). 부수효과: 디렉터리·파일 생성.

### `_sha256(path)` — `oos.py:48-49`
파일 전체를 메모리로 읽어 sha256 hex. 큰 문서도 한 번에 읽는다(사전등록 문서는 작으므로 문제 없음).

### `_head_or_none(repo_root)` — `oos.py:52-56`
`git_head` 가 어떤 예외든 내면 `None`. lock 파일의 `git_sha` 는 참고용이라 git 실패가 잠금을 막지 않게 한다.

### `define_oos(label, start, end, *, repo_root)` — `oos.py:59-67`
1. `date.fromisoformat` 로 두 날짜를 파싱해 `start > end` 면 `ValueError` (`:61-62`). 형식 오류도 `ValueError`.
2. `label_dir(repo_root, label) / "OOS.json"` 에 `{"label","start","end","defined_at"}` 를 `_write_new` (`:63-67`).
- 저장되는 `start`/`end` 는 **입력 문자열 그대로**다(정규화 안 함). Python 3.11+ `fromisoformat` 이 받는 다른 표기
  (`20260908`)도 그대로 저장되며 `check` 가 다시 파싱하므로 비교는 정상이다.
- 엣지: 이미 정의됨 → `RunRefused`. `KQC_RUNS_ROOT` 가 설정돼 있으면 그 루트에 쓴다(`gitstate.py:63`).

### `read_oos(label, *, repo_root)` — `oos.py:70-72`
파일이 있으면 JSON 파싱, 없으면 `None`. 손상 파일은 `JSONDecodeError` 가 그대로 나간다.

### `lock_prereg(label, doc, *, repo_root)` — `oos.py:75-93`
1. `doc` 이 절대경로가 아니면 `repo_root / doc` (`:77-79`).
2. `full.resolve().relative_to(root.resolve())` 로 상대경로 문자열을 만든다. 레포 밖이면 `ValueError` 를 잡아 `str(full)`
   (절대 또는 입력 그대로)을 저장한다(`:80-83`).
3. `{"doc": rel, "sha256": _sha256(full), "locked_at", "git_sha": _head_or_none}` 를 `PREREG.lock` 에 `_write_new` (`:84-93`).
- 엣지: 문서가 없으면 `_sha256` 의 `FileNotFoundError` — `RunRefused`/`ValueError` 가 아니라서 `kqc prereg lock` 은
  트레이스백으로 끝난다(cli 소견 참조). 문서가 git 미추적이어도 잠긴다(해시만 본다). OOS 정의 없이도 잠글 수 있다.

### `check(label, start, end, *, repo_root, final=False, run_id=None)` — `oos.py:96-133`
1. `read_oos` — 정의 없으면 바로 통과(`:106-108`).
2. 요청 구간 `[s,e]`, 잠금 구간 `[os_,oe]` 파싱(`:109-110`).
3. 겹침 판정 `s <= oe and e >= os_` (양끝 포함) — 안 겹치면 통과(`:111-112`).
4. 겹치고 `final=False` → `OOSLocked` (`:113-117`).
5. 겹치고 `final=True`:
   1. `PREREG.lock` 없으면 `RunRefused` (`:119-121`).
   2. lock 의 `doc` 을 `repo_root` 기준으로 풀어(`:123-124`) 파일이 없거나 해시가 다르면 `RunRefused` (`:125-128`).
   3. `FINAL.lock` 을 `{"run_id","ts","git_sha"}` 로 `_write_new` — 이미 있으면 `RunRefused("FINAL lock (OOS already evaluated once)...")` (`:129-133`).
- 엣지 케이스:
  - **재-open 시도**: 두 번째 `final=True` 는 5.3 에서 거부된다(`tests/runtime/test_oos.py:65` `test_final_once`).
  - **final=True + 비겹침**: 통과하고 `FINAL.lock` 을 안 쓴다(`test_oos.py:81`).
  - **final=True + OOS 미정의**: 1단계에서 통과 — 잠금도 사전등록 확인도 없다(소견 3).
  - `start > end` 인 요청 구간은 검증하지 않는다. 겹침식에서 `s<=oe and e>=os_` 가 거짓이 되기 쉬워 대부분 통과한다
    (예: 요청 `2026-09-20~2026-09-01`, 잠금 `09-08~09-15` → `s<=oe` 거짓 → 통과). 실제로 데이터를 그 범위로 읽을 일은 드물지만 게이트가
    입력 오류를 잡지 않는다.
  - `repo_root` 가 `kqc run` worktree 이고 `KQC_RUNS_ROOT` 가 원래 체크아웃이면: lock 파일은 원래 체크아웃에서 읽고, 문서
    해시는 **worktree**(푸시된 sha 의 커밋본) 문서로 잰다.
- 복잡도: 파일 3개 이하 읽기 + 문서 해시. 부수효과: final 통과 시 `FINAL.lock` 생성.

## 4. 데이터 흐름 명세

```
kqc oos define L --start S --end E ──> define_oos ──> <runs_root>/L/OOS.json   (git 커밋은 사람 몫)
kqc prereg lock L doc.md          ──> lock_prereg ──> <runs_root>/L/PREREG.lock {doc(rel), sha256, git_sha}

start_run(L, data=DataSpec(s,e), final=F)
   └─ check(L, s, e, final=F, run_id)
        OOS.json 없음 ─────────────────────────────────> 통과
        겹침 없음 ─────────────────────────────────────> 통과
        겹침 & !final ─────────────────────────────────> OOSLocked
        겹침 & final ─ PREREG 없음 ─────────────────────> RunRefused
                      └ 문서 해시 불일치/없음 ──────────> RunRefused
                      └ FINAL.lock 이미 있음 ───────────> RunRefused
                      └ 그 외 ── FINAL.lock 작성 ──────> 통과 (이후 runs.start_run 이 TRIALS·RUNS 기록)
```

## 5. 상태·동시성·I/O

- 파일 쓰기: `OOS.json`, `PREREG.lock`, `FINAL.lock` — 모두 `exists()` 확인 후 `write_text`(비원자적, 배타 생성 아님).
- 파일 읽기: 위 셋 + 사전등록 문서.
- subprocess: `_head_or_none` → `git rev-parse HEAD` (실패 무시).
- 환경변수: 간접적으로 `KQC_RUNS_ROOT` (`label_dir`).
- 시각: `now_kst()` (`market/session.py:41`) ISO 문자열.
- 동시성: 프로세스 간 잠금이 없다(소견 1).

## 6. 불변 조건과 계약

- 한 label 의 OOS 구간은 한 번 정하면 바뀌지 않는다(파일이 있으면 거부). 옮기려면 새 label.
- 최종 평가는 label 당 한 번: `FINAL.lock` 이 있으면 어떤 final 실행도 거부. 되돌리기는 사람이 git 에서 파일을 지우는 것뿐이고
  그 커밋이 흔적이다(docstring `oos.py:7-8`).
- 사전등록 문서는 잠근 뒤 바이트 단위로 같아야 한다(sha256).
- 구간 경계일은 겹침이다(`test_oos.py:40`).

## 7. 리뷰 소견

1. **[Medium] `FINAL.lock` 생성이 확인-후-쓰기(TOCTOU)라 동시 최종 평가 둘이 모두 통과할 수 있다** — `oos.py:39-44`, `:129-133`.
   트리거: 같은 label 로 `start_run(..., final=True)` 를 두 프로세스가 거의 동시에 시작(예: 실수로 두 터미널, 또는 nightly job 과
   수동 실행이 겹침). 둘 다 `path.exists()` 가 거짓인 시점을 보고 둘 다 `write_text` — 두 번째가 첫 번째를 덮어 `run_id` 하나만
   남고 OOS 가 두 번 평가된다. "label 당 한 번" 계약의 유일한 강제 지점이다. 제안: `path.open("x")`(O_CREAT|O_EXCL)로 배타
   생성하고 `FileExistsError` 를 `RunRefused` 로 바꾼다. 단일 프로세스 동작·메시지는 동일하게 유지된다.
2. **[Low] lock 파일 쓰기가 비원자적** — `oos.py:42-44`.
   트리거: `write_text` 도중 프로세스가 죽거나 디스크가 차면 빈/잘린 `OOS.json` 이 남는다. 이후 모든 `check` 가
   `read_oos` 의 `json.loads` 에서 `JSONDecodeError`(=`ValueError`)를 내고, `start_run` 은 `RunRefused` 가 아닌 `ValueError` 로
   죽는다. 제안: 1번의 배타 생성 핸들에 쓰고 `fsync` 하거나, 임시 파일 + `os.link`(존재 시 실패)로 원자적 배타 생성.
3. **[Medium] `final=True` 인데 OOS 정의가 없으면 조용히 통과한다** — `oos.py:106-108`.
   트리거: label 오타(`scalp84-flow` 로 정의, `scalp84_flow` 로 최종 평가) 또는 `KQC_RUNS_ROOT` 가 다른 루트를 가리킴. 최종 평가가
   PREREG 확인·FINAL 잠금 없이 돌고, 몇 번이든 반복된다. RUNS.jsonl 에는 `final: true` 로 남아(`runs.py:147`) 사후에는 정상
   최종 평가처럼 보인다. 비겹침 final 통과(`test_oos.py:81`)는 의도로 고정돼 있으나 "정의 없음" 은 별개 가지다. 제안: 기본 동작을
   바꾸지 않으려면 `check(..., require_defined: bool = False)` 를 추가하고 `start_run(final=True)` 가 이를 켜는 쪽을 검토한다(소비
   레포에서 `final=True` 를 OOS 없이 쓰는 곳이 있는지 먼저 확인 필요).
4. **[Low] 레포 밖 사전등록 문서는 절대경로로 잠긴다** — `oos.py:80-83`.
   트리거: `kqc prereg lock L ~/notes/prereg.md --repo-root .` → `doc` 에 `/home/.../notes/prereg.md` 가 저장된다. 문서가 git 에
   없으므로 사후 감사가 불가능하고, 다른 호스트·사용자 경로에서는 `check` 가 "changed or missing" 으로 거부한다. 제안: 레포 밖
   문서는 `RunRefused` 로 거부하거나 최소한 경고한다(이미 잠긴 label 의 읽기 동작은 그대로).
5. **[Info] 요청 구간 `start > end` 를 검증하지 않는다** — `oos.py:109-112`. `define_oos` 는 순서를 검증(`:61-62`)하지만 `check`
   는 안 한다. `DataSpec` 생성 시 검증이 없으므로(`runs.py:49-56`) 뒤집힌 구간이 게이트를 통과할 수 있다. 제안: `s > e` 면
   `ValueError`.
6. **[Info] 문서 없음 시 `FileNotFoundError`** — `oos.py:48-49` via `:88`. `kqc prereg lock` 의 exit code 가 2 가 아닌 1(트레이스백)이
   된다. `RunRefused` 로 감싸면 CLI 일관성이 맞는다.

## 8. 테스트 커버리지

- `tests/runtime/test_oos.py` — 정의 없음 통과(`:26`), 정의·재정의 거부(`:30`), 비겹침·경계 겹침(`:40`), PREREG 필요(`:49`),
  문서 수정 거부(`:56`), 1회(`:65`), 비겹침 final 은 잠금 소비 안 함(`:81`), `KQC_RUNS_ROOT` (`:87`), 나쁜 label(`:95`).
- `tests/runtime/test_runs.py:111` — `start_run(final=True)` 경로와 `FINAL.lock` 의 `run_id`.
- `tests/runtime/test_cli.py:70` — `kqc oos define`·`kqc prereg lock` 서브커맨드.
- 미검증: 동시 final(소견 1), 손상 lock 파일, 레포 밖 문서, `final=True` + 정의 없음, 뒤집힌 요청 구간.
