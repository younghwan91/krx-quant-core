# `src/krx_quant_core/risk/killswitch.py` — 심층 리뷰

> 기준 커밋 c25c58d · 195줄 · 하루 단위 킬스위치 순수 상태기계(이익반납 → 수동정지 파일 → 연속손절 → 일일손실). 시계는 호출부가 준다.

## 1. 역할과 위치

- 층: `risk/` 의 실매매 안전장치다. 신규 진입(매수) 차단 판정만 낸다. 주문·청산을 직접 하지 않는다.
- 출처: scalp-it `realtime/risk_guard.py` `RiskGuard` 의 킬 판정 부분을 의미 그대로 옮겼다(모듈 docstring `:1-18`). daytrade-it `data/live_STOP`(비고정)과 scalp-it `data/pair_STOP`(고정) 정지 파일 관례는 `sticky_stop_file` 로 고른다(`:20-28`).
- 의존성: 표준 라이브러리(`dataclasses`, `datetime`, `pathlib`)뿐이다(`:31-35`).
- 재수출: `risk/__init__.py:32-39`.
- 이 모듈을 쓰는 곳(grep `src/ tests/ scripts/`):
  - `execution/oms.py:45` — `OrderManager(kill=KillSwitch|None)`(`oms.py:203`, `:215`). 매수 직전에 `self.kill.check(self._clock().date())` 를 부르고(`oms.py:250-253`), 사유가 있으면 `kill:<reason>` 으로 막는다. 체결 반영 시(`oms.py:386-404`) 포지션이 남아 있으면 `record_realized` (분할 청산 1차분)를, 포지션이 닫히면 `record_trade(realized, on=fill.ts.date(), is_loss=cum < -loss_eps)` 를 부른다. **매도 경로는 킬을 보지 않는다**(docs/guide.md "안전 규칙": 매수는 킬·가드가 막지만 매도는 막지 않는다).
  - `backtest/replay.py:36` — `kill_config` 가 있으면 `KillSwitch(kill_config)` 를 만들어 `OrderManager` 에 넘긴다(`replay.py:214`, `:226`).
  - `tests/risk/test_killswitch.py`, `tests/execution/test_oms.py`.
  - 소비 레포: scalp-it·daytrade-it 데몬(memory: v0.6 에서 두 데몬의 킬을 코어 KillSwitch 로 교체). 이 레포 안에서는 확인할 수 없다.

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `KILL_DAILY_LOSS` | `"daily_loss"` | — | — | scalp-it 과 같은 문자열(로그 집계 키) |
| `KILL_CONSECUTIVE` | `"consecutive_losses"` | — | — | 〃 |
| `KILL_MANUAL` | `"manual_stop"` | — | — | 〃 |
| `KILL_GIVEBACK` | `"profit_giveback"` | — | — | 〃 |
| `KillSwitchConfig` | frozen dataclass 8필드 | — | — | 모든 트리거 기본 끔 |
| `KillSwitchConfig.loss_limit_krw` | `() -> float` | 실효 한도(원) | — | pct 가 참이면 `|capital·pct|` |
| `KillSwitch` | `(config=None)` | — | — | 가변 상태 |
| `.observe` | `(on: date) -> None` | — | — | 첫 관측은 기록만, 날짜가 바뀌면 리셋 |
| `.record_trade` | `(pnl_krw, on, *, is_loss=None) -> str|None` | 킬 사유 | — | 청산 1건 |
| `.record_realized` | `(pnl_krw, on) -> str|None` | 킬 사유 | — | 승패 없이 손익만 |
| `.force_stop` | `() -> None` | — | — | 사유를 `manual_stop` 으로 덮는다 |
| `.check` | `(on: date) -> str|None` | 킬 사유 | — | 신규 진입 직전에 부른다 |
| `.refresh` | `() -> str|None` | 킬 사유 | — | 날짜 관측 없이 다시 판정 |
| `.stop_file_present` | `() -> bool` | — | `Path.exists` 의 OSError 가능 | |

명시적으로 던지는 예외는 없다. 설정 값도 검증하지 않는다.

## 3. 함수·클래스별 상세

### 3.0 상수 — `:46-53`

- 사유 문자열 4개(`:47-51`)는 scalp-it `risk_guard` 와 같은 값이다(`test_reason_strings_match_scalp_it`).
- `_EPS = 1e-9` (`:53`): 원본 그대로의 비교 여유. 원 단위 손익에서 사실상 등호를 포함하는 역할이다.

### 3.1 `KillSwitchConfig` — `:56-73`

