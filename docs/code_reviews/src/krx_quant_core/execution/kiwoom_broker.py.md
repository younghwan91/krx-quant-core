# `src/krx_quant_core/execution/kiwoom_broker.py` — 심층 리뷰

> 기준 커밋 c25c58d · 468줄 · `kiwoom_client.KiwoomAPI` 호환 객체를 `Broker` 프로토콜로 감싸는 실매매 어댑터(코어에서 실계좌 HTTP 를 부르는 유일한 파일)

## 1. 역할과 위치

- 계층: `execution` 의 브로커 어댑터층. `OrderManager`(`oms.py`)가 `Broker` 프로토콜로만 부르고, 이 클래스가 `api.order.*`·`api.account.*` 로 변환한다. HTTP·토큰·레이트리밋은 주입된 `api`(kiwoom-client) 몫이고, 이 파일은 바디 조립·검증·응답 파싱·누적 체결 차분만 한다.
- 의존: `logging`, `datetime.date`(`kiwoom_broker.py:83-85`), `market.codes.normalize_code`(`:87`), `market.session.now_kst`(`:88`), `.events.{Fill, Holding, OpenOrder, normalize_ord_no}`(`:89`), `.kiwoom_spec.{BALANCE_ROWS_KEY, CANCEL_API_ID, UNFILLED_ROWS_KEY, strip_sign, validate_order_body}`(`:90-96`), `.orders.{OrderIntent, OrderResult}`(`:97`). `kiwoom_client` 는 임포트하지 않는다(덕타이핑).
- 이 모듈을 임포트하는 곳:
  - `src/krx_quant_core/execution/__init__.py:20` — `KiwoomBroker` 재수출.
  - `tests/execution/test_kiwoom_broker.py`(44개), `tests/execution/test_kiwoom_order_bodies.py:141-171`, `tests/execution/test_oms.py:523-555`(지역 임포트), `tests/execution/test_engine.py:173`.
  - `src/` 의 다른 모듈·`scripts/` 는 임포트하지 않는다. 실사용은 소비 레포(scalp-it·daytrade-it 데몬)다.

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `KiwoomBroker` | `KiwoomBroker(api: Any, *, dry_run: bool = True, fills_verified: bool = False)` | 인스턴스 | — | 생성 시 네트워크 호출 없음. |
| `.dry_run` | property | `bool` | — | `OrderManager._dry_run` 이 `getattr` 로 읽는다(`oms.py:238`). |
| `.submit` | `(intent: OrderIntent) -> OrderResult` | 결과 | `InvalidOrderBody`(POST 전), `ValueError`(`intent.api_id()` 의 알 수 없는 side) | 전송 예외는 결과로 감싼다. 재시도 없음. |
| `.cancel` | `(ord_no: str, intent: OrderIntent) -> OrderResult` | 결과 | `InvalidOrderBody` | 재시도 없음. `cncl_qty = intent.qty`. |
| `.holdings` | `() -> dict[str, Holding]` | 코드→보유 | 두 번째 조회 예외, 응답 파싱 `ValueError`/`AttributeError` | 수량 0 행 제외. |
| `.open_orders` | `() -> list[OpenOrder]` | 미체결 | 위와 같다 | 판별 실패 행은 버리고 `skipped_rows` 증가. |
| `.prime` | `() -> None` | — | 조회 예외 | `fills_verified=False` 면 무동작. 프로토콜 밖 메서드. |
| `.poll_fills` | `() -> list[Fill]` | 새 체결 | 조회 예외 | `fills_verified=False` 면 `[]`. |
| `.skipped_rows` | `int` 속성 | — | — | 판별 실패 누계(미체결+체결 공용). |
| `FILLED_ROWS_KEY` | `"cntr"` 모듈 상수 | — | — | 미검증. `__all__` 밖. |

비공개: `_FILLED_QUERY_BODY`, `_SELL_TP_CODES`, `_first`, `_side_from_row`, `_result_from_exception`, `_result_from_response`, `_read`, `_fills_enabled`, `_reset_if_new_day`, `_diff_fills`, `_strip_sign_float`, `_log`.

## 3. 함수·클래스별 상세

### 3.1 모듈 상수 (`kiwoom_broker.py:101-117`)

- `_log = logging.getLogger(__name__)`(`:101`) — 경고 두 곳(`:352`, `:399`)에서만 쓴다.
- `FILLED_ROWS_KEY = "cntr"`(`:104`) — `ka10076` 응답 리스트 키. 미검증.
- `_FILLED_QUERY_BODY`(`:107-113`) — `{"stk_cd": "", "qry_tp": "0", "sell_tp": "0", "ord_no": "", "stex_tp": "0"}`. 미검증. 모듈 수준 가변 dict 이지만 `**` 로 풀어 넘기므로 호출이 원본을 바꾸지 않는다.
- `_SELL_TP_CODES = {"1": "sell", "2": "buy"}`(`:117`) — 키움 관례 추정, 미확인.

