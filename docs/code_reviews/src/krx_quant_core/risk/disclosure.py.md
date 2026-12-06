# `src/krx_quant_core/risk/disclosure.py` — 심층 리뷰

> 기준 커밋 c25c58d · 396줄 · DART 공시 제목(report_nm) 심각도 분류기와 공시·감성 리스크 게이트(진입 차단기, HARD 공시만 강제 청산)

## 1. 역할과 위치

- 층: `risk/` 의 순수 도메인 로직이다. I/O 가 없고 의존성은 표준 라이브러리(`dataclasses`, `enum.StrEnum`, `typing`)뿐이다(`:91-95`). `StrEnum` 을 쓰므로 Python ≥ 3.11 이 필요하다(CI 3.11~3.13).
- 출처: daytrade-it `domain/services/risk_gate.py` 를 글자 그대로 옮겼다. 바뀐 것은 daytrade-it `Sentiment` 엔티티 대신 구조적 타입 `SentimentLike` 를 받는 것 하나다(`:1-6`). 영어 docstring(`:10-88`)은 근거 기록으로 원문 그대로 둔다.
- 재수출: `risk/__init__.py:9-17`.
- 이 모듈을 쓰는 곳(grep `src/ tests/ scripts/`):
  - `risk/dart_db.py:25` — `DisclosureSeverity`, `classify_disclosure_severity` 로 dart.db 행을 분류한다(`dart_db.py:86-88`).
  - `tests/risk/test_disclosure_gate.py`, `tests/risk/test_dart_disclosure_db_core.py`.
  - 소비 레포: daytrade-it(`RiskGate`), scalp-it/daytrade-it(`DartDisclosureDB` 경유). 이 레포 안에서는 확인할 수 없다. guide.md:22 는 "실제 `dart.db` 공시 26,551건 분류 동일"을 이식 검증으로 적는다.

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `SentimentLike` | `runtime_checkable Protocol` — `score: float`, `confidence: float`, `is_bearish: bool` (프로퍼티) | — | — | 구조적 타입 |
| `DisclosureSeverity` | `StrEnum {HARD, UNCLASSIFIED}` | — | — | |
| `GateAction` | `StrEnum {PASS, REJECT, HALT_ENTRY, FORCE_EXIT}` | — | — | |
| `classify_disclosure_severity` | `(disclosure_type: str \| None) -> DisclosureSeverity` | HARD/UNCLASSIFIED | `TypeError`(문자열이 아닌 비어 있지 않은 값) | 부분문자열 매칭 |
| `RiskGateConfig` | frozen dataclass `(bearish_score_threshold=-0.5, bearish_confidence_threshold=0.6)` | — | — | 감성 임계만 조정할 수 있다 |
| `RiskGateDecision` | frozen dataclass `(action, reason, severity=UNCLASSIFIED, details={})` + `blocks_entry`, `forces_exit` | — | — | |
| `RiskGate` | `(config=None)`, `.evaluate(*, sentiment=None, disclosure_type=None, has_open_position=False, is_new_entry_attempt=True) -> RiskGateDecision` | 결정 | 감성 객체 속성 접근 예외 전파 | 결정 순서 고정 |

## 3. 함수·클래스별 상세

### 3.1 `SentimentLike` — `:98-116`

- `@runtime_checkable Protocol` 이고, 프로퍼티 세 개를 요구한다. `isinstance` 검사는 **속성 존재만** 본다(타입·값은 보지 않는다). `test_stand_in_satisfies_protocol` 이 확인한다.
- `is_bearish` 를 라벨 비교로 다시 짜지 않고 원본 정의를 따른다(`:104-106`). 그래서 같은 score 라도 `is_bearish=False` 면 게이트하지 않는다(`test_bearish_label_is_what_gates_not_score_alone`).

### 3.2 `DisclosureSeverity` — `:119-131`

- `HARD`: 상장폐지·거래정지·횡령배임·계속기업 위협류. 포지션이 있으면 FORCE_EXIT, 없으면 REJECT/HALT_ENTRY.
- `UNCLASSIFIED`: 확신 있는 분류가 없음. 기본은 게이트 없음(PASS).

### 3.3 `GateAction` — `:134-152`

- `PASS` / `REJECT`(이번 진입 시도 거부) / `HALT_ENTRY`(이 종목 진입 전반 정지) / `FORCE_EXIT`(보유 청산 강제, HARD 공시 전용).

### 3.4 키워드 표 — `:160-204`

