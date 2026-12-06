# `src/krx_quant_core/research/evolve/space.py` — 심층 리뷰

> 기준 커밋 c25c58d · 328줄 · 진화 탐색 공간 — 연속(Real)·범주(Choice)·순서(Ordinal) 유전자의 배치 벡터 부호화·복호화·표현형 키·메뉴 덮어쓰기

## 1. 역할과 위치

swing-it `pattern_ga_run.py` 의 `CONT`·`NOM`·`DISC` + `decode`·`encode`·`random_x`·메뉴 덮어쓰기(`PATTERN_GA_MENU`)를 일반화했다
(docstring `space.py:1-20`). 최적화기(CMAwM)가 보는 **배치 벡터**와 소비자 적합도가 보는 **유전자 행렬 G** 사이 변환이 핵심이다.

- 배치(legacy layout): 선언 순서와 무관하게 `[Real…][Choice 로짓…][Ordinal 단계…]`, 묶음 안은 선언 순서. Real ∈ [0,1], Choice 는 수준마다
  로짓 ∈ [0,1](argmax, 동률은 앞), Ordinal 은 수준 번호 ∈ [0, k−1](정수 축).
- G: `(n, n_genes)` float64, 열 = 켜진 유전자 선언 순서. Real 은 실제 값(파이썬 `round`, 끔 구역이면 NaN), Choice·Ordinal 은 **어휘 코드**
  (같은 값은 한 코드로 접음, `None` 은 −1).

가져다 쓰는 곳: `evolve/optim.py:34`(`Space`, `layout`), `evolve/__init__.py:40`, 테스트 `tests/research/test_evolve_space.py:12`,
`test_evolve_optim.py:13`, `test_evolve_protocol.py`(import 목록에 포함).

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `Real` | `Real(name, lo, hi, off=None, optional=False)` | frozen dataclass | `ValueError`(off 값·hi≤lo) | |
| `Choice` | `Choice(name, levels, optional=False, extra=())` | frozen | `ValueError`(수준 0개) | |
| `Ordinal` | `Ordinal(name, levels, optional=False, extra=())` | frozen | `ValueError`(수준 <2) | |
| `Gene` | `Real \| Choice \| Ordinal` | 타입 별칭 | | |
| `layout` | `(n_cont, disc_sizes) -> (bounds, steps)` | `(dim,2)`, `(dim,)` | | CMAwM 경계·계단 |
| `Space` | `Space(genes, *, off_zone=0.02, digits=4, active=None)` | | `ValueError`(이름 중복) | 불변 |
| `Space.gene` / `vocab` / `code` / `level_values` | 메타 | | `KeyError`, `TypeError` | |
| `Space.bounds` / `steps` | property | ndarray | | 매 호출 새로 계산 |
| `Space.override` | `(menu: dict \| None) -> Space` | 새 Space | `KeyError`(모르는 이름·종류 불일치), `ValueError` | |
| `Space.decode` | `(X) -> G` | `(n, n_genes)` 또는 1행 | `IndexError`(NaN Ordinal) | |
| `Space.keys` | `(G) -> int64[n]` | 행 키 | | −0→0, NaN 정규화 |
| `Space.to_dict` / `row` / `encode` | 변환 | | `KeyError`, `ValueError` | |
| `Space.random` | `(rng, n) -> X` | `(n, dim)` | | swing-it 난수 순서 |

## 3. 함수·클래스별 상세

### `Real` / `Choice` / `Ordinal` — `space.py:36-83`
- `Real.__post_init__` (`:47-51`): `off ∈ {None,"lo","hi"}`, `hi > lo`. NaN 경계는 `not hi > lo` 로 거부된다.
- `Choice.__post_init__` (`:63-67`): `levels`·`extra` 를 튜플로 강제(frozen 이라 `object.__setattr__`), 수준 ≥ 1.
- `Ordinal.__post_init__` (`:79-83`): 수준 ≥ 2 — 한 수준은 `(v, v)` 복제로(`override` 가 자동).

