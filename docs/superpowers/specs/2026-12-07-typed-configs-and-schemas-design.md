# 타입 있는 설정과 스키마 — 설정 층(`config.CoreSettings`) · 스키마 층

- 날짜: 2026-12-07
- 브랜치: `refactor/typed-configs-and-schemas` (PR7)
- 범위: 코어가 읽는 환경 변수를 한 모듈(`krx_quant_core.config`)로 모으고 타입을 붙인다(설정 층, part A).
  결과·주문 레코드의 모양을 타입으로 고정한다(스키마 층, part B). 둘 다 **동작은 바꾸지 않는 리팩터**다.

## 배경

환경 변수 읽기가 여섯 모듈에 흩어져 있었다.

| 모듈 | 변수 | 읽는 식 |
|---|---|---|
| `_jit.py:22` | `KRX_QUANT_CORE_DISABLE_NUMBA` | `if os.environ.get(...)` — import 시점 |
| `data/db.py:57` | `KR_QUANT_DB` (`DSN_ENV`) | `os.environ.get(DSN_ENV)` → `if env:` |
| `data/db.py:61` | `KQC_ENV_FILE` (`ENV_FILE_ENV`) | `Path(explicit).expanduser() if explicit` |
| `data/store.py:37` | `KQC_DATA` (`ROOT_ENV`) | `Path(os.environ.get(ROOT_ENV, "~/.kqc/data")).expanduser()` |
| `runtime/runindex.py:62` | `"KR_QUANT_DB"` 리터럴 | `db.DSN_ENV` 와 따로 적힌 같은 이름 |
| `runtime/gitstate.py:63` | `KQC_RUNS_ROOT` | `os.environ.get(...) or str(repo_root)` |
| `research/sweep.py:64` | `KQC_MAX_JOBS` | `int(os.environ.get(..., _DEFAULT_MAX_JOBS))` |
| `research/sweep.py:229` | `KQC_CACHE` | `Path(os.environ.get(..., "~/.kqc/cache")).expanduser()` |

문제는 세 가지다.

1. 이름이 두 번 적힌다. `runindex` 는 `db.DSN_ENV` 를 쓰지 않고 `"KR_QUANT_DB"` 를 다시 적었다. 한쪽만
   바꾸면 DSN 해석이 갈라진다.
2. 설정마다 빈 문자열의 뜻이 다른데 어디에도 적혀 있지 않다. `_jit` 은 진릿값(`""` = 안 끔, `"0"` = 끔),
   `KQC_DATA`·`KQC_CACHE` 는 `get(name, default)` 라 `""` 가 현재 디렉터리, `KQC_RUNS_ROOT` 는 `or` 라 `""` 가
   기본값으로 돌아간다. 코드를 읽어야만 안다.
3. "코어가 무슨 설정을 보나"를 한 번에 볼 곳이 없다. 새 변수를 추가할 때 막는 장치도 없다.

## 목표 / 비목표

목표

- 코어가 **읽는** 설정 환경 변수의 이름·기본값·해석을 `krx_quant_core.config` 한 곳에 둔다.
- 타입 있는 불변 스냅샷 `CoreSettings`(`@dataclass(frozen=True, slots=True)`)와 `from_env()` 를 둔다.
- 호출부를 옮기되 **바이트 동일**: 이름·기본값·예외 타입과 메시지·읽는 시점·빈 문자열 의미가 그대로다.
- 같은 종류의 흩어짐이 다시 생기지 않게 가드 테스트를 둔다.

비목표

- 새 설정 추가, 기본값 변경, 파싱 강화(예: `KQC_MAX_JOBS` 공백 거부, `KQC_RUNS_ROOT` 의 `~` 확장)는 하지 않는다.
  계약을 바꾸는 일이라 별도 PR 로 새 옵션을 내야 한다.
- 자식 프로세스용 환경을 **쓰는** 코드는 설정이 아니다. 옮기지 않는다.
  - `research/evolve/pool.py` — 작업자를 띄우는 동안 `THREAD_ENV`(`NUMBA_NUM_THREADS` 등)를 잠시 `"1"` 로 두고 되돌린다.
  - `runtime/nightly.py` — 현재 `PATH` 에 디렉터리를 보태 자식 프로세스 환경(`{**os.environ, "PATH": ...}`)으로 넘긴다.
  - `runtime/cli.py` 의 `_ENV_KEYS = ("KR_QUANT_DB", "DART_API_KEY")` — 원격 셸 스크립트가 `.env` 에서 골라 export 할
    이름 목록이다. 코어 프로세스가 읽지 않는다(셸이 읽는다).
- 테스트가 읽는 변수(`KQC_SKIP_PERF`·`KQC_PG_TESTS`·`KQC_CALL_LOG`)는 테스트 몫이라 그대로 둔다.
- `krx_quant_core/__init__.py` 재수출은 하지 않는다(`from krx_quant_core import config` 로 충분하다).

