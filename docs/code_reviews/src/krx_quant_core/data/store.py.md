# `src/krx_quant_core/data/store.py` — 심층 리뷰

> 기준 커밋 c25c58d · 181줄 · 열 단위 디스크 캐시. `.npy` 파일 하나가 열 하나이고, 읽기는 읽기 전용 mmap, 쓰기는 세대 디렉터리 + 원자적 `meta.json` 교체, 키 단위 `flock` 이다.

## 1. 역할과 위치

- **층**: `data` 패키지의 저장 층이다. DB 를 모르고 numpy 에만 의존한다(`store.py:11` — 소비 레포 둘에 pyarrow 가 없다).
- **왜 있나**(`store.py:1-12`): scalp-it 은 날짜별 피클(`~/of80` 17GB)을 통째로 언피클한 뒤 몇 열만 썼다. 이 모듈은 열마다 파일을 나눠 필요한 열만 디스크에서 올린다. `np.load(mmap_mode="r")` 로 열어 16개 워커가 같은 날을 읽어도 OS 페이지 캐시 한 벌을 공유하고 힙 복사본을 만들지 않는다.
- **누가 import 하나**:
  - `data/__init__.py:41` — `ColumnStore, default_root`.
  - `data/daily.py:52` — 연도 일봉 캐시(`ColumnStore(table, version=1)`), 달력 캐시(`ColumnStore("calendar", version=1)`).
  - `data/intraday.py:35` — 하루치 장중 캐시(`ColumnStore(spec.name, version=spec.version)`).
  - 테스트: `tests/data/test_data_layer.py::test_store_roundtrip`, `tests/data/test_data_review_fixes.py::test_concurrent_replace_writers_leave_consistent_key`, 그리고 `ColumnStore(..., root=tmp_path)` 를 쓰는 로더 테스트 다수.

## 2. 공개 API 표

| 이름 | 시그니처 | 반환 | 예외 | 비고 |
|---|---|---|---|---|
| `ROOT_ENV` | `str` | `"KQC_DATA"` | — | `store.py:32`, `__all__` 밖 |
| `default_root` | `() -> Path` | `$KQC_DATA` 또는 `~/.kqc/data`(expanduser) | — | `store.py:35-37` |
| `ColumnStore` | `(dataset, *, version=1, root=None)` | — | `ValueError`(경로 성분) | `store.py:46-58` |
| `.path` | `(key) -> Path` | `{root}/{dataset}/v{version}/{key}` | `ValueError` | `store.py:60-61` |
| `.meta` | `(key) -> dict \| None` | `meta.json` 내용, 없거나 깨졌으면 None | — | `store.py:63-68` |
| `.columns` | `(key) -> set[str]` | `columns ∪ aux` 이름 | — | `store.py:70-73` |
| `.has` | `(key, columns) -> bool` | 부분집합 여부 | — | `store.py:75-76` |
| `.read` | `(key, columns, *, mmap=True) -> dict[str, NDArray]` | 열 배열(mmap 이면 읽기 전용) | `KeyError`(캐시 없음), `FileNotFoundError`, `ValueError`(손상) | `store.py:78-89` |
| `.lock` | `(key)` 컨텍스트 매니저 | — | `OSError` | 프로세스 간 배타 잠금, 재진입 불가(`store.py:91-103`) |
| `.write` | `(key, arrays, *, aux=None, info=None, replace=False, locked=False) -> None` | — | `ValueError`(길이 불일치·행 수 불일치·이름), `TypeError`(object dtype) | `store.py:105-134` |

## 3. 함수·메서드별 상세

### 3.1 `default_root()` (`store.py:35-37`)

`os.environ.get("KQC_DATA", "~/.kqc/data")` 를 `expanduser` 한다. 상대 경로를 주면 cwd 기준이 된다(`resolve` 하지 않는다). 호출할 때마다 환경 변수를 읽으므로 `ColumnStore` 를 만든 시점의 값이 고정된다.

