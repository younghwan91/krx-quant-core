# `src/krx_quant_core/costs/impact.py` — 심층 리뷰

> 기준 커밋 c25c58d · 162줄 · 크기 의존 거래비용. 제곱근 충격 법칙 `Y·σ·√(Q/ADV)` 과 정가 수수료·일자별 매도세·반스프레드를 합친 편도 비용(bp, 배열 브로드캐스트), 그리고 단위 사고를 막는 입력 가드.

## 1. 역할과 위치

- 비용층의 포트폴리오용 확장. `costs.model` 의 비용은 주문 크기와 무관한 평탄값이라, ADV 대비 크게 사고파는 북에서는 충격을 더한다(`impact.py:1-4`).
- 충격 계수 `y=1.0` 은 Tóth et al.(2011) 문헌 중앙값의 **보정 전 자리표시값**이다(`:6-9`). 소비 레포가 `y` 를 1·2배로 돌려 결론의 견고성을 본다.
- 단위 가드가 존재 이유의 절반이다(`:14-22`): `daily_bars.trade_value` 는 **백만원**인데 원으로 넣어야 한다 — 그대로 넣은 사고가 두 번 있었다(quant-airflow CLAUDE.md §3). ADV < 1e6 원이면 `ValueError`. `daily_vol` 은 분수(퍼센트 입력 방지로 1 초과 거부).
- NaN 은 지우지 않고 흘린다(ADV 모르는 종목 비용은 NaN, 0 아님, `:24`).
- 의존: `costs.model.DEFAULT_COMMISSION_RATE`(`:34`), `costs.tax.sell_tax_rate`(`:35`), numpy.
- 사용처: `portfolio/optimize.py:37` → `:275-280`(BUY/SELL 선형 비용 `trade_cost_bp("BUY", 0.0, …)`, 충격 계수 `k_imp = sqrt_impact_bp(AUM, ADV, σ, y)/1e4`), `:349-350`(참여율 상한 `participation`); `costs/__init__.py:3-8`.

## 2. 공개 API 표

`__all__ = ["MIN_ADV_VALUE", "participation", "sqrt_impact_bp", "trade_cost_bp"]` (`:37`)

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `MIN_ADV_VALUE` | `1e6` (`:40`) | float | | 원 단위 하한 가드 |
| `participation` | `(notional, adv_value) -> np.ndarray` (`:69`) | `|notional|/ADV` 분수 | `ValueError`(ADV) | |
| `sqrt_impact_bp` | `(notional, adv_value, daily_vol, *, y=1.0) -> np.ndarray` (`:81`) | bp | `ValueError`(ADV·vol·y) | 부호 무시 |
| `trade_cost_bp` | `(side, notional, adv_value, daily_vol, market, trade_date, *, half_spread_bp, y=1.0) -> np.ndarray` (`:110`) | 편도 bp | `ValueError`(side·spread·ADV·vol·y·시장) | `half_spread_bp` 필수 |
| `_BP` | `1e4` (`:42`) | | | private |
| `_adv` / `_vol` | private (`:45`, `:58`) | float64 배열 | `ValueError` | 가드 |

## 3. 함수·클래스별 상세

### 3.1 `_adv(adv_value)` (`:45-55`)
- 단계: `np.asarray(…, float64)` (`:46`); `bad = adv < 1e6` (`:48`) — NaN 비교는 False 라 결측은 통과(`:47`); 하나라도 있으면 개수와 최솟값을 담은 `ValueError` (`:49-54`).
- 엣지: 0·음수 ADV 도 `< 1e6` 이라 거부. `inf` 통과. 스칼라 입력은 0-d 배열.
- 복잡도 O(N).

### 3.2 `_vol(daily_vol)` (`:58-66`)
- 음수 → `ValueError` (`:60-61`), 1 초과 → `ValueError`(퍼센트 입력 의심, `:62-65`). NaN 통과. 정확히 1.0 은 허용(KRX ±30% 제한폭 아래에서 사실상 불가능한 값이지만 경계는 열려 있다).

### 3.3 `participation(notional, adv_value)` (`:69-78`)
- `np.abs(notional) / _adv(adv)` (`:77-78`). 분수(`0.05` = ADV 의 5%). 최적화 제약과 사후 보고가 같은 식을 쓴다(`:72`).
- 브로드캐스트 규칙은 numpy 기본. `notional` 의 단위는 검사하지 않는다(소견 2).

### 3.4 `sqrt_impact_bp(notional, adv_value, daily_vol, *, y=1.0)` (`:81-107`)
- 식: `y · vol · sqrt(|Q| / ADV) · 1e4` (`:107`).
- 단계: `y < 0` → `ValueError` (`:102-103`); `_adv`, `_vol` 가드(`:104-105`); `q = |notional|` (`:106`); 계산(`:107`).
- 성질: 매수·매도 대칭, 부호 무시. 동차성 — 주문 `s` 배 → bp `√s` 배, 원화 비용 `s^{3/2}` 배(`:90-91`) — 최적화의 `k_i |Δw_i|^{3/2}` 항.
- 엣지: `y` 가 NaN 이면 `y < 0` 이 False 라 통과하고 결과 전체가 NaN(소견 3). `notional=0` → 0bp. ADV NaN → NaN.
- 복잡도 O(N).

