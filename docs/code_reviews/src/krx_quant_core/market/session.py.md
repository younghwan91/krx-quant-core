# `src/krx_quant_core/market/session.py` — 심층 리뷰

> 기준 커밋 c25c58d · 86줄 · KST 시간대 정본, 정규장·동시호가 시각 상수, `HHMM` 문자열 헬퍼(fail-open 규약), 정규장 여부 판정.

## 1. 역할과 위치

- 시장 규칙층의 시계 모듈. daytrade-it 이 `KST` 를 두 번 정의하고 scalp-it 이 naive 로컬시각을 KST 로 가정하던 것을 한곳에 모았다(`session.py:1-9`). 의존성은 표준 라이브러리(`datetime`, `zoneinfo`)뿐.
- 사용처(src):
  - `KST`: `backtest/replay.py:35`, `data/intraday.py:33`, `risk/dart_db.py:24`.
  - `now_kst`: `costs/model.py:51`(날짜 없는 세율 조회), `execution/guards.py:34`, `execution/kiwoom_broker.py:88`, `execution/oms.py:44`, `risk/dart_db.py:24`, `runtime/cli.py:31`, `runtime/nightly.py:44`, `runtime/oos.py:23`, `runtime/runs.py:38`.
  - `REGULAR_CLOSE`: `data/daily.py:48` → `:669` (장마감 컷오프 `Timedelta`).
  - `past_cutoff`·`in_window`·`parse_hhmm`·`in_regular_session`·`PRE_OPEN_AUCTION_START`·`CLOSING_AUCTION_START`·`REGULAR_OPEN`: src 내 사용처 없음 — 소비 레포(scalp-it `realtime/leader_scan.py` 계열) 전용.

## 2. 공개 API 표

`__all__` (`:16-27`) 10개.

| 이름 | 시그니처/값 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `KST` | `ZoneInfo("Asia/Seoul")` (`:29`) | — | tzdata 없으면 import 시 `ZoneInfoNotFoundError` | |
| `PRE_OPEN_AUCTION_START` | `time(8, 30)` (`:32`) | | | 장전 동시호가 |
| `REGULAR_OPEN` | `time(9, 0)` (`:34`) | | | |
| `CLOSING_AUCTION_START` | `time(15, 20)` (`:36`) | | | 장마감 동시호가 |
| `REGULAR_CLOSE` | `time(15, 30)` (`:38`) | | | 단일가 체결 시각 |
| `now_kst` | `() -> datetime` (`:41`) | tz-aware KST | — | |
| `parse_hhmm` | `(text: str) -> time` (`:46`) | `time` | `ValueError` | `"0930"`·`"09:30"` |
| `past_cutoff` | `(now_hhmm: str, cutoff: str) -> bool` (`:54`) | bool | `AttributeError`(비문자열) | 형식 오류 → False |
| `in_window` | `(now_hhmm: str, window: str) -> bool` (`:65`) | bool | `AttributeError`(비문자열) | 빈 창·일부 형식 오류 → True |
| `in_regular_session` | `(ts: datetime) -> bool` (`:79`) | bool | — | 휴장일 미고려 |

## 3. 함수·클래스별 상세

### 3.1 상수 (`:29-38`)
- `KST` 는 `zoneinfo` 객체라 서머타임 없는 +09:00 고정 오프셋과 같다. 시스템 tzdata(또는 `tzdata` 패키지)가 없으면 import 단계에서 실패한다.
- 시각 상수 넷은 naive `datetime.time`. 특수일(수능일 10:00 개장, 연초 개장일 10:00 등) 변동은 표현하지 않는다.

### 3.2 `now_kst()` (`:41-43`)
- `datetime.now(KST)` — tz-aware. 테스트에서 monkeypatch 대상이 된다(`tests/costs/test_cost_model.py:95-98` 가 `krx_quant_core.costs.model.now_kst` 를 바꾼다).

### 3.3 `parse_hhmm(text)` (`:46-51`)
- 단계: `strip()` 후 `:` 제거(`:48`) → 4자리 숫자가 아니면 `ValueError`(`:49-50`) → `time(int(HH), int(MM))` (`:51`).
- 엣지: `"2460"`·`"2500"` 은 `time()` 생성자가 `ValueError`(같은 예외형). `"9:30"` → `"930"` 3자리 → `ValueError`. `"09:3:0"` → `"0930"` 으로 통과(콜론 위치 검사 없음).

### 3.4 `past_cutoff(now_hhmm, cutoff)` (`:54-62`)
- 목적: `now` 가 `cutoff` 를 **엄격히** 지났나. 오타로 하루를 날리지 않도록 형식 오류면 False(막지 않음, `:57`).
- 단계: `cut = cutoff.strip().replace(":", "")` (`:59`); 비었거나 숫자가 아니면 False (`:60-61`); `now_hhmm.replace(":", "") > cut` **문자열 사전식 비교** (`:62`).
- 엣지: `now_hhmm` 은 검증하지 않는다. 4자리 0-채움이 아닌 `"930"` 은 `"930" > "1000"` 이 참이라 09:30 에 "10:00 지남" 이 된다(소견 2). `cutoff="10"`(2자리) → `"0930" > "10"` 은 False, `"1000" > "10"` True — 자릿수가 다르면 의미가 깨진다. 같은 시각이면 False(경계 미포함).

