# `src/krx_quant_core/execution/orders.py` — 심층 리뷰

> 기준 커밋 c25c58d · 185줄 · 주문 값 객체(`OrderIntent`·`OrderResult`)와 취소·정정 바디 빌더, `OrderBlocked` 예외

## 1. 역할과 위치

- 계층: `execution` 의 값 객체층. scalp-it `adapters/kiwoom_order.py` 의 순수 부분을 동작 그대로 옮겼다(`orders.py:3-4`). HTTP·토큰·잔고조회는 없다.
- 의존: `.kiwoom_spec` 상수·`validate_order_body`(`orders.py:24-32`)만. `.events` 를 임포트하지 않는다.
- 이 모듈을 임포트하는 곳:
  - `src/krx_quant_core/execution/__init__.py:23` — `OrderBlocked, OrderIntent, OrderResult, cancel_body, modify_body`.
  - `broker.py:12`, `guards.py:35`, `oms.py:50`, `paper.py:36`, `kiwoom_broker.py:97`.
  - 테스트: `tests/execution/test_order_guards.py`(`:286-350` 이 값 객체 직접 검사), `test_kiwoom_order_bodies.py`, `test_kiwoom_broker.py:18`, `test_oms.py:24`, `test_paper.py:12`.
- 원본과의 차이 둘(`orders.py:6-13`): 종목명 표를 `code_names` 클래스 변수로 받는다, 알 수 없는 매매구분에 `KiwoomError` 대신 같은 메시지의 `ValueError`.

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `OrderBlocked` | `class OrderBlocked(Exception)` | — | — | 코어는 던지지 않는다. scalp-it 다중상속용. |
| `cancel_body` | `(org_ord_no: str, code: str, qty: int, exchange: str = "KRX") -> dict[str, str]` | kt10003 바디 | `InvalidOrderBody`, `ValueError`(`int(qty)`) | 필드 `dmst_stex_tp·orig_ord_no·stk_cd·cncl_qty`. 실주문 미확인. |
| `modify_body` | `(org_ord_no, code, qty, price, exchange="KRX", cond_price=None) -> dict[str, str]` | kt10002 바디 | 위와 같다 | 브로커에 정정 메서드가 없다 — 소비 레포용. |
| `OrderIntent` | `@dataclass(frozen=True)` `(side, code, qty, price, exchange="KRX")` | — | — | 생성 시 검증 없음. |
| `OrderIntent.code_names` | `ClassVar[Mapping[str, str]]` = 빈 `MappingProxyType` | — | — | 서브클래스가 덮는다. |
| `.api_id()` | `-> str` | `"kt10000"`/`"kt10001"` | `ValueError("알 수 없는 매매구분: …")` | |
| `.body()` | `-> dict[str, str]` | 매수/매도 바디 | `ValueError`(qty/price 를 int 로 못 바꿀 때) | 검증하지 않는다(브로커가 한다). |
| `.cancel_body(org_ord_no)` | `-> dict[str, str]` | 취소 바디 | `InvalidOrderBody` | `cncl_qty = self.qty`. |
| `.modify_body(org_ord_no)` | `-> dict[str, str]` | 정정 바디 | `InvalidOrderBody` | |
| `.describe()` | `-> str` | 사람용 한 줄 | — | |
| `OrderResult` | `@dataclass` `(intent, dry_run, submitted, blocked=False, blocked_reason="", ord_no=None, return_code=None, return_msg="")` | — | — | 가변. |
| `OrderResult.ok` | property `-> bool` | | — | |
| `OrderResult.to_record(ts=None)` | `-> dict[str, Any]` | 주문 로그 한 줄 | — | 비밀 없음. |

## 3. 함수·클래스별 상세

