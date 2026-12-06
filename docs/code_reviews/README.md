# 파일별 심층 코드 리뷰

`src/krx_quant_core/` 의 소스 파일마다 1:1 로 대응하는 리뷰·데이터 흐름 명세다. 경로는 `docs/code_reviews/<원본 경로>.md`.

- **기준 커밋**: `c25c58d`. 줄 번호는 이 커밋 기준이다. 이후 변경(#42 High 수정, #45 타입힌트·docstring)이 머지되면 줄 번호가 밀린다.
- **문서 구조**(모든 파일 공통): 1. 역할과 위치 · 2. 공개 API 표 · 3. 함수·클래스별 상세 · 4. 데이터 흐름 명세 ·
  5. 상태·동시성·I/O · 6. 불변 조건과 계약 · 7. 리뷰 소견 · 8. 테스트 커버리지.
- **리뷰 소견의 처리**: 심각도를 매긴 소견 중 High 는 `AUDIT_MASTER.md` H4~H6 으로 올려 #42 에서 고쳤고,
  나머지 Medium 은 `AUDIT_MASTER.md` §7(D1~D17)에 모았다. 이 문서들은 코드를 바꾸지 않는다.
- 모듈 사이 관계와 층 구조는 `ARCHITECTURE.md`, 안전 규칙은 `docs/guide.md` 를 먼저 본다.

| 소스 | 리뷰 줄 수 | 요약 |
|---|---:|---|
| [`__init__.py`](src/krx_quant_core/__init__.py.md) | 55 | 패키지 루트. 모듈 설명 docstring 과 `__version__` 만 둔다. |
| [`_jit.py`](src/krx_quant_core/_jit.py.md) | 95 | numba 선택 가속 데코레이터 `njit` 와 numpy 의미 나눗셈 `div`, 그리고 `HAVE_NUMBA` 플래그. |
| [`backtest/__init__.py`](src/krx_quant_core/backtest/__init__.py.md) | 83 | backtest 부품(체결 판정·원장·호가 충격·횡단면·드리프트·패널)의 재수출 진입점 |
| [`backtest/crosssectional.py`](src/krx_quant_core/backtest/crosssectional.py.md) | 175 | `code × date` numpy 패널 위 횡단면 순위 틸트·분할 트랜치 백테스트와 일별 순위 IC |
| [`backtest/drift.py`](src/krx_quant_core/backtest/drift.py.md) | 129 | 일중·야간 수익 분해와 버킷별 드리프트 요약(평균·음수 월 비율·HAC t) |
| [`backtest/fills.py`](src/krx_quant_core/backtest/fills.py.md) | 81 | 틱 체결가로 내 지정가 체결 여부를 판정하는 순수 함수(`touch` 낙관 vs `through` 보수) |
| [`backtest/ledger.py`](src/krx_quant_core/backtest/ledger.py.md) | 141 | 트레이드 원장(`Trade`·`TradeResult`), 비용 차감, daytrade-it 산식 그대로의 성과지표(`PerformanceMetrics`) |
| [`backtest/lob/__init__.py`](src/krx_quant_core/backtest/lob/__init__.py.md) | 76 | 초 격자 호가 리플레이 패키지(틱·호가 → 초 격자 특징·경로, 시뮬레이터, 대조군)의 재수출 진입점 |
| [`backtest/lob/_jit.py`](src/krx_quant_core/backtest/lob/_jit.py.md) | 72 | `krx_quant_core._jit` 를 lob 패키지 안 이름으로 다시 내보내는 호환 shim |
| [`backtest/lob/_window.py`](src/krx_quant_core/backtest/lob/_window.py.md) | 91 | 미래 창 nan 무시 최댓값/최솟값을 단조 덱으로 O(n) 에 내는 njit 커널 |
| [`backtest/lob/book.py`](src/krx_quant_core/backtest/lob/book.py.md) | 112 | 지정가 대기열 시뮬레이터 입력 — 초 격자 10단계 호가창(`BookGrid`)과 초·가격별 체결량 CSR(`LevelTrades`) |
| [`backtest/lob/ceiling.py`](src/krx_quant_core/backtest/lob/ceiling.py.md) | 156 | 오라클 천장 — 사후 완벽한 청산을 골라도 비용을 넘는지 지평×진입방식별로 재는 산술 검사 |
| [`backtest/lob/control.py`](src/krx_quant_core/backtest/lob/control.py.md) | 98 | 무작위 진입 대조군(같은 종목·날·보유 시간, 진입 초만 무작위) |
| [`backtest/lob/features.py`](src/krx_quant_core/backtest/lob/features.py.md) | 237 | scalp-it 80번 초 단위 호가·체결 흐름 특징(v1, 22열)을 한 초 전진 커널 `step` 으로 내고, 배치(`compute_features`)와 실시간(`SecondFeatureStream`)이 그 커널을 같이 쓰게 하는 모듈 + 연구용 미래 라벨(`forward_labels`) |
| [`backtest/lob/features_v2.py`](src/krx_quant_core/backtest/lob/features_v2.py.md) | 421 | scalp-it 83·84번의 정책 입력 37열 가운데 종목 하나로 계산되는 35열(+보조 `cumval`·`last`)을, 한 초 전진 커널 `step_v2` 하나로 배치·실시간·장중 재시작 복구가 비트 단위로 같게 내는 모듈. 틱·호가 → 초 격자 집계(`aggregate_seconds_v2`)와 횡단면 순위 편의 함수(`cross_section_ranks_v2`)를 함께 둔다. |
| [`backtest/lob/grid.py`](src/krx_quant_core/backtest/lob/grid.py.md) | 137 | 틱·호가 DataFrame → 장중 초 격자 원시 입력 → 특징 DataFrame + 리플레이 경로 |
| [`backtest/lob/queue.py`](src/krx_quant_core/backtest/lob/queue.py.md) | 225 | 초 격자 10단계 호가 스냅샷과 초·가격별 체결량으로 지정가 주문의 "내 앞 잔량"을 추적해 체결량·평균가·상태를 내는 대기열 위치 시뮬레이터(numba 커널 1개 + 파이썬 진입점 1개) |
| [`backtest/lob/sim.py`](src/krx_quant_core/backtest/lob/sim.py.md) | 141 | 초 격자 경로 위 롱 에피소드 시뮬레이터(시장가 진입, 익절·손절·체결강도 꺾임·최대보유 청산) |
| [`backtest/lob/ticks.py`](src/krx_quant_core/backtest/lob/ticks.py.md) | 110 | njit 커널용 float 호가단위 표(값은 kiwoom-client 정본에서 읽고 import 시 대조) |
| [`backtest/orderbook.py`](src/krx_quant_core/backtest/orderbook.py.md) | 105 | 호가 두께 — 10호가 소진 VWAP, 시장가 왕복충격(bp), 얇은 호가 비중 배수 |
| [`backtest/panels.py`](src/krx_quant_core/backtest/panels.py.md) | 92 | 긴(long) 가격 프레임 → `code × date` 패널 변환 헬퍼(키움 부호 가격 abs 관례 포함) |
| [`backtest/replay.py`](src/krx_quant_core/backtest/replay.py.md) | 159 | 과거 이벤트를 `PaperBroker` 위 `EngineCore` 로 다시 흘리는 리플레이(실매매와 같은 전략·OMS·장부 코드) |
| [`backtest/ticktime.py`](src/krx_quant_core/backtest/ticktime.py.md) | 120 | 불규칙 틱 시각 위 "직전 W초"·"다음 H초" 창 연산(두 포인터·단조 덱 njit 커널) |
| [`costs/__init__.py`](src/krx_quant_core/costs/__init__.py.md) | 46 | 거래비용 하위 모듈(`tax`·`model`·`impact`)의 공개 이름을 재수출하는 파사드. |
| [`costs/impact.py`](src/krx_quant_core/costs/impact.py.md) | 98 | 크기 의존 거래비용. 제곱근 충격 법칙 `Y·σ·√(Q/ADV)` 과 정가 수수료·일자별 매도세·반스프레드를 합친 편도 비용(bp, 배열 브로드캐스트), 그리고 단위 사고를 막는 입력 가드. |
| [`costs/model.py`](src/krx_quant_core/costs/model.py.md) | 115 | 한국 주식 거래비용 모델. `Decimal` API `KoreanCostModel`(세금+수수료+슬리피지, daytrade-it 이식)과 리서치용 float 헬퍼 `round_trip_cost`. |
| [`costs/tax.py`](src/krx_quant_core/costs/tax.py.md) | 100 | 증권거래세(+KOSPI 농어촌특별세) **일자별** 스케줄과 거래일 기준 세율 조회. 매도 시에만 부과. |
| [`data/__init__.py`](src/krx_quant_core/data/__init__.py.md) | 107 | `data` 패키지의 공개 표면. `daily`·`db`·`intraday`·`store` 에서 이름 32개를 다시 내보낸다. |
| [`data/daily.py`](src/krx_quant_core/data/daily.py.md) | 531 | 일봉(원본·수정주가) 연도별 지문 캐시 로더, 애프터마켓 오염 정규장 보정, 가격제한 기준가 산정, code×date 패널, 거래일 달력. |
| [`data/db.py`](src/krx_quant_core/data/db.py.md) | 212 | 공용 DB(TimescaleDB `kr_quant`) DSN 해석·접속·SQL 리터럴 검증·`COPY … TO STDOUT` CSV 고속 읽기. |
| [`data/intraday.py`](src/krx_quant_core/data/intraday.py.md) | 278 | 하루치 장중 데이터(틱·호가·분봉)를 종목별 CSR 열 배열로 읽고, 닫힌 날은 열 단위 mmap 캐시에 둔다. |
| [`data/risk_inputs.py`](src/krx_quant_core/data/risk_inputs.py.md) | 291 | 위험모델 입력(수익률·시총·ADV·업종·TTM 순이익·시장수익률)을 "그 시점에 알던 값"으로 만든 code×date 패널과 스타일 원천 패널(size·beta·momentum·resid_vol·liquidity·value). |
| [`data/store.py`](src/krx_quant_core/data/store.py.md) | 207 | 열 단위 디스크 캐시. `.npy` 파일 하나가 열 하나이고, 읽기는 읽기 전용 mmap, 쓰기는 세대 디렉터리 + 원자적 `meta.json` 교체, 키 단위 `flock` 이다. |
| [`execution/__init__.py`](src/krx_quant_core/execution/__init__.py.md) | 83 | `execution` 패키지의 공개 표면(재수출만, 로직 없음) |
| [`execution/book.py`](src/krx_quant_core/execution/book.py.md) | 158 | 체결로 갱신되는 포지션 장부(평단·비용 차감 실현손익·청산 원장)와 fsync JSONL journal |
| [`execution/broker.py`](src/krx_quant_core/execution/broker.py.md) | 90 | 페이퍼·키움 어댑터가 공통으로 따르는 최소 인터페이스(`Broker` 프로토콜) |
| [`execution/engine.py`](src/krx_quant_core/execution/engine.py.md) | 135 | 실매매·리플레이가 같은 전략 코드를 돌리는 이벤트 루프 한 겹(`EngineCore`)과 시세 이벤트 값 객체 |
| [`execution/events.py`](src/krx_quant_core/execution/events.py.md) | 98 | 브로커·장부가 주고받는 순수 값 객체(`Fill`·`Holding`·`OpenOrder`), 주문 상태 열거(`OrderStatus`), 주문번호 정규화 |
| [`execution/guards.py`](src/krx_quant_core/execution/guards.py.md) | 169 | 실계좌 제출 전 마지막 판정(순수 판정 함수 + 일일 횟수·동적 매수차단을 든 `OrderGuard`) |
| [`execution/kiwoom_broker.py`](src/krx_quant_core/execution/kiwoom_broker.py.md) | 315 | `kiwoom_client.KiwoomAPI` 호환 객체를 `Broker` 프로토콜로 감싸는 실매매 어댑터(코어에서 실계좌 HTTP 를 부르는 유일한 파일) |
| [`execution/kiwoom_spec.py`](src/krx_quant_core/execution/kiwoom_spec.py.md) | 141 | 키움 REST 주문·계좌 프로토콜 상수, 공식 스펙 기반 주문 바디 필드 표·검증기, 부호 숫자 파서 |
| [`execution/oms.py`](src/krx_quant_core/execution/oms.py.md) | 387 | 브로커 위 주문관리 계층(`OrderManager`)·단일 인스턴스 잠금(`InstanceLock`)·대사 보고(`ReconcileReport`) |
| [`execution/orders.py`](src/krx_quant_core/execution/orders.py.md) | 124 | 주문 값 객체(`OrderIntent`·`OrderResult`)와 취소·정정 바디 빌더, `OrderBlocked` 예외 |
| [`execution/paper.py`](src/krx_quant_core/execution/paper.py.md) | 158 | `Broker` 프로토콜의 모의 체결 구현 — 시세를 먹여 대기 지정가를 백테스트와 같은 기준으로 판정한다 |
| [`market/__init__.py`](src/krx_quant_core/market/__init__.py.md) | 58 | `market` 하위 모듈의 공개 이름을 한곳에 재수출하는 파사드. |
| [`market/calendar.py`](src/krx_quant_core/market/calendar.py.md) | 113 | **관측된 거래일**로만 만드는 불변 거래일 달력 `TradingCalendar` 와, 휴장일 기사를 다음 거래일로 앞으로만 이월하는 `align_to_trading_days`. |
| [`market/codes.py`](src/krx_quant_core/market/codes.py.md) | 98 | KRX 종목코드 정규화·형식 검사와 시장 구분 enum `Market`. |
| [`market/limits.py`](src/krx_quant_core/market/limits.py.md) | 84 | KRX 가격제한폭(±30%) 상·하한가 계산과 "상한가 근접" 판정. float 식으로 scalp-it 실시간 감지기와 한 치도 다르지 않게 이식. |
| [`market/session.py`](src/krx_quant_core/market/session.py.md) | 97 | KST 시간대 정본, 정규장·동시호가 시각 상수, `HHMM` 문자열 헬퍼(fail-open 규약), 정규장 여부 판정. |
| [`market/ticks.py`](src/krx_quant_core/market/ticks.py.md) | 119 | KRX 호가단위 파생 연산. 표 자체는 `kiwoom_client.tick_size` 정본을 쓰고, 여기서는 `Decimal` 계열(주문가)과 `float/int` 계열(실시간·연구) 두 갈래 API 와 import 시 정본 대조를 둔다. |
| [`portfolio/__init__.py`](src/krx_quant_core/portfolio/__init__.py.md) | 57 | `portfolio` 패키지 진입점(`optimize` 와 그 데이터 클래스 재수출, cvxpy 없이 import 가능) |
| [`portfolio/optimize.py`](src/krx_quant_core/portfolio/optimize.py.md) | 260 | 팩터 위험모델 위의 제약 평균-분산 리밸런스 한 번(cvxpy, 선형 + 3/2 제곱 충격 비용, Clarabel 재시도) |
| [`research/__init__.py`](src/krx_quant_core/research/__init__.py.md) | 65 | 파라미터 스윕 엔진(`grid`·`run_sweep`·`optuna_search`·`SweepResult`) 재수출 |
| [`research/evolve/__init__.py`](src/krx_quant_core/research/evolve/__init__.py.md) | 78 | 진화 엔진(탐색 공간·BIPOP 최적화기·세대 프로토콜·작업자 풀·커널)의 공개 이름 재수출 |
| [`research/evolve/kernels.py`](src/krx_quant_core/research/evolve/kernels.py.md) | 139 | 진화 적합도용 njit 커널 — 32비트 정수 해시 난수, 월 합, 이동 블록 부트스트랩, `np.percentile`(linear) 비트 동일 분위 |
| [`research/evolve/optim.py`](src/krx_quant_core/research/evolve/optim.py.md) | 194 | BIPOP 재시작 구동기 `bipop` 와 최적화기 백엔드(라이브러리와 비트 동일한 가속 `FastCMAwM`·`CatCMAwM`·순정 `CMAwM`) |
| [`research/evolve/pool.py`](src/krx_quant_core/research/evolve/pool.py.md) | 121 | 진화용 작업자 풀 — spawn 시작, 자식 스레드 1개 강제, 장벽으로 작업자 전원 기동, 결과는 과제 순서 |
| [`research/evolve/protocol.py`](src/krx_quant_core/research/evolve/protocol.py.md) | 154 | 세대 진화 절차 — 결과 전 등록 원장(`EvoLedger`), 잡음 규칙(`distinguish`), 짝 SE 레이싱(`race`), 봉인(`Seal`), 결정성(`digest`), 출처(`provenance`) |
| [`research/evolve/space.py`](src/krx_quant_core/research/evolve/space.py.md) | 159 | 진화 탐색 공간 — 연속(Real)·범주(Choice)·순서(Ordinal) 유전자의 배치 벡터 부호화·복호화·표현형 키·메뉴 덮어쓰기 |
| [`research/optuna.py`](src/krx_quant_core/research/optuna.py.md) | 107 | optuna TPE 로 config 공간을 탐색하고, 매 trial 의 config 를 시행 원장에 적어 `SweepResult` 로 돌려준다 |
| [`research/sweep.py`](src/krx_quant_core/research/sweep.py.md) | 175 | config 리스트를 프로세스 풀로 병렬 실행하고, 모두 시행 원장에 적고, git sha·데이터 구간·objective·config 키로 결과를 디스크 캐시한다 |
| [`risk/__init__.py`](src/krx_quant_core/risk/__init__.py.md) | 74 | `risk` 패키지 공개 이름 재수출(공시 게이트·dart.db·팩터 위험모델·킬스위치) |
| [`risk/attribution.py`](src/krx_quant_core/risk/attribution.py.md) | 111 | 날짜별 포트 수익을 팩터 기여 `(wᵀX_{t−1})_k f_{t,k}` 와 특이 기여 `wᵀu_t` 로 정확히 분해한다 |
| [`risk/dart_db.py`](src/krx_quant_core/risk/dart_db.py.md) | 135 | scalp-it `data/dart.db`(SQLite)에서 종목의 최근 HARD 공시를 읽는 fail-closed 진입 게이트 소스 |
| [`risk/disclosure.py`](src/krx_quant_core/risk/disclosure.py.md) | 171 | DART 공시 제목(report_nm) 심각도 분류기와 공시·감성 리스크 게이트(진입 차단기, HARD 공시만 강제 청산) |
| [`risk/factor_model.py`](src/krx_quant_core/risk/factor_model.py.md) | 413 | Barra 류 횡단면 팩터 위험모델(노출 표준화 → 제약 WLS 팩터 수익 → EWMA+NW 팩터 공분산 → 특이분산 수축·VRA → `RiskModel`)과 바이어스 검증 통계 |
| [`risk/killswitch.py`](src/krx_quant_core/risk/killswitch.py.md) | 214 | 하루 단위 킬스위치 순수 상태기계(이익반납 → 수동정지 파일 → 연속손절 → 일일손실). 시계는 호출부가 준다. |
| [`runtime/__init__.py`](src/krx_quant_core/runtime/__init__.py.md) | 97 | `runtime` 패키지의 공개 이름(호스트 가드·실행 기록·OOS 잠금)을 한곳에서 재수출하는 층 |
| [`runtime/cli.py`](src/krx_quant_core/runtime/cli.py.md) | 181 | `kqc` 콘솔 스크립트 — 푸시된 sha 를 simnode 일회용 worktree 에서 실행, 실행 기록·OOS·야간 job·핀 조회 |
| [`runtime/gitstate.py`](src/krx_quant_core/runtime/gitstate.py.md) | 138 | 실행 기록이 쓰는 git 상태(HEAD·dirty)와 기록 경로(`research/runs`, `KQC_RUNS_ROOT`, 시행 원장 폴더) 계산 |
| [`runtime/host.py`](src/krx_quant_core/runtime/host.py.md) | 92 | 무거운 작업(백테스트·야간 job)을 정해진 호스트(`simnode`)에서만 돌게 하는 진입점 가드 |
| [`runtime/nightly.py`](src/krx_quant_core/runtime/nightly.py.md) | 163 | 소비 레포 `research/nightly.toml` 의 job 을 simnode 에서 서로 격리해 순서대로 실행하고, 날짜별 요약을 레포×job 상태표로 읽는다 |
| [`runtime/oos.py`](src/krx_quant_core/runtime/oos.py.md) | 162 | label 별 OOS(표본 외) 구간 하드 잠금 — 정의·사전등록 해시·최종 평가 1회 게이트 |
| [`runtime/pins.py`](src/krx_quant_core/runtime/pins.py.md) | 106 | 소비 레포가 `krx-quant-core` 를 몇 버전에 고정했는지(pyproject 명세·uv.lock 잠금) 읽어 한 표로 — 보는 도구, 고치지 않는다 |
| [`runtime/runindex.py`](src/krx_quant_core/runtime/runindex.py.md) | 112 | RUNS.jsonl 행을 Postgres `kqc_runs` 테이블에 upsert 하는 실패 허용 색인(세 레포 가로 조회용) |
| [`runtime/runs.py`](src/krx_quant_core/runtime/runs.py.md) | 164 | 백테스트 실행 기록 — 호스트·git·OOS 게이트를 통과한 실행의 start/end 행(RUNS.jsonl)과 시행 원장(TRIALS.jsonl) |
| [`stats/__init__.py`](src/krx_quant_core/stats/__init__.py.md) | 64 | 검증 통계 하위 모듈 8개의 공개 이름을 상대 import 로 재수출하는 파사드. |
| [`stats/cv.py`](src/krx_quant_core/stats/cv.py.md) | 133 | 워크포워드 검증: 동결 롤링 폴드, 진입일 기준 no-lookahead 슬라이스, purge/embargo(AFML §7.4, opt-in), 고정 params OOS 평가, fold 별 fit→평가, R-분포 요약, TRAIN 분위 임계값의 폴드 일관성. |
| [`stats/fragility.py`](src/krx_quant_core/stats/fragility.py.md) | 89 | 트레이드 R-멀티플(또는 건당 수익) 분포의 취약성 진단: 괴물 의존도, 최장 연패, 꼬리 제거 민감도, 중앙값 트레이드, 승리조건부 분포. |
| [`stats/ic.py`](src/krx_quant_core/stats/ic.py.md) | 99 | 알파 모니터링: 지평별 순위 IC 감쇠(`ic_decay`), 겹치지 않는 표본의 이동 IC·ICIR(`rolling_ic`), 상위 분위 구성 교체율(`signal_turnover`). IC 계산은 `backtest.crosssectional.rank_ic` 를 그대로 부르는 얇은 층. |
| [`stats/matched_null.py`](src/krx_quant_core/stats/matched_null.py.md) | 114 | 매치드 널 대조: 트레이드마다 같은 층(strata)의 풀에서 대조군을 뽑고(`matched_control`), alpha = 트레이드 평균 − 대조 평균을 **날짜 클러스터 부트스트랩** CI 와 함께 낸다(`matched_alpha`). 범용 클러스터 부트스트랩 두 개 포함. |
| [`stats/metrics.py`](src/krx_quant_core/stats/metrics.py.md) | 128 | 백테스트 성과 지표: 연환산 Sharpe·CAGR·최대낙폭·Newey-West t·리밸런스 기간 요약·Spearman·분위 요약·국면 버킷, 그리고 의미가 다른 두 페어드 부트스트랩(블록 ΔSharpe / 날짜 i.i.d. 평균차). |
| [`stats/selection.py`](src/krx_quant_core/stats/selection.py.md) | 102 | 후보 선택편향 기술(description): m 개 후보 중 검증 최대를 고를 때 실력 없이 오르는 몫을 순서통계량 조합 가중치로 **정확히** 계산하고, 선택 규칙·거래 수와 점수의 관계를 보고한다. |
| [`stats/sharpe.py`](src/krx_quant_core/stats/sharpe.py.md) | 116 | 다중검정 보정 수치: Deflated Sharpe(Bailey & López de Prado 2014), PSR, Harvey-Liu 식 Bonferroni t-haircut, 평균의 i.i.d. 부트스트랩 CI. 판정 없이 숫자만. |
| [`stats/trials.py`](src/krx_quant_core/stats/trials.py.md) | 107 | 다중검정 원장: 한 알파에 **실제로 시도한 서로 다른 config 수 N** 을 append-only JSONL(`<logs_dir>/<label>/TRIALS.jsonl`)에 지문으로 중복 제거하며 기록·집계한다. |