## 설정 층(CoreSettings) 설계

`src/krx_quant_core/config.py` — 표준 라이브러리(`os`·`collections.abc`·`dataclasses`·`pathlib`)만 쓰고 코어의 어떤
모듈도 import 하지 않는다. `_jit` 이 다른 모듈보다 먼저 이 모듈을 부르므로 순환이 생기면 안 된다.

세 층으로 나뉜다.

1. **이름·기본값 상수** — `DISABLE_NUMBA_ENV`·`DSN_ENV`·`ENV_FILE_ENV`·`DATA_ROOT_ENV`·`RUNS_ROOT_ENV`·`MAX_JOBS_ENV`·
   `CACHE_ENV`, `DEFAULT_DATA_ROOT = "~/.kqc/data"`·`DEFAULT_CACHE_ROOT = "~/.kqc/cache"`·`DEFAULT_MAX_JOBS = 14`,
   그리고 전체 목록 `SETTING_ENV_NAMES`(가드 테스트가 쓴다).
2. **설정별 접근자** — `numba_disabled()`·`db_dsn()`·`env_file()`·`data_root()`·`runs_root_override()`·`max_jobs_cap()`·
   `cache_root()`. 모두 `environ: Mapping[str, str] | None = None` 를 받고, `None` 이면 **부를 때의** `os.environ` 을 본다.
   기본 인자에 `os.environ` 을 묶지 않는다. 캐시가 없어서 import 뒤 `monkeypatch.setenv` 도 다음 호출이 본다.
3. **스냅샷** — `CoreSettings.from_env(environ=None)` 가 접근자 일곱 개를 한 번씩 불러 불변 객체를 만든다.

호출부가 스냅샷이 아니라 접근자를 부르는 이유는 두 가지다.

- **읽는 시점 보존.** 예전 호출부는 자기가 필요한 변수만, 필요한 순간에 읽었다. 예를 들어 `resolve_dsn` 은
  `KR_QUANT_DB` 가 있으면 `KQC_ENV_FILE` 을 보지도 않는다.
- **실패 범위 보존.** 스냅샷은 모든 값을 해석한다. `KQC_MAX_JOBS=abc` 이면 DSN 만 필요한 곳까지 `ValueError` 가
  날 것이다. 예전에는 `_default_n_jobs()` 만 실패했다.

스냅샷은 진단 출력·로그·테스트에서 "지금 코어가 보는 설정"을 한 번에 볼 때 쓴다. 필드는 다음과 같다.

| 필드 | 타입 | 접근자 |
|---|---|---|
| `numba_disabled` | `bool` | `numba_disabled()` |
| `dsn` | `str \| None` | `db_dsn()` |
| `env_file` | `Path \| None` | `env_file()` |
| `data_root` | `Path` | `data_root()` |
| `runs_root` | `str \| None` | `runs_root_override()` |
| `max_jobs` | `int` | `max_jobs_cap()` |
| `cache_root` | `Path` | `cache_root()` |

`runs_root` 가 `Path` 가 아니라 `str` 인 것은 예전 식이 `expanduser` 하지 않은 원문을 `Path(base)` 에 넣었기
때문이다. `~` 확장을 하지 않는다는 점이 타입에서도 드러나게 했다. `from_env(mapping)` 에서도 `~` 확장은
`Path.expanduser` 이므로 매핑이 아니라 프로세스의 `HOME` 을 쓴다.

`max_jobs_cap(environ=None, *, default=DEFAULT_MAX_JOBS)` 의 `default` 는 `sweep._default_n_jobs` 가 자기 모듈 전역
`_DEFAULT_MAX_JOBS` 를 **부를 때** 넘기기 위한 것이다. 예전 식은 그 전역을 호출 시점에 찾았으므로
`monkeypatch.setattr(sweep, "_DEFAULT_MAX_JOBS", n)` 이 먹혔다. 그 동작을 지킨다.

## 호출부별 이전 표

