# `src/krx_quant_core/research/evolve/protocol.py` — 심층 리뷰

> 기준 커밋 c25c58d · 310줄 · 세대 진화 절차 — 결과 전 등록 원장(`EvoLedger`), 잡음 규칙(`distinguish`), 짝 SE 레이싱(`race`), 봉인(`Seal`), 결정성(`digest`), 출처(`provenance`)

## 1. 역할과 위치

swing-it `research/logs/sepa_explore/META_EVOLUTION.md` 의 절차를 일반화했다(docstring `protocol.py:1-19`).
- **결과 전 등록**: 돌리기 전에 `register`, 끝나면 `result`. 결과 없는 등록(죽은 실행)도 DSR N 에 센다 — N = 등록 수.
- **잡음 규칙(호환)**: `distinguish` = swing-it 규칙(평균 차 > k × 두 표준편차 중 큰 값). 표준편차는 n 으로 줄지 않아 검정력이 n 과 무관.
- **짝 레이싱**: 모든 후보가 같은 시드 집합을 돈다는 점을 써서 리더와의 짝 차 평균 + k·SE < 0 이면 탈락. 공개할 편향 넷(`:13-16`).
- **봉인**: 경계 행 이후를 자르고, 청산 행이 경계 이상이면 `SealBreach`.
- **결정성**: 같은 후보를 두 번 돌려 `digest` 대조.

가져다 쓰는 곳: `evolve/__init__.py:28-39`(10개 이름 재수출), 테스트 `tests/research/test_evolve_protocol.py:13`. 의존: `runtime.gitstate`(`git_dirty`,
`git_head`, `:36`), `stats.trials`(`read_trials`, `record_trial`, `:37`), `pandas`(Seal 안에서 지연 import).

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `EvoLedger` | `EvoLedger(label, *, logs_dir)` | | | 원장 = `<logs_dir>/<label>/TRIALS.jsonl` |
| `.register` | `(candidate, *, menu, seeds, rationale="", **extra) -> str` | 지문 | `ValueError`(예약 키), `TypeError`(직렬화) | |
| `.result` | `(reg, *, metrics, **extra) -> str` | 지문 | `KeyError`(모르는 지문), `ValueError`, `TypeError` | |
| `.rows` / `.registrations` / `.pending` / `.n_trials` | | list / int | | N = 등록 수 |
| `summarize` | `(vals) -> {"mean","sd","n"}` | | | sd ddof=1, n<2 면 NaN |
| `distinguish` | `(a, b, k=2.0) -> "a" \| "b" \| None` | | | swing-it 규칙 |
| `paired_diff` | `(a: dict, b: dict) -> {"mean","se","n"}` | | | 공통 키만 |
| `RaceResult` | dataclass `(scores, alive, eliminated, log, params)` | | | `leader` property |
| `race` | `(candidates, seed_offsets, *, run=None, run_round=None, min_sets=5, max_sets=None, k=3.0, ledger=None, name="race") -> RaceResult` | | `ValueError` | |
| `SealBreach` | `class(RuntimeError)` | | | |
| `Seal` | `Seal(days, seal_date)` | | `ValueError`(비오름차순·범위 밖) | `row`, `end_row`, `clip`, `check` |
| `digest` | `(obj) -> str` | sha256 hex | `TypeError` | 정렬 JSON |
| `provenance` | `(repo=None, modules=()) -> dict` | | `OSError`/`TypeError`(소스 없음) | git 오류는 기록만 |

## 3. 함수·클래스별 상세

### `EvoLedger` — `protocol.py:57-110`
- `_RESERVED` (`:63`): `role, candidate, menu, seeds, rationale, reg, metrics` — `extra` 로 덮지 못한다(`_check`, `:69-72`).
- `register` (`:74-81`): `{**extra, role:"pre", candidate, menu, seeds:[int(s)…], rationale}` 를 `record_trial(note="진화 후보 …(결과 전)")`. 같은
  config 는 지문이 같아 **다시 안 적는다**(`stats/trials.py` 중복 제거) — 같은 등록을 두 번 해도 N 은 1.
- `result` (`:83-92`): `registrations()` 로 지문 → 등록 config 사전을 만들고(원장 전체 읽기), 없으면 `KeyError`. `{**extra, role:"result", reg,
  candidate, seeds, metrics}` 를 기록.
