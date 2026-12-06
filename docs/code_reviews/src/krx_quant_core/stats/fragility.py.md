# `src/krx_quant_core/stats/fragility.py` — 심층 리뷰

> 기준 커밋 c25c58d · 121줄 · 트레이드 R-멀티플(또는 건당 수익) 분포의 취약성 진단: 괴물 의존도, 최장 연패, 꼬리 제거 민감도, 중앙값 트레이드, 승리조건부 분포.

## 1. 역할과 위치

- 검증 통계층. swing-it `diagnostics/fragility.py` 를 그대로 옮겼다(수치 동일, `fragility.py:3`). 양의 기대값이 소수 꼬리 사건에 얹혀 있으면 통계적 확신이 낮다는 관점(`:5-7`). 포트폴리오 프레이밍(슬롯·연환산·회전율)은 없다 — 오직 표본 분포(`:8`).
- 모든 함수가 순수 배열만 받는다 — 스캘핑 건당 수익률에도 그대로 쓴다(`:10`).
- 의존: numpy.
- 사용처: `stats/__init__.py:21-28`. src 의 다른 모듈은 쓰지 않는다(소비 레포 게이트 리포트용).

## 2. 공개 API 표

`__all__` (`:17-24`) 6개.

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `monster_share` | `(R, *, k=5) -> float` (`:29`) | 상위 k 합 / 총합 | | 총합 0 → NaN |
| `max_loss_streak` | `(R, *, entry=None, loss_thr=0.0) -> int` (`:44`) | 최장 연패 | 길이 불일치 시 `IndexError` | `R ≤ loss_thr` 를 손실로 |
| `tail_removal` | `(R, *, k=5) -> dict` (`:63`) | 6키 | | |
| `median_trade` | `(R) -> float` (`:84`) | 중앙값 | | |
| `win_conditional` | `(R) -> dict` (`:91`) | 5키 | | 손실 = `R ≤ 0` |
| `fragility_report` | `(R, *, entry=None, monster_k=5, tail_k=5) -> dict` (`:109`) | 6키 묶음 | | |
| `NAN` | `float("nan")` (`:26`) | | | |

## 3. 함수·클래스별 상세

### 3.1 `monster_share(R, *, k=5)` (`:29-41`)
- 단계: 유한값(`:35-36`); `total = sum` (`:37`); 빈 배열 또는 `total == 0` → NaN (`:38-39`); 내림차순 상위 k 합 / 총합(`:40-41`).
- 엣지: `total < 0`(손실 전략)이면 비율 부호가 뒤집혀 해석이 어렵다(예 상위 5 합 +2, 총합 −1 → −2). `total` 이 0 에 아주 가까우면 비율이 폭주(정확 비교 `== 0` 만 막는다). `k ≥ n` 이면 1.0(총합 양수일 때). `k ≤ 0` → `[:0]` 합 0 → 0.0(음수 k 는 `[:k]` 가 뒤에서 자르는 슬라이스가 되어 의미 없는 값).
- 복잡도 O(n log n).

### 3.2 `max_loss_streak(R, *, entry=None, loss_thr=0.0)` (`:44-60`)
- 목적: 트레이더가 견뎌야 하는 최악의 연패(시간순).
- 단계:
  1. `entry` 가 있으면 `R = R[argsort(entry)]` (`:52-53`) — **기본 `kind`(quicksort, 비안정)**.
  2. 그 **다음에** 유한값만(`:54`) — 정렬 후 필터라 NaN 위치가 시간 순서를 흐트러뜨리지 않는다.
  3. `loss = R <= loss_thr` (`:55`); 손실이 없으면 0 (`:56-57`).
  4. 런 길이 = 손실 누적수 − 직전 승리 시점의 누적수: `csum − maximum.accumulate(where(loss, 0, csum))` 의 손실 위치 최댓값(`:59-60`). 승리 위치에서 `csum` 값(그때까지 손실 수)을 오프셋으로 기록하고 누적 최대로 전파한다.
- 엣지: 무승부(`R == 0`)는 기본 `loss_thr=0` 에서 손실로 센다. `entry` 에 동점(같은 날 진입)이 있으면 동점끼리의 순서가 정렬 구현에 달린다(소견 1). `entry` 길이가 `R` 과 다르면 인덱싱 오류.
- 복잡도 O(n log n)(정렬) + O(n).

### 3.3 `tail_removal(R, *, k=5)` (`:63-81`)
- 단계: 유한값, `n`; `idx = argsort(R)[::-1][:k]` 상위 k 위치(`:72`); `R2 = delete(R, idx)` (`:73`); `expectancy_full/ex`, `cum_full/ex` (`:74-81`).
- 엣지: `k ≥ n` → `R2` 빈 → `expectancy_ex=NaN`, `cum_ex=0.0`(`tests/stats/test_stats_fragility.py:57`). 동점 승자 중 어느 것을 지우든 합·평균은 같으므로 정렬 안정성은 결과에 영향 없다. `n=0` → `expectancy_full=NaN`, `cum_full=0.0`. `k` 음수 → `[:k]` 가 앞에서 n−|k| 개를 취해 거의 전부를 지운다(검증 없음).

### 3.4 `median_trade(R)` (`:84-88`)
- 유한값 중앙값, 비면 NaN.

