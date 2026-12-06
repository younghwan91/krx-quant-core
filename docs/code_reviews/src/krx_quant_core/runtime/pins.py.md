# `src/krx_quant_core/runtime/pins.py` — 심층 리뷰

> 기준 커밋 c25c58d · 119줄 · 소비 레포가 `krx-quant-core` 를 몇 버전에 고정했는지(pyproject 명세·uv.lock 잠금) 읽어 한 표로 — 보는 도구, 고치지 않는다

## 1. 역할과 위치

2026-10-04 감사에서 세 소비 레포가 세 버전에 있었던 일 때문에 만든 관측 도구다(docstring `pins.py:1-9`). 핀 범프는 각 레포 PR 몫.
`pyproject.toml` 요구사항 문자열과 `uv.lock` 의 잠긴 버전을 둘 다 읽어, 둘이 다르면 그것도 신호로 표시한다.

가져다 쓰는 곳: `runtime/cli.py:38`, `:206-210` (`kqc pins`), 테스트 `tests/runtime/test_pins.py`. CLAUDE.md 의 릴리스 절차 3단계가
`uv run kqc pins` green 을 완료 조건으로 쓴다.

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `PACKAGE` | `"krx-quant-core"` (`:22`) | — | — | |
| `DEFAULT_REPOS` | `("scalp-it", "daytrade-it", "swing-it")` (`:24`) | — | — | 없는 디렉터리는 조용히 건너뜀 |
| `Pin` | `Pin(repo, requirement, locked)` | frozen dataclass | — | `behind(current) -> bool` |
| `parse_version` | `(v: str) -> tuple[int, ...]` | 숫자 접두 튜플 | — | `rc1` 등 꼬리 버림 |
| `read_pin` | `(repo_dir) -> Pin` | | `TOMLDecodeError`, `OSError` | |
| `read_pins` | `(root, repos=None) -> list[Pin]` | 존재하는 레포만 | 같음 | |
| `format_table` | `(pins, current=__version__) -> tuple[str, int]` | (표, 뒤처진 수) | — | `__all__` 에는 없지만 cli 가 import |

## 3. 함수·클래스별 상세

### `_REQ` — `pins.py:26`
`^\s*krx[-_]quant[-_]core\s*(\[[^\]]*\])?\s*(?P<spec>[^;#]*)` — 이름(`-`/`_` 허용, **대소문자 구분**), 선택 extras, 그 뒤
`;`(마커)·`#` 전까지를 `spec` 으로. 이름 뒤 경계를 확인하지 않아 `krx-quant-core-foo>=1` 도 매치되고 spec 이 `-foo>=1` 이 된다.

### `Pin.behind(current)` — `pins.py:37-40`
`v = locked or _pinned_exact(requirement)`; `v` 가 있고 `parse_version(v) < parse_version(current)` 면 True. 알 수 없으면 False.
- 엣지: 튜플 비교라 `"0.7"` → `(0,7)` < `(0,7,0)` → **뒤처짐**으로 판정. `"0.7.0rc1"` 과 `"0.7.0"` 은 같다고 본다.

### `parse_version(v)` — `pins.py:43-51`
`.` 으로 나눈 조각마다 앞 숫자만 취하고, 숫자로 시작하지 않는 조각에서 멈춘다. `"1!2.0"`(에포크) → `(1,)`. `""` → `()`.

### `_pinned_exact(req)` — `pins.py:54-58`
`^\s*==\s*([0-9][0-9A-Za-z.]*)` — `==` 로 시작하는 단일 명세만. `==0.7.0,<1` 은 `0.7.0` 을 뽑는다(쉼표에서 멈춤). `===`(임의 동등)는
`==` 다음 `=` 가 숫자가 아니라 None.

### `_requirement_from_pyproject(path)` — `pins.py:61-72`
1. `project.dependencies` + 모든 `optional-dependencies` 그룹을 이어 붙인다(`:64-67`).
2. 처음 매치되는 항목의 `spec.strip()`(빈 문자열 가능 — 버전 미지정) 반환, 없으면 None.
- 엣지: PEP 735 `[dependency-groups]`, `[tool.uv] dev-dependencies` 는 보지 않는다. 직접 URL(`krx-quant-core @ git+...@v0.7.0`)은
  spec 이 `@ git+...` 이 되어 `_pinned_exact` 가 None.

### `_locked_from_uv_lock(path)` — `pins.py:75-81`
`[[package]]` 중 이름(`_`→`-` 정규화)이 `krx-quant-core` 인 **첫** 항목의 `version`. 포크된 해석으로 여러 판이 잠겨 있으면 첫 것만.

### `read_pin(repo_dir)` — `pins.py:84-90`
두 파일이 있으면 각각 읽는다. 없으면 None. `repo` 는 디렉터리 이름.

### `read_pins(root, repos=None)` — `pins.py:93-97`
`repos` 가 비었거나 None 이면 `DEFAULT_REPOS`. `root/<name>` 이 디렉터리인 것만 읽는다 — 이름 오타는 조용히 빠진다.

