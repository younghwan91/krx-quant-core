# `src/krx_quant_core/runtime/__init__.py` — 심층 리뷰

> 기준 커밋 c25c58d · 21줄 · `runtime` 패키지의 공개 이름(호스트 가드·실행 기록·OOS 잠금)을 한곳에서 재수출하는 층

## 1. 역할과 위치

`runtime` 은 "어느 호스트에서 무엇을 돌려도 되나, 무엇을 돌렸나"를 다루는 실행 기반 층이다(docstring `runtime/__init__.py:1`).
이 파일은 로직 없이 하위 모듈을 import 하고 이름을 재수출한다.

- `runtime/__init__.py:3` — 하위 모듈 `oos`, `runindex`, `runs` 를 **모듈 객체로** 노출한다.
- `runtime/__init__.py:4` — `host` 의 `BACKTEST_HOST`, `require_backtest_host`, `require_host`.
- `runtime/__init__.py:5` — `oos` 의 예외 `OOSLocked`, `RunRefused`.
- `runtime/__init__.py:6` — `runs` 의 `DataSpec`, `Run`, `read_runs`, `start_run`.

가져다 쓰는 곳(grep):

| 위치 | 가져오는 것 |
|---|---|
| `tests/runtime/test_runs.py:10` | `oos, runindex, runs` |
| `tests/runtime/test_oos.py:9` | `oos` |
| `tests/runtime/test_host_guard.py:7` | `BACKTEST_HOST, require_backtest_host, require_host` |
| `tests/runtime/test_nightly.py:11-12` | `RunRefused`, `nightly` (하위 모듈 import — `__all__` 밖) |
| `tests/runtime/test_cli.py:10`, `tests/runtime/test_pins.py:7` | `cli`, `pins` (하위 모듈 import — `__all__` 밖) |
| `tests/research/test_sweep.py:13` | `DataSpec` |

`research/sweep.py:46-47`·`research/optuna.py:24-25`·`research/evolve/protocol.py:36` 은 패키지가 아니라 하위 모듈
(`runtime.gitstate`, `runtime.runs`)을 직접 import 하지만, 하위 모듈 import 도 이 `__init__` 을 먼저 실행한다.
`scripts/` 에는 사용처가 없다. 콘솔 스크립트 `kqc` 는 `pyproject.toml:53` 에서 `krx_quant_core.runtime.cli:main` 을 직접 가리킨다.

## 2. 공개 API 표

| 이름 | 원천 | 종류 | 비고 |
|---|---|---|---|
| `BACKTEST_HOST` | `runtime/host.py:22` | `str` 상수 | `"simnode"` |
| `require_host` | `runtime/host.py:25` | 함수 | 호스트명 불일치 시 `RuntimeError` |
| `require_backtest_host` | `runtime/host.py:39` | 함수 | simnode 아니면 `RuntimeError` |
| `RunRefused` | `runtime/oos.py:30` | 예외(`RuntimeError`) | 게이트 거부 |
| `OOSLocked` | `runtime/oos.py:34` | 예외(`RunRefused`) | 잠긴 OOS 를 비final 실행이 읽음 |
| `DataSpec` | `runtime/runs.py:49` | frozen dataclass | `start, end, split` |
| `Run` | `runtime/runs.py:58` | dataclass | `log_result` |
| `start_run` | `runtime/runs.py:92` | contextmanager | 게이트 → 기록 |
| `read_runs` | `runtime/runs.py:177` | 함수 | `RUNS.jsonl` 병합 |
| `oos`, `runindex`, `runs` | 하위 모듈 | 모듈 | 모듈 속성 접근용 |

## 3. 함수·클래스별 상세

정의된 함수·클래스가 없다. import 부수효과만 있다.