### 3.2 `_first(row, *keys)` (`:120-130`)
- 목적: 미검증 필드명 후보를 순서대로 시도한다.
- 단계: 각 키에 대해 `row.get(key)` 가 `None`·`""` 가 아니면 반환(`:126-129`). 모두 없으면 `None`(`:130`).
- 엣지: 값 `0`·`"0"` 은 유효로 친다. `row` 가 dict 가 아니면 `AttributeError`.

### 3.3 `_side_from_row(row)` (`:133-151`)
- 목적: 매수/매도 판별. 모르면 `None`(추측 금지).
- 단계:
  1. `io_tp_nm`, `sell_tp_nm` 순으로 텍스트가 있으면 `"매도"` 포함 → `"sell"`, `"매수"` 포함 → `"buy"`(`:138-145`). `"매도"` 를 먼저 본다.
  2. 두 텍스트 필드 모두 판별 실패면 `sell_tp` 코드값을 `_SELL_TP_CODES` 로 매핑(`:146-150`).
  3. 실패면 `None`(`:151`).
- 엣지: 첫 텍스트 필드가 있지만 "매수"/"매도" 어느 것도 없으면(예: `"보통"`) 다음 후보로 넘어간다(루프 계속). `trde_tp` 는 주문유형이라 일부러 후보에서 뺐다(docstring `:57-59`, 테스트 `test_kiwoom_broker.py:495`).

### 3.4 `KiwoomBroker.__init__` (`:162-174`)
- 필드: `_api`, `_dry_run`, `_fills_verified`, `_warned_unverified=False`, `_cum_filled: dict[str, int]`(정규화 주문번호 → 누적 체결수량), `_fills_date: date | None`, `skipped_rows=0`.
- 기본값이 안전 쪽이다: `dry_run=True`, `fills_verified=False`.

### 3.5 `dry_run` property (`:176-179`)
- 읽기 전용. 생성 뒤 바꿀 공개 경로가 없다.

### 3.6 `submit(intent)` (`:183-200`)
- 목적: 신규 지정가 주문 1회 제출.
- 단계:
  1. `body = intent.body()`(`:191`) — `{dmst_stex_tp, stk_cd, ord_qty, ord_uv, trde_tp="0"}`(`orders.py:117-125`).
  2. `validate_order_body(intent.api_id(), body)`(`:192`) — dry-run 보다 **먼저**. 실패면 `InvalidOrderBody` 를 그대로 올린다(아무것도 안 나갔다). `side` 가 `"buy"`/`"sell"` 이 아니면 `intent.api_id()` 가 `ValueError`(`orders.py:115`).
  3. `dry_run` 이면 `OrderResult(dry_run=True, submitted=False)`(`:193-194`).
  4. `fn = api.order.buy_order if side == "buy" else api.order.sell_order`(`:195`).
  5. `resp = fn(**body)` **한 번**(`:196-197`). 예외면 `_result_from_exception(…, fallback_ord_no=None)`(`:198-199`).
  6. 정상 반환이면 `_result_from_response(…, fallback_ord_no=None)`(`:200`).
- 엣지 케이스:
  - **네트워크 타임아웃**: `kiwoom_client` 가 던지는 예외에 `.code` 가 없으면 `return_code=None` → 매니저가 UNKNOWN. 재시도 없음(테스트 `:135`).
  - **키움 거부(rc≠0)**: `KiwoomAPIError(code, message, response)` 로 오면 `return_code=int(code)` → 매니저가 REJECTED(테스트 `:378`).
  - **응답 모양 이상**: `_result_from_response` 의 폴백(아래).
  - **dry-run 에서도 바디 검사 실패는 예외**: 리허설에서 필드명 오류가 드러난다(테스트 `test_kiwoom_order_bodies.py:141`).
- 부수효과: 실계좌 주문 POST(dry-run 이 아닐 때).

### 3.7 `cancel(ord_no, intent)` (`:202-215`)
- 단계: `body = intent.cancel_body(ord_no)`(`:207`) → `validate_order_body(CANCEL_API_ID, body)`(`:208`, 서브클래스가 `cancel_body` 를 바꿔도 여기서 막힌다) → dry-run 이면 무POST 결과(`:209-210`) → `api.order.cancel_order(**body)` 한 번(`:211-212`) → 예외/응답을 `fallback_ord_no=str(ord_no)` 로 감싼다(`:213-215`).
- 바디: `{"dmst_stex_tp", "orig_ord_no", "stk_cd", "cncl_qty": str(intent.qty)}`(`orders.py:60-65`).
- 엣지 케이스:
  - **부분 체결 뒤 취소**: `cncl_qty` 는 원주문 수량 그대로다(docstring `:28-30`). 5주 중 3주 체결 뒤 원 intent 로 취소하면 `cncl_qty="5"` 가 잔량 2주보다 크다. 키움이 이를 거부하는지·잔량만 취소하는지는 실서버 미확인이다.
  - **취소 경쟁**: 그 사이 전량 체결되면 키움이 rc≠0 으로 거부할 것으로 보이나 미확인. 결과는 REJECTED 이고 체결은 `poll_fills` 로 들어온다.
  - **필드명 자체 미확인**: 옛 바디(`org_ord_no`·`ord_qty`)는 실주문 14/14 rc=2 였고, 새 공식 필드명도 실주문 스모크 전이다(`kiwoom_spec.py:13-26`).
  - **알 수 없는 주문번호**: 키움 rc≠0 이 예상되나 미확인. 결과의 `ord_no` 는 넘겨받은 번호(폴백)다.

