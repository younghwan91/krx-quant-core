# `src/krx_quant_core/__init__.py` — 심층 리뷰

> 기준 커밋 c25c58d · 8줄 · 패키지 루트. 모듈 설명 docstring 과 `__version__` 만 둔다.

## 1. 역할과 위치

- 패키지 최상위 모듈이다. 하위 패키지(`market`·`costs`·`stats`·`backtest`·`execution`·…)를 **하나도 import 하지 않는다** — `import krx_quant_core` 만으로는 pandas·numpy·numba 를 끌어오지 않는다.
- 존재 이유는 버전 문자열의 단일 런타임 노출이다. 릴리스 절차(CLAUDE.md "릴리스" 1단계)의 네 곳(`pyproject.toml`·이 파일·README 설치 줄·`uv.lock`) 중 하나다.
- 사용처:
  - `src/krx_quant_core/runtime/pins.py:18` — `from krx_quant_core import __version__`, `format_table(…, current=__version__)`(`pins.py:100`)에서 소비 레포 핀과 비교한다.
  - `scripts/check_release.py:38-39` — 파일을 **텍스트로** 읽고 정규식 `^__version__\s*=\s*"([^"]+)"` 로 뽑는다(import 하지 않음).
  - `tests/test_release_consistency.py:37` — `krx_quant_core.__version__ == pyproject 버전` 단언.

## 2. 공개 API 표

| 이름 | 종류 | 값 | 비고 |
|---|---|---|---|
| `__version__` | `str` | `"0.9.0"` (`__init__.py:8`) | `__all__` 없음. 릴리스 시 4곳 동시 갱신 |

재수출(re-export): 없음.

## 3. 함수·클래스별 상세

함수·클래스 없음. `__init__.py:1-6` docstring 은 "전략 로직은 여기에 두지 않는다" 는 패키지 경계를 선언한다.

## 4. 데이터 흐름 명세

```
pyproject.toml version ─┐
__init__.py __version__ ─┼─ scripts/check_release.py (정규식 텍스트 대조) ─→ CI release-check / publish.yml
README 설치 줄·uv.lock ──┘
__init__.py __version__ ──→ runtime/pins.py format_table(current=…) ─→ `kqc pins` 표·exit code
```

## 5. 상태·동시성·I/O

모듈 전역 상수 하나. I/O·환경변수·스레드 없음.

## 6. 불변 조건과 계약

- `__version__` 은 `pyproject.toml` 의 `version` 과 같아야 한다(`tests/test_release_consistency.py:37`, `scripts/check_release.py`). v0.2.0~v0.4.2 가 `0.1.1` 로 나간 사고가 이 계약의 배경이다(CLAUDE.md).
- `check_release.py` 가 정규식으로 읽으므로 **한 줄짜리 큰따옴표 리터럴** 형식(`__version__ = "X.Y.Z"`)을 유지해야 한다. 작은따옴표나 동적 계산(`importlib.metadata`)으로 바꾸면 정규식이 빈 목록을 돌려 검사가 실패한다.
- 하위 패키지를 import 하지 않는 성질(가벼운 최상위 import)은 `kqc` CLI 시작 시간과 순환 import 회피에 기대는 암묵적 계약이다.

## 7. 리뷰 소견

1. **[Info] 버전 문자열 형식이 정규식 검사에 묶여 있다** — `__init__.py:8`, `scripts/check_release.py:39`. 형식을 바꾸면(예: 작은따옴표) `check_release` 가 "값 없음"으로 실패한다. 실패는 시끄럽게 나므로 위험은 낮다. 제안: 현 형식 유지. 필요하면 정규식에 `['"]` 를 허용한다.

그 밖에 결함 없음.

## 8. 테스트 커버리지

- `tests/test_release_consistency.py` — `__version__` 과 pyproject·README·lock 대조(`:37`), 임시 트리에 `__init__.py` 를 써서 불일치 검출(`:47`).
- `tests/runtime/test_pins.py:66` — `pins.__version__` 을 써서 기대 exit code 를 계산한다.
- 미검증 경로: 없음(상수 하나).