### `_same(a, b)` — `space.py:89-98`
`None` 끼리만 같고, 둘 다 float NaN 이면 같고, 그 밖은 `bool(a == b)`. 비교 예외는 다르다고 본다. `1 == 1.0 == True` 이므로 `True` 와 `1` 은
같은 코드로 접힌다. numpy 배열 값은 `bool(array)` 의 모호성 예외 → "다름".

### `_vocab(levels, extra)` — `space.py:101-115`
`levels + extra` 를 순회하며 `None` → −1, 이미 있는 값(`_same`) → 첫 코드, 새 값 → 어휘에 추가. 반환 = (어휘 튜플, 수준 번호→코드 배열).
선형 탐색이라 O(L²) — 수준 수는 작다.

### `_lv(v)` — `space.py:118-119`
메뉴의 문자열 `"inf"` → `math.inf`.

### `layout(n_cont, disc_sizes)` — `space.py:122-127`
연속·로짓 `[0,1]`·계단 0, 순서형 `[0, k−1]`·계단 1.

### `_M1`, `_M2`, `_mix(h)` — `space.py:130-139`
splitmix64 마무리 함수(uint64 산술, numpy 배열 곱은 2⁶⁴ 로 감김).

### `Space.__init__` — `space.py:145-172`
1. 이름 중복 검사(`:147-149`).
2. `all_genes`(덮어쓰기용 전체), `genes` = 필수 + `active` 에 이름이 있는 optional (`:150-152`).
3. 종류별 튜플, `names`, `col`(이름→열), `n_logit`(Choice 수준 합), `n_cont = len(reals)+n_logit`, `disc_sizes`, `dim` (`:155-163`).
4. Choice·Ordinal 의 어휘·코드 표(`:164-167`), Real 열·하한·폭·끔 마스크 배열(`:168-172`).
- 엣지: `active` 에 모르는 이름이 있어도 조용히 무시. 유전자 0개 Space 도 만들어진다(`dim=0`).

### 메타 메서드 — `space.py:175-204`
- `gene(name)` (`:175-176`): 켜진 유전자만 — 꺼진 optional 은 `KeyError`.
- `vocab(name)` (`:178-180`), `code(name, value)` (`:182-189`): 어휘에 없으면 `KeyError("extra= 로 선언")`.
- `level_values(name)` (`:191-195`): `[float(v)…, nan]` — `arr[code]` 에서 코드 −1 이 마지막 NaN 칸을 가리키게. 문자열 수준은 `float()` 의
  `ValueError`(docstring 은 `TypeError` 라고 씀 — 소견 1).
- `bounds` / `steps` (`:197-204`): 매 호출 `layout` 재계산.

### `Space.override(menu)` — `space.py:207-234`
1. `menu = menu or {}`; `nom`·`disc`·`cont` 꺼냄(`:214-215`).
2. 종류별로 모르는 이름이거나 클래스가 다른 이름 → `KeyError` (`:216-220`).
3. `all_genes` 순회: Choice 는 수준 교체(`_lv`), Ordinal 은 수준 교체 + 한 수준이면 두 번 복제(`:225-227`), Real 은 `[lo, hi(, off)]` 로
   `replace` — `off` 를 메뉴에서 주면(`None` 포함) 바꾼다(`:228-231`). `replace` 가 `__post_init__` 을 다시 돌려 검증한다.
4. `on` = 기존 켜진 이름 ∪ 메뉴의 모든 이름 → 새 `Space(..., active=on)` (`:233-234`).
- 엣지: `extra` 는 덮어쓰기 뒤에도 유지된다. 빈 수준 리스트 → `ValueError`(post_init). `cont` 값 길이 < 2 → `IndexError`. 덮어쓰기로 수준
  수가 바뀌면 `dim` 이 바뀐다 — 이전 공간의 `x0`·`x_restart` 와 호환되지 않는다(호출자 책임).

