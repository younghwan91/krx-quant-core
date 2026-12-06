# `src/krx_quant_core/execution/guards.py` — 심층 리뷰

> 기준 커밋 c25c58d · 272줄 · 실계좌 제출 전 마지막 판정(순수 판정 함수 + 일일 횟수·동적 매수차단을 든 `OrderGuard`)

## 1. 역할과 위치

- 계층: `execution` 의 판정층. scalp-it `OrderGuardConfig`·`guard_reason`·일일 카운터를 **판정 순서·사유 문자열까지** 그대로 옮겼다(`guards.py:3-6`). 사유 문자열은 주문 로그에 남아 사고 추적에 쓰이므로 글자 변경도 동작 변경이다.
- 의존: `market.codes.normalize_code`(`:33`), `market.session.now_kst`(`:34`), `.orders.OrderIntent`(`:35`).
- 이 모듈을 임포트하는 곳:
  - `src/krx_quant_core/execution/__init__.py:13-19`, `oms.py:49`(`OrderGuard`).
  - `src/krx_quant_core/backtest/replay.py:32`(`OrderGuard, OrderGuardConfig`; 기본 설정 `_default_guard_config` `replay.py:48-`).
  - 테스트: `tests/execution/test_order_guards.py`(33개), `test_oms.py:17`, `test_engine.py:16`, `tests/backtest/test_replay.py:14`.

판정 순서(`guards.py:8-18`): 0 코드 형식 → 1 블록리스트(양방향) → 1b 동적 보유(매수만) → 2 화이트리스트 → 3 수량(1주 미만 → 하드캡 → 설정 상한) → 4 가격(0 이하 → 밴드) → 5 일일 횟수(총량 → 종목당). 먼저 걸린 사유 하나만 돌려준다.

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `OrderGuardConfig` | `@dataclass(frozen=True)` `(max_qty=1, max_qty_hard_cap=10, price_band_pct=0.03, max_orders_per_code=5, max_orders_total=20, whitelist=frozenset(), blocklist=frozenset())` | — | `ValueError`/`TypeError`(`int()` 변환 실패) | `always_blocked: ClassVar[frozenset[str]]` 는 서브클래스가 채운다. |
| `.with_allowed(codes)` | `-> OrderGuardConfig` | 화이트리스트 확장 사본 | — | `replace` → `__post_init__` 재실행. |
| `.with_blocked(codes)` | `-> OrderGuardConfig` | 블록리스트 확장 사본 | — | |
| `count_limit_reason` | `(config, code, orders_total, orders_by_code) -> str \| None` | 사유 | — | 순수. |
| `evaluate_order` | `(intent, ref_price, config, *, dynamic_buy_block=frozenset(), orders_total=0, orders_by_code=None, code_names=None) -> str \| None` | 사유 | — | 완전 순수 판정. |
| `holdings_block_reason` | `(intent, config, held_or_dynamic, *, code_names=None) -> str \| None` | 사유 | — | 매수만. |
| `OrderGuard` | `OrderGuard(config=None, *, clock=None, code_names=None)` | — | — | 기본 시계 `now_kst`. |
| `.observe_day()` | `-> None` | | — | 날짜 바뀌면 카운터 리셋. |
| `.count_reason(code)` | `-> str \| None` | | — | |
| `.record_order(code)` | `-> None` | | — | 1건 계수. |
| `.allow_codes(codes)` | `-> None` | | — | 화이트리스트 확장. |
| `.block_buys(codes)` | `-> set[str]` | 병합한 정규화 코드 | — | 매수 전용 차단. |
| `.reason(intent, ref_price)` | `-> str \| None` | | — | 정적 + 횟수. |
| `.holdings_reason(intent, held)` | `-> str \| None` | | — | 잔고조회 성공 후. |

## 3. 함수·클래스별 상세

### 3.1 `OrderGuardConfig.__post_init__` (`guards.py:62-74`)
- 단계:
  1. `cap = max(1, int(max_qty_hard_cap))`(`:64-65`).
  2. `max_qty = max(1, min(int(max_qty), cap))`(`:66`) — 설정으로 하드캡을 넘을 수 없다(테스트 `test_order_guards.py:87`).
  3. 블록리스트 = 정규화한 `blocklist` ∪ `type(self).always_blocked`(정규화하지 않음), 빈 문자열 제거(`:68-69`).
  4. 화이트리스트 = 정규화, 빈 값 제거(`:70-74`).
- 엣지: `always_blocked` 는 정규화하지 않고 병합한다 — 서브클래스가 `"A041830"` 처럼 넣으면 그대로 남아 실제 6자리 코드와 매칭되지 않는다(소견 4). `max_orders_*` 와 `price_band_pct` 는 검증하지 않는다 — 음수면 아래 판정이 이상해진다(소견 5).
- frozen dataclass 를 `object.__setattr__` 로 정규화한다(표준 관용구).

