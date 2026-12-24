"""``OrderManager(state_path=...)`` 재시작 복원(issue #53, 옵트인).

시나리오는 전부 ``PaperBroker`` 하나(= 거래소·계좌, 재시작해도 남는다) 위에서 매니저만 새로
만들어 재시작을 흉내 낸다. 장부는 journal 에서 ``PositionBook.load`` 로, 킬스위치는 새로 만든다
— 데몬이 재시작할 때와 같다.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime
from pathlib import Path

import pytest

from krx_quant_core.execution import oms_state
from krx_quant_core.execution.book import PositionBook
from krx_quant_core.execution.events import Holding, OrderStatus
from krx_quant_core.execution.guards import OrderGuard, OrderGuardConfig
from krx_quant_core.execution.oms import OrderManager
from krx_quant_core.execution.oms_state import kill_state_row
from krx_quant_core.execution.orders import OrderIntent, OrderResult
from krx_quant_core.execution.paper import PaperBroker
from krx_quant_core.risk.killswitch import KillSwitch, KillSwitchConfig

CODE = "005930"
D1 = datetime(2026, 9, 16, 9, 0, 0)
D1_LATER = datetime(2026, 9, 16, 10, 30, 0)
D2 = datetime(2026, 9, 17, 9, 0, 0)


class _Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


class _CountingBroker(PaperBroker):
    """제출·취소 호출을 센다 — 복원이 주문을 내지 않는지 본다."""

    def __init__(self, **kw) -> None:
        super().__init__(**kw)
        self.submits = 0
        self.cancels = 0

    def submit(self, intent: OrderIntent) -> OrderResult:
        self.submits += 1
        return super().submit(intent)

    def cancel(self, ord_no: str, intent: OrderIntent) -> OrderResult:
        self.cancels += 1
        return super().cancel(ord_no, intent)


def _om(
    broker: PaperBroker,
    tmp_path: Path,
    clock: _Clock,
    *,
    state: bool = True,
    kill: KillSwitch | None = None,
    kill_cfg: KillSwitchConfig | None = None,
    **kw,
) -> OrderManager:
    """재시작한 데몬처럼 만든다: journal 재생 장부 + 새 킬스위치 + (옵트인) 상태 파일."""
    guard = OrderGuard(OrderGuardConfig(max_qty=10, price_band_pct=0.03), clock=clock)
    book = PositionBook.load(tmp_path / "book.jsonl")
    return OrderManager(
        broker,
        guard=guard,
        book=book,
        kill=kill if kill is not None else KillSwitch(kill_cfg),
        clock=clock,
        order_log=tmp_path / "orders.jsonl",
        state_path=(tmp_path / "oms_state.json") if state else None,
        **kw,
    )


def _hold_ten(om: OrderManager, broker: PaperBroker, ts: datetime) -> None:
    assert om.buy(CODE, 10, 10_000, ref_price=10_000).status is OrderStatus.SUBMITTED
    broker.on_quote(CODE, ts, bid=9_990, ask=10_000)
    om.sync()
    assert om.book.position(CODE).qty == 10


def _fill_sells(om: OrderManager, broker: PaperBroker, ts: datetime, bid: int):
    broker.on_quote(CODE, ts, bid=bid, ask=bid + 10)
    return om.sync()


def _restore_rows(tmp_path: Path) -> list[dict]:
    rows = [json.loads(x) for x in (tmp_path / "orders.jsonl").read_text().splitlines()]
    return [r for r in rows if r.get("event") == "state_restore"]


# ── 완료 기준 1: 재시작 전 주문의 체결이 장부·킬에 들어간다 ────────────────────────────


@pytest.mark.parametrize("restore", [True, False])
def test_same_day_restart_routes_pre_restart_fills_to_book_and_kill(tmp_path, restore):
    clock = _Clock(D1)
    broker = PaperBroker()
    om1 = _om(broker, tmp_path, clock, state=restore)
    _hold_ten(om1, broker, D1)
    assert om1.sell(CODE, 10, 10_100).status is OrderStatus.SUBMITTED  # 걸려 있다
    sell_no = om1.own_orders.copy()

    clock.now = D1_LATER
    om2 = _om(broker, tmp_path, clock, state=restore)  # 재시작
    fills = _fill_sells(om2, broker, D1_LATER, bid=10_100)

    if restore:
        assert om2.restore_report.status == "restored"
        assert om2.own_orders == sell_no
        assert [f.side for f in fills] == ["sell"] and om2.foreign_fills == []
        assert om2.book.position(CODE) is None
        assert (om2.kill.wins, om2.kill.losses) == (1, 0)
    else:  # 지금 동작(옵트인 안 함): 재시작 전 주문의 체결은 남의 것으로 빠진다
        assert om2.restore_report is None
        assert fills == [] and len(om2.foreign_fills) == 1
        assert om2.book.position(CODE).qty == 10
        assert (om2.kill.wins, om2.kill.losses) == (0, 0)


# ── 완료 기준 2: exit_reserve_own_only 에서도 재시작 전 매도 잔량을 예약한다 ──────────


@pytest.mark.parametrize("restore", [True, False])
def test_restored_own_orders_reserve_pre_restart_sells_under_h5(tmp_path, restore):
    clock = _Clock(D1)
    broker = PaperBroker()
    om1 = _om(broker, tmp_path, clock, state=restore, exit_reserve_own_only=True)
    _hold_ten(om1, broker, D1)
    assert om1.sell(CODE, 6, 10_100).status is OrderStatus.SUBMITTED  # 6주 걸어 둠

    om2 = _om(broker, tmp_path, clock, state=restore, exit_reserve_own_only=True)
    mr = om2.sell(CODE, 10, 10_100)
    assert mr.status is OrderStatus.BLOCKED
    if restore:
        # 매니저가 막는다 — 같은 포지션을 두 번 청산 주문하지 않는다.
        assert mr.result.blocked_reason == "청산 수량이 보유 초과: 10 > 4"
        assert om2.sell(CODE, 4, 10_100).status is OrderStatus.SUBMITTED
    else:
        # 복원이 없으면 매니저는 내보내고(이중 청산 주문), 모의 브로커가 겨우 막는다.
        assert mr.result.blocked_reason == "paper: 보유 부족"


# ── 완료 기준 3: 킬은 같은 날 유지, 다음 거래일엔 재생하지 않는다 ─────────────────────


def _kill_by_one_loss(tmp_path: Path, clock: _Clock, broker: PaperBroker) -> OrderManager:
    om = _om(broker, tmp_path, clock, kill_cfg=KillSwitchConfig(max_consecutive_losses=1))
    _hold_ten(om, broker, clock.now)
    om.sell(CODE, 10, 9_000)
    _fill_sells(om, broker, clock.now, bid=9_000)
    assert om.kill.kill_reason == "consecutive_losses"
    return om


def test_kill_survives_same_day_restart(tmp_path):
    clock = _Clock(D1)
    broker = PaperBroker()
    _kill_by_one_loss(tmp_path, clock, broker)

    clock.now = D1_LATER
    om2 = _om(broker, tmp_path, clock, kill_cfg=KillSwitchConfig(max_consecutive_losses=1))
    assert om2.restore_report.kill == "restored"
    mr = om2.buy(CODE, 1, 10_000, ref_price=10_000)
    assert mr.status is OrderStatus.BLOCKED
    assert mr.result.blocked_reason == "kill:consecutive_losses"


def test_next_trading_day_does_not_replay_previous_state(tmp_path):
    clock = _Clock(D1)
    broker = PaperBroker()
    om1 = _kill_by_one_loss(tmp_path, clock, broker)
    assert om1.own_orders

    clock.now = D2
    om2 = _om(broker, tmp_path, clock, kill_cfg=KillSwitchConfig(max_consecutive_losses=1))
    rep = om2.restore_report
    assert rep.status == "stale" and rep.state_day == D1.date()
    assert om2.own_orders == set() and om2._open_realized == {}
    # 킬 상태는 그대로 넣고 날짜 규칙은 킬스위치에 맡긴다 — 다음 날 check 가 리셋한다.
    assert rep.kill == "restored"
    assert om2.buy(CODE, 1, 10_000, ref_price=10_000).status is OrderStatus.SUBMITTED
    assert om2.kill.killed is False and om2.kill.day == D2.date()


def test_future_dated_state_restores_no_order_numbers(tmp_path):
    clock = _Clock(D2)
    broker = PaperBroker()
    om1 = _om(broker, tmp_path, clock)
    _hold_ten(om1, broker, D2)
    clock.now = D1  # 시계 역행
    om2 = _om(broker, tmp_path, clock)
    assert om2.restore_report.status == "stale" and om2.own_orders == set()


def test_manual_kill_saved_explicitly_survives_restart(tmp_path):
    clock = _Clock(D1)
    broker = PaperBroker()
    om1 = _om(broker, tmp_path, clock)
    om1.kill.force_stop()  # 매니저 밖에서 고친 킬 — save_state 로 바로 남긴다
    assert om1.save_state() is True

    om2 = _om(broker, tmp_path, clock)
    assert om2.kill.kill_reason == "manual_stop"
    assert om2.buy(CODE, 1, 10_000, ref_price=10_000).result.blocked_reason == "kill:manual_stop"


# ── 완료 기준 4: 분할 청산 중 재시작해도 최종 record_trade 가 같다 ───────────────────


def _partial_exit_kill_state(tmp_path: Path, mode: str) -> dict:
    """10주 매수 → 4주 손절(9,000) → [재시작] → 6주 익절(10,100). 합계는 손실이다."""
    clock = _Clock(D1)
    broker = PaperBroker()
    om = _om(broker, tmp_path, clock, state=(mode == "restore"))
    _hold_ten(om, broker, D1)
    om.sell(CODE, 4, 9_000)
    _fill_sells(om, broker, D1, bid=9_000)
    assert om.book.position(CODE).qty == 6
    if mode != "none":
        clock.now = D1_LATER
        om = _om(broker, tmp_path, clock, state=(mode == "restore"))
    om.sell(CODE, 6, 10_100)
    _fill_sells(om, broker, D1_LATER, bid=10_100)
    assert om.book.position(CODE) is None
    return dict(kill_state_row(om.kill))


def test_partial_exit_across_restart_matches_uninterrupted_run(tmp_path):
    base = _partial_exit_kill_state(tmp_path / "a", "none")
    restored = _partial_exit_kill_state(tmp_path / "b", "restore")
    assert restored == base  # 손익(float 그대로)·승패·연속손절까지 같다
    assert (base["wins"], base["losses"], base["consecutive_losses"]) == (0, 1, 1)
    # 대조: 복원 없이 재시작하면 마지막 조각만 보고 이긴 거래로 센다(테스트가 무는지 확인).
    lost = _partial_exit_kill_state(tmp_path / "c", "restart_no_restore")
    assert (lost["wins"], lost["losses"]) == (1, 0)


# ── 완료 기준 5: 옵트인 안 하면 파일 I/O 도, 상태도 지금 그대로 ──────────────────────


def test_no_state_path_means_no_file_and_no_report(tmp_path):
    clock = _Clock(D1)
    broker = PaperBroker()
    om = _om(broker, tmp_path, clock, state=False)
    _hold_ten(om, broker, D1)
    om.sell(CODE, 10, 10_100)
    assert om.restore_report is None
    assert om.save_state() is True
    assert sorted(p.name for p in tmp_path.iterdir()) == ["book.jsonl", "orders.jsonl"]
    assert _restore_rows(tmp_path) == []


# ── 실패 안전: 없음·손상 ───────────────────────────────────────────────────────────


def test_missing_state_file_restores_nothing_and_says_so(tmp_path, caplog):
    clock = _Clock(D1)
    with caplog.at_level(logging.WARNING, logger="krx_quant_core.execution.oms"):
        om = _om(PaperBroker(), tmp_path, clock)
    assert om.restore_report.status == "missing"
    assert om.own_orders == set() and om.kill.day is None
    assert "missing" in caplog.text
    assert _restore_rows(tmp_path)[0]["status"] == "missing"
    assert not (tmp_path / "oms_state.json").exists()  # 생성만으로는 쓰지 않는다


def _valid_state(tmp_path: Path) -> dict:
    clock = _Clock(D1)
    broker = PaperBroker()
    om = _om(broker, tmp_path, clock, kill_cfg=KillSwitchConfig(max_consecutive_losses=1))
    _hold_ten(om, broker, D1)
    om.sell(CODE, 4, 9_000)
    _fill_sells(om, broker, D1, bid=9_000)
    om.kill.force_stop()
    om.save_state()
    return json.loads((tmp_path / "oms_state.json").read_text())


def _corruptions():
    def edit(**kw):
        def f(s):
            s = dict(s)
            for k, v in kw.items():
                if k.startswith("kill_"):
                    s["kill"] = {**s["kill"], k[5:]: v}
                else:
                    s[k] = v
            return json.dumps(s)

        return f

    return {
        "not_json": lambda s: '{"version": 1, "day": "2026-09-16", "own_or',
        "empty": lambda s: "",
        "wrong_version": edit(version=2),
        "extra_key": edit(note="x"),
        # own_orders 는 멀쩡해도 다른 값 하나가 깨지면 아무것도 되살리지 않는다(전부 아니면 전무).
        "nan_open_realized": lambda s: json.dumps({**s, "open_realized": {CODE: float("nan")}}),
        "bad_day": edit(day="2026-13-01"),
        "kill_reason_without_kill": edit(kill_killed=False),
        "negative_count": edit(kill_losses=-1),
        "bool_as_number": edit(kill_realized_krw=True),
        "order_not_str": edit(own_orders=[123]),
    }


@pytest.mark.parametrize("name", sorted(_corruptions()))
def test_corrupt_state_file_restores_nothing_and_never_blocks_exits(tmp_path, caplog, name):
    good = _valid_state(tmp_path / "seed")
    path = tmp_path / "oms_state.json"
    path.write_text(_corruptions()[name](good), encoding="utf-8")
    broker = _CountingBroker(holdings={CODE: Holding(CODE, 5, 10_000.0)})
    clock = _Clock(D1)

    with caplog.at_level(logging.ERROR, logger="krx_quant_core.execution.oms"):
        om = _om(broker, tmp_path, clock)

    rep = om.restore_report
    assert rep.status == "corrupt" and rep.error
    assert om.own_orders == set() and om._open_realized == {}
    assert om.kill.killed is False and om.kill.day is None  # 반쯤 복원된 킬 없음
    assert "restored NOTHING" in caplog.text
    # 증거는 옆으로 옮겨 두고, 다음 저장이 덮어쓰지 않는다.
    moved = list(tmp_path.glob("oms_state.json.corrupt-*"))
    assert len(moved) == 1 and not path.exists()
    assert _restore_rows(tmp_path)[0]["error"] == rep.error
    # 복원 실패가 청산을 막지 않는다.
    assert broker.submits == 0
    assert om.sell(CODE, 5, 10_000).status is OrderStatus.SUBMITTED
    assert path.exists()  # 새 상태부터 다시 저장한다


def test_restore_never_submits_or_cancels(tmp_path):
    clock = _Clock(D1)
    broker = _CountingBroker()
    om1 = _om(broker, tmp_path, clock)
    _hold_ten(om1, broker, D1)
    om1.sell(CODE, 10, 10_100)
    before = (broker.submits, broker.cancels)
    om2 = _om(broker, tmp_path, clock)
    assert om2.restore_report.restored
    assert (broker.submits, broker.cancels) == before
    assert len(broker.open_orders()) == 1


# ── 킬은 복원으로 풀리지 않는다 ────────────────────────────────────────────────────


def test_restore_never_relaxes_an_already_killed_switch(tmp_path):
    clock = _Clock(D1)
    broker = PaperBroker()
    om1 = _om(broker, tmp_path, clock)
    _hold_ten(om1, broker, D1)  # 저장된 킬: 킬 아님

    live = KillSwitch()
    live.check(D1.date())
    live.force_stop()  # 재시작한 데몬이 매니저를 만들기 전에 이미 수동 킬
    om2 = _om(broker, tmp_path, clock, kill=live)
    assert om2.restore_report.kill == "kept"
    assert live.killed and live.kill_reason == "manual_stop"


def test_restore_escalates_same_day_kill_onto_a_switch_with_history(tmp_path):
    clock = _Clock(D1)
    broker = PaperBroker()
    _kill_by_one_loss(tmp_path, clock, broker)

    live = KillSwitch()
    live.record_trade(100.0, on=D1.date())  # 기록이 있는 킬스위치 — 덮어쓰지 않는다
    om2 = _om(broker, tmp_path, clock, kill=live)
    assert om2.restore_report.kill == "escalated"
    assert live.killed and live.kill_reason == "consecutive_losses"
    assert (live.realized_krw, live.wins, live.losses) == (100.0, 1, 0)


def test_pristine_switch_that_already_observed_today_is_restored(tmp_path):
    clock = _Clock(D1)
    broker = PaperBroker()
    _kill_by_one_loss(tmp_path, clock, broker)
    live = KillSwitch()
    live.check(D1.date())  # 날짜만 관측 — 잃을 기록이 없다
    om2 = _om(broker, tmp_path, clock, kill=live)
    assert om2.restore_report.kill == "restored" and live.killed


# ── 저장: 원자적·바뀔 때만·실패해도 주문 경로는 계속 ─────────────────────────────────


def test_save_writes_only_when_state_changes(tmp_path, monkeypatch):
    clock = _Clock(D1)
    broker = PaperBroker()
    om = _om(broker, tmp_path, clock)
    writes: list[str] = []
    real = oms_state.write_atomic

    def spy(path, text):
        writes.append(text)
        real(path, text)

    monkeypatch.setattr("krx_quant_core.execution.oms.write_atomic", spy)
    om.buy(CODE, 1, 10_000, ref_price=10_000)
    n = len(writes)
    assert n == 1
    om.sync()
    om.sync()
    om.reconcile()
    assert len(writes) == n  # 바뀐 게 없으면 쓰지 않는다


def test_failed_save_keeps_previous_file_and_does_not_raise(tmp_path, monkeypatch, caplog):
    clock = _Clock(D1)
    broker = PaperBroker()
    om = _om(broker, tmp_path, clock)
    om.buy(CODE, 1, 10_000, ref_price=10_000)
    path = tmp_path / "oms_state.json"
    before = path.read_text()

    def boom(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(oms_state.os, "replace", boom)
    with caplog.at_level(logging.ERROR, logger="krx_quant_core.execution.oms"):
        mr = om.buy(CODE, 1, 10_000, ref_price=10_000)
    assert mr.status is OrderStatus.SUBMITTED  # 저장 실패가 주문 결과를 바꾸지 않는다
    assert "state save failed" in caplog.text
    assert path.read_text() == before
    assert [p.name for p in tmp_path.iterdir() if p.name.endswith(".tmp")] == []
    assert om.save_state() is False
    monkeypatch.undo()
    assert om.save_state() is True
    assert len(json.loads(path.read_text())["own_orders"]) == 2


def test_state_file_round_trips_floats_exactly(tmp_path):
    clock = _Clock(D1)
    broker = PaperBroker()
    om = _om(broker, tmp_path, clock)
    om._open_realized[CODE] = 0.1 + 0.2  # 반올림 흔적이 있는 값
    om.kill.record_realized(-1234.5678901234567, on=D1.date())
    om.save_state()
    om2 = _om(broker, tmp_path, clock)
    assert om2._open_realized == {CODE: 0.1 + 0.2}
    assert om2.kill.realized_krw == -1234.5678901234567


def test_write_atomic_leaves_no_partial_file(tmp_path, monkeypatch):
    path = tmp_path / "s.json"
    oms_state.write_atomic(path, "old")

    def boom(fd):
        raise OSError("fsync failed")

    monkeypatch.setattr(oms_state.os, "fsync", boom)
    with pytest.raises(OSError):
        oms_state.write_atomic(path, "new")
    assert path.read_text() == "old"
    assert os.listdir(tmp_path) == ["s.json"]


@pytest.mark.parametrize("already_checked", [True, False])
def test_nan_pnl_kill_survives_restart(tmp_path, already_checked):
    broker, clock = PaperBroker(), _Clock(D1)
    om = _om(broker, tmp_path, clock)
    om.own_orders.add("7")
    om.kill.realized_krw = float("nan")  # 소비 레포가 직접 놓는 경로
    if already_checked:
        assert om.buy(CODE, 1, 70_000, ref_price=70_000).status is OrderStatus.BLOCKED
    assert om.save_state()
    again = _om(broker, tmp_path, clock)
    assert again.own_orders == {"7"}
    result = again.buy(CODE, 1, 70_000, ref_price=70_000)
    assert result.result.blocked_reason == "kill:invalid_pnl"