| 필드 | 기본 | 의미 |
|---|---|---|
| `daily_loss_limit_krw` | `0.0` | 일일 손실한도(원). 0/None 이면 끔 |
| `daily_loss_limit_pct` | `None` | 참이면 자본 대비 비율이 우선 |
| `daily_capital` | `1_000_000.0` | pct 기준 자본(원) |
| `max_consecutive_losses` | `0` | 연속 손절 상한. 0 이면 끔 |
| `profit_giveback_ratio` | `0.0` | 정점 대비 이 비율 이하이면 킬. 0 이면 끔 |
| `profit_giveback_min_krw` | `0.0` | 반납 규칙을 보려면 정점이 이 값 이상이어야 한다 |
| `stop_file` | `None` | 존재하면 수동 킬. None 이면 끔 |
| `sticky_stop_file` | `True` | True 는 scalp-it(그날 고정), False 는 daytrade-it(파일이 있는 동안만) |

- `loss_limit_krw()` (`:69-73`): `daily_loss_limit_pct` 가 참(0·None 이 아님)이면 `abs(capital·pct)`, 아니면 `abs(krw or 0)`. 음수를 넣어도 절댓값을 쓴다. 단위 주의: `pct` 는 **분수**다(`0.02` = 2%). 이름은 pct 지만 곱셈만 한다. 테스트 `test_pct_limit_takes_precedence` 참고.
- 검증이 없다: `profit_giveback_ratio ≥ 1`, 음수 `max_consecutive_losses` 등이 그대로 들어간다(§7 소견 3).

### 3.2 `_as_date(on)` — `:76-78`

- `datetime` 이면 `.date()` 를 쓴다. `datetime` 이 `date` 의 서브클래스라 `datetime != date` 비교가 늘 다르다고 나오는 문제를 막는다(`test_accepts_datetime_as_same_day`).
- tz-aware datetime 은 **그 datetime 자신의 tz 기준 날짜**다. 호출부가 KST 와 UTC 를 섞으면 날짜가 다를 수 있다. KRX 장중(09:00~15:30 KST = 00:00~06:30 UTC)에는 두 기준의 날짜가 같다.

### 3.3 `KillSwitch.__init__(config=None)` — `:84-93`

- 상태: `day=None`, `realized_krw=0`, `peak_realized_krw=0`, `consecutive_losses=0`, `wins=0`, `losses=0`, `killed=False`, `kill_reason=""`.
- 모든 상태가 공개 속성이라 호출부가 직접 쓸 수 있다(`refresh()` docstring 이 그런 쓰임을 전제한다, `:155-160`).

### 3.4 `observe(on)` — `:97-111`

1. `d = _as_date(on)`.
2. `day is None` 이면 `day = d` 로 두고 끝낸다. **첫 관측은 리셋이 아니다**(원본 `_observe_date`, `test_first_observation_is_not_a_reset`).
3. `d != day` 면 `day = d` 로 바꾸고 손익·정점·카운터·킬을 전부 리셋한다.
- 엣지: **과거 날짜도 "바뀐 날짜"로 리셋한다**(`!=` 비교, `:103`). §7 소견 1.

### 3.5 `record_trade(pnl_krw, on, *, is_loss=None)` — `:115-131`

1. `observe(on)`.
2. `realized_krw += pnl_krw`.
3. 손실 판정: `is_loss` 가 주어지면 그 bool, 아니면 `pnl < −1e-9`. 0 은 승이다(`test_breakeven_counts_as_win`).
4. 손실이면 `losses += 1`, `consecutive_losses += 1`. 아니면 `wins += 1`, 연속 카운터를 0 으로.
5. `_refresh()` 를 돌려준다.
- 이미 킬이어도 카운터와 손익은 계속 갱신된다. 반환은 기존 킬 사유다.
- `pnl_krw` 가 NaN 이면 `realized_krw` 가 NaN 이 된다. 그 뒤로 `max(peak, NaN)` 은 `peak` 를 유지하고(파이썬 `max` 는 첫 인자가 NaN 이 아니면 비교 False 로 첫 인자를 남긴다), `NaN ≤ x` 는 False 라 **일일손실·이익반납 트리거가 그날 내내 꺼진다**(§7 소견 2).

### 3.6 `record_realized(pnl_krw, on)` — `:133-141`

- 분할 청산 1차분이다. 손익만 더하고 승패·연속 카운터는 건드리지 않는다. 1차 익절로 연속 카운터가 리셋되어 연속손절 킬이 무력화되는 것을 막는다(`test_partial_realized_does_not_touch_streak`).

### 3.7 `force_stop()` — `:143-145`