### 3.8 `_result_from_exception(intent, exc, *, fallback_ord_no)` (`:217-254`, staticmethod)
- 목적: `KiwoomAPIError` 를 덕타이핑으로 풀어 rc 를 살린다.
- 단계:
  1. `code = getattr(exc, "code", None)`(`:225`). `None` 이면 `submitted=True, return_code=None, ord_no=fallback, return_msg="{Type}: {exc}"`(`:226-234`).
  2. `int(code)` 시도, 실패면 `None`(`:235-238`).
  3. `response` 가 dict 이고 `ord_no` 가 비어 있지 않으면 그것을 `strip()` 해 쓴다(`:239-244`).
  4. `message` 가 있으면 그 문자열, 없으면 `"{Type}: {exc}"`(`:245-246`).
  5. `submitted=True, dry_run=False` 결과(`:247-254`).
- 엣지: `.code` 속성이 있는 **모든** 예외를 키움 rc 로 읽는다. HTTP 계층 예외가 `.code` 에 HTTP 상태를 담고 있으면(예: 표준 라이브러리 `urllib.error.HTTPError.code`) 그 값이 rc 가 되어 매니저가 REJECTED 로 분류한다(소견 2). kiwoom-client 가 어떤 HTTP 라이브러리 예외를 그대로 흘리는지는 이 레포 안에서 확인할 수 없다.

### 3.9 `_result_from_response(intent, resp, *, fallback_ord_no)` (`:256-286`, staticmethod)
- 단계:
  1. `rc = resp.get("return_code")`, `raw_ord_no = resp.get("ord_no")`(`:265-266`).
  2. `ord_no` = `str(raw).strip()` 또는 폴백(`:267`).
  3. `return_code = int(rc) if rc is not None else None`(`:268`).
  4. `return_msg = str(resp.get("return_msg") or "")`(`:269`).
  5. `AttributeError/TypeError/ValueError` 면 `ord_no=fallback, return_code=None, return_msg=repr(resp)`(`:270-278`).
  6. 정상이면 파싱값으로 결과(`:279-286`).
- 엣지 케이스:
  - **`return_code` 키 없음**: `None` → UNKNOWN(맞는 판정).
  - **`return_code` 가 숫자가 아님(예: `"abc"`)**: 3단계 `ValueError` → 5단계 폴백. 이때 1·2단계에서 이미 읽은 응답 속 `ord_no` 를 버리고 `fallback_ord_no`(제출이면 `None`)를 쓴다. 테스트 `test_kiwoom_broker.py:430` 은 응답에 `"ord_no": "1"` 이 있는데도 `ord_no` 를 검사하지 않는다(소견 1).
  - **`resp` 가 dict 가 아님**: `AttributeError` → 폴백(테스트 `:442`, `:454`).
  - **rc=0, `ord_no` 없음**: SUBMITTED 이지만 번호 없음 → 매니저가 체결을 귀속하지 못한다(`oms.py.md` 소견 7).

### 3.10 `_read(fn, **kwargs)` (`:290-295`)
- 조회 호출. 예외면 **즉시** 한 번 더 부르고, 두 번째 예외는 그대로 올린다. 백오프 없음, 예외 종류 구분 없음. 제출 경로에서는 쓰지 않는다.
- 엣지: 타임아웃이 원인이면 최악 지연이 두 배가 된다(타임아웃 값은 kiwoom-client 몫).

### 3.11 `holdings()` (`:297-315`)
- 요청: `api.account.evaluation_balance_detail(qry_tp="1", dmst_stex_tp="KRX")`(`:302-304`) — `kt00018`.
- 파싱: `resp.get(BALANCE_ROWS_KEY)`(`"acnt_evlt_remn_indv_tot"`) 행마다 `normalize_code(stk_cd)`(`"A041830"` → `"041830"`), 빈 코드 건너뜀(`:307-309`), `rmnd_qty` 를 `strip_sign`, 0 이면 건너뜀(`:310-312`), `pur_pric` 를 `_strip_sign_float`(`:313`), `out[code] = Holding(…)`(`:314`).
- 엣지 케이스:
  - **같은 코드 행 중복**: 뒤 행이 앞 행을 덮어쓴다(`:314`). 응답이 한 종목을 여러 행(예: 신용/현금 구분)으로 줄 수 있는지는 미확인이다.
  - **`resp` 가 dict 가 아님**: `AttributeError` 가 호출부로 샌다. `OrderManager` 는 이를 잡는다(`oms.py:277`, `432`).
  - **필드 값에 쉼표**: `rmnd_qty` 는 `strip_sign` 이라 `"1,000"` 이면 `ValueError` 로 전체 조회가 실패한다(`kiwoom_spec.py.md` 소견 1). `pur_pric` 는 쉼표를 뗀다.

