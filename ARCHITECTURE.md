# krx-quant-core 아키텍처

코드(`src/krx_quant_core`, v0.10.1 기준)에서 직접 읽어 정리한 구조 문서다. 사용법·실측 근거·안전 규칙 상세는
[`docs/guide.md`](docs/guide.md), 모듈 소개는 [`README.md`](README.md), 설계 배경은 `docs/superpowers/specs/` 에 있다.

## 1. 요약과 위치

**한 줄 요약:** KRX(KOSPI·KOSDAQ) 퀀트 시스템이 공유하는 시장 규칙·비용·주문 가드·실행 계층·백테스트 부품·데이터 층·검증 통계·
탐색 엔진·실행 기록 인프라를 한 패키지에 둔다. 전략 코드는 두지 않는다.

```
             ┌─────────────────────────── krx-quant-core (이 레포) ───────────────────────────┐
             │ market · costs · execution · risk · backtest(+lob) · data · stats · portfolio   │
             │ research(sweep/optuna/evolve) · runtime(kqc CLI)                                │
             └───────────────┬─────────────────────────────────────────────────────────────────┘
   필수 의존: kiwoom-client>=0.4.0,<0.8 (호가단위 표 정본) · numpy · pandas
                             │  PyPI 에서 정확히 핀 (krx-quant-core==X.Y.Z)
        ┌────────────────────┼─────────────────────┬──────────────────────────────┐
     scalp-it            daytrade-it            swing-it              quant-airflow 이미지
  (스캘핑, 실주문)     (데이트레이딩, 실주문)   (스윙 리서치)       (docker/requirements.txt)
```

소비 레포에 영향이 가는 길은 릴리스 하나뿐이다. main 머지만으로는 아무것도 바뀌지 않는다.

```
기능 PR 머지 ─▶ 버전 올림 커밋(pyproject version · __init__.__version__ · README 설치 줄 · uv.lock)
            ─▶ scripts/check_release.py (적힌 곳 모두 대조, CI release-check 잡과 같은 검사)
            ─▶ git tag -a vX.Y.Z (main 위) ─▶ publish.yml
                   verify: 태그가 origin/main 조상인가 · check_release.py --tag · pytest × {[dev,fast,portfolio,opt], [dev]}
                   build: 빌드·sdist 허용 목록 확인 → publish: PyPI 업로드 (되돌릴 수 없음)
            ─▶ 소비 레포마다 핀 + uv lock PR ─▶ `kqc pins` green
```

## 2. 디렉토리 구조