- `rows` (`:94-95`): `read_trials`.
- `registrations` (`:97-100`): `role == "pre"` 행의 config 에 `fingerprint` 를 붙여서.
- `pending` (`:102-106`): 어떤 result 행의 `reg` 에도 없는 등록.
- `n_trials` (`:108-110`): 등록 수.
- 엣지: `menu`·`metrics`·`extra` 에 numpy 정수·배열이 있으면 `record_trials` 의 `json.dumps`(default 없음, `stats/trials.py:81`)가 `TypeError` —
  지문은 `default=str` 로 먼저 계산되므로 오류는 쓰기 단계에서 난다. 복잡도: `result` 1회 = 원장 전체 읽기 O(N); 후보 N 개면 총 O(N²).

### `summarize(vals)` — `protocol.py:117-121`
평균(빈 입력 NaN), 표준편차 ddof=1(n<2 NaN), n.

### `distinguish(a, b, k=2.0)` — `protocol.py:124-132`
1. 두 요약, `thr = k * max(sa.sd, sb.sd)` (`:128`) — **파이썬 `max`**.
2. `thr` 가 유한하지 않거나 `|d| <= thr` 면 None, 아니면 큰 쪽.
- 엣지: 한쪽만 n<2(sd NaN)일 때 파이썬 `max` 는 첫 인수가 NaN 이면 NaN, 두 번째가 NaN 이면 첫 값을 돌려준다 → 인자 순서에 따라 판정이 달라진다(소견 1).

### `paired_diff(a, b)` — `protocol.py:135-141`
공통 키 정렬 후 차이 배열, 평균, SE = `std(ddof=1)/√n`(n<2 NaN). 키 정렬은 키 타입이 섞이면 `TypeError`.

### `RaceResult` / `.leader` — `protocol.py:144-157`
`leader` = 살아 있는 후보 중 점수 평균 최대, 동률은 앞 순서(`-alive.index(c)`). 모든 살아 있는 후보는 같은 오프셋 집합을 가지므로 평균은 같은 n.
점수에 NaN 이 있으면 `np.mean` 이 NaN 이 되어 `max` 의 키 비교가 위치 의존이 된다.

### `race(...)` — `protocol.py:160-223`
1. 검증: 후보 이름 중복, `min_sets >= 2`, `max_sets = min(max_sets, len(offs))` 이고 `>= min_sets` (`:180-187`).
2. `run_round` 가 없으면 `run` 으로 순차 래퍼(`:188-193`).
3. `RaceResult`, `params = {candidates, seed_offsets[:max_sets], k, min_sets, max_sets}` (`:195-197`).
4. `ledger` 가 있으면 **첫 라운드 전에** `ledger.register(name, menu=None, seeds=offs[:max_sets], rationale="레이싱 인자(결과 전)", race=params)` (`:198-200`).
5. 라운드 r: 살아 있는 후보 × `offs[r]` 을 `run_round` → `scores[c][off] = float(v)` (`:201-206`).
6. n ≥ `min_sets` 이고 후보 > 1 이면 리더를 뽑고, 나머지마다 `paired_diff(c, lead)`; `mean + k·se < 0` 이면 탈락, 로그(`:207-220`).
7. 하나만 남으면 종료(`:221-222`).
- 엣지 케이스: SE = 0(차이가 상수)이고 평균 < 0 이면 탈락(`test_evolve_protocol.py:92`). 평균 NaN 이면 영원히 탈락 안 함. `run_round` 반환 길이가 다르면
  `zip(strict=True)` 의 `ValueError`. 시드 오프셋이 numpy 정수면 4단계에서 `TypeError`(소견 2). 같은 이름·같은 인자의 레이스를 다시 등록하면 지문이 같아
  N 에 더해지지 않는다.
- 복잡도: 라운드 ≤ `max_sets`, 라운드마다 O(후보) 평가 + O(후보·n) 짝 차.

### `SealBreach` / `Seal` — `protocol.py:230-264`
- `__init__` (`:241-250`): `DatetimeIndex(days)` 오름차순 검증, `idx[0] < seal_date <= idx[-1]` 아니면 `ValueError`, `row = searchsorted(seal_date)`(왼쪽) —
  `seal_date` 이상인 첫 행. `seal_date` 가 거래일이 아니면 다음 거래일 행.
- `end_row` = `row − 1` (`:252-255`).
- `clip(rows)` = `minimum(rows, row)` int64 (`:257-259`) — 결과가 `row` 와 같을 수 있다(배타적 상한 `LIM` 으로 쓰는 규약; swing-it `E.LIM = min(LIM, seal)`).
- `check(exit_rows)` — 최댓값 ≥ `row` 면 `SealBreach` (`:261-264`). 빈 배열 통과.
- 엣지: tz-aware `days` 와 tz-naive `seal_date` 비교는 pandas `TypeError`.

