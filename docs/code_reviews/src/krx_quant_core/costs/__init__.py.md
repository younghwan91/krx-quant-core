# `src/krx_quant_core/costs/__init__.py` — 심층 리뷰

> 기준 커밋 c25c58d · 40줄 · 거래비용 하위 모듈(`tax`·`model`·`impact`)의 공개 이름을 재수출하는 파사드.

## 1. 역할과 위치

비용층의 패키지 진입점. 로직 없음. import 순서는 `impact` → `model` → `tax` 지만 `impact` 가 `model`·`tax` 를, `model` 이 `tax`·`market.codes`·`market.session`·`market.ticks` 를 import 하므로 결과적으로 비용층 전체와 `market` 의 세 모듈이 로드된다(`ticks` import 시 정본 대조 실행). numpy 가 필요하다(`impact`).

사용처(패키지 레벨 import): `tests/costs/test_impact.py:10`, `tests/portfolio/test_optimize.py:18`, `tests/backtest/lob/test_lob_grid_golden.py:31`, `docs/guide.md` 예제(`from krx_quant_core.costs import round_trip_cost`). src 내부는 서브모듈 경로로 직접 import 한다(`portfolio/optimize.py:37`, `backtest/lob/sim.py:25`, `backtest/replay.py:28`, `execution/book.py:25`).

## 2. 재수출 표

| 이름 | 출처 | 줄 |
|---|---|---|
| `MIN_ADV_VALUE`, `participation`, `sqrt_impact_bp`, `trade_cost_bp` | `costs.impact` | `:3-8` |
| `DEFAULT_COMMISSION_RATE`, `DEFAULT_KOSDAQ_SLIPPAGE_PCT`, `DEFAULT_KOSDAQ_TAX_RATE`, `DEFAULT_KOSPI_SLIPPAGE_PCT`, `DEFAULT_KOSPI_TAX_RATE`, `CostModelConfig`, `KoreanCostModel`, `TradeCost`, `round_trip_cost` | `costs.model` | `:9-19` |
| `TAX_SCHEDULE`, `TaxRate`, `sell_tax_rate`, `tax_rate` | `costs.tax` | `:20` |

`__all__` (`:22-40`) 17개 = 세 하위 모듈 `__all__` 의 합집합과 정확히 같다(누락 없음). private 이름(`_TaxPeriod`, `_bp`, `_EFFECTIVE`, `_SELL`, `_adv`, `_vol`, `_BP`)은 재수출하지 않는다.

## 3. 함수·클래스별 상세

없음.

## 4. 데이터 흐름 명세

```
costs.tax (Decimal 세율 스케줄) ─→ costs.model (Decimal 체결 비용, float 왕복 비용률) ─→ costs.impact (float bp 배열)
                         └──────────────────────────────→ costs/__init__ (17개 이름) ─→ 소비 레포·문서 예제
```

## 5. 상태·동시성·I/O

없음.

## 6. 불변 조건과 계약

공개 이름 17개는 소비 레포의 import 표면이다. 제거·개명은 릴리스·핀 절차를 거쳐야 한다.

## 7. 리뷰 소견

없음. (하위 모듈과 `__all__` 이 완전히 일치한다.)

## 8. 테스트 커버리지

패키지 레벨 import 를 쓰는 테스트: `tests/costs/test_impact.py`, `tests/portfolio/test_optimize.py`, `tests/backtest/lob/test_lob_grid_golden.py`. 재수출 목록 자체를 검사하는 테스트는 없다.
