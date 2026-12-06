# `src/krx_quant_core/runtime/host.py` — 심층 리뷰

> 기준 커밋 c25c58d · 46줄 · 무거운 작업(백테스트·야간 job)을 정해진 호스트(`simnode`)에서만 돌게 하는 진입점 가드

## 1. 역할과 위치

엔진 내부가 아니라 **진입점**(CLI·`start_run`·`run_nightly`)에서 호스트를 막는다는 설계다(docstring `host.py:1-14`).
daytrade-it `shared/runtime_host.py` 와 scalp-it `cli_closebet._require_simnode_host` 두 벌을 합친 것이다(`host.py:8-9`).
테스트가 `socket.gethostname` 을 패치할 수 있도록 `socket` 모듈 속성으로 조회한다(`host.py:11-13`, `:31`, `:41`).

가져다 쓰는 곳:

| 위치 | 사용 |
|---|---|
| `runtime/__init__.py:4` | 세 이름 재수출 |
| `runtime/runs.py:43`, `:112-115` | `start_run` 의 첫 게이트 — `RuntimeError` 를 `RunRefused` 로 바꿔 던짐 |
| `runtime/nightly.py:46`, `:177-180` | `run_nightly` 게이트 — 같은 변환 |
| `runtime/cli.py:35`, `:131` | `BACKTEST_HOST` 상수만 — 로컬 실행(`bash -s`)과 ssh 실행 분기 |

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `BACKTEST_HOST` | `str` | — | — | `"simnode"` (`host.py:22`) |
| `require_host` | `(expected: str, *, what: str = "this command", hint: str = "") -> None` | `None` | `RuntimeError` | 메시지에 기대·현재 호스트 둘 다 |
| `require_backtest_host` | `() -> None` | `None` | `RuntimeError` | daytrade-it 과 같은 문구 |

## 3. 함수·클래스별 상세

### `require_host(expected, *, what="this command", hint="")` — `host.py:25-36`

- 목적: 현재 호스트명이 `expected` 와 다르면 실행을 거부한다.
- 입력: 기대 호스트명, 메시지용 동작 이름 `what`, 덧붙일 안내 `hint`.
- 알고리즘:
  1. `socket.gethostname()` 으로 현재 호스트명을 얻는다(`host.py:31`).
  2. 정확히 같은 문자열이 아니면(`host.py:32`) `"{what} runs only on {expected!r} (current host: {host!r})."` 를 만들고
     (`host.py:33`), `hint` 가 있으면 공백 하나 뒤에 붙인다(`host.py:34-35`).
  3. `RuntimeError` 를 던진다(`host.py:36`).
- 엣지 케이스: 호스트명이 FQDN(`simnode.lan`)이나 대소문자가 다르면 같은 머신이어도 거부된다(정확 비교). 빈 `expected` 는
  항상 거부된다.
- 복잡도: O(1). 부수효과: 없음(시스템 호출 1회).

### `require_backtest_host()` — `host.py:39-46`

- 목적: `BACKTEST_HOST` 전용 가드. 메시지를 daytrade-it 원본과 바이트 같게 유지한다
  (`"Backtests run only on 'simnode' (current host: ...). ssh simnode-local and run it there."`, `host.py:44-45`).
- `require_host(BACKTEST_HOST, what="Backtests")` 로 대체하지 않는 이유: 그 경우 문구가 `"Backtests runs only on"` 이 되어
  호환 테스트(`tests/runtime/test_host_guard.py:25` `test_backtest_message_is_daytrade_compatible`)가 깨진다.
- 엣지 케이스·복잡도는 위와 같다.

## 4. 데이터 흐름 명세

```
socket.gethostname() ──> 문자열 비교(== BACKTEST_HOST)
        │ 같음 → return None
        └ 다름 → RuntimeError(메시지)
                    ├─ runs.start_run      → RunRefused 로 감싸 던짐 (runs.py:114-115)
                    ├─ nightly.run_nightly → RunRefused 로 감싸 던짐 (nightly.py:179-180)
                    └─ (cli 는 이 함수를 안 쓰고 BACKTEST_HOST 와 직접 비교, cli.py:131)
```

## 5. 상태·동시성·I/O

- 파일·환경변수·subprocess 없음. `socket.gethostname()` 은 매 호출 시스템 호출이다(캐시 없음 — 테스트 패치가 즉시 반영됨).
- 스레드 안전: 공유 상태 없음.

## 6. 불변 조건과 계약

- 반환은 항상 `None`, 실패는 항상 `RuntimeError`(하위 클래스 아님). 호출자(`runs`, `nightly`)가 `RunRefused` 로 바꾸는 것을
  전제로 한다.
- `require_backtest_host` 의 메시지 문자열은 daytrade-it 호환 계약이다(테스트로 고정).
- 호스트 판정은 **호출 시점** 값이다 — 모듈 import 시점에 고정하지 않는다(`host.py:11-13` 의 패치 가능성 보장).

## 7. 리뷰 소견

1. **[Low] 호스트명 정확 비교 — FQDN·대소문자 변형을 거부** — `host.py:32`, `host.py:42`.
   트리거: 시스템 설정 변경으로 `socket.gethostname()` 이 `simnode.local` 이나 `SimNode` 를 돌려주면 simnode 에서도
   `start_run`·`run_nightly` 가 `RunRefused` 로 막힌다(크론 야간 job 전체가 실패로 기록). 제안: 기본 동작은 그대로 두고
   비교 전에 `host.split(".")[0].lower()` 정규화를 하는 별도 함수/옵션을 두거나, 실패 메시지에 정규화 결과를 함께 적는다.
   현재 문구 호환 테스트는 유지된다.
2. **[Info] 같은 판정이 세 곳에 흩어져 있다** — `host.py:31-32`, `host.py:41-42`, `runtime/cli.py:131`.
   `cli._cmd_run` 은 `socket.gethostname() == BACKTEST_HOST` 를 직접 쓴다. 위 1번의 정규화를 넣는다면 세 곳이 갈라질 수 있다.
   제안: `is_backtest_host() -> bool` 헬퍼 하나로 모은다(메시지 함수는 그대로).

## 8. 테스트 커버리지

- `tests/runtime/test_host_guard.py` — 허용(`:14`), 거부(`:19`), daytrade-it 문구 호환(`:25`), `socket` 전역 패치 경로(`:35`),
  상수(`:42`), `require_host` 일반형(`:46`)과 기본 `what`(`:56`).
- 간접: `tests/runtime/test_runs.py:41` (`test_refused_off_simnode_writes_nothing`), `tests/runtime/test_nightly.py:168`
  (`test_run_nightly_refuses_off_simnode`).
- `hint` 결합은 `:46` 테스트가 `msg.endswith(hint)` 로 확인한다.
- 미검증: FQDN·대소문자 변형 호스트명 입력은 테스트가 없다.
