# `src/krx_quant_core/market/codes.py` — 심층 리뷰

> 기준 커밋 c25c58d · 73줄 · KRX 종목코드 정규화·형식 검사와 시장 구분 enum `Market`.

## 1. 역할과 위치

- 시장 규칙층의 가장 밑바닥 식별자 모듈. 다른 내부 모듈에 의존하지 않는다(`re`, `enum`, `typing` 만).
- `normalize_code` 는 scalp-it(`adapters/kiwoom_order.py`)·daytrade-it(`brokers/kiwoom_broker.py`)에 두 벌 있던 구현을 모은 것이다(`codes.py:1-5`). **실주문 경로**(보유종목 차단)에 쓰인다.
- 사용처(src):
  - `execution/guards.py:33` → `:68,73,82,87,250` — 블록리스트·화이트리스트·보유종목 집합 정규화.
  - `execution/kiwoom_broker.py:87` → `:307,332,433` — kt00018 등 응답의 `stk_cd` 정규화.
  - `costs/tax.py:30`, `costs/model.py:50` — `Market` 과 `Market.parse`.
  - `market/__init__.py:4` 재수출.

## 2. 공개 API 표

`__all__ = ["Market", "is_valid_code", "normalize_code"]` (`codes.py:13`)

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `Market` | `class Market(StrEnum)` (`:18`) | `KOSPI`/`KOSDAQ`/`KONEX` | — | 값 = 영문 대문자 |
| `Market.parse` | `classmethod parse(value: Any) -> Market` (`:25-43`) | `Market` | `ValueError`(모르는 값) | 한글·영문 별칭 |
| `normalize_code` | `normalize_code(code: Any) -> str` (`:46`) | 6자 코드 또는 `""` | 없음 | 접두 한 글자만 제거 |
| `is_valid_code` | `is_valid_code(code: Any) -> bool` (`:71`) | `bool` | 없음 | 정규화 없이 형식만 |
| `_CODE_RE` | `re.compile(r"^[0-9A-Z]{6}$")` (`:15`) | — | — | private |

## 3. 함수·클래스별 상세

### 3.1 `class Market(StrEnum)` (`:18-43`)
- 멤버: `KOSPI="KOSPI"`(`:21`), `KOSDAQ="KOSDAQ"`, `KONEX="KONEX"`. `StrEnum` 이라 `Market.KOSPI == "KOSPI"` 가 참이고 로그·설정에 그대로 쓰인다.

### 3.2 `Market.parse(value)` (`:25-43`)
- 목적: quant-airflow `stocks.market`(한글 `거래소`/`코스닥`/`코넥스`)과 daytrade-it 영문 enum 을 모두 받는다.
- 입력: 임의 객체. `str()` 로 바꾼 뒤 판정.
- 단계:
  1. 이미 `Market` 이면 그대로 반환(`:32-33`).
  2. `str(value).strip().upper()` (`:34`) — 한글은 `upper()` 영향 없음.
  3. 별칭 dict(`:35-39`): `KOSPI`/`거래소`/`유가증권`/`코스피` → KOSPI, `KOSDAQ`/`코스닥` → KOSDAQ, `KONEX`/`코넥스` → KONEX.
  4. 조회 실패 시 `ValueError(f"unknown KRX market: {value!r}")`, 원인 체인 제거(`from None`, `:43`).
- 엣지: `None` → `"NONE"` → `ValueError`. `"유가증권시장"`, `"KOSDAQ GLOBAL"`, `"KSQ"` 같은 변형은 `ValueError`(시끄럽게 실패 — 안전). daytrade-it 의 `Exchange` 처럼 값이 `"KOSPI"` 인 다른 `StrEnum` 은 `str()` 이 값이므로 통과(`tests/costs/test_cost_model.py:222`).
- 복잡도 O(1)이나 호출마다 별칭 dict 를 새로 만든다(`:35`).

### 3.3 `normalize_code(code)` (`:46-68`)
- 목적: 응답·설정에서 온 종목코드를 6자리 KRX 코드로 맞춘다. **가운데 알파벳이 있는 실재 코드**(예 `0155E0`, 2026-08-27 기준 55종목)를 보존하는 것이 핵심이다(`:52-56`).
- 입력: 임의 객체(`None` 허용).
- 단계:
  1. `None` 이면 `""`, 아니면 `str(code).strip().upper()` (`:57`).
  2. 영숫자만 남긴다(`:58`) — 구분자(`-`, `_`, `.`, 공백)가 모두 사라진다.
  3. 빈 문자열이면 `""` 반환(`:59-60`).
  4. 길이 7이고 첫 글자가 알파벳이면 첫 글자 제거(`:62-63`) — kt00018 형식 `A041830`.
  5. 길이가 6 초과면 **뒤 6자**만 남긴다(`:64-65`).
  6. 전부 숫자면 `zfill(6)`, 아니면 그대로(`:68`).
- 출력 예: `"A041830"→"041830"`, `41830→"041830"`, `"0155E0"→"0155E0"`, `"A0155E0"→"0155E0"`, `None→""`.
- 엣지(코드로 확인):
  - float 입력 `5930.0` → `"5930.0"` → `.` 제거 → `"59300"` → `"059300"` — **다른 종목코드**(소견 1).
  - 8자 이상 입력은 뒤 6자: ISIN `"KR7005930003"` → `"930003"`, `"005930_NX"` → `"5930NX"`(소견 2).
  - 5자 이하 영숫자 혼합(예 `"155E0"`)은 채우지 않고 그대로 `"155E0"` 반환 — 6자가 아닌 결과가 나갈 수 있다.
  - 알파벳 접두 7자가 아닌 7자(예 `"0041830"`)는 4단계를 건너뛰고 5단계에서 뒤 6자 `"041830"`.