| 호출부 | before | after | 읽는 시점 | 빈 문자열 |
|---|---|---|---|---|
| `_jit.py` | `if os.environ.get("KRX_QUANT_CORE_DISABLE_NUMBA"):` | `if config.numba_disabled():` (`bool(env.get(name))`) | import 시점 한 번(그대로) | `""` = 안 끔. `"0"`·`"false"` 포함 비어 있지 않으면 끔 |
| `_jit.py` 예외 메시지 | `"disabled by KRX_QUANT_CORE_DISABLE_NUMBA"` | `f"disabled by {config.DISABLE_NUMBA_ENV}"` | — | 같은 문자열 |
| `data/db.py` `resolve_dsn` | `env = os.environ.get(DSN_ENV)`; `if env:` | `env = config.db_dsn()` (`get(name) or None`); `if env:` | 호출마다 | `""` = 없음 → 다음 후보 |
| `data/db.py` `resolve_dsn` | `explicit = os.environ.get(ENV_FILE_ENV)`; `[Path(explicit).expanduser()] if explicit else []` | `explicit = config.env_file()` (`Path(raw).expanduser() if raw else None`); `[explicit] if explicit is not None else []` | 호출마다, DSN 이 없을 때만(그대로) | `""` = 없음 |
| `data/db.py` `_DSN_LINE` | `r"^\s*(?:export\s+)?KR_QUANT_DB\s*=..."` | `rf"^\s*(?:export\s+)?{re.escape(DSN_ENV)}\s*=..."` | import 시점(그대로) | — (패턴 문자열 동일) |
| `data/db.py` 상수 | `DSN_ENV = "KR_QUANT_DB"`, `ENV_FILE_ENV = "KQC_ENV_FILE"` | `DSN_ENV = config.DSN_ENV`, `ENV_FILE_ENV = config.ENV_FILE_ENV` | — | — |
| `data/store.py` `default_root` | `Path(os.environ.get(ROOT_ENV, "~/.kqc/data")).expanduser()` | `config.data_root()` (같은 식) | 호출마다 | `""` = 설정됨 → `Path(".")` |
| `data/store.py` 상수 | `ROOT_ENV = "KQC_DATA"` | `ROOT_ENV = config.DATA_ROOT_ENV` | — | — |
| `runtime/runindex.py` `_connect` | `dsn = os.environ.get("KR_QUANT_DB")`; `if not dsn:` | `dsn = config.db_dsn()`; `if not dsn:` | 호출마다 | `""` = 없음 → 색인 건너뜀 |
| `runtime/runindex.py` `sync` 메시지 | `"KR_QUANT_DB unset or psycopg missing — …"` | `f"{config.DSN_ENV} unset or psycopg missing — …"` | — | 같은 문자열 |
| `runtime/gitstate.py` `runs_root` | `os.environ.get("KQC_RUNS_ROOT") or str(repo_root)` | `config.runs_root_override() or str(repo_root)` (`get(name) or None`) | 호출마다 | `""` = 없음 → `repo_root`. `~` 확장 없음 |
| `research/sweep.py` `_default_n_jobs` | `int(os.environ.get("KQC_MAX_JOBS", _DEFAULT_MAX_JOBS))` | `max_jobs_cap(default=_DEFAULT_MAX_JOBS)` (`int(env.get(name, default))`) | 호출마다 | `""` → `ValueError`(그대로). `" 8 "`·`"1_000"` 은 `int()` 대로 받음 |
| `research/sweep.py` `run_sweep` | `Path(os.environ.get("KQC_CACHE", "~/.kqc/cache")).expanduser() / label` | `cache_root() / label` (같은 식) | 호출마다, 캐시가 켜지고 트리가 깨끗할 때만(그대로) | `""` = 설정됨 → `Path(".") / label` |
| `research/sweep.py` 상수 | `_DEFAULT_MAX_JOBS = 14` | `_DEFAULT_MAX_JOBS = DEFAULT_MAX_JOBS` | — | — |

`os` import 는 `_jit`·`db`·`runindex`·`gitstate` 에서 빠졌다(더 쓰지 않는다). `store`·`sweep` 은 `os.replace`·
`os.cpu_count` 등으로 계속 쓴다.

## 왜 pydantic 이 아닌가

- **새 런타임 의존성 금지.** 소비 레포 넷(scalp-it·daytrade-it·swing-it·Airflow 이미지)이 이 패키지를 정확히 핀해
  설치한다. pydantic(+ pydantic-core 바이너리 휠)을 기본 의존성에 넣으면 네 lock 이 모두 바뀌고, Airflow 이미지는
  재빌드 승인이 필요하다. 설정 일곱 개에 비해 비용이 크다.
- **해석을 바꾸면 안 된다.** pydantic 의 `BaseSettings` 는 자기 규칙으로 강제 변환한다. `"0"`·`"false"` 를 `False` 로
  읽고, 빈 문자열을 다르게 다루고, `.env` 를 자동으로 읽는다. 지금 계약은 "`"0"` 도 numba 를 끈다", "`""` 는
  `KQC_DATA` 에서 현재 디렉터리"처럼 표준 파이썬 식 그대로다. 같은 결과를 내려면 결국 검증기를 손으로 다 써야
  하고, 그러면 pydantic 을 쓰는 이유가 남지 않는다.
- **import 비용과 순환.** `_jit` 은 모든 커널 모듈보다 먼저 import 되고, numba 경로·폴백 경로가 같은 골든을 통과해야
  한다(CI 두 잡). 설정 모듈은 가볍고 의존성이 없어야 한다.
