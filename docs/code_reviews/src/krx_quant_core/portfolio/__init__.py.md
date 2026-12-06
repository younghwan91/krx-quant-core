# `src/krx_quant_core/portfolio/__init__.py` — 심층 리뷰

> 기준 커밋 c25c58d · 9줄 · `portfolio` 패키지 진입점(`optimize` 와 그 데이터 클래스 재수출, cvxpy 없이 import 가능)

## 1. 역할과 위치

- 층: 패키지 진입점이다. docstring(`:1-5`)은 "팩터 위험모델 위의 제약 평균-분산 최적화"라고 소개하고, cvxpy 가 선택 의존성(`pip install krx-quant-core[portfolio]`)이며 패키지 import 는 cvxpy 없이 되고 `optimize` 를 부를 때 안내 `ImportError` 가 난다고 적는다.
- `:7` `from krx_quant_core.portfolio.optimize import Constraints, CostParams, OptResult, optimize` — 절대 import 다(`risk/__init__.py` 는 상대 import 를 쓴다. 동작 차이는 없다).
- import 연쇄: `portfolio.optimize` → `numpy`, `krx_quant_core.costs.impact`(→ `costs.model`, `costs.tax`). cvxpy·scipy 는 `optimize()` 호출 시점에만 import 한다(`optimize.py:188-195`, `:304`).
- 쓰는 곳(grep `src/ tests/ scripts/`): `tests/portfolio/test_optimize.py`. src·scripts 안 호출부는 없다(소비 레포 연구 코드가 쓴다).

## 2. 공개 API 표

| 이름 | 출처 | 비고 |
|---|---|---|
| `Constraints` | `optimize.py:75-118` | frozen dataclass, 기본 완전 투자 롱온리 |
| `CostParams` | `optimize.py:56-72` | frozen dataclass |
| `OptResult` | `optimize.py:121-151` | frozen dataclass + `ok` |
| `optimize` | `optimize.py:198-437` | 함수 |

`__all__` (`:9`)은 위 네 이름이고, `optimize.py:39` 의 `__all__` 과 같다.

## 3. 함수·클래스별 상세

- 정의가 없다. 세부 동작은 `portfolio/optimize.py.md` 를 본다.
- 이름 충돌 주의: 서브모듈 `krx_quant_core.portfolio.optimize` 와 함수 `optimize` 가 같은 이름이다. `__init__` 이 함수를 패키지 속성 `optimize` 로 바인딩하므로, `import krx_quant_core.portfolio as p; p.optimize` 는 **함수**다. 서브모듈 객체는 `sys.modules["krx_quant_core.portfolio.optimize"]` 나 `importlib.import_module` 로 접근해야 한다. 속성 탐색으로 경로를 푸는 도구(문자열 경로 monkeypatch 등)를 쓸 때는 함수 객체가 먼저 잡히지 않는지 확인해야 한다. 현재 테스트는 `sys.modules["cvxpy"]` 만 패치하므로(`test_missing_cvxpy_gives_install_hint`) 이 문제와 무관하다.

## 4. 데이터 흐름 명세

```
import krx_quant_core.portfolio
   └► portfolio/__init__.py
        └► portfolio/optimize.py ── numpy, costs.impact (participation, sqrt_impact_bp, trade_cost_bp)
             (cvxpy·scipy 는 optimize() 호출 때 지연 import → 없으면 설치 안내 ImportError)
```

## 5. 상태·동시성·I/O

- import 시점 I/O·환경변수·전역 상태가 없다.

## 6. 불변 조건과 계약

1. cvxpy 없이 `import krx_quant_core.portfolio` 가 성공해야 한다(spec §2 "호출 시점에 안내 예외"). `test_missing_cvxpy_gives_install_hint` 가 `optimize()` 호출 시 `ImportError` 를 확인한다. CI 의 `[dev]` 잡(cvxpy 없음)에서는 `tests/portfolio/test_optimize.py` 전체가 `importorskip` 으로 skip 된다.
2. 공개 이름 네 개는 소비 레포 API 다.

## 7. 리뷰 소견

1. **[Info] "cvxpy 없이 import 가능" 계약은 간접적으로만 검증된다** — `portfolio/__init__.py:7`, `tests/portfolio/test_optimize.py:19`, `:26`, `:411`
   - 테스트 모듈은 최상단에서 `from krx_quant_core.portfolio import ...` 를 하고(`:19`), cvxpy skip 은 모듈 단위가 아니라 `cvx` 픽스처 단위다(`:26`). `test_missing_cvxpy_gives_install_hint`(`:411`)는 `cvx` 픽스처를 받지 않는다. 그래서 cvxpy 가 없는 CI `[dev]` 잡에서도 모듈 수집이 성공하고 이 테스트가 실행된다. 결과적으로 계약이 지켜지지만, 이를 명시하는 전용 테스트(예: 서브프로세스에서 cvxpy 를 가린 채 import)는 없다. 누군가 테스트 모듈에 모듈 단위 `importorskip` 을 넣으면 이 간접 검증이 사라진다는 점만 기록한다.

2. **[Info] 함수와 서브모듈의 이름이 같다** — `portfolio/__init__.py:7`
   - §3 에 적은 대로 문자열 경로 패치·`importlib` 사용 시 혼동 여지가 있다. 이름을 바꾸면 API 가 깨지므로 현 상태를 유지하고 문서에 남긴다.

## 8. 테스트 커버리지

- 직접 테스트는 없다. `tests/portfolio/test_optimize.py` 가 `from krx_quant_core.portfolio import ...` 로 이 파일을 통과한다.
- `__all__` 일치 검사는 없다.