```
src/krx_quant_core/
├── __init__.py          __version__ 만 둔다(하위 패키지를 올리지 않는다)
├── config.py            환경 변수 이름·기본값·접근자, CoreSettings (설정 환경 변수는 여기서만 읽는다)
├── _jit.py              njit(numba 있으면 cache=True·error_model="numpy"·nogil) / 없으면 원함수, div, HAVE_NUMBA
├── market/              시장 규칙 — 내부 의존 없음(kiwoom_client 만)
│   ├── codes.py         Market, normalize_code, is_valid_code
│   ├── ticks.py         tick_size·round_to_tick·shift_ticks(Decimal), tick_size_int·ticks_in_float, tick_size_array, ETF_TICK_BANDS
│   ├── limits.py        limit_up_price, limit_down_price, near_limit_up, LIMIT_RATE
│   ├── session.py       KST, now_kst, REGULAR_OPEN/CLOSE, in_regular_session, past_cutoff
│   └── calendar.py      TradingCalendar, align_to_trading_days
├── costs/
│   ├── tax.py           TAX_SCHEDULE, tax_rate(date, market), sell_tax_rate
│   ├── model.py         KoreanCostModel(Decimal, cost_of_trade), CostModelConfig, round_trip_cost(float)
│   └── impact.py        sqrt_impact_bp, participation, trade_cost_bp
├── execution/           실주문 경로 — HTTP 는 kiwoom_broker 하나에만
│   ├── orders.py        OrderIntent, OrderResult, OrderBlocked, cancel_body, modify_body
│   ├── kiwoom_spec.py   REST 경로·api-id 상수, validate_order_body, strip_sign
│   ├── events.py        Fill, Holding, OpenOrder, OrderStatus, normalize_ord_no
│   ├── broker.py        Broker(Protocol): submit·cancel·open_orders·holdings·poll_fills
│   ├── paper.py         PaperBroker (backtest.fills 로 지정가 체결 판정)
│   ├── kiwoom_broker.py KiwoomBroker(api, dry_run=True, fills_verified=False)
│   ├── guards.py        OrderGuard, OrderGuardConfig, evaluate_order, count_limit_reason, holdings_block_reason
│   ├── book.py          PositionBook (평단·실현손익, journal 로 복원)
│   ├── oms.py           OrderManager(buy·sell·cancel·sync·reconcile), InstanceLock, AlreadyRunning
│   ├── oms_state.py     OrderManager 재시작 복원 상태 파일(옵트인 state_path) — 검증·원자적 쓰기
│   └── engine.py        EngineCore, Strategy(Protocol), StrategyContext, Quote/Trade/Bar 이벤트
├── risk/
│   ├── disclosure.py    classify_disclosure_severity, RiskGate, RiskGateConfig, DisclosureSeverity
│   ├── dart_db.py       DartDisclosureDB(sqlite dart.db, fail-closed), DisclosureDataUnavailable
│   ├── killswitch.py    KillSwitch, KillSwitchConfig (시계 없는 일일 상태기계)
│   ├── factor_model.py  build_risk_model, RiskModel, factor_returns, ewma_cov, bias_statistic …
│   └── attribution.py   factor_attribution (risk/__init__ 에서 다시 내보내지 않음)
├── backtest/            부품만 — 이벤트 루프는 소비 레포 몫(replay 제외)
│   ├── fills.py         limit_buy_filled, limit_sell_filled, FillBasis("through"/"touch")
│   ├── orderbook.py     sweep_vwap, roundtrip_bp, liquidity_size_multiplier
│   ├── ledger.py        Trade, TradeResult, apply_costs, performance_metrics
│   ├── panels.py        forward_returns, adv_panel, panel_pivot, lookup_panel
│   ├── crosssectional.py rank_tilt_backtest, staggered_tranche_backtest, rank_ic
│   ├── drift.py         drift_summary, intraday_overnight, rank_buckets
│   ├── ticktime.py      trailing_sums, forward_max_last (njit, __init__ 미노출)
│   ├── replay.py        run_replay, merge_events, ReplayResult (__init__ 미노출 — 순환 회피)
│   └── lob/             초 격자 호가 리플레이(직접 import, backtest 가 올리지 않음)
│       ├── grid.py      aggregate_seconds, build_second_grid
│       ├── features.py / features_v2.py  compute_features(_v2), SecondFeatureStream(V2), forward_labels
│       ├── book.py      build_book_grid, build_level_trades
│       ├── queue.py     simulate_limit_orders, QueueModel
│       ├── sim.py       simulate_exits (costs.round_trip_cost 사용)
│       ├── control.py   random_entry_control, DecisionBook
│       ├── ceiling.py   ceiling_table, oracle_long/short, maker_pessimistic
│       ├── ticks.py     TickTable, stock_tick_table, etf_tick_table
│       └── _jit.py, _window.py   (호환 재수출, forward_extreme)
├── data/                공용 DB → 열 단위 mmap 캐시 (옵트인)
│   ├── db.py            resolve_dsn, connect, fetch_frame(COPY→CSV), sql_literal, code_list
│   ├── store.py         ColumnStore, default_root
│   ├── intraday.py      load_ticks, load_quotes, load_minute_bars, load_day, CodeDay(CSR), DatasetSpec
│   ├── daily.py         load_daily_bars, daily_panel, DailyPanel, base_price, regular_session_bars, trading_calendar
│   └── risk_inputs.py   load_risk_inputs, RiskInputs, style_panels (data/__init__ 미노출)
├── stats/               순수 함수(numpy/pandas) — 숫자만 반환
│   ├── sharpe.py        deflated_sharpe(_from_sample), probabilistic_sharpe, t_haircut, bootstrap_mean_ci
│   ├── metrics.py       ann_sharpe, cagr, max_drawdown, newey_west_t, paired_bootstrap, summarize_periods
│   ├── cv.py            walk_forward, purge_embargo, rolling_folds, fold_selection_deltas, fold_consistency(폐기 예정), oos_fixed
│   ├── fragility.py     fragility_report, tail_removal, monster_share
│   ├── selection.py     selection_bias_report, expected_max_of_m
│   ├── matched_null.py  matched_control, matched_alpha, cluster_bootstrap_ci
│   ├── ic.py            ic_decay, rolling_ic, signal_turnover
│   └── trials.py        record_trial(s), count_trials, config_fingerprint (TRIALS.jsonl)
├── portfolio/optimize.py  optimize(alpha, model, w_prev, …), Constraints, CostParams, OptResult (cvxpy 지연 import)
├── research/
│   ├── sweep.py         grid, run_sweep, SweepResult
│   ├── optuna.py        optuna_search
│   └── evolve/          space(Space·Real·Choice·Ordinal) · optim(bipop, FastCMAwM, BACKENDS)
│                        protocol(EvoLedger·race·Seal·provenance) · pool(EvoPool) · kernels(block_boot·h32 …)
└── runtime/
    ├── host.py          BACKTEST_HOST="simnode", require_backtest_host, require_host
    ├── gitstate.py      git_head, git_dirty, runs_root, label_dir, resolve_trials_dir, validate_label
    ├── runs.py          start_run(컨텍스트 매니저), Run.log_result, DataSpec, read_runs
    ├── oos.py           define_oos, lock_prereg, check, OOSLocked, RunRefused, OOSUndefinedWarning
    ├── runindex.py      upsert, sync (Postgres kqc_runs 색인, 실패 허용)
    ├── nightly.py       load_jobs, run_nightly, read_status, augmented_path
    ├── pins.py          read_pins, format_table, Pin
    └── cli.py           kqc 진입점(main)
scripts/   check_release.py(릴리스 대조·sdist 허용 목록) · validate_risk_model.py(위험모델 실데이터 바이어스 검증, [db])
           make_hero.py · make_social.py · hero_style.py (README 이미지 생성)
tests/     src 하위 패키지와 같은 트리(market·costs·execution·risk·backtest(/lob)·data·stats·portfolio·research·runtime)
           + test_release_consistency · test_readme_quickstart · test_vectorize_parity · test_social_preview
           골든: tests/backtest/lob/_lob_golden*.py, 키움 스펙 대조본: tests/execution/data/kiwoom_order_spec_c7a3d25.json
docs/      guide.md(+en) · superpowers/specs · superpowers/plans · diagrams(archify JSON 원본 + HTML) · images
```