- `dataclasses`(frozen·slots)로 충분하다. 타입 힌트는 mypy 가 보고, 불변성은 `FrozenInstanceError` 가 지키고, 해석은
  접근자 함수 하나하나에 명시된다.

## 스키마 층

### 규칙: 서브패키지마다 `schemas.py` 하나

생산자 모듈 옆에 흩어 두지 않고, 서브패키지마다 `schemas.py` 를 하나 둔다(`execution`·`stats`·`runtime`·`risk`·`backtest`·`research/evolve`).

- **순환 import 가 생기지 않는다.** `schemas.py` 는 `typing`(과 `backtest` 만 `numpy.typing`)만 import 하는 말단 모듈이다. `runtime.runs` → `stats.trials`, `backtest.crosssectional` → `stats.metrics` 처럼 서브패키지끼리 이어진 경로에서도, 스키마를 가져오다가 새 순환이 생기지 않는다.
- **I/O 계약이 한 파일에 모인다.** 소비 레포가 order_log·TRIALS·RUNS 를 파싱할 때 "어떤 키를 기대해도 되나"를 그 서브패키지의 `schemas.py` 하나만 읽고 알 수 있다.
- **생산자 diff 가 작다.** 생산자에서 바뀌는 것은 반환 주석과 지역 변수 주석, import 한 줄뿐이다. dict 를 만드는 코드는 건드리지 않았다.
- **재노출.** 공개 API 를 이미 `__init__` 에서 다시 내보내는 서브패키지(6개 모두)는 스키마도 `__init__` 과 `__all__` 에 더했다. 최상위 `krx_quant_core/__init__.py` 는 건드리지 않았다.
- **`schemas.py` 에는 `from __future__ import annotations` 를 쓰지 않는다.** 주석이 문자열로 미뤄지면 `TypedDict` 가 `NotRequired`·`Required` 를 런타임에 못 읽는다. 그러면 `__required_keys__`·`__optional_keys__` 가 틀리게 나온다(파이썬 문서의 TypedDict 주의사항). 테스트가 이 두 속성으로 대조하므로 이 규칙이 필요하다. 나머지 모듈은 지금처럼 `from __future__ import annotations` 를 쓴다.
- **런타임 변환은 없다.** `TypedDict` 는 런타임에 평범한 `dict` 다. dataclass 로 바꾸지 않았고, 키·키 순서·값 타입·생성 방식은 하나도 달라지지 않았다.

### 스키마 표

