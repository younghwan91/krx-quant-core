"""스키마 층 — 각 ``TypedDict`` 의 키 계약이 생산자가 실제로 내는 dict 와 같은지 대조한다.

``TypedDict`` 는 런타임에 아무것도 강제하지 않는다. 생산자가 키를 하나 더하거나 빼도 스키마는
조용히 낡는다 — 그래서 작은 입력으로 생산자를 **실제로 돌려** 나온 dict(파일에 쓰는 것은 파일에서
다시 읽은 줄)의 키를 ``__required_keys__``·``__optional_keys__`` 와 맞춘다.

:func:`_check` 규칙: 넘긴 모든 줄에 있는 키 = 필수 키, 어느 줄에든 있는 키 = 필수 ∪ 선택 키.
선택 키가 있는 스키마는 그 키가 실린 줄과 안 실린 줄을 함께 넘긴다. 파일을 ``sort_keys`` 로 쓰지
않는 생산자는 키 순서도 선언 순서와 같아야 한다(소비자가 순서를 볼 수 있어서).
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Mapping
from datetime import datetime
from typing import Any, get_args, get_type_hints

import numpy as np
import pandas as pd
import pytest

from krx_quant_core.backtest.crosssectional import rank_ic
from krx_quant_core.backtest.schemas import RankICRegime, RankICResult
from krx_quant_core.execution.book import PositionBook
from krx_quant_core.execution.events import Fill, Holding
from krx_quant_core.execution.guards import OrderGuard, OrderGuardConfig
from krx_quant_core.execution.oms import OrderManager
from krx_quant_core.execution.orders import (
    OrderIntent,
    OrderResult,
    cancel_body,
    modify_body,
)
from krx_quant_core.execution.paper import PaperBroker
from krx_quant_core.execution.schemas import (
    CancelBody,
    FailureLogRow,
    FillEventRow,
    FillJournalRow,
    KillStateRow,
    ModifyBody,
    OmsStateSnapshot,
    OrderBody,
    OrderLogLine,
    OrderLogRow,
    OrderRecord,
    PollFailedLogRow,
    StateRestoreLogRow,
)
from krx_quant_core.research.evolve.protocol import paired_diff, race, summarize
from krx_quant_core.research.evolve.schemas import PairedDiff, RaceLogRow, SeedSummary
from krx_quant_core.risk.factor_model import RiskModel, bias_statistic
from krx_quant_core.risk.killswitch import KillSwitch
from krx_quant_core.risk.schemas import BiasStatistic, VarianceDecomposition
from krx_quant_core.runtime import oos, runs
from krx_quant_core.runtime.gitstate import label_dir
from krx_quant_core.runtime.schemas import (
    DataSpecRow,
    FinalLock,
    OOSDefinition,
    PreregLock,
    RunEndRow,
    RunRecord,
    RunStartRow,
)
from krx_quant_core.stats.cv import Fold, fold_consistency, fold_selection_deltas, rdist
from krx_quant_core.stats.fragility import fragility_report, tail_removal, win_conditional
from krx_quant_core.stats.metrics import (
    paired_bootstrap,
    paired_date_bootstrap,
    regime_buckets,
    summarize_periods,
)
from krx_quant_core.stats.schemas import (
    DeflatedSharpeReport,
    FoldConsistency,
    FoldDeltaRow,
    FoldSelectionDeltas,
    FragilityReport,
    PairedBootstrapResult,
    PairedDateBootstrapResult,
    PeriodSummary,
    RDist,
    RegimeBucket,
    TailRemoval,
    THaircut,
    TrialRow,
    WinConditional,
)
from krx_quant_core.stats.sharpe import deflated_sharpe_from_sample, t_haircut
from krx_quant_core.stats.trials import read_trials, record_trial

CODE = "005930"
T0 = datetime(2026, 9, 16, 9, 0, 0)


def _check(td: Any, *rows: Mapping[str, Any], ordered: bool = True) -> None:
    """``rows`` 가 함께 ``td`` 의 키 계약을 정확히 덮는지 본다(모듈 docstring 의 규칙)."""
    assert rows, "대조할 줄이 없다"
    seen = [set(r) for r in rows]
    required = set(td.__required_keys__)
    optional = set(td.__optional_keys__)
    assert set.intersection(*seen) == required, f"{td.__name__} 필수 키 불일치"
    assert set.union(*seen) == required | optional, f"{td.__name__} 전체 키 불일치"
    if ordered:
        declared = list(td.__annotations__)
        for r in rows:
            assert list(r) == [k for k in declared if k in r], f"{td.__name__} 키 순서 불일치"


def _literal_values(td: Any, key: str) -> tuple[Any, ...]:
    return get_args(get_type_hints(td)[key])


def _jsonl(path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


# ── execution: 주문 바디 ─────────────────────────────────────────────────────────


def test_order_bodies_match_schemas():
    intent = OrderIntent(side="buy", code=CODE, qty=3, price=10_000)
    _check(OrderBody, intent.body())
    _check(CancelBody, cancel_body("0001", CODE, 3), intent.cancel_body("0001"))
    _check(
        ModifyBody,
        modify_body("0001", CODE, 3, 10_000),
        modify_body("0001", CODE, 3, 10_000, cond_price=9_900),
    )


def test_order_record_matches_schema():
    intent = OrderIntent(side="buy", code=CODE, qty=1, price=10_000)
    ok = OrderResult(intent=intent, dry_run=False, submitted=True, ord_no="1", return_code=0)
    rejected = OrderResult(
        intent=intent, dry_run=False, submitted=True, return_code=1, return_msg="거부"
    )
    _check(OrderRecord, ok.to_record(ts=T0), rejected.to_record(ts=T0))


# ── execution: order_log JSONL ──────────────────────────────────────────────────


class _Clock:
    def __call__(self) -> datetime:
        return T0


def _oms(
    broker: PaperBroker, log, book: PositionBook | None = None, **kw: Any
) -> OrderManager:
    """``tests/execution/test_oms.py`` 와 같은 가드 설정·고정 시계로 만든 매니저."""
    clock = _Clock()
    guard = OrderGuard(OrderGuardConfig(max_qty=10, price_band_pct=0.03), clock=clock)
    book = book if book is not None else PositionBook()
    return OrderManager(broker, guard=guard, book=book, clock=clock, order_log=log, **kw)


class _IOFailBook(PositionBook):
    """journal 쓰기 실패처럼 ``ValueError`` 가 아닌 예외를 내는 장부."""

    def apply(self, fill: Fill) -> float:
        raise OSError("disk full")


class _ForeignBroker(PaperBroker):
    """같은 계좌의 남의 체결을 한 번 섞어 내미는 브로커."""

    def __init__(self, extra: list[Fill], **kw: Any) -> None:
        super().__init__(**kw)
        self.extra = extra

    def poll_fills(self) -> list[Fill]:
        out = self.extra + super().poll_fills()
        self.extra = []
        return out


class _HoldingsFailBroker(PaperBroker):
    def holdings(self):
        raise ConnectionError("down")


class _OpenOrdersFailBroker(PaperBroker):
    def open_orders(self):
        raise ConnectionError("down")


class _PollFailBroker(PaperBroker):
    def poll_fills(self):
        raise ConnectionError("down")


def test_order_log_lines_match_schemas(tmp_path):
    log = tmp_path / "orders.jsonl"

    # 주문 줄: 제출(return_msg 없음) + 없는 주문 취소(PaperBroker 가 return_msg 를 단다)
    foreign = Fill("0000777", "000660", "buy", 3, 50_000, T0)
    broker = _ForeignBroker([foreign], holdings={CODE: Holding(CODE, 5, 10_000.0)})
    om = _oms(broker, log)
    om.buy("000660", 1, 10_000, ref_price=10_000)
    om.cancel("NOPE", OrderIntent(side="buy", code=CODE, qty=1, price=10_000))
    # 체결 줄: 브로커 보유로 낸 청산 → 장부가 거부(unmatched) + 남의 체결(foreign)
    om.sell(CODE, 5, 9_000)
    broker.on_quote(CODE, T0, bid=9_000, ask=9_010)
    om.sync()
    # 조회 실패 줄
    _oms(_HoldingsFailBroker(holdings={CODE: Holding(CODE, 5, 10_000.0)}), log).sell(
        CODE, 5, 10_000
    )
    _oms(_OpenOrdersFailBroker(holdings={CODE: Holding(CODE, 5, 10_000.0)}), log).sell(
        CODE, 5, 10_000
    )
    _oms(_PollFailBroker(), log).sync()
    # 장부 반영 중 ValueError 아닌 예외 줄(book_apply_failed)
    io_broker = PaperBroker()
    io_om = _oms(io_broker, log, book=_IOFailBook())
    io_om.buy(CODE, 1, 10_000, ref_price=10_000)
    io_broker.on_quote(CODE, T0, bid=9_990, ask=10_000)
    io_om.sync()
    # 재시작 복원 줄(옵트인 state_path): 없음 → 저장 → 복원, 그리고 손상(error 실림)
    state = tmp_path / "oms_state.json"
    st_om = _oms(PaperBroker(), log, state_path=state, kill=KillSwitch())
    st_om.buy(CODE, 1, 10_000, ref_price=10_000)
    _oms(PaperBroker(), log, state_path=state, kill=KillSwitch())
    bad = tmp_path / "bad_state.json"
    bad.write_text("{", encoding="utf-8")
    _oms(PaperBroker(), log, state_path=bad)

    rows = _jsonl(log)
    orders = [r for r in rows if "event" not in r]
    by_event: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        if "event" in r:
            by_event.setdefault(r["event"], []).append(r)

    assert any("return_msg" in r for r in orders) and any("return_msg" not in r for r in orders)
    _check(OrderLogRow, *orders)
    _check(
        FillEventRow,
        *by_event["foreign_fill"],
        *by_event["unmatched_fill"],
        *by_event["book_apply_failed"],
    )
    _check(FailureLogRow, *by_event["holdings_failed"], *by_event["open_orders_failed"])
    _check(PollFailedLogRow, *by_event["poll_fills_failed"])
    assert [r["status"] for r in by_event["state_restore"]] == ["missing", "restored", "corrupt"]
    _check(StateRestoreLogRow, *by_event["state_restore"])

    # 이벤트 이름도 스키마의 Literal 과 같아야 한다 — 새 이벤트를 내면 스키마에 먼저 적는다.
    assert set(_literal_values(FillEventRow, "event")) == {
        "foreign_fill",
        "unmatched_fill",
        "book_apply_failed",
    }
    assert set(_literal_values(FailureLogRow, "event")) == {"holdings_failed", "open_orders_failed"}
    assert set(_literal_values(PollFailedLogRow, "event")) == {"poll_fills_failed"}
    assert set(_literal_values(StateRestoreLogRow, "event")) == {"state_restore"}
    assert set(by_event) == {
        *_literal_values(FillEventRow, "event"),
        *_literal_values(FailureLogRow, "event"),
        *_literal_values(PollFailedLogRow, "event"),
        *_literal_values(StateRestoreLogRow, "event"),
    }
    assert set(get_args(OrderLogLine)) == {
        OrderLogRow,
        FillEventRow,
        FailureLogRow,
        PollFailedLogRow,
        StateRestoreLogRow,
    }


def test_oms_state_file_matches_schema(tmp_path):
    """재시작 복원의 정본 — 상태 파일 키가 바뀌면 여기서 막는다(바꾸면 STATE_VERSION 도)."""
    state = tmp_path / "oms_state.json"
    broker = PaperBroker()
    om = _oms(broker, None, state_path=state, kill=KillSwitch())
    om.buy(CODE, 2, 10_000, ref_price=10_000)
    broker.on_quote(CODE, T0, bid=9_990, ask=10_000)
    om.sync()
    om.sell(CODE, 1, 9_990)
    broker.on_quote(CODE, T0, bid=9_990, ask=10_000)
    om.sync()  # 분할 청산 1조각 → open_realized 에 값이 실린다
    snap = json.loads(state.read_text(encoding="utf-8"))
    _check(OmsStateSnapshot, snap)
    _check(KillStateRow, snap["kill"])
    assert snap["version"] == 1 and snap["day"] == "2026-09-16"
    assert snap["own_orders"] == ["P000001", "P000002"] and list(snap["open_realized"]) == [CODE]
    # 킬스위치가 없으면 kill 은 null(키는 남는다).
    bare = tmp_path / "bare.json"
    _oms(PaperBroker(), None, state_path=bare).buy(CODE, 1, 10_000, ref_price=10_000)
    bare_snap = json.loads(bare.read_text(encoding="utf-8"))
    _check(OmsStateSnapshot, bare_snap)
    assert bare_snap["kill"] is None


def test_position_book_journal_matches_schema(tmp_path):
    journal = tmp_path / "book.jsonl"
    book = PositionBook(journal=journal)
    book.apply(Fill("P000001", CODE, "buy", 2, 10_000, T0))
    book.apply(Fill("P000002", CODE, "sell", 1, 10_100, T0))
    _check(FillJournalRow, *_jsonl(journal))


# ── stats ───────────────────────────────────────────────────────────────────────


def test_trials_ledger_row_matches_schema(tmp_path):
    record_trial("a", {"window": 8}, logs_dir=tmp_path)
    record_trial("a", {"window": 9}, logs_dir=tmp_path, note="메모")
    # 원장은 sort_keys=True 로 쓴다 — 순서는 보지 않는다.
    _check(TrialRow, *read_trials("a", logs_dir=tmp_path), ordered=False)


def test_sharpe_reports_match_schemas():
    rng = np.random.default_rng(0)
    rep = deflated_sharpe_from_sample(rng.normal(0.1, 1.0, 200), 10)
    _check(DeflatedSharpeReport, rep)
    _check(THaircut, rep["t_haircut"], t_haircut(5))
    _check(DeflatedSharpeReport, deflated_sharpe_from_sample(np.array([0.5]), 10))


def test_metrics_outputs_match_schemas():
    empty = summarize_periods(pd.DataFrame(columns=["net", "turnover"]), 20)
    full = summarize_periods(
        pd.DataFrame({"net": [0.01, -0.02, 0.03], "turnover": [0.5, 0.4, 0.6]}), 20
    )
    _check(PeriodSummary, empty, full)

    idx = pd.date_range("2026-01-01", periods=8)
    buckets = regime_buckets(pd.Series(np.arange(8.0) - 3.0, index=idx), n=4)
    assert len(buckets) == 4
    _check(RegimeBucket, *buckets)

    rng = np.random.default_rng(1)
    a = pd.Series(rng.normal(0.01, 0.05, 24))
    b = pd.Series(rng.normal(0.0, 0.05, 24))
    _check(
        PairedBootstrapResult,
        paired_bootstrap(a, b, block=3, n_boot=50),
        paired_bootstrap(a.iloc[:2], b.iloc[:2], block=3, n_boot=50),  # 표본 부족 분기
    )

    dates = pd.date_range("2026-01-01", periods=10).strftime("%Y-%m-%d")
    da = pd.DataFrame({"date": dates, "mean_excess": rng.normal(0.0, 0.01, 10)})
    db = pd.DataFrame({"date": dates, "mean_excess": rng.normal(0.0, 0.01, 10)})
    _check(PairedDateBootstrapResult, paired_date_bootstrap(da, db, n_boot=50))


def test_fragility_outputs_match_schemas():
    R = np.array([-1.0, -1.0, 0.5, 2.0, 4.0, -0.5, 1.0, 6.0])
    rep = fragility_report(R)
    _check(FragilityReport, rep)
    _check(TailRemoval, rep["tail_removal"], tail_removal(R, k=2))
    _check(WinConditional, rep["win_conditional"], win_conditional(np.array([])))


def test_cv_outputs_match_schemas():
    _check(RDist, rdist(np.array([-1.0, 0.5, 3.5])), rdist(np.array([])))

    fold = Fold("2019-01-01", "2022-01-01", "2022-01-01", "2023-01-01")
    entry = np.array(["2019-06-01"] * 40 + ["2022-06-01"] * 20)
    feature = np.concatenate([np.linspace(0.0, 1.0, 40), np.linspace(0.0, 1.0, 20)])
    value = np.concatenate([np.full(40, 0.1), np.full(20, 0.2)])
    _check(
        FoldConsistency,
        fold_consistency(entry, feature, value, [fold], 0.5, min_train=10, min_sel=1),
        fold_consistency(entry, feature, value, [fold], 0.5, min_train=999),
    )
    deltas = [
        fold_selection_deltas(entry, feature, value, [fold], 0.5, min_train=10, min_sel=1),
        fold_selection_deltas(entry, feature, value, [fold], 0.5, min_train=10, min_sel=999),
        fold_selection_deltas(entry, feature, value, [fold], 0.5, min_train=999),
    ]
    _check(FoldSelectionDeltas, *deltas)
    _check(FoldDeltaRow, *(r for d in deltas for r in d["rows"]))


# ── runtime: RUNS.jsonl · OOS 잠금 파일 ───────────────────────────────────────────


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """``tests/runtime/test_runs.py`` 와 같은 준비 — simnode 로 보이는 커밋된 git 레포."""
    monkeypatch.delenv("KQC_RUNS_ROOT", raising=False)
    monkeypatch.delenv("KR_QUANT_DB", raising=False)
    monkeypatch.setattr("krx_quant_core.runtime.host.socket.gethostname", lambda: "simnode")
    g = ["git", "-C", str(tmp_path), "-c", "core.hooksPath=/dev/null"]
    subprocess.run([*g, "init", "-q"], check=True)
    subprocess.run([*g, "config", "user.email", "t@example.com"], check=True)
    subprocess.run([*g, "config", "user.name", "t"], check=True)
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run([*g, "add", "a.py"], check=True)
    subprocess.run([*g, "commit", "-qm", "init"], check=True)
    return tmp_path


def test_runs_ledger_rows_match_schemas(repo):
    data = runs.DataSpec("2026-08-24", "2026-09-07", "train")
    with runs.start_run("a", {"thr": 0.7}, repo_root=repo, data=data, seed=7) as run:
        run.log_result({"mean_bp": -3.1})
    with runs.start_run("a", {"thr": 0.8}, repo_root=repo):
        pass
    rows = _jsonl(label_dir(repo, "a") / "RUNS.jsonl")
    starts = [r for r in rows if r["event"] == "start"]
    ends = [r for r in rows if r["event"] == "end"]
    # RUNS.jsonl 은 sort_keys=True — 순서는 보지 않는다.
    _check(RunStartRow, *starts, ordered=False)
    _check(RunEndRow, *ends, ordered=False)
    _check(DataSpecRow, starts[0]["data"], ordered=False)  # 안쪽 dict 도 정렬돼 있다
    assert starts[1]["data"] is None
    assert {r["status"] for r in ends} <= set(_literal_values(RunEndRow, "status"))

    # read_runs: 끝난 실행은 모든 키, end 행이 없는 실행은 status=None 과 시작 쪽 키만.
    orphan = {**starts[0], "run_id": "orphan000000"}
    with (label_dir(repo, "a") / "RUNS.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(orphan, sort_keys=True) + "\n")
    records = runs.read_runs("a", repo_root=repo)
    done, pending = records[0], records[-1]
    assert RunRecord.__required_keys__ == {"status"}
    assert set(done) == set(RunRecord.__required_keys__) | set(RunRecord.__optional_keys__)
    assert pending["status"] is None
    end_only = {"error", "duration_s", "result", "ended_at"}
    assert set(pending) == set(done) - end_only


def test_oos_lock_files_match_schemas(tmp_path, monkeypatch):
    monkeypatch.delenv("KQC_RUNS_ROOT", raising=False)
    oos.define_oos("a", "2026-09-08", "2026-09-15", repo_root=tmp_path)
    _check(OOSDefinition, oos.read_oos("a", repo_root=tmp_path), ordered=False)

    doc = tmp_path / "prereg.md"
    doc.write_text("임계값 0.7\n", encoding="utf-8")
    oos.lock_prereg("a", doc, repo_root=tmp_path)
    oos.check("a", "2026-09-08", "2026-09-15", repo_root=tmp_path, final=True, run_id="r1")
    d = label_dir(tmp_path, "a")
    _check(PreregLock, json.loads((d / "PREREG.lock").read_text(encoding="utf-8")), ordered=False)
    _check(FinalLock, json.loads((d / "FINAL.lock").read_text(encoding="utf-8")), ordered=False)


# ── research.evolve ─────────────────────────────────────────────────────────────


def test_evolve_protocol_outputs_match_schemas():
    _check(SeedSummary, summarize([1.0, 2.0, 4.0]), summarize([]))
    _check(PairedDiff, paired_diff({0: 1.0, 1: 2.0}, {0: 0.5, 1: 1.0}), paired_diff({}, {}))

    def run(c: str, off: int) -> float:
        return (1.0 if c == "a" else 0.0) + 0.1 * off

    res = race(["a", "b"], [0, 1, 2], run=run, min_sets=2, k=3.0)
    assert res.log, "레이싱 로그가 비었다 — 탈락 검사가 한 번은 돌아야 한다"
    _check(RaceLogRow, *res.log)


# ── risk ────────────────────────────────────────────────────────────────────────


def test_factor_model_outputs_match_schemas():
    model = RiskModel(
        codes=np.arange(3),
        names=["market", "size"],
        X=np.array([[1.0, 0.5], [1.0, -0.2], [1.0, 0.1]]),
        F=np.eye(2) * 1e-4,
        D=np.full(3, 1e-4),
    )
    _check(VarianceDecomposition, model.decompose(np.array([0.5, 0.3, 0.2])))

    rng = np.random.default_rng(2)
    _check(
        BiasStatistic,
        bias_statistic(np.full(10, 0.01), rng.normal(0.0, 0.01, 10)),
        bias_statistic(np.zeros(5), np.ones(5)),  # 유효 관측 없음 → NaN 분기
    )


# ── backtest ────────────────────────────────────────────────────────────────────


def test_rank_ic_matches_schema():
    rng = np.random.default_rng(3)
    n_codes, n_dates = 25, 12
    close = 10_000.0 * np.exp(np.cumsum(rng.normal(0.0, 0.02, (n_codes, n_dates)), axis=1))
    signal = rng.normal(size=(n_codes, n_dates))
    dates = [f"2026-01-{d:02d}" for d in range(1, n_dates + 1)]
    kw = dict(horizon=1, adv_floor=0.0, adv_window=2, start_index=0, n_regimes=2)
    trade_value = np.zeros_like(close)
    plain = rank_ic(close, trade_value, signal, dates, **kw)
    series = rank_ic(close, trade_value, signal, dates, return_series=True, **kw)
    _check(RankICResult, plain, series)
    assert plain["regimes"], "국면 분해가 비었다"
    _check(RankICRegime, *plain["regimes"])