## 3. 데이터 흐름

### (a) 리서치·백테스트

```
Postgres kr_quant (KR_QUANT_DB)
  │ data.db.connect → fetch_frame: COPY (SELECT …) TO STDOUT (FORMAT csv) → pandas C 파서
  ▼
data.store.ColumnStore  ~/.kqc/data/<dataset>/v<ver>/<key>/<col>.npy (+meta.json), 읽기는 np.load(mmap_mode="r")
  ├─ data.intraday.load_ticks / load_quotes / load_minute_bars ─▶ CodeDay(codes·ptr·cols CSR)   [닫힌 날만 캐시]
  ├─ data.daily.load_daily_bars(session="all"|"regular") ─▶ daily_panel ─▶ DailyPanel           [연도 키 + 지문]
  │    base_price(정규장 기준가 복원) ─▶ market.limit_up_price / limit_down_price
  ├─ data.daily.trading_calendar ─▶ market.TradingCalendar
  └─ data.risk_inputs.load_risk_inputs ─▶ RiskInputs ─▶ style_panels
           ─▶ risk.factor_model.build_risk_model ─▶ RiskModel ─▶ portfolio.optimize(alpha, model, w_prev)
                                                              └▶ risk.attribution.factor_attribution
  ▼
특징·패널
  ├─ backtest.panels.forward_returns / adv_panel
  └─ backtest.lob.build_second_grid(aggregate_seconds → compute_features[_v2]) · build_book_grid
  ▼
엔진(부품)
  ├─ 횡단면: backtest.crosssectional.rank_tilt_backtest / staggered_tranche_backtest / rank_ic
  ├─ 트레이드 원장: backtest.ledger.Trade → apply_costs(cost_fn) → performance_metrics
  ├─ 이벤트 리플레이: backtest.replay.run_replay(strategy, merge_events(...))  ← (b)와 같은 OrderManager·EngineCore
  └─ 초 격자: backtest.lob.simulate_exits · simulate_limit_orders · random_entry_control · ceiling_table
  ▼
비용   costs.tax.tax_rate(date, market) → costs.model.round_trip_cost / KoreanCostModel.cost_of_trade
       costs.impact.sqrt_impact_bp·trade_cost_bp (portfolio·크기 의존)  ·  backtest.orderbook.sweep_vwap·roundtrip_bp
  ▼
통계   stats.deflated_sharpe(N = stats.trials.count_trials) · probabilistic_sharpe · walk_forward / purge_embargo
       fragility_report · selection_bias_report · matched_alpha · ic_decay   (숫자만, 합격선은 소비 레포 사전등록)
  ▼
탐색   research.run_sweep(objective, grid(...)) / optuna_search / evolve.bipop(evaluate, Space) + EvoPool
       └─ 전부 runtime.start_run 한 번으로 감싸고, 시도한 모든 config 를 TRIALS.jsonl 에 기록
```