### 3.1 `OrderBlocked` (`orders.py:37-42`)
- 평범한 `Exception`. 코어 안에서 `raise OrderBlocked` 하는 곳은 없다 — 코어의 차단은 예외가 아니라 `OrderResult(blocked=True)` 다(`oms.py:470-477`). 소비 레포가 `class OrderBlocked(core.OrderBlocked, KiwoomError)` 로 쓰는 호환 지점이다(테스트 `test_order_guards.py:350`).

### 3.2 `cancel_body(org_ord_no, code, qty, exchange)` (`orders.py:45-67`)
- 단계: `{"dmst_stex_tp": exchange, "orig_ord_no": str(org_ord_no), "stk_cd": code, "cncl_qty": str(int(qty))}`(`:60-65`) → `validate_order_body(CANCEL_API_ID, body)`(`:66`) → 반환.
- 엣지 케이스:
  - `qty=0` → `"0"` = 공식 스펙상 잔량 전부(실주문 미확인).
  - `org_ord_no` 가 `None` 이면 `"None"` 문자열이 되어 검증을 통과한다(빈 값 검사는 `None`/`""` 만 본다). 호출부(`OrderManager.cancel`)는 `str` 을 받으므로 실사용 경로에선 드물다(소견 3).
  - `code` 는 정규화하지 않는다.
  - 인자 이름 `org_ord_no` 는 옛 필드명 그대로지만 바디 키는 `orig_ord_no` 다(호환용, `:57`).
- 부수효과: 없음.

### 3.3 `modify_body(...)` (`orders.py:70-94`)
- `{"dmst_stex_tp", "orig_ord_no", "stk_cd", "mdfy_qty": str(int(qty)), "mdfy_uv": str(int(price))}` + `cond_price` 가 있으면 `"mdfy_cond_uv"`(`:84-92`) → 검증(`:93`).
- 코어의 `Broker` 프로토콜·`KiwoomBroker` 에는 정정 메서드가 없어 이 함수는 코어 안에서 쓰이지 않는다(`OrderIntent.modify_body` 를 통해서만, 테스트 `test_kiwoom_order_bodies.py:79-93`).

### 3.4 `OrderIntent` (`orders.py:97-139`)
- 필드: `side`(`"buy"|"sell"`, 취소 기록용 `"cancel"` 도 주석에 언급, `:104`), `code`, `qty`, `price`, `exchange="KRX"`. frozen 이라 해시 가능.
- `api_id()`(`:110-115`): `buy` → `BUY_API_ID`, `sell` → `SELL_API_ID`, 그 밖 `ValueError`.
- `body()`(`:117-125`): `{"dmst_stex_tp", "stk_cd", "ord_qty": str(int(qty)), "ord_uv": str(int(price)), "trde_tp": TRDE_TP_LIMIT}`. 지정가만. 여기서는 검증하지 않고 `KiwoomBroker.submit` 이 검증한다(`kiwoom_broker.py:192`).
- `cancel_body(org_ord_no)`(`:127-129`): 모듈 함수에 `self.code, self.qty, self.exchange` 를 넘긴다 — **원주문 수량**이 `cncl_qty` 가 된다.
- `modify_body(org_ord_no)`(`:131-133`): 정정 후 수량·가격 = `self.qty`, `self.price`.
- `describe()`(`:135-139`): `kind = "매수" if side == "buy" else "매도"` — `side="cancel"` 도 "매도"로 표시된다(소견 2). 이름이 있으면 `이름(코드)`, `price` 를 `:,` 서식으로.
- 엣지: `qty`·`price` 에 `float` 이 오면 `int()` 로 절사된다(`body()`). `price` 가 `float('nan')` 이면 `int()` 가 `ValueError`. 생성 시 타입 검사가 없으므로 이런 값은 제출 단계에서 처음 터진다 — `KiwoomBroker.submit` 의 `intent.body()`(`kiwoom_broker.py:191`)가 try 밖이라 예외가 매니저로 가고, 매니저는 UNKNOWN 으로 기록한다(`oms.py:265-268`). 실제로는 POST 전이다.