### `Space.decode(X)` — `space.py:237-264`
1. `X` 를 float 배열로, 1차원이면 한 행(`:239-242`).
2. Real: `U = clip(X[:, :nr], 0, 1)`; 끔 마스크 `off_lo & U <= off_zone` 또는 `off_hi & U >= 1-off_zone`; `V = lo + U·span`; **파이썬
   `round(v, digits)`** 를 원소마다(`:252`) — `np.round` 와 동점 처리가 다르므로 의도적(`test_evolve_space.py:127`); 끔은 NaN (`:246-254`).
3. Choice: 로짓 블록의 `argmax`(동률 = 앞) → 코드표(`:256-259`).
4. Ordinal: `rint` → `clip(0, k-1)` → int64 → 코드표(`:260-263`). `np.rint` 는 짝수 반올림(0.5 → 0, 1.5 → 2).
- 엣지: Real 에 NaN 이 들어오면 NaN(끔과 같은 표기). Ordinal 열에 NaN 이 들어오면 `astype(int64)` 가 플랫폼 의존 값(보통 INT64_MIN)을 내
  코드표 인덱싱 `IndexError`. 최적화기는 NaN 을 내지 않는다.
- 복잡도 O(n·dim), Real 반올림은 파이썬 루프 O(n·nr).

### `Space.keys(G)` — `space.py:266-277`
1. 2차원 float, `+0.0` 으로 −0 → +0, NaN 을 표준 NaN 비트로(`:269-271`).
2. uint64 뷰에 열 번호(1부터)를 더해 열마다 `_mix` (`:272-273`).
3. 시드 `0x9E3779B97F4A7C15` 에서 열 순서로 `h = _mix(h ^ M[:, c])` (`:274-276`).
4. int64 뷰 반환.
- 충돌 확률 ~n²/2⁶⁵(docstring). 같은 G 행 = 같은 키(결정적, 플랫폼 독립 — 리틀엔디언 가정 없음: uint64 뷰는 같은 비트).
- 복잡도 O(n·n_genes).

### `Space.to_dict(row)` — `space.py:279-289`
Real: NaN → None, 아니면 float(−0.0 보존). 범주·순서: 코드 < 0 → None, 아니면 어휘 값.

### `Space.row(g)` — `space.py:291-300`
dict → G 한 행. 빠진 이름은 None(Real NaN, 범주 −1). 어휘 밖 값은 `code` 의 `KeyError`.

### `Space.encode(g)` — `space.py:302-319`
swing-it `encode` 와 같다: Real None → 끔 끝(`lo`→0, `hi`→1, 끔 없음→0.5), 값이면 `(v-lo)/(hi-lo)`(클리핑 없음); Choice → `levels.index(값)` 원핫
(없는 값 `ValueError`, 빠진 이름 `KeyError`); Ordinal → `levels.index` 또는 0.
- 엣지: 어휘 코드가 아니라 **수준 튜플의 `index`**(== 비교, 첫 일치)를 쓴다 — 복제 수준 `(v, v)` 는 첫 번째로 간다.

### `Space.random(rng, n)` — `space.py:321-328`
`rng.random((n, dim))` 후 순서형 열마다 `rng.integers(0, k, size=n)` 로 덮어씀 — 난수 소비 순서가 swing-it `random_x` 와 같다(`test_evolve_space.py:134`).

## 4. 데이터 흐름 명세

```
genes + menu ──override──> Space(dim, n_cont, disc_sizes, 어휘표)
                              │ bounds/steps ──> optim.make_backend (CMAwM)
CMAwM ask ──> X (n, dim) ──decode──> G (n, n_genes) ──canonical(G) (소비자, 제자리)──> keys(G) ──> int64 키 ──> optim memo
                                         └──> payload(G 행) ──> 소비자 evaluate
x0 dict ──encode──> 배치 벡터 ──> bipop(x0=)          G 행 ──to_dict──> {이름: 값} (보고서)
```

## 5. 상태·동시성·I/O