### 3.5 `trade_cost_bp(side, notional, adv_value, daily_vol, market, trade_date, *, half_spread_bp, y=1.0)` (`:110-162`)
- 목적: 편도 비용(bp, 거래대금 대비) = 수수료 + 매도세 + 반스프레드 + 충격(`:121`).
- 단계:
  1. `sides = np.char.upper(np.asarray(side, dtype=str))` (`:144`); `BUY`/`SELL` 이 아니면 고유값 목록과 함께 `ValueError` (`:145-147`). 공백이 붙은 값도 거부(strip 안 함 — 엄격).
  2. `hs = asarray(half_spread_bp, float64)`; 음수 → `ValueError` (`:148-150`). 기본값이 없는 것은 일부러다 — 0 기본은 스프레드를 잊은 백테스트를 조용히 낙관적으로 만든다(`:126-127`).
  3. 세율(bp): `market` 이 스칼라면 `sell_tax_rate(trade_date, market) * 1e4` (`:152-154`); 배열이면 고유 시장별로 한 번씩 계산해 dict 로 매핑, 원래 shape 로 복원(`:155-158`).
  4. `commission_bp = float(DEFAULT_COMMISSION_RATE) * 1e4` (`:160`) — 1.5bp 근방.
  5. `impact = sqrt_impact_bp(notional, adv, vol, y=y)` (`:161`).
  6. `commission_bp + where(sides=="SELL", tax_bp, 0) + hs + impact` (`:162`).
- 출력: float64 배열(입력들의 브로드캐스트 shape).
- 엣지: `trade_date` 는 스칼라 하나(종목별 날짜 불가). 시장 배열 원소가 해시 불가(리스트 등)면 `set()` 에서 `TypeError`. `half_spread_bp` NaN 은 통과해 NaN. `side` 배열과 다른 입력의 shape 이 맞지 않으면 numpy 브로드캐스트 오류.
- 복잡도 O(N + 고유 시장 수).

## 4. 데이터 흐름 명세

```
notional (원, 부호 무시) ───────────────┐
adv_value (원; daily_bars.trade_value×1e6) ─_adv 가드(<1e6 원 거부, NaN 통과)─┤
daily_vol (분수; 0≤σ≤1) ─_vol 가드───────────┤
y (≥0) ────────────────────────────────────┴→ sqrt_impact_bp = y·σ·√(|Q|/ADV)·1e4  (bp)
side (BUY/SELL, 배열 가능) ─┐
market (스칼라|배열) + trade_date ─ sell_tax_rate ×1e4 ─┤
half_spread_bp (≥0, 필수) ──┤
DEFAULT_COMMISSION_RATE ×1e4 ─┴→ trade_cost_bp (bp, float64 배열)
                                     └→ portfolio.optimize: 선형 비용 계수(÷1e4), 충격 계수 k_i, 참여율 제약
원화 비용 = bp/1e4 · notional
```

## 5. 상태·동시성·I/O

상수(`MIN_ADV_VALUE`, `_BP`)만. 순수 함수. I/O 없음.

## 6. 불변 조건과 계약

- 입력 단위: `notional`·`adv_value` 원, `daily_vol` 분수, 출력 bp(거래대금 대비). 가드 문턱(`1e6` 원, `vol ≤ 1`)은 사고 방지 장치라 낮추지 않는다.
- NaN 은 지우지 않는다(0 으로 바꾸면 결측 종목이 공짜가 된다).
- 수수료·세율은 여기서 다시 정의하지 않는다 — `DEFAULT_COMMISSION_RATE`·`sell_tax_rate` 를 쓴다(`:10-12`). 할인·면제·리베이트 불포함(정가 원칙).
- `half_spread_bp` 는 기본값 없는 필수 키워드.

## 7. 리뷰 소견

1. **[Low] `y` 가 NaN 이면 가드를 지나 전체 결과가 NaN** — `impact.py:102`. 트리거: 설정 파일에서 `y` 를 못 읽어 `float("nan")` 이 들어오면 `y < 0` 은 False → 모든 종목 충격 비용 NaN → `portfolio.optimize` 의 충격 계수 전부 NaN. ADV NaN(종목 하나)과 달리 전 종목 결측이 된다. 제안: `if not (y >= 0): raise ValueError` 로 NaN 도 거부(정상 입력 결과 불변).
2. **[Info] `notional` 단위는 가드되지 않는다** — `impact.py:78,106`. ADV 는 원 단위 가드가 있지만, `notional` 을 백만원으로 넣으면 참여율이 1e-6 배, 충격 bp 가 1e-3 배로 조용히 줄어든다. 일반적인 하한 가드는 어렵지만(작은 주문은 정상), 문서의 "단위" 절에 `notional` 도 같은 사고 대상임을 명시하고, 최적화 쪽에서 AUM 하한 가드를 두는 것을 검토한다.
3. **[Info] 수수료율을 바꿀 수 없다** — `impact.py:160`. `trade_cost_bp` 는 `DEFAULT_COMMISSION_RATE` 를 하드와이어한다. 정가 원칙상 의도로 보이나, 수수료가 다른 계좌(정가가 다른 브로커)를 모델링하려면 함수를 우회해야 한다. 필요해지면 `commission_rate` 키워드(기본 = 상수)를 추가하면 기존 숫자는 그대로다.
4. **[Info] `trade_date` 는 호출 단위 스칼라** — `impact.py:116,154,157`. 리밸런스 하루 단위 사용(최적화)에는 맞지만 여러 날의 체결을 한 번에 벡터화할 수 없다. docstring 에 명시하면 충분하다.

## 8. 테스트 커버리지

- `tests/costs/test_impact.py` — 식(`:22`), 단조·대칭(`:31`), 동차성(`:44`), 참여율(`:55`), ADV 단위 가드(`:69`), NaN ADV 통과(`:78`), vol 단위 가드(`:83`), 구성요소 합(`:96`), 종목별 side·market 배열(`:107`, 별칭 `"코스닥"` 포함 `:94`), 잘못된 입력 거부(`:119`).
- `tests/portfolio/test_optimize.py:18` — 최적화 경로에서 간접 사용.
- 미검증: `y=NaN`, `half_spread_bp=NaN`, 0-d/스칼라 전부 입력의 반환 shape.