| 스키마 | 생산자 | 파일로 남나 | 키 (`?` = `NotRequired`) |
|---|---|---|---|
| `execution.OrderBody` | `OrderIntent.body()` | HTTP 바디 | `dmst_stex_tp, stk_cd, ord_qty, ord_uv, trde_tp` |
| `execution.CancelBody` | `cancel_body()`·`OrderIntent.cancel_body()` | HTTP 바디 | `dmst_stex_tp, orig_ord_no, stk_cd, cncl_qty` |
| `execution.ModifyBody` | `modify_body()`·`OrderIntent.modify_body()` | HTTP 바디 | `dmst_stex_tp, orig_ord_no, stk_cd, mdfy_qty, mdfy_uv, mdfy_cond_uv?` |
| `execution.OrderRecord` | `OrderResult.to_record()` | (order_log 의 바탕) | `ts, side, code, name, qty, price, exchange, dry_run, submitted, blocked, blocked_reason, ord_no, return_code, return_msg?` |
| `execution.OrderLogRow` | `OrderManager._finish` → order_log | **예** (JSONL) | `OrderRecord` + `status` |
| `execution.FillLogRow` | `OrderManager._fill_row` | (아래 행의 바탕) | `ts, ord_no, code, side, qty, price, fill_ts` |
| `execution.FillEventRow` | `OrderManager.sync` (`foreign_fill`·`unmatched_fill`) | **예** | `FillLogRow` + `event, error?` |
| `execution.FailureLogRow` | `OrderManager._log_failure` (`holdings_failed`·`open_orders_failed`) | **예** | `ts, event, code, error` |
| `execution.PollFailedLogRow` | `OrderManager.sync` (`poll_fills_failed`) | **예** | `ts, event, error` |
| `execution.OrderLogLine` | (위 네 행의 합집합 별칭) | **예** | `OrderLogRow \| FillEventRow \| FailureLogRow \| PollFailedLogRow` |
| `execution.FillJournalRow` | `PositionBook._write_journal` | **예** (journal JSONL, 재시작 때 재생) | `ord_no, code, side, qty, price, ts` |
| `stats.TrialRow` | `record_trials` → `TRIALS.jsonl`, `read_trials` | **예** (`sort_keys`) | `fingerprint, config, note?` |
| `stats.THaircut` | `t_haircut` | 아니오 | `alpha, method, base_hurdle_t, adjusted_hurdle_t, haircut_multiple` |
| `stats.DeflatedSharpeReport` | `deflated_sharpe`·`deflated_sharpe_from_sample` | 아니오 | `n_trials, observed_sharpe, expected_max_sharpe_h0, deflated_sharpe, prob_sharpe_gt0, prob_deflated_sharpe, t_haircut` |
| `stats.PeriodSummary` | `summarize_periods` (`rank_tilt_backtest`·`staggered_tranche_backtest` 의 두 번째 반환값) | 아니오 | `n, sharpe, t_stat, mean_net, hit_rate, cum_net, avg_turnover, avg_win?, avg_loss?, payoff_ratio?, best?, worst?` (빈 기간표면 앞 7개만) |
| `stats.RegimeBucket` | `regime_buckets` 의 원소 | 아니오 | `start, mean, positive` |
| `stats.PairedBootstrapResult` | `paired_bootstrap` | 아니오 | `d_sharpe_ci, d_cagr_ci, prob_a_better_sharpe, n` |
| `stats.PairedDateBootstrapResult` | `paired_date_bootstrap` | 아니오 | `mean_diff, ci_low, ci_high, p_greater, n_dates` |
| `stats.TailRemoval` | `tail_removal` | 아니오 | `k, n, expectancy_full, expectancy_ex, cum_full, cum_ex` |
| `stats.WinConditional` | `win_conditional` | 아니오 | `win_rate, median_win, mean_win, max_win, median_loss` |
| `stats.FragilityReport` | `fragility_report` | 아니오 | `n, monster_share, max_loss_streak, tail_removal, median_trade, win_conditional` |
| `stats.RDist` | `rdist` | 아니오 | `n, expR, tail3, payoff` |
| `stats.FoldConsistency` | `fold_consistency` | 아니오 | `valid, bent, rows` (`rows` 는 plain dict 목록) |
| `runtime.RunStartRow` | `start_run` 의 `start` 행 | **예** (`RUNS.jsonl`, `sort_keys`) | `event, run_id, label, ts, host, repo, git_sha, dirty, config, fingerprint, data, seed, final, n_trials, versions, argv` |
| `runtime.RunEndRow` | `start_run` 의 `end` 행 | **예** | `event, run_id, label, ts, status, error, duration_s, result` |
| `runtime.DataSpecRow` | `asdict(DataSpec)` (start 행의 `data`) | **예** | `start, end, split` |
| `runtime.RunRecord` | `read_runs` 의 원소 (start·end 병합) | 읽기 결과 | `status`(필수) + 위 start 키(`event` 제외)·`started_at`·`error, duration_s, result, ended_at` (전부 선택) |
| `runtime.OOSDefinition` | `define_oos` → `OOS.json`, `read_oos` | **예** | `label, start, end, defined_at` |
| `runtime.PreregLock` | `lock_prereg` → `PREREG.lock` | **예** | `doc, sha256, locked_at, git_sha` |
| `runtime.FinalLock` | `oos.check(final=True)` → `FINAL.lock` | **예** | `run_id, ts, git_sha` |
| `risk.VarianceDecomposition` | `RiskModel.decompose` | 아니오 | `factor_var, specific_var, by_factor` |
| `risk.BiasStatistic` | `bias_statistic` | 아니오 | `mean, q05, q95, n` |
| `backtest.RankICRegime` | `rank_ic` 의 `regimes` 원소 | 아니오 | `start, end, ic_mean, nw_t` |
| `backtest.RankICResult` | `rank_ic` | 아니오 | `ic_mean, ic_nw_t, n_days, frac_positive, regimes, ic?, ic_dates?` (`return_series=True` 일 때만 뒤의 두 키) |
| `research.evolve.SeedSummary` | `summarize` | 아니오 | `mean, sd, n` |
| `research.evolve.PairedDiff` | `paired_diff` | 아니오 | `mean, se, n` |
| `research.evolve.RaceLogRow` | `race` → `RaceResult.log` 원소 | 아니오 | `sets, cand, leader, mean, se, n, out` |

이벤트 이름은 `Literal` 로 적었다(`FillEventRow.event`·`FailureLogRow.event`·`PollFailedLogRow.event`·`RunStartRow.event`·`RunEndRow.event`·`RunEndRow.status`). 새 이벤트를 내려면 스키마에 먼저 적어야 테스트가 통과한다.

### 이름 붙인 상수

전부 모듈 수준 `_UPPER_CASE` 다. 값은 원래 리터럴과 같은 값·같은 타입(int 는 int, float 는 float)이고, 산식 모양은 그대로다. 공개 API 를 늘리지 않으려고 `_` 를 붙였다.

