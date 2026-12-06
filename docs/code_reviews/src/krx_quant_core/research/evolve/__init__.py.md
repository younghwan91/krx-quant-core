# `src/krx_quant_core/research/evolve/__init__.py` — 심층 리뷰

> 기준 커밋 c25c58d · 68줄 · 진화 엔진(탐색 공간·BIPOP 최적화기·세대 프로토콜·작업자 풀·커널)의 공개 이름 재수출

## 1. 역할과 위치

swing-it 패턴 GA 메타 진화(`research/logs/sepa_explore/META_EVOLUTION.md`)를 일반화한 엔진의 입구다(docstring `evolve/__init__.py:1-16`).
전략(표현형 canonical·적합도)은 소비 레포 콜백이고 코어는 계산 기계와 절차만 낸다. 최적화기 백엔드는 `cmaes` 가 필요하고(`[evo]`),
커널은 numba 선택이다.

import 구성:
- `evolve/__init__.py:18-25` — `kernels`: `block_boot, block_boot_lower, h32, monthly_block_lower, monthly_sums, percentile_linear`
- `evolve/__init__.py:26` — `optim`: `BACKENDS, BipopResult, FastCMAwM, bipop`
- `evolve/__init__.py:27` — `pool`: `EvoPool`
- `evolve/__init__.py:28-39` — `protocol`: `EvoLedger, RaceResult, Seal, SealBreach, digest, distinguish, paired_diff, provenance, race, summarize`
- `evolve/__init__.py:40` — `space`: `Choice, Ordinal, Real, Space`
- `evolve/__init__.py:42-68` — `__all__` (위 26개)

가져다 쓰는 곳: 테스트 `tests/research/test_evolve_kernels.py:8`(`from krx_quant_core.research.evolve import kernels as K` — 하위
모듈 import). 나머지 테스트는 하위 모듈을 직접 import 한다. 소비자: swing-it(가이드 "탐색: 스윕과 진화" 예제).

## 2. 공개 API 표

| 이름 | 원천 | 비고 |
|---|---|---|
| `Space`, `Real`, `Choice`, `Ordinal` | `evolve/space.py:142`, `:37`, `:55`, `:71` | 탐색 공간 |
| `bipop`, `BipopResult`, `FastCMAwM`, `BACKENDS` | `evolve/optim.py:417`, `:367`, `:271`, `:38` | `cmaes` 는 호출 시점 import |
| `EvoPool` | `evolve/pool.py:46` | spawn, 스레드 1, 과제 순서 |
| `EvoLedger`, `race`, `RaceResult`, `distinguish`, `paired_diff`, `summarize`, `Seal`, `SealBreach`, `digest`, `provenance` | `evolve/protocol.py` | 절차 |
| `h32`, `block_boot`, `block_boot_lower`, `monthly_sums`, `monthly_block_lower`, `percentile_linear` | `evolve/kernels.py` | njit 선택 |

재수출하지 **않는** 이름: `optim.make_backend`(`optim.py:36` 의 `__all__` 에는 있음), `space.layout`, `space.Gene`, `pool.THREAD_ENV`,
`kernels.HAVE_NUMBA`, `kernels.percentile_nb`·`block_boot_lower_nb`·`monthly_sums_nb`(소비자 njit 안에서 부르는 판). 이들은 하위 모듈
경로로 써야 한다(`tests/research/test_evolve_kernels.py:130-131` 이 `K.monthly_sums_nb` 등으로 그렇게 쓴다).

## 3. 함수·클래스별 상세

정의 없음. import 부수효과:
1. 부모 패키지 `research/__init__.py` 가 먼저 실행되어 `research.sweep`·`research.optuna`(→ `pandas`, `runtime`, `stats`)가 로드된다.
2. `kernels` import 시 `@njit` 데코레이터가 numba 디스패처를 만든다 — 컴파일은 첫 호출 때(lazy), 디스크 캐시(`cache=True`).
3. `optim` 은 `cmaes` 를 모듈 수준에서 import 하지 않는다(`optim.py:42-48`) — `[evo]` 없이도 이 패키지 import 는 성공하고, `bipop`
   호출 때 `ImportError` 안내.
4. `protocol` → `runtime.gitstate`, `stats.trials`; `pool` → `research.sweep._default_n_jobs`.

## 4. 데이터 흐름 명세

```
소비 레포(swing-it)
  Space([...]).override(menu) ──> bipop(evaluate, space, budget, seed, x0, x_restart, canonical)
       ↑ evaluate 안에서: EvoPool.map(task, 후보×시드) ──> 소비 적합도 ──> kernels.monthly_block_lower 등
  EvoLedger.register(...) ─ 실행 ─ EvoLedger.result(...)      race(candidates, seed_offsets, run_round=pool 기반)
  Seal(days, seal_date).clip/check                           digest(결과) / provenance(repo, modules)
```

## 5. 상태·동시성·I/O

이 파일 자체는 없음. 하위 모듈의 전역 상태: `optim._STATS`, `optim._FAST_CLS`(지연 생성 캐시), `pool._BARRIER`(작업자 프로세스 전역).

## 6. 불변 조건과 계약

- `__all__` 의 이름은 swing-it 이 핀한 버전에서 쓰는 공개 표면이다. 진화 엔진은 swing-it GA 와 비트 동일이 계약이므로(CLAUDE.md, 메모리
  "v0.8 evolve engine") 재수출 대상 함수의 기본 동작을 바꾸면 안 된다.
- `[evo]`·numba 없이도 import 는 성공해야 한다.

## 7. 리뷰 소견

1. **[Info] `make_backend` 가 하위 모듈 `__all__` 에는 있고 패키지 `__all__` 에는 없다** — `evolve/optim.py:36` vs `evolve/__init__.py:42-68`.
   공개 의도가 불분명하다. 공개라면 재수출, 내부라면 `_make_backend` 로 이름을 바꾸는 편이 혼란이 적다(바꿀 경우 호환 별칭).
2. **[Info] njit 내부용 `*_nb` 별칭이 패키지 수준에 없다** — `evolve/kernels.py:195-201`. docstring 은 "소비자 njit 커널 안에서 부를 수
   있는 판"이라 소비 레포용인데 `from krx_quant_core.research.evolve import percentile_nb` 는 실패한다. 재수출하거나 문서에 하위 모듈 경로를
   명시한다.
3. **[Info] spawn 작업자마다 스윕·runtime 의존이 로드된다** — 부모 패키지 `research/__init__.py:9-10` 경유. `EvoPool`(spawn, 최대 14) 작업자가
   evolve 를 import 할 때마다 `pandas`·`optuna` 모듈 래퍼까지 로드한다. 기능 영향은 없다.

## 8. 테스트 커버리지

- 패키지 경로로 재수출 이름을 import 하는 테스트는 `test_evolve_kernels.py:8`(모듈 `kernels`) 하나다. `bipop`·`EvoPool` 등은 하위 모듈에서
  직접 import 한다(`test_evolve_optim.py:12-13`, `test_evolve_protocol.py:12-13`). `__all__` 목록 고정 테스트는 없다.
