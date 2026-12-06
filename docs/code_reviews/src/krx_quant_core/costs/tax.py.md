# `src/krx_quant_core/costs/tax.py` — 심층 리뷰

> 기준 커밋 c25c58d · 85줄 · 증권거래세(+KOSPI 농어촌특별세) **일자별** 스케줄과 거래일 기준 세율 조회. 매도 시에만 부과.

## 1. 역할과 위치

- 비용층의 바닥. 세율이 몇 년 새 여러 번 바뀌었으므로(0.25%→…→0.15%→0.20%) "현재 세율" 하나를 박으면 과거 거래가 과대·과소 비용이 된다 — 그래서 **거래일 기준**으로 고른다(`tax.py:1-5`).
- 출처 신뢰도를 docstring 에 솔직하게 적었다(`:10-19`): 2026-01-01 인상은 보도로 확인(법령 원문 대조 아님), 그 이전 단계는 나무위키 연혁표 2차 출처, KONEX 는 **KOSDAQ 과 같게 모델링(미검증)**.
- 의존: `market.codes.Market` (`:30`).
- 사용처: `costs/model.py:49` (`sell_tax_rate`, `tax_rate`), `costs/impact.py:35` (`sell_tax_rate`), `costs/__init__.py:20`, `scripts/make_hero.py:25` (`TAX_SCHEDULE`).

## 2. 공개 API 표

`__all__ = ["TAX_SCHEDULE", "TaxRate", "sell_tax_rate", "tax_rate"]` (`:32`)

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `TaxRate` | `@dataclass(frozen=True)` `(securities_tax: Decimal, rural_special_tax: Decimal = 0)` (`:35-44`) | | | 분수(`0.0015`=0.15%) |
| `TaxRate.total` | property `-> Decimal` (`:42-44`) | 합계 | | |
| `TAX_SCHEDULE` | `tuple[_TaxPeriod, ...]` (`:60-68`) | 7행 | | 시행일 오름차순 |
| `tax_rate` | `(on: date, market: Any) -> TaxRate` (`:72`) | `TaxRate` | `ValueError`(시장), `TypeError`(날짜형) | |
| `sell_tax_rate` | `(on: date, market: Any) -> float` (`:83`) | float 총세율 | 같음 | 리서치용 |
| `_TaxPeriod` | private dataclass (`:47-51`) | | | `effective`, `kospi`, `kosdaq` |
| `_bp` | private `(securities: str, rural: str="0") -> TaxRate` (`:54`) | | | **퍼센트** 문자열 → 분수 |
| `_EFFECTIVE` | private `list[date]` (`:69`) | | | bisect 키 |

## 3. 함수·클래스별 상세

### 3.1 `TaxRate` (`:35-44`)
- 불변 dataclass. `total = securities_tax + rural_special_tax` (`:44`), `Decimal` 정확 산술.

### 3.2 `_bp(securities, rural="0")` (`:54-56`)
- `TaxRate(Decimal(securities) / 100, Decimal(rural) / 100)` — `"0.05"` → `Decimal("0.0005")`. 이름은 `_bp` 지만 입력은 **퍼센트** 다(소견 3).

### 3.3 `TAX_SCHEDULE` (`:60-68`) — 표

| 시행일 | KOSPI 거래세 + 농특세 = 합계 | KOSDAQ |
|---|---|---|
| `date.min`(이전 전부) | 0.15% + 0.15% = 0.30% | 0.30% |
| 2019-06-03 | 0.10% + 0.15% = 0.25% | 0.25% |
| 2021-01-01 | 0.08% + 0.15% = 0.23% | 0.23% |
| 2023-01-01 | 0.05% + 0.15% = 0.20% | 0.20% |
| 2024-01-01 | 0.03% + 0.15% = 0.18% | 0.18% |
| 2025-01-01 | 0.00% + 0.15% = 0.15% | 0.15% |
| 2026-01-01 | 0.05% + 0.15% = 0.20% | 0.20% |

`docs/guide.md` "거래세 스케줄" 표와 일치한다. `date.min` 행은 2019-06-03 이전 모든 날을 0.30% 로 본다.

### 3.4 `tax_rate(on, market)` (`:72-80`)
- 목적: `on` 날짜 매도에 적용되는 `TaxRate`.
- 입력: `date`, `datetime`, `pd.Timestamp`(`.date()` 가 있는 모든 객체); `market` 은 `Market.parse` 가 받는 무엇이든.
- 단계:
  1. `on` 에 호출 가능한 `.date` 가 있으면 `on.date()`, 아니면 `on` 그대로(`:77`). `datetime.date` 인스턴스에는 `.date()` 메서드가 없으므로 그대로 쓰인다.
  2. `TAX_SCHEDULE[bisect_right(_EFFECTIVE, day) - 1]` (`:78`) — 시행일 당일부터 새 세율(시행일과 같은 날이면 `bisect_right` 가 그 행 다음을 가리켜 `-1` 로 그 행).
  3. `Market.parse(market)` (`:79`); KOSPI 면 `kospi`, 아니면(KOSDAQ·KONEX) `kosdaq` (`:80`).