### (b) 실매매

```
소비 레포 전략(Strategy.on_event)  ◀── 웹소켓 시세 → execution.engine.EngineCore.feed(Quote|Trade|Bar)
  │ ctx.oms.buy(code, qty, price, ref_price=…) / ctx.oms.sell(…)
  ▼
execution.oms.OrderManager
  매수: KillSwitch.check(오늘) → OrderGuard.reason(intent, ref_price) → [preorder_holdings_check] → broker.submit
  매도: 킬·가드로 막지 않음(1주 미만·가용 보유 초과·0 이하 지정가만 차단, guard_sells=True 면 예외)
  결과: OrderResult / ManagedResult, order_log(jsonl), 예외·rc 없음 → OrderStatus.UNKNOWN(재시도 금지)
  ▼
Broker(Protocol)
  ├─ execution.paper.PaperBroker      on_quote → backtest.fills.limit_*_filled(through/touch)
  └─ execution.kiwoom_broker.KiwoomBroker(api)   validate_order_body(api_id, body) → api.order.buy_order / sell_order
                                                 dry_run=True 기본(실주문 안 함)
  ▼
체결  OrderManager.sync() ← broker.poll_fills()   (KiwoomBroker 는 fills_verified=False 면 [] — ka10076 미검증)
      own_orders 만 반영(공유 계좌) · 나머지는 foreign_fills · 장부 적용 실패는 unmatched_fills
  ▼
PositionBook.apply(fill) → 실현손익 → KillSwitch.record_realized(분할 조각) / record_trade(포지션 종료)
  ▼
risk.killswitch.KillSwitch  이익반납 → 정지 파일 → 연속손절 → 일일손실 순, 그날 내내 유지
보조: InstanceLock(flock 단일 인스턴스) · OrderManager.reconcile()(보고만) · risk.DartDisclosureDB / RiskGate(진입 게이트, 소비 레포가 호출)
```

### (c) 런타임 — `kqc` CLI (`[project.scripts] kqc = krx_quant_core.runtime.cli:main`)

```
kqc run <repo> [--ref] -- <cmd>   local_ref_check(깨끗함·origin 에 있음) → remote_script(repo, sha, cmd)
                                  simnode 면 bash -s, 아니면 ssh simnode-local bash -s
                                  → ~/.kqc/wt/<repo>-<sha12> worktree, uv sync --frozen,
                                    quant-airflow/.env 에서 KR_QUANT_DB·DART_API_KEY 만 주입,
                                    KQC_RUNS_ROOT=~/git/<repo>, 로그 ~/.kqc/logs/
kqc runs ls <label>               runs.read_runs → RUNS.jsonl 출력
kqc runs sync <repo_root>         runindex.sync → Postgres kqc_runs 재적재
kqc oos define <label> --start --end   oos.define_oos → OOS.json (한 번만)
kqc prereg lock <label> <doc>     oos.lock_prereg → PREREG.lock (문서 sha256)
kqc nightly <repo_root>           nightly.run_nightly: require_backtest_host → research/nightly.toml job 별
                                  프로세스 그룹·timeout → ~/.kqc/nightly/<date>/<repo>-<job>.log, <repo>.json
kqc nightly status [--days]       nightly.read_status → 레포×job 표, 최근 실패 있으면 exit 1
kqc pins [repos…] [--root ~/git]  pins.read_pins → format_table, 뒤처진 레포 있으면 exit 1

라이브러리 경로: runtime.start_run(label, config, repo_root, data=DataSpec(...))
  게이트: require_backtest_host → git_dirty(allow_dirty) → oos.check(final) — 하나라도 걸리면 RunRefused, 파일 안 씀
  기록: <runs_root>/<label>/RUNS.jsonl (start·end) + TRIALS.jsonl, runindex.upsert(실패해도 진행)
  final=True: PREREG.lock 대조 후 FINAL.lock 생성 — label 당 한 번
```

## 4. 의존성 그래프

`from krx_quant_core…` / 상대 import 를 grep 해 얻은 모듈 간 간선이다(`__init__` 재수출 제외).

