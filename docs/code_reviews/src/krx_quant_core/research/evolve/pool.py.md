# `src/krx_quant_core/research/evolve/pool.py` — 심층 리뷰

> 기준 커밋 c25c58d · 114줄 · 진화용 작업자 풀 — spawn 시작, 자식 스레드 1개 강제, 장벽으로 작업자 전원 기동, 결과는 과제 순서

## 1. 역할과 위치

swing-it 진화 실행의 교훈 셋을 기본값으로 박았다(docstring `pool.py:1-13`):
1. **과제 순서로 집계** — 끝난 순서로 쌓아 같은 후보가 실행마다 달랐던 사고(검증 MUST-FIX 2).
2. **자식 스레드 1개** — 12 작업자 × numba/BLAS 스레드 과구독. 풀을 열 때 `THREAD_ENV` 를 1 로 두고 작업자를 **모두 띄운 뒤**(장벽) 즉시
   되돌린다 — spawn 자식은 시작 때 환경을 물려받는다.
3. **한 풀에 여러 후보 × 시드 집합** — 초기화(memmap·JIT)는 작업자마다 한 번.

가져다 쓰는 곳: `evolve/__init__.py:27` 재수출, 테스트 `tests/research/test_evolve_protocol.py:12`, `:164`. 의존: `research/sweep.py:63`
`_default_n_jobs`(비공개 함수).

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `THREAD_ENV` | `("NUMBA_NUM_THREADS","OMP_NUM_THREADS","MKL_NUM_THREADS","OPENBLAS_NUM_THREADS")` | — | — | `pool.py:27` |
| `EvoPool` | `EvoPool(workers=None, initializer=None, initargs=(), *, single_thread=True, spawn_timeout=300.0)` | 컨텍스트 매니저 | `ValueError`(workers<1, `KQC_MAX_JOBS` 파싱) | |
| `EvoPool.__enter__` | `() -> EvoPool` | self | `BrokenBarrierError`, `BrokenProcessPool`, `RuntimeError`(pid 중복) | 작업자 전원 기동 |
| `EvoPool.__exit__` | `(*exc) -> None` | — | — | 예외 시 대기 과제 취소 |
| `EvoPool.map` | `(fn, tasks, progress=None) -> list` | 과제 순서 결과 | 과제의 첫(완료 순) 예외, `RuntimeError`(with 밖) | |

## 3. 함수·클래스별 상세

### `_BARRIER` / `_worker_init(barrier, init, initargs)` — `pool.py:30-37`
작업자 프로세스 초기화 함수. 장벽을 프로세스 전역에 저장하고 사용자 `initializer(*initargs)` 를 부른다. 사용자 초기화 예외는
`ProcessPoolExecutor` 를 broken 상태로 만든다.

### `_hold(timeout)` — `pool.py:40-43`
`_BARRIER.wait(timeout)` 후 `os.getpid()`. 작업자 N 개가 각각 하나씩 잡아야 장벽이 풀린다 → 풀이 N 개 프로세스를 실제로 띄우게 강제한다
(`ProcessPoolExecutor` 는 필요할 때 작업자를 늘리므로).

### `EvoPool.__init__` — `pool.py:49-65`
`workers` 기본 `_default_n_jobs()` = `min(cpu-2, KQC_MAX_JOBS or 14)`, 최소 1 (`:55-56`). 1 미만 `ValueError` (`:57-58`). 상태 저장, `_ex=None`,
`pids=[]`.

### `EvoPool.__enter__` — `pool.py:67-93`
1. `ctx = mp.get_context("spawn")`; `THREAD_ENV` 현재값 저장(`:68-69`).
2. `single_thread` 면 네 변수를 `"1"` 로(`:70-72`) — **부모 프로세스 환경**을 잠시 바꾼다.
3. `ctx.Barrier(workers)` 생성, `ProcessPoolExecutor(max_workers, mp_context=ctx, initializer=_worker_init, initargs=(barrier, init, initargs))`
   (`:74-77`).
