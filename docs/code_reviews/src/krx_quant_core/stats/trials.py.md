# `src/krx_quant_core/stats/trials.py` — 심층 리뷰

> 기준 커밋 c25c58d · 122줄 · 다중검정 원장: 한 알파에 **실제로 시도한 서로 다른 config 수 N** 을 append-only JSONL(`<logs_dir>/<label>/TRIALS.jsonl`)에 지문으로 중복 제거하며 기록·집계한다.

## 1. 역할과 위치

- 검증 통계층에서 유일하게 파일 I/O 를 하는 모듈. Deflated Sharpe·t-haircut 의 입력 N 을 사람이 손으로 적으면 "규율이 아니라 부탁" 이 되므로, 게이트를 지날 때마다 config 를 원장에 적고 N 은 원장에서 읽는다(`trials.py:9-11`).
- swing-it `diagnostics/trials.py` 에서 옮기면서 **`logs_dir` 을 필수 인자로** 바꿨다 — 원본의 `_repo_root()` 추정은 설치된 패키지에서 site-packages 를 가리키게 된다(`:3-7`). 나머지(지문·중복 제거·손상 줄 무시·JSONL 형식)는 그대로.
- 설계(`:13-17`): config 지문으로 중복 제거(재실행은 새 시행이 아니다), append-only JSONL(git 이력이 증인).
- 의존: 표준 라이브러리(`hashlib`, `json`, `pathlib`).
- 사용처(src):
  - `research/sweep.py:49` → `:74`(캐시 키에 `config_fingerprint`), `:233`(`configs_fp`), `:245`(`record_trials` 일괄), `:263`(`count_trials` → DSR 의 N).
  - `research/optuna.py:26` → `:69`(목적함수마다 `record_trial`), `:99`(`count_trials`).
  - `research/evolve/protocol.py:37` → `:80,91`(등록·결과를 `record_trial`, note 포함), `:95`(`read_trials`).
  - `runtime/runs.py:39` → `:131-132`(`record_trial` 후 `count_trials`), `:144`(`config_fingerprint`).
  - `stats/__init__.py:65`(`record_trials`·`LEDGER_NAME` 은 재수출 안 됨).

## 2. 공개 API 표

`__all__` (`:28-36`) 7개.

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `LEDGER_NAME` | `"TRIALS.jsonl"` (`:38`) | | | |
| `ledger_path` | `(label: str, *, logs_dir: Path | str) -> Path` (`:41`) | 경로 | | 파일 존재 무관 |
| `config_fingerprint` | `(config: dict) -> str` (`:46`) | sha1 앞 16 hex | 직렬화 불가 객체는 `str()` | 키 순서 무관 |
| `record_trial` | `(label, config, *, logs_dir, note=None) -> str` (`:52`) | 지문 | `TypeError`(비JSON 값), `OSError` | |
| `record_trials` | `(label, configs: Sequence[dict], *, logs_dir, note=None) -> list[str]` (`:58`) | 지문 목록(입력 순) | 같음 | 일괄 |
| `count_trials` | `(label, *, logs_dir) -> int` (`:104`) | 서로 다른 지문 수 | `TypeError`(소견 1) | 원장 없으면 0 |
| `read_trials` | `(label, *, logs_dir) -> list[dict]` (`:109`) | 원장 행 전체 | | 손상 줄 건너뜀 |
| `_fingerprints` | private `(path) -> set[str]` (`:89`) | | `TypeError`(소견 1) | |

## 3. 함수·클래스별 상세

### 3.1 `ledger_path(label, *, logs_dir)` (`:41-43`)
- `Path(logs_dir) / label / "TRIALS.jsonl"`. `label` 을 검증하지 않는다 — `"../x"` 나 절대경로 문자열이면 `logs_dir` 밖을 가리킨다(호출부가 정하는 값이라 보안 경계는 아님).

### 3.2 `config_fingerprint(config)` (`:46-49`)
- `json.dumps(config, sort_keys=True, default=str, ensure_ascii=False)` → UTF-8 → sha1 → 앞 16자(64비트).
- 성질: 키 순서 무관(`sort_keys`), 중첩 dict 도 정렬. 리스트 순서는 의미 있음.
- 엣지: JSON 이 못 받는 값은 `default=str` 로 문자열화된다 — `np.int64(5)` → `"5"`(정수 5 와 다른 지문), `set` → `str(set)`(원소가 문자열이면 순서가 프로세스 해시 시드에 따라 달라질 수 있음), `Path`·`date` → `str`. `np.float64` 는 `float` 하위형이라 숫자로 직렬화(일반 float 과 같은 지문). NaN → `NaN` 토큰.
- 복잡도 O(config 크기).

### 3.3 `record_trial(label, config, *, logs_dir, note=None)` (`:52-55`)
- `record_trials(label, [config], …)[0]`. 한 건짜리 래퍼 — 바이트 단위로 같은 원장을 만든다(`tests/test_vectorize_parity.py:195`).

