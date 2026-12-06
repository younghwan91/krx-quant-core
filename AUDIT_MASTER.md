# AUDIT_MASTER — krx-quant-core 정적 감사

> 기준 커밋 `c25c58d`(main, v0.9.0 이후) · 2026-12-06 · 정적 분석만(테스트·린터·인터프리터를 돌리지 않았다).
> 감사 패스 4개(버그·보안 / 성능·데드코드 / 구조 / 테스트)를 따로 돌리고 오케스트레이터가 위치를 다시 읽어 등급을 매겼다.

## 0. 범위·방법·등급

- 범위: `src/krx_quant_core/**`(86 파일, 약 1.7만 줄), `scripts/`, `pyproject.toml`, `.github/workflows/*.yml`, `.gitignore`.
- 모든 항목은 `파일:줄` 을 실제로 읽어 확인했다. "확인" = 코드 경로를 끝까지 따라감, "개연" = 호출부 배선이나 외부 응답 형식에 달림.
- **설계상 의도라서 결함으로 보지 않은 것**: 주문 제출 무재시도, 킬 스위치가 청산을 막지 않음, `fills_verified=False` 기본,
  통계 함수는 숫자만, 비용 기본값 정가, 호가단위 표 정본은 kiwoom-client.
- **수치 동일성 계약**: 기존 공개 함수의 기본 출력을 바꾸는 패치는 전부 옵트인(새 인자·기본값 유지)으로만 제안한다.

| 등급 | 기준 |
|---|---|
| Critical | 지금 기본 설정으로 실계좌 손실·데이터 파괴가 난다 |
| High | 흔한 인프라 장애(디스크 가득·권한) 하나로 실주문 안전 원칙이 깨지거나, 공용 호스트 자원을 크게 잡아 라이브 데몬을 위협한다 |
| Medium | 특정 배선·입력에서 틀린 숫자·누락이 나거나, 체감되는 성능 병목 |
| Low | 견고성·위생·문서. 당장 틀린 결과는 없다 |

**결과: Critical 0 · High 6 · Medium 13(+ 파일별 심층 리뷰 추가분 17, §7) · Low 24.** High 6건(H1~H6)은 PR
`fix/audit-critical-high` 에서 반영했다(H5 는 기본값을 바꾸면 재시작 직후 이중 청산 위험이 생겨 옵트인으로).
H4~H6 은 1차 감사 뒤 파일별 심층 리뷰(`docs/code_reviews/`)에서 나온 것을 오케스트레이터가 다시 확인해 올렸다.

## 요약 표