### 3.2 `with_allowed(codes)` (`:76-83`), `with_blocked(codes)` (`:85-88`)
- 기존 집합 ∪ 정규화 입력 → `replace`. `replace` 가 `__post_init__` 을 다시 돌리므로 `always_blocked` 병합·정규화가 유지된다. 서브클래스 타입도 유지된다(`replace` 는 `type(self)` 로 만든다).

### 3.3 `_names_for(intent, code_names)` (`:93-94`)
- 명시 표가 있으면 그것, 없으면 `intent.code_names`.

### 3.4 `_static_reason(...)` (`:97-135`)
- 단계(사유 문자열은 코드 그대로):
  1. `not code or len(code) != 6` → `"잘못된 종목코드: {code!r}"`(`:107-108`). 정규화하지 않은 원문 길이를 본다.
  2. `code in g.blocklist` → `"블록리스트 차단(보유/금지 종목{': ' + name}) — {code}"`(`:110-112`). **매수·매도 모두**.
  3. `side == "buy" and code in dynamic_buy_block` → `"실시간 보유종목 차단(매수)…"`(`:114-116`).
  4. `g.whitelist and code not in g.whitelist` → `"화이트리스트 외 종목 — {code} (등록 쌍 후속주만 허용)"`(`:118-119`).
  5. `qty < 1` → `"수량이 1주 미만: …"`, `qty > hard_cap` → `"수량 하드캡(…) 초과: …"`, `qty > max_qty` → `"수량 상한(…) 초과: …"`(`:121-126`).
  6. `price <= 0` → `"지정가가 0 이하: …"`(`:128-129`).
  7. `price_band_pct and ref_price and ref_price > 0` 일 때만 `dev = |price/ref - 1|`, `dev > band + 1e-9` → 밴드 사유(`:130-134`).
  8. `None`(`:135`).
- 엣지 케이스:
  - `ref_price` 가 `None`·0·음수·NaN 이면 밴드가 꺼진다(fail-open, 소견 1).
  - 소문자 코드(`"0155e0"`)는 길이 6 이라 1단계를 통과하고, 정규화(대문자)된 블록리스트·동적 차단과 매칭되지 않는다(소견 2).
  - `intent.price` 가 NaN 이면 6·7단계 비교가 모두 거짓이라 통과한다(`orders.py.md` 소견 1).

### 3.5 `count_limit_reason(config, code, orders_total, orders_by_code)` (`:138-150`)
- `max_orders_total` 이 참이고 `orders_total >= max` 면 총량 사유, 그다음 종목당. 0 은 끔.
- 엣지: 음수 설정은 참이라 `0 >= -1` 로 항상 차단된다(fail-closed).

### 3.6 `evaluate_order(...)` (`:153-171`)
- `_static_reason(...) or count_limit_reason(...)`. 오늘 횟수는 호출부가 넘긴다. 시계를 읽지 않는다.

### 3.7 `holdings_block_reason(intent, config, held_or_dynamic, *, code_names)` (`:174-191`)
- 매수가 아니면 `None`. `code in config.blocklist or code in held_or_dynamic` 이면 `"실시간 보유종목 차단{…} — {code}"`. (정적 판정의 `(매수)` 접미사가 없는 다른 문자열이다 — scalp-it `_preorder_holdings_guard` 원문.)

### 3.8 `OrderGuard.__init__` (`:204-218`)
- `config or OrderGuardConfig()`, `clock or now_kst`, `code_names`, `dynamic_buy_block=frozenset()`, `count_day=None`, `count_total=0`, `count_by_code={}`.

### 3.9 `observe_day()` (`:222-227`)
- `clock().date()` 가 `count_day` 와 다르면 카운터 리셋. 첫 호출도 리셋 경로다.
- 시계는 횟수 판정·기록 때만 읽는다 — 앞 단계에서 막히면 시계를 안 본다(테스트 `test_order_guards.py:250`, 원본과 시계 호출 횟수까지 같음).

### 3.10 `count_reason(code)` (`:229-232`), `record_order(code)` (`:234-238`)
- `observe_day` 후 판정 / `count_total += 1`, `count_by_code[code] += 1`. `code` 는 정규화하지 않는다.
- `record_order` 는 dry-run 도 센다(원본 규약, `:235`). 매니저가 언제 부르는지는 `oms.py:261-270`, `316-325`.

### 3.11 `allow_codes(codes)` (`:242-246`)
- 목록이 비지 않았으면 `config = config.with_allowed(set(codes))`. 설정 객체를 통째로 바꾼다.