- `_HARD_SEVERITY_KEYWORDS` (`:160-174`, 13개): `상장폐지`, `관리종목지정`, `매매거래정지`, `감사의견거절`, `의견거절`, `감사범위제한`, `부적정`, `횡령`, `배임`, `회생절차개시신청`, `파산신청`, `부도발생`, `은행거래정지`. 거짓 양성보다 거짓 음성을 택한 보수적 정확 구절이라는 주석이 있다(`:155-159`). 다만 **부분문자열** 매칭이라 "해제·해소" 같은 반대 의미 접미어를 구분하지 못한다(§7 소견 1).
- `_HALT_KEYWORD = "매매거래정지"` (`:178`).
- `_HARD_HALT_REASON_KEYWORDS` (`:189-204`, 14개): 거래정지 제목의 **괄호 안 사유**가 이 중 하나를 담을 때만 HARD 다. 근거는 scalp-it dart.db 26,551건(2026-07~09)의 정지·해제·기간변경 공시 대부분이 기계적 사유(병합·분할 재상장, 무상증자, 중요공시 30분 정지)였다는 것이다(`:180-188`). `풍문`은 일부러 빠졌다.

### 3.5 `_is_hard_halt(disclosure_type)` — `:207-214`

- 전제: 호출부가 `_HALT_KEYWORD in disclosure_type` 을 확인했다(`:231`). 그래서 `split(...,1)[1]` 이 `IndexError` 를 내지 않는다.
- 단계:
  1. 첫 `매매거래정지` 뒤 텍스트를 취한다(`:209`).
  2. 그 안에 `(` 가 있으면 첫 `(` 뒤 전부를 사유로 보고, 없으면 `""` 로 둔다(`:211`). 제목 자체의 접미어(`해제`, `기간변경`)는 버려진다.
  3. 사유가 공백·`)` 를 걷어낸 뒤 비어 있으면 HARD 다. 사유를 알 수 없으면 보수적으로 본다(`:212-213`, `test_bare_halt_without_reason_stays_hard`).
  4. 사유에 `_HARD_HALT_REASON_KEYWORDS` 중 하나가 있으면 HARD 다(`:214`).
- 예: `"매매거래정지및정지해제(중요내용공시)"` 은 사유 `"중요내용공시)"` 라 UNCLASSIFIED. `"주권매매거래정지기간변경 (풍문사유(현직 임원의 횡령·배임혐의설) 미해소)"` 은 사유에 `횡령` 이 있어 HARD.
- 복잡도: O(len) 문자열 연산.

### 3.6 `classify_disclosure_severity(disclosure_type)` — `:217-240`

1. falsy(`None`, `""`)면 UNCLASSIFIED(`:229-230`).
2. `매매거래정지` 를 담으면 `_is_hard_halt` 결과로 **즉시 반환**한다(`:231-236`). 이 분기에서는 일반 HARD 키워드를 보지 않는다(§7 소견 2).
3. 일반 키워드를 순서대로 부분문자열 매칭해 하나라도 있으면 HARD(`:237-239`).
4. 나머지는 UNCLASSIFIED(`:240`).
- 엣지: 문자열이 아닌 truthy 값(예: `int`)은 `in` 연산에서 `TypeError` 가 난다. dart_db 는 `report_nm` 이 SQLite TEXT 라고 가정한다.
- 복잡도: O(13·len).

### 3.7 `RiskGateConfig` — `:243-261`

- 공시 심각도는 조정할 수 없다(연구된 분류표이고 다이얼이 아니다). 감성 임계 두 개만 조정한다. 기본 `score ≤ −0.5`, `confidence ≥ 0.6`.
- 범위 검증이 없다(예: `confidence_threshold=0` 이면 모든 bearish 가 게이트된다).

### 3.8 `RiskGateDecision` — `:264-289`

- `blocks_entry` = `action != PASS` (`:281-284`). `forces_exit` = `action == FORCE_EXIT` (`:286-289`).
- frozen 이지만 `details` dict 는 가변이다. 호출부가 바꾸면 같은 객체를 공유하는 다른 참조에도 보인다(매 결정마다 새 dict 를 만들므로 실제 공유는 없다).

### 3.9 `RiskGate.__init__(config=None)` — `:302-309`

- `self.config = config or RiskGateConfig()`. 가변 속성이라 인스턴스 생성 뒤에 설정을 바꿀 수 있다.

### 3.10 `RiskGate.evaluate(...)` — `:311-377`

결정 순서:

1. `severity = classify_disclosure_severity(disclosure_type)` (`:339`).
2. HARD 이고 보유 중이면 **FORCE_EXIT** 다(`:341-348`). `is_new_entry_attempt` 와 무관하다(`test_hard_disclosure_with_open_position_forces_exit_regardless_of_entry_attempt_flag`).
3. HARD 이고 미보유이면 진입 시도일 때 REJECT, 아니면 HALT_ENTRY(`:349-355`).
4. 감성이 있고 `_is_gating_bearish` 이면 REJECT/HALT_ENTRY 다. **보유 중이어도 청산하지 않는다**(`:357-371`, `test_strongly_bearish_sentiment_never_forces_exit_even_with_open_position`).
5. 그 밖에는 PASS(`:373-377`).