### `_jsonable(o)` / `digest(obj)` — `protocol.py:271-287`
`json.dumps(sort_keys=True, default=_jsonable, allow_nan=True)` 의 sha256. ndarray → list, numpy 스칼라 → `.item()`, set → 정렬 리스트, 그 밖 `TypeError`.
−0.0 과 0.0, 1 과 1.0 은 다른 digest(의도, `:284-285`). `default` 는 **dict 키**에는 적용되지 않아 numpy 정수 키는 `TypeError`, 정수 키 `0` 과 문자열 키 `"0"`
은 같은 JSON 이 된다.

### `provenance(repo=None, modules=())` — `protocol.py:290-310`
파이썬 버전, `krx-quant-core`·`numpy`·`numba`·`cmaes`·`pandas` 설치 메타데이터 판(없으면 None), `repo` 가 있으면 `git_head`·`git_dirty`(실패는
`git_error` 로 기록), `modules` 가 있으면 소스 연결 sha256 앞 16자. `inspect.getsource` 실패(소스 없는 모듈)는 잡지 않는다.

## 4. 데이터 흐름 명세

```
세대 g:
  후보 메뉴 ──EvoLedger.register(candidate, menu, seeds)──> TRIALS.jsonl {role:"pre"} ──> 지문 reg
  race(candidates, seed_offsets, run_round=EvoPool 기반, ledger)
       ├─ register(name, race=params) ──> TRIALS.jsonl {role:"pre", race:{k,min_sets,...}}
       └─ 라운드: (후보, off) ──run_round──> 적합도 ──> scores ──> paired_diff vs leader ──> 탈락/생존
  각 후보 결과 ──EvoLedger.result(reg, metrics)──> TRIALS.jsonl {role:"result", reg}
  N = n_trials() = 등록 수 (pending 포함)
봉인 구간(마지막 1회):
  Seal(days, seal_date) ── row ──> clip(상장폐지·끝 행) ──> 평가 ──> check(청산 행) ─ 위반 ─> SealBreach
결정성/출처: digest(결과 두 번) 대조, provenance(repo, modules) ──> 보고서
```

## 5. 상태·동시성·I/O

- 파일: `TRIALS.jsonl` append(`stats.trials`, 잠금 없음), 읽기(전체).
- subprocess: `provenance` 의 `git rev-parse HEAD`, `git status --porcelain ...`.
- 설치 메타데이터 조회(`importlib.metadata`).
- RNG 없음. `race` 의 결정성은 `run`/`run_round` 와 시드 오프셋 순서에 달려 있다.
- 동시성: 여러 프로세스가 같은 원장에 `register` 하면 "읽기 → 없으면 append" 사이 경쟁으로 같은 줄이 두 번 쓰일 수 있으나 지문 집합으로 세므로 N 은 같다.

## 6. 불변 조건과 계약

- N = 등록 수(결과 줄은 세지 않는다, `test_evolve_protocol.py:26`). 같은 이름·시드라도 메뉴가 다르면 다른 등록(`:39`).
- `distinguish` 는 swing-it 2세대 표를 재현한다(`:53`) — 출력 변경 금지.
- 레이싱 인자는 첫 평가 전에 원장에 있다(`:108`).
- 통계 함수는 숫자·후보 이름만 돌려주고 합격 판정 키를 내지 않는다(CLAUDE.md 규칙; `distinguish` 는 "어느 쪽이 큰가" 를 낸다).

## 7. 리뷰 소견

1. **[Medium] `distinguish` 가 한쪽 n<2 일 때 인자 순서에 따라 다른 답을 낸다** — `protocol.py:128`.
   트리거: `distinguish([1, 2, 3], [10])` → `sa.sd=1.0`, `sb.sd=NaN`, `max(1.0, nan) = 1.0` → `thr=2.0`, `|2−10| > 2` → `"b"`. 반대로
   `distinguish([10], [1, 2, 3])` → `max(nan, 1.0) = nan` → `None`. 같은 두 표본이 순서만 바꿔 "구분됨"/"구분 안 됨" 으로 갈린다 — 시드 집합 1개짜리 후보를
   기준선과 비교하는 세대 보고에서 판정이 호출 순서에 좌우된다. swing-it 규칙 호환 테스트(`:53`)는 모두 n=3 이라 이 가지를 덮지 않는다. 제안: 기존 출력을
   바꾸지 않으려면 `distinguish(..., strict=False)` 를 두고 `strict=True` 에서 어느 쪽 sd 든 NaN 이면 None; 최소한 docstring 에 비대칭을 적는다.