### 3.12 `block_buys(codes)` (`:248-252`)
- 정규화한 코드를 `dynamic_buy_block` 에 합집합으로 더하고 그 집합을 돌려준다. **빼는 메서드가 없다**(소견 3).

### 3.13 `reason(intent, ref_price)` (`:256-261`)
- `_static_reason(..., self.dynamic_buy_block, names) or self.count_reason(intent.code)`. 매니저의 매수 판정(`oms.py:254`)과 `guard_sells` 청산 판정(`oms.py:301`)이 부른다.

### 3.14 `holdings_reason(intent, held)` (`:263-272`)
- 매수가 아니면 `None`. `held` 가 비지 않으면 `block_buys(held)`(병합) 후 `holdings_block_reason(intent, config, dynamic_buy_block)`.

## 4. 데이터 흐름 명세

```
OrderManager.buy(code, qty, price, ref_price)
  ├─ kill.check                                     oms.py:250-253
  ├─ OrderGuard.reason(intent, ref_price)           guards.py:256-261
  │    ├─ _static_reason  (0 → 1 → 1b → 2 → 3 → 4)  guards.py:97-135
  │    └─ count_reason → observe_day → count_limit_reason   guards.py:229-232, 138-150
  ├─ [preorder_holdings_check]
  │    broker.holdings().keys() → OrderGuard.holdings_reason   oms.py:273-279, guards.py:263-272
  │        └─ block_buys(held) → dynamic_buy_block ∪= held
  └─ 통과 → broker.submit → (ok | unknown) → record_order(code)   oms.py:269-270
OrderManager.sell  (기본 guard_sells=False → 이 모듈을 거치지 않는다)
```

상태 표(`OrderGuard` 의 일일 카운터):

| 상태 | 이벤트 | 다음 상태 |
|---|---|---|
| `count_day=None` | `observe_day`(첫 호출) | `count_day=오늘`, 카운터 0 |
| `count_day=D` | `observe_day`, 오늘≠D | `count_day=오늘`, 카운터 0 |
| `count_day=D` | `record_order(code)` | `count_total+1`, `count_by_code[code]+1` |
| 임의 | `block_buys(codes)` | `dynamic_buy_block ∪= normalize(codes)`(리셋 없음) |
| 임의 | `allow_codes(codes)` | `config.whitelist ∪= normalize(codes)`(리셋 없음) |

## 5. 상태·동시성·I/O

- 상태: `config`(교체 가능), `dynamic_buy_block`, `count_day`·`count_total`·`count_by_code`. 메모리만 — 재시작하면 일일 횟수가 0 부터 다시 센다.
- 잠금 없음. 판정(`reason`)과 계수(`record_order`)가 분리돼 있어 두 스레드가 동시에 판정을 통과하면 상한을 1건 넘길 수 있다(매니저의 단일 스레드 전제, `oms.py.md` 소견 1).
- I/O 없음. 시계 주입.

## 6. 불변 조건과 계약

| 규칙 | 위치 |
|---|---|
| 하드캡은 설정으로 못 넘는다 | `__post_init__` `:64-66` |
| `always_blocked` 는 무슨 설정이든 블록리스트에 병합 | `:68-69`; `replace` 후에도 재병합 |
| 동적 보유 차단은 매수에만(청산 매도는 막지 않는다, N-1) | `:114`, `:186`, `:265` |
| 블록리스트는 양방향 | `:110` — 단, 매니저 기본값에선 청산이 가드를 거치지 않으므로 블록리스트도 청산을 막지 않는다(`oms.py:300`) |
| 사유 문자열 불변 | `:108-134`, `:147-149`, `:190` — 테스트 `test_order_guards.py:126`, `test_oms.py:91` |
| dry-run 에서도 가드를 돌린다 | `evaluate_order` docstring `:163`; 매니저는 dry-run 여부와 무관하게 `reason` 을 부른다(`oms.py:254`) |
| 킬은 청산을 막지 않는다·재시도 금지·`fills_verified` | 이 파일 밖 |

## 7. 리뷰 소견

1. **[Low] 참조가가 `None`·0·NaN 이면 가격 밴드가 조용히 꺼진다(fail-open)** — `guards.py:130`.
   - 문제: `g.price_band_pct and ref_price and ref_price > 0` 이라 밴드를 켜 둔 설정에서도 참조가가 무효면 판정 없이 통과한다. `PaperBroker` docstring(`paper.py:44-45`)이 말하듯 호가창이 비면 호출자가 0 을 채워 보낼 수 있고, 엔진은 봉·체결틱에 NaN 호가를 쓴다(`engine.py:137`, `144`). 전략이 `ref_price=ev.ask`(guide 예시)로 넘기면 그 순간 밴드가 사라진다. NaN 은 `ref_price and …` 에서 참으로 평가된 뒤 `ref_price > 0` 이 거짓이라 꺼진다.
   - 제안: 기본 동작(원본 보존)은 그대로 두고 `OrderGuardConfig.require_ref_price: bool = False` 를 새로 둬서, 밴드가 켜져 있고 참조가가 유한 양수가 아니면 `"참조가 없음 — 밴드 판정 불가"` 로 막게 한다.