- 사유 문자열은 원본과 같다(로그 호환). `disclosure_type!r` 를 포함한다.
- HARD 공시가 감성보다 우선한다(`test_hard_disclosure_wins_over_bullish_sentiment`).
- 복잡도: O(len).

### 3.11 `RiskGate._is_gating_bearish(sentiment)` — `:379-385`

- `is_bearish ∧ score ≤ thr_s ∧ confidence ≥ thr_c`. 짧은 평가라 `is_bearish` 가 False 면 score 를 읽지 않는다.
- NaN score·confidence 는 비교가 False 라 게이트하지 않는다(fail-open). 감성은 보조 신호라 원본 동작과 같다.

## 4. 데이터 흐름 명세

```
OpenDART report_nm (자유 텍스트)
   │  (scalp-it cron → data/dart.db)            (daytrade-it 뉴스/공시 클라이언트 → disclosure_type)
   ▼                                            ▼
DartDisclosureDB.hard_disclosure(ticker)        RiskGate.evaluate(sentiment, disclosure_type,
   └ 행마다 classify_disclosure_severity          has_open_position, is_new_entry_attempt)
        └ HARD 첫 행 제목 → 진입 차단(호출부)        ├ classify → HARD? ─ 보유 → FORCE_EXIT
                                                   │                  └ 미보유 → REJECT | HALT_ENTRY
classify_disclosure_severity(title)                ├ bearish ∧ 임계 → REJECT | HALT_ENTRY (청산 없음)
   ├ "매매거래정지" 포함 → 괄호 사유로 판정          └ PASS
   ├ 일반 HARD 키워드 부분문자열 → HARD
   └ 그 밖 → UNCLASSIFIED
```

## 5. 상태·동시성·I/O

- 전역 상태는 불변 튜플·문자열 상수뿐이다. `RiskGate` 인스턴스 상태는 `config` 하나다.
- I/O·SQL·환경변수가 없다. 스레드 안전하다(읽기 전용).

## 6. 불변 조건과 계약

1. **진입 차단기이지 신호 생성기가 아니다**: BUY 방향을 내지 않는다.
2. **청산 강제는 HARD 공시 + 보유 중일 때만**이다. 감성은 절대 청산을 강제하지 않는다.
3. **분류표는 조정 대상이 아니다**(config 에 없다). 키워드 변경은 dart.db 실데이터 대조(26,551건 동일)를 다시 해야 한다.
4. **원본 동일성**: 키워드 표·사유 판정·결정 순서·사유 문자열이 daytrade-it 원본과 글자 그대로 같다. 아래 소견의 수정은 소비 레포와 합의된 새 버전이나 opt-in 으로 내야 한다.
5. 사전 판단을 거짓 음성 쪽으로 둔다(애매하면 UNCLASSIFIED). 예외는 사유 없는 거래정지로, 이 경우는 HARD 다.

## 7. 리뷰 소견

1. **[Medium] 부분문자열 매칭이 "해제·해소"를 구분하지 못해 긍정 공시가 HARD 가 되고, 보유 중이면 FORCE_EXIT 가 난다** — `disclosure.py:160-174`, `:237-239`, `:341-348`
   - 문제: 일반 키워드 경로에는 거래정지 경로(`_is_hard_halt`)와 같은 사유·접미어 판단이 없다. `"관리종목지정해제"` 는 `"관리종목지정"` 을 담으므로 HARD 다. `RiskGate.evaluate(disclosure_type=..., has_open_position=True)` 는 FORCE_EXIT 를 낸다. 관리종목 지정 해제는 위험 해소 공시인데 보유 포지션 청산을 강제한다. 거래정지 경로도 해제 공시의 사유에 키워드가 있으면 HARD 다(예: `"주권매매거래정지해제 (상장폐지 사유 해소)"` 는 사유에 `상장폐지` 가 있어 HARD).
   - 트리거: `classify_disclosure_severity("관리종목지정해제")` → `HARD`. 코드로 확인된다. 이 제목 형태가 OpenDART report_nm 에 실제로 있는지는 이 레포에서 확인할 수 없다. 테스트 표본(`test_routine_filing_is_unclassified`, `TestTradingHaltReasons`)에도 없다.
   - 제안(미적용): scalp-it dart.db 전수에서 `해제|해소` 를 포함하면서 HARD 로 분류되는 제목을 먼저 뽑아 실재 여부와 건수를 본다. 실재하면 해제·해소 제외 규칙을 새 분류 함수나 opt-in 플래그로 낸다. 원본 동일성 계약 때문에 기본 분류는 바꾸지 않는다. dart_db 경로(진입 차단 전용)에서는 거짓 양성이 진입을 막을 뿐이지만, RiskGate 경로에서는 청산까지 일으킨다.