| 파일:줄 | 이름 | 값 | 뜻 | 대신한 자리 |
|---|---|---|---|---|
| `stats/metrics.py:48` | `_TRADING_DAYS_PER_YEAR` | `252` | 연 거래일 수 | `summarize_periods` 의 `252 / horizon` |
| `stats/metrics.py:50` | `_DEGENERATE_STD` | `1e-12` | 이보다 작은 std 는 퇴화(Sharpe 정의 안 됨) | `ann_sharpe`, `paired_bootstrap` ×2 |
| `stats/metrics.py:52` | `_DEFAULT_N_BOOT` | `2000` | 부트스트랩 기본 재표본 횟수 | `paired_bootstrap`·`paired_date_bootstrap` 기본값 |
| `stats/metrics.py:54` | `_CI_LO_PCT` | `2.5` | 95% CI 아래 분위(%) | `paired_bootstrap` ×2, `paired_date_bootstrap` |
| `stats/metrics.py:55` | `_CI_HI_PCT` | `97.5` | 95% CI 위 분위(%) | 같은 세 자리 |
| `stats/metrics.py:57` | `_BOOT_CHUNK_ELEMS` | `1 << 22` | 부트스트랩 한 덩어리의 원소 수 상한(~32MB, 숫자엔 영향 없음) | `paired_bootstrap` 의 `step` |
| `stats/sharpe.py:51` | `_DEGENERATE_STD` | `1e-12` | 위와 같은 문턱(`metrics` 를 import 하지 않으려고 따로 둔다) | `deflated_sharpe_from_sample` |
| `stats/fragility.py:31` | `_DEFAULT_TOP_K` | `5` | "괴물"·꼬리로 보는 상위 승자 수 | `monster_share`·`tail_removal`·`fragility_report`(×2) 기본값 |
| `stats/cv.py:50` | `_TAIL_R` | `3.0` | `tail3` 의 꼬리 문턱(R ≥ 3) | `rdist` |
| `stats/cv.py:52` | `_DEFAULT_MIN_TRAIN` | `40` | θ 를 배울 TRAIN 최소 표본 수 | `fold_slices`·`fold_consistency` 기본값 |
| `stats/trials.py:41` | `_FINGERPRINT_HEX` | `16` | config 지문 길이(sha1 16진 앞자리) — 쌓인 원장과 맞물린다 | `config_fingerprint` |
| `backtest/ledger.py:42` | `_TRADING_DAYS_PER_YEAR` | `252` | Sharpe/Sortino 연환산 거래일 수(daytrade-it 산식) | `performance_metrics` 의 `252` ×4 |
| `backtest/ledger.py:44` | `_DAYS_PER_YEAR` | `365.25` | 연환산 수익률의 달력일 1년 | `performance_metrics` |
| `backtest/crosssectional.py:28` | `_DEFAULT_START_INDEX` | `130` | 첫 리밸런스·IC 날짜 열(swing-it 연구 수치) | 세 함수 기본값 |
| `backtest/crosssectional.py:30` | `_DEFAULT_ADV_WINDOW` | `20` | ADV 창 길이(거래일) | 세 함수 기본값 |
| `backtest/crosssectional.py:32` | `_MIN_IC_NAMES` | `20` | 그날 IC 를 계산할 최소 적격 종목 수 | `rank_ic` 루프 |
| `risk/factor_model.py:48` | `_DEFAULT_N_GROUPS` | `10` | 특이분산 사전값의 사이즈 분위 그룹 수 | `specific_var`·`specific_var_history`·`build_risk_model` 기본값 |
| `risk/factor_model.py:50` | `_DEFAULT_SPEC_SHRINK` | `0.3` | 특이분산을 그룹 사전값 쪽으로 당기는 수축 비율 | 같은 세 함수 기본값 |
| `risk/factor_model.py:52` | `_BIAS_Q_LO` | `0.05` | 바이어스 분포의 아래 분위 | `bias_statistic` |
| `risk/factor_model.py:53` | `_BIAS_Q_HI` | `0.95` | 바이어스 분포의 위 분위 | `bias_statistic` |

이름을 붙이지 않은 것:
- `backtest/crosssectional.py` 의 `horizon / 252.0`(대차비용 연환산). 리터럴 타입이 float 라서 int 상수와 "같은 리터럴"이 아니다. 숫자는 비트 단위로 같지만 계약 문구를 글자 그대로 지키려고 남겼다.
- 호가단위·가격제한 표와 `1e-9` 보정(`market/limits.py`). 정본이 `kiwoom-client` 에 있고, 모듈 주석이 리터럴을 바꾸지 말라고 적어 둔 자리다.
- 이미 이름이 있는 것(`PPY`, `EPS`, `_EPS`, `_EULER_MASCHERONI`, `_MAD_TO_SD`, `LEDGER_NAME`, `DEFAULT_HORIZONS`).
- 한 번만 쓰이고 뜻이 인자 이름에 다 드러나는 기본값(`race` 의 `k=3.0`·`min_sets=5`, `distinguish` 의 `k=2.0`, `t_haircut` 의 `alpha=0.05` 등). `race` 기본값의 근거는 이미 docstring 의 모의 결과에 적혀 있다.

