# `src/krx_quant_core/execution/kiwoom_spec.py` — 심층 리뷰

> 기준 커밋 c25c58d · 223줄 · 키움 REST 주문·계좌 프로토콜 상수, 공식 스펙 기반 주문 바디 필드 표·검증기, 부호 숫자 파서

## 1. 역할과 위치

- 계층: `execution` 의 최하위 상수층. 어떤 `execution` 모듈도 임포트하지 않는다(의존은 `collections.abc.Mapping`, `types.MappingProxyType`, `typing.Any` 뿐, `kiwoom_spec.py:60-62`). 순환 임포트 위험이 없다.
- 이 모듈을 임포트하는 곳:
  - `src/krx_quant_core/execution/orders.py:24-32` — `BUY_API_ID`·`CANCEL_API_ID`·`DEFAULT_EXCHANGE`·`MODIFY_API_ID`·`SELL_API_ID`·`TRDE_TP_LIMIT`·`validate_order_body`.
  - `src/krx_quant_core/execution/kiwoom_broker.py:90-96` — `BALANCE_ROWS_KEY`·`CANCEL_API_ID`·`UNFILLED_ROWS_KEY`·`strip_sign`·`validate_order_body`.
  - `src/krx_quant_core/execution/__init__.py:21` — `InvalidOrderBody`·`strip_sign`·`validate_order_body` 재수출.
  - `tests/execution/test_kiwoom_spec.py`(6개), `tests/execution/test_kiwoom_order_bodies.py`(11개; 픽스처 `tests/execution/data/kiwoom_order_spec_c7a3d25.json`).
- 모듈 docstring(`kiwoom_spec.py:1-56`)은 "확인된 사실 / 확인 안 된 것 / 토큰 공유 경고" 세 절로, 값마다 어떻게 확인됐는지를 적는 정본 역할을 한다.

## 2. 공개 API 표

| 이름 | 값/시그니처 | 비고(검증 상태) |
|---|---|---|
| `KIWOOM_BASE` | `"https://api.kiwoom.com"` (`:93`) | 코어 코드에서 쓰지 않는다(소비 레포·테스트 참조용). |
| `KIWOOM_MOCK_BASE` | `"https://mockapi.kiwoom.com"` (`:95`) | 위와 같다. |
| `ORDER_PATH` | `"/api/dostk/ordr"` (`:99`) | 주문 4종 공통. |
| `ACCOUNT_PATH` | `"/api/dostk/acnt"` (`:101`) | |
| `STKINFO_PATH` | `"/api/dostk/stkinfo"` (`:103`) | |
| `BUY_API_ID` / `SELL_API_ID` | `"kt10000"` / `"kt10001"` (`:107`, `:109`) | 실주문 확인(1주 매수·매도 각 4건). |
| `MODIFY_API_ID` | `"kt10002"` (`:112`) | 공식 스펙 기준, 실주문 미확인. |
| `CANCEL_API_ID` | `"kt10003"` (`:114`) | 공식 스펙 기준, 실주문 미확인(옛 바디 14/14 rc=2). |
| `ACCOUNT_NO_API_ID` | `"ka00001"` (`:116`) | 조회, 2026-08-25 실계좌 확인. |
| `BALANCE_API_ID` | `"kt00018"` (`:118`) | 조회 확인. |
| `PRICE_API_ID` | `"ka10001"` (`:120`) | 조회 확인. |
| `UNFILLED_API_ID` | `"ka10075"` (`:122`) | 조회 확인(판별 필드는 미확인 — `kiwoom_broker.py`). |
| `BALANCE_ROWS_KEY` | `"acnt_evlt_remn_indv_tot"` (`:126`) | `stk_cd` 는 `"A041830"` 형식. |
| `UNFILLED_ROWS_KEY` | `"oso"` (`:128`) | |
| `TRDE_TP_LIMIT` | `"0"` (`:132`) | 실주문 확인(`"00"` 아님). |
| `TRDE_TP_MARKET` | `"03"` (`:134`) | **미확인**. daytrade-it 값 보존. |
| `TRDE_TP_MARKET_SCALP_DOC` | `"3"` (`:136`) | **미확인**. |
| `TRDE_TP_MARKET_VERIFIED` | `False` (`:138`) | 문서용 플래그 — 코드가 읽지 않는다. |
| `DEFAULT_EXCHANGE` | `"KRX"` (`:140`) | 실주문 확인(`"01"` 아님). |
| `ORDER_BODY_FIELDS` | `Mapping[str, tuple[tuple[str, bool], ...]]` (`:149-166`) | 공식 스펙 c7a3d25 순서 그대로, 읽기 전용 `MappingProxyType`. |
| `InvalidOrderBody` | `class InvalidOrderBody(ValueError)` (`:169-170`) | |
| `validate_order_body` | `(api_id: str, body: Mapping[str, Any]) -> None` (`:173-194`) | 실패 시 `InvalidOrderBody`. |
| `TOKEN_SHARING_WARNING` | `str` (`:198-201`) | 인용용 한 줄 경고. |
| `strip_sign` | `(value: Any) -> int` (`:204-223`) | 실패 시 `ValueError`. |