### 3.5 `win_conditional(R)` (`:91-106`)
- 단계: 유한값; `wins = R > 0`, `losses = R ≤ 0`(무승부·손절 포함, `:95,99`); `win_rate`, `median_win`, `mean_win`, `max_win`, `median_loss` (`:100-106`).
- 엣지: `max_win` 은 `wins.max()` 가 아니라 **`R.max()`** 다(`:104`) — 승리가 하나도 없으면 "가장 덜 진 손실" 이 `max_win` 으로 나온다(소견 2). 빈 입력 → 전부 NaN.

### 3.6 `fragility_report(R, *, entry=None, monster_k=5, tail_k=5)` (`:109-121`)
- `n = isfinite(R).sum()` (`:113`)과 다섯 지표를 묶는다. `max_loss_streak` 에는 `entry` 를 넘기지만 `loss_thr` 는 기본 0 고정(`:117`).

## 4. 데이터 흐름 명세

```
R (건당 R-멀티플/수익, float 배열, NaN/inf 허용) ─ isfinite 필터 ─┬→ monster_share(k)   → float (상위 k 비중)
entry (진입 시각, 정렬 키) ────────────────────────────────────────┼→ max_loss_streak   → int (시간순 최장 연패)
                                                                 ├→ tail_removal(k)   → {expectancy_full/ex, cum_full/ex, k, n}
                                                                 ├→ median_trade      → float
                                                                 └→ win_conditional   → {win_rate, median_win, mean_win, max_win, median_loss}
fragility_report = 위 다섯 + n
```

단위: 입력 단위 그대로(R 배수 또는 수익 분수). 상류: 소비 레포 백테스트의 트레이드 목록. 하류: 게이트 리포트(소비 레포).

## 5. 상태·동시성·I/O

순수 함수. 없음.

## 6. 불변 조건과 계약

- swing-it 과 수치 동일. 손실 정의(`R ≤ 0` / `R ≤ loss_thr`), `monster_share` 의 `total == 0 → NaN` 규칙, `max_loss_streak` 의 "정렬 후 유한값 필터" 순서를 바꾸지 않는다.
- 판정 없음: 반환은 숫자만(bool 값 없음).

## 7. 리뷰 소견

1. **[Low] 진입 시각 동점의 순서가 비안정 정렬에 맡겨진다** — `fragility.py:53`. 트리거: 같은 날(같은 `entry` 값) 진입한 트레이드가 여럿이고 그 안에 승·패가 섞여 있으면, `np.argsort` 기본(quicksort/introsort, 비안정)이 동점 사이 순서를 정하고 연패 길이가 그 순서에 따라 달라진다(예: 같은 날 `[-1, +2, -1]` 이 `[-1, -1, +2]` 로 놓이면 연패 1 → 2). 테스트가 쓰는 ISO 문자열 `entry` 는 결정적이지만 "입력 순서 유지" 가 보장되지 않는다. 숫자형 `entry`(정수 일자·epoch)에서는 numpy 2.x(설치본 2.5.3)가 CPU 에 따라 SIMD 정렬 구현으로 보낼 수 있어 동점 순서가 기계마다 다를 여지가 있다 — 이 부분은 실행으로 확인하지 않았다. 같은 계열의 `metrics.paired_bootstrap` 이 SIMD 경로 차이로 CI 에서 끝자리가 갈린 전례가 있다(`metrics.py:215-216`). 제안: `np.argsort(entry, kind="stable")` — 동점이 없는 입력의 결과는 불변이고, 동점이 있으면 "입력 순서 유지" 라는 결정적 규칙이 생긴다(원본과의 동일성은 동점 입력에 한해 재확인 필요).
2. **[Low] `win_conditional.max_win` 이 승리가 없어도 값을 낸다** — `fragility.py:104`. 트리거: 전패 표본 `R=[-1,-0.5,-1]` → `win_rate=0`, `median_win=NaN`, `mean_win=NaN` 인데 `max_win=-0.5`. 키 이름과 달리 "최대 승리" 가 아니라 "최대 R" 이다. 이식 출력이라 값을 바꾸면 수치 동일성 계약 위반이므로, docstring 에 "`max_win` 은 전체 R 의 최댓값(승리가 없으면 손실값)" 을 명시하고, 필요하면 새 키(`max_win_strict`)를 추가한다.
3. **[Info] `monster_share` 의 부호·근사 0 문제** — `fragility.py:37-41`. 총합이 음수이거나 0 근처면 비율이 해석 불가·폭주한다. `== 0` 정확 비교만 막는다(같은 패키지의 다른 퇴화 문턱은 `1e-12`). 원본 동작이므로 docstring 에 "총합이 양수일 때만 의미" 를 적는다.
4. **[Info] `k` 음수 검증 없음** — `fragility.py:40,72`. 음수 `k` 는 파이썬 슬라이스 의미로 조용히 다른 값을 낸다. `k < 0` 이면 `ValueError` 를 추가해도 정상 입력 결과는 불변.

## 8. 테스트 커버리지

- `tests/stats/test_stats_fragility.py` — `monster_share` 수작업·총합 0(`:20,26`), `max_loss_streak` 수작업·entry 정렬·손실 없음·문턱(`:31,36,42`), `tail_removal` 뒤집힘·k>n(`:50,57`), `win_conditional` 필드(`:62`), `median_trade`·빈(`:71`), 리포트 구조(`:76`).
- 미검증: 동점 `entry`, 전패 표본의 `max_win`, 음수 총합, 음수 k.