### 3.12 `open_orders()` (`:317-357`)
- 요청: `api.account.unfilled_orders(all_stk_tp="0", trde_tp="0", stex_tp="0")`(`:323-325`) — `ka10075`.
- 파싱(`:328-349`): `ord_no` 공백 제거 후 비면 건너뜀(`:329-331`) → 코드 정규화·빈 값 건너뜀(`:332-334`) → `_side_from_row` 실패면 `skipped_rows += 1`, `unknown_side += 1` 후 건너뜀(`:335-339`) → `OpenOrder(ord_no=원문, code, side, qty=strip_sign(ord_qty), remaining=strip_sign(_first(row, "oso_qty", "ord_remnq")), price=strip_sign(ord_pric))`.
- 경고: 판별 실패가 있었고 결과가 비었으면 `_log.warning`(`:350-356`). 일부만 실패한 경우(결과가 비지 않음)는 경고 없이 `skipped_rows` 만 오른다.
- 엣지 케이스:
  - **잔량 필드가 둘 다 없음**: `_first` 가 `None` → `strip_sign(None) == 0` → `remaining=0`(`:346`). 경고가 없다. 매니저의 매도 예약(`oms.py:440-444`)이 0 이 되어 같은 포지션을 두 번 청산 주문할 수 있다 — 판별 실패와 같은 실패 모드인데 이쪽은 조용하다(소견 3).
  - **`ord_pric` 미검증**: 가격이 틀려도 매니저는 가격을 쓰지 않는다(예약은 `remaining` 만).
  - **연속조회**: 응답이 페이지로 잘려 오는 경우 처리 코드가 없다(소견 6).

### 3.13 `prime()` (`:359-372`)
- 목적: 재시작 직후 누적 기준선을 Fill 없이 채운다.
- 단계: `_fills_enabled()` 가 거짓이면 반환(`:367-368`) → `now_kst()` → `_reset_if_new_day(now)` → `ka10076` 조회 → `_diff_fills(resp, emit=False, ts=now)`(`:369-372`).
- 엣지: `prime` 을 안 부르고 재시작하면 그날 누적 체결 전체가 첫 `poll_fills` 에서 새 체결로 나간다. 매니저는 `own_orders` 가 비어 있어 전부 `foreign_fills` 로 뺀다 — 장부 이중 반영은 막히지만 `own_orders_only=False` 면 장부에 중복 반영된다.

### 3.14 `poll_fills()` (`:374-392`)
- 단계: `_fills_enabled()` 거짓이면 `[]`(`:387-388`) → `now = now_kst()` → 날짜 리셋 → 조회 → `_diff_fills(emit=True, ts=now)`(`:389-392`).
- `Fill.ts` 는 체결 시각이 아니라 **조회 시각**이다(미검증 시각 필드를 쓰지 않는다; docstring `:62-63` 은 "없으면 now_kst 로 채운다"라고 하지만 코드는 시각 필드를 아예 읽지 않는다).

### 3.15 `_fills_enabled()` (`:394-403`)
- `fills_verified` 면 `True`. 아니면 처음 한 번만 경고 로그를 남기고 `False`.

### 3.16 `_reset_if_new_day(now)` (`:405-409`)
- `now.date()` 가 `_fills_date` 와 다르면 `_cum_filled.clear()` 후 날짜 갱신. 첫 호출도 여기서 날짜를 잡는다.

### 3.17 `_diff_fills(resp, *, emit, ts)` (`:411-449`)
- 목적: 누적 체결수량 차분으로 새 체결만 낸다.
- 단계:
  1. `resp.get("cntr")` 행을 정규화 주문번호로 묶고 첫 등장 순서를 보존(`:412-422`). 번호 없는 행은 버린다(`:416-417`).
  2. 각 그룹에 대해(`:425-448`):
     1. `raw_ord_no` = 그룹 첫 행 원문(`:427`).
     2. `cum_qty = sum(strip_sign(cntr_qty))` — 같은 응답 안 같은 주문의 행 합(`:428`).
     3. `prev_qty = _cum_filled.get(key, 0)`, `delta = cum_qty - prev_qty`(`:429-430`).
     4. `emit and delta > 0` 이면 마지막 행에서 코드·방향을 읽어, 둘 다 있으면 `Fill(ord_no=raw, code, side, qty=delta, price=strip_sign(last.cntr_pric), ts)` 추가, 아니면 `skipped_rows += 1`(`:431-447`).
     5. `_cum_filled[key] = max(cum_qty, prev_qty)`(`:448`) — 감소는 무시한다.