- I/O·환경변수 없음. 인스턴스는 생성 후 사실상 불변(속성 재할당 금지 규약, 강제는 안 함).
- RNG: `random` 은 호출자 `Generator` 만 쓴다.
- 스레드 안전: 읽기 전용 상태.

## 6. 불변 조건과 계약

- 배치 레이아웃·Real 반올림(파이썬 `round`)·argmax 동률·Ordinal `rint` 는 swing-it 과 비트 동일이 계약이다(테스트 `test_evolve_space.py:101`).
- 같은 표현형(같은 G 행) = 같은 키. −0.0 과 0.0 은 같은 키지만 `to_dict` 는 부호를 보존(`:171` 테스트).
- 같은 값 수준은 한 코드로 접힌다(`(v, v)` 복제가 같은 키).

## 7. 리뷰 소견

1. **[Low] `level_values` 의 docstring 이 실제 예외 종류와 다르다** — `space.py:191-195`.
   트리거: `Choice("entry", ("bottom", "horiz"))` 에 `level_values("entry")` → `float("bottom")` 의 `ValueError`. docstring 은 `TypeError` 라고
   쓰지만 테스트(`test_evolve_space.py:215`)는 `ValueError` 를 고정한다. docstring 을 믿고 `except TypeError` 로 숫자 여부를 판별하는 소비자는
   잡지 못한다(수준 값이 `None` 처럼 `float()` 가 `TypeError` 를 내는 경우는 어휘에서 빠지므로 생기지 않는다). 제안: docstring 을 `ValueError` 로
   고친다(동작·테스트 불변).
2. **[Low] `override` 의 `cont` 항목 길이를 검증하지 않는다** — `space.py:229-231`.
   트리거: `{"cont": {"rs_min": [10]}}` → `c[1]` 에서 `IndexError` — 어느 유전자가 틀렸는지 메시지에 없다. 제안: `len(c) not in (2, 3)` 이면
   `ValueError(f"cont {name}: [lo, hi(, off)]")`.
3. **[Info] `active` 의 모르는 이름이 조용히 무시된다** — `space.py:151-152`. `Space(genes, active={"exit_saf"})`(오타)는 optional 유전자를 끈 채
   만들어진다. `override` 경로는 이름 검증을 하지만 생성자 직접 호출은 안 한다. `set(active) - {g.name for g in genes}` 가 비지 않으면 `KeyError`.
4. **[Info] `encode` 와 `code` 가 다른 동치 규칙을 쓴다** — `space.py:314`, `:318` (튜플 `index`, `==`) vs `:187` (`_same`, NaN 동치).
   NaN 수준을 가진 Choice 는 `code` 는 되지만 `encode` 는 `ValueError`. swing-it 호환 때문에 `encode` 를 바꾸지 않는 것이 맞고, 차이를 docstring 에 적어 두면 충분하다.
5. **[Info] `decode` 의 Real 반올림이 파이썬 루프** — `space.py:252`. 배치 λ×dim 이 작아 지배적 비용은 아니다. 계약(파이썬 `round` 동점 규칙)
   때문에 `np.round` 로 바꿀 수 없다. 가속이 필요하면 `decimal` 규칙을 재현한 njit 판을 비트 대조 테스트와 함께 추가해야 한다.

## 8. 테스트 커버리지

- `tests/research/test_evolve_space.py` — 배치·decode 의 swing-it 기준 일치(`:101`, 파라미터화), 파이썬 `round` 동점(`:127`), `random` 난수 순서(`:134`),
  키 동치류 = swing-it gkey(`:141`), 같은 값 수준 접기·None 코드(`:160`), −0 키 병합·부호 보존(`:171`), override 오류·extra(`:179`), encode 왕복·row(`:191`),
  bounds/steps 모양(`:202`), level_values 숫자 표·문자열 수준 `ValueError`(`:208`).
- 미검증: 생성자 `active` 오타, `cont` 길이 오류, Ordinal 에 NaN 입력, 유전자 0개 Space.