- 엣지:
  - ISO 문자열 `"2025-03-04"` → `.date` 없음 → `bisect` 가 `str` 과 `date` 를 비교하다 `TypeError`(소견 2).
  - `np.datetime64` → `.date` 없음 → `TypeError`.
  - tz-aware `datetime` → 자기 시간대 날짜(1월 1일은 휴장일이라 실무 영향은 사실상 없음).
  - 모르는 시장 → `ValueError`.
- 복잡도 O(log 7).

### 3.5 `sell_tax_rate(on, market)` (`:83-85`)
- `float(tax_rate(on, market).total)` — `Decimal("0.0020")` → `0.002`. float 변환이라 `0.0018` 같은 값은 가장 가까운 이진 float.

## 4. 데이터 흐름 명세

```
거래일(date|datetime|Timestamp) ─┐
시장(Market|"KOSDAQ"|"코스닥"…) ──┴→ tax_rate ─→ TaxRate(Decimal 분수)
                                         ├→ .total ─→ costs.model.KoreanCostModel._tax_rate (config 세율이 None 일 때)
                                         └→ sell_tax_rate (float) ─→ costs.model.round_trip_cost, costs.impact.trade_cost_bp(×1e4 → bp)
TAX_SCHEDULE ─→ scripts/make_hero.py (README 그림)
```

단위: 매도대금 대비 **분수**. bp 변환은 호출부(`impact`) 몫.

## 5. 상태·동시성·I/O

모듈 상수(`TAX_SCHEDULE`, `_EFFECTIVE`)만. `_EFFECTIVE` 는 `list` 라 기술적으로 변경 가능하지만 아무도 바꾸지 않는다. I/O 없음.

## 6. 불변 조건과 계약

- `TAX_SCHEDULE` 은 시행일 오름차순이어야 bisect 가 맞다(`tests/costs/test_tax_schedule.py:59` 가 고정).
- **비용 모델 기본값은 정가** — 감면·면제를 스케줄에 넣지 않는다(CLAUDE.md).
- KONEX = KOSDAQ 세율은 미검증 가정이다. 실제 KONEX 세율(역사적으로 0.10% 로 알려짐)이 확인되면 별도 열이 필요하다(`:18-19`).
- 세율 값을 바꾸면 과거 백테스트 숫자가 바뀐다 — 근거(1차 출처)와 함께 바꿔야 한다.

## 7. 리뷰 소견

1. **[Low] KONEX 세율이 미검증 가정으로 KOSDAQ 에 묶여 있다** — `tax.py:80`. 모듈 docstring(`:18-19`)이 이미 경고하지만, 코드 경로에는 경고가 없어 KONEX 종목을 넣은 호출부는 아무 신호 없이 KOSDAQ 세율을 받는다. 제안: KONEX 분기에서 `warnings.warn(..., stacklevel=2)` 를 한 번 내거나, `_TaxPeriod` 에 `konex: TaxRate | None` 을 두고 `None` 이면 `NotImplementedError` 를 던지는 엄격 모드를 옵션으로 둔다(기본값 동작 불변).
2. **[Info] 문자열·`np.datetime64` 날짜를 받지 못한다** — `tax.py:77-78`. 같은 패키지의 `TradingCalendar` 는 ISO 문자열을 받는데 여기는 `TypeError` 다(실패는 시끄럽다). 일관성을 원하면 `market.calendar._as_date` 와 같은 변환기를 쓴다. 기존 입력의 결과는 바뀌지 않는다.
3. **[Info] `_bp` 이름이 단위를 오도한다** — `tax.py:54-56`. 입력은 퍼센트(`"0.15"` = 0.15%)이고 bp 가 아니다. `_pct` 로 바꾸면 표를 읽는 사람이 단위를 헷갈리지 않는다(private 이름이라 외부 영향 없음).
4. **[Info] 2019-06-03 이전 전체를 한 행으로** — `tax.py:61`. 1996~2019 사이 실제 세율 변화가 있었다면 그 시기 백테스트 비용이 부정확하다. 데이터 범위(소비 레포는 주로 2010 이후)와 출처가 확인되기 전에는 docstring 에 "2019-06-03 이전은 단일 근사" 라고 적는다.

## 8. 테스트 커버리지

- `tests/costs/test_tax_schedule.py` — 단계별 세율(`:31`), KONEX=KOSDAQ(`:41`), 시장 별칭·`datetime` 입력(`:47`), float 총세율(`:53`), 정렬(`:59`), `rural_special_tax` 기본 0(`:64`).
- 간접: `tests/costs/test_cost_model.py:76-115` (`TestDatedTax`), `tests/costs/test_impact.py:94` (세 시장·날짜 조합).
- 미검증: 문자열·`np.datetime64` 입력의 `TypeError`, 시행일 경계 당일(bisect_right) 명시 테스트는 `:31` 단계 테스트가 일부 커버.