- `_trigger(KILL_MANUAL)` 이다. 이미 킬이어도 사유를 덮는다(`test_force_stop_overrides_existing_reason`). 날짜가 바뀌면 다른 킬처럼 리셋된다.

### 3.8 `check(on)` — `:149-152`

- `observe(on)` 뒤 `_refresh()`. OMS 가 매수 직전에 부른다(`oms.py:251`).

### 3.9 `refresh()` — `:154-161`

- `observe` 없이 `_refresh()`. 호출부가 `realized_krw` 를 직접 놓고 다시 판정할 때 쓴다(scalp-it `RiskGuard._refresh_kill`). 날짜를 지어내 `check` 를 부르면 첫 관측이 왜곡되기 때문에 따로 둔 것이다(`test_refresh_rejudges_without_observing_a_date`).

### 3.10 `stop_file_present()` — `:163-165`

- `bool(sf) and Path(sf).exists()`. 상대경로는 **프로세스 CWD 기준**이다. 기본값 `None` 이 그 때문이다(docstring `:26-28`).
- 판정 때마다 `stat` 시스템 콜을 한 번 한다. 매수 직전·체결마다 호출되므로 비용은 작다.

### 3.11 `_refresh()` — `:167-191`

판정 순서(한 번에 하나만 발동):

1. `peak = max(peak, realized)` (`:169`). 킬 상태여도 갱신한다.
2. 이미 킬이면 기존 사유를 돌려준다(`:170-171`). **킬은 그날 고정**이다.
3. 이익반납(`:172-177`): `ratio > 0` ∧ `peak ≥ min_krw` ∧ `peak > 0` ∧ `realized ≤ peak·ratio + ε` 이면 `KILL_GIVEBACK` 으로 고정한다.
4. 정지 파일(`:178-184`): 있으면, sticky 일 때 `KILL_MANUAL` 로 고정하고, 비고정이면 **상태를 바꾸지 않고** `KILL_MANUAL` 만 돌려준다. 이 판정에서는 3·5·6 을 보지 않는다(원본 elif 순서).
5. 연속손절(`:185-187`): `max > 0` ∧ `consecutive ≥ max` 이면 `KILL_CONSECUTIVE`.
6. 일일손실(`:188-190`, elif): `limit > 0` ∧ `realized ≤ −limit + ε` 이면 `KILL_DAILY_LOSS`.
7. 킬이면 사유, 아니면 `None` (`:191`).

- 경계: 일일손실은 등호를 포함한다(`test_daily_loss_limit_boundary_is_inclusive`). 연속손절이 일일손실보다 먼저다(`test_consecutive_checked_before_daily_loss`). 이익반납이 정지 파일·연속손절보다 먼저다(`test_giveback_checked_before_stop_file_and_consecutive`).
- 복잡도: O(1) + `stat` 1회.

### 3.12 `_trigger(reason)` — `:193-195`

- `killed = True`, `kill_reason = reason`.

## 4. 데이터 흐름 명세

```
OrderManager.buy(code, qty, price)
   └► kill.check(clock().date()) ── observe(날짜) ─ 날짜 바뀜? → 전체 리셋
                                 └► _refresh(): giveback → stop_file → consecutive → daily_loss
        사유 있음 → 주문 차단 "kill:<reason>"  (매도 sell() 은 이 경로를 타지 않음)

OrderManager.sync() / 체결 반영 (oms.py:386-404)
   fill(sell) ─► book.apply → realized(원)
       ├ 포지션 남음 → kill.record_realized(realized, on=fill.ts.date())
       └ 포지션 닫힘 → kill.record_trade(realized, on=fill.ts.date(), is_loss=cum<-eps)

stop_file(경로, 호출부 지정: scalp-it data/pair_STOP · daytrade-it data/live_STOP)
   └► 사람이 touch → 다음 판정에서 manual_stop

backtest.replay(kill_config) → 같은 KillSwitch 로 리플레이(실매매와 같은 판정)
```

## 5. 상태·동시성·I/O

