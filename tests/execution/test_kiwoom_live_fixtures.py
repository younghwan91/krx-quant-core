"""실서버 조회 응답(가린 픽스처)으로 ``KiwoomBroker`` 파싱을 고정한다(이슈 #54).

픽스처 ``data/kiwoom_query_smoke_20261207.json`` 은 ``scripts/kiwoom_query_smoke.py`` 가 2026-12-07
02:56 KST 실서버(api.kiwoom.com)에서 조회 TR 만 불러 받은 응답을 가린 것이다. 계좌·주문번호·
종목코드·종목명·금액·수량은 형식만 남겼다(0 은 0, 0 아닌 값은 끝자리 1). 응답 코드·목록 키·필드명·
종목코드 형식(접두·접미)은 원본이다.

밤에 돌려서 ``ka10075``(미체결)·``ka10076``(체결)은 빈 목록이다 — 이 둘의 **행 필드**(매수/매도
판별, 체결 수량·단가)는 아직 실응답으로 확인되지 않았다. 여기서 고정하는 것은 실제로 본 것뿐이다.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from krx_quant_core.execution.kiwoom_broker import FILLED_ROWS_KEY, KiwoomBroker
from krx_quant_core.execution.kiwoom_spec import BALANCE_ROWS_KEY, UNFILLED_ROWS_KEY
from krx_quant_core.market.codes import is_valid_code

FIXTURE = Path(__file__).parent / "data" / "kiwoom_query_smoke_20261207.json"


@pytest.fixture(scope="module")
def doc():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _resp(doc, name):
    return doc["responses"][name]["response"]


def _broker(doc, *, fills_verified=False):
    api = SimpleNamespace(
        account=SimpleNamespace(
            evaluation_balance_detail=lambda **_: _resp(doc, "kt00018_krx"),
            unfilled_orders=lambda **_: _resp(doc, "ka10075_all"),
            filled_orders=lambda **_: _resp(doc, "ka10076_all"),
        )
    )
    return KiwoomBroker(api, dry_run=True, fills_verified=fills_verified)


def test_fixture_is_live_query_only(doc):
    assert doc["server"] == "live"
    assert {v["api_id"] for v in doc["responses"].values()} == {"kt00018", "ka10075", "ka10076"}
    for v in doc["responses"].values():
        resp = v["response"]
        assert resp["return_code"] == 0  # 실응답의 return_code 는 int 다
        assert isinstance(resp["return_code"], int)


def test_list_keys_match_spec_constants(doc):
    # 목록 키는 실응답에 있다(빈 목록이어도 키는 온다) — 상수가 맞다.
    assert BALANCE_ROWS_KEY in _resp(doc, "kt00018_krx")
    assert BALANCE_ROWS_KEY in _resp(doc, "kt00018_nxt")
    assert UNFILLED_ROWS_KEY in _resp(doc, "ka10075_all")
    assert FILLED_ROWS_KEY in _resp(doc, "ka10076_all")


@pytest.mark.parametrize("name", ["kt00018_krx", "kt00018_nxt"])
def test_kt00018_codes_have_letter_prefix_and_no_exchange_suffix(doc, name):
    # dmst_stex_tp 가 KRX 든 NXT 든 보유 종목코드는 "A" + 6자리다 — "_NX" 접미는 없었다.
    rows = _resp(doc, name)[BALANCE_ROWS_KEY]
    assert rows
    for row in rows:
        assert re.fullmatch(r"A[0-9A-Z]{6}", row["stk_cd"]), row["stk_cd"]
        assert "_" not in row["stk_cd"]


def test_holdings_parse_live_kt00018(doc):
    rows = _resp(doc, "kt00018_krx")[BALANCE_ROWS_KEY]
    holdings = _broker(doc).holdings()
    assert len(holdings) == len(rows)
    for code, h in holdings.items():
        assert is_valid_code(code) and h.code == code
        assert h.qty == 1  # 가린 값 "000000000000001"
        assert h.avg_price == 1.0
    assert set(holdings) == {row["stk_cd"][1:] for row in rows}


def test_open_orders_parse_live_ka10075_empty(doc):
    broker = _broker(doc)
    assert broker.open_orders() == []
    assert broker.skipped_rows == 0


def test_poll_fills_parse_live_ka10076_empty(doc):
    broker = _broker(doc, fills_verified=True)
    broker.prime()
    assert broker.poll_fills() == []
    assert broker.skipped_rows == 0


def test_fixture_has_no_unmasked_numbers():
    # 공개 레포 — 가린 값(0…0, 0…01)·TR id·가짜 종목코드·실행 시각 말고 숫자가 남으면 안 된다.
    text = FIXTURE.read_text(encoding="utf-8")
    allowed = {"00018", "10075", "10076", "005930", "000660", "035420", "005380"}
    doc = json.loads(text)
    stamp_digits = set(re.findall(r"[0-9]+", doc["run_at"]))
    for run in re.findall(r"[0-9]{2,}", text):
        assert re.fullmatch(r"0+1?", run) or run in allowed or run in stamp_digits, run