- 복잡도 O(len). 부수효과 없음.

### 3.4 `is_valid_code(code)` (`:71-73`)
- 목적: 정규화 없이 이미 6자 `[0-9A-Z]` 인지.
- 엣지: `str` 이 아니면 False. `"ABCDEF"` 처럼 숫자가 없는 문자열도 True — 형식 검사일 뿐 실재 여부는 모른다. 소문자는 False.

## 4. 데이터 흐름 명세

```
Kiwoom 응답 stk_cd ("A041830") ─┐
설정 블록/화이트리스트 (str/int) ─┼─ normalize_code ─→ 6자 str ─→ execution.guards 집합 비교(보유·차단)
DataFrame code 열 (int/float?) ──┘                              └→ kiwoom_broker 포지션 dict 키
quant-airflow stocks.market ("코스닥") ─┐
daytrade Exchange / Market / "kosdaq" ──┴─ Market.parse ─→ Market ─→ costs.tax 세율 선택, costs.model 슬리피지·세율
```

단위: 없음(식별자). 출력 dtype 은 항상 `str`.

## 5. 상태·동시성·I/O

모듈 전역 `_CODE_RE`(컴파일된 정규식, 불변). I/O·환경변수 없음. 스레드 안전.

## 6. 불변 조건과 계약

- 알파벳이 섞인 6자 코드는 절대 숫자만 남기지 않는다(옛 구현이 `0155E0`→`001550` 으로 다른 회사를 만들었다, `:52-56`).
- `Market` 값 문자열(`"KOSPI"` 등)은 로그·설정·DB 와 공유되므로 바꾸지 않는다.
- `Market.parse` 는 모르는 값에 **예외**를 던진다(조용한 기본값 금지) — `costs.model.apply_slippage` 의 "모르는 시장이면 ValueError" 계약이 이것에 기댄다.

## 7. 리뷰 소견

1. **[Medium] float 코드가 다른 종목코드로 바뀐다** — `codes.py:57-58,68`. 트리거: `normalize_code(5930.0)` 또는 NaN 이 섞여 float64 로 읽힌 pandas `code` 열의 값 → `"5930.0"` 에서 `.` 만 지워 `"59300"` → `"059300"`. 결과가 형식상 유효한 6자라 `is_valid_code` 도 통과하고, 보유종목 차단(`execution/guards.py:250`) 집합에서 원래 종목(`005930`)이 빠진다 — docstring 이 경고하는 `0155E0` 사고와 같은 부류다. 제안: `float` 입력은 `float.is_integer()` 일 때 `int()` 로 바꾼 뒤 처리하고, 그 밖의 float 는 `ValueError`. 혹은 `.` 이 들어간 입력을 거부한다. 기존 정상 입력(정수·문자열)의 출력은 바뀌지 않으므로 수치 동일성 계약과 충돌하지 않는다.
2. **[Low] 7자 초과 입력은 뒤 6자를 조용히 취한다** — `codes.py:64-65`. 트리거: ISIN `"KR7005930003"` → `"930003"`, 구분자 접미가 붙은 `"005930_NX"` → `"5930NX"`. Kiwoom 응답이 실제로 이런 형식을 내는지는 이 레포에서 확인되지 않았다(src·tests 에 `_NX`·`KR7` 흔적 없음). 그래도 실주문 경로의 정규화가 모르는 형식을 추측으로 자르는 것은 위험하다. 제안: 7자(알파벳 접두) 외에 6자를 넘는 입력은 `""` 를 돌리거나 예외를 던지고, 호출부가 로그로 드러내게 한다.
3. **[Info] 5자 이하 혼합 코드는 6자가 아닌 채로 반환** — `codes.py:68`. `"155E0"` → `"155E0"`. 반환값이 "6자리로 정규화" 라는 docstring 약속(`:47`)과 다르다. 혼합 코드는 원래 6자라 실무 빈도는 낮다.
4. **[Info] `Market.parse` 가 호출마다 별칭 dict 생성** — `codes.py:35-39`. 비용 모델이 체결마다 `Market.parse` 를 여러 번 부른다(`costs/model.py:128,135`). 모듈 상수로 올리면 된다(결과 동일).

## 8. 테스트 커버리지

- **전용 테스트 파일이 없다.** `grep normalize_code\|is_valid_code\|Market.parse tests` 결과 0건.
- 간접: `tests/execution/test_order_guards.py:78-108` 가 `"A005930"`, `"0155E0"` 블록리스트를 `HeldGuardConfig`/`OrderGuardConfig` 를 거쳐 검사한다(→ `normalize_code`). `tests/costs/test_tax_schedule.py:47`, `tests/costs/test_impact.py:94` 가 `"코스닥"` 별칭을, `tests/costs/test_cost_model.py:160,222` 가 모르는 시장 `ValueError` 와 `Exchange` 통과를 간접 확인한다.
- 미검증: float/ISIN/접미 입력, `None`, 5자 혼합 코드, `is_valid_code` 전반.