- **상태는 메모리에만 있다.** 파일에 쓰지 않으므로 원자성 문제는 없다. 대신 프로세스가 재시작되면 그날의 킬·손익·연속 카운터가 사라진다. docs/guide.md "안전 규칙"이 이를 후속 과제로 명시한다("재시작하면 메모리 상태는 사라진다"). 고정 정지 파일만 재시작 뒤에도 남는다. 파일이 그대로 있으면 첫 판정에서 다시 킬된다.
- **읽는 I/O**: `stop_file` 존재 확인(`Path.exists`)뿐이다. 쓰기·삭제는 하지 않는다. 파일 내용은 보지 않는다.
- 동시성: 락이 없다. `record_trade` 의 `+=`·카운터 갱신은 원자적이지 않다. 체결 스레드와 주문 스레드가 같은 인스턴스를 동시에 쓰면 경합이 생길 수 있다. `OrderManager` 는 단일 스레드 이벤트 루프 사용을 전제한다(같은 계좌 데몬 이중 실행은 `InstanceLock` 이 막는다, guide.md).
- 환경변수: 없다. 시계가 없다(날짜는 호출부가 준다).

## 6. 불변 조건과 계약

1. **킬은 매수만 막는다.** 이 클래스는 매도 개념이 없고, OMS 는 매수 경로에서만 `check` 를 부른다(`oms.py:250`). "킬이 청산을 막지 않는다"는 CLAUDE.md 원칙은 OMS 배선이 지킨다.
2. **그날 고정**: 일단 `killed` 가 되면 같은 날 안에는 손실을 만회하든 파일을 지우든 풀리지 않는다. 예외는 비고정 정지 파일 경로로, 이 경로는 `killed` 를 세우지 않는다.
3. **첫 관측은 리셋이 아니다.**
4. **판정 순서 고정**: giveback → stop file → consecutive → daily loss.
5. **사유 문자열은 scalp-it 과 같다**(로그·집계 호환).
6. scalp-it 원본과 킬 시점이 한 틱도 달라지지 않아야 한다(docstring `:5-6`, guide.md "킬스위치 9,000 스텝 동일"). 아래 소견의 수정은 전부 opt-in 옵션이어야 한다.

## 7. 리뷰 소견