- 엣지 케이스:
  - **중복 체결(같은 응답 재수신)**: `delta == 0` 이라 아무것도 안 낸다.
  - **부분 체결**: 누적이 늘어난 만큼만 낸다.
  - **판별 실패 행**: 4단계에서 버려도 5단계는 그대로 누적을 전진시킨다 — 그 수량은 다음 조회에서도 다시 나오지 않고, 경고 로그도 없다(소견 4).
  - **가격 근사**: 여러 행이 묶이면 마지막 행 `cntr_pric` 를 전체 `delta` 에 쓴다(docstring `:64-65` 가 인정).
  - **합산 가정**: docstring(`:377-381`)은 "주문별 누적 체결수량" 과 "같은 주문 여러 행이면 합산" 을 동시에 가정한다. 행마다 주문 누적을 담는 응답이라면 합산은 과대 계상이다. 어느 쪽인지는 실호출 전 미확인(소견 5).
  - **누적 감소**(응답 누락·페이지 잘림): `max` 로 기준선을 유지하므로 음수 체결은 안 나가지만, 잘린 조회에서 빠진 주문은 그 회차에 체결을 못 낸다.
  - **동시 호출**: 3단계 읽기와 5단계 쓰기 사이가 보호되지 않는다(`oms.py.md` 소견 1).
  - **날짜**: `_reset_if_new_day` 가 자정에 누적을 비운다. 당일 기준 조회라는 가정(docstring `:169-171`).

### 3.18 `_strip_sign_float(value)` (`:452-468`)
- 공백 제거 → 비면 0.0 → 앞쪽 `+`/`-` 제거 → 쉼표 제거 → `float`. 실패면 `ValueError("숫자로 읽을 수 없는 값이다: …")`.
- `lstrip("+-")` 는 앞쪽 부호를 여러 개도 떼므로 `"+-1"` 도 1.0 이다.

## 4. 데이터 흐름 명세

### 4.1 주문 제출

```
OrderManager.buy/sell → KiwoomBroker.submit(intent)                         kiwoom_broker.py:183
  ├─ body = intent.body()
  │     {"dmst_stex_tp": "KRX", "stk_cd": "005930", "ord_qty": "1",
  │      "ord_uv": "70000", "trde_tp": "0"}                                  orders.py:117-125
  ├─ validate_order_body("kt10000" | "kt10001", body)                        kiwoom_spec.py:173-194
  ├─ [dry_run] → OrderResult(dry_run=True, submitted=False)
  ├─ api.order.buy_order(**body) | sell_order(**body)   ← 1회, 재시도 없음
  ├─ 예외 → _result_from_exception
  │     .code 없음  → rc=None (→ UNKNOWN)
  │     .code 있음  → rc=int(code) (→ REJECTED), ord_no ← response["ord_no"]
  └─ 응답 → _result_from_response
        {"return_code": 0, "ord_no": "0001234", "return_msg": "…"} → rc=0 (→ SUBMITTED)
        return_code 없음 → rc=None (→ UNKNOWN)
        모양 이상 → rc=None, return_msg=repr(resp)
```

### 4.2 매니저 판정과의 연결

| 브로커 결과 | `OrderManager` 상태 | 근거 |
|---|---|---|
| `dry_run=True, submitted=False` | SUBMITTED(dry-run 통과) | `orders.py:160-161`, `oms.py:160-161` |
| `submitted=True, rc=0` | SUBMITTED | `oms.py:160-161` |
| `submitted=True, rc=None` | UNKNOWN | `oms.py:140-152` |
| `submitted=True, rc≠0` | REJECTED | `oms.py:162` |
| `InvalidOrderBody` 예외 | UNKNOWN(매니저 범용 except) | `oms.py:265-268` |

### 4.3 조회·체결

```
poll_fills()                                                               kiwoom_broker.py:374
  ├─ fills_verified=False → [] (경고 1회)
  ├─ now = now_kst(); 날짜 바뀌면 _cum_filled.clear()
  ├─ resp = _read(api.account.filled_orders, stk_cd="", qry_tp="0", sell_tp="0", ord_no="", stex_tp="0")
  └─ _diff_fills: resp["cntr"] 행 → 주문번호 정규화로 묶기
        cum = Σ cntr_qty ; delta = cum - _cum_filled[key]
        delta>0 → Fill(ord_no=원문, code=normalize_code(stk_cd), side=_side_from_row(last),
                       qty=delta, price=strip_sign(cntr_pric), ts=now)
        _cum_filled[key] = max(cum, prev)
→ OrderManager.sync: own_orders 필터 → PositionBook.apply → KillSwitch
```

### 4.4 응답 필드 표(코드가 읽는 것)