2. **[Low] 소문자 코드는 정규화된 블록리스트·동적 매수차단을 우회한다** — `guards.py:107-116`.
   - 문제: 블록리스트·화이트리스트·동적 차단은 `normalize_code`(대문자화, `market/codes.py:57`)로 저장되지만 판정은 `intent.code` 원문으로 한다. 알파벳이 섞인 코드(예: `0155E0`)를 전략이 `"0155e0"` 으로 넘기면 길이 6 이라 1단계를 통과하고, 블록리스트(`"0155E0"`)와 매칭되지 않는다. 화이트리스트가 비어 있으면(기본값) 그대로 통과한다.
   - 제안: 멤버십 비교에만 `normalize_code(intent.code)` 를 쓰고 사유 문자열에는 원문을 그대로 쓴다(사유 글자 불변). 또는 1단계에서 `code != normalize_code(code)` 면 형식 오류로 막는 옵션을 둔다.

3. **[Low] `dynamic_buy_block` 은 단조 증가하고 날짜 리셋도 없다** — `guards.py:215`, `:248-252`, `:268-269`.
   - 문제: `preorder_holdings_check=True` 매니저에서 한 번 보유로 잡힌 종목은 청산 뒤에도 프로세스 수명 동안 매수가 막힌다. 날짜가 바뀌어도 `observe_day` 는 카운터만 리셋한다. 공유 계좌에선 다른 데몬의 보유도 이 집합에 들어가 영구 매수 차단이 된다. 장중에만 도는 데몬이면 하루 안에서 끝나지만, 다일 상주 데몬이면 차단이 누적된다. 원본 scalp-it 규약과 같은지(재진입 금지 의도인지)는 이 레포에서 확인할 수 없다.
   - 제안: 의도라면 docstring 에 "프로세스 수명 동안 유지"를 적는다. 아니라면 `observe_day` 에서 같이 비우는 옵션을 새로 둔다(기본 불변).

4. **[Info] `always_blocked` 는 정규화하지 않고 병합한다** — `guards.py:68`. 서브클래스가 `"A041830"` 같은 접두 형식을 넣으면 실제 판정에서 매칭되지 않는다. 다른 두 집합은 정규화하므로 비대칭이다. `{normalize_code(c) for c in type(self).always_blocked}` 로 바꾸면 이미 6자리인 입력의 결과는 같다.

5. **[Info] 음수 설정값은 검증하지 않는다** — `guards.py:56-58`, `:146-148`. `max_orders_total=-1` 은 모든 매수를 막고(fail-closed), `price_band_pct=-0.01` 은 `dev > -0.01+1e-9` 가 언제나 참이라 모든 주문을 막는다. 둘 다 안전 쪽이지만 사유 문자열이 원인을 알려 주지 않는다.

6. **[Info] 가드 시계와 매니저 시계가 같아야 한다는 규약은 코드로 강제되지 않는다** — `oms.py:176-177`, `guards.py:212`. 다른 시계를 주면 킬 날짜와 횟수 리셋 날짜가 어긋난다. `replay.py` 는 같은 `clock` 을 쓴다.

## 8. 테스트 커버리지

`tests/execution/test_order_guards.py`(360줄, 33개): 기본값(`:66`), 서브클래스 `always_blocked`(`:74`), 하드캡(`:87`), 정규화(`:93`), `with_allowed`(`:100`), 닮은 코드 구분(`:106`), 보유 하드 차단·매도 차단(`:115`, `:121`), 사유 이름(`:126`), 동적 매수차단(`:139`), `holdings_reason`(`:147`, `:156`), 화이트리스트(`:164`, `:171`), 수량 순서(`:182`), 밴드(`:190`, `:199`), 잘못된 코드(`:207`), 판정 순서(`:212`), 횟수(`:221`, `:232`, `:239`), 시계 호출 횟수(`:250`), KST 시계(`:265`), 0=끔(`:271`), `evaluate_order`(`:276`).

간접: `test_oms.py:91`(사유 글자 불변), `:104`(청산은 가드 무관), `:630`(주문 직전 잔고), `:652`(`guard_sells`).

테스트되지 않은 경로: NaN 참조가, 소문자 코드, `always_blocked` 의 접두 형식, 음수 설정, `dynamic_buy_block` 의 다일 지속.
