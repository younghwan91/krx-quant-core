# krx-quant-core — 에이전트 작업 지침

> `CLAUDE.md` 는 이 파일을 import(`@AGENTS.md`)하고 브랜치 규칙만 덧붙인다. 나머지는 이 파일을 고친다.

KRX 퀀트 공용 코어(시장 규칙·비용·주문 가드·검증 통계·백테스트 엔진·데이터 층·진화 엔진). **전략은 여기 두지 않는다.**
소비 레포(scalp-it·daytrade-it·swing-it, Airflow 이미지)가 `krx-quant-core==X.Y.Z` 로 **정확히 핀**해 PyPI 에서 받는다 —
여기 main 에 머지해도 소비 레포는 릴리스·핀 올림 전까지 안 바뀐다. 모듈 설명은 `README.md`, 구조·데이터 흐름·외부 연동 명세는
`ARCHITECTURE.md`, 안전 규칙·상세 가이드는 `docs/guide.md`, 남은 작업·우선순위는 `ROADMAP.md`, 알려진 결함과 패치 초안은 `AUDIT_MASTER.md`.

## 아키텍처 한눈에

```
src/krx_quant_core/
  market/     호가단위(정본은 kiwoom-client)·상하한가·세션·거래일 달력·종목코드     ← 최하층, 다른 서브패키지에 의존하지 않는다
  costs/      시행일별 거래세·KoreanCostModel(Decimal)·round_trip_cost(float)·impact
  stats/      DSR/PSR·purged CV·부트스트랩·취약성·선택편향·matched null·IC — 숫자만 반환
  data/       공용 DB COPY → 열 단위 .npy + mmap 캐시, 일봉·분봉·틱·호가, risk_inputs
  backtest/   원장 지표·횡단면 시뮬·replay·drift·ticktime, lob/(초 격자 특징·에피소드 시뮬·대기열 모델, numba 커널)
  risk/       DART 공시 게이트·DartDisclosureDB·KillSwitch·factor_model·attribution
  portfolio/  optimize — 팩터 위험모델 위 제약 평균-분산([portfolio] extra = cvxpy)
  execution/  OrderGuard·OrderManager(OMS)·PositionBook·PaperBroker·KiwoomBroker·EngineCore — 실주문 경로
  research/   run_sweep·optuna_search·evolve(BIPOP CMAwM·세대 프로토콜)
  runtime/    host guard·start_run 실행 기록·OOS 잠금·runindex·kqc CLI(pins·nightly)
  _jit.py     numba 선택 가속(njit = cache=True, error_model="numpy") + 순수 파이썬 폴백
```

`execution.paper` ↔ `backtest.replay` 는 서로 의존한다 — `run_replay` 는 `backtest/__init__` 에서 다시 내보내지 않는다(순환 임포트).
상세 의존 그래프와 데이터 파이프라인은 `ARCHITECTURE.md`.

## 명령 (uv)

```bash
uv sync --extra dev                      # + --extra fast(numba) --extra opt(optuna) --extra db(psycopg) --extra evo(cmaes) --extra portfolio(cvxpy)
uv run pytest -q                         # ~950 tests, 1분 안팎
uv run ruff check src tests              # CI 와 같은 ruff==0.16.2
KRX_QUANT_CORE_DISABLE_NUMBA=1 uv run --extra dev --extra fast pytest -q   # numba 있어도 파이썬 폴백 경로로
python scripts/check_release.py          # 버전 네 곳·sdist 허용 목록 대조
uv run --with mypy==2.4.1 mypy src/krx_quant_core   # CI typecheck 잡과 같은 mypy(설정은 pyproject [tool.mypy])
uvx pre-commit run --all-files           # ruff·yaml/toml·버전 네 곳. 전역 pre-commit 훅이 커밋마다 자동으로 돈다(SKIP_CI_LOCAL=1 이면 건너뜀)
uv run kqc pins                          # ~/git/<소비레포> 의 핀·lock 표. 뒤처진 레포가 있으면 exit 1
```

CI(`.github/workflows/ci.yml`)는 lint·release-check·3.11~3.13 × `[dev,fast,portfolio,opt]`·numba 없는 `[dev]` 잡을 따로 돈다 —
numba 경로와 폴백이 **같은 골든**을 통과해야 한다. `typecheck`(mypy) 잡은 이제 막는다 — 오류가 하나라도 있으면 실패한다
(ruleset "main via PR" 의 필수 체크에도 들어 있다). ruff·mypy 핀을 올릴 땐 ci.yml·
`.pre-commit-config.yaml`·이 문서·CONTRIBUTING.md 를 같이. `git push` 때 전역 pre-push 훅이 ci.yml 을 로컬에서 다시 돌려 몇 분 걸린다
(멈춘 게 아니다. 공용 머신이 붐빌 때는 `SKIP_CI_LOCAL=1 git push` — GitHub CI 가 같은 검사를 돈다).