### 3.5 `in_window(now_hhmm, window)` (`:65-76`)
- 목적: `"0900-0930"` 양끝 포함 창 안인가. 빈 창 → True, 형식 오류 → True(fail-open, `:68`).
- 단계: 빈 문자열이면 True (`:70-71`); `window.split("-", 1)` 의 두 조각을 strip·콜론 제거해 `start, end` 에 언패킹(`:73`); `start <= now <= end` 사전식 비교(`:74`); 언패킹 `ValueError`(조각 1개) → True (`:75-76`).
- 엣지(코드로 확인):
  - `"0900"`(대시 없음) → 조각 1개 → `ValueError` → True.
  - `"0900-"` → `end=""` → `start <= now <= ""` 는 항상 False → **항상 차단**(소견 1).
  - `"0930-0900"`(역순) → 항상 False.
  - `"abc-def"` → 사전식 비교로 `"0930"` 은 범위 밖 → False.
  - 자정을 넘는 창(`"2300-0100"`)은 표현 불가(항상 False).

### 3.6 `in_regular_session(ts)` (`:79-86`)
- 목적: 09:00 이상 15:30 미만(KST), 평일인가. 휴장일은 보지 않는다(`:80`).
- 단계: tz-aware 면 `astimezone(KST)`, naive 면 그대로 KST 로 간주(`:84`); `weekday() < 5 and REGULAR_OPEN <= t < REGULAR_CLOSE` (`:85-86`).
- 엣지: 15:20~15:30 장마감 동시호가 구간도 True(연속매매 불가 구간 포함, 소견 4). naive UTC 타임스탬프를 넣으면 9시간 어긋난다. 15:30:00 정각은 False.

## 4. 데이터 흐름 명세

```
시스템 시계 ─→ now_kst() ─→ tz-aware datetime(KST)
                 ├→ costs.model._tax_rate (trade_date 없을 때 오늘 세율)
                 ├→ execution.guards / oms / kiwoom_broker (주문 시각·일자 키)
                 └→ runtime.* (실행 원장 타임스탬프)
설정 문자열 "0900-0930"/"1000" + 현재 "HHMM" ─→ in_window / past_cutoff ─→ bool (소비 레포 진입 게이트)
datetime(naive=KST 간주 | aware) ─→ in_regular_session ─→ bool
REGULAR_CLOSE(time) ─→ data.daily 컷오프 Timedelta(15h30m)
```

## 5. 상태·동시성·I/O

- 전역 상수만. `now_kst` 는 시스템 시계를 읽는다(유일한 I/O 성격). 스레드 안전.

## 6. 불변 조건과 계약

- **fail-open 규약**: `past_cutoff`·`in_window` 는 설정 형식 오류로 거래일을 막지 않는다(`:7-9`, `:57`, `:68`). scalp-it 에서 옮긴 동작이라 그대로 유지한다.
- naive datetime 은 KST 로 간주한다(`:82`).
- `KST` 는 패키지 전체의 단일 정본이다 — 다른 모듈이 `ZoneInfo("Asia/Seoul")` 를 새로 만들지 않는다.

## 7. 리뷰 소견

1. **[Low] `in_window` 의 fail-open 이 일부 형식 오류에서 fail-closed 로 뒤집힌다** — `session.py:73-74`. 트리거: 설정 `window="0900-"`(끝 시각 누락 오타) → `end=""` 라 `start <= now <= ""` 가 모든 시각에 False → 하루 종일 진입 차단. docstring(`:68`)과 모듈 설명(`:7-9`)의 "형식 오류도 True" 규약과 다르다. `"0930-0900"`(역순)도 같다. 제안: 두 조각이 각각 4자리 숫자인지 검사하고 아니면 True 를 반환(규약 일치). 정상 입력의 결과는 바뀌지 않는다.
2. **[Low] 비교가 사전식이라 `now_hhmm` 0-채움을 전제한다** — `session.py:62,74`. 트리거: 호출부가 `f"{h}{m:02d}"` 로 `"930"` 을 만들면 `past_cutoff("930", "1000")` 이 True(09:30 에 컷오프 지남), `in_window("930", "0900-1000")` 이 False. `now_hhmm` 을 검증하지 않으므로 조용히 틀린다. 제안: `now_hhmm` 도 `zfill(4)` 하거나 `parse_hhmm` 으로 `time` 객체 비교. 정상(4자리) 입력 결과는 불변.
3. **[Info] 특수 개장일 미반영** — `session.py:32-38,85-86`. 수능일·연초 개장일처럼 개장·마감 시각이 바뀌는 날에 `in_regular_session` 이 틀린다. docstring 이 휴장일 미고려만 밝히고 시각 변동은 언급하지 않는다. 달력(`market.calendar`)처럼 관측 기반 세션 시각이 필요하면 별도 API 가 맞다.
4. **[Info] `in_regular_session` 이 장마감 동시호가(15:20~15:30)를 포함** — `session.py:86`. 이름이 "정규장" 이라 연속매매 가능 여부로 오해하기 쉽다. 연속매매 판정이 필요한 호출부는 `CLOSING_AUCTION_START` 를 써야 한다는 점을 docstring 에 적는 것이 좋다.

## 8. 테스트 커버리지

- **전용 테스트가 없다.** `grep past_cutoff\|in_window\|in_regular_session\|parse_hhmm tests` 결과 0건.
- `KST` 는 `tests/backtest/test_replay.py:15`, `tests/risk/test_dart_disclosure_db_core.py:15`, `tests/test_vectorize_parity.py:17` 이 픽스처 생성에 쓰고, `now_kst` 는 `tests/costs/test_cost_model.py`, `tests/runtime/test_cli.py`, `tests/execution/test_kiwoom_broker.py` 에서 패치된다.
- 미검증: 문자열 헬퍼의 fail-open 규약 전부, naive/aware 처리, 주말·경계 시각.
