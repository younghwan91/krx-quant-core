# `src/krx_quant_core/research/optuna.py` — 심층 리뷰

> 기준 커밋 c25c58d · 105줄 · optuna TPE 로 config 공간을 탐색하고, 매 trial 의 config 를 시행 원장에 적어 `SweepResult` 로 돌려준다

## 1. 역할과 위치

`run_sweep` 의 "격자 대신 TPE" 판이다. `optuna` 는 선택 의존성(`[opt]`)이라 함수 안에서 import 한다(docstring `optuna.py:1-13`,
`:55-58`). 스윕 전체를 `start_run` 하나로 감싸고, `space(trial)` 가 낸 config 를 **objective 실행 전에** `record_trial` 한다.

가져다 쓰는 곳: `research/__init__.py:9` 재수출, 테스트 `tests/research/test_sweep.py:136`, `:162`, `:308`, `:326`(모두
`pytest.importorskip("optuna")`).

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `optuna_search` | `(objective, space, *, label, repo_root, data: DataSpec, n_trials, n_jobs=1, direction="maximize", metric="score", seed=0, allow_dirty=False, trials_dir=None) -> SweepResult` | `SweepResult(frame, n_trials, label, config_keys)` | `ImportError`(optuna 없음), `RunRefused`/`OOSLocked`(start_run), `ValueError`(direction), `space` 의 예외 | objective 예외·metric 누락은 error 행 |

## 3. 함수·클래스별 상세

### `optuna_search(...)` — `optuna.py:31-105`
알고리즘:
1. `import optuna` 실패 → `ImportError('pip install "krx-quant-core[opt]"')` (`:55-58`).
2. `repo_root = Path(...)`, `logs_dir = resolve_trials_dir(repo_root, trials_dir)` — `start_run` 과 같은 원장 폴더 계산(`:60-61`).
3. 클로저 상태 `rows`, `config_keys` (`:62-63`).
4. `_objective(trial)` 정의(아래).
5. `sweep_config = {n_trials, direction, metric, seed}` (`:81-86`) — `start_run` 이 이것을 한 trial 로 원장에 적는다(+1).
6. `TPESampler(seed=seed)`, `create_study(direction=, sampler=)` (`:87-88`) — **`start_run` 보다 먼저** 만든다. `direction` 오류는
   여기서 `ValueError` 로, 아무 파일도 쓰기 전에 난다.
7. `with start_run(label, sweep_config, repo_root=, data=, seed=, allow_dirty=, trials_dir=) as run:` (`:89-97`) — `final` 은 넘기지
   않는다(항상 False → OOS 와 겹치면 `OOSLocked`).
8. `study.optimize(_objective, n_trials=n_trials, n_jobs=n_jobs)` (`:98`).
9. `n_trials_recorded = count_trials(...)`; `run.log_result({"n": len(rows), "n_trials": ...})` (`:99-100`).
10. `frame = pd.DataFrame(rows)`; `SweepResult(..., config_keys=tuple(config_keys))` (`:102-105`).

### `_objective(trial)` (클로저) — `optuna.py:65-79`
1. `cfg = space(trial)` (`:66`).
2. 첫 호출이면 `config_keys` 에 cfg 키 순서를 저장(`:67-68`).
3. `record_trial(label, cfg, logs_dir=logs_dir)` — objective 전에(`:69`).
4. objective 예외 → `rows.append({**cfg, "error": repr(exc)})`, `nan` 반환(optuna 가 FAIL 로 처리) (`:70-74`).
5. `metric` 키 없음 → `{**cfg, **metrics, "error": ...}`, `nan` (`:75-77`).
6. 정상 → `{**cfg, **metrics}`, `metrics[metric]` 반환(`:78-79`).
- 엣지 케이스:
  - `space(trial)` 자체가 예외 → 잡지 않는다. optuna 기본(`catch=()`)은 그 예외를 `optimize` 밖으로 다시 던지므로 study 가 중단되고
    `start_run` 이 `failed` 로 기록한다. 그 trial 의 config 는 원장에 없다(정의 전 실패라 당연).
  - metric 값이 `None`·문자열 → optuna 가 trial 을 FAIL 로 처리하지만 `rows` 에는 `error` 없이 성공 행으로 남는다.
  - metrics 가 cfg 와 같은 키를 가지면 행에서 metric 값이 config 값을 덮는다(`{**cfg, **metrics}`) — `best()` 의 `config` 재구성이
    덮인 값을 낸다.
  - `n_jobs > 1` — optuna 는 스레드로 병렬 실행한다. `rows.append` 는 GIL 아래 안전하지만 순서는 비결정적이다.
- 복잡도: trial 마다 원장 전체 읽기(`record_trials` 의 `_fingerprints`) — 원장 줄 수 N 에 대해 총 O(n_trials·N).
- 부수효과: TRIALS.jsonl append(trial 마다), RUNS.jsonl start/end, optuna 메모리 study(저장소 없음).

## 4. 데이터 흐름 명세