### 검증 체크리스트 (PR 전)

1. `uv run pytest -q` 와 `KRX_QUANT_CORE_DISABLE_NUMBA=1 ... pytest -q` 둘 다 통과.
2. `uv run ruff check src tests` 통과.
3. README 첫 `python` 블록의 `# 기대값` 주석은 `tests/test_readme_quickstart.py` 가 실제로 평가한다 — 예제를 바꾸면 값도 맞춘다
   (`README.en.md` 도 같이).
4. 숫자가 바뀌는 변경이면 기본값이 그대로인지, 새 옵션에 대조 테스트가 있는지.

## 릴리스 (= 소비 레포에 영향이 가는 유일한 길)

1. `develop` 에서 `release/x.y.z` 를 만들어 버전 올림 커밋: `pyproject.toml` `version`, `src/krx_quant_core/__init__.py` `__version__`,
   `README.md`·`README.en.md` 설치 줄(`==X.Y.Z`·`@vX.Y.Z`), `uv lock` — 모두 같이 바꾼다(예: 830f1c2, fe3860f).
   `python scripts/check_release.py` 가 전부 대조한다(테스트·CI `release-check` 도 같은 검사 — v0.2.0~v0.4.2 가
   `__version__` 0.1.1 로 나간 사고 때문).
2. main 으로 머지 커밋 머지한 뒤 main 에서 `git tag -a vX.Y.Z -m "..."` → `git push origin vX.Y.Z` → `publish.yml` 이 PyPI 에 올린다. **되돌릴 수 없다** —
   사용자가 배포를 지시했을 때만. publish.yml 은 올리기 전에 태그가 main 위인지·태그=버전·테스트(numba/폴백 둘 다)·
   sdist 허용 목록을 직접 확인하고, 하나라도 어긋나면 업로드하지 않는다. sdist 에 싣는 것은 pyproject
   `[tool.hatch.build.targets.sdist]` 의 include 와 `check_release.py` 의 `SDIST_ALLOWED` 를 같이 고친다.
3. 소비 레포마다 `krx-quant-core==X.Y.Z` + `uv lock` PR, 그 레포 테스트 통과 뒤 머지, 끝에 `uv run kqc pins` 가 green.
   방금 올린 직후엔 PyPI simple index 지연으로 소비 레포 CI 가 실패할 수 있다 — 재실행하면 된다(v0.7.0 때 swing-it).
- `kqc pins` 는 `~/git/<repo>` **기본 체크아웃만** 본다. 워크트리(`swing-it-*` 등)와 `quant-airflow/docker/requirements.txt`
  (Airflow 이미지, 재빌드는 사용자 승인 필요)의 핀은 따로 확인한다.

## 바꾸기 전에 지킬 것

- **수치 동일성이 계약이다.** 소비 레포는 실매매·연구 숫자를 코어로 갈아타며 바이트 동일을 증명했다. 기존 함수의 출력이
  바뀌는 변경은 새 옵션·새 함수로 내고 기본값은 그대로 둔다. 이식(port)은 원본과 무작위·실데이터 대조 테스트를 같이 넣는다.
- 통계 함수는 숫자만 낸다 — 판정 키(`pass`/`fail`/`ok`/`verdict` …)·bool 값·판정 단어 문자열을 돌려주면
  `tests/stats/test_stats_numbers_only.py` 가 막는다. 이 가드는 `stats.__all__` 의 공개 함수 **전부**를 부른다 — 새 공개 함수는
  그 파일 `_CALLS` 에 호출 예를 넣어야 테스트가 통과한다. 계약 예외(`fold_consistency`·`regime_buckets`·`selection_bias_report`
  의 기존 키)는 같은 파일 `_ALLOWED` 에 이유와 함께 있다. 합격선은 소비 레포의 사전등록 문서 몫이다.
- 호가단위 표의 정본은 `kiwoom-client` 다 — 여기서 다시 정의하지 않는다.
- `execution`(OMS·KiwoomBroker)은 실주문 경로다. 주문 제출 재시도 금지·청산은 킬이 막지 않음·`fills_verified=False` 기본 등
  원칙은 `docs/guide.md` "안전 규칙"을 먼저 읽고 바꾼다.
- 브로커 API 동작 가설(파라미터명·체결·트리거 방식)은 문서·로그 추론만으로 실매매 코드에 넣지 않는다 — 실서버 조회 스모크(실주문은 사용자 승인)로 먼저 확인한다. 목 테스트는 파라미터명 오류를 못 잡는다.
- 비용 모델 기본값은 정가다. 수수료 면제·할인·리베이트처럼 관계나 기간에 묶인 조건은 기본값·비용 가정에 넣지 않는다.
- numba 커널은 `_jit.njit`(=`cache=True`)이다. numba 디스크 캐시는 **다른 파일의 피호출 커널이 바뀌어도 무효화되지 않는다** —
  커널을 고친 뒤 결과가 이상하면 `__pycache__` 의 `*.nbi`/`*.nbc` 를 지우고 다시 돌린다.