4. `_hold(spawn_timeout)` 을 workers 개 submit, `result()` 로 pid 수집·정렬(`:78-79`).
5. 실패 시 `shutdown(wait=False, cancel_futures=True)` 후 재전파(`:80-84`).
6. `finally` 에서 환경 복원 — 원래 없던 키는 `pop` (`:85-90`).
7. pid 가 workers 개로 모두 다르지 않으면 `RuntimeError` (`:91-92`).
- 엣지 케이스:
  - 작업자 하나의 초기화(JIT·memmap 로드)가 `spawn_timeout`(300초) 넘게 걸리면, 먼저 도착한 작업자들의 `wait` 가 시간 초과로
    `BrokenBarrierError` → 풀 열기 실패. 장벽 대기는 `_hold` 가 시작된 뒤부터 재므로 init 시간이 작업자마다 다르면 그 차이가 300초를 넘을 때다.
  - 같은 작업자가 `_hold` 두 개를 잡는 일은 장벽이 막는다(첫 `_hold` 가 장벽에서 대기 중이라 두 번째를 못 잡음) — 그래서 7단계의 pid 중복
    검사는 사실상 도달하지 않는 방어다.
  - 환경 변경 구간 동안 부모의 다른 스레드가 환경을 읽으면 `"1"` 을 본다. 부모 numba 가 이 구간에 처음 스레드 풀을 띄우면 스레드 1개로
    고정될 수 있다(docstring `:10-11` 이 "짧은 순간만" 이라 설명).
- 복잡도: 작업자 spawn N 회(인터프리터 기동 + import + initializer).

### `EvoPool.__exit__` — `pool.py:95-98`
`shutdown(wait=True, cancel_futures=exc_type is not None)` — 정상 종료면 남은 과제를 다 기다리고, 예외 종료면 대기 중 과제를 취소한다
(실행 중인 과제는 끝날 때까지 기다린다).

### `EvoPool.map(fn, tasks, progress=None)` — `pool.py:100-114`
1. with 밖이면 `RuntimeError` (`:105-106`).
2. `tasks` 를 리스트로, 과제마다 submit — `{future: index}` (`:107-108`).
3. `as_completed` 순서로 `out[index] = f.result()`, `progress(done, total)` (`:110-113`).
4. 과제 순서 리스트 반환(`:114`).
- 엣지 케이스:
  - 과제 하나가 예외 → 완료 순서상 **처음 만난** 예외가 즉시 올라간다(과제 순서상 첫 예외가 아닐 수 있음 — 같은 입력에서 보고되는 예외가 실행마다
    다를 수 있다). 나머지 future 는 계속 돈다(취소하지 않음) — 호출자가 `with` 를 빠져나가면 `__exit__` 가 대기 과제를 취소.
  - 작업자 크래시(segfault·OOM) → `BrokenProcessPool`, 풀은 재사용 불가(재기동 로직 없음).
  - `fn` 이 피클 불가(람다·중첩 함수) → spawn 컨텍스트에서 submit 시 직렬화 실패가 `result()` 에서 올라온다.
  - 빈 `tasks` → `[]`.
- 복잡도: 과제 수 T 에 O(T) 제출 + 실행.

## 4. 데이터 흐름 명세

```
부모 ─ THREAD_ENV=1 (잠시) ─ spawn ×N ─> 작업자: _worker_init(barrier, init, initargs) → init(...)  (memmap·JIT)
     ─ submit _hold ×N ── 장벽(N) ── pid ×N ──> self.pids
     ─ THREAD_ENV 복원
map(fn, tasks):
     tasks[i] ──submit──> 작업자 fn(task) ──결과──> as_completed ──> out[i]  (과제 순서 보존)
                                                   └─ progress(done, total)
exit: shutdown(wait=True, cancel_futures=예외?)
```

## 5. 상태·동시성·I/O