## 3. 함수·클래스별 상세

### 3.1 `ORDER_BODY_FIELDS` (`:149-166`)
- 내용:
  - `kt10000`·`kt10001`: `dmst_stex_tp`(필수), `stk_cd`(필수), `ord_qty`(필수), `ord_uv`(선택), `trde_tp`(필수), `cond_uv`(선택).
  - `kt10002`: `dmst_stex_tp`, `orig_ord_no`, `stk_cd`, `mdfy_qty`, `mdfy_uv`(모두 필수), `mdfy_cond_uv`(선택).
  - `kt10003`: `dmst_stex_tp`, `orig_ord_no`, `stk_cd`, `cncl_qty`(모두 필수).
- 불변성: 바깥은 `MappingProxyType`, 안은 튜플이라 런타임에 고칠 수 없다.
- 정합성: `tests/execution/test_kiwoom_order_bodies.py:49` 가 픽스처 JSON 과 글자 단위로 대조하고, `:41` 이 픽스처가 공식 추출본인지 확인한다.
- `ord_uv` 가 선택(`False`)인 것은 공식 스펙 그대로다. 지정가 주문에서 `ord_uv` 를 비워도 검증은 통과한다 — 값 의미는 이 층이 보지 않는다.

### 3.2 `InvalidOrderBody` (`:169-170`)
- `ValueError` 하위. `OrderManager.buy/sell` 의 범용 `except Exception` 에 잡혀 UNKNOWN 으로 분류된다(`oms.py:265-268`; `oms.py.md` 소견 5).

### 3.3 `validate_order_body(api_id, body)` (`:173-194`)
- 목적: 네트워크 전에 바디가 공식 필드와 맞는지 확인한다.
- 단계:
  1. 표에서 `api_id` 를 찾고 없으면 `InvalidOrderBody("필드 표에 없는 주문 TR: …")`(`:183-185`).
  2. `known` 이름 집합(`:186`), 바디의 모르는 키 목록(`:187`) — 있으면 거부(`:188-191`). 메시지에 허용 목록을 순서대로 넣는다.
  3. 필수 필드 중 `body.get(name) in (None, "")` 인 것을 모아 있으면 거부(`:192-194`).
- 엣지 케이스:
  - 값 `"0"` 은 유효(`cncl_qty="0"` = 잔량 전부).
  - 값 타입은 보지 않는다 — 정수 `0` 도 통과한다(`0 in (None, "")` 은 거짓).
  - 값 의미는 보지 않는다 — `trde_tp="3"`(시장가 추정값)도 통과한다. 테스트 `test_kiwoom_order_bodies.py:114-115` 가 이를 명시적으로 허용한다(소견 2).
  - 키 순서는 검사하지 않는다(필드 표는 순서를 기록하지만 검증은 집합 비교).
- 부수효과: 없음(순수).

### 3.4 `TOKEN_SHARING_WARNING` (`:198-201`)
- 로그·리뷰 인용용 문자열. 코드에서 참조하는 곳은 없다(테스트 `test_kiwoom_spec.py:40` 이 `"revoke"` 포함을 확인).