| TR | 리스트 키 | 행 필드 | 검증 상태 |
|---|---|---|---|
| 제출/취소 응답 | — | `return_code`, `ord_no`, `return_msg` | 매수·매도 rc=0+ord_no 는 실주문 확인, 취소 미확인 |
| `kt00018` | `acnt_evlt_remn_indv_tot` | `stk_cd`, `rmnd_qty`, `pur_pric` | 경로·키는 2026-08-25 실계좌 확인(`kiwoom_spec.py:11-12`) |
| `ka10075` | `oso` | `ord_no`, `stk_cd`, `io_tp_nm`/`sell_tp_nm`/`sell_tp`, `ord_qty`, `oso_qty`/`ord_remnq`, `ord_pric` | 키는 확인, 판별 필드·`ord_pric` 미확인 |
| `ka10076` | `cntr` | `ord_no`, `stk_cd`, 판별 필드, `cntr_qty`, `cntr_pric` | 전부 미확인 → `fills_verified=False` 기본 |

### 4.5 텍스트 시퀀스 다이어그램

```
OrderManager         KiwoomBroker                     api(kiwoom_client)
    | submit(i) -------->|                                   |
    |                    |-- i.body(); validate              |
    |                    |-- buy_order(**body) ------------->|  (429/401/rc5 재전송은 클라이언트 내부, 접수 전)
    |                    |<-- {return_code, ord_no} ---------|
    |<-- OrderResult ----|                                   |
    | sync()             |                                   |
    |-- poll_fills() --->|-- filled_orders(**Q) ------------>|  (실패 시 즉시 1회 재조회)
    |                    |<-- {"cntr": [...]} ---------------|
    |                    |-- _diff_fills (누적 차분)          |
    |<-- [Fill] ---------|                                   |
```

## 5. 상태·동시성·I/O

- 상태: `_cum_filled`, `_fills_date`, `_warned_unverified`, `skipped_rows`. 모두 프로세스 메모리. 재시작하면 사라지므로 `prime()` 으로 기준선을 다시 잡는다.
- 잠금: 없다. `_diff_fills` 의 읽기-쓰기(`:429`→`:448`)는 원자적이지 않다.
- 스레드·타이머: 만들지 않는다.
- 파일: 없다.
- 네트워크: `api.order.buy_order/sell_order/cancel_order`(제출, 각 1회), `api.account.evaluation_balance_detail/unfilled_orders/filled_orders`(조회, 최대 2회). 타임아웃·레이트리밋·토큰 갱신은 `api` 몫. 코어는 타임아웃 인자를 넘기지 않는다.
- 멱등성: 제출·취소는 멱등이 아니다(재시도 안 함). 조회는 멱등이라 재시도한다. `poll_fills` 는 누적 차분이라 같은 응답을 두 번 받아도 한 번만 낸다(순차 호출일 때).
- 레이트리밋: `EngineCore.feed` 가 이벤트마다 `sync` → `poll_fills` 를 부르므로 `fills_verified=True` 면 틱마다 REST 가 나간다(`engine.py:19-23` 경고).

## 6. 불변 조건과 계약

| 안전 규칙 | 코드 위치 |
|---|---|
| 제출·취소는 재시도하지 않는다 | `:196-200`, `:211-215` — 호출 1회, 예외는 `OrderResult` 로 감싼다. `_read` 는 조회 전용(`:290-295`; 호출처 `:302`, `:323`, `:371`, `:391` 만). |
| 응답을 못 받으면 "나갔는지 모름" | `.code` 없는 예외·rc 없음·파싱 실패 모두 `submitted=True, return_code=None`(`:226-234`, `:270-278`) |
| `fills_verified=False` 기본, 그때 `poll_fills`·`prime` 은 조회 없음 | 생성자 기본값 `:162`, 게이트 `:367-368`, `:387-388`, 구현 `:394-403` |
| 토큰 revoke/logout 금지 | 그런 메서드가 없다(파일 전체에 `revoke`·`logout` 호출 없음, docstring `:21-24`) |
| 미검증 필드로 추측하지 않는다 | `_side_from_row` 가 `None` 반환(`:151`), 판별 실패 행은 버림(`:335-339`, `:435-436`) |
| 틀린 바디는 네트워크 전에 막는다 | `:192`, `:208` — dry-run 보다 먼저 |
| dry-run 이면 POST 없음, 조회는 정상 | `:193-194`, `:209-210`; 조회 메서드에는 dry-run 분기 없음 |
| 킬스위치는 청산을 막지 않는다 | 이 파일은 킬을 모른다(매니저 몫) |

## 7. 리뷰 소견