## 코딩 컨벤션

- Python 3.11+, `from __future__ import annotations`, 타입 힌트. ruff `line-length = 100`, 규칙 `E,F,I,W,UP,B`(import 정렬 포함) + `PLW1514`(텍스트 입출력은 `encoding="utf-8"` 명시).
- 주석·docstring 은 한국어(왜 그렇게 했는지를 적는다), 식별자는 영어. 커밋 메시지는 **영어 Conventional Commits**(본문에 이유).
- 선택 의존성(numba·psycopg·optuna·cmaes·cvxpy)은 **함수 안에서 지연 임포트**하고, 없으면 설치 안내가 담긴 예외를 낸다.
  모듈 최상위에서 임포트하지 않는다 — `[dev]` 만 깐 CI 잡이 깨진다. 테스트는 `pytest.importorskip` 으로 건너뛴다.
- numba 커널은 `_jit.njit` 으로만 감싸고, numba 가 받는 부분집합(스칼라 산술·배열 인덱싱·루프)만 쓴다. 0 나눗셈은 `_jit.div`
  (numba 의 numpy 의미와 파이썬 폴백을 맞춘다). 합산 순서를 바꾸면 비트 동일성이 깨진다.
- 돈·세율은 `KoreanCostModel` 경로에서 `Decimal`, 백테스트 벡터 경로(`round_trip_cost`)에서 `float` — 섞지 않는다.
- 종목코드는 `market.normalize_code` 로만 정규화한다(영문 포함 신규 코드 `0155E0` 보존).
- 테스트는 `tests/<서브패키지>/test_*.py` 로 소스 구조를 따른다. `__init__.py` 가 없으므로 테스트 파일 basename 은 전역에서 유일해야 한다.
  네트워크·DB·실브로커 없이 돌아야 한다(파일은 `tmp_path`, 외부 호출은 `monkeypatch`).

## 금지 패턴

- 주문 제출(`Broker.submit`·`KiwoomBroker.submit`, OMS 의 제출 경로)에 재시도·백오프를 붙이는 것 — 중복 주문 위험. 재시도는 조회(read-only) 경로에만.
- 킬 스위치가 청산 주문까지 막게 바꾸는 것.
- `fills_verified` 기본값을 `True` 로 바꾸는 것, 공유 앱키의 토큰 폐기(revoke) 호출.
- 기존 공개 함수의 기본 출력이 바뀌는 리팩터(벡터화·합산 순서 변경 포함)를 옵트인 없이 넣는 것.
- 통계 함수가 합격/불합격 판정을 돌려주는 것. 비용 기본값에 할인·면제를 넣는 것.
- 호가단위 표·세율 표를 여기서 다시 정의하거나 소비 레포 코드에 복사하는 것.
- 전략 코드·실험 결과·시크릿(`.env`, 앱키, DSN 비밀번호)을 커밋하는 것. 시크릿은 환경 변수로만 읽고 로그에 찍지 않는다.
- 사용자 지시 없이 태그 푸시·PyPI 배포·소비 레포 핀 변경.

## 호스트

이 PC(`simnode`)가 백테스트 전용 호스트이자 지금은 라이브·페이퍼 데몬과 크론도 돈다(trader 는 2026-10 초 처분).
장중(09:00~15:30 KST)엔 무거운 벤치·스윕·풀 병렬을 피한다. 소비 레포 크론은 `~/git/<repo>` 작업 트리에서 돌므로
그 체크아웃을 다른 브랜치에 두고 떠나지 않는다 — 작업은 워크트리에서.

## 문서

- `ARCHITECTURE.md` — 디렉토리 구조·데이터 흐름·의존 그래프·외부 연동/환경 변수 명세.
- `AUDIT_MASTER.md` — 정적 감사 결과와 우선순위별 패치 로드맵(아직 적용 안 된 제안 포함).
- `ROADMAP.md` — 남은 작업의 우선순위(P1~P3)·완료 기준·추적 이슈(#50~#59), 아키텍처 확장 방향.
- `docs/superpowers/specs/` — 버전별 설계(왜 이렇게 만들었나). 해당 모듈을 크게 바꿀 때 먼저 읽는다.
- `docs/superpowers/plans/` — 구현 계획 기록.
- `docs/diagrams/` — archify 로 그린 프로세스 그래프(후보 `*.json` 이 원본, `*.html` 은 렌더 결과). 스킬은
  `npx skills experimental_install -a claude-code` 로 `skills-lock.json` 에서 복원한다(`.claude/skills/` 는 gitignore).
  다시 렌더: `node .claude/skills/archify/bin/archify.mjs finalize workflow <json> <html> --repo-root . --quality showcase`
  (이 머신은 Chromium 샌드박스가 막혀 browser-check 에 `--no-sandbox` 래퍼를 `ARCHIFY_CHROME` 으로 준다).