- 환경변수: `NUMBA_NUM_THREADS`, `OMP_NUM_THREADS`, `MKL_NUM_THREADS`, `OPENBLAS_NUM_THREADS`(부모에서 일시 변경 → 자식 상속), `KQC_MAX_JOBS`.
- 프로세스: `spawn` 시작 — 자식은 부모 모듈을 다시 import 한다(`__main__` 가드 필요, 소비 스크립트 책임).
- 전역: 작업자 쪽 `_BARRIER`.
- RNG: 없음. 결정성은 "과제 순서 집계" + 과제 함수의 결정성에 달려 있다.
- `max_tasks_per_child` 를 쓰지 않으므로 작업자가 재시작되지 않는다 — 스레드 env 를 되돌린 뒤 새 작업자가 생겨 env 가 달라질 일은 없다.

## 6. 불변 조건과 계약

- `map` 결과는 항상 과제 순서다(완료 순서와 무관) — 결정성 계약.
- `__enter__` 가 성공하면 정확히 `workers` 개의 서로 다른 작업자가 떠 있고, 그들은 스레드 env 가 1 인 상태로 시작했다.
- 부모 환경은 `__enter__` 종료 시 원래대로(없던 키는 없게) 돌아간다.

## 7. 리뷰 소견

1. **[Low] `map` 이 보고하는 예외가 비결정적이다** — `pool.py:110-111`.
   트리거: 과제 3번과 7번이 모두 예외를 내면, 어느 쪽이 먼저 끝나느냐에 따라 다른 예외가 올라온다. 과제 순서 집계라는 이 모듈의 결정성
   원칙과 어긋나고, 디버깅 때 재현이 어렵다. 또 첫 예외 이후에도 나머지 과제가 계속 CPU 를 쓴다. 제안: 모든 future 를 모은 뒤 과제 순서상
   첫 예외를 올리는 `map(..., fail_fast=False)` 옵션, 또는 첫 예외 시 나머지를 `cancel()`.
2. **[Low] 초기화가 느린 작업자가 풀 열기 전체를 실패시킨다** — `pool.py:40-43`, `:78-79`, 기본 `spawn_timeout=300`.
   트리거: numba 디스크 캐시가 무효화된 직후(CLAUDE.md 의 캐시 주의) 첫 실행에서 initializer 가 큰 커널을 JIT 하면 작업자 간 도착 시각 차가
   커진다. 차이가 300초를 넘으면 `BrokenBarrierError` 로 풀이 열리지 않고, 이미 끝낸 초기화가 버려진다. 제안: 오류 메시지에 `spawn_timeout`
   을 늘리라는 안내를 붙이거나, 장벽 대신 "init 완료 카운터" 를 공유 값으로 두고 타임아웃을 init 이후부터 잰다.
3. **[Info] 부모 환경 일시 변경은 스레드 안전하지 않다** — `pool.py:70-72`, `:85-90`. 같은 프로세스에서 두 `EvoPool` 을 다른 스레드로 동시에
   열면 저장·복원이 엇갈려 부모 환경에 `"1"` 이 남을 수 있다. 동시 열기를 금지하는 모듈 잠금(`threading.Lock`)이면 충분하다.
4. **[Info] pid 고유성 검사는 도달하지 않는 방어** — `pool.py:91-92`. 장벽이 이미 보장한다. 남겨도 해는 없다.
5. **[Info] 비공개 함수 교차 의존** — `pool.py:23` 이 `research.sweep._default_n_jobs` 를 import. 상한 정책을 공유하려는 의도이므로
   `runtime` 이나 공용 모듈로 공개 함수화(`default_n_jobs`)하는 편이 이름 변경에 강하다.

## 8. 테스트 커버리지

- `tests/research/test_evolve_protocol.py:164` (`test_pool_order_and_single_thread_env`) — 작업자 3개 기동(`pids`), 과제 순서 결과, 자식 스레드
  env `"1"`, 열린 동안·닫은 뒤 부모 env 불변, with 밖 `map` 의 `RuntimeError`.
- 미검증: 과제 예외 전파·순서, 작업자 크래시, initializer 예외, 장벽 타임아웃, `progress` 콜백 호출 횟수, `single_thread=False`.