### 3.2 `_safe(part)` (`store.py:40-43`)

- **목적**: 경로 성분이 디렉터리를 벗어나지 못하게 막는다.
- **거부 조건**: 빈 문자열, `/` 포함, `.` 으로 시작, NUL 포함. `..` 과 `.lock`·`.meta.*` 같은 숨김 이름이 모두 막힌다.
- **엣지**: 역슬래시(`\`)는 POSIX 에서 일반 문자라 허용된다. 긴 이름(255바이트 초과)은 막지 않는다(OS 오류). 쓰이는 곳은 dataset(`:56`), key(`:61`), 열 이름(`:88`, `:180`).

### 3.3 `ColumnStore.__init__` (`store.py:55-58`)

`dataset` 을 `_safe` 로 검증하고, `version` 은 `int()`, `root` 는 주어지면 `expanduser`, 아니면 `default_root()`. 디렉터리는 만들지 않는다(지연 생성).

### 3.4 `path(key)` (`store.py:60-61`)

`{root}/{dataset}/v{version}/{_safe(key)}`. `version` 을 올리면 새 디렉터리를 쓴다. 옛 캐시는 지우지 않는다(클래스 독스트링 `:49-50`).

### 3.5 `meta(key)` (`store.py:63-68`)

`meta.json` 을 UTF-8 JSON 으로 읽는다. `OSError` 와 `JSONDecodeError` 는 `None` 으로 바꾼다. 손상된 메타는 "캐시 없음"과 구별되지 않는다. 그래서 상위 로더가 다시 받아 스스로 복구한다. 반환 dict 는 매번 새로 파싱한 사본이다.

### 3.6 `columns(key)`·`has(key, columns)` (`store.py:70-76`)

- `columns` 는 `meta["columns"]` 키와 `meta["aux"]` 키의 합집합이다. 메타가 없으면 빈 집합이다.
- `has` 는 `set(columns) <= self.columns(key)` 이다. 파일 존재는 확인하지 않는다(메타만 본다).

### 3.7 `read(key, columns, *, mmap=True)` (`store.py:78-89`)

- **알고리즘**:
  1. `meta` 를 읽고, 없으면 `KeyError`(`:82-84`).
  2. 세대 디렉터리 `g{meta.gen}` 를 고른다(`:85`).
  3. 요청한 열마다 `np.load(d/"{c}.npy", mmap_mode="r" | None, allow_pickle=False)`(`:86-89`).
- **엣지**:
  - 요청한 열이 메타에 있는지 확인하지 않는다. 세대 디렉터리에 같은 이름의 낡은 파일이 남아 있으면 그것을 읽는다(§7 F-6).
  - 파일이 없으면 `FileNotFoundError`. 잘리거나 손상된 파일이면 `ValueError`/`EOFError`/`OSError`. 상위 로더는 이를 캐시 미스로 바꾸지 않는다.
  - mmap 배열은 읽기 전용이라 쓰려고 하면 `ValueError`(테스트 확인).
  - 0행 배열의 mmap 은 numpy 가 헤더 길이만큼 매핑해 처리한다.
- **원자성**: 메타를 한 번 읽은 뒤 열 파일을 연다. 그 사이 `replace` 세대 교체가 **한 번** 일어나면 직전 세대가 남아 있어 일관된 옛 값을 읽는다. **두 번** 일어나면 `g{n}` 이 지워져 `FileNotFoundError` 가 난다(§7 F-3). 한 호출 안의 열들은 같은 세대에서 오지만, **호출 둘을 나눠 하면** 세대가 섞일 수 있다(daily·intraday 리뷰 F-1).
- **복잡도**: 열마다 파일 열기 1회. mmap 이면 실제 I/O 는 페이지를 건드릴 때 일어난다.

### 3.8 `lock(key)` (`store.py:91-103`)

- **알고리즘**: 키 디렉터리를 `mkdir(parents, exist_ok)`(`:96-97`) 하고 `.lock` 을 `a+b` 로 연 뒤 `fcntl.flock(LOCK_EX)`(`:98-99`). `yield` 한 다음 `finally` 에서 `LOCK_UN`(`:100-103`). 파일을 닫을 때도 잠금이 풀린다.
- **엣지**:
  - 같은 프로세스에서 같은 키로 두 번 잡으면 교착한다. `flock` 은 열린 파일 설명자 단위라 새로 `open` 하면 별개로 취급된다. `write(locked=True)` 가 이 문제를 피하는 통로다(독스트링 `:124-125`).
  - 잠금 파일은 지우지 않는다.
  - 빈 날처럼 결국 아무것도 쓰지 않는 경우에도 키 디렉터리와 `.lock` 이 남는다.
  - NFS 등에서는 `flock` 의미가 약해질 수 있다(로컬 디스크 전제).
  - 시간 제한이 없다. 잠금을 쥔 프로세스가 DB 를 오래 기다리면 나머지는 무한히 기다린다.

### 3.9 `write(key, arrays, *, aux, info, replace, locked)` (`store.py:105-134`)

- **알고리즘**:
  1. `arrays` 의 길이 집합 `lens` 를 구한다. 둘 이상이면 `ValueError`(`:127-131`).
  2. `locked` 면 `nullcontext`, 아니면 `self.lock(key)` 를 잡는다(`:132`).
  3. `_write(key, arrays, aux or {}, info or {}, n_new, replace)`(`:133-134`). `n_new` 는 행 열이 없으면 None 이다.
- **엣지**: `arrays` 가 비고 `aux` 만 있으면 행 수 검사를 건너뛴다.

### 3.10 `_write(...)` (`store.py:136-170`)

- **알고리즘**:
  1. `base = path(key)`, `old = meta(key)`(`:145-146`).
  2. `replace` 이거나 `old` 가 없으면 새 세대를 만든다. `gen = old.gen + 1`(old 가 없으면 0). 메타는 빈 `columns`/`aux`/`info`, `rows=None` 으로 시작한다(`:147-149`).
  3. 덧붙이기면 `meta = old` 를 그대로 쓰고 `gen` 을 유지한다. 저장된 `rows` 와 `n_new` 가 다르면 `ValueError`(`:150-154`).
  4. `d = base/g{gen}` 를 `mkdir(exist_ok)`(`:155-156`).
  5. `columns` 와 `aux` 각 배열을 `_save` 해 `meta[kind][name] = dtype.str` 로 적는다(`:157-159`).
  6. `rows` 를 갱신하고 `info` 를 병합한다(`:160-162`).
  7. `meta.json` 을 `mkstemp(dir=base, prefix=".meta.")` 에 JSON 으로 쓰고(`ensure_ascii=False, default=str`) `os.replace` 한다(`:163-166`).
  8. `g*` 디렉터리 중 이름이 `g` + 숫자이고 번호가 `gen − 1` 보다 작은 것을 `rmtree(ignore_errors=True)` 한다(`:168-170`).
- **원자성**: 열 파일은 각각 원자적으로 교체되고, 새 세대는 메타 교체 한 번으로 공개된다. 독자는 옛 메타를 보면 옛 세대를, 새 메타를 보면 새 세대를 읽는다. 덧붙이기 모드는 **살아 있는 세대**에 파일을 쓰므로 세대 격리가 없다. 같은 이름 열을 덧붙이기로 다시 쓰면 독자가 새 열과 옛 열을 섞어 볼 수 있다.
- **내구성**: `fsync` 가 없다. 파일 내용이나 `os.replace` 가 디스크에 도달하기 전에 전원이 나가면 메타는 새 세대를 가리키는데 열 파일이 비거나 잘린 상태가 될 수 있다(§7 F-1).
- **엣지**:
  - `old` 메타가 손상돼 `None` 이 되면 `gen=0` 으로 돌아간다. 기존 `g0` 디렉터리에 덮어쓰고, 옛 고번호 세대(`g5` 등)는 `gen−1` 보다 커서 지워지지 않고 남는다. 나중에 `gen` 이 그 번호에 이르면 낡은 파일이 섞인 디렉터리를 재사용한다(§7 F-6).
  - `info` 값은 `default=str` 로 직렬화된다(`date` → 문자열). 읽을 때 타입이 바뀐다. 지문 비교는 처음부터 `str` 로 정규화해 두므로 영향이 없다(`daily.py:144`).
  - `meta["info"].update(info)`: 이 코드가 쓴 메타에는 언제나 `info` 키가 있다. 외부에서 쓴 메타라면 `KeyError` 가 날 수 있다.
- **복잡도**: 열마다 파일 쓰기 1회, 메타 쓰기 1회, 세대 디렉터리 glob.

### 3.11 `_save(d, name, arr)` (`store.py:172-181`)

- **알고리즘**: `np.ascontiguousarray` 로 바꾸고(`:174`), object dtype 이면 `TypeError`(`:175-176`). `mkstemp(dir=d, prefix=f".{name}.", suffix=".npy")` 에 `np.save(allow_pickle=False)` 로 쓰고(`:177-179`), `os.replace(tmp, d/f"{_safe(name)}.npy")`(`:180`). 반환값은 `dtype.str`(예: `"<i4"`, `"<U6"`, `"<M8[D]"`)이다(`:181`).
- **엣지**:
  - 이름 검증(`_safe`)이 임시 파일을 **쓴 뒤에** 일어난다(§7 F-4).
  - `np.save` 가 실패하면(디스크 가득 등) 임시 파일이 남는다(§7 F-5).
  - 고정폭 문자열(`<U6`)과 `datetime64` 는 허용된다.

## 4. 데이터 흐름 명세

```
{root=$KQC_DATA|~/.kqc/data}/{dataset}/v{version}/{key}/
    .lock                     ← flock(LOCK_EX) 대상, 지우지 않음
    meta.json                 ← {"gen": n, "columns": {name: dtype.str}, "aux": {name: dtype.str},
                                 "rows": N|null, "info": {...}}   (tmp .meta.*.json → os.replace)
    g{n-1}/                   ← 직전 세대(독자 보호용으로 하나만 남김)
    g{n}/
        {col}.npy             ← np.save(allow_pickle=False), 각 파일은 tmp .{col}.*.npy → os.replace
```

- 데이터셋별 사용(c25c58d 기준):

| 사용처 | dataset | version | key | columns(rows) | aux |
|---|---|---|---|---|---|
| `daily.load_daily_bars` | `daily_bars_adjusted` / `daily_bars` | 1 | `YYYY` | `code_idx` int32, `date` M8[D], 값 6열 f8 | `codes` <U6 |
| `daily.trading_calendar` | `calendar` | 1 | `{start}@{today}` | `date` M8[D] | — |
| `intraday.load_day` | `ticks` / `quotes` / `minute_bars` | `spec.version`(1) | `YYYY-MM-DD` | `sec` int32 + 스펙 열 | `codes` <U6, `ptr` int64 |

- **무효화**: 이 모듈은 TTL 도 지문도 갖지 않는다. 판단은 호출부가 한다(일봉 지문, 장중 닫힌 날, 달력 신선도). 스키마를 바꾸면 `version` 을 올린다.

## 5. 상태·동시성·I/O

- **환경 변수**: `KQC_DATA`.
- **쓰기 직렬화**: 같은 키의 쓰기는 `flock` 으로 줄을 세운다. 다른 키끼리는 독립이다. `meta.json` 의 읽기-수정-쓰기(덧붙이기 모드) 경합을 이 잠금이 막는다(모듈 독스트링 `:8-9`).
- **읽기**: 잠그지 않는다. 메타 한 번 읽기와 직전 세대 보존으로 한 번의 교체까지 버틴다.
- **동시 replace 작성자 8명**: `test_concurrent_replace_writers_leave_consistent_key` 가 최종 키가 한 작성자의 열만 갖는지 확인한다.
- **디스크 증가**: 키마다 최대 두 세대가 남는다. 버전을 올린 뒤의 옛 `v{n}`, 달력의 날짜별 키, 고아 임시 파일은 정리하지 않는다.
- **파일 권한**: `mkstemp` 는 0600 으로 만들고 `os.replace` 뒤에도 0600 이 유지된다. 다른 사용자 계정의 워커는 캐시를 읽지 못한다. 같은 계정 전제다.

## 6. 불변 조건과 계약

1. `meta.json` 이 가리키는 `g{gen}` 에는 `columns ∪ aux` 의 모든 파일이 있다. 메타는 열 파일을 다 쓴 뒤에 교체된다(정상 종료 기준이며 전원 장애 내구성은 보장하지 않는다).
2. `columns` 의 모든 배열은 길이가 `rows` 와 같다. 덧붙이기는 이를 검사하고, 교체는 새로 정한다.
3. object dtype 은 저장하지 않는다. `allow_pickle=False` 라 읽기도 피클을 실행하지 않는다.
4. 경로 성분(dataset·key·열 이름)은 `_safe` 를 통과해야 한다.
5. mmap 읽기 결과는 읽기 전용이다.
6. 직전 세대 하나는 지우지 않는다.

## 7. 리뷰 소견

**F-1 [Low] `fsync` 가 없어 전원 장애 뒤 메타가 빈 열 파일을 가리킬 수 있고, 자동 복구도 되지 않는다**
- 위치: `store.py:163-166`, `:177-180`.
- 문제: 열 파일과 메타를 `os.replace` 만으로 공개한다. 장애 순서에 따라 `meta.json`(새 gen)은 디스크에 있는데 `g{n}/close.npy` 가 0바이트일 수 있다. 그러면 `meta()` 는 정상이고 `has()` 도 참이라 상위 로더가 캐시 적중으로 보고, `np.load` 가 매 호출 예외를 낸다. 일봉은 지문이 같으면 영원히 실패한다.
- 제안: 열 파일마다 `fh.flush(); os.fsync(fh.fileno())` 를 하고, 메타를 교체하기 전에 세대 디렉터리를 `fsync` 한다. 아니면 `read` 실패를 상위에서 캐시 미스로 바꾸는 복구 경로(`invalidate(key)`)를 둔다.

**F-2 [Low] 여러 열을 서로 다른 mmap 모드로 한 스냅샷에서 읽는 API 가 없다**
- 위치: `store.py:78-89`.
- 문제: `read` 는 호출마다 메타를 다시 읽는다. 호출부(`daily.py:255-256`, `intraday.py:397-400`)는 힙으로 읽을 열(`codes`/`ptr`)과 mmap 으로 읽을 열을 나눠 두 번 부르고, 그 사이 교체가 끼면 세대가 섞인다. 근본 원인이 이 API 모양이다.
- 제안: `read(key, columns, *, mmap=True, heap=())` 처럼 한 번의 메타 스냅샷으로 열별 모드를 받는 형태로 확장한다. 또는 `read_meta` → `read_gen(meta, ...)` 로 나눈다.

**F-3 [Low] 교체가 두 번 연속되면 메타를 이미 읽은 독자가 `FileNotFoundError` 를 낸다**
- 위치: `store.py:167-170`, `:82-89`.
- 문제: 직전 세대 하나만 남긴다. 독자가 gen=n 메타를 읽은 뒤 파일을 열기 전에 작성자 둘이 n+1, n+2 를 쓰면 `g{n}` 이 지워진다. 열 수가 많은 하루치 호가(40+열)를 읽는 도중이 이 창에 해당한다.
- 제안: `read` 에서 `FileNotFoundError` 가 나면 메타를 다시 읽고 한 번 재시도한다. 또는 세대 삭제를 2세대 전까지 늦춘다.

**F-4 [Low] 열 이름 검증이 임시 파일 쓰기 뒤에 일어난다**
- 위치: `store.py:177-180`.
- 문제: `mkstemp(prefix=f".{name}.")` 가 `_safe(name)` 보다 먼저 실행된다. `name="../x"` 면 `d/"../x.XXXX.npy"`, 곧 키 디렉터리에 임시 파일을 만들고 배열 전체를 쓴 뒤에야 `ValueError` 가 난다. 파일은 남는다. `name="a/b"` 면 `FileNotFoundError` 라 오류 종류도 다르다. 현재 열 이름은 모두 내부 상수라 실제로 일어나지는 않는다.
- 제안: `_save` 첫 줄에서 `_safe(name)` 을 호출한다.

**F-5 [Low] 쓰기 실패 때 임시 파일이 남는다**
- 위치: `store.py:163-166`, `:177-180`.
- 문제: `np.save`·`json.dump` 가 예외를 내면(디스크 가득, 인터럽트) `mkstemp` 파일을 지우지 않는다. `.{name}.*.npy`·`.meta.*.json` 이 쌓인다.
- 제안: `try/except BaseException: os.unlink(tmp); raise`.

**F-6 [Info] `read` 가 메타에 없는 열도 읽고, 손상된 메타 뒤 세대 번호가 되감긴다**
- 위치: `store.py:85-89`, `:146-149`, `:168-170`.
- 문제: (a) `read(key, ["foo"])` 는 메타를 확인하지 않고 `g{gen}/foo.npy` 가 있으면 연다. (b) 메타가 깨지면 `gen=0` 부터 다시 시작하고, 이전 `g5` 같은 디렉터리는 정리 조건(`< gen−1`)에 걸리지 않아 남는다. 나중에 같은 번호를 재사용하면 낡은 파일이 같은 디렉터리에 섞인다. 상위 로더가 `has` 를 먼저 보므로 지금은 문제가 드러나지 않는다.
- 제안: `read` 에서 `c in meta["columns"] | meta["aux"]` 를 검사한다. 새 세대 번호는 메타 대신 `max(기존 g* 번호)+1` 로 정한다.

**F-7 [Info] 잠금에 시간 제한이 없다**
- 위치: `store.py:98-99`.
- 문제: 잠금을 쥔 프로세스가 DB 쿼리에서 멈추면 같은 키를 원하는 워커가 무기한 막힌다. 장중 데몬이 같은 캐시 루트를 쓰면 영향이 커진다.
- 제안: `LOCK_NB` 와 재시도·시간 제한을 옵션으로 둔다.

## 8. 테스트 커버리지

- `tests/data/test_data_layer.py::test_store_roundtrip`: 쓰기·`has`·mmap 읽기 전용, 덧붙이기 행 수 불일치 `ValueError`, object dtype `TypeError`, `"../evil"` dataset 거부.
- `tests/data/test_data_review_fixes.py::test_concurrent_replace_writers_leave_consistent_key`: fork 8개 동시 `replace` 뒤 한 작성자의 열과 aux 만 남는지.
- `tests/data/test_data_review_fixes.py::test_year_cache_survives_new_rows`: 세대 정리(`g3`, `g4` 만 남음).
- 간접: 로더 테스트들이 `ColumnStore(root=tmp_path)` 로 캐시 적중과 미스를 확인한다.
- **테스트되지 않은 경로**:
  - 메타 손상(JSON 깨짐) 뒤 복구와 세대 되감기.
  - 열 파일이 잘리거나 사라진 상태의 `read`.
  - 교체 중 독자(두 번 연속 교체, 두 번 나눈 `read`).
  - 열 이름 `_safe` 위반(`_save`), 키 `_safe` 위반.
  - `lock` 재진입 교착(`locked=True` 를 빠뜨린 경우).
  - `mmap=False` 경로(로더 테스트에서 `codes`/`ptr` 로만 간접 확인).