### `format_table(pins, current=__version__)` — `pins.py:100-119`
1. 헤더 2줄(`krx-quant-core here: <current>`, 열 제목).
2. 레포마다 note: 의존성 아님 / uv.lock 없음 / `lock != pin`(정확 핀이 있고 잠금과 다를 때) (`:105-111`).
3. `behind(current)` 면 `BEHIND <current>` 추가 + 카운트(`:112-114`).
4. 행 포맷: requirement 가 None 이면 `-`, 빈 문자열이면 `(any)` (`:116`).
- `current` 기본값은 **kqc 를 실행한 환경의 설치본** `__version__` (`:18`). 코어 체크아웃에서 버전만 올리고 아직 PyPI 에 안 올린 상태로
  돌리면 모든 소비 레포가 BEHIND 로 나온다.

## 4. 데이터 흐름 명세

```
kqc pins [repos] --root ~/git
   └ read_pins(root, repos) ─ 각 root/<repo> 디렉터리
        ├ pyproject.toml ─ tomllib ─ dependencies + optional-deps ─ _REQ ─> requirement ("==0.7.0" / "" / None)
        └ uv.lock        ─ tomllib ─ [[package]] name==krx-quant-core ─> locked ("0.7.0" / None)
   └ format_table(pins, current=__version__) ─ note(lock != pin, no uv.lock, not a dependency) + BEHIND
   └ print(표); exit min(behind, 1)
```

## 5. 상태·동시성·I/O

- 파일 읽기만: `<root>/<repo>/pyproject.toml`, `<root>/<repo>/uv.lock`. 쓰기·subprocess·환경변수 없음.
- 범위: CLAUDE.md 에 적힌 대로 `~/git/<repo>` **기본 체크아웃만** 본다 — 워크트리·Airflow `requirements.txt` 는 대상 밖.

## 6. 불변 조건과 계약

- 고치지 않는다(읽기 전용).
- exit 1 ⇔ 잠긴(없으면 정확 핀) 버전이 현재 설치본보다 낮은 레포가 하나 이상.
- 판단 근거 우선순위: uv.lock 잠금 > pyproject 정확 핀.

## 7. 리뷰 소견

1. **[Low] 버전 비교가 PEP 440 이 아니다 — 자릿수 차이와 프리릴리스를 잘못 판정한다** — `pins.py:43-51`, `:40`.
   트리거: 소비 레포가 `krx-quant-core==0.7`(두 자리) 로 핀하고 uv.lock 이 없으면 `(0,7) < (0,7,0)` 으로 BEHIND, exit 1 — 실제로는 같은
   버전. 반대로 잠금이 `0.8.0rc1` 이고 현재가 `0.8.0` 이면 같다고 보아 프리릴리스 핀을 놓친다. 제안: `packaging.version.Version` 으로
   비교(이미 pip/uv 환경에 흔히 있음; 없으면 현재 방식 폴백)하거나, 비교 전에 튜플을 0 으로 채운다.
2. **[Low] 손상된 TOML 하나가 표 전체를 막는다** — `pins.py:62-63`, `:76-77`.
   트리거: 한 소비 레포의 `uv.lock` 이 병합 충돌 표식(`<<<<<<<`)을 가진 상태 → `tomllib.TOMLDecodeError` 가 `kqc pins` 를 트레이스백으로
   끝낸다(cli 가 안 잡음, `cli.py:276`) — 나머지 레포의 핀도 안 보인다. 제안: `read_pin` 에서 디코드 오류를 잡아 `Pin(..., note="unreadable")`
   처럼 표에 표시하고 exit 1 로 만든다.
3. **[Info] 이름 매칭이 대소문자·접두어에 느슨/엄격** — `pins.py:26`. `KRX-Quant-Core==0.7.0`(PEP 503 상 같은 이름)은 놓치고,
   `krx-quant-core-tools` 같은 다른 패키지는 잡는다. `re.IGNORECASE` 와 이름 뒤 경계(`(?=[\s\[=<>!~;@]|$)`)를 추가한다.
4. **[Info] `repos` 인자 오타가 조용히 무시된다** — `pins.py:97`. `kqc pins scalpit` → 빈 표, exit 0(green). 명시적으로 준 이름이 없으면
   경고 또는 exit 2 가 맞다(기본 목록의 "없으면 건너뜀" 은 유지).

## 8. 테스트 커버리지

- `tests/runtime/test_pins.py` — 숫자 접두 파싱(`:25`), requirement·lock 읽기(`:31`), extras·범위 핀·누락(`:39`), 없는 디렉터리
  건너뜀·`lock != pin`·`BEHIND` note·CLI exit code(`:50`).
- 미검증: 두 자리 버전·프리릴리스 비교, 손상 TOML, 직접 URL 의존성, `optional-dependencies` 에만 있는 경우, 여러 판이 잠긴 uv.lock.