1. **[Medium] `return_code` 가 숫자가 아닌 응답에서 응답 속 `ord_no` 를 버린다** — `kiwoom_broker.py:264-278`.
   - 문제: `ord_no` 는 `:266-267` 에서 이미 읽었지만 `int(rc)`(`:268`)가 `ValueError` 를 내면 `except` 분기는 `ord_no=fallback_ord_no`(제출이면 `None`)로 결과를 만든다. `{"return_code": "abc", "ord_no": "0001234"}` 같은 응답에서 주문은 나갔을 수 있는데 `ord_no` 가 `None` 이라 매니저가 `own_orders` 에 넣지 못하고(`oms.py:496-501`), 그 주문의 체결은 `foreign_fills` 로 빠진다. docstring(`:44-47`, `:260-262`)이 막겠다고 한 "파싱 실패로 `ord_no` 를 잃어버리는" 경우다. 원문은 `return_msg=repr(resp)` 에 남아 사람이 찾을 수는 있다. 테스트 `test_kiwoom_broker.py:430` 은 이 응답을 쓰면서 `ord_no` 를 검사하지 않는다.
   - 제안: `ord_no` 추출을 `rc` 파싱과 분리해 각각 `try` 로 감싸고, `rc` 만 실패하면 `return_code=None` 에 응답 `ord_no` 를 유지한다. 테스트에 `assert result.ord_no == "1"` 을 더한다.

2. **[Medium] `.code` 속성이 있는 모든 예외를 키움 거부로 읽어, 전송 실패가 REJECTED("안 나갔다")가 될 수 있다** — `kiwoom_broker.py:225-238`, `oms.py:155-162`.
   - 문제: 덕타이핑 조건이 `getattr(exc, "code", None) is not None` 하나다. HTTP 상태를 `.code` 에 담는 예외(예: 표준 라이브러리 `urllib.error.HTTPError` 의 `code=504`)가 kiwoom-client 를 뚫고 올라오면 `return_code=504` 가 되어 `_is_unknown` 이 거짓, `result.ok` 도 거짓 → **REJECTED** 다. 게이트웨이 타임아웃은 주문 접수 여부를 모르는 상황인데, REJECTED 는 기본 규약에서 일일 횟수에도 안 세고(`oms.py:269`) 호출부에 "안 나갔다"로 읽힌다. kiwoom-client 가 어떤 예외를 흘리는지는 이 레포에서 확인할 수 없으므로, 덕타이핑 조건이 넓다는 것까지만 확인된 사실이다.
   - 제안: rc 로 인정하는 조건을 좁힌다 — `response` 가 dict 이고 `return_code` 키를 가질 때 그 값을 rc 로 쓰거나, 예외 클래스 이름이 `KiwoomAPIError` 일 때만 `.code` 를 쓴다. 그 밖은 `return_code=None`(UNKNOWN). 테스트 가짜 예외(`test_kiwoom_broker.py:378`, `:398`)는 이미 `response` 를 갖고 있어 호환된다. 제출 재시도와 무관하다.

3. **[Medium] `ka10075` 잔량 필드가 없으면 `remaining=0` 이 조용히 들어가 매도 예약이 사라진다** — `kiwoom_broker.py:346`, `oms.py:440-444`.
   - 문제: `_first(row, "oso_qty", "ord_remnq")` 가 둘 다 못 찾으면 `None`, `strip_sign(None)` 은 0 이다. 판별 실패에는 "조용한 0 이 실패 모드다" 경고(`:350-356`)가 있는데, 잔량 누락은 같은 결과(예약 0 → 중복 청산 주문)를 경고 없이 낸다. 필드명이 응답 버전에 따라 바뀌면 모든 행이 `remaining=0` 이 된다.
   - 제안: 잔량 필드가 없는 행 수를 세어 `_log.warning` 을 남긴다(동작은 바꾸지 않음). 실서버 조회로 필드명을 확인한 뒤 `ord_remnq` 후보의 존치 여부를 정한다.

4. **[Medium] 판별 실패한 체결은 누적만 전진하고 사라지며 경고가 없다** — `kiwoom_broker.py:431-448`.
   - 문제: `delta > 0` 인데 코드·방향을 못 읽으면 `skipped_rows += 1` 만 하고(`:435-436`) `:448` 에서 `_cum_filled[key]` 를 `cum_qty` 로 올린다. 그 수량은 다음 조회에서도 `delta == 0` 이라 다시 나오지 않는다. 장부·킬스위치는 그 체결을 영영 모르고, 로그에도 남지 않는다(`open_orders` 와 달리 경고 없음). 대사(`reconcile`)에서 수량 차이로만 드러난다.
   - 제안: 버린 체결마다 `_log.warning("poll_fills: 판별 실패 체결 ord_no=%s delta=%d", …)` 을 남기고, `skipped_fills: list[dict]` 같은 공개 목록에 원행을 쌓는다. 누적 전진 자체는 유지(매 조회 반복 방출 방지).

5. **[Info] `_diff_fills` 의 행 합산은 "행 = 개별 체결" 가정이다 — "주문별 누적" 가정과 함께 참이면 과대 계상이다** — `kiwoom_broker.py:377-381`, `:428`.
   - docstring 은 응답이 주문별 누적 체결수량을 준다고 가정하면서 같은 주문의 여러 행을 합산한다. 행마다 주문 누적값이 실려 오면 합은 실제의 몇 배가 된다. `fills_verified=False` 기본이라 지금은 막혀 있다. 모의계좌 실호출 확인 항목에 "같은 주문 여러 행일 때 `cntr_qty` 의 의미"를 명시해 둘 것.