```
L0  _jit                    market ──▶ kiwoom_client.tick_size
     ▲                        ▲
L1  costs ─────────────────▶ market(codes·session·ticks)          stats (metrics·sharpe·cv … 내부만)
    data  ─────────────────▶ market(calendar·session·ticks)          ▲   │ ic._ic_series 안에서 지연 import
                                                                      │   ▼
L2  backtest.{crosssectional, drift} ─────────────────────────────────┘  backtest.crosssectional
    backtest.{fills, orderbook, ledger, panels}  (내부 의존 없음)        backtest.ticktime ─▶ _jit
    backtest.lob ─▶ _jit, market.ticks, costs.model                     risk.dart_db ─▶ market.session, risk.disclosure
    risk.{killswitch, factor_model, attribution, disclosure} (내부 의존 없음)
    portfolio.optimize ─▶ costs.impact
L3  execution ─▶ market(codes·session), costs.model(book), risk.killswitch(oms), backtest.fills(paper)
L4  backtest.replay ─▶ execution.*, costs.model, risk.killswitch, market.session, backtest.fills
    runtime ─▶ market.session, stats.trials(runs), krx_quant_core.__version__(pins)
L5  research.sweep/optuna ─▶ runtime.{runs, gitstate}, stats.{sharpe, trials}
    research.evolve ─▶ _jit, runtime.gitstate, stats.trials, research.sweep._default_n_jobs(비공개 함수)
```

**관찰된 층 규칙**

- `market` 은 내부 의존이 없고 외부는 `kiwoom_client` 뿐이다. 호가단위 표를 다시 정의하지 않는다.
- `stats` 는 DB·브로커·시계를 모른다. 유일한 바깥 참조는 `stats.ic` 가 함수 안에서 `backtest.crosssectional.rank_ic` 를 부르는 것.
- `risk`·`portfolio` 는 서로 import 하지 않는다. `optimize` 는 `X·F·D·names` 속성만 보는 덕 타이핑이다.
- 실계좌 호출은 `execution.kiwoom_broker` 에만 있고, 그마저 주입된 `kiwoom_client.KiwoomAPI` 호환 객체를 거친다(HTTP 라이브러리 import 없음).
- 선택 의존성(numba·psycopg·optuna·cmaes·cvxpy)은 지연 import 다. 패키지 import 는 이것들 없이 된다.

**순환**

| 순환 | 경로 | 처리 |
|---|---|---|
| `execution` ↔ `backtest` | `execution.paper → backtest.fills`, `backtest.replay → execution.*` | `backtest/__init__` 이 `replay` 를 재수출하지 않는다. `from krx_quant_core.backtest.replay import run_replay` 로 직접 부른다 |
| `stats` ↔ `backtest` | `backtest.crosssectional/drift → stats.metrics`, `stats.ic → backtest.crosssectional` | `stats.ic` 쪽 import 를 함수 안으로 미뤘다 |
| `research.evolve` → `research.sweep` | `pool` 이 비공개 `_default_n_jobs` 사용 | 순환은 아니지만 비공개 API 결합 |

## 5. 외부 연동 명세

### 5.1 키움 REST (`execution.kiwoom_spec`, `execution.kiwoom_broker`)

베이스 상수 `KIWOOM_BASE = https://api.kiwoom.com`, `KIWOOM_MOCK_BASE = https://mockapi.kiwoom.com`. 실제 HTTP 는 `kiwoom_client` 가 한다.

| api-id | 경로 상수 | 용도 | 코어 호출(주입된 api 객체) | 상태(코드 주석 기준) |
|---|---|---|---|---|
| `kt10000` | `ORDER_PATH` `/api/dostk/ordr` | 현금 매수 | `api.order.buy_order(**body)` | 실주문 확인 |
| `kt10001` | 〃 | 현금 매도 | `api.order.sell_order(**body)` | 실주문 확인 |
| `kt10002` | 〃 | 정정 | `modify_body()` 만 제공, 브로커 메서드 없음 | 공식 스펙 기준, 실주문 미확인 |
| `kt10003` | 〃 | 취소 `{dmst_stex_tp, orig_ord_no, stk_cd, cncl_qty}` | `api.order.cancel_order(**body)` | 코드 주석은 "실주문 미확인"이나 2026-11-16 실주문 취소 스모크(rc=0, 미체결 0건)로 필드명 확인 — 주석 갱신 필요 |
| `kt00018` | `ACCOUNT_PATH` `/api/dostk/acnt` | 계좌평가잔고 `{qry_tp:"1", dmst_stex_tp:"KRX"}` | `api.account.evaluation_balance_detail` | 일부 필드 미검증 |
| `ka10075` | 〃 | 미체결 `{all_stk_tp, trde_tp, stex_tp}="0"` | `api.account.unfilled_orders` | 매수/매도 판별 필드 미검증 |
| `ka10076` | 〃 | 체결 `_FILLED_QUERY_BODY`, 목록 키 `cntr` | `api.account.filled_orders` | 바디·목록 키는 2026-12-07 조회 스모크로 확인, **행 필드 미검증** — `fills_verified=False` 면 호출 안 함 |
| `ka00001` | 〃 | 계좌번호 | 상수만(소비 레포용) | — |
| `ka10001` | `STKINFO_PATH` `/api/dostk/stkinfo` | 현재가 | 상수만 | — |