### 3.5 `OrderResult` (`orders.py:142-185`)
- `ok`(`:155-162`): `blocked` → `False`; `dry_run` → `True`; 그 밖 `submitted and return_code == 0`.
  - dry-run 은 `submitted=False` 여도 `True` 다. `OrderManager` 가 이를 "통과"로 세는 근거(`oms.py:269`).
  - `OrderManager._errored` 는 이 성질 때문에 `dry_run=False` 로 만든다(`oms.py:481-486`).
- `to_record(ts=None)`(`:164-185`): `ts` 기본값은 `datetime.now()`(naive, 호스트 KST 가정, `:170`). 키: `ts, side, code, name, qty, price, exchange, dry_run, submitted, blocked, blocked_reason, ord_no, return_code` + `return_msg` 는 비어 있지 않을 때만(`:184`, 기존 로그 줄 모양 보존). 토큰·계좌번호는 없다.
- `OrderManager._finish` 는 `ts=self._clock()` 을 넘기므로(`oms.py:502`) 기본값은 직접 호출에서만 쓰인다.

## 4. 데이터 흐름 명세

```
OrderManager.buy/sell(code, qty, price)
  └─ OrderIntent(side, code, qty, price)                          oms.py:249, 299
       ├─ guards: intent.code / qty / price / side / code_names   guards.py:97-135
       ├─ KiwoomBroker.submit:  intent.api_id() + intent.body()   kiwoom_broker.py:191-197
       │     요청 바디: dmst_stex_tp · stk_cd · ord_qty · ord_uv · trde_tp="0"
       ├─ KiwoomBroker.cancel:  intent.cancel_body(ord_no)        kiwoom_broker.py:207
       │     요청 바디: dmst_stex_tp · orig_ord_no · stk_cd · cncl_qty=str(intent.qty)
       └─ PaperBroker.submit: intent 를 큐에 보관                   paper.py:107
  ← OrderResult(intent, dry_run, submitted, blocked, ord_no, return_code, return_msg)
       ├─ ok / _is_unknown → OrderStatus                          oms.py:140-162
       └─ to_record(ts=clock()) + status → order_log JSONL        oms.py:502-505
```

바디 필드 표(코드 그대로):

| 빌더 | TR | 필드(순서) | 값 출처 |
|---|---|---|---|
| `OrderIntent.body` | kt10000/kt10001 | `dmst_stex_tp`, `stk_cd`, `ord_qty`, `ord_uv`, `trde_tp` | `exchange`, `code`, `str(int(qty))`, `str(int(price))`, `"0"` |
| `cancel_body` | kt10003 | `dmst_stex_tp`, `orig_ord_no`, `stk_cd`, `cncl_qty` | `exchange`, `str(org_ord_no)`, `code`, `str(int(qty))` |
| `modify_body` | kt10002 | `dmst_stex_tp`, `orig_ord_no`, `stk_cd`, `mdfy_qty`, `mdfy_uv`[, `mdfy_cond_uv`] | 위와 같은 방식 |

## 5. 상태·동시성·I/O

- `OrderIntent` 는 불변. `OrderResult` 는 가변이지만 생성 뒤 코어가 고치지 않는다.
- I/O·스레드 없음. `to_record` 가 시계를 읽는 것(기본값)이 유일한 외부 의존이다.

## 6. 불변 조건과 계약

| 규칙 | 위치 |
|---|---|
| 지정가만 낸다(시장가 미확인) | `body()` 의 `trde_tp: TRDE_TP_LIMIT`(`orders.py:124`) |
| 취소·정정 바디는 만들 때 공식 필드로 검증 | `orders.py:66`, `:93` |
| 예외 결과가 dry-run 통과로 읽히지 않게 | `ok` 의 판정 순서(`:158-162`)에 기대어 `oms.py:483-486` 이 `dry_run=False` 로 만든다 |
| 주문 로그에 비밀 없음 | `to_record` 키 목록(`:169-185`) |
| 재시도 금지·킬 비차단·`fills_verified`·토큰 | 이 파일 밖(값 객체층) |