6. **[Info] 연속조회(페이지) 처리 코드가 없다** — `kiwoom_broker.py:290-295`, `:302-304`, `:323-325`, `:371`, `:391`.
   - 세 조회 모두 한 번의 응답만 읽는다. 응답이 잘려 오는 TR 이라면 `holdings` 는 보유를 덜 보고, `open_orders` 는 매도 예약을 덜 보고, `poll_fills` 는 잘린 쪽 주문의 체결을 그 회차에 못 낸다. 키움 REST 의 연속조회 동작은 이 레포에 근거가 없으므로 실서버 확인 항목으로만 남긴다.

7. **[Low] `holdings` 는 같은 종목 행이 여러 개면 마지막 행으로 덮는다** — `kiwoom_broker.py:314`. 응답이 그런 모양인지 미확인. 합산할지 덮을지를 실서버 확인 뒤 정하고, 그 전엔 중복 코드가 보이면 경고를 남기는 정도가 안전하다.

8. **[Low] 부분 체결 뒤 취소는 원주문 수량을 `cncl_qty` 로 보낸다** — `kiwoom_broker.py:207`, `orders.py:127-129`, docstring `:28-30`.
   - 호출부가 잔량으로 `intent` 를 다시 만들어야 하는데 그 도우미가 없다(`OpenOrder.remaining` 으로 만드는 함수 없음). 공식 스펙상 `cncl_qty="0"` 은 잔량 전부지만(`kiwoom_spec.py:24`) 취소 경로 자체가 실주문 미확인이므로, 실서버 취소 스모크로 `"0"` 의미를 확인한 뒤에만 바꾼다.

9. **[Info] `Fill.ts` 는 조회 시각이다** — `kiwoom_broker.py:389`, `:445`. docstring(`:62-63`)은 "시각 필드가 없으면 `now_kst()` 로 채운다"고 하지만 코드는 시각 필드를 읽지 않는다. 장부의 `entry_ts`/`exit_ts`, 킬 날짜가 최대 폴링 주기만큼 늦다. 문구를 코드에 맞춘다.

10. **[Info] `_read` 는 즉시 재시도하고 예외 종류를 가리지 않는다** — `:292-295`. 인증 오류처럼 재시도로 안 풀리는 예외도 한 번 더 부른다. 조회라 안전하지만 레이트리밋을 한 칸 더 쓴다.

## 8. 테스트 커버리지

`tests/execution/test_kiwoom_broker.py`(676줄, 44개)가 거의 모든 분기를 덮는다:
- dry-run 제출·취소 무POST(`:68`, `:81`), dry-run 조회 정상(`:93`), `dry_run` 속성(`:644`).
- 제출 성공·매도 경로(`:109`, `:124`), 예외 무재시도(`:135`, `:166`), 취소 성공(`:153`).
- `KiwoomAPIError` 매핑(`:378`, `:398`), 평문 예외(`:413`), 비숫자 rc(`:430`), 비 dict 응답(`:442`, `:454`).
- 조회 파싱(`:185`, `:202`), 재시도 1회(`:278`, `:292`, `:303`, `:314`), 빈 응답(`:328`), 번호·코드 없는 행(`:335`, `:344`), 수량 0 행(`:356`), 평단 소수·쉼표(`:365`).
- 판별(`:484`, `:490`, `:495`, `:500`), 판별 실패 집계(`:505`, `:531`), 전부 실패 경고(`:649`), 빈 응답 무경고(`:662`).
- 체결 차분(`:235`, `:263`, `:516`, `:561`), 조회 바디(`:469`), `prime`(`:546`), 번호 정규화(`:583`, `:669`), 날짜 리셋(`:604`), `fills_verified` 게이트(`:626`).
- 바디 검증: `test_kiwoom_order_bodies.py:141`(dry-run 포함 POST 전 거부), `:151`(공식 취소 바디 전송), `:160`(rc·msg 기록).
- 매니저 연동: `test_oms.py:523`(타임아웃 UNKNOWN·계수), `:538`(rc None UNKNOWN), `test_engine.py:173`.

테스트되지 않은 경로:
- 비숫자 rc 응답의 `ord_no` 보존(소견 1 — 현재 동작은 버림).
- `.code` 가 HTTP 상태인 예외(소견 2).
- 잔량 필드 누락 행(소견 3), `ord_remnq` 후보만 있는 행.
- 판별 실패 체결 뒤 같은 주문의 다음 조회(소견 4).
- `holdings` 중복 코드 행, `rmnd_qty` 쉼표.
- 동시 `poll_fills`.
- `prime` 없이 재시작한 뒤 첫 `poll_fills` + 매니저 foreign 분리의 통합 경로.