### 3.5 `strip_sign(value)` (`:204-223`)
- 목적: 부호(전일 대비 방향 표시)를 떼고 정수로 읽는다.
- 단계: `None` → `""` → 공백 제거(`:214`) → 비면 0(`:215-216`) → 앞쪽 `+`/`-` 모두 제거(`:217`) → 비면 0(`:218-219`) → `int(float(text))`(`:221`) → 실패면 `ValueError("숫자로 읽을 수 없는 값이다: …")`(`:222-223`).
- 엣지 케이스:
  - `"12.9"` → 12(절사, 반올림 아님; 테스트 `test_kiwoom_spec.py:45`).
  - `"000000062900"` → 62900.
  - `"1,000"` → `float("1,000")` 이 `ValueError` → 예외. `kiwoom_broker._strip_sign_float` 는 쉼표를 떼므로(`kiwoom_broker.py:462`) 두 파서가 다르다(소견 1).
  - `"1e3"` → 1000, `"inf"` → `int(float("inf"))` 가 `OverflowError`(→ `ValueError` 가 아니라 그대로 샌다), `"nan"` → `int(float("nan"))` 이 `ValueError` → 같은 메시지로 변환.
  - 정수 입력 `1234` → `"1234"` → 1234.
- 부수효과: 없음.

## 4. 데이터 흐름 명세

이 모듈은 흐름의 "검문소" 두 곳에 놓인다.

```
OrderIntent.body() / cancel_body() / modify_body()          orders.py:60-67, 84-94, 117-125
   └─ validate_order_body(api_id, body)  ← 바디 빌더가 부른다(취소·정정)          orders.py:66, 93
KiwoomBroker.submit / cancel
   └─ validate_order_body(...)            ← POST 직전, dry-run 보다 먼저           kiwoom_broker.py:192, 208
        └─ 실패: InvalidOrderBody → OrderManager 범용 except → UNKNOWN          oms.py:265-268

KiwoomBroker 조회 응답
   ├─ kt00018 행: rmnd_qty → strip_sign                                       kiwoom_broker.py:310
   ├─ ka10075 행: ord_qty / oso_qty|ord_remnq / ord_pric → strip_sign           kiwoom_broker.py:345-347
   └─ ka10076 행: cntr_qty / cntr_pric → strip_sign                             kiwoom_broker.py:428, 444
```

요청 바디 필드(코드가 만드는 것)는 `orders.py` 리뷰 4절 표와 같다. 매수 바디는 `orders.py:117-125` 에서 검증 없이 만들어지고 `KiwoomBroker.submit` 에서 처음 검증된다. 매수·매도 바디는 `cond_uv` 를 넣지 않는다.

## 5. 상태·동시성·I/O

- 상태 없음. 모든 상수는 불변(문자열·`MappingProxyType`·튜플). `__all__` 의 리스트만 가변이다.
- 스레드 안전(순수 함수). 파일·네트워크 I/O 없음 — URL 상수는 문자열일 뿐이다.

## 6. 불변 조건과 계약

| 규칙 | 위치 |
|---|---|
| 틀린 필드명 바디는 네트워크 전에 막는다 | `validate_order_body` `:183-194`; 호출 `orders.py:66`, `:93`, `kiwoom_broker.py:192`, `:208` |
| 옛 취소 필드(`org_ord_no`·`ord_qty`)는 거부 | 표 `:162-165` 에 없음 → `:187-191`; 테스트 `test_kiwoom_order_bodies.py:95` |
| 미확인 값을 조용히 정본으로 만들지 않는다 | 시장가 두 값 병기 + `TRDE_TP_MARKET_VERIFIED=False`(`:134-138`). 코어 바디 빌더는 `TRDE_TP_LIMIT` 만 쓴다(`orders.py:124`). |
| 토큰 revoke/logout 금지 | docstring `:47-55`, `TOKEN_SHARING_WARNING` `:198-201`. 이 모듈·`kiwoom_broker.py` 어디에도 토큰 폐기 호출이 없다. |
| 주문 바디에 계좌번호가 없다 | docstring `:30`; 필드 표 `:149-166` 에 계좌 필드 없음 |
| 브로커 API 가설은 실서버 확인 전 "미확인" 표기 | `:13-26`(취소·정정 미확인), `:32-45`(시장가) |
| 재시도 금지·킬 비차단·`fills_verified` | 이 파일 밖(상수층이라 해당 없음) |

## 7. 리뷰 소견