### 일부러 plain dict 로 남긴 것

- **키가 입력에 따라 달라지는 dict**: `stats.trials` 의 `config`, `start_run` 의 `config`·`result`, `RaceResult.scores`, `EvoLedger.register` 가 적는 config(`**extra` 가 섞인다), `research.evolve.provenance`(설치된 패키지 이름이 키이고, `git_error` 같은 키는 조건부다), `runs._versions`, `optim.curve`(`dict[int, float]`).
- **`RaceResult.params`**: `race` 가 만들 때는 키가 정해져 있다(`candidates, seed_offsets, k, min_sets, max_sets`). 그래도 필드 기본값이 `{}` 이고, 레이싱 등록 줄의 config 안에 섞여 원장에 들어간다. 그래서 이번에는 타입을 붙이지 않았다. 후속 후보다.
- **열 이름이 키인 배열 묶음**: `data.daily`·`data.intraday`·`data.risk_inputs.style_panels`·`backtest.lob.features*` 의 `dict[str, NDArray]`. 키가 데이터셋 스펙이나 요청한 열에서 온다.
- **입력 행을 그대로 돌려주는 것**: `stats.selection.argmax_first`·`eligible_rows`, `SelectionBiasReport.selected`. 이미 dataclass 인 `SelectionBiasReport`·`PerformanceMetrics`·`nightly` 결과는 그대로 둔다.
- **상태마다 키가 다른 폴드 상세**: `fold_consistency` 의 `rows`, `walk_forward` 의 레코드. `Fold` 객체와 호출자 `params` 가 섞여 있고 파일로 남지 않는다.
- **내부 헬퍼**: `kiwoom_broker._read`, `stats.ic._ic_series`, `drift._one`, `lob.ceiling._stats`. 공개 표면이 아니고 결과는 DataFrame 으로 나간다.

### 테스트 전략 (`tests/test_schemas.py`)

- **생산자를 실제로 돌린다.** 스키마마다 작은 입력으로 생산자를 호출한다. 파일에 쓰는 생산자는 그 파일을 다시 읽은 줄로 대조한다. 예: `PaperBroker` + `OrderManager(order_log=tmp_path/…)` 로 order_log 를 쓰고 JSONL 을 읽는다. `record_trial` 다음 `read_trials`. `start_run` 다음 `RUNS.jsonl`·`read_runs`. `define_oos`·`lock_prereg`·`check(final=True)` 다음 세 잠금 파일.
- **키 집합 대조(`_check`).** 넘긴 모든 줄에 공통인 키는 `__required_keys__` 와 같아야 한다. 어느 줄에든 나온 키의 합은 `__required_keys__ ∪ __optional_keys__` 와 같아야 한다. 선택 키가 있는 스키마는 그 키가 실리는 분기와 안 실리는 분기를 둘 다 돌린다. 예: `return_msg` 유무, `cond_price` 유무, 빈 기간표, `return_series`, 표본 부족 분기.
- **키 순서.** `sort_keys` 로 쓰지 않는 생산자(order_log·journal·메모리 반환값)는 키 순서도 선언 순서와 같은지 본다.
- **이벤트 이름.** order_log 에 나온 `event` 값의 집합이 세 스키마 `Literal` 의 합집합과 같아야 한다. `OrderLogLine` 의 구성원도 고정한다.
- **중첩 dict.** `DeflatedSharpeReport.t_haircut`, `FragilityReport.tail_removal`·`win_conditional`, `RunStartRow.data`, `RankICResult.regimes` 도 각자의 스키마로 대조한다.
- 기존 픽스처를 따랐다(`test_oms.py` 의 가드 설정·고정 시계, `test_runs.py` 의 simnode·git 레포 준비). 이 테스트는 작성만 했고 아직 돌려 보지 않았다. CI 에서 처음 돈다.

## 호환성(수치 동일성·이름 보존)

- **수치·경로 동일.** 모든 접근자는 예전 식을 그대로 옮겼다. 해석 결과(`bool`·`str | None`·`Path`·`int`)와 예외
  (`ValueError`·`RuntimeError`) 모두 같다. 백테스트·스윕 숫자에 닿는 값은 `KQC_MAX_JOBS`(병렬 수 — 결과는 병렬 수와
  무관하다 — `tests/research/test_sweep.py::test_run_sweep_n_jobs_1_and_2_produce_same_frame`)와 `KQC_CACHE`(캐시
  위치)뿐이다.
