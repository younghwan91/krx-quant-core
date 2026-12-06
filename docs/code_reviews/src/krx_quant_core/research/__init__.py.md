# `src/krx_quant_core/research/__init__.py` — 심층 리뷰

> 기준 커밋 c25c58d · 12줄 · 파라미터 스윕 엔진(`grid`·`run_sweep`·`optuna_search`·`SweepResult`) 재수출

## 1. 역할과 위치

docstring(`research/__init__.py:1-7`)이 패키지 약속을 적는다: 스윕 전체를 `start_run` 한 번으로 감싸고, 시도한 **모든** config 를
`stats.trials` 원장에 적어 DSR 의 N 이 사람이 아니라 실행에서 나오게 한다. 진화 엔진 `research.evolve` 는 하위 패키지로 따로 있고
여기서 재수출하지 않는다.

- `research/__init__.py:9` — `from krx_quant_core.research.optuna import optuna_search`
- `research/__init__.py:10` — `from krx_quant_core.research.sweep import SweepResult, grid, run_sweep`
- `research/__init__.py:12` — `__all__`

가져다 쓰는 곳: 가이드 예제(`docs/guide.md` "탐색: 스윕과 진화")의 `from krx_quant_core.research import grid, run_sweep`. 테스트는
하위 모듈을 직접 import 한다(`tests/research/test_sweep.py:12`, `:138`). `scripts/` 사용처 없음.

## 2. 공개 API 표

| 이름 | 원천 | 비고 |
|---|---|---|
| `grid` | `research/sweep.py:56` | 축의 데카르트 곱 → config 리스트 |
| `run_sweep` | `research/sweep.py:196` | 병렬 스윕 + 캐시 + 원장 |
| `SweepResult` | `research/sweep.py:152` | `frame`, `n_trials`, `best()` |
| `optuna_search` | `research/optuna.py:31` | TPE 탐색(`[opt]` extra 필요 — 호출 시점에 import) |

## 3. 함수·클래스별 상세

정의가 없다. import 부수효과:
- `research.optuna` 는 모듈 최상위에서 `pandas`, `research.sweep`, `runtime.gitstate`, `runtime.runs`, `stats.trials` 를 import 하지만
  `optuna` 자체는 함수 안에서만 import 한다(`research/optuna.py:55-58`) — 그래서 `[opt]` 없이도 이 패키지 import 가 성공한다.
- `research.sweep` 은 `numpy`, `pandas`, `stats.sharpe`, `runtime` 을 끌어온다.
- 결과: `import krx_quant_core.research.evolve.kernels` 처럼 진화 커널만 원해도 이 `__init__` 이 먼저 실행되어 `runtime`·`pandas`·
  `stats.sharpe` 가 로드된다(`research/evolve/pool.py:23` 은 실제로 `research.sweep._default_n_jobs` 를 쓴다).

## 4. 데이터 흐름 명세

```
소비 스크립트 ── from krx_quant_core.research import grid, run_sweep, optuna_search
     grid(**axes) ──> [cfg...] ──> run_sweep(objective, configs, label, repo_root, data)
                                        └─ start_run ─ TRIALS.jsonl / RUNS.jsonl / ~/.kqc/cache
     optuna_search(objective, space, ...) ── TPE ── trial 마다 record_trial ──> SweepResult
```

## 5. 상태·동시성·I/O

없음(import 만).

## 6. 불변 조건과 계약

- `__all__` 네 이름은 소비 레포 공개 표면이다.
- `optuna` 가 없어도 패키지 import 는 성공해야 한다(지연 import 계약).

## 7. 리뷰 소견

1. **[Info] 하위 패키지 `evolve` 를 쓰려 해도 스윕 의존이 같이 로드된다** — `research/__init__.py:9-10`.
   `research.evolve` 의 커널·공간만 쓰는 numba 작업자 프로세스(spawn)도 이 `__init__` 을 거쳐 `pandas`·`runtime` 을 import 한다.
   `EvoPool` 작업자 수(최대 14) × import 시간만큼 시작이 늦어진다. 기능 문제는 아니다. 줄이려면 `__getattr__` 기반 지연 재수출을
   쓰면 된다(공개 이름 불변).

## 8. 테스트 커버리지

- 이 파일의 재수출 경로(`from krx_quant_core.research import ...`)를 직접 import 하는 테스트는 없다. 하위 모듈 직접 import 로만
  기능을 시험한다(`tests/research/test_sweep.py:12`). `tests/test_readme_quickstart.py` 에도 `research` 참조가 없다. 재수출 이름이
  빠져도 테스트는 통과하므로, 가이드 예제의 `from krx_quant_core.research import grid, run_sweep` 를 고정하는 한 줄 테스트를 두면 좋다.
