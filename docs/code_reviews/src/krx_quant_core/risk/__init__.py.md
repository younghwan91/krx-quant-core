# `src/krx_quant_core/risk/__init__.py` — 심층 리뷰

> 기준 커밋 c25c58d · 71줄 · `risk` 패키지 공개 이름 재수출(공시 게이트·dart.db·팩터 위험모델·킬스위치)

## 1. 역할과 위치

- 층: 패키지 진입점이다. 로직이 없고 네 서브모듈의 공개 이름을 모아 `__all__` 로 고정한다.
- docstring(`:1`): "리스크 — 공시 심각도 게이트, dart.db 조회, 일일 킬스위치, 횡단면 팩터 위험모델."
- import 순서(`:3-39`): `dart_db` → `disclosure` → `factor_model` → `killswitch`. `dart_db` 가 먼저 `disclosure` 와 `..market.session` 을 끌어온다(`dart_db.py:24-25`).
- 이 패키지를 지나가는 import(grep `src/ tests/ scripts/`):
  - `execution/oms.py:45` `from ..risk.killswitch import KillSwitch`, `backtest/replay.py:36` `from krx_quant_core.risk.killswitch import ...`. 서브모듈 import 라도 패키지 `__init__` 이 먼저 실행되므로, OMS·리플레이를 import 하면 `factor_model`(numpy)·`dart_db`(sqlite3, zoneinfo)·`disclosure` 가 함께 로드된다.
  - `scripts/validate_risk_model.py:26` (`risk.factor_model`), 각 `tests/risk/*`.
- 재수출하지 **않는** 것: `risk/attribution.py` 의 `factor_attribution`. 서브모듈 경로로만 접근할 수 있다(§7 소견 1).

## 2. 공개 API 표

| 이름 | 출처 | 종류 |
|---|---|---|
| `DEFAULT_LOOKBACK_DAYS`, `DEFAULT_MAX_STALENESS` | `dart_db` (`:3-8`) | 상수 |
| `DartDisclosureDB`, `DisclosureDataUnavailable` | `dart_db` | 클래스·예외 |
| `DisclosureSeverity`, `GateAction`, `RiskGate`, `RiskGateConfig`, `RiskGateDecision`, `SentimentLike`, `classify_disclosure_severity` | `disclosure` (`:9-17`) | enum·클래스·프로토콜·함수 |
| `FactorReturns`, `RiskModel`, `bias_statistic`, `build_risk_model`, `cross_section_regression`, `ewma_cov`, `factor_returns`, `industry_dummies`, `specific_var`, `specific_var_history`, `specific_vra`, `standardize` | `factor_model` (`:18-31`) | dataclass·함수 |
| `KILL_CONSECUTIVE`, `KILL_DAILY_LOSS`, `KILL_GIVEBACK`, `KILL_MANUAL`, `KillSwitch`, `KillSwitchConfig` | `killswitch` (`:32-39`) | 상수·클래스 |

`__all__` (`:41-71`)은 위 29개 이름을 정렬해 담는다(대문자 상수 → 클래스 → 함수 순). import 한 이름과 `__all__` 의 집합이 일치한다(§3 대조).

## 3. 함수·클래스별 상세

- 함수·클래스 정의가 없다.
- `__all__` 대조(직접 셈):
  - `dart_db`: `DEFAULT_LOOKBACK_DAYS`, `DEFAULT_MAX_STALENESS`, `DartDisclosureDB`, `DisclosureDataUnavailable` — 4
  - `disclosure`: `DisclosureSeverity`, `GateAction`, `RiskGate`, `RiskGateConfig`, `RiskGateDecision`, `SentimentLike`, `classify_disclosure_severity` — 7
  - `factor_model`: 12
  - `killswitch`: `KILL_CONSECUTIVE`, `KILL_DAILY_LOSS`, `KILL_GIVEBACK`, `KILL_MANUAL`, `KillSwitch`, `KillSwitchConfig` — 6
  - 합계 29개. `__all__` 의 줄 수(`:42-70`, 29줄)와 같다. 빠지거나 남는 이름이 없다.
- 각 서브모듈의 `__all__` 과도 일치한다: `dart_db.py:27-32`, `disclosure.py:388-396`, `factor_model.py:28-41`, `killswitch.py:37-44`. `factor_model` 의 `MARKET` 상수와 `_` 헬퍼는 서브모듈 `__all__` 에도 없다.

## 4. 데이터 흐름 명세

```
import krx_quant_core.risk (또는 그 서브모듈)
   └► risk/__init__.py
        ├ .dart_db ── ..market.session (KST, now_kst) · sqlite3 · .disclosure
        ├ .disclosure (stdlib)
        ├ .factor_model (numpy)
        └ .killswitch (stdlib)
   ※ .attribution (pandas) 은 로드하지 않는다 — 명시 import 때만
```

## 5. 상태·동시성·I/O

- import 시점 부수효과는 모듈 로드뿐이다. 파일·DB·네트워크 접근이 없다. `dart_db` 는 생성자에서도 I/O 를 하지 않는다. 환경변수도 읽지 않는다.

## 6. 불변 조건과 계약

1. `__all__` = 재수출 이름 집합(29개).
2. 서브모듈 import 경로(`krx_quant_core.risk.killswitch` 등)와 패키지 경로가 같은 객체를 가리킨다.
3. 공개 이름을 제거·개명하는 것은 소비 레포 호환성 파괴다(정확 핀이라 릴리스 전까지 영향은 없다).

## 7. 리뷰 소견

1. **[Info] `factor_attribution` 이 재수출되지 않는다** — `risk/__init__.py:3-39`
   - 패키지 docstring(`:1`)과 README.md:85 는 `attribution` 을 `risk/` 구성원으로 소개하지만, `from krx_quant_core.risk import factor_attribution` 은 `ImportError` 가 난다. pandas 는 기본 의존성(`pyproject.toml:36`)이라 지연 로드할 이유가 약하다. 재수출을 추가하거나 docstring 에 "서브모듈 import 전용"을 적는다(동작 불변).

2. **[Info] 실주문 경로가 위험모델 코드까지 import 한다** — `risk/__init__.py:18-31`
   - `execution/oms.py` 가 `..risk.killswitch` 를 import 하면 패키지 `__init__` 이 `factor_model`·`dart_db` 를 함께 로드한다. 기능상 문제는 없다. 다만 `factor_model` 에 import 시점 오류(예: 향후 선택 의존성 추가)가 생기면 실주문 데몬 import 가 같이 실패한다. 선택 의존성을 `risk` 에 추가할 때는 `portfolio.optimize` 처럼 호출 시점 import 를 유지해야 한다는 점을 기록해 둔다.

3. **[Info] 패키지 docstring 이 구성과 어긋난다** — `risk/__init__.py:1`
   - "공시 심각도 게이트, dart.db 조회, 일일 킬스위치, 횡단면 팩터 위험모델"로 네 가지만 적는다. 귀속(`attribution`)이 빠져 있다. 소견 1 과 함께 정리한다.

## 8. 테스트 커버리지

- 이 파일을 직접 겨냥한 테스트는 없다. `tests/risk/*` 가 서브모듈 경로(`krx_quant_core.risk.<mod>`)나 패키지 경로로 import 하면서 간접적으로 실행된다.
- `__all__` 과 실제 이름의 일치를 검사하는 테스트는 없다. 이름 누락은 import 오류로만 드러난다.