- **이름 보존.** `db.DSN_ENV`·`db.ENV_FILE_ENV`·`store.ROOT_ENV`·`sweep._DEFAULT_MAX_JOBS` 는 그대로 있고 값도 같다.
  이제 `config` 의 상수를 가리키는 별칭이다. 환경 변수 이름은 하나도 바뀌지 않았다.
- **읽는 시점 보존.** `_jit` 만 import 시점, 나머지는 예전과 같은 호출 안에서 같은 순서로 읽는다.
- **예외 메시지 보존.** `resolve_dsn`·`runindex.sync`·`_jit` 의 메시지는 f-string 으로 바꿨지만 만들어지는 문자열이
  같다. 테스트가 문자열을 그대로 대조한다.
- **알려진 차이 하나.** 예전에는 `db.DSN_ENV`·`store.ROOT_ENV` 같은 **모듈 별칭**을 런타임에 바꾸면(예:
  `monkeypatch.setattr(store, "ROOT_ENV", "X")`) 읽는 변수 이름까지 바뀌었다. 이제 읽기는 `config` 의 상수를 쓰므로
  별칭을 바꿔도 읽는 이름은 바뀌지 않는다. 코어 테스트에는 그런 곳이 없다(이 PR 시점 `grep`). 소비 레포는
  릴리스 전 핀 올림 PR 에서 확인한다. `sweep._DEFAULT_MAX_JOBS` 는 호출 때 넘기므로 예전처럼 바꾸면 따라간다.

## 테스트

`tests/test_config.py`

- 이름·기본값이 예전 리터럴과 같다. 모듈 별칭(`db.DSN_ENV` 등)이 남아 있고, `_DSN_LINE.pattern` 이 예전 정규식
  문자열과 같다.
- 설정이 없을 때의 기본값을 접근자와 호출부(`store.default_root`·`gitstate.runs_root`·`runindex._connect`) 양쪽에서 본다.
- 호출마다 읽는다: 같은 테스트 안에서 값을 두 번 바꾸고 두 번 다 반영되는지 본다. `~` 는 부를 때의 `HOME` 으로 확장한다.
- 빈 문자열 의미를 설정마다 고정한다(위 표의 마지막 열).
- `KQC_MAX_JOBS` 는 `int()` 와 같다: `" 8 "`·`"1_000"` 을 받고 `"abc"`·`"1.5"`·`""` 는 `ValueError`.
  `sweep._DEFAULT_MAX_JOBS` 를 바꾸면 따라간다.
- 오류 메시지(`resolve_dsn`·`runindex.sync`)가 그대로다.
- `CoreSettings.from_env({})` = 기본값. 명시한 매핑은 프로세스 환경을 무시한다. `from_env()` 는 부를 때마다 새로
  읽는다. frozen·slots·필드 순서를 확인한다.
- `_jit` 은 import 시점에 읽는다: 새 프로세스에서 `"0"` 이면 `HAVE_NUMBA` 가 `False`, `""` 이면 변수가 없을 때와 같다.
- **가드**(같은 종류의 문제가 다시 생기지 않게):
  - `src/krx_quant_core/**/*.py` 를 AST 로 훑어 `os.environ`·`getenv`·`putenv`·`unsetenv`(그리고 `from os import ...`)를
    가리키는 모듈이 `config.py` 와 허용 목록(`research/evolve/pool.py`·`runtime/nightly.py`, 이유를 함께 적는다) 밖에
    있으면 실패한다. "설정 이름을 읽는 곳"보다 넓게 "환경에 손대는 곳" 전부를 막는다. `os.environ.get(DSN_ENV)`
    처럼 상수로 읽는 경우는 리터럴 검사로는 못 잡기 때문이다.
  - 설정 이름 문자열 리터럴(`"KR_QUANT_DB"` 등)이 `config.py` 밖에 다시 적히면 실패한다(`runindex` 같은 중복).
    예외는 `runtime/cli.py` 의 `_ENV_KEYS` 하나다(셸이 읽는 이름 목록).
  - `config.py` 는 표준 라이브러리만 import 한다.

## 남은 과제

- `runtime/cli.py` `_ENV_KEYS` 의 `"KR_QUANT_DB"` 를 `config.DSN_ENV` 로 바꿀지 — 동작은 같지만 이 PR 의 담당 파일이
  아니어서 남겼다. 바꾸면 가드의 `NAME_LITERAL_ALLOWLIST` 에서 `runtime/cli.py` 를 뺀다.
- `kqc` CLI 에 "지금 설정" 출력(`CoreSettings.from_env()` 를 표로) 서브커맨드를 둘지.
- `KQC_RUNS_ROOT` 의 `~` 미확장, `KQC_MAX_JOBS` 의 공백 허용처럼 지금 계약에 남은 어색한 점은 고치려면 새 옵션으로
  낸다(기본값 그대로).
- `krx_quant_core/__init__.py` 에서 `config` 를 재수출할지는 공개 API 결정이라 따로 정한다.