2. **[Low] 거래정지 분기가 조기 반환해서, 괄호 밖에 있는 HARD 키워드를 놓친다** — `disclosure.py:231-236`, `:209-211`
   - 문제: 제목에 `매매거래정지` 가 있으면 괄호 사유만 본다. 괄호 앞 제목 본문에 `관리종목지정`·`횡령` 등이 있어도 사유가 기계적이면 UNCLASSIFIED 다.
   - 트리거(구성 예): `"관리종목지정및주권매매거래정지 (기타)"` → 사유 `"기타)"` → UNCLASSIFIED. 같은 제목에서 `매매거래정지` 를 빼면 HARD 다. 실제 제목 존재 여부는 확인하지 못했다.
   - 제안: 거래정지 분기에서 첫 키워드 앞 텍스트에도 일반 HARD 키워드를 검사하는 규칙을 opt-in 으로 낸다. 위와 같이 dart.db 전수 대조를 먼저 한다.

3. **[Info] 비문자열 입력은 `TypeError`** — `disclosure.py:229-238`
   - `disclosure_type` 이 `int`·`bytes` 면 `in` 연산이 `TypeError` 를 낸다. 타입 힌트(`str | None`)상 계약 밖이다. dart_db 의 `report_nm` 이 TEXT 라는 가정과 맞물려 있다. dart_db 가 `sqlite3.Error` 만 잡으므로, 혹시 숫자 행이 있으면 `DisclosureDataUnavailable` 이 아니라 `TypeError` 로 데몬까지 올라간다.

4. **[Info] `RiskGateConfig` 범위 검증이 없다** — `disclosure.py:243-261`
   - `bearish_confidence_threshold ≤ 0` 이나 `bearish_score_threshold ≥ 1` 이면 bearish 라벨만으로 전부 게이트된다. 운영 설정 실수를 막으려면 `__post_init__` 에서 `[-1,1]`·`[0,1]` 범위를 검사할 수 있다(정상 설정 출력 불변).

5. **[Info] `SentimentLike` 의 `runtime_checkable` 은 속성 존재만 본다** — `disclosure.py:98-116`
   - 소비 레포가 `isinstance(x, SentimentLike)` 로 입력을 검증한다면, `score` 가 문자열이어도 통과한다. 이 모듈 자체는 `isinstance` 를 쓰지 않으므로 정보 수준이다.

## 8. 테스트 커버리지

`tests/risk/test_disclosure_gate.py` (314줄):

| 경로 | 테스트 |
|---|---|
| 프로토콜 충족·라벨이 게이트 기준 | `test_stand_in_satisfies_protocol` (`:49`), `test_bearish_label_is_what_gates_not_score_alone` (`:53`) |
| 분류: None·빈 문자열·일상 공시 | `TestClassifyDisclosureSeverity` `:63`, `:66`, `:69` |
| 분류: HARD 범주 11종(상장폐지·관리종목·거래정지·의견거절·부적정·횡령·배임·회생·파산·부도·은행거래정지) | `:84`~`:116` |
| 거래정지 사유: 사유 없음 HARD·기계적 9종 UNCLASSIFIED·HARD 사유 7종·비정지 제목 불변 | `TestTradingHaltReasons` `:130`, `:134`, `:149`, `:162` |
| 공시 게이트 행렬(미보유·진입/전반, 보유·플래그 무관 FORCE_EXIT, 미분류 PASS, 둘 다 없음 PASS) | `TestRiskGateDisclosureDriven` `:175`~`:232` |
| 감성 게이트(강한 bearish 거부, 보유 중 청산 안 함, 임계 미달, 저신뢰, bullish·중립, 사용자 임계) | `TestRiskGateSentimentDriven` `:247`~`:293` |
| 공시 우선 | `test_hard_disclosure_wins_over_bullish_sentiment` (`:305`) |

`tests/risk/test_dart_disclosure_db_core.py` 가 dart.db 경로에서 분류를 간접 확인한다(`test_mechanical_halt_then_hard_filing_same_day`).

테스트하지 않는 경로:
- "해제·해소" 제목(소견 1), 괄호 밖 HARD 키워드가 있는 거래정지 제목(소견 2).
- 비문자열 입력, NaN 감성 값, 범위 밖 config.
- 감성 경로의 `HALT_ENTRY` 는 `test_custom_config_thresholds` 안에서 한 번 확인된다. `has_open_position=True` + `is_new_entry_attempt=False` + bearish 감성 조합은 명시적 케이스가 없다(코드상 HALT_ENTRY 이고 청산은 없다, `:357-358`).