```
optuna_search
  ├─ resolve_trials_dir ──> logs_dir
  ├─ TPESampler(seed) + create_study(direction)
  └─ start_run(label, {n_trials,direction,metric,seed}) ── 게이트·OOS·record_trial(sweep_config)·RUNS start
        study.optimize ── trial ──> space(trial) ──> cfg
                                     ├─ record_trial(label, cfg) ──> <logs_dir>/<label>/TRIALS.jsonl
                                     └─ objective(cfg) ──> metrics ──> rows += {**cfg, **metrics[, error]}
                                                          └─ metrics[metric] / nan ──> TPE tell
        count_trials ──> run.log_result({n, n_trials}) ──> RUNS end
  └─ SweepResult(frame=DataFrame(rows), n_trials, label, config_keys)
```

## 5. 상태·동시성·I/O

- 파일: TRIALS.jsonl(trial 마다 append), RUNS.jsonl(start_run). 캐시는 쓰지 않는다(run_sweep 과 다름).
- 스레드: `n_jobs>1` 이면 optuna 내부 스레드 풀. `record_trial` 은 파일 잠금 없이 "읽기→중복 아니면 append" 라 두 스레드가 같은 지문을
  동시에 보면 중복 줄이 생길 수 있다 — `count_trials` 는 지문 집합으로 세므로 N 은 틀리지 않는다.
- RNG: `TPESampler(seed=seed)`. optuna 내부 상태 외 전역 RNG 를 건드리지 않는다.
- 환경변수: 간접적으로 `KQC_RUNS_ROOT`(경로), `KR_QUANT_DB`(색인).

## 6. 불변 조건과 계약

- objective 를 돌린 모든 config 는 그 전에 원장에 있다 — 죽은 trial 도 N 에 들어간다.
- `SweepResult.n_trials` = 원장의 distinct 지문 수(스윕 요약 config 포함 +1, `tests/research/test_sweep.py:156` 의 `== 6` 이 고정).
- objective 예외·metric 누락은 study 를 멈추지 않는다.

## 7. 리뷰 소견

1. **[Medium] `n_jobs > 1` 에서 "재현성 고정" 이 성립하지 않는다** — `optuna.py:49`(docstring), `:87`, `:98`.
   트리거: `optuna_search(..., n_jobs=4, seed=0)` 를 두 번 돌린다. optuna 는 스레드 병렬에서 `ask` 시점의 완료 trial 집합이 스레드 타이밍에
   따라 달라 TPE 제안이 실행마다 바뀐다(optuna 문서도 n_jobs>1 의 비재현성을 명시). 결과 프레임·best config·원장 내용이 달라지는데
   docstring 은 `TPESampler(seed=seed)` 로 재현성을 고정한다고 쓴다. 수치 동일성이 계약인 패키지에서 오해 소지가 크다. 제안: docstring 을
   "n_jobs=1 일 때만 재현" 으로 고치고, `n_jobs != 1` 이면 `RuntimeWarning` 을 낸다(동작 불변).
2. **[Low] metric 값이 숫자가 아니어도 성공 행으로 남는다** — `optuna.py:78-79`.
   트리거: objective 가 `{"score": None}` 이나 `{"score": "n/a"}` 를 돌려준다. optuna 는 trial 을 FAIL 로 처리하지만 `rows` 에는
   `error` 열 없이 기록되고, 문자열이면 `SweepResult.best("score")` 의 `idxmax` 가 혼합 타입 열에서 `TypeError` 를 낸다. 제안: `float()`
   변환을 시도해 실패하면 error 행으로 만든다(`math.isfinite` 검사는 선택).
3. **[Low] metrics 키가 config 키를 덮는다** — `optuna.py:76`, `:78` (같은 패턴 `sweep.py:140`, `:144`, `:149`).
   트리거: objective 가 실제 적용 값을 돌려주려고 `{"thr": clipped_thr, "score": ...}` 를 반환하면 `rows` 의 `thr` 가 입력이 아닌 metric
   값이 되고, `best()["config"]` 가 원장에 적힌 config 와 다른 값을 낸다(지문 불일치). 제안: 충돌 키가 있으면 `ValueError` 또는
   metric 쪽에 접두(`m_`)를 붙이는 옵션.
4. **[Info] 스윕 요약 config 가 N 에 +1 된다** — `optuna.py:81-86`. `SweepResult` docstring(`sweep.py:156-161`)이 보수적 선택이라고
   명시한다. 다만 같은 label 로 `n_trials` 만 바꿔 여러 번 돌리면 요약 config 지문이 매번 달라 N 이 실행 횟수만큼 더 커진다.
5. **[Info] optuna 경로가 CI 에서 돌지 않는다** — CI 는 `[dev,fast,portfolio]`·`[dev]` 만 설치(`.github/workflows/ci.yml:44`, `:55`)하고
   `optuna` 는 `[opt]` 에만 있다. 네 테스트가 모두 `importorskip` 으로 건너뛰므로 optuna 판 올림에 따른 회귀를 CI 가 못 잡는다.

## 8. 테스트 커버리지

- `tests/research/test_sweep.py` — 기본 TPE 5 trial 과 N=6(`:136`), objective 예외 격리(`:162`), metric 누락 error 행(`:308`),
  `trials_dir`(`:326`). 전부 `importorskip("optuna")`.
- 미검증: `n_jobs>1`, `direction="minimize"`, `space` 예외, 비숫자 metric, `data` 가 OOS 와 겹치는 경우(start_run 경로로만 간접),
  그리고 CI 환경 전체(optuna 미설치).