1. **[Low] `strip_sign` 은 천단위 쉼표를 못 읽어, 한 행의 쉼표 값이 조회 전체를 실패시킨다** — `kiwoom_spec.py:217-223`, `kiwoom_broker.py:310`, `:345-347`.
   - 문제: `_strip_sign_float` 는 쉼표를 뗀다고 적었고(daytrade-it 실계좌 응답에서 본 형태, `kiwoom_broker.py:455-457`) `strip_sign` 은 떼지 않는다. `ka10075` 한 행의 `ord_qty` 가 `"1,000"` 이면 `open_orders()` 전체가 `ValueError` 로 끝나고, 매니저는 이를 잡아 매도 예약을 0 으로 계산한다(`oms.py:445-447`). 정수 필드에 쉼표가 오는지는 미확인이지만, 같은 계좌 응답의 다른 필드에서 관찰된 형태다.
   - 제안: 새 함수(예: `strip_sign_lenient`)로 쉼표 제거를 더하거나, 기존 함수에 쉼표 제거를 넣되 수치 동일성 계약상 기존 입력(쉼표 없음)의 출력이 그대로임을 테스트로 고정한다. `OverflowError`(`"inf"`)도 `ValueError` 로 감싼다.

2. **[Low] `validate_order_body` 는 미확인 값(시장가 `trde_tp`)을 막지 않는다 — `TRDE_TP_MARKET_VERIFIED` 는 코드가 읽지 않는 플래그다** — `kiwoom_spec.py:138`, `:173-194`.
   - 문제: 코어 `OrderIntent.body()` 는 지정가만 내지만(`orders.py:124`), 소비 레포 서브클래스가 `body()` 를 덮어 `trde_tp="3"` 이나 `"03"` 을 넣으면 검증을 통과해 실계좌로 나간다(테스트 `test_kiwoom_order_bodies.py:114-115` 가 `"3"` 통과를 확인). 모듈 docstring 의 "실호출로 확인하기 전엔 시장가를 쓰지 말 것"(`:44-45`)이 코드로 강제되지 않는다.
   - 제안: 기본 동작은 그대로 두고, `KiwoomBroker` 에 `allow_unverified_values: bool = False` 같은 옵션을 새로 두어 `trde_tp` 가 `TRDE_TP_LIMIT` 이 아니고 `TRDE_TP_MARKET_VERIFIED` 가 거짓이면 `InvalidOrderBody` 로 막는다. 다만 기존 테스트가 검증기의 무의미 검사 원칙(`:181`)을 고정하므로, 검증기 자체가 아니라 브로커 쪽 옵션으로 넣는 편이 계약과 맞는다.

3. **[Info] 검증기는 값 타입을 보지 않는다** — `:192`. 서브클래스가 `ord_qty=1`(정수)을 넣어도 통과한다. 키움이 문자열만 받는지는 공식 스펙상 문자열이고 실주문 확인값도 문자열이다. 필요하면 `isinstance(v, str)` 검사를 옵션으로 둔다.

4. **[Info] `KIWOOM_BASE`·`KIWOOM_MOCK_BASE`·경로·`ACCOUNT_NO_API_ID`·`PRICE_API_ID`·`TOKEN_SHARING_WARNING` 은 코어 코드에서 참조하지 않는다** — 소비 레포와 테스트(`test_kiwoom_spec.py:11-40`)를 위한 공유 정본이다. 바꿀 때 소비 레포 영향만 보면 된다.

5. **[Info] `strip_sign` 은 소수를 절사한다** — `:221`. 가격·수량이 정수인 필드에만 쓰므로 맞지만, 평단 같은 소수 필드에 잘못 쓰면 조용히 내림된다. `kiwoom_broker.py:313` 은 그래서 `_strip_sign_float` 를 쓴다.

## 8. 테스트 커버리지

- `tests/execution/test_kiwoom_spec.py`: 실주문 확인 상수(`:11`), 조회 상수(`:19`), 시장가 미확인 표기(`:30`), 베이스 URL·토큰 경고(`:37`), `strip_sign` 9개 입력 파라미터(`:43-49`), 쓰레기 거부(`:52`).
- `tests/execution/test_kiwoom_order_bodies.py`: 픽스처 진위(`:41`), 필드 표 대 공식 스펙(`:49`), api-id(`:53`), 매수·매도 필수 필드(`:61`), 취소 정확 일치(`:70`), 정정(`:79`), 옛 필드 거부(`:95`), 누락·빈 값·모르는 TR·선택 필드 빈 값 허용(`:101-116`), 브로커 POST 전 거부(`:141`), 취소 바디 전송(`:151`).
- 테스트되지 않은 경로: `strip_sign` 의 쉼표·`"inf"`·`"1e3"` 입력, 검증기의 비문자열 값, 시장가 `trde_tp` 를 막는 경로(존재하지 않음).