### 3.4 `record_trials(label, configs, *, logs_dir, note=None)` (`:58-86`)
- 단계:
  1. 빈 목록이면 `[]` (`:66-67`).
  2. 경로, 기존 지문 집합 `seen = _fingerprints(path)` (`:68-69`) — 호출마다 파일 전체를 읽는다(캐시 없음: 쓰기 실패 후 재시도가 다시 적혀야 하기 때문, `tests/test_vectorize_parity.py:209`).
  3. config 마다 지문(`:73-74`); 이미 있으면 건너뛰되 지문은 반환 목록에 넣는다(`:75-76`); 새 지문이면 `seen` 에 추가(배치 안 중복도 한 번만) 후 `{"fingerprint", "config", ["note"]}` 행을 `json.dumps(row, sort_keys=True, ensure_ascii=False)` 로(`:77-81`) — **여기에는 `default=str` 이 없다**.
  4. 새 줄이 있으면 디렉터리를 만들고(`parents=True`) `"a"` 모드로 한 번에 `writelines` (`:82-85`).
- 엣지:
  - config 에 `np.int64`·`set`·`date` 같은 비JSON 값이 있으면 3.2 의 지문은 계산되지만 행 직렬화(`:81`)에서 `TypeError` — 배치 전체가 쓰이지 않는다(줄을 모은 뒤 마지막에 쓰므로 부분 기록은 없다). `research/evolve/protocol.py:78` 이 `seeds` 를 `int()` 로 감싸는 것은 이 함정을 피하기 위해서로 보인다.
  - `note=""` 는 거짓이라 기록되지 않는다(`:79`).
  - 동시 실행(두 프로세스가 같은 새 config 를 동시에 기록)이면 둘 다 `seen` 에 없다고 보고 같은 행을 두 번 append 할 수 있다 — `count_trials` 는 지문 집합이라 N 은 그대로, `read_trials` 에는 중복 행이 보인다. 잠금은 없다.
- 복잡도 O(원장 크기 + 배치 크기).
- 부수효과: 디렉터리 생성, 파일 append.

### 3.5 `_fingerprints(path)` (`:89-101`)
- 파일이 없으면 빈 집합; 줄마다 strip, 빈 줄 건너뜀, `json.loads(line)["fingerprint"]` 를 모으고 `JSONDecodeError`·`KeyError` 는 건너뛴다(손상 줄은 세지 않는다 — 원장을 못 읽는 게 더 나쁘다, `:100`).
- 엣지: **JSON 으로는 유효하지만 객체가 아닌 줄**(예 `123`, `"x"`, `[1]`)은 `["fingerprint"]` 에서 `TypeError` — 잡지 않아 `count_trials`·`record_trials` 가 실패한다(소견 1). 인코딩 오류(UTF-8 아님)는 `read_text` 에서 `UnicodeDecodeError`.

### 3.6 `count_trials(label, *, logs_dir)` (`:104-106`)
- `len(_fingerprints(...))`. 원장이 없으면 0. `logs_dir` 은 키워드 필수(`tests/stats/test_stats_trials.py:83`).

### 3.7 `read_trials(label, *, logs_dir)` (`:109-122`)
- 원장 행을 순서대로 dict 로(JSON 오류 줄 건너뜀). `_fingerprints` 와 달리 비객체 줄도 그대로 목록에 들어간다(반환형 `list[dict]` 주석과 다를 수 있음).

## 4. 데이터 흐름 명세

```
config dict ─→ config_fingerprint ─(json sort_keys, default=str → sha1[:16])─→ fp
            ─→ record_trials ─(fp 가 원장에 없으면)─ json.dumps(row) ─→ append <logs_dir>/<label>/TRIALS.jsonl
                                                                        {"config":…, "fingerprint":…, "note"?}
TRIALS.jsonl ─→ _fingerprints ─→ set[fp] ─→ count_trials = N ─→ stats.sharpe.deflated_sharpe(_from_sample)(n_trials=N)
                                                              (research.sweep, research.optuna, runtime.runs)
TRIALS.jsonl ─→ read_trials ─→ list[dict] ─→ research.evolve.protocol (등록·결과 조회), 문서
```

## 5. 상태·동시성·I/O

- 파일: `<logs_dir>/<label>/TRIALS.jsonl` 읽기·append, 디렉터리 생성. 메모리 캐시 없음(의도).
- 동시성: 파일 잠금 없음 — 동시 기록 시 중복 행 가능(N 에는 영향 없음). `writelines` 한 번의 append 가 다른 프로세스의 쓰기와 바이트 단위로 섞이지 않는다는 보장은 OS·파일시스템에 달렸다(작은 줄은 실무상 안전).
- 환경변수·네트워크 없음.