주문 바디는 제출 전 `validate_order_body(api_id, body)` 가 `ORDER_BODY_FIELDS`(스펙 JSON `c7a3d25` 대조)로 검사한다.

### 5.2 데이터베이스

| 대상 | 접속 | 테이블·용도 | 코드 |
|---|---|---|---|
| Postgres/TimescaleDB `kr_quant` (읽기) | `data.db.resolve_dsn`: 인자 → `$KR_QUANT_DB` → `$KQC_ENV_FILE` → cwd 부터 위로 `.env` → 형제 `quant-airflow/.env`. 드라이버 psycopg(3) 우선, 없으면 psycopg2 | `ticks`, `quotes`, `minute_bars`, `daily_bars`, `daily_bars_adjusted`, `daily_bars_raw`, `supply_demand`, `corporate_actions`, `stocks`, `delisted_stocks`, `kind_delistings` | `data.intraday`, `data.daily` |
| 〃 (읽기) | 〃 | `shares_outstanding_history`, `shares_original_filing`, `wics_membership`, `sector_index`, `earnings`, `earnings_disclosures` | `data.risk_inputs` |
| 〃 (쓰기) | `$KR_QUANT_DB` 만, psycopg(3) 만, `connect_timeout=3` | `kqc_runs`(`CREATE TABLE IF NOT EXISTS` + upsert) — 정본은 RUNS.jsonl, 실패 허용 | `runtime.runindex` |
| SQLite `dart.db` (읽기 전용 URI) | 경로는 호출부(scalp-it `data/dart.db`) | `disclosures(code, rcept_dt, rcept_no, report_nm)` — 30분 넘게 낡으면 `DisclosureDataUnavailable` | `risk.dart_db.DartDisclosureDB` |

SQL 은 패키지 안에서만 조립하고 값은 `sql_literal` 로 검증해 넣는다(`COPY` 는 서버측 파라미터를 받지 않는다).

### 5.3 로컬 파일시스템

| 경로 | 쓰는 곳 | 내용 |
|---|---|---|
| `$KQC_DATA` 또는 `~/.kqc/data/<dataset>/v<ver>/<key>/` | `data.store.ColumnStore` | 열마다 `.npy` + `meta.json`, 쓰기는 임시파일 → `os.replace`, `flock` 직렬화. dataset = `ticks`·`quotes`·`minute_bars`·`daily_bars(_adjusted)`·`calendar`·`regular_session`(옵트인) |
| `$KQC_CACHE` 또는 `~/.kqc/cache/<label>/` | `research.sweep.run_sweep` | config 결과 캐시(키 = git sha·DataSpec·objective·config). dirty 트리면 끔 |
| `<KQC_RUNS_ROOT 또는 repo_root>/research/runs/<label>/` | `runtime.runs`, `runtime.oos`, `stats.trials` | `RUNS.jsonl`, `TRIALS.jsonl`, `OOS.json`, `PREREG.lock`, `FINAL.lock` |
| `~/.kqc/nightly/<date>/` | `runtime.nightly` | `<repo>-<job>.log`, `<repo>.json` |
| `~/.kqc/wt/<repo>-<sha12>`, `~/.kqc/logs/` | `kqc run` 원격 스크립트 | 일회용 worktree, 실행 로그 |
| `~/git/<repo>/pyproject.toml`, `uv.lock` | `runtime.pins` | 핀·잠긴 버전(기본 `scalp-it`·`daytrade-it`·`swing-it`, 기본 체크아웃만) |
| `~/git/quant-airflow/.env` | `kqc run`, `data.db.resolve_dsn` | DSN 등(값은 출력하지 않는다) |
| `<repo>/research/nightly.toml` | `runtime.nightly.load_jobs` | `[[job]] name·cmd·timeout_min·weekdays_only` |
| 호출부 지정 | `KillSwitchConfig.stop_file`, `InstanceLock(path)`, `PositionBook(journal=)`, `OrderManager(order_log=)` | 정지 파일·잠금 파일·장부 journal·주문 로그 jsonl (기본값 없음) |

### 5.4 환경 변수