2. **[Low] numpy 정수 시드 오프셋으로 `race(ledger=...)` 가 첫 라운드 전에 죽는다** — `protocol.py:196-200` → `stats/trials.py:81`.
   트리거: `race(cands, np.arange(10), run=run, ledger=L)`. `register` 는 `seeds` 를 `int` 로 바꾸지만(`:79`) `race=res.params` 의 `seed_offsets` 는 원래
   `np.int64` 리스트라 `record_trials` 의 `json.dumps` 가 `TypeError`. 같은 이유로 `EvoLedger.result(reg, metrics={"n": np.int64(5)})` 도 실패하고,
   `digest(res.scores)` 는 `np.int64` dict 키 때문에 `TypeError`. 제안: `race` 에서 `offs = [int(o) for o in seed_offsets]` — 파이썬 int 입력에선 지문·결과 불변.
3. **[Low] 레이스 인자 등록이 `pending()` 에 영원히 "죽은 실행" 으로 남는다** — `protocol.py:198-200`, `:102-106`.
   트리거: `race(..., ledger=L)` 를 정상 완료해도 그 등록에 대한 `result` 줄을 쓰는 코드가 없다. `L.pending()` 이 레이스 등록을 계속 돌려주어 "결과 없는 등록 =
   죽은 실행" 이라는 의미가 흐려진다(N 에 +1 되는 것 자체는 `:108` 테스트가 의도로 고정). 제안: 레이스 종료 시 `ledger.result(reg, metrics={"alive": …,
   "eliminated": …})` 를 쓰는 옵션(`record_outcome=True`), 또는 `pending()` 이 `race` 키가 있는 등록을 제외.
4. **[Info] 같은 label·폴더를 `start_run` 과 공유하면 DSR N 정의가 둘이 된다** — `protocol.py:108-110` vs `stats/trials.py:104`.
   `EvoLedger.n_trials()` 는 등록 수만 세지만, 같은 `<logs_dir>/<label>/TRIALS.jsonl` 을 `start_run` 이 쓰면 `run.n_trials`(`count_trials`)는 result 줄·
   레이스 줄·`start_run` config 줄까지 모든 distinct 지문을 센다. 어느 N 을 DSR 에 넣는지 소비 레포 문서가 정해야 한다 — 별도 label 사용을 docstring 에 권고.
5. **[Info] `result` 가 매번 원장 전체를 다시 읽는다** — `protocol.py:86`. 후보 수천 개 규모에서 O(N²) 이지만 현재 세대 규모(수십)에서는 무시할 만하다.
6. **[Info] `provenance` 는 git 오류만 삼키고 소스 해시 오류는 올린다** — `protocol.py:299-309`. `modules` 에 C 확장이나 소스 없는 모듈을 주면 `OSError`/`TypeError`
   로 출처 기록 전체가 실패한다. docstring 의 "출처 기록이 실행을 막지 않는다"(`:303`)와 같은 정책을 적용하려면 `code_hash_error` 로 기록.
7. **[Info] `Seal.clip` 결과는 `check` 기준으로 이미 봉인 행이다** — `protocol.py:257-259`, `:261-264`. `clip` 이 `row` 를 상한으로 돌려주므로 그 값을 포함 상한으로
   쓰면 `check` 가 `SealBreach` 를 낸다. swing-it `LIM` 처럼 배타 상한으로 쓰라는 점을 docstring 에 명시하면 오용을 막는다.

## 8. 테스트 커버리지

- `tests/research/test_evolve_protocol.py` — 등록·결과·pending·N(`:26`), 메뉴만 다른 등록 분리·모르는 지문·예약 키(`:39`), 2세대 표 재현·`distinguish` 양방향(`:53`),
  `paired_diff` 공통 키(`:69`), 레이스 탈락·잡음 쌍둥이 유지(`:75`), `run_round` 배치·검증(`:92`), 레이싱 인자 선등록(`:108`), 기본값 오류율(`:122`),
  `Seal` clip/check/범위(`:137`), `digest` 안정·타입(`:151`), `provenance` 필드(`:158`).
- 미검증: n<2 비대칭(소견 1), numpy 시드·지표(소견 2), 레이스 후 `pending`(소견 3), NaN 점수 레이스, `provenance(repo=...)` git 경로, tz-aware `Seal`.