## 6. 불변 조건과 계약

- **N 은 "다르게 시도한 횟수"** — 같은 config 재실행은 N 을 늘리지 않는다(`tests/stats/test_stats_trials.py:37`), 키 순서는 지문에 영향 없음(`:48`).
- append-only JSONL, 기록 순서 보존(`:63`), 손상 줄은 세지 않되 원장 읽기는 계속(`:74`).
- `logs_dir` 은 필수(설치 패키지 안에서 경로 추정 금지).
- 원장 바이트 형식(`sort_keys=True, ensure_ascii=False`, 줄 끝 `\n`)은 swing-it 과 같아야 한다 — 기존 원장과 지문·행이 이어진다. `record_trial` 과 `record_trials` 일괄 경로는 바이트 동일(`tests/test_vectorize_parity.py:195`).

## 7. 리뷰 소견

1. **[Low] JSON 으로 유효한 비객체 줄이 원장 집계를 깨뜨린다** — `trials.py:98-99`. 트리거: 사람이 원장 끝에 `123` 이나 `"memo"` 같은 줄을 붙이거나, 다른 도구가 배열 한 줄을 쓰면 `json.loads` 는 성공하고 `["fingerprint"]` 가 `TypeError` 를 낸다 — `except (JSONDecodeError, KeyError)` 에 없어 `count_trials`·`record_trial` 이 모두 실패한다. docstring 의 "손상된 줄은 세지 않는다" 약속과 다르다(`tests/stats/test_stats_trials.py:74` 는 JSON 이 아닌 줄만 검사). 제안: `except (json.JSONDecodeError, KeyError, TypeError)`. 정상 원장의 결과는 불변.
2. **[Low] `config_fingerprint` 와 원장 행 직렬화의 수용 범위가 다르다** — `trials.py:48` (`default=str`) vs `:81`(default 없음). 트리거: `config={"window": np.int64(20)}` → `config_fingerprint` 는 `"20"` 문자열로 지문을 내지만 `record_trial` 은 `TypeError: Object of type int64 is not JSON serializable`. `research/sweep.py:74` 처럼 지문만 쓰는 경로(캐시 키)는 비JSON 값을 받아들이므로, 같은 config 가 캐시 키는 만들고 원장 기록은 실패한다. 또한 `default=str` 경로에서 `set` 은 문자열 원소 순서가 프로세스 해시 시드에 따라 달라 지문이 실행마다 바뀔 수 있다(캐시 적중 실패). 제안: 지문의 `default` 를 정규화 함수로 바꿔(넘파이 스칼라 → `.item()`, `set`/`frozenset` → 정렬 리스트, 그 밖은 `TypeError`) 두 경로를 맞춘다. 단, `default=str` 로 이미 기록된 지문이 있는 원장과의 호환(같은 config 가 다른 지문으로 재계산되면 N 이 늘어남)을 먼저 확인해야 한다 — 기존 원장의 config 는 행 직렬화를 통과한 순수 JSON 이라 영향이 없을 가능성이 높다.
3. **[Info] 동시 기록 시 중복 행** — `trials.py:69-85`. 읽기(`seen`)와 append 사이에 잠금이 없다. N 은 지문 집합이라 정확하지만 `read_trials`·`research.evolve.protocol.registrations()` 는 중복 행을 본다. 병렬 스윕(`n_jobs>1`)이 같은 label 에 동시에 쓰는 구조라면 `fcntl.flock` 같은 advisory lock 을 검토한다.
4. **[Info] `read_trials` 반환형 주석과 실제** — `trials.py:109,119`. 비객체 JSON 줄도 그대로 담겨 `list[dict]` 가 아닐 수 있다. 소견 1 과 같은 필터(`isinstance(row, dict)`)를 넣으면 일관된다.
5. **[Info] `note=""` 는 기록되지 않는다** — `trials.py:79`. `if note is not None` 이 의도에 더 가깝지만, 바꾸면 빈 note 를 넘기던 호출부의 원장 바이트가 달라진다(swing-it 원본 동작이면 그대로 둔다).

## 8. 테스트 커버리지

- `tests/stats/test_stats_trials.py` — 원장 없음 0(`:26`), 서로 다른 config 각 1(`:31`), 재실행 불변(`:37`), 키 순서 무관(`:48`), label 별 독립(`:54`), append-only JSONL·순서·note(`:63`), 손상 줄 무시(`:74`), `logs_dir` 필수(`:83`).
- `tests/test_vectorize_parity.py:195`(일괄 = 한 건씩 바이트 동일), `:209`(쓰기 실패 후 재시도).
- 간접: `tests/research/test_sweep.py`, `tests/runtime/test_runs.py:154`, `tests/research/test_evolve_protocol.py`.
- 미검증: 비객체 JSON 줄, 비JSON config 값(넘파이·set), 동시 기록.