| 이름 | 읽는 곳 | 기본 | 용도 |
|---|---|---|---|
| `KRX_QUANT_CORE_DISABLE_NUMBA` | `_jit.py` | 없음 | 값이 있으면 numba 가 있어도 파이썬 폴백 |
| `KR_QUANT_DB` | `data.db.resolve_dsn`, `runtime.runindex._connect` | 없음 | Postgres DSN(비밀). `kqc run` 이 원격에 넘긴다 |
| `KQC_ENV_FILE` | `data.db.resolve_dsn` | 없음 | DSN 을 찾을 `.env` 경로 지정 |
| `KQC_DATA` | `data.store.default_root` | `~/.kqc/data` | 열 캐시 루트 |
| `KQC_CACHE` | `research.sweep.run_sweep` | `~/.kqc/cache` | 스윕 결과 캐시 루트 |
| `KQC_RUNS_ROOT` | `runtime.gitstate.runs_root` | `repo_root` | 실행 기록 루트(`kqc run` 이 원래 체크아웃으로 설정) |
| `KQC_MAX_JOBS` | `research.sweep._default_n_jobs`(EvoPool 도 사용) | `14` | 워커 상한 = min(CPU − 2, 이 값) |
| `PATH` | `runtime.nightly.augmented_path` | — | `~/.local/bin`·`~/.cargo/bin`·`/usr/local/bin` 을 보태 cron 에서 `uv` 를 찾는다 |
| `DART_API_KEY` | 코어는 읽지 않음 | — | `kqc run` 이 `quant-airflow/.env` 에서 원격으로 넘기기만 한다 |

`EvoPool` 은 워커를 띄우는 동안 `NUMBA_NUM_THREADS`·`OMP_NUM_THREADS`·`MKL_NUM_THREADS`·`OPENBLAS_NUM_THREADS`(`THREAD_ENV`)를 `1` 로 잠깐 바꿨다가 되돌린다.

### 5.5 선택 extras

| extra | 패키지 | 쓰는 곳 | 없으면 |
|---|---|---|---|
| `fast` | `numba>=0.60` | `_jit.njit` 커널(backtest.lob·crosssectional·ticktime·evolve) | 같은 커널을 파이썬으로 — 숫자는 같고 느리다 |
| `db` | `psycopg[binary]>=3.1` | `data.db.connect`, `runtime.runindex` | data 층은 psycopg2 로 폴백(best-effort·CI 미검증 — 어느 extra 에도 없다. 둘 다 없으면 안내 ImportError), runindex 는 건너뛰고 JSONL 만 |
| `opt` | `optuna>=4.0` | `research.optuna.optuna_search` | 호출 때 ImportError. `run_sweep`(grid)만 쓴다 |
| `evo` | `cmaes==0.13.1` | `research.evolve.optim`(`FastCMAwM`·`catcmawm`) | `bipop` 호출 때 ImportError. 다른 cmaes 버전이면 `FastCMAwM` 이 라이브러리 ask/tell 로 폴백 |
| `portfolio` | `cvxpy>=1.5`, `scipy` | `portfolio.optimize` | import 는 되고 `optimize()` 호출 때 안내 ImportError |
| `dev` | pytest, `ruff==0.16.2`, `krx-quant-core[evo]`(cmaes 핀은 `evo` 한 곳) | 테스트·린트 | — |

## 6. 불변 계약

상세 근거와 사례는 [`docs/guide.md`](docs/guide.md)와 `AGENTS.md` "바꾸기 전에 지킬 것"에 있다. 여기서는 어디서 지켜지는지만 적는다.

- **수치 동일성.** 소비 레포가 바이트 동일을 증명하고 옮겨 왔다. 기존 함수의 출력을 바꾸는 변경은 새 옵션·새 함수로 내고
  기본값은 그대로 둔다(예: `load_daily_bars(session="all")` 기본, `OrderManager` 의 소비 레포 규약 스위치). 이식은 원본과의
  무작위·실데이터 대조 테스트를 같이 둔다.
- **numba = 폴백.** 커널은 numba 부분집합으로만 쓰고 나눗셈은 `_jit.div` 로 맞춘다. CI 의 `test`(`[dev,fast,portfolio,opt]`, 3.11~3.13)와
  `test-no-numba`(`[dev]`)가 같은 골든(`tests/backtest/lob/_lob_golden*.py`)을 통과해야 하고, `test_lob_numba_parity.py` 가
  `KRX_QUANT_CORE_DISABLE_NUMBA` 를 켠 별도 프로세스 결과와 대조한다. `cache=True` 라 다른 파일의 피호출 커널을 고친 뒤엔 `__pycache__` 의 `*.nbi`/`*.nbc` 를 지운다.