- **import 순서와 부수효과.** `runtime/__init__.py:3` 이 `oos` → (`oos.py:23` `market.session.now_kst`, `oos.py:25` `gitstate`),
  `runindex`, `runs` → (`runs.py:39` `stats.trials`) 를 끌어온다. 따라서 `import krx_quant_core.runtime.gitstate` 처럼 가벼운
  하위 모듈만 원해도 `stats.trials`·`market.session` 까지 import 된다. 순환은 없다 — `runs` 는 `from . import oos, runindex`
  (`runs.py:41`) 로 같은 패키지의 이미 로드된 모듈을 참조한다.
- `cli`, `nightly`, `pins`, `gitstate` 는 import 하지 않는다. `pins.py:18` 이 최상위 `krx_quant_core.__version__` 을 읽으므로,
  만약 `__init__` 이 `pins` 를 import 했다면 패키지 초기화 순서에 민감해졌을 것이다 — 현재 구성은 그 위험을 피한다.

복잡도: 해당 없음(import 1회).

## 4. 데이터 흐름 명세

```
소비 레포 스크립트
   └─ from krx_quant_core.runtime import start_run, DataSpec
         └─ runtime/__init__ ─┬─ oos (게이트·잠금 파일)
                              ├─ runindex (Postgres 색인, 선택)
                              ├─ runs (start_run → RUNS.jsonl / TRIALS.jsonl)
                              └─ host (simnode 가드)
kqc 콘솔 스크립트 ── pyproject [project.scripts] ──> runtime.cli:main (이 파일을 거치지만 재수출 안 함)
```

## 5. 상태·동시성·I/O

파일 I/O·subprocess·환경변수 접근이 없다. import 시점에 하위 모듈이 모듈 수준 상수만 만든다
(`runindex.py:17` 로거, `gitstate.py:23` 정규식).

## 6. 불변 조건과 계약

- `__all__` (`runtime/__init__.py:8-21`) 에 적힌 이름은 소비 레포가 쓰는 공개 표면이다. 이름 제거·이동은 소비 레포 핀 범프 때
  깨지므로 호환 별칭을 남겨야 한다.
- `RunRefused` 는 `oos` 에 정의되어 있지만 패키지 수준 이름으로도 같은 객체다(`runs.py:44` 도 같은 객체를 재수출) —
  `except RunRefused` 는 어느 경로로 import 해도 같다.

## 7. 리뷰 소견

1. **[Info] `__all__` 과 실제로 쓰이는 하위 모듈 사이 불일치** — `runtime/__init__.py:8-21`.
   테스트는 `from krx_quant_core.runtime import nightly`, `cli`, `pins` 를 쓴다(`tests/runtime/test_nightly.py:12`,
   `tests/runtime/test_pins.py:7`). 이것은 하위 모듈 import 문법이라 동작하지만 `__all__` 에는 없어서 `from ... import *`
   나 문서 생성기가 보는 공개 표면과 다르다. 제안: 공개 의도라면 `__all__` 에 `"nightly"`, `"pins"`, `"gitstate"` 를
   추가(지연 import 를 원하면 `__getattr__` 지연 로드). 동작 변화 없음.
2. **[Info] 가벼운 하위 모듈 import 가 무거운 의존을 끌어온다** — `runtime/__init__.py:3`.
   `research/evolve/protocol.py:36` 은 `gitstate` 의 `git_head`·`git_dirty` 만 필요하지만 패키지 `__init__` 때문에
   `runs`·`stats.trials`·`market.session` 까지 로드한다. 현재 비용은 작다(전부 순수 파이썬). 성능 문제는 아니며 기록만 한다.

## 8. 테스트 커버리지

- 재수출 이름은 `tests/runtime/test_host_guard.py`, `tests/runtime/test_runs.py`, `tests/runtime/test_oos.py`,
  `tests/research/test_sweep.py` 가 패키지 경로로 import 하면서 간접 확인한다.
- `__all__` 목록 자체를 고정하는 테스트는 없다(이름이 빠져도 패키지 경로 import 를 안 쓰는 테스트는 통과).
