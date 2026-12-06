# `src/krx_quant_core/market/__init__.py` — 심층 리뷰

> 기준 커밋 c25c58d · 64줄 · `market` 하위 모듈의 공개 이름을 한곳에 재수출하는 파사드.

## 1. 역할과 위치

시장 규칙층(종목코드·호가단위·가격제한폭·세션·거래일 달력)의 패키지 진입점이다. 로직은 없고 다섯 하위 모듈에서 이름을 끌어와 `__all__` 로 고정한다. 이 파일을 import 하면 `calendar`(pandas), `ticks`(numpy, `kiwoom_client`), `session`(zoneinfo) 이 모두 로드된다 — 특히 `ticks` import 시 `_load_bands()` 의 정본 대조가 실행된다(`market/ticks.py:69`).

사용처: `tests/market/test_limits.py:122` (`from krx_quant_core.market import limits` — 서브모듈 접근). src 안의 다른 패키지는 전부 서브모듈 경로(`krx_quant_core.market.session` 등)로 직접 import 한다(§8 grep 참조).

## 2. 재수출 표

| 이름 | 출처 모듈 | 줄 |
|---|---|---|
| `TradingCalendar`, `align_to_trading_days` | `market.calendar` | `:3` |
| `Market`, `is_valid_code`, `normalize_code` | `market.codes` | `:4` |
| `LIMIT_RATE`, `limit_down_price`, `limit_up_price`, `near_limit_up` | `market.limits` | `:5-10` |
| `CLOSING_AUCTION_START`, `KST`, `PRE_OPEN_AUCTION_START`, `REGULAR_CLOSE`, `REGULAR_OPEN`, `in_regular_session`, `in_window`, `now_kst`, `parse_hhmm`, `past_cutoff` | `market.session` | `:11-22` |
| `KRX_LOT_SIZE`, `is_tick_valid`, `round_to_tick`, `round_to_tick_up`, `shift_ticks`, `tick_size`, `tick_size_int`, `ticks_in`, `ticks_in_float` | `market.ticks` (`round_to_tick`·`tick_size`·`ticks_in` 은 다시 `kiwoom_client.tick_size` 의 객체) | `:23-33` |

`__all__` (`:35-64`) 은 위 28개 이름과 정확히 일치한다.

**하위 모듈 `__all__` 에는 있으나 여기서 재수출하지 않는 이름**:
- `market.calendar.PUBLISHED_COLUMN` (`calendar.py:20`)
- `market.ticks.ETF_TICK_BANDS`, `market.ticks.tick_size_array` (`ticks.py:31,38`)

이들은 서브모듈 경로로만 접근된다(`data/daily.py:49` 가 `..market.ticks import tick_size_array`, `backtest/lob/ticks.py:19` 가 `ETF_TICK_BANDS`).

## 3. 함수·클래스별 상세

함수·클래스 정의 없음.

## 4. 데이터 흐름 명세

```
kiwoom_client.tick_size ─→ market.ticks ─┐
                         market.limits ─┤
zoneinfo ─→ market.session ─────────────┼─→ market/__init__ (__all__ 28개) ─→ 소비 레포 `from krx_quant_core.market import …`
pandas ─→ market.calendar ──────────────┤
re ─→ market.codes ─────────────────────┘
```

## 5. 상태·동시성·I/O

자체 상태 없음. import 부수효과: `ticks._load_bands()` 가 `kiwoom_client.tick_size` 의 private 표와 정본 함수를 대조하고, 어긋나면 `RuntimeError` 로 import 를 실패시킨다.

## 6. 불변 조건과 계약

- 재수출 이름은 소비 레포가 `from krx_quant_core.market import X` 로 쓰는 공개 표면이다. 이름 제거·개명은 소비 레포를 깨므로 새 버전 릴리스와 핀 올림 절차가 필요하다.
- `round_to_tick`·`tick_size`·`ticks_in` 은 `kiwoom_client` 의 **같은 객체**여야 한다(`tests/market/test_ticks.py:111` `test_reexports_are_kiwoom_client_objects`).

## 7. 리뷰 소견

1. **[Info] 공개 표면 불일치** — `market/__init__.py:35-64`. `tick_size_array`·`ETF_TICK_BANDS`·`PUBLISHED_COLUMN` 은 하위 모듈 `__all__` 에 있으나 패키지 레벨에서는 빠졌다. 의도(내부 전용)라면 하위 모듈 `__all__` 에서도 밑줄 처리하거나, 공개라면 여기에 추가해 두 층의 계약을 맞춘다. 소비자가 `from krx_quant_core.market import tick_size_array` 를 시도하면 `ImportError`.

## 8. 테스트 커버리지

- 재수출 자체를 검사하는 테스트는 `tests/market/test_ticks.py:111`(kiwoom 객체 동일성) 하나다. `__all__` 과 실제 이름의 일치는 테스트되지 않는다(import 가 성공하면 일치함은 자명).
