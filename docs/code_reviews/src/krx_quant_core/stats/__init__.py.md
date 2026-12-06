# `src/krx_quant_core/stats/__init__.py` — 심층 리뷰

> 기준 커밋 c25c58d · 121줄 · 검증 통계 하위 모듈 8개의 공개 이름을 상대 import 로 재수출하는 파사드.

## 1. 역할과 위치

검증 통계층의 패키지 진입점. docstring(`:1-5`)이 이 패키지의 규약을 선언한다: 전부 순수 함수(numpy/pandas 만), DB·브로커·시계를 모른다, 세 소비 레포가 같은 수익열에서 같은 숫자를 내게 하는 것이 존재 이유.

import 부수효과: `ic` 는 `backtest.crosssectional` 을 **지연 import** 하므로(`stats/ic.py:42`) `import krx_quant_core.stats` 가 backtest 패키지를 끌어오지 않는다. `trials` 는 파일 I/O 가 있으나 import 시에는 하지 않는다.

사용처(패키지 레벨): `tests/stats/test_stats_ic.py:12`, `tests/stats/test_stats_matched_null.py:9,107`, `tests/stats/test_stats_selection.py:12`, `tests/data/test_data_review_fixes.py:18`, `tests/test_vectorize_parity.py:18`, `docs/guide.md` 예제. src 내부는 서브모듈 경로로 import 한다(`backtest/crosssectional.py:21`, `backtest/drift.py:20`, `research/sweep.py:48-49`, `research/optuna.py:26`, `research/evolve/protocol.py:37`, `runtime/runs.py:39`).

## 2. 재수출 표

| 이름 | 출처 | 줄 |
|---|---|---|
| `Fold`, `FoldMask`, `entry_mask`, `fold_consistency`, `fold_slices`, `oos_fixed`, `purge_embargo`, `rdist`, `resolve_exit_dates`, `rolling_folds`, `slice_by_entry`, `walk_forward` | `.cv` | `:7-20` |
| `fragility_report`, `max_loss_streak`, `median_trade`, `monster_share`, `tail_removal`, `win_conditional` | `.fragility` | `:21-28` |
| `ic_decay`, `rolling_ic`, `signal_turnover` | `.ic` | `:29` |
| `MatchedAlpha`, `cluster_bootstrap_ci`, `cluster_bootstrap_diff_ci`, `matched_alpha`, `matched_control` | `.matched_null` | `:30-36` |
| `PPY`, `ann_sharpe`, `cagr`, `max_drawdown`, `newey_west_t`, `paired_bootstrap`, `paired_date_bootstrap`, `quantile_summary`, `regime_buckets`, `spearman`, `summarize_periods` | `.metrics` | `:37-49` |
| `SelectionBiasReport`, `argmax_first`, `eligible_rows`, `expected_max_of_m`, `selection_bias_report` | `.selection` | `:50-56` |
| `bootstrap_mean_ci`, `deflated_sharpe`, `deflated_sharpe_from_sample`, `expected_max_sharpe_h0`, `probabilistic_sharpe`, `t_haircut` | `.sharpe` | `:57-64` |
| `config_fingerprint`, `count_trials`, `ledger_path`, `read_trials`, `record_trial` | `.trials` | `:65` |

`__all__` (`:67-121`) 53개 = 위 import 와 정확히 일치. 정렬은 앞 11개(`MatchedAlpha`…`signal_turnover`, 나중에 추가된 것으로 보임)와 나머지 알파벳 순 블록으로 나뉘어 있다(동작 무관).

**하위 모듈 `__all__` 에는 있으나 재수출하지 않는 이름**:
- `cv.Simulate` (`cv.py:32`) — 타입 별칭.
- `trials.LEDGER_NAME`, `trials.record_trials` (`trials.py:29,35`) — `record_trials` 는 `research/sweep.py:49` 가 서브모듈 경로로 쓴다.

재수출하지 않는 모듈 상수: `ic.DEFAULT_HORIZONS`, `selection.DEFAULT_CURVE_M`, `selection.Row`.

## 3. 함수·클래스별 상세

없음.

## 4. 데이터 흐름 명세

```
수익열·R-멀티플(np.ndarray) ─→ sharpe / metrics / fragility / cv ─→ dict·float (숫자만)
신호·가격 패널(code×date) ─→ ic ─(지연 import)→ backtest.crosssectional.rank_ic ─→ DataFrame
트레이드·풀 DataFrame ─→ matched_null ─→ MatchedAlpha
후보 행(Mapping) ─→ selection ─→ SelectionBiasReport
config dict ─→ trials ─→ <logs_dir>/<label>/TRIALS.jsonl (유일한 I/O)
```

## 5. 상태·동시성·I/O

자체 상태 없음. 하위 `trials` 만 파일 I/O.

## 6. 불변 조건과 계약

- **판정하지 않는다**: 통계 함수는 숫자만 낸다(`docs/guide.md` 설계 원칙 2). `tests/stats/test_stats_sharpe.py:33-43` 의 `_assert_no_boolean_verdict` 가 deflation 결과에, `tests/stats/test_stats_ic.py:134` 가 IC 결과에 판정 키·bool 값 부재를 단언한다 — 단, 이 검사는 **패키지 전체가 아니라 두 함수군에만** 걸려 있다(각 모듈 리뷰의 bool 필드 소견 참조: `metrics.regime_buckets` 의 `positive`, `cv.fold_consistency` 의 `bent`, `selection.SelectionBiasReport.same_selection`).
- 공개 이름 53개는 소비 레포의 import 표면이다.

## 7. 리뷰 소견

1. **[Info] 공개 표면 불일치** — `stats/__init__.py:65`. `record_trials` 는 `trials.__all__` 에 있고 src(`research/sweep.py:49`)에서도 쓰이지만 패키지 레벨에서 빠졌다. `Simulate`·`LEDGER_NAME` 도 같다. 의도(내부)라면 하위 `__all__` 에서 빼고, 공개라면 여기 추가해 두 층을 맞춘다.
2. **[Low] "판정 키 금지" 테스트의 범위가 좁다** — 계약은 패키지 전체(CLAUDE.md "통계 함수는 숫자만 낸다")인데 검사는 `deflated_sharpe_from_sample` 과 `ic` 두 곳뿐이다. 제안: `tests/stats/` 에 공개 함수 결과를 순회하며 `_VERDICT_KEYS` 를 검사하는 테스트를 추가하고, 이식 원본 때문에 남겨야 하는 bool 필드(`positive`, `bent`, `same_selection`)는 명시적 허용 목록으로 둔다(출력은 바꾸지 않는다 — 수치 동일성).

## 8. 테스트 커버리지

재수출 목록 자체의 테스트는 없다. 각 하위 모듈은 `tests/stats/test_stats_*.py` 8개 파일이 다룬다(모듈별 리뷰 §8).