1. **[Medium] 과거 날짜가 들어와도 리셋되어 같은 날의 킬이 풀릴 수 있다** — `killswitch.py:103-111` — **반영(#50)**
   - 반영: 옵트인 대신 기본 동작으로 바꿨다(#50 결정 — 리스크를 줄이는 쪽이고 단조 날짜 입력의 출력은 그대로다). `d < day` 는 상태를 건드리지 않고 손익도 더하지 않으며, 경고 로그는 하루에 한 번이다.
   - 문제: `observe` 는 `d != self.day` 면 무조건 리셋한다. D 일에 킬된 뒤 `record_trade(pnl, on=D−1)` 이 한 번 들어오면 `killed=False`, `day=D−1` 이 된다. 다음 `check(D)` 가 다시 리셋하므로 D 일 남은 시간 동안 손익 0·킬 없음 상태로 매수가 재개된다.
   - 트리거: OMS 는 `on = fill.ts.date()`(`oms.py:396`)를 넘긴다. 체결 조회가 전일 체결(예: 전일 미반영분, 타임스탬프 tz 불일치로 날짜가 하루 어긋난 체결)을 돌려주면 이 경로를 탄다. 실제 `poll_fills` 가 그런 행을 돌려주는지는 이 레포에서 확인할 수 없다(guide.md: `poll_fills` 미검증). 상태기계 수준의 결함은 코드로 확인된다.
   - 현재 테스트: `test_daily_reset_clears_counters_and_kill` 은 날짜가 앞으로 가는 경우만 본다.
   - 제안(미적용): `KillSwitchConfig(ignore_past_dates=False)` 같은 opt-in 플래그를 두어 `d < self.day` 를 무시하거나 경고 로그로 돌린다. scalp-it 원본과의 동일성 때문에 기본값은 그대로 둔다. 소비 레포 데몬에서는 켜는 것을 권한다.

2. **[Low → AUDIT M2] `pnl_krw` 에 NaN 이 들어오면 그날의 손실·반납 트리거가 조용히 꺼진다** — **반영(#50, fail-closed `invalid_pnl`)** — `killswitch.py:123`, `:140`, `:169`, `:175`, `:189`
   - 문제: `realized_krw` 가 NaN 이 되면 `NaN ≤ −limit + ε` 와 `NaN ≤ peak·ratio + ε` 가 모두 False 다. 날짜가 바뀔 때까지 일일손실·이익반납 킬이 발동하지 않는다. 연속손절은 `is_loss` 기본 판정 `NaN < −ε` 이 False 라 **승으로 세어** 카운터까지 리셋된다.
   - 트리거: 장부가 체결가 누락으로 `realized=NaN` 을 내는 경우 `record_trade(float('nan'), on=today)`.
   - 제안: `math.isfinite(pnl_krw)` 가 아니면 `ValueError` 를 내거나 fail-closed(킬)한다. 유한 입력에는 출력이 바뀌지 않는다.

3. **[Low] 설정 검증이 없다 — `profit_giveback_ratio ≥ 1` 이면 이익이 나는 순간 킬된다** — `killswitch.py:56-73`, `:172-175`
   - 문제: `ratio = 1.0` 이면 `realized ≤ peak·1 + ε` 가 `realized == peak` 일 때 참이다. 첫 이익 청산 직후 바로 `profit_giveback` 킬이 된다. `ratio > 1` 도 같다. 단위를 퍼센트로 착각한 `daily_loss_limit_pct=2`(=200%)도 막지 않는다.
   - 트리거: `KillSwitchConfig(profit_giveback_ratio=1.0)` 에서 `record_trade(+1000, today)` 를 하면 `"profit_giveback"`.
   - 제안: `__post_init__` 에서 `0 ≤ ratio < 1`, `0 ≤ pct < 1`, `max_consecutive_losses ≥ 0` 을 검사한다. 현재 정상 설정에는 출력이 바뀌지 않는다.

4. **[Info] `daily_loss_limit_pct` 는 이름과 달리 분수다** — `killswitch.py:61`, `:72`
   - `abs(capital·pct)` 이므로 2% 는 `0.02` 다. 주석 "자본 대비 %로 한도 산출"이 퍼센트 입력을 연상시킨다. docstring 에 "분수(0.02 = 2%)"를 명시하는 것이 좋다.

5. **[Info] 재시작 시 상태 소실** — `killswitch.py:84-93`
   - guide.md 가 이미 후속 과제로 적은 내용이다. 그날 일일손실로 킬된 데몬이 재시작되면 새 인스턴스는 `killed=False`, `realized=0` 에서 시작한다. 고정 정지 파일만 살아남는다. 복원 API(`to_state()`/`from_state()`)와 원자적 상태 파일(임시 파일 + `os.replace`)을 붙이는 것이 자연스러운 다음 단계다.

6. **[Info] 비고정 정지 파일이 있는 동안에는 다른 트리거를 평가하지 않는다** — `killswitch.py:182-184`
   - 원본 elif 순서를 보존한 것이다. 파일이 있는 동안 일일손실 한도를 넘어도 `killed` 가 세워지지 않는다. 파일을 지운 뒤 첫 판정에서 고정 킬이 된다. 의도된 동작이고 주석에 적혀 있다. 운영자가 "파일을 지우면 재개"를 기대하면 바로 다른 킬이 걸릴 수 있다는 점을 운영 문서에 남기는 것이 좋다.

## 8. 테스트 커버리지

`tests/risk/test_killswitch.py` (257줄):

| 경로 | 테스트 |
|---|---|
| 사유 문자열 | `test_reason_strings_match_scalp_it` (`:29`) |
| 기본 끔 | `test_everything_off_by_default` (`:34`) |
| 일일손실·경계 포함·pct 우선 | `test_daily_loss_limit_triggers_on_third_loss` (`:43`), `test_daily_loss_limit_boundary_is_inclusive` (`:52`), `test_pct_limit_takes_precedence` (`:58`) |
| 고정 킬 | `test_kill_is_sticky_even_after_recovery` (`:69`) |
| 연속손절·승 리셋·0=승·is_loss·순서 | `:78`, `:84`, `:94`, `:100`, `:107` |
| 분할 실현 | `test_partial_realized_does_not_touch_streak` (`:113`) |
| 날짜 리셋·첫 관측·datetime | `:124`, `:135`, `:141` |
| 정지 파일(고정·없음·삭제 후 유지·비고정·연속보다 우선) | `:151`, `:158`, `:163`, `:173`, `:187` |
| force_stop 덮기 | `:194` |
| 이익반납(발동·얕은 반납·작은 정점·기본 끔·순서·정점 추적) | `:207`, `:213`, `:219`, `:225`, `:231`, `:239` |
| refresh | `test_refresh_rejudges_without_observing_a_date` (`:249`) |

그 밖에 `tests/execution/test_oms.py` 가 OMS 배선(매수 차단, 체결 → record_*)을 확인한다. `tests/backtest/test_replay.py` 가 리플레이 경로를 확인한다.

테스트하지 않는 경로:
- 과거 날짜 입력에 의한 리셋(소견 1).
- NaN 손익(소견 2), `ratio ≥ 1`·잘못된 단위 설정(소견 3).
- `stop_file` 경로의 권한 오류(`Path.exists` 예외) 처리.
- `daily_loss_limit_krw=None` + `pct=None` 조합(코드상 `abs(None or 0.0)` = 0 → 끔).