## 7. 리뷰 소견

1. **[Low] `OrderIntent` 는 생성 시 타입·범위를 검사하지 않아, 잘못된 값이 "POST 전 실패"인데도 UNKNOWN 으로 기록된다** — `orders.py:97-125`, `kiwoom_broker.py:191`, `oms.py:265-268`.
   - 문제: `price=float("nan")` 같은 값은 가드의 `intent.price <= 0`(`guards.py:128`)을 통과하고(NaN 비교는 거짓), 밴드 검사도 NaN 편차라 통과한다. 그 뒤 `KiwoomBroker.submit` 의 `intent.body()` 에서 `int(nan)` 이 `ValueError` 를 내고, 매니저는 이를 UNKNOWN(나갔는지 모름)으로 기록하고 한도를 센다. 실제로는 아무것도 나가지 않았다.
   - 제안: `OrderIntent.__post_init__` 에 손대면 수치 동일성 계약(서브클래스·기존 호출)에 영향이 있으므로, 대신 가드 `_static_reason` 에 `isinstance(price, int)`/유한성 검사를 새 옵션으로 두거나, 매니저가 `body()` 실패를 BLOCKED 로 분류하도록 한다(`oms.py.md` 소견 5 와 같은 방향).

2. **[Low] `describe()` 는 `side="cancel"` 을 "매도"로 표시한다** — `orders.py:136`. 필드 주석(`:104`)은 취소 기록용 `"cancel"` 을 허용한다고 적는다. 그 intent 로 `describe()` 를 부르면 "매도 지정가 …"가 찍혀 사람이 로그를 오독할 수 있다. `api_id()` 는 같은 입력에 `ValueError` 를 내므로 두 메서드의 취급이 다르다. `{"buy": "매수", "sell": "매도"}.get(side, side)` 로 바꾸면 기존 두 값의 출력은 그대로다.

3. **[Info] `cancel_body` 는 `org_ord_no=None` 을 `"None"` 으로 바꿔 검증을 통과시킨다** — `orders.py:62`, `kiwoom_spec.py:192`. 매니저 경로는 `ord_no: str` 를 받으므로 드물지만, `OrderResult.ord_no`(Optional)를 그대로 넘기는 소비 코드라면 `"None"` 이 키움으로 나간다. `str()` 전에 빈 값 검사를 더하면 기존 정상 입력의 출력은 같다.

4. **[Info] `cancel_body` 의 수량은 원주문 수량이다** — `orders.py:127-129`. 부분 체결 뒤에는 잔량과 다르다(`kiwoom_broker.py.md` 소견 8).

5. **[Info] `to_record` 기본 `ts` 는 naive 로컬 시각이다** — `orders.py:170`. 매니저는 시계(`now_kst`, tz-aware)를 넘기므로 매니저 로그는 `+09:00` 이 붙고, 직접 호출 로그는 붙지 않는다. 원본 동작 보존이 이유라 그대로 둘 만하다.

## 8. 테스트 커버리지

- `tests/execution/test_order_guards.py`: `api_id`·`body`·알 수 없는 매매구분 `ValueError`(`:286`), 취소 바디 정확 일치(`:297`), `describe`(`:310`), `ok`(`:317`), `to_record`(`:327`, `:339`), `OrderBlocked` 혼합(`:350`).
- `tests/execution/test_kiwoom_order_bodies.py`: 매수·매도 필수 필드(`:61`), 취소(`:70`), 정정(`:79`), 서브클래스 옛 바디가 브로커에서 막힘(`:141`), rc·msg 기록(`:160`).
- 테스트되지 않은 경로: `describe()` 의 `"cancel"`, 비정수·NaN `qty`/`price`, `cancel_body(None, …)`.