- **통계는 숫자만.** pass/fail/verdict 키나 bool 판정을 돌려주지 않는다. 합격선은 소비 레포 사전등록 문서 몫이다.
  가드 테스트: `tests/stats/test_stats_sharpe.py`(`deflated_sharpe_from_sample`), `tests/stats/test_stats_ic.py`.
- **시행 수는 실행에서 나온다.** `start_run`·`run_sweep`·`optuna_search`·`EvoLedger` 가 모든 config 를 `TRIALS.jsonl` 에 적고,
  DSR 의 N 은 `count_trials` 로 읽는다. OOS 는 label 당 한 번(`FINAL.lock`), 재시도 거부.
- **실매매 안전.** 매수만 킬·가드로 막고 청산은 막지 않는다, 제출 재시도 금지(`UNKNOWN`), `KiwoomBroker` 는 `dry_run=True`·
  `fills_verified=False` 가 기본, `reconcile()` 은 보고만, 공유 계좌에선 `own_orders` 체결만 반영.
  → [guide.md "안전 규칙"](docs/guide.md#안전-규칙--지키는-것과-아직-못-미더운-것). 브로커 동작 가설은 실서버 조회 스모크로 먼저 확인한다.
- **표·비용의 정본.** 호가단위 표는 `kiwoom_client.tick_size`. 비용 기본값은 정가(할인·면제·리베이트 미반영).
  세율은 거래일 기준 `TAX_SCHEDULE`.
- **릴리스 일관성.** 버전 일치와 sdist 허용 목록(`pyproject [tool.hatch.build.targets.sdist]` = `check_release.py` `SDIST_ALLOWED`)을
  `tests/test_release_consistency.py`·CI `release-check`·`publish.yml` 이 확인한다.

## 7. 확장 지점

| 추가할 것 | 위치 | 붙이는 방법 |
|---|---|---|
| 새 브로커 | `execution/` | `execution.broker.Broker` 프로토콜(`submit`·`cancel`·`open_orders`·`holdings`·`poll_fills`, 선택 `dry_run` 속성)을 구현하면 `OrderManager`·`EngineCore` 가 그대로 쓴다. 실호출은 이 모듈 하나에 가두고, 미검증 필드는 `False` 기본 플래그로 막는다. 주문 바디는 `kiwoom_spec.ORDER_BODY_FIELDS`·`validate_order_body` 패턴을 따른다 |
| 새 전략 실행 루프 | 소비 레포 | `Strategy.on_event(ev, ctx)`(+선택 `on_start`/`on_end`)만 구현. 리플레이는 `backtest.replay.run_replay`, 실매매는 `EngineCore(strategy, OrderManager(KiwoomBroker(api), …))` |
| 새 백테스트 엔진·커널 | `backtest/` 또는 `backtest/lob/` | 루프는 소비 레포에 두고 "체결·가격·손익" 부품만 코어에. 무거운 커널은 `_jit.njit` + `div`, numba/폴백 골든 테스트를 같이 추가. lob 는 `backtest/__init__` 에 올리지 않는다 |
| 새 체결 규칙 | `backtest/fills.py` | `FILL_BASES` 확장 — `PaperBroker` 가 같은 함수를 쓰므로 리플레이·페이퍼가 함께 바뀐다 |
| 새 비용 요소 | `costs/` | 세율 변경은 `TAX_SCHEDULE` 에 시행일 행 추가. 새 비용은 옵션·새 함수로(기본 출력 불변) |
| 새 통계·지표 | `stats/` | numpy/pandas 순수 함수, 숫자만 반환, `stats/__init__` 의 `__all__` 에 등록, 판정 키 가드 테스트에 포함 |
| 새 데이터셋 | `data/intraday.py` · `data/daily.py` | `DatasetSpec(name, table, columns, order, version)` 정의 → `ColumnStore` 캐시를 그대로 탄다. 스키마가 바뀌면 `version` 을 올린다 |
| 새 탐색기 | `research/` | `runtime.start_run` 으로 감싸고 모든 config 를 `stats.trials.record_trial(s)` 로 기록(`resolve_trials_dir` 경로 공유). 진화 백엔드는 `research.evolve.optim.BACKENDS` |
| 새 킬 트리거 | `risk/killswitch.py` | `KillSwitchConfig` 필드(0/None = 끔) + `check` 판정 순서에 추가, 사유 문자열 상수는 소비 레포 로그와 맞춘다 |
| 새 CLI 서브커맨드 | `runtime/cli.py` | `_parser()` 에 서브파서와 `_cmd_*` 추가. 무거운 작업은 `require_backtest_host` 로 진입점에서 막는다 |
