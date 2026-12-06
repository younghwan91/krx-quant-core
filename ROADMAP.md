# 로드맵

krx-quant-core 에 남은 작업과 우선순위, 아키텍처를 어느 방향으로 넓힐지를 한곳에 모은 문서입니다.
[상세 가이드의 로드맵 절](docs/guide.md#로드맵)은 이 문서를 가리킵니다.

## 이 문서가 다루는 것

- **범위**: 코어 패키지(`src/krx_quant_core`)와 CI·릴리스 경로입니다. 전략 코드는 소비 레포에 있으므로 다루지 않습니다.
- **근거**: 정적 감사 `AUDIT_MASTER.md`(#41, 기준 커밋 `c25c58d`)의 Medium·Low 항목과 파일별 심층 리뷰 추가분(D1~D17),
  `docs/guide.md` 의 [안전 규칙](docs/guide.md#안전-규칙--지키는-것과-아직-못-미더운-것), `docs/superpowers/specs/` 의 설계 문서입니다.
  아래 `M`·`L`·`D`·`H` ID 는 모두 `AUDIT_MASTER.md` 의 ID 입니다.
- **줄 번호**: 감사 기준 `c25c58d` 입니다. 그 뒤 main 에서 바뀐 소스는 `market/session.py`(#48)와 #42 의 `execution/oms.py`·
  `backtest/crosssectional.py`·`stats/trials.py` 뿐이라, 나머지 파일은 감사 문서의 줄 번호와 같습니다. 이 셋은 몇 줄씩 밀렸습니다.
- **다루지 않는 것**: 날짜 약속. 우선순위는 위험의 크기와 선행 관계로만 정합니다.

### 모든 항목이 지키는 규칙

1. **수치 동일성이 계약입니다.** 기존 공개 함수의 기본 출력을 바꾸는 수정은 새 인자·새 함수로 내고 기본값은 그대로 둡니다.
   "틀린 값이 나오던 입력에서만 바뀌는" 수정도 소비 레포 대조를 거칩니다.
2. **실매매 안전 규칙은 바꾸지 않습니다.** 주문 제출은 재시도하지 않고(`UNKNOWN`), 킬 스위치는 청산을 막지 않으며,
   `KiwoomBroker` 는 `dry_run=True`·`fills_verified=False` 가 기본입니다.
3. **통계 함수는 숫자만 돌려줍니다.** 판정 키(`pass`·`fail`·`verdict`)를 더하지 않습니다. 합격선은 소비 레포 사전등록 문서의 몫입니다.
4. **브로커 동작 가설은 실서버 조회 스모크로 먼저 확인합니다.** 목 테스트는 파라미터명 오류를 잡지 못합니다. 실주문 스모크는 메인테이너 승인 뒤에만 합니다.

## 이미 반영됐거나 진행 중인 것

| 묶음 | 상태 | 비고 |
|---|---|---|
| H1~H6(High 6건) | main 반영(#42), 미릴리스 | H5 `exit_reserve_own_only` 는 옵트인입니다. 기본값을 바꾸려면 아래 P2-R4(재시작 복원)가 먼저입니다 |
| `market/codes.py`·`session.py` 테스트(L20 일부) | main 반영(#43, #44) | 감사 당시엔 #46 이 덮을 예정이었습니다 |
| `past_cutoff`·`in_window` 형식 오류 fail-open | main 반영(#48) | 감사 범위 밖에서 나온 수정이고, 정상 HHMM 입력의 결과는 0.9.0 과 같습니다 |
| 타입 힌트·docstring | PR #45 리뷰 중 | 아래 "타입 검사 래칫"의 선행 조건입니다 |
| 경계 조건 테스트 103개 | main 반영(#46) | |
| 파일별 심층 리뷰 85개 | main 반영(#47) | D1~D17 의 재현 입력과 패치는 각 문서 §7 에 있습니다 |
| M3 `rank_tilt_backtest`·`rank_ic` 의 `delisting_exit`(R9 일부) | main 반영, 미릴리스 | 옵트인입니다. 기본 출력은 그대로입니다 |

## 우선순위

- **P1 — 지금.** 다음 릴리스 전에 끝냅니다. 실매매 통제가 조용히 꺼지거나, 공급망을 통해 되돌릴 수 없는 배포가 오염될 수 있는 항목입니다.
- **P2 — 다음.** 틀린 숫자나 누락을 내는 경로, 그리고 실매매 기능을 넓히기 위한 선행 작업입니다.
- **P3 — 나중.** 성능, 문서, 실서버 확인을 기다리는 확장입니다.

R1~R10 은 이슈로 추적하며, 이슈 번호는 맨 아래 [추적 이슈](#추적-이슈) 절에 채웁니다. R11 이후는 착수할 때 이슈를 만듭니다.

### P1 — 지금

| ID | 항목 | 근거 | 영향 | 완료 기준 |
|---|---|---|---|---|
| R1 | 킬 스위치의 fail-open 두 경로를 막습니다: 손익 NaN·inf, 과거 날짜 입력에 따른 일일 상태 리셋 | M2 `risk/killswitch.py:115-141`, D16 `risk/killswitch.py:97-110` | 유한값이고 날짜가 단조인 입력은 출력이 그대로입니다. NaN 입력에서는 "킬 꺼짐"이 "킬 걸림"으로 바뀌고 새 사유 문자열이 생기므로, scalp-it·daytrade-it 의 킬 사유 필터를 확인해야 합니다 | NaN·inf 손익이 그날 킬을 겁니다. 과거 날짜가 들어와도 오늘 킬이 풀리지 않습니다. 기존 킬 스위치 대조 테스트가 그대로 통과합니다 |
| R2 | `OrderManager` 공개 표면을 직렬화하고, 판별하지 못한 체결을 경고로 남깁니다. POST 전에 막힌 주문(`InvalidOrderBody`)의 분류는 결정합니다 | M1 `execution/oms.py:263-271, 380-385`, L3 `execution/kiwoom_broker.py:431-448`, L5 `execution/oms.py:263-268` | 숫자는 바뀌지 않습니다. 잠금 때문에 제출이 진행 중인 조회 한 번을 기다릴 수 있습니다. L5 를 바꾸면 일일 횟수 계산이 바뀌므로 옵트인이나 메인테이너 결정이 필요합니다 | 타이머 `sync()` 와 `buy()` 가 경합해도 내 체결이 `foreign_fills` 로 새지 않고 두 번 반영되지 않습니다(스레드 테스트). `skipped_rows` 가 늘 때 경고 로그가 남습니다 |
| R3 | CI·공급망·의존성을 정리합니다: 워크플로 최소 권한, 배포 액션 SHA 고정, optuna 경로 CI, `kiwoom-client` 상한 핀, `.env` ignore, 선언 누락 의존성 | L16 `.github/workflows/ci.yml:1-9`·`publish.yml:71`, M11 `ci.yml:44`, M12 `market/ticks.py:56-58`·`backtest/lob/ticks.py:60-65`·`pyproject.toml:34`, L17 `.gitignore`, L18 `runtime/cli.py:103-106`, L21, L22~L25 | 숫자는 바뀌지 않습니다. 상한 핀(`<0.5`)은 소비 레포 resolver 에 걸리므로, kiwoom-client 0.5 가 나오면 코어도 릴리스해야 합니다 | `ci.yml` 에 `permissions: contents: read` 가 들어가고, `pypa/gh-action-pypi-publish` 가 SHA 로 고정됩니다. `tests/research/test_sweep.py` 의 optuna 테스트가 CI 에서 skip 되지 않습니다. `release-check` 가 통과합니다 |

### P2 — 다음

| ID | 항목 | 근거 | 영향 | 완료 기준 |
|---|---|---|---|---|
| R4 | `OrderManager` 재시작 복원(옵트인): `own_orders`, 분할 청산 누적 손익, 킬 스위치 상태 | `execution/oms.py:18-32`, [가이드 안전 규칙](docs/guide.md#안전-규칙--지키는-것과-아직-못-미더운-것)(`docs/guide.md:146`), H5 후속 | 새 진입점이라 기본 동작은 그대로입니다. 복원은 주문을 내지 않습니다. H5 기본값 전환은 이 항목과 소비 레포 대조가 끝난 뒤 따로 결정합니다 | 같은 날 재시작한 뒤 이전 세션 주문의 체결이 장부·킬에 들어갑니다. 재시작 전 매도 잔량이 예약됩니다. 복원 전후 `check()` 결과가 같습니다(테스트) |
| R5 | 키움 조회 실서버 스모크: `ka10076` 체결 필드, `ka10075` 매수·매도 판별 필드, `stex_tp="0"` 종목코드 접미. 확인한 뒤에 `normalize_code` 를 보강합니다 | [가이드 안전 규칙](docs/guide.md#안전-규칙--지키는-것과-아직-못-미더운-것)(`docs/guide.md:133-140`), M5 `market/codes.py:57-68`, D17 | 스모크 전에는 코드를 바꾸지 않습니다. `normalize_code` 는 접미·float 입력에서만 바뀝니다(지금은 다른 종목코드가 나옵니다). `fills_verified` 기본값은 `False` 그대로입니다 | 실응답 필드가 테스트 픽스처로 저장됩니다. `"039490_NX"`·`5930.0` 이 각각 `"039490"`·`"005930"` 이 됩니다. 소비 레포가 `fills_verified=True` 를 켜는 조건(R2 완료 + 이 스모크)이 문서에 적힙니다 |
| R6 | 데이터 캐시 무결성: 세대가 섞인 읽기, 지문이 못 보는 정정, 부분 수집일 캐시, DB 접속 타임아웃 | D9 `data/daily.py:255-256`·`data/intraday.py:397-400`·`data/store.py:82-89`, D10 `data/daily.py:130-144`, D11 `data/intraday.py:123-125, 367-375`, L15 `data/db.py:78-93` | 캐시가 낡았던 경우에만 값이 DB 와 같아지는 쪽으로 바뀝니다. 지문을 바꾸면 기존 캐시가 다시 만들어지므로 `DatasetSpec.version` 을 올리고, 소비 레포에서 재대조합니다 | 동시 세대 교체 테스트에서 종목 라벨이 섞이지 않습니다. OHLC·거래대금 정정이 캐시를 무효화합니다. 부분 수집일은 캐시하지 않습니다 |
| R7 | 검증 기록 무결성과 "숫자만" 계약: 상대경로 원장, OOS 미정의 label 의 `final=True`, 잠금 파일 경합, `fold_consistency` 판정성 키 | D14 `runtime/gitstate.py:80-83`, D15 `runtime/oos.py:106-108`, L6 `runtime/oos.py:38-45`, L2·L7·L9, M13 `stats/cv.py:275-296` | D15 를 고치면 지금 통과하는 실행이 거부되므로 경고부터 냅니다. M13 은 기존 키를 지우지 않고 문서화하거나 새 함수를 냅니다(결정 필요) | `KQC_RUNS_ROOT` 아래 원장에 시행이 쌓입니다. 동시 `final=True` 중 하나만 이깁니다. 판정 키 가드 테스트가 `stats` 공개 함수 전부를 봅니다 |
| R8 | 공시 분류와 포트폴리오 실패 경로: "지정해제"의 HARD 분류, 거래정지 종목 때문에 infeasible, 반정부호가 아닌 F, naive 시계 | D6 `risk/disclosure.py:160-174, 341-348`, D5 `portfolio/optimize.py:368, 390-395`, D7 `risk/factor_model.py:363-366, 687`, L4 `risk/dart_db.py:62-73` | D6 은 분류 결과를 바꿉니다. 이식 때 대조한 `dart.db` 공시 26,551건 전수에서 바뀐 행이 해제류뿐임을 보여야 합니다. D5·D7 은 지금 실패하는 입력에서만 바뀝니다 | 전수 대조 표가 PR 에 붙습니다. 거래정지 종목이 상한을 넘겨도 나머지는 리밸런스됩니다. naive 시계에서 `DisclosureDataUnavailable` 로 fail-closed 합니다 |
| R9 | 연구 수치 정확성(전부 옵트인): 생존 편향 유니버스, 같은 종가 진입, LOB 순위 결정성·대기열 이중 소비·배열 경계, 마감 직전 체결, 비용 `side` 검증, 부트스트랩 NaN | M3 `backtest/crosssectional.py:107-108`, M4 `:226-238`, D1~D4 `backtest/lob/*`, D8 `backtest/drift.py:47-54`, D12 `stats/matched_null.py:103-160`, D13 `costs/model.py:156, 171` | 기본 출력은 그대로입니다. 새 인자(`delisting_exit`·`entry_lag` 등)로만 엽니다. D3(배열 경계)·D13(잘못된 `side`)은 유효 입력의 결과가 같고, 잘못된 입력에서만 예외가 납니다 | 옵트인마다 기본값 대조 테스트와 새 경로 테스트가 있습니다. numba·폴백 골든이 둘 다 통과합니다. swing-it 발표 수치가 기본값으로 재현됩니다 |

### P3 — 나중

| ID | 항목 | 근거 | 영향 | 완료 기준 |
|---|---|---|---|---|
| R10 | 데이터·통계 성능(비트 동일)과 병렬 워커 시작 방식 | M6~M10, L8 `research/sweep.py:254`, L10~L14 | 비트 동일만 받습니다. M10 캐시와 L8 `spawn` 은 옵트인입니다(`spawn` 은 objective 가 pickle 가능해야 합니다) | 패치마다 기존 경로와 `np.array_equal` 대조 테스트가 있고, 전후 실측을 PR 에 적습니다 |
| R11 | 문서와 코드 불일치 정리: 가이드 "KRX 데이터 함정" 제목의 "미릴리스", `kiwoom_spec` 취소(kt10003) "미확인" 주석, extras 목록, 결정된 호스트 docstring, `psycopg2` 폴백 "미검증" 표기, `guide.en.md` 로드맵 | AUDIT §5, L19, L23, `execution/kiwoom_spec.py:24-26, 113` | 동작은 바뀌지 않습니다 | 문서끼리, 그리고 문서와 코드가 서로 맞습니다 |
| R12 | 공개 API 정리: `execution.Trade`·`backtest.Trade` 이름 충돌, swing-it 이 import 하는 비공개 `_trailing_adv`, `research.evolve` 의 비공개 `_default_n_jobs` 결합, kiwoom-client 비공개 `_TICK_BANDS` | `execution/engine.py:56`, `backtest/ledger.py:43`, H3 주의, ARCHITECTURE §4 | 기존 이름은 별칭으로 남겨 소비 레포 import 를 깨지 않습니다 | 새 공개 이름이 있고, 소비 레포가 옮긴 뒤 별칭 제거를 결정합니다 |
| R13 | 백테스트 슬리피지 옵션 | `execution/book.py:46-49`(장부 기본은 슬리피지 0), `backtest/replay.py:191-213` | 옵트인이고 기본값은 0 입니다. daytrade-it 의 리플레이 비용 일관화에서 남은 과제입니다 | 리플레이·페이퍼 체결에 슬리피지 모델을 줄 수 있고, 기본값의 결과는 바이트가 같습니다 |
| R14 | 키움 정정(`kt10002`) 실주문 확인 뒤 브로커 메서드 추가 | `execution/kiwoom_spec.py:111-112`, `execution/orders.py:70` | 실주문 스모크라 승인이 필요합니다. 확인 전에는 `modify_body()` 만 둡니다 | 스모크 기록이 남고, `Broker` 프로토콜 확장은 선택 메서드로 합니다 |
| R15 | LOB 대기열 모델을 실체결로 보정하고, ETF 호가단위 정본을 kiwoom-client 로 옮깁니다 | `backtest/lob/queue.py`, `backtest/lob/ticks.py:8` | 보정 결과는 새 `QueueModel` 파라미터로만 냅니다 | 실체결 표본으로 보정 근거를 적습니다(R5 선행) |
| R16 | 호출부 없는 공개 이름에 테스트를 보탭니다(L20 남은 것) | AUDIT §4 | 없음 | `PRE_OPEN_AUCTION_START`·`CLOSING_AUCTION_START`·`BipopResult.best_value`·`RiskInputs.sector_at` 에 테스트가 있습니다 |
| R17 | 소비 레포의 실주문·데이터 경로를 코어로 옮깁니다. 수치 동일성 증명이 끝난 부분부터 단계적으로 합니다 | `docs/superpowers/specs/2026-09-16-shared-engines-design.md`, `2026-10-04-judgment-axis-design.md` | 소비 레포 쪽 작업입니다. 코어는 대조 근거를 제공합니다 | 옮길 때마다 소비 레포에서 바이트 동일을 증명합니다 |

## 아키텍처 확장 방향

방향마다 왜 필요한지, 무엇이 먼저인지, 무엇을 하지 않을지를 적습니다.

### 1. OMS 상태 영속과 재시작 복원

- **왜**: `own_orders`·분할 청산 누적 손익·킬 상태가 메모리에만 있습니다(`execution/oms.py:25-27`). 그래서 재시작하면
  이전 주문의 체결이 `foreign_fills` 로 빠지고, H5 를 기본값으로 켤 수 없습니다(켜면 재시작 직후 이중 청산이 날 수 있습니다).
- **방향**: 새 저장소를 만들지 않고, 이미 있는 두 기록에서 상태를 다시 만듭니다. 하나는 주문 로그 jsonl(`OrderManager(order_log=)`)이고,
  다른 하나는 `PositionBook` journal 입니다(같은 재생 패턴, `docs/superpowers/specs/2026-09-16-shared-engines-design.md:69`).
  같은 거래일의 행만 재생하는 옵트인 진입점으로 냅니다.
- **선행**: #42 의 H1·H2(반영됨). 로그 쓰기 실패 경로가 정리돼야 로그를 원천으로 믿을 수 있습니다. 주문 로그 행 스키마를 테스트로 고정하는 것도 먼저입니다.
- **하지 않을 것**: 복원 중에 주문을 내거나 취소하지 않습니다. `reconcile()` 처럼 보고만 합니다.

### 2. 체결 원장

- **왜**: `poll_fills` 커서가 장부 반영보다 먼저 넘어갑니다. H2 는 남은 체결을 잃지 않게만 했고, journal 쓰기에서 터진 체결의
  손익은 킬 스위치가 여전히 모릅니다(AUDIT H2 "남는 한계").
- **방향**: 조회한 체결을 커서를 넘기기 **전에** append-only 원장에 적고, `sync()` 는 원장에서 소비합니다. 그러면 장부·킬 반영에
  실패한 체결을 다시 돌릴 수 있고, `foreign_fills`·`unmatched_fills` 도 사람이 원장으로 대사할 수 있습니다. 소비 레포의 자체
  체결 판정을 코어 OMS 로 바꿀 때는, 이 원장 위에서 두 판정을 나란히 기록하는 그림자 비교부터 합니다.
- **선행**: R5(`ka10076` 필드 실검증), R2(잠금). 필드가 확인되지 않은 응답을 원장의 정본으로 삼을 수 없습니다.
- **하지 않을 것**: 원장을 근거로 주문을 다시 내지 않습니다(재시도 금지).

### 3. 데이터 층

- **왜**: 캐시는 한 번 굳으면 조용히 틀립니다(D9~D11). 정규장 복원은 거래일이 늘수록 느려집니다(M10).
- **방향**: 먼저 정합성(R6)을 잡고, 다음에 성능(R10)을 봅니다. 지문은 열 전체와 날짜별 집계로 넓히고, 스키마나 지문 규칙이
  바뀌면 `DatasetSpec.version` 을 올립니다. 수집기 쓰기 경로(COPY writer)와 실시간 `TimeWindow` 상태는 설계 문서대로
  실매매 경로라서, 패리티 근거가 생긴 뒤에 다룹니다(`docs/superpowers/specs/2026-10-08-data-layer-acceleration-design.md:55`).
- **선행**: 캐시 지문을 무엇으로 정할지 결정하는 것. 지문이 없는 캐시는 재수집된 값을 영영 보지 못합니다.

### 4. 백테스트

- **왜**: 리플레이의 장부는 슬리피지를 0 으로 두고(`execution/book.py:46-49`) 호가 그대로 체결합니다. 소비 레포가 비용을 맞추려면 이 가정을 바꿀 수 있어야 합니다.
- **방향**: 슬리피지(R13)와 대기열 보정(R15)은 새 옵션으로만 내고, 횡단면 엔진의 누수·편향 수정(R9)도 옵트인으로 냅니다.
  루프는 계속 소비 레포에 두고, 코어는 "체결·가격·손익" 부품만 가집니다(ARCHITECTURE §7).
- **선행**: 실체결 표본(R5). 보정은 실체결 없이 할 수 없습니다.

### 5. 진화 엔진(`research.evolve`)

- **현재**: v0.8 에서 swing-it GA 와 비트 동일로 옮겼고, 패밀리 커널 확장은 **보류**입니다.
- **재개 조건**: 소비 레포 연구가 다시 진화 탐색을 쓰고, 평가 접착 코드가 전략 쪽에 정리된 뒤입니다. 다목적·대리모델은
  평가가 충분히 빨라 이득이 없다는 설계 판단(`docs/superpowers/specs/2026-10-11-evolve-engine-design.md:125-131`)을 유지합니다.
- **그 전에 할 것**: 비공개 `research.sweep._default_n_jobs` 결합을 공개 헬퍼로 바꿉니다(R12).

### 6. 타입 검사 래칫

- **왜**: PR #45 가 전 모듈에 타입 힌트를 채웠습니다. 검사기가 없으면 힌트는 다시 낡습니다.
- **방향**: 타입 검사기를 `ruff` 처럼 버전을 고정해 CI 에 넣고, 지금 오류 수를 기준선으로 둡니다. 새 오류만 막고 기준선은 줄이기만 합니다.
  `market`·`costs`·`execution` 처럼 실주문 경로부터 엄격 모드로 올립니다.
- **선행**: PR #45 머지. 런타임 동작은 바뀌지 않습니다.

### 7. 브로커 기능

- **왜**: 정정(`kt10002`)과 시장가 `trde_tp`(`TRDE_TP_MARKET_VERIFIED = False`)는 아직 실호출로 확인하지 않았습니다.
  포트폴리오 설계의 VWAP/TWAP 집행도 시장가 확인을 기다립니다(`docs/superpowers/specs/2026-11-01-portfolio-layer-design.md:118-121`).
- **방향**: 확인된 것만 `Broker` 프로토콜의 선택 메서드로 추가합니다. 확인되지 않은 필드는 `False` 기본 플래그로 막는 기존 패턴을 따릅니다.
- **선행**: 실서버 스모크(실주문은 승인 뒤).

## 릴리스와 소비 레포 반영

main 에 머지해도 소비 레포는 바뀌지 않습니다. 영향이 가는 길은 하나뿐입니다.

1. 기능 PR 을 머지합니다.
2. 버전을 올리는 커밋을 만듭니다(`pyproject.toml`·`__version__`·README 설치 줄·`uv.lock`, `scripts/check_release.py` 가 네 곳을 대조합니다).
3. main 위에 `vX.Y.Z` 태그를 답니다. `publish.yml` 이 검증한 뒤 PyPI 에 올리며, **되돌릴 수 없습니다**.
4. 소비 레포마다 핀과 lock 을 올리는 PR 을 내고, 그 레포 테스트가 통과한 뒤 머지합니다. 마지막에 `kqc pins` 가 green 이어야 합니다.

옵트인으로 낸 수정은 소비 레포가 켜기 전까지 수치에 영향이 없습니다. 기본 출력이 바뀌는 항목(R1 의 NaN 경로, R5 의 코드 정규화,
R6 의 캐시 무효화, R8 의 공시 분류)은 릴리스 노트에 따로 적고, 소비 레포의 대조 결과를 확인한 뒤 핀을 올립니다.

## 추적 이슈

| 로드맵 ID | 이슈 | 제목 | 라벨 |
|---|---|---|---|
| R1 | [#50](https://github.com/younghwan91/krx-quant-core/issues/50) | risk: 킬 스위치가 손익 NaN·과거 날짜 입력에서 조용히 꺼지는 경로 막기 | `priority: P1, bug` |
| R2 | [#51](https://github.com/younghwan91/krx-quant-core/issues/51) | execution: OrderManager 잠금과 판별 실패 체결 경고 — fills_verified=True 를 켜기 전 필수 | `priority: P1, bug` |
| R3 | [#52](https://github.com/younghwan91/krx-quant-core/issues/52) | ci: 워크플로 최소 권한·배포 액션 고정·의존성 선언 정리 | `priority: P1, enhancement` |
| R4 | [#53](https://github.com/younghwan91/krx-quant-core/issues/53) | execution: OrderManager 재시작 복원(own_orders·분할 청산 누적·킬 상태) 옵트인 제공 | `priority: P2, enhancement` |
| R5 | [#54](https://github.com/younghwan91/krx-quant-core/issues/54) | execution: 키움 조회 실서버 스모크(ka10076·ka10075·종목코드 접미) 뒤 normalize_code 보강 | `priority: P2, enhancement` |
| R6 | [#55](https://github.com/younghwan91/krx-quant-core/issues/55) | data: 열 캐시가 낡거나 섞인 값을 굳히는 경로 정리(세대 혼합·지문 범위·부분 수집일·접속 타임아웃) | `priority: P2, bug` |
| R7 | [#56](https://github.com/younghwan91/krx-quant-core/issues/56) | runtime·stats: 시행 원장·OOS 잠금 무결성과 "숫자만" 계약 범위 정리 | `priority: P2, bug` |
| R8 | [#57](https://github.com/younghwan91/krx-quant-core/issues/57) | risk·portfolio: "지정해제" 공시 HARD 오분류와 최적화가 통째로 실패하는 입력 정리 | `priority: P2, bug` |
| R9 | [#58](https://github.com/younghwan91/krx-quant-core/issues/58) | backtest·stats: 연구 수치의 누수·편향·결정성 문제를 옵트인으로 고치기 | `priority: P2, enhancement` |
| R10 | [#59](https://github.com/younghwan91/krx-quant-core/issues/59) | data·stats: 비트 동일 성능 개선 묶음(risk_inputs·daily·matched_null·병렬 워커) | `priority: P3, enhancement` |

R11 이후 항목은 착수할 때 이슈를 만듭니다.