| ID | 등급 | 제목 | 위치 | 기본 출력 변화 | 상태 |
|---|---|---|---|---|---|
| H1 | High | 주문 로그 쓰기 실패가 이미 나간 주문을 예외로 바꾼다(이중 주문 위험) | `execution/oms.py:508-514` | 없음 | **반영** |
| H2 | High | `sync` 가 `ValueError` 만 잡아 장부 I/O 오류 시 남은 체결을 잃는다 | `execution/oms.py:386-392` | 없음 | **반영** |
| H3 | High | `_trailing_adv` 가 호출마다 ≈1.5~2GB 를 일시 복사한다 | `backtest/crosssectional.py:40-45` | 없음(비트 동일) | **반영** |
| H4 | High | `staggered_tranche_backtest` 가 음수 트랜치 시점으로 패널 끝(미래) 신호를 읽는다 | `backtest/crosssectional.py:226, 237-238` | 음수 시점 입력만 | **반영** |
| H5 | High | 공유 계좌에서 다른 데몬의 매도 잔량이 내 장부 포지션 청산을 막는다 | `execution/oms.py:307-313, 437-447` | 옵트인 | **반영(옵트인)** |
| H6 | High | numpy 정수·날짜 config 가 시행 원장 쓰기에서 죽어 `final=True` 의 OOS 가 기록 없이 소진된다 | `stats/trials.py:81`, `runtime/runs.py:128-131` | 지금 실패하는 입력만 | **반영** |
| M1 | Medium | `OrderManager` 에 잠금이 없다 — 타이머 `sync()` 배선에서 내 체결이 foreign 으로 새거나 두 번 반영된다 | `execution/oms.py:263-271, 380-385` | 없음 | `fills_verified=True` 전 필수 |
| M2 | Medium | 손익 NaN 하나가 그날 손실한도·이익반납 킬을 끈다 | `risk/killswitch.py:115-141` | NaN 입력만 | **반영** |
| M3 | Medium | `rank_tilt_backtest` 가 미래 수익 존재 여부로 유니버스를 고른다(생존 편향) | `backtest/crosssectional.py:107-108` | 옵트인 | **반영(옵트인 `delisting_exit`, #58)** |
| M4 | Medium | `staggered_tranche_backtest` 가 신호와 같은 종가에 진입할 수 있다 | `backtest/crosssectional.py:226-238` | 옵트인 | **반영(옵트인 `entry_lag`, #58)** |
| M5 | Medium | `normalize_code("005930_NX")` → `"5930NX"` | `market/codes.py:214-225` | `_` 포함 입력만 | 실서버 확인 후 |
| M6 | Medium | `risk_inputs._load` 가 범주형 code 를 버려 문자열 수백만 개를 정렬한다 | `data/risk_inputs.py:360-362` | 없음(비트 동일) | **반영** |
| M7 | Medium | `_asof_shares`·`_ttm_panel` 이 행마다 남은 꼬리 전체를 다시 쓴다 | `data/risk_inputs.py:153-168, 286-299` | 없음(비트 동일) | **반영** |
| M8 | Medium | `matched_control` 이 거래마다 층 후보 배열 전체를 복사한다 | `stats/matched_null.py:56-64` | 없음(같은 시드 같은 표본) | **반영** |
| M9 | Medium | `_snap_retro` 가 이벤트 없는 행까지 파이썬으로 돈다 | `data/daily.py:397-398` | 없음(비트 동일) | **반영** |
| M10 | Medium | `session="regular"` 가 거래일마다 캐시 없는 분봉 집계를 날린다 | `data/daily.py:563-564` | 옵트인 캐시 | **반영(옵트인)** |
| M11 | Medium | optuna 경로가 CI 에서 한 번도 돌지 않는다 | `.github/workflows/ci.yml:44,55` | 없음 | 제안 |
| M12 | Medium | kiwoom-client 비공개 속성을 읽는데 핀 상한이 없다 | `market/ticks.py:56-58`, `pyproject.toml` | 없음 | 제안 |
| M13 | Medium | `stats.cv.fold_consistency` 가 `status`·`bent`(bool) 판정성 키를 돌려준다 | `stats/cv.py` | 없음(새 함수) | **반영(b)** — #56 |
| L2~L25 | Low | 아래 §1~§4 (L1 은 H6 으로 올림). L2·L6·L7·L9 는 #56 에서 반영 | | | 제안 |
| D1~D17 | Medium | 파일별 심층 리뷰 추가 항목 | §7 | | 제안 |

---

## 1. 치명적 버그·엣지 케이스·동시성

### H2 [High] `OrderManager.sync` 가 `book.apply` 의 `ValueError` 만 잡는다 — 반영

- 위치: `src/krx_quant_core/execution/oms.py:386-392`, `src/krx_quant_core/execution/book.py:76-81`(`apply` → `_write_journal`)
- 문제: `PositionBook.apply` 는 메모리 장부를 먼저 바꾸고 journal 을 `open(..., "a")` + `fsync` 로 쓴다. 디스크 가득·EACCES·
  읽기 전용 재마운트로 `OSError` 가 나면 `for fill in fills` 루프를 빠져나간다. `poll_fills` 커서는 이미 넘어갔으므로
  (`KiwoomBroker._cum_filled`, `PaperBroker._fills_buffer`) 배치의 나머지 체결은 장부·킬 스위치에 **영영** 안 들어간다.
  `sync` docstring(`oms.py:359-360`)이 약속한 "각각 처리"가 깨진다.
- 등급 근거: 감사 패스는 Medium 으로 냈으나, 흔한 인프라 장애 하나로 실계좌 포지션이 킬 스위치 감시 밖으로 빠지므로 High.
- 확신: 확인. 계약 영향: 없음(예외 경로만).
- 패치(반영):

```diff
             except ValueError as e:
                 self.unmatched_fills.append(fill)
                 self._log_row({**self._fill_row(fill), "event": "unmatched_fill", "error": str(e)})
                 continue
+            except Exception as e:  # journal I/O 등 — 남은 fill 을 잃지 않게 각각 처리한다
+                self.unmatched_fills.append(fill)
+                self._log_row(
+                    {
+                        **self._fill_row(fill),
+                        "event": "book_apply_failed",
+                        "error": f"{type(e).__name__}: {e}",
+                    }
+                )
+                continue
```

- 남는 한계: journal 쓰기에서 터진 fill 은 메모리 장부엔 반영됐고 킬 스위치는 그 손익을 모른다. `book_apply_failed`
  로그 행과 `reconcile()` 로 사람이 대사한다. 근본 해결은 `PositionBook.apply` 가 journal 실패를 별도 예외로 알리고
  실현손익을 함께 넘기는 것(후속).
- 회귀 테스트: `tests/execution/test_oms_io_failures.py::test_sync_book_io_error_does_not_drop_rest_of_batch`

### M1 [Medium·개연] `OrderManager` 에 잠금이 없다

- 위치: `execution/oms.py:263-271`(submit → `_finish` 가 `own_orders` 등록, `496-501`), `380-385`(분류); 배선 권고 `execution/engine.py:249-253`
- 문제: `engine.py` 는 `fills_verified=True` 데몬에 "2초마다 `oms.sync()`" 타이머를 권한다. 웹소켓 경로의 `buy()` POST 가 날아가는
  동안 타이머 스레드의 `poll_fills()` 가 그 체결을 받으면, `_finish` 가 `own_orders` 에 넣기 **전**이라 `foreign_fills` 로 분류되고
  커서는 넘어가 다시 나오지 않는다 → 실포지션이 장부·킬 밖으로 빠진다.
- 확신: 개연 — 타이머 스레드 배선 + `fills_verified=True`(현재 미검증이라 꺼져 있음)일 때만. 심층 리뷰(G5)는 같은 경합으로
  두 스레드가 같은 누적 체결을 읽어 **한 체결을 두 번 반영**하는 경로도 찾았다(`EngineCore.feed` 가 이벤트마다 `sync()` 를
  부르고 타이머도 부르는 경우, `kiwoom_broker.py:429, 448`). G5 는 High 로 냈으나 `fills_verified=False` 기본에서는 경로가
  닫혀 있어 Medium 으로 두고, **`fills_verified=True` 를 켜기 전 필수**로 로드맵에 묶었다.
- 패치: 공개 표면 직렬화(제출이 진행 중인 조회 한 번(~100ms)을 기다리는 비용).

```diff
+import functools
+import threading
@@
+def _locked(fn):
+    @functools.wraps(fn)
+    def wrapper(self, *a, **kw):
+        with self._lock:
+            return fn(self, *a, **kw)
+    return wrapper
@@ class OrderManager.__init__
+        self._lock = threading.RLock()
@@
+    @_locked
     def buy(self, code: str, qty: int, price: int, *, ref_price: float | None) -> ManagedResult:
```
(`sell`·`cancel`·`sync`·`reconcile` 에도 `@_locked`.) `fills_verified=True` 를 켜기 전에 넣는다.

### M2 [Medium] 손익 NaN 하나가 그날 킬을 끈다 — 반영

- 반영: #50. 아래 패치에 더해 `realized_krw` 를 직접 놓는 경로(`refresh`)도 NaN·inf 면 `invalid_pnl` 로 킬한다.
  이미 킬이면 처음 사유를 그대로 둔다.

- 위치: `risk/killswitch.py:115-141`, `167-191`
- 문제: `record_trade(float("nan"), on)` → `realized_krw = nan`. 이후 `realized <= -limit + eps`·`realized <= peak*ratio` 가 항상
  `False` 라 일일손실·이익반납 킬이 날짜가 바뀔 때까지 안 걸린다. `OrderManager` 는 유한값만 넘기지만 scalp-it·daytrade-it 은
  `record_trade`/`record_realized` 를 자기 손익으로 직접 부른다. 감사 패스는 Low 였으나 리스크 통제가 조용히 fail-open 되므로 Medium.
- 계약 영향: 유한하지 않은 입력에서만(지금은 "킬 꺼짐") — 새 사유 문자열이 생기므로 소비 레포 사유 필터 확인 필요.
- 패치:

```diff
+import math
@@
 KILL_GIVEBACK = "profit_giveback"
+#: 손익이 NaN/inf — 그대로 더하면 그날 손실한도·이익반납 킬이 영영 안 걸린다(fail-closed).
+KILL_INVALID_PNL = "invalid_pnl"
@@ def record_trade / def record_realized
         self.observe(on)
+        if not math.isfinite(pnl_krw):
+            self._trigger(KILL_INVALID_PNL)
+            return self.kill_reason
         self.realized_krw += pnl_krw
```

### M3 [Medium] `rank_tilt_backtest` 의 미래 정보 유니버스

- 위치: `backtest/crosssectional.py:107-108`(같은 꼴 `rank_ic` 297)
- 문제: 리밸런스일 `t` 의 적격 집합이 `np.isfinite(fwd(t+1, horizon))` — 보유 기간 안에 폐지·청산일 거래정지된 종목을
  `t` 이후 정보로 북·벤치마크에서 뺀다(낙관 편향). `staggered_tranche_backtest` 엔 옵트인 `delisting_exit` 이 있는데 여기엔 없다.
- 계약: swing-it 발표 수치가 걸려 있어 **옵트인**만.

```diff
     age: np.ndarray | None = None,
+    delisting_exit: bool = False,
 ) -> tuple[pd.DataFrame, dict]:
@@
+    C_ff = _ffill_axis1_nb(np.asarray(C, dtype=np.float64)) if delisting_exit else None
     def fwd(t: int, h: int) -> np.ndarray:
-        return C[:, t + h] / C[:, t] - 1.0 if t + h < nD else np.full(C.shape[0], np.nan)
+        if t + h >= nD:
+            return np.full(C.shape[0], np.nan)
+        r = C[:, t + h] / C[:, t] - 1.0
+        if C_ff is not None:
+            gone = np.isfinite(C[:, t]) & ~np.isfinite(C[:, t + h])
+            r[gone] = C_ff[gone, t + h] / C[gone, t] - 1.0
+        return r
```

### M4 [Medium·개연] `staggered_tranche_backtest` 같은 종가 진입

- 위치: `backtest/crosssectional.py:226-238`
- 문제: `k=0` 트랜치가 `sig_m[:, t]` 로 만들어지고 `C[:, t+step]/C[:, t]` 를 번다. 신호 `t` 열이 종가 `t` 를 쓰면(패키지 패널 규약,
  `risk/factor_model.py:13-15`) 같은 종가 look-ahead. `rank_tilt_backtest` 는 `t+1` 진입을 문서화했다(107).
- 확신: 개연 — 소비 레포가 신호를 `t-1` 까지로 만들면 누수 없음. 계약: 옵트인 `entry_lag`.

```diff
     delisting_exit: bool = False,
+    entry_lag: int = 0,  # 1 = rank_tilt_backtest 처럼 t+1 종가 진입. 기본 0 = 기존 수치
@@
-    for t in range(start_index, nD - step - 1, step):
+    for t in range(start_index, nD - step - 1 - entry_lag, step):
@@
-        ret = C[:, t + step] / C[:, t] - 1.0
+        e0 = t + entry_lag
+        ret = C[:, e0 + step] / C[:, e0] - 1.0
```

### M5 [Medium·개연] `normalize_code` 거래소 접미

- 위치: `market/codes.py:214-225`
- 문제: `isalnum` 필터가 `_` 만 지워 `"005930_NX"` → `"005930NX"`(8자) → `text[-6:]` = `"5930NX"`. 6자 검사(`execution/guards.py:107`)를
  통과하지만 아무것과도 안 맞는다. `KiwoomBroker.holdings`(307)·`open_orders`(332)·`_diff_fills`(433)가 이 함수를 쓰므로,
  `ka10075`(`stex_tp="0"`, KRX+NXT 통합)가 `stk_cd="039490_NX"` 를 주면 매도 잔량 예약(`oms.py:437-447`)이 0 이 되어 중복 청산이 허용된다.
  부수: `normalize_code(5930.0)` → `"059300"`(다른 회사).
- 확신: 개연 — 접미 형식은 로컬 테스트·kiwoom-client 어디에도 없다. **실서버 조회 스모크(ka10075/kt00018, `stex_tp="0"`)로
  형식을 확인한 뒤에만** 넣는다(AGENTS.md "브로커 API 가설" 규칙).

```diff
     text = str(code if code is not None else "").strip().upper()
+    text = text.split("_", 1)[0]  # "039490_NX"·"_AL" 거래소 접미(실서버 확인 후)
     text = "".join(ch for ch in text if ch.isalnum())
```

### H4 [High] `staggered_tranche_backtest` 의 음수 트랜치 시점 — 반영

- 위치: `backtest/crosssectional.py:226`(루프), `237-238`(`book(t - k * step)`)
- 문제: `start_index < (n_tranches−1)·step` 이면 `t − k·step` 이 음수가 되고 `sig_m[:, 음수]` 가 numpy 음수 인덱스로 패널
  **끝** 열(미래) 신호를 읽는다. 예: `horizon=60, step=20, start_index=30` → 첫 리밸런스가 `t=−10` 북을 짠다. 예외·경고 없이
  look-ahead 가 수익에 섞인다. 기본값(`start_index=130`)과 swing-it 패리티 호출(`start_index=grid[0]`, 하네스는 `tj < t0` 를 건너뜀)은 안전하다.
- 등급 근거: 조용한 미래 정보 누수는 연구 결론을 뒤집는다 → High(심층 리뷰 G2, 오케스트레이터 재확인).
- 계약: 음수 시점이 생기는 입력에서만 출력이 바뀐다(그 출력은 미래 정보였다). 유효 입력은 그대로.

```diff
     def book(t: int) -> np.ndarray | None:
+        if t < 0:
+            return None
         if t in _book_cache:
```

- 회귀 테스트: `tests/backtest/test_crosssectional_no_future_tranche.py`(마지막 리밸런스일 뒤 신호를 바꿔도 결과 동일).

### H6 [High] 시행 원장 쓰기의 `TypeError` 가 OOS 를 소진한다 — 반영 (구 L1)

- 위치: `stats/trials.py:81`(지문 48 은 `default=str`), 경로 `runtime/runs.py:128`(`oos.check(final=True)` → `FINAL.lock`) → `:131`(`record_trial`)
- 문제: config 에 `np.int64`·`date` 가 있으면 `json.dumps` 가 `TypeError`. `final=True` 실행은 `FINAL.lock` 을 **먼저** 쓰므로
  `RUNS.jsonl` 에 아무 흔적 없이 그 label 의 단 한 번 OOS 가 영구히 소진된다. `run_sweep(grid(x=np.arange(3)))` 도 objective 를
  한 번도 못 돌리고 실패한다. 1차 감사는 Low 로 냈으나 되돌릴 수 없는 OOS 소진 경로라 High(심층 리뷰 G7).
- 계약: 지금 실패하는 입력만 바뀐다. 직렬화되는 행은 바이트 그대로. 값은 지문과 같은 규칙(`default=str`)으로 문자열이 된다.
  순서를 바꾸는(원장 먼저) 수정은 거부된 실행까지 N 에 세게 되어 택하지 않았다.

```diff
-        lines.append(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n")
+        lines.append(json.dumps(row, sort_keys=True, ensure_ascii=False, default=str) + "\n")
```

- 회귀 테스트: `tests/stats/test_trials_nonjson_config.py`.

### H5 [High] 공유 계좌에서 다른 데몬의 매도 잔량이 내 청산을 막는다 — 반영(옵트인)

- 위치: `execution/oms.py:307-313`(`available = held - _pending_sell_qty`), `437-447`(`_pending_sell_qty`)
- 문제: 보유는 **내 장부**(`_held_for_exit` 가 장부 우선)인데, 예약은 **계좌의 모든** 매도 잔량이다. 장부 5주, 같은 계좌 다른
  데몬의 매도 10주가 걸려 있으면 `available = −5` → 내 청산이 "보유 초과"로 막힌다. "청산은 막지 않는다" 원칙이 기본 설정
  (`own_orders_only=True` = 공유 계좌 전제)에서 깨진다.
- 왜 옵트인인가: 기본값을 "내 주문만 예약"으로 바꾸면 `own_orders` 는 메모리에만 있어 **재시작 직후** 이전 세션이 걸어 둔 내
  매도를 예약하지 못한다 → 같은 포지션을 두 번 청산 주문할 수 있다(이 예약이 막으려던 사고). 그래서 새 인자
  `exit_reserve_own_only=False` 를 열고, 켜는 쪽(소비 레포)이 시작 때 이전 주문번호를 `own_orders` 에 되살리게 했다.
  보유를 브로커 잔고로 셀 때(장부에 없음)는 켜도 계좌 전체 예약을 유지한다.

```diff
+        exit_reserve_own_only: bool = False,
@@ def sell
-            available = held - self._pending_sell_qty(code)
+            own_only = self._exit_reserve_own_only and self.book.position(code) is not None
+            available = held - self._pending_sell_qty(code, own_only=own_only)
@@ def _pending_sell_qty
-    def _pending_sell_qty(self, code: str) -> int:
+    def _pending_sell_qty(self, code: str, *, own_only: bool = False) -> int:
@@
-                if o.code == code and o.side == "sell"
+                if o.code == code
+                and o.side == "sell"
+                and (not own_only or normalize_ord_no(o.ord_no) in self.own_orders)
```

- 후속: `own_orders` 영속화(주문 로그에서 복원)를 코어가 제공하면 기본값을 바꿀 수 있다.
  → #53 에서 `OrderManager(state_path=...)` 옵트인 복원을 넣었다(`execution/oms_state.py`). 기본값 전환은 소비 레포
  검증 뒤 따로 정한다.
- 회귀 테스트: `tests/execution/test_oms_exit_reserve.py`(기본 동작 고정, 옵트인, 브로커 보유 경로).

### L2 [Low] `count_trials` 가 JSON 이지만 dict 가 아닌 줄에서 `TypeError`

- 위치: `stats/trials.py`(`count_trials` 가 `KeyError` 만 잡는다) — 테스트 패스가 찾음
- 패치: 줄 파싱 뒤 `if not isinstance(row, dict): continue`.

### L3 [Low] `KiwoomBroker._diff_fills` 가 판별 못 한 체결을 경고 없이 버린다

- 위치: `execution/kiwoom_broker.py:431-448` — `skipped_rows += 1` 뿐이고 `_cum_filled` 는 전진(448). `fills_verified=True` 를 켜면 살아난다.

```diff
                 if not code or side is None:
                     self.skipped_rows += 1
+                    _log.warning(
+                        "poll_fills: 체결 %s %d주 판별 실패(code=%r side=%r) — 장부·킬 미반영",
+                        raw_ord_no, delta, code, side,
+                    )
```

### L4 [Low] `DartDisclosureDB.hard_disclosure` 가 naive 시계에서 `TypeError`

- 위치: `risk/dart_db.py:62-73` — naive `now` − aware `refreshed`. "fail-closed via `DisclosureDataUnavailable`" 계약(11-14)이 깨진다.
  부수: lookback 이 문서(오늘 포함 7일)보다 하루 넓다(8일, 보수 방향 — 문서만 고친다).

```diff
         now = self._clock()
+        if now.tzinfo is None:  # naive 시계는 KST 벽시계로 본다
+            now = now.replace(tzinfo=KST)
```

### L5 [Low] POST 전에 막힌 `InvalidOrderBody` 가 UNKNOWN 으로 기록되고 일일 횟수를 쓴다

- 위치: `execution/oms.py:263-268`, 발생 `kiwoom_broker.py:191-192, 208`
- 문제: 확실히 안 나간 주문이 "나갔는지 모름"으로 남는다. 보수 방향이라 의도일 수 있다 — 리뷰 결정 사항.

```diff
         try:
             result = self.broker.submit(intent)
+        except InvalidOrderBody as e:  # POST 전에 막혔다 — 확실히 안 나갔다
+            return self._finish(self._blocked(intent, f"invalid_body: {e}"))
         except Exception as e:
```

### L6 [Low] OOS `FINAL.lock` 생성이 check-then-write

- 위치: `runtime/oos.py:38-45`(사용 129-133) — 동시 `final=True` 두 개가 둘 다 통과할 수 있다(`OOS.json`·`PREREG.lock` 도 같은 꼴).

```diff
-    if path.exists():
-        raise RunRefused(f"{what} already exists: {path} — it cannot be redefined")
     path.parent.mkdir(parents=True, exist_ok=True)
-    path.write_text(json.dumps(payload, ...) + "\n", encoding="utf-8")
+    try:
+        with path.open("x", encoding="utf-8") as fh:  # O_EXCL — 하나만 이긴다
+            fh.write(json.dumps(payload, sort_keys=True, ensure_ascii=False, indent=2) + "\n")
+    except FileExistsError:
+        raise RunRefused(f"{what} already exists: {path} — it cannot be redefined") from None
```

### L7 [Low] `kqc nightly --only X` 가 그날 요약을 부분 결과로 덮고, 쓰기가 원자적이지 않다

- 위치: `runtime/nightly.py:186, 213-217` — 패치: `--only` 일 때 기존 행과 병합, 임시파일 → `os.replace`.

### L8 [Low·개연] `run_sweep` 이 `fork` 로 워커를 띄운다(`EvoPool` 은 `spawn`) — 반영(옵트인 `mp_context`, 기본 그대로)

- 위치: `research/sweep.py:254` vs `research/evolve/pool.py:68` — 부모가 numba 스레드·BLAS·psycopg 연결을 쥔 뒤면 교착 위험.
  3.12+ 는 이 경우 `DeprecationWarning`.

```diff
-            with ProcessPoolExecutor(max_workers=n_jobs) as pool:
+            ctx = multiprocessing.get_context("spawn")
+            with ProcessPoolExecutor(max_workers=n_jobs, mp_context=ctx) as pool:
```

### L9 [Low] `runtime/pins.py` 정규식이 다른 패키지 이름까지 잡는다

- 위치: `runtime/pins.py`(핀 정규식) — `krx-quant-core-tools==1.0` 도 이 패키지로 읽는다. 패치: 이름 뒤에 `(?![\w-])` 경계.

### M13 [Medium·결정 필요] `fold_consistency` 의 판정성 키

- 위치: `stats/cv.py`(`fold_consistency` 반환 dict 의 `"status": "ok"`, `"bent": bool`)
- 문제: "통계 함수는 숫자만" 계약과 긴장한다. 가드 테스트(`tests/stats/test_stats_sharpe.py`)는 `deflated_sharpe_from_sample`·`stats.ic`
  만 본다. 키 제거는 소비 레포 출력이 바뀌므로, (a) 계약 예외로 문서화하거나 (b) 새 함수로 숫자만 내고 기존은 유지 — 메인테이너 결정.
- **결정(#56): (b).** swing-it `research/experiments/contrarian_selective.py` 가 폴드 행의 `status`·`bent` 를 읽으므로 기존 출력은
  바이트 그대로 두고 docstring 에 폐기 예정으로 적었다. 같은 계산을 숫자로만 내는 `stats.fold_selection_deltas` 를 추가했다
  (폴드 행: `theta`·`n_base`·`n_sel`·`base`·`sel`·`delta_expR`, 상위 `valid`·`bent` 는 기존과 같은 정수). 가드는
  `tests/stats/test_stats_numbers_only.py` 로 넓혀 `stats.__all__` 공개 함수 전부를 본다. 허용 목록: `fold_consistency`
  (`status`·`bent`), `regime_buckets`(`positive` — 평균의 부호), `selection_bias_report`(`same_selection` — 동일성 사실),
  `entry_mask`·`purge_embargo`(bool 마스크).

---

## 2. 성능·리소스 병목

모든 제안은 합산 순서를 바꾸지 않는다(비트 동일). 각 패치에 기존 경로와 `np.array_equal` 대조 테스트를 같이 넣는다.

### H3 [High] `_trailing_adv` 의 N×D×w 일시 복사 — 반영

- 위치: `backtest/crosssectional.py:40-45`(호출 94·186·285: `rank_tilt_backtest`·`staggered_tranche_backtest`·`rank_ic`)
- 근거: `sliding_window_view` 는 복사가 없지만 `np.nanmean` 이 `_replace_nan` 에서 창 뷰 전체를 복사하고 같은 모양 bool 마스크를 만든다.
  전 종목(2,600 × 3,700일 × w=20)이면 float 1.54GB + 마스크 0.19GB 가 호출마다 잡힌다. 이 호스트는 라이브 데몬과 공용이다.
- 비트 동일: 각 출력 원소는 같은 w 개 연속값의 독립 축소라 행을 나눠도 합산 순서가 같다.
- 패치(반영):

```diff
+_ADV_ROW_CHUNK = 128
+
 def _trailing_adv(V: np.ndarray, nD: int, adv_window: int, like: np.ndarray) -> np.ndarray:
     adv = np.full_like(like, np.nan)
     if adv_window > 0 and nD > adv_window:
-        w = sliding_window_view(V[:, : nD - 1], adv_window, axis=1)
-        adv[:, adv_window:nD] = np.nanmean(w, axis=2)
+        src = V[:, : nD - 1]
+        for r0 in range(0, src.shape[0], _ADV_ROW_CHUNK):
+            r1 = r0 + _ADV_ROW_CHUNK
+            w = sliding_window_view(src[r0:r1], adv_window, axis=1)
+            adv[r0:r1, adv_window:nD] = np.nanmean(w, axis=2)
     return adv
```

- 회귀 테스트: `tests/backtest/test_crosssectional_adv_chunk.py`(조각 경계·덜 찬 마지막 조각·퇴화 입력에서 통째 구현과 `array_equal`).
- 주의: swing-it `book/parity.py:10` 이 비공개 `_trailing_adv` 를 직접 import 한다 — 시그니처·출력은 그대로 두었다.
  공개 API 로 올리거나 소비 레포가 공개 경로를 쓰게 하는 것은 후속.

### M6 [Medium] `risk_inputs._load` 가 범주형 `code` 를 문자열로 푼다 — 반영

- 위치: `data/risk_inputs.py:360-362` — `load_daily_bars` 는 정렬된 `pd.Categorical` 을 주는데(`daily.py:274-276`) `.astype(str)` 로 풀어
  `daily_panel` 이 빠른 길(`daily.py:906-910`) 대신 `np.unique(object)`(914)로 600만~900만 행 문자열 정렬을 한다.

```diff
-    bars = bars[bars["code"].astype(str).isin(equities)]
-    bars = bars.assign(code=bars["code"].astype(str))
+    bars = bars[bars["code"].isin(equities)]  # categorical 유지 → daily_panel 빠른 길
     panel = daily_panel(bars, ("close", "trade_value"))
```

### M7 [Medium] `_asof_shares`·`_ttm_panel` 의 O(행 × T) 꼬리 쓰기 — 반영

- 위치: `data/risk_inputs.py:153-168`(`out[i, a:] = v`), `286-299`(`out[i, a:] = _ttm(state)`) — 종목당 50~100 버전 × T≈4,000 × N≈4,000 ≈ 10⁹ 쓰기.
- 패치: 받아들인 행을 `(a, v)` 구간 목록으로 모아 `out[i, a0:a1] = v` 로 한 번씩 쓴다(같은 `a` 는 마지막 값으로 덮기 — 안정 정렬 유지).

```diff
+        seg_a: list[int] = []; seg_v: list[float] = []; seg_r: list[int] = []
         for a, d, v in zip(...):
             if best_d is None or d >= best_d:
                 best_d = d
-                out[i, a:] = v
-                ref[i, a:] = _days(d)
+                if seg_a and seg_a[-1] == a:
+                    seg_v[-1], seg_r[-1] = v, _days(d)
+                else:
+                    seg_a.append(int(a)); seg_v.append(v); seg_r.append(_days(d))
+        for a0, a1, v, r in zip(seg_a, [*seg_a[1:], len(dates)], seg_v, seg_r, strict=True):
+            out[i, a0:a1] = v
+            ref[i, a0:a1] = r
```

### M8 [Medium] `matched_control` 의 거래당 O(pool) 복사 — 반영

- 위치: `stats/matched_null.py:56-64` — `cand = cand[cand != tidx]` 가 거래마다 층 전체를 복사(1만 거래 × 100만 행 층 = 10¹⁰ 비교).
- 비트 동일: `rng.choice` 가 같은 배열을 받으므로 난수열·표본이 같다. `tidx` 가 층에 없을 때만 필터를 건너뛴다.

```diff
     groups = {k: g.index.to_numpy() for k, g in pool.groupby(strata, sort=False, dropna=True)}
+    members = {k: set(v.tolist()) for k, v in groups.items()} if exclude_self else {}
@@
-            if cand is not None and exclude_self:
+            if cand is not None and exclude_self and tidx in members[key]:
                 cand = cand[cand != tidx]
```

- 반영(#59): 위 초안은 자기 자신이 층에 **있을 때** 여전히 층을 복사하고(신호 거래가 풀의 부분집합인 흔한 경우),
  `set(tolist())` 는 datetime64 색인에서 `Timestamp` 와 맞지 않는다. 그래서 층을 한 번 정렬해 자기 위치만 이분 탐색으로
  찾고, `rng.choice(m)`(문서상 `choice(np.arange(m))` 과 같은 난수열)으로 뽑은 위치를 그 위치를 건너뛰게 옮긴다.
  같은 자료형의 불·정수·부동소수·naive datetime64, 문자열뿐인 object 색인에서만 이 길로 가고 나머지는 옛 필터.
  대조: `tests/stats/test_matched_null_perf.py`(중복 라벨·NaN·NaT·빈 입력·섞인 색인). M6·M7 대조:
  `tests/data/test_risk_inputs_perf.py`.

### M9 [Medium] `_snap_retro` 전 행 파이썬 루프 — 반영

- 위치: `data/daily.py:397-398` — 이벤트 있는 수십 종목만 일하는데 정규장 이후 전 행(지금 15만, 연 60만씩 증가)을 돈다. 형제 루프(698·781)는 이미 `np.isin` 으로 거른다.

```diff
-    for i in np.flatnonzero(ok):
-        ev = events.get(str(codes[i]))
-        if ev is None:
-            continue
-        ed, ef = ev
+    cs = np.asarray(codes).astype(str)
+    for i in np.flatnonzero(ok & np.isin(cs, list(events))):
+        ed, ef = events[cs[i]]
```

### M10 [Medium] 정규장 일봉 복원이 거래일마다 캐시 없는 집계 쿼리를 낸다 — 반영(옵트인)

- 위치: `data/daily.py:563-564`(`_to_regular` 808 에서) — 하루 ≈0.3s(주석 502-503), 지금 ≈60쿼리(≈18s), 연 ≈75s 증가.
- 패치(설계, 옵트인): 닫힌 날을 `ColumnStore("regular_session", version=_VERSION)` 에 `day.isoformat()` 키로 캐시, 날짜별 지문
  (`count(*)`, `sum(volume)`)으로 무효화(재수집이 있으므로 지문 없는 캐시는 낡은 값을 굳힌다). 소비 레포 재대조 전까지 기본 끔.
- 반영(#59): `regular_session_bars(store=)`·`load_daily_bars(session_store=)`, 기본 `False`. 캐시는 그날 전 종목 집계의 COPY CSV
  바이트(같은 바이트를 같은 파서에 넣어 결과가 같다 — 종목을 고르면 줄을 골라낸다). 지문은 범위 전체에 grouped 쿼리 한 번이고,
  행 수·거래량에 거래대금·OHLC 정수 합을 더했다(가격만 고친 재수집도 보이게). Postgres 연결에서만 쓴다.

### L10 [Low] `fetch_frame` 이 COPY 스트림 전체를 `BytesIO` 에 담은 뒤 파싱(최대 2배 메모리) — `data/db.py:129-140, 159-166` — 반영(psycopg3 는 COPY 청크를 파서에 바로 흘린다. psycopg2 는 `copy_expert` 가 밀어 넣는 방식이라 그대로)
### L11 [Low] `intraday._from_db` 가 행마다 `<U6` 코드 배열을 만든다(190만 틱 → 45MB) — `data/intraday.py:278-292`, `cat.codes` 정수로 비교 — 반영(`<U6` 로 자른 범주의 정렬 순위)
### L12 [Low] `load_daily_bars` 가 캐시 적중에도 연도마다 지문 집계 쿼리 — `data/daily.py:130-143, 240`(의도, 옵트인 `fingerprint_closed_years`) — 반영(옵트인, 기본 `True` 그대로)
### L13 [Low] `runindex._write` 가 행마다 왕복하고 upsert 마다 DDL — `runtime/runindex.py:72-91`, `executemany` + 프로세스당 DDL 한 번 — 반영(DSN 별 한 번, 실패하면 다음에 다시)
### L14 [Low] 거래일 달력 메모·디스크 캐시가 하루 한 항목씩 무한히 는다 — `data/daily.py:938`(`_CAL_MEMO`), `972` — 반영(같은 start 의 "오늘"이 7일 넘게 지난 메모·디스크 키를 지운다)

확인했고 문제없음: OMS `foreign_fills`/`unmatched_fills`(일일 재시작으로 유한), `_fast_stats` 메모(4096 상한), `paired_bootstrap`(32MB 조각),
`bias_statistic` 벡터화(std 축소 순서가 바뀌어 비트 동일 깨짐 — 두지 않는다), `Space.decode` 의 파이썬 `round`(`np.round` 와 비트 다름 — 그대로).

---

## 3. 운영 안정성·보안

### H1 [High] 주문 로그 쓰기 실패가 이미 나간 주문을 예외로 바꾼다 — 반영

- 위치: `execution/oms.py:508-514`(`_log_row`), 호출: `_finish` 491-506(`broker.submit` 264/319 **뒤**), `sync` 371-391
- 문제: `_log_row` 는 `mkdir` + `open("a")` + `write` 를 예외 처리 없이 한다. 디스크 가득·EACCES·로그 디렉토리 언마운트면 `buy()`/`sell()` 이
  실주문 POST **뒤에** `OSError` 를 던진다. `own_orders`·`record_order` 는 이미 돌았지만 호출부는 `ManagedResult` 를 못 받는다. 예외를
  "주문 실패, 다시"로 다루는 데몬 루프는 **두 번째 주문**을 낸다 — 무재시도 원칙이 막으려는 바로 그 사고. `sync` 안에서는
  foreign/unmatched 행 로그 실패가 루프를 끊어 H2 와 같은 체결 유실이 난다.
- 등급 근거: 실주문 경로의 이중 주문, 트리거는 흔한 인프라 장애 하나 → High.
- 계약: 없음. 기록되는 행은 바이트 동일(`default=str` 은 지금 실패하는 값에만 쓰인다).
- 패치(반영):

```diff
+import logging
@@
+_log = logging.getLogger(__name__)
@@
     def _log_row(self, row: dict[str, object]) -> None:
         if self._order_log is None:
             return
-        self._order_log.parent.mkdir(parents=True, exist_ok=True)
-        with open(self._order_log, "a", encoding="utf-8") as f:
-            f.write(json.dumps(row, ensure_ascii=False) + "\n")
-            f.flush()
+        try:
+            line = json.dumps(row, ensure_ascii=False, default=str) + "\n"
+            self._order_log.parent.mkdir(parents=True, exist_ok=True)
+            with open(self._order_log, "a", encoding="utf-8") as f:
+                f.write(line)
+                f.flush()
+        except Exception:
+            _log.error("order_log write failed (%s): %r", self._order_log, row, exc_info=True)
```

- 회귀 테스트: `tests/execution/test_oms_io_failures.py`(제출 뒤 로그 실패, 차단 경로 로그 실패, sync 중 foreign 행 로그 실패).

### L15 [Low] `data.db.connect()` 에 접속 타임아웃이 없다

- 위치: `data/db.py:78-93`(비교: `runtime/runindex.py:70` 은 3초) — libpq 기본은 무제한. 방화벽이 조용히 버리면(2026-11-09 DB 장애 유형)
  `load_daily_bars`·`base_price`·`load_risk_inputs` 가 OS TCP 재시도가 끝날 때까지(2분+) 매달린다.

```diff
     target = resolve_dsn(dsn)
+    kwargs.setdefault("connect_timeout", 10)  # libpq 기본은 무제한
```

### L16 [Low] CI 토큰 권한·액션 고정·잠금 파일 밖 설치

- 위치: `.github/workflows/ci.yml:1-9`(`permissions:` 없음), `ci.yml:13-14,24-25,38-39,51-52`(`@v4`/`@v5` 태그),
  `publish.yml:127`(`pypa/gh-action-pypi-publish@release/v1` — `id-token: write` 잡의 **브랜치** 참조), `ci.yml:44,55`·`publish.yml:96`(`pip install -e`)
- 문제: 움직인 태그·브랜치가 OIDC 배포 권한으로 공격자 코드를 돌릴 수 있다(PyPI 배포는 되돌릴 수 없다). CI 가 `uv.lock` 과 다른 의존성으로 돈다.
  `pull_request_target`·스크립트 주입 경로는 없다.

```diff
+permissions:
+  contents: read
+
 jobs:
@@ publish.yml
-        uses: pypa/gh-action-pypi-publish@release/v1
+        uses: pypa/gh-action-pypi-publish@<40자 SHA>  # release/v1
```

### L17 [Low] `.gitignore` 에 `.env` 가 없다

- 위치: `.gitignore:1-6`, `data/db.py:63-66`(`resolve_dsn` 이 cwd 위로 `.env` 를 찾는다 → 레포 루트에 `.env` 를 두게 유도). `git check-ignore` 로 미적용 확인.

```diff
 .ruff_cache/
+# DB DSN·API 키 — data.db.resolve_dsn 이 cwd 위로 .env 를 찾는다
+.env
+.env.*
```

### L18 [Low] `kqc run` 원격 스크립트가 `.env` 줄을 `eval` 한다

- 위치: `runtime/cli.py:103-106` — `KR_QUANT_DB=`/`DART_API_KEY=` 뒤 값의 `$(...)`·백틱·`;` 가 simnode 에서 실행된다. 출처가 사용자 자신의
  파일이라 취약점보다 견고성 문제. 패치: `while IFS='=' read -r k v; do ... export "$k=$v"; done` 로 값을 셸 평가 없이 읽는다.

### L19 [Low] 결정된 호스트가 docstring 에 남아 있다

- 위치: `runtime/cli.py`("trader 에서", "trader → simnode"), `runtime/host.py` — trader 는 2026-10 초 처분. 문서만.

### `print` 와 표준 로거

라이브러리 코드에는 `print` 가 없다. 전부 CLI 출력이다 — `runtime/cli.py:141,149,154,159,175,181,186,188,193,201,209,277`(`kqc` 결과는 stdout,
오류는 stderr), `scripts/check_release.py:83,85`. CLI 출력은 사용자 인터페이스이고 `kqc nightly` 출력 줄 형식은 테스트가 고정하므로
로거로 바꾸지 않는다. 라이브러리 진단은 이미 `logging`(`kiwoom_broker.py:101`, `runindex.py:18`)·`warnings.warn`(`daily.py:474`, `optim.py`)을 쓴다.

확인했고 문제없음: SQL 조립(모듈 상수 + `sql_literal`/`code_list` 검증, sqlite `?` 바인딩, psycopg `%(x)s`), `np.load(allow_pickle=False)`,
`eval`/`exec`/`shell=True` 없음(위 L18 의 셸 스크립트 문자열 제외), 하드코딩된 시크릿 없음, DSN 로그 없음, kiwoom-client 전송 `timeout=30`.

---

## 4. 데드 코드·의존성

- **비공개 데드 코드 없음.** 최상위 이름 692개·메서드 197개 전부 src·tests·scripts 에 쓰임이 있다. 미사용 import·변수 없음(CI ruff `F` 가 강제).
- **호출부 없는 공개 API(유지)**: `market/session.py:32` `PRE_OPEN_AUCTION_START`, `:36` `CLOSING_AUCTION_START`, `:46` `parse_hhmm`,
  `:79` `in_regular_session`, `market/codes.py:71` `is_valid_code`, `research/evolve/optim.py:386` `BipopResult.best_value`,
  `data/risk_inputs.py:102` `RiskInputs.sector_at`. 소비 레포가 쓸 수 있는 공개 API 라 지우면 깨는 변경이다 — 테스트만 보탠다(L20).

### L20 [Low] 위 공개 이름에 테스트가 없다 — 정적 테스트 PR(`test/add-static-unit-suite`)이 `session`·`codes` 를 덮는다.
### L21 [Low] 켜지지 않은 규칙의 `# noqa`(BLE001·PLC0415·N802·DTZ005·PLR0124) — `research/sweep.py:143`, `execution/kiwoom_broker.py:198,213,294` 등. 근거 주석이라 두거나 `select` 에 `BLE`·`DTZ` 추가.

### M11 [Medium] optuna 경로가 CI 에서 돌지 않는다

- 위치: `.github/workflows/ci.yml:44,55`, `tests/research/test_sweep.py:137,163,309,327`(`importorskip("optuna")`) — 4개 테스트가 늘 skip.

```diff
-      - run: pip install -e ".[dev,fast,portfolio]"
+      - run: pip install -e ".[dev,fast,portfolio,opt]"
```

### M12 [Medium] kiwoom-client 비공개 속성 + 상한 없는 핀

- 위치: `market/ticks.py:56-58`, `backtest/lob/ticks.py:60-65`(`mod._TICK_BANDS`, `mod._TOP_TICK`), `pyproject.toml` `"kiwoom-client>=0.4.0"`
- 문제: 상류가 비공개 이름을 바꾸면 모든 소비자에서 `import krx_quant_core.market` 이 실패한다.

```diff
-    "kiwoom-client>=0.4.0",
+    "kiwoom-client>=0.4.0,<0.5",  # market/ticks·lob/ticks 가 _TICK_BANDS·_TOP_TICK(비공개)을 읽는다
```
근본 해결은 kiwoom-client 에 공개 `TICK_BANDS` 를 내고 여기서 비공개 접근을 지우는 것.

### L22 [Low] `scipy` 를 선언 없이 쓴다 — `portfolio/optimize.py:304`(cvxpy 의존으로 우연히 설치). `portfolio = ["cvxpy>=1.5", "scipy"]`.
### L23 [Low] `psycopg2` 폴백이 어느 extra 에도 없고 CI 도 안 돈다 — `data/db.py:88, 131-133`. "best-effort, 미검증"으로 문서화.
### L24 [Low] POSIX 전용 `fcntl` 을 모듈 최상위에서 import 하는데 분류자는 "OS Independent" — `data/store.py:18`, `execution/oms.py:35`, `pyproject.toml:21`. `Operating System :: POSIX` 로.
### L25 [Low] `cmaes==0.13.1` 이 `dev`·`evo` 두 곳(+ `optim.py:39` `_FAST_VERSIONS`)에 중복 — `dev` 에서 `krx-quant-core[evo]` 자기 참조.

---

## 5. 문서·코드 불일치 (구조 패스)

| 항목 | 내용 | 조치 |
|---|---|---|
| extras 목록 | README·llms.txt·CLAUDE.md·가이드 개발 절이 `[portfolio]`(cvxpy)를 빠뜨림, CI 를 `[dev,fast]` 로 적음(실제 `[dev,fast,portfolio]`) | README·AGENTS.md 는 이 PR 에서 고침. llms.txt·guide 남음 |
| 가이드 "KRX 데이터 함정 (main, 미릴리스…)" | `base_price`·`session="regular"` 는 v0.9.0 에 이미 나감 | guide 제목 갱신 |
| `kiwoom_spec` kt10003 "실주문 미확인" | 취소 필드명은 a8d6ffb(#24)로 v0.9.0 에 포함, 2026-11-16 실주문 취소 스모크 rc=0·미체결 0건 | 주석 갱신(kt10002 정정은 미확인 유지) |
| 판정 키 가드 범위 | 가드 테스트가 `deflated_sharpe_from_sample`·`stats.ic` 만 본다 | M13 과 함께 결정 |
| README 모듈 표 | `risk_inputs.load_risk_inputs`·`attribution` 은 패키지 `__init__` 에서 재수출되지 않는다(하위 모듈 import 필요) | README 표기 보강 |

---

## 6. 패치 로드맵

| 순서 | 묶음 | 항목 | 조건 |
|---|---|---|---|
| 1 | **지금(PR `fix/audit-critical-high`)** | H1~H6 + 회귀 테스트 | 기본 출력 불변(H4·H6 은 틀린/실패하던 입력만). CI(numba/폴백) 통과 후 머지 |
| 2 | 실매매 견고성 | M2, L3, L4, L5(결정), L15 | M2 는 소비 레포 킬 사유 필터 확인 |
| 3 | `fills_verified=True` 켜기 전 필수 | M1(OMS 잠금), L3 | ka10076 실서버 검증과 같은 묶음 |
| 4 | 실서버 조회 스모크 후 | M5(`normalize_code` 접미) | `stex_tp="0"` 응답 형식 확인 |
| 5 | 연구 수치(옵트인) | M3, M4 | 기본값 그대로, swing-it 대조 |
| 6 | 데이터 층 성능 | M6, M7, M9, M8, M10(옵트인 캐시), L10~L14 | 각 패치에 기존 경로 `array_equal` 테스트 |
| 7 | CI·의존성 위생 | M11, M12, L16, L17, L22~L25 | 릴리스 전 |
| 8 | 견고성·문서 | L2, L6~L9, L18, L19, L21, M13, §5 | — |
| 9 | 심층 리뷰 추가분 | §7 D1~D17 — 실매매(D5·D6·D16) → 데이터(D9~D11) → 연구 수치(나머지, 옵트인) 순 | 각 문서 §7 의 패치 |

---

## 7. 파일별 심층 리뷰 추가 항목 (Medium)

1차 감사 뒤 소스 파일마다 1:1 리뷰 문서를 썼다(`docs/code_reviews/src/krx_quant_core/<경로>.md`, PR `docs/deep-file-reviews`).
거기서 나온 Medium 중 위 표에 없는 것만 모은다. 근거·재현 입력·패치는 각 문서 §7 에 있다(코드에는 반영 안 함).

| ID | 위치 | 내용 |
|---|---|---|
| D1 | `backtest/lob/features_v2.py:614, 618` | `cross_section_ranks_v2` 가 안정 정렬이 아닌 `argsort` — 동점이 흔한 장 초반에 컴퓨터·numpy 버전마다 순위가 다를 수 있다 — **반영**(옵트인 `stable=True`, #58) |
| D2 | `backtest/lob/queue.py:158-167, 196-210` | 공격적 매수가 같은 매도 잔량을 두 초에 걸쳐 두 번 소비한다(테스트가 이 동작을 고정) — **반영**(옵트인 `sweep_consumes=True`, #58) |
| D3 | `backtest/lob/features.py:280-291` | v1 `SecondFeatureStream.update_array` 가 입력 길이를 검사하지 않아 numba 경로에서 배열 밖을 읽는다 — **반영**(길이가 틀리면 `ValueError`, #58) |
| D4 | `backtest/lob/ceiling.py:194, 209-210` | `maker_pessimistic.fill_rate` 가 장 마감까지 H 초가 안 남은 체결을 미체결로 센다(H=7200 이면 ≈30%) — **반영**(옵트인 `ceiling_table(fill_detail=True)`, #58) |
| D5 | `portfolio/optimize.py:368, 390-395` | 거래정지 종목 하나가 종목 상한을 넘겨 들고 있으면 전체 문제가 infeasible — 아무것도 리밸런스하지 않는다 |
| D6 | `risk/disclosure.py:160-174, 341-348` | 부분문자열 매칭이 "…지정해제"를 HARD 로 분류해 보유 중 강제 청산 신호를 낼 수 있다(dart.db 제목 전수 대조 필요) |
| D7 | `risk/factor_model.py:363-366, 687` | 쌍별 결측 공분산 F 가 반정부호를 보장하지 않는데 `optimize._factor_root` 는 1e-10 으로 거부한다 |
| D8 | `backtest/drift.py:47-54` | `intraday_overnight` 가 종가 > 0·부호 붙은 키움 가격을 거르지 않는다 — **반영**(옵트인 `abs_prices`·`mask_close`, #58) |
| D9 | `data/daily.py:255-256`, `data/intraday.py:397-400`, `data/store.py:82-89` | `code_idx`·`codes` 를 두 번 따로 읽어 동시 캐시 교체 때 세대가 섞이면 종목 라벨이 틀린다 |
| D10 | `data/daily.py:130-144` | 일봉 캐시 지문이 count·max(date)·close·volume 만 본다 — open/high/low/trade_value 정정은 영영 안 잡힌다 |
| D11 | `data/intraday.py:123-125, 367-375` | 지난 날은 행이 하나라도 있으면 완결로 보고 캐시 — 부분 수집일이 굳는다 |
| D12 | `stats/matched_null.py:103, 113, 148-160` | 값에 NaN 이 있으면 그 클러스터를 뽑은 부트스트랩 회차가 통째로 버려져 CI 표본이 조용히 바뀐다 — **반영**(옵트인 `nan_policy="omit"`, `MatchedAlpha.n_boot_dropped`, #58) |
| D13 | `costs/model.py:156, 171` | `side` 를 검증하지 않아 `"SELL"` 이 아닌 값(`"S"`, `"SELL "`)이 전부 매수 — 세금 0 으로 낙관 — **반영**(BUY/SELL 밖은 `ValueError`, #58) |
| D14 | `runtime/gitstate.py:80-83` | 상대경로 `trials_dir` 가 `KQC_RUNS_ROOT` 를 무시 — `kqc run` 일회용 worktree 에 원장이 쌓여 DSR 의 N 이 준다 — **반영(#56)** |
| D15 | `runtime/oos.py:106-108` | OOS 정의가 없는 label(오타)이면 `final=True` 가 사전등록 확인 없이 몇 번이든 통과한다 — **#56 에서 경고(`OOSUndefinedWarning`), v0.11.0 에서 거부** |
| D16 | `risk/killswitch.py:103` | 과거 날짜 입력에도 일일 상태를 리셋해 같은 날의 킬이 풀릴 수 있다 — **반영**(#50, 기본 동작으로 과거 날짜 무시) |
| D17 | `market/codes.py:57-68` | float 입력 `5930.0` → `"059300"`(M5 부수 항목과 같은 뿌리) — 보유종목 차단에서 원래 종목이 빠진다. **반영**: 정수값 float·`"5930.0"` 은 소수부를 떼고 정규화 |
