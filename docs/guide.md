# krx-quant-core 상세 가이드

처음이라면 [README](../README.md) 부터.

<!-- toc -->
- [설계 원칙](#설계-원칙)
- [가격제한폭 — 실측 대조](#가격제한폭--실측-대조)
- [거래세 스케줄 (매도 시)](#거래세-스케줄-매도-시)
- [실행 원장과 OOS 잠금 (`runtime`)](#실행-원장과-oos-잠금-runtime)
- [같은 전략, 실매매와 리플레이 (`execution` + `backtest.replay`)](#같은-전략-실매매와-리플레이-execution--backtestreplay)
- [체결 가정 (`backtest.lob`)](#체결-가정-backtestlob)
- [우위 판정 축 (`backtest` + `stats`)](#우위-판정-축-backtest--stats)
- [데이터 층 (`data`) — 한 번 읽고, 열 단위로 mmap](#데이터-층-data--한-번-읽고-열-단위로-mmap)
- [탐색: 스윕과 진화 (`research`)](#탐색-스윕과-진화-research)
- [설정](#설정)
- [개발](#개발)
- [로드맵](#로드맵)
<!-- /toc -->

## 설계 원칙

1. **이식은 수치 동일.** 소비 레포가 실매매일에 갈아탈 수 있어야 한다. 포트마다 원본 코드와 무작위·실데이터로 대조했다(v0.1.0 이식 당시 대조) —
   주문 가드 16,000건 사유 문자열 동일, 킬스위치 9,000 스텝 동일, 실제 `dart.db` 공시 26,551건 분류 동일, 통계·횡단면 시뮬
   40 시드 NaN 포함 동일. numba 커널과 파이썬 폴백은 같은 골든 테스트를 통과한다.
2. **판정하지 않는다.** 통계 함수는 숫자만 낸다. `PASS`/`FAIL` 을 돌려주면 테스트가 막는다. 합격선은 각 레포의 사전등록 문서 몫이다.
3. **모르는 건 모른다고 적는다.** 시장가 `trde_tp` 가 `"03"` 인지 `"3"` 인지 실호출로 확인된 적이 없어
   `TRDE_TP_MARKET_VERIFIED = False` 다. 2025년 이전 거래세 단계는 2차 출처뿐이라고 docstring 에 적었다.
4. **토큰은 공유 자원이다.** 두 실매매 프로세스가 같은 앱키를 쓴다. 연결 해제 시 토큰을 폐기하면 다른 프로세스가 죽는다
   (`kiwoom_spec.TOKEN_SHARING_WARNING`).

## 가격제한폭 — 실측 대조

`daily_bars`(2023-02 이후)에서 고가·저가가 기준가 ±29~31% 인 행에 후보 규칙을 대조했다.
2026-09 v0.1.0 작성 당시 실측이며, 재현 스크립트는 레포에 없다.

| 규칙 | 규칙끼리 갈리는 행에서 적중 |
|---|---|
| 상한가 = ⌊기준가×1.3 을 **그 가격대** 틱⌋ | **1,211** |
| 상한가 = 기준가 + ⌊기준가×0.3 을 기준가 틱⌋ | 165 |
| 하한가 = ⌈기준가×0.7 을 그 가격대 틱⌉ (대칭식) | 25 |
| 하한가 = 기준가 − ⌊기준가×0.3 을 **기준가** 틱⌋ | **105** |

## 거래세 스케줄 (매도 시)

| 시행일 | KOSPI 거래세 + 농특세 | KOSDAQ |
|---|---|---|
| 2026-01-01 | 0.05% + 0.15% = 0.20% | 0.20% |
| 2025-01-01 | 0.00% + 0.15% = 0.15% | 0.15% |
| 2024-01-01 | 0.03% + 0.15% = 0.18% | 0.18% |
| 2023-01-01 | 0.05% + 0.15% = 0.20% | 0.20% |
| 2021-01-01 | 0.08% + 0.15% = 0.23% | 0.23% |
| 2019-06-03 | 0.10% + 0.15% = 0.25% | 0.25% |

2026 개정은 시행령 개정 보도로 확인했고, 그 이전 단계는 2차 출처다. 법령 원문으로 확인되면 이 표를 갱신한다.

시행일은 **결제일(T+2)** 기준이다 — 2019-06-03 인하는 5-30 체결분부터 적용됐다. `tax_rate`·`round_trip_cost` 는 받은 날짜를
시행일과 그대로 견주므로, 세율이 바뀌기 직전 2거래일의 매도는 결제일을 넘겨야 맞다.

## 실행 원장과 OOS 잠금 (`runtime`)

백테스트는 전용 호스트(`simnode`)에서만 돈다. 숫자마다 어디서·어떤 코드로·어떤 데이터로·몇 번째 시도로 나왔는지 기계가 남긴다.

```python
from krx_quant_core.runtime import DataSpec, start_run

with start_run("scalp84-flow", config, repo_root=ROOT,
               data=DataSpec("2026-08-24", "2026-09-07", "train"), seed=84) as run:
    ...
    run.log_result({"mean_bp": -3.1, "n": 812, "dsr_trials": run.n_trials})
```

- 게이트: simnode 아님 · 추적 파일 미커밋 · 잠긴 OOS 구간 → `RunRefused`.
- 기록: `research/runs/<label>/RUNS.jsonl`(정본, git) + `TRIALS.jsonl`(DSR 의 N 자동) + Postgres `kqc_runs` 색인(`[db]`, 실패해도 실행 계속).
- OOS: `kqc oos define` → `kqc prereg lock` → `start_run(..., final=True)` 는 label 당 **한 번**. 사전등록 문서를 고치면 해시가
  어긋나 최종 평가가 거부되고, 최종 평가가 중간에 죽어도 다시 못 돌린다. 되돌리려면 사람이 git 에서 지우고 그 커밋이 흔적으로 남는다.

```bash
kqc run scalp-it -- uv run python scripts/x.py   # 푸시된 sha 를 simnode worktree 에서 실행
kqc runs ls scalp84-flow --repo-root ~/git/scalp-it
kqc nightly ~/git/scalp-it                       # research/nightly.toml 의 job 을 순서대로(장 마감 후 크론)
kqc nightly status --days 7                      # 최근 레포×job 결과표. 최근 실패가 있으면 exit 1
kqc pins                                         # 소비 레포가 핀한 코어 버전 표. 뒤처진 레포가 있으면 exit 1
```

- 크론 로그(`data/nightly.log` 등)는 이어 붙이는 파일이라 `tail` 의 `FAILED` 줄이 오늘 것이라는 보장이 없다. 실패
  여부는 `kqc nightly status` 로 본다. `kqc nightly` 의 출력 줄은 줄마다 실행 날짜로 시작한다.

## 같은 전략, 실매매와 리플레이 (`execution` + `backtest.replay`)

`Strategy`(`on_start`/`on_event`/`on_end`)는 `StrategyContext.oms` 만 보고 어디서 체결되는지 모른다. 브로커만 바뀐다 —
웹소켓 이벤트는 `KiwoomBroker` 위 `EngineCore` 로, 과거 이벤트는 `PaperBroker` 위로 흘린다.
(NautilusTrader 의 "전략은 백테스트·실매매에서 같다", Lean 의 브로커·체결·수수료 모델 분리를 따랐다.)

```python
from krx_quant_core.execution import (
    EngineCore, KiwoomBroker, OrderGuard, OrderGuardConfig, OrderManager, PositionBook, Quote,
)

class MyStrategy:
    def on_event(self, ev, ctx) -> None:
        if isinstance(ev, Quote) and ctx.oms.book.position(ev.code) is None:
            ctx.oms.buy(ev.code, 1, int(ev.ask), ref_price=ev.ask)

# 리플레이 — run_replay 는 backtest 최상위가 아니라 backtest.replay 에서 임포트한다
# (execution.paper ↔ backtest.replay 상호 의존이라 backtest/__init__ 이 이걸 다시 내보내면 순환 임포트가 난다).
from krx_quant_core.backtest.replay import merge_events, run_replay

events = merge_events(quotes=quotes_df)   # ts, code, bid, ask — 하루치(run_replay 한 번 = 거래일 하루)
result = run_replay(MyStrategy(), events)
result.fills, result.trades, result.book.realized_krw   # trades = 청산 원장(매도 fill 당 한 행)

# 실매매 — 같은 전략, KiwoomBroker 위
broker = KiwoomBroker(api, dry_run=True)   # dry_run=False 는 실주문
# fills_verified=False(기본): ka10076 체결 조회가 미검증이라 poll_fills/prime 은 [] (경고 1회).
# 모의계좌 실호출로 필드를 확인한 뒤에만 KiwoomBroker(api, dry_run=False, fills_verified=True).
guard = OrderGuard(OrderGuardConfig(max_qty=10, price_band_pct=0.05))
oms = OrderManager(broker, guard=guard, book=PositionBook(journal=Path("data/positions/2026-09-17.jsonl")),
                   order_log=Path("logs/orders.jsonl"))
engine = EngineCore(MyStrategy(), oms)
engine.feed(Quote(now_kst(), "005930", 70_000, 70_100))   # 웹소켓 시세 이벤트마다 호출
# 체결 동기화는 타이머로 — fills_verified=True 면 feed 마다 조회 REST 가 나가 한도를 넘는다.
#   loop.call_later / 스레드 타이머 등으로 2초마다: oms.sync()
```

> 이름 주의: `execution.Trade` 는 시세 체결 틱 이벤트, `backtest.Trade` 는 청산 원장 한 행이다.
> 한 파일에서 둘 다 쓰면 `from krx_quant_core.execution import Trade as TradeTick` 처럼 별칭을 쓸 것.

### 안전 규칙 — 지키는 것과 아직 못 미더운 것

- **매수는 킬·가드가 막지만 매도(청산)는 막지 않는다.** `OrderManager.sell` 이 막는 건 1주 미만·
  가용 보유(보유 − 걸린 매도 잔량)보다 많이 파는 것·0 이하 지정가, 셋뿐이다. 킬이 걸린 날일수록
  들고 있는 포지션은 빠져나가야 한다 — 청산까지 막으면 실포지션이 감시 없이 남는다.
- **킬스위치는 판정할 수 없는 입력에서 닫힌다.** NaN·inf 손익은 더하지 않고 그날 킬(`invalid_pnl`)이다.
  지금 날짜보다 이른 날짜(늦은 전일 체결·시계 역행)는 무시한다 — 리셋도, 손익 반영도 하지 않는다.
- **주문 제출은 재시도하지 않는다.** 타임아웃·예외·`return_code` 없는 응답은 `OrderStatus.UNKNOWN`
  (`"unknown"`) — **나갔는지 모른다, 재시도 금지.** 미체결·잔고로 확인한다. 매수 UNKNOWN 은 일일
  횟수 한도에 센다(나간 주문을 안 세면 상한을 넘긴다). 브로커가 rc≠0 으로 거부한 것만 `rejected`.
  조회(미체결·잔고·체결)만 예외 시 1회 재시도한다.
- **`poll_fills`(`ka10076` 체결 조회)는 미검증이다.** 필드명이 kiwoom-client 에 예시가 없어
  브리프 추정값을 쓴다. 그래서 `KiwoomBroker(fills_verified=False)` 가 기본이고, 이때 `poll_fills`·
  `prime` 은 조회 없이 `[]` 다 — **모의계좌로 실호출 확인 전에는 켜지 말 것.** `OrderManager.sync`
  는 조회 예외를 `poll_fills_failed` 로그로 남기고 `[]` 를 돌려준다(엔진이 매 이벤트 터지지 않게).
  소비 레포가 `fills_verified=True` 를 켜는 조건은 둘이다 — ① OMS 잠금(ROADMAP R2, #51, 완료),
  ② 장중 조회 스모크로 `ka10076` 체결 **행** 필드와 `ka10075` 매수/매도 판별 필드를 실응답 픽스처로
  고정(#54). 2026-12-07 밤 스모크는 목록 키(`cntr`·`oso`)와 조회 바디만 확인했다(행 0개). 코어
  기본값은 `False` 그대로다. 스모크는 `scripts/kiwoom_query_smoke.py`(조회 TR 만, 주문 TR·토큰 폐기는
  가드가 막는다, 응답은 가린 뒤에만 저장).
- **`holdings()`(`kt00018`)·`open_orders()`(`ka10075`)도 전부 검증된 건 아니다.** 특히 `ka10075`
  의 매수/매도 판별 필드(`io_tp_nm`·`sell_tp_nm`·`sell_tp`)는 실호출 미확인이다. 판별 못 한 행은
  버리고(`skipped_rows`), 행이 있는데 전부 버려지면 경고 로그를 남긴다 — 조용히 빈 목록이면 매도
  잔량 예약이 0 이 되어 중복 청산이 나간다.
- **공유 계좌: 내 주문의 체결만 반영한다.** scalp-it·daytrade-it 이 같은 계좌를 쓰므로 체결 조회에
  남의 체결이 섞인다. `OrderManager` 는 자기가 낸 주문번호(`own_orders`, `normalize_ord_no` 로 앞자리
  0 정규화)의 체결만 장부·킬스위치에 넣고, 나머지는 `foreign_fills` 와 `foreign_fill` 로그로 뺀다
  (`own_orders_only=False` 는 계좌를 혼자 쓸 때만). 주문번호 없이 UNKNOWN 이 된 주문의 체결도 여기로
  빠진다 — 사람이 확인한다.
- **재시작 복원은 옵트인이다(`OrderManager(state_path=...)`).** 기본(`None`)이면 `own_orders`·분할 청산 누적
  손익·킬스위치 상태는 메모리에만 있어 재시작하면 사라지고, 재시작 전 주문의 체결은 `foreign_fills` 로 빠진다 —
  `reconcile()` 로 대사할 것. `state_path` 를 주면 공개 메서드가 끝날 때마다 세 상태를 그 파일에 원자적으로
  쓰고(임시 파일 → `os.replace`, 바뀐 때만), 생성할 때 되살린다. 결과는 `restore_report` 와 `state_restore` 로그 행.
  - **같은 날 상태만** 주문번호·분할 누적을 되살린다. 다른 날 파일이면(`stale`) 킬 상태만 그대로 넣고, 리셋은
    킬스위치 자신의 날짜 규칙(다음 `check`)에 맡긴다.
  - **복원은 킬을 풀지 않는다.** 빈 킬스위치에만 저장 상태를 넣고, 이미 기록이 있는 킬스위치는 그대로 두되 같은
    날 저장된 킬은 덧씌운다.
  - **파일이 없거나 손상되면 아무것도 되살리지 않는다**(전부 아니면 전무). 손상 파일은 `*.corrupt-<시각>` 으로
    옮겨 증거로 남기고 `logging.error` 를 크게 남긴다. 복원·저장 실패는 예외를 올리지 않는다 — 청산을 막지 않는다.
    이때 킬 상태도 비어 있으니 데몬은 `restore_report.status` 를 보고 신규 진입을 멈출지 정한다.
  - **복원은 주문을 내거나 취소하지 않는다.** 걸려 있던 주문은 미체결 조회로 확인한다.
  - 매니저 밖에서 킬스위치를 고쳤으면(`kill.force_stop()`, 직접 `record_trade`) `save_state()` 로 바로 남긴다.
    제출 응답과 저장 사이에 죽으면 그 주문번호는 저장되지 않는다(체결은 `foreign_fills` — 지금과 같다).
  - 가드의 일일 주문 횟수는 복원하지 않는다(재시작하면 0 부터 센다).
  - `KiwoomBroker(fills_verified=True)` 는 체결 기준선도 되살려야 한다. 장부를 journal 로 되살린 뒤
    `broker.prime(baseline=book.filled_qty(오늘 날짜))` 를 부르면 내려가 있던 사이의 체결이 다음 `sync()` 에
    들어온다. 인자 없는 `prime()` 은 그 체결을 건너뛰고, `prime` 을 안 부르면 이미 반영한 체결을 두 번 넣는다.
- **`fills_verified=True` 를 켜기 전에 알아 둘 틈 둘.** ① 청산이 체결된 뒤 다음 `sync()` 전에 같은 종목을
  다시 팔면, 미체결에서는 빠졌고 장부는 아직 그대로라 막히지 않는다(공유 계좌면 다른 데몬의 주식이 팔린다).
  청산을 다시 내기 전에 `oms.sync()` 를 먼저 부른다. ② `own_orders` 는 프로세스가 자정을 넘겨도 비워지지
  않는다. 데몬은 장이 끝나면 내리고 다음 날 새로 띄운다.
- **`InstanceLock`** 은 같은 계좌를 도는 데몬이 두 번 뜨는 사고(이중 매수의 원인이었다)를
  `flock(LOCK_EX|LOCK_NB)` 로 막는다. 이미 잡혀 있으면 `AlreadyRunning` — 데몬은 이걸 정상 종료로
  다뤄야 한다(재시작 루프가 계속 두 번째 인스턴스를 죽이면 안 된다).
- **`OrderManager.reconcile()` 은 절대 주문을 내지 않는다.** 장부 vs `broker.holdings()` 차이를
  보고만 한다 — 어느 쪽이 맞는지는 사람이 판단한다.
- **소비 레포 규약 스위치.** 기본값은 전부 위 원칙 그대로이고, 데몬마다 다른 현행 규약은 옵션으로 연다 —
  `preorder_holdings_check`(매수 직전 잔고조회, 실패 시 fail-closed 거부), `guard_sells`(청산도 가드·횟수 적용),
  `count_rejected`(가드 통과 시점에 계수), `loss_eps`(본전을 승으로 보는 1e-9),
  `invalid_body_blocked`(POST 전에 막힌 `InvalidOrderBody` 를 UNKNOWN 대신 `invalid_body: …` BLOCKED 로, 횟수 안 씀).
- **`OrderManager` 공개 메서드는 매니저 잠금으로 직렬화된다.** `buy`·`sell`·`cancel`·`sync`·`reconcile` 은 매니저 잠금 안에서 돈다 —
  타이머 스레드의 `sync` 가 제출 중인 `buy` 의 체결을 `own_orders` 등록 전에 읽어 `foreign_fills` 로 흘리거나, 두 `sync` 가
  같은 누적 체결을 두 번 반영하지 않는다. 잠금은 순서만 정한다(재제출 없음). `poll_fills` 가 매수/매도·종목을 판별하지
  못해 버린 체결은 경고 로그(`poll_fills: ka10076 체결 판별 실패 …`)로 남는다 — 커서가 넘어가 다시 나오지 않으니 대사한다.

## 체결 가정 (`backtest.lob`)

틱·호가를 초 격자로 올려 특징·경로를 만들고, 배치와 실시간이 **같은 `step` 커널**을 부른다(골든 테스트가 원본 대 배치,
배치 대 실시간, numba 대 파이썬 폴백을 `np.array_equal(equal_nan=True)` 로 대조). 장중 재시작은
`SecondFeatureStreamV2.from_history(...)` 로 그날 격자를 처음부터 다시 넣어 복구한다.

```python
from datetime import date
from krx_quant_core.backtest.lob import build_second_grid, simulate_exits

feat, path = build_second_grid(ticks, quotes)     # 09:00~15:20 초 격자, 09:05~15:10 특징 행
r = simulate_exits(feat.sec, path["bid"], path["ask"], path["strength"],
                   strength_drop=3.0, max_hold=300,
                   trade_date=date(2026, 9, 8), market="KOSDAQ")  # 비용 = round_trip_cost
r.net, r.hold, r.reason                          # 순수익·보유초·청산사유(EXIT_*)
```

<details>
<summary>실시간 초당 입력 만들기 (<code>backtest.lob.features_v2</code>) — 배치 <code>aggregate_seconds_v2</code> 와 같은 규칙</summary>

초 `s` 가 닫힐 때 `SecondFeatureStreamV2().update_array(...)` 에 넣는 호가 행 `x`(`INPUT_COLUMNS_V2`):

```python
x = [
    last_tick.best_bid, last_tick.best_ask,   # 그 초 마지막 틱 값, nan 이어도 그대로
    last_tick.strength,                       # (그 초 틱이 없으면 셋 다 nan)
    q.bidqty1, q.askqty1,                     # q = 그 초 마지막 "유효" 스냅샷(bid1>0 且 ask1>0), 없으면 nan
    q.bidqty1 + q.bidqty2 + q.bidqty3,        #   ×q.bid1 (nan 잔량은 건너뛴 합) — bid_depth3
    ...,                                      #   ask_depth3 도 같은 식
    r.bidqty1, r.askqty1,                     # r = 그 초 마지막 스냅샷(유효 여부 무관), nan 이어도 그대로
]
# 유효 스냅샷이 있으면 bid/ask 는 그 스냅샷의 bid1/ask1 로 덮는다.
row = stream.update_array(x, prices, volumes, sides)   # 그 초 체결들, (ts, seq) 순
```

</details>

`touch`/`through` 는 대기열 위치를 모를 때의 두 극단이다. `backtest.lob.queue` 는 10단계 호가 스냅샷과 가격별 체결량으로
**내 앞 잔량**을 추적한다(hftbacktest L2 모델 방식): `risk_averse`(취소는 전부 내 뒤), `prob_power`·`prob_log`.

```python
from krx_quant_core.backtest.lob import build_book_grid, build_level_trades, simulate_limit_orders

book, trades = build_book_grid(quotes), build_level_trades(ticks)
r = simulate_limit_orders(+1, book.bid_px[secs, 0], 10, secs, book, trades,
                          max_wait=60, latency=1, queue_model="risk_averse")
r.filled_qty, r.avg_price, r.status      # STATUS_FILLED / PARTIAL / CANCELED / NOT_PLACED
```

실데이터 점검(2026-09-10 하루, 체결 많은 20종목 표본, 30초마다 매수1호가 합류 10주, 최대 60초 대기)에서 `touch` 는 체결률 87%·체결 60초 뒤 마크아웃 +3.2bp,
`risk_averse` 는 70%·−4.6bp, `through` 는 61%·−9.4bp 였다. touch 가정은 체결률만 부풀리는 게 아니라 **역선택을 지운다**.
데이터가 1초 절삭이라 초 미만 순서·지연은 모델링하지 않는다 — 가정 전체는 모듈 docstring.

## 우위 판정 축 (`backtest` + `stats`)

허위 우위로 실주문을 켜는 사고를 세 레포가 같은 함수로 막는다. 전부 순수 함수고 판정하지 않는다 — 문턱은 각 레포의 사전등록이 쓴다.

```python
from datetime import date
from krx_quant_core.costs import round_trip_cost
from krx_quant_core.backtest import drift_summary, intraday_overnight, rank_buckets
from krx_quant_core.backtest.lob import ceiling_table
from krx_quant_core.stats import matched_alpha, matched_control, selection_bias_report

# 1. 오라클 천장 — 매도 시점을 사후에 완벽히 골라도 비용을 넘는가
cost = round_trip_cost(date(2026, 10, 2), "KOSDAQ", slippage_one_way=0.0)   # 세금+수수료, 스프레드는 호가가 낸다
t = ceiling_table([(path["bid"], path["ask"]) for path in paths], cost=cost, horizons=(10, 60, 300, 1800))
t[t.kind == "taker"][["horizon", "median_bp", "frac_pos"]]

# 2. 선택편향 — 검증 최대로 고른 체크포인트는 실력 없이 몇 bp 오르나
rep = selection_bias_report(val_log_rows)      # dict 목록: val_n·val_daymean_bp·val_mean_bp
rep.premium_vs_random, rep.expected_max_curve

# 3. 일중·야간 분해 — 이 유니버스의 일중은 구조적으로 음수인가
d = intraday_overnight(daily)                              # open/close/prev_close → intraday_bp·overnight_bp
d["bucket"] = rank_buckets(d, "turnover_prev", n=4)        # 전일 정보로만 버킷 (당일 값이면 look-ahead)
drift_summary(d, "intraday_bp", by="bucket")               # mean_bp·neg_month_share·t_hac

# 4. 매치드 널 — 신호 뒤 수익이 같은 층(날짜×분×변동성×거래대금)의 무작위보다 큰가
ctl = matched_control(trades, pool, strata=["date", "minute", "vol_q", "turnover_q"], n_per=5)
a = matched_alpha(trades, pool, ctl, value="net_bp", cluster="date")   # 날짜 클러스터 부트스트랩
a.alpha, a.ci_low, a.ci_high, a.by_stratum
```

`cost` 는 필수 인자다 — 비용 상수를 코드에 박지 않는다.

## 데이터 층 (`data`) — 한 번 읽고, 열 단위로 mmap

Postgres(`KR_QUANT_DB`)를 `COPY … TO STDOUT` 으로 읽어 열마다 `.npy` 로 저장하고 다음부터 `mmap` 으로 연다. 필요한 열만
디스크에서 올라오고, 16 워커가 같은 날을 읽어도 페이지 캐시 한 벌이다. 캐시 위치 `$KQC_DATA`(기본 `~/.kqc/data`). 옵트인이라
기존 어댑터는 그대로 돈다. 닫힌 날(KST 오늘 이전)만 캐시하고 오늘은 매번 DB. 닫힌 날이라도 마지막 행이
`DatasetSpec.complete_after` 시각(체결·호가 15:15, 분봉 15:30 — 애프터마켓일은 19:30)보다 이르면 수집이 덜 끝난 날로 보고
캐시하지 않는다(`IncompleteDayWarning`, `require_complete=False` 로 예전 동작). 일봉 연도 캐시 지문은 OHLC·거래량·거래대금
정수 합이라 어느 열을 정정해도 다시 받는다(캐시 `v2/`). `connect()` 는 접속 타임아웃 10초가 기본이다.

```python
from datetime import date
from krx_quant_core import data as D

tk = D.load_ticks(date(2026, 10, 7))                 # 종목별 CSR: tk.codes, tk.ptr, tk.cols["price"] (int32)
qs = D.load_quotes(date(2026, 10, 7), levels=3)      # 캐시는 10단계 전체, 읽는 건 3단계만
mb = D.load_minute_bars(date(2026, 10, 7))           # sec = 분 시작 초
bars = D.load_daily_bars("2016-01-01", "2026-10-08")  # 연도별 캐시 + 지문 — 바뀐 해만 다시 받는다
panel = D.daily_panel(bars, ["close", "trade_value"], dtype="float32")
panel.frame("close", orient="date_x_code")           # orient 는 필수 — .T 빠뜨리는 버그 방지
cal = D.trading_calendar()                           # daily_bars 날짜, KST 하루 한 번 DB
```

simnode 실측(2026-10-07 하루치, 콜드 → 웜): 틱 190만 행 5.4s → 1ms, 호가 90만 행 9.0s → 2ms, 일봉 10년 580만 행 16s → 1.1s.
`frame()` 은 정수열을 int64 로 올린다 — 배열(`get()`)을 직접 곱할 땐 먼저 `astype(np.int64)`(int32 × int32 는 넘친다).

### KRX 데이터 함정 (main, 미릴리스 — 옵트인, 기본 출력 불변)

2026-09-14 부터 KRX 애프터마켓(16:00~20:00)이 키움 일봉·분봉·수급 종가에 섞였다 — `daily_bars` 의 고가·저가·종가·거래량이
정규장 값이 아니다. 다음 날 가격제한 기준가는 **정규장** 종가다. 분봉 일부도 권리락·병합이 소급된 값으로 재수집돼 있다.

```python
mb = D.load_minute_bars(date(2026, 10, 8), session="regular")    # 09:00~15:32 봉만(마감이 늦은 수능일은 ~16:32)
bars = D.load_daily_bars("2026-09-01", "2026-10-12", session="regular")  # 09-14~ 행을 분봉 정규장 집계로
bp = D.base_price(date(2026, 10, 12), ["005930"])                 # base 262,000 (일봉 종가 263,000)
limit_up_price(bp.base[0])                                       # 340,500 — 일봉 종가로는 341,500
```

`session="regular"` 는 거래일마다 분봉 집계 쿼리를 낸다(하루 ≈0.15s). `session_store=True` 로 옵트인하면 오늘(KST) 전의 닫힌
날을 `~/.kqc/data/regular_session/` 에 날짜별로 두고, 범위 전체에 한 번 내는 날짜별 분봉 지문(행 수·거래량·거래대금·가격 합)이
바뀐 날만 다시 받는다 — 결과는 켜도 끄도 같다(simnode 2026-09-14~12-04: 9.5s → 3.4s). 연도 캐시의 지문 쿼리는
`fingerprint_closed_years=False` 로 지난 해만 건너뛸 수 있다(지난 해의 소급 수정을 못 보므로 분할 직후엔 쓰지 않는다).

`base_price` 는 그날 수급 항등식 → 전일 분봉 마감 봉 → 수급 종가 → `daily_bars_raw` → `daily_bars` 순으로 고르고(`sources=` 로
바꿀 수 있다), 기준가 재산정일엔 `corporate_actions` 로 조정한다. 어느 원천을 썼는지 `src` 열에 남는다.

## 탐색: 스윕과 진화 (`research`)

모든 config 가 `TRIALS.jsonl` 에 적혀 DSR 의 N 에 들어간다 — 돌려 본 것을 빼고 셀 수 없다.

```python
from krx_quant_core.research import grid, run_sweep
from krx_quant_core.runtime import DataSpec

def objective(cfg: dict) -> dict:
    ...  # 모듈 최상위 함수 — ProcessPoolExecutor 로 자식 프로세스에 피클된다
    return {"sharpe": ..., "mean_bp": ...}

configs = grid(threshold=[0.5, 0.6, 0.7], hold_sec=[60, 120])
res = run_sweep(objective, configs, label="scalp84-sweep", repo_root=ROOT,
                data=DataSpec("2026-08-24", "2026-09-07", "train"))
res.frame, res.n_trials, res.best("sharpe")
```

워커는 기본(`mp_context=None`)이면 `ProcessPoolExecutor` 기본 시작 방식(리눅스 3.13 이하 `fork`)으로 뜬다. 부모가 numba
스레드·BLAS·DB 연결을 쥔 뒤라면 `run_sweep(..., mp_context="spawn")` 을 권한다(`EvoPool` 과 같다). `spawn` 은 objective 의 모듈을
자식이 다시 import 하므로 스크립트면 `if __name__ == "__main__":` 가드가 필요하다.

`research.evolve` 는 세대 진화(세대마다 후보 메뉴 → 폴드별 실제 탐색 → 봉인 구간은 마지막 한 번)의 계산 기계와 절차다.
전략(표현형·적합도)은 소비 레포 콜백이다. `pip install "krx-quant-core[evo]"`.

| 모듈 | 내용 |
|---|---|
| `space` | `Real`·`Choice`·`Ordinal` 탐색 공간, `decode`, 같은 값 수준 접기, `override(menu)` |
| `optim` | `bipop(evaluate, space, budget=, seed=, …)` — BIPOP 재시작, 세대마다 memo 에 없는 표현형만 배치 평가. 백엔드 `cmawm`·`catcmawm`(범주형을 분포로) |
| `protocol` | `EvoLedger`(결과 전 등록 → 미완도 DSR N), `race`(같은 시드 집합의 짝 차이 SE 로 후보를 떨군다), `Seal`·`SealBreach`, `provenance` |
| `pool` | `EvoPool` — 과제 순서 집계 |
| `kernels` | 월 합 → 이동 블록 부트스트랩 → 백분위를 한 번에, `block_boot`, `h32` |

```python
from krx_quant_core.research.evolve import Space, Real, Choice, Ordinal, bipop

space = Space([Real("rs_min", 0.0, 90.0, off="lo"), Choice("entry", ("bottom", "horiz", "trend")),
               Ordinal("theta", (0.06, 0.08, 0.10)),
               Ordinal("exit_safe", (0, 1), optional=True)]).override(menu)

def evaluate(G):                       # memo 에 없는 표현형만, 처음 나온 순서로 온다
    return fits, n_trades              # (값[최대화], 진입 수)

res = bipop(evaluate, space, budget=10_000, seed=0, x0=x0, x_restart=pool, canonical=canon)
res.best_payload, res.best_value, res.uniq, res.restarts, res.top(5)
```

`race` 는 모든 후보가 같은 시드 집합을 돌리는 점을 써서 짝 차이의 SE(√n 으로 준다)로 가른다. `k`·`min_sets`·시드 순서를
첫 라운드 전에 원장에 적고, 살아남은 후보의 승자의 저주는 봉인 구간에서만 판정해 피한다.

## 설정

라이브러리는 설정 파일 없이 동작합니다. 아래 환경 변수로 경로와 동작을 바꿀 수 있습니다.

| 환경 변수 | 기본값 | 하는 일 |
|---|---|---|
| `KR_QUANT_DB` | 없음 | 공용 Postgres DSN입니다. `data` 층과 `runtime.runindex`가 읽습니다. 비어 있으면 `data` 층만 `.env`를 위로 올라가며 찾습니다 |
| `KQC_ENV_FILE` | 없음 | DSN을 찾을 `.env` 파일 경로를 직접 지정합니다 |
| `KQC_DATA` | `~/.kqc/data` | 열 단위 `.npy` 캐시를 두는 루트입니다 |
| `KQC_CACHE` | `~/.kqc/cache` | `run_sweep` 결과 캐시 위치입니다 |
| `KQC_MAX_JOBS` | `14` | `run_sweep` 병렬 작업 수 상한입니다 |
| `KQC_RUNS_ROOT` | 호출한 레포 루트 | 실행 기록(`<루트>/research/runs/`)을 쓰는 기준 위치입니다 |
| `KRX_QUANT_CORE_DISABLE_NUMBA` | 꺼짐 | `1`이면 numba가 설치되어 있어도 순수 파이썬 폴백을 씁니다(결과는 같습니다) |

DSN에는 비밀번호가 들어갑니다. 환경 변수나 git에 올리지 않는 `.env`로만 넘겨 주세요.

## 개발

```bash
git clone https://github.com/younghwan91/krx-quant-core.git && cd krx-quant-core
uv sync --extra dev                  # 필요하면 --extra fast --extra opt --extra db --extra evo --extra portfolio
uv run pytest -q                     # 약 950개 테스트, 1분 안팎
uv run ruff check src tests
uv run kqc --help                    # 실행 기록·OOS 잠금·nightly·pins CLI
KRX_QUANT_CORE_DISABLE_NUMBA=1 uv run --extra dev --extra fast pytest -q   # numba 있어도 파이썬 폴백 경로로
```

```
krx-quant-core/
├── src/krx_quant_core/   # market · costs · execution · risk · backtest(lob) · data · stats · portfolio · research · runtime
├── tests/                # 소스와 같은 서브패키지 구조, numba 경로와 폴백이 같은 골든을 통과
├── scripts/              # check_release.py(버전 적힌 곳 모두 대조) · 브랜드 이미지 생성기 · 위험모델 검증
└── docs/                 # guide.md(상세 가이드) · superpowers/(설계·계획) · diagrams/ · images/
```

기여 규칙은 [CONTRIBUTING.md](../CONTRIBUTING.md), 코딩 에이전트용 요약은 [AGENTS.md](../AGENTS.md)에 있습니다.
CI 는 3.11~3.13 × `[dev,fast,portfolio,opt]` 와 numba 없는 `[dev]` 를 따로 돈다 — 두 경로가 같은 골든을 통과해야 한다.
태그 `v*` 를 푸시하면 `publish.yml` 이 PyPI 로 올린다. 소비 레포는 릴리스·핀 올림 전까지 바뀌지 않는다(`kqc pins` 로 확인).

설계 문서는 `docs/superpowers/specs/`(모듈별 왜 이렇게 만들었나), 구현 기록은 `docs/superpowers/plans/`.

## 로드맵

남은 작업의 우선순위(P1~P3), 근거, 완료 기준, 아키텍처 확장 방향은 [ROADMAP.md](../ROADMAP.md) 한곳에 둔다.
`fills_verified=False` 해제 조건, `OrderManager` 재시작 복원, 대기열 모델 보정, 소비 레포 이전 순서도 거기 있다.
