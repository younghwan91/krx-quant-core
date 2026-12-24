"""``scripts/kiwoom_query_smoke.py`` — 조회 전용 가드와 가리기를 고정한다(이슈 #54).

스모크는 실계좌에 붙는다. 주문 TR 이 한 번이라도 나가면 실주문이고, 가린 픽스처는 공개 레포에
커밋된다. 그래서 (1) 주문·정정·취소·토큰 폐기·허용 밖 TR 은 전송 함수에 닿기 전에 막히는지,
(2) 가린 결과에 원본 계좌·주문번호·종목코드·금액이 남지 않는지를 네트워크 없이 본다.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from krx_quant_core.execution.kiwoom_broker import _FILLED_QUERY_BODY
from krx_quant_core.execution.kiwoom_spec import (
    ACCOUNT_PATH,
    KIWOOM_BASE,
    KIWOOM_MOCK_BASE,
    ORDER_BODY_FIELDS,
    ORDER_PATH,
)

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "kiwoom_query_smoke.py"

# sdist 에는 scripts/ 가 없다 — 레포 체크아웃에서만 돈다.
pytestmark = pytest.mark.skipif(not SCRIPT.is_file(), reason="레포 체크아웃에서만")


@pytest.fixture(scope="module")
def smoke():
    spec = importlib.util.spec_from_file_location("kiwoom_query_smoke", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _Recorder:
    """가짜 전송 — 받은 요청을 적고 정해 둔 응답을 돌려준다."""

    def __init__(self, responses=None):
        self.calls: list[tuple[str, str | None, dict]] = []
        self.responses = responses or {}

    def __call__(self, url, headers, body):
        self.calls.append((url, headers.get("api-id"), dict(body)))
        if url.endswith("/oauth2/token"):
            return {"token": "TKN", "return_code": 0}, {}
        return self.responses.get(headers["api-id"], {"return_code": 0}), {"cont-yn": "N"}


# ---- 가드 ---------------------------------------------------------------------


@pytest.mark.parametrize("api_id", ["ka10075", "ka10076", "kt00018"])
def test_guard_allows_query_trs(smoke, api_id):
    smoke.assert_query_only(api_id, ACCOUNT_PATH)


def test_guard_allows_token_issue_only(smoke):
    smoke.assert_query_only(None, "/oauth2/token")
    with pytest.raises(smoke.OrderTRRefused):
        smoke.assert_query_only(None, "/oauth2/revoke")
    with pytest.raises(smoke.OrderTRRefused):
        smoke.assert_query_only(None, ACCOUNT_PATH)


@pytest.mark.parametrize("api_id", sorted(ORDER_BODY_FIELDS) + ["KT10000", " kt10001 ", "kt10006"])
@pytest.mark.parametrize("path", [ORDER_PATH, ACCOUNT_PATH])
def test_guard_refuses_every_order_tr(smoke, api_id, path):
    with pytest.raises(smoke.OrderTRRefused):
        smoke.assert_query_only(api_id, path)


@pytest.mark.parametrize(
    "path", [ORDER_PATH, ORDER_PATH + "/", "api/dostk/ordr", "/API/DOSTK/ORDR"]
)
def test_guard_refuses_order_path_even_with_query_id(smoke, path):
    # 조회 id 를 달고 주문 경로로 가는 실수도 막는다.
    with pytest.raises(smoke.OrderTRRefused):
        smoke.assert_query_only("ka10075", path)


@pytest.mark.parametrize("api_id", ["ka10001", "ka00001", "au10002", "kt00007", ""])
def test_guard_refuses_trs_outside_allowlist(smoke, api_id):
    with pytest.raises(smoke.OrderTRRefused):
        smoke.assert_query_only(api_id, ACCOUNT_PATH)


def test_guard_refuses_path_mismatch(smoke):
    with pytest.raises(smoke.OrderTRRefused):
        smoke.assert_query_only("ka10075", "/api/dostk/stkinfo")


def test_allowlist_has_no_order_tr(smoke):
    assert not set(smoke.QUERY_TRS) & set(ORDER_BODY_FIELDS)
    assert ORDER_PATH not in smoke.QUERY_TRS.values()


def test_post_never_reaches_transport_when_refused(smoke):
    rec = _Recorder()
    for api_id in ORDER_BODY_FIELDS:
        with pytest.raises(smoke.OrderTRRefused):
            smoke._post(KIWOOM_BASE, ORDER_PATH, api_id, {}, token="t", transport=rec)
    with pytest.raises(smoke.OrderTRRefused):
        smoke._post(KIWOOM_BASE, "/oauth2/revoke", None, {}, transport=rec)
    assert rec.calls == []


def test_post_refuses_non_kiwoom_base(smoke):
    rec = _Recorder()
    with pytest.raises(smoke.OrderTRRefused):
        smoke._post("https://evil.example", ACCOUNT_PATH, "ka10075", {}, transport=rec)
    assert rec.calls == []


def test_requests_pass_guard_and_match_broker_bodies(smoke):
    for _, api_id, _body in smoke.REQUESTS:
        smoke.assert_query_only(api_id, smoke.QUERY_TRS[api_id])
    bodies = {name: body for name, _, body in smoke.REQUESTS}
    # 스모크가 확인하는 바디는 KiwoomBroker 가 실제로 보내는 바디와 같아야 의미가 있다.
    assert bodies["ka10076_all"] == _FILLED_QUERY_BODY
    assert bodies["ka10075_all"] == {"all_stk_tp": "0", "trde_tp": "0", "stex_tp": "0"}
    assert bodies["kt00018_krx"] == {"qry_tp": "1", "dmst_stex_tp": "KRX"}


@pytest.mark.parametrize("base", [KIWOOM_BASE, KIWOOM_MOCK_BASE])
def test_run_sends_only_token_and_query_trs(smoke, base):
    rec = _Recorder()
    smoke.run(base=base, app_key="k", app_secret="s", transport=rec, pause=0)
    paths = {url.removeprefix(base) for url, _, _ in rec.calls}
    ids = {api_id for _, api_id, _ in rec.calls}
    assert paths == {"/oauth2/token", ACCOUNT_PATH}
    assert ids == {None, "ka10075", "ka10076", "kt00018"}
    assert not ids & set(ORDER_BODY_FIELDS)


def test_run_never_revokes_token(smoke, monkeypatch):
    rec = _Recorder()
    monkeypatch.delenv("KIWOOM_TOKEN_CACHE", raising=False)
    smoke.run(base=KIWOOM_BASE, app_key="k", app_secret="s", transport=rec, pause=0)
    assert not any("revoke" in url for url, _, _ in rec.calls)
    assert sum(url.endswith("/oauth2/token") for url, _, _ in rec.calls) == 1


# ---- 가리기 -------------------------------------------------------------------

_RAW = {
    "return_code": 0,
    "return_msg": "조회가 완료되었습니다",
    "tot_pur_amt": "000001234567",
    "acnt_evlt_remn_indv_tot": [
        {"stk_cd": "A039490", "stk_nm": "키움증권", "rmnd_qty": "000000000012",
         "pur_pric": "000000152300", "prft_rt": "-3.25", "crd_tp": "00"},
        {"stk_cd": "0155E0", "stk_nm": "해치텍", "rmnd_qty": "000000000000",
         "pur_pric": "+8,450", "prft_rt": "0.00", "crd_tp": "00"},
    ],
    "oso": [
        {"acnt_no": "5512345678", "ord_no": "0098765", "orig_ord_no": "0098765",
         "stk_cd": "039490_NX", "io_tp_nm": "-매도", "ord_qty": "7", "ord_pric": "152300"},
    ],
}


def test_mask_hides_ids_codes_names_and_amounts(smoke):
    masker = smoke.Masker()
    masked = masker.mask(_RAW)
    dumped = json.dumps(masked, ensure_ascii=False)
    for secret in ("5512345678", "98765", "039490", "키움증권", "해치텍", "1234567", "152300",
                   "8,450", "3.25"):
        assert secret not in dumped, secret
    assert smoke.find_leaks(masked, masker.secrets) == []


def test_mask_keeps_format_evidence(smoke):
    masked = smoke.mask_response(_RAW)
    rows = masked["acnt_evlt_remn_indv_tot"]
    oso = masked["oso"][0]
    # 형식(접두·접미·가운데 알파벳·자릿수·부호·소수점)과 0/비0 구분, 응답 코드·구분 텍스트는 남는다.
    assert masked["return_code"] == 0 and isinstance(masked["return_code"], int)
    assert masked["return_msg"] == _RAW["return_msg"]
    assert smoke.code_shape(rows[0]["stk_cd"]) == "A999999"
    assert smoke.code_shape(rows[1]["stk_cd"]) == "9999X9"
    assert smoke.code_shape(oso["stk_cd"]) == "999999_NX"
    assert rows[0]["rmnd_qty"] == "000000000001" and rows[1]["rmnd_qty"] == "000000000000"
    assert rows[0]["prft_rt"] == "-0.01" and rows[1]["pur_pric"] == "+0,001"
    assert rows[0]["crd_tp"] == "00"
    assert oso["io_tp_nm"] == "-매도"
    assert len(oso["acnt_no"]) == 10 and len(oso["ord_no"]) == 7


def test_mask_keeps_cross_references(smoke):
    masked = smoke.mask_response(_RAW)
    oso = masked["oso"][0]
    # 같은 원본 주문번호 → 같은 가짜 번호, 같은 종목 → 같은 가짜 코드(접두·접미만 다르다).
    assert oso["ord_no"] == oso["orig_ord_no"]
    assert oso["stk_cd"].split("_")[0] == masked["acnt_evlt_remn_indv_tot"][0]["stk_cd"][1:]


def test_find_leaks_catches_unmasked_value(smoke):
    masker = smoke.Masker()
    masker.mask(_RAW)
    assert smoke.find_leaks(_RAW, masker.secrets)  # 가리지 않은 원본이면 잡힌다


def test_code_shape(smoke):
    assert smoke.code_shape("A005930") == "A999999"
    assert smoke.code_shape("005930_NX") == "999999_NX"
    assert smoke.code_shape("0155E0") == "9999X9"
    assert smoke.code_shape(None) == ""


def test_parse_check_reports_codes_the_normalizer_changes(smoke, monkeypatch):
    rows = [
        {"ord_no": "1", "stk_cd": "A005930", "io_tp_nm": "+매수", "ord_qty": "1", "oso_qty": "1"},
        {"ord_no": "2", "stk_cd": "005930_NX", "io_tp_nm": "-매도", "ord_qty": "1", "oso_qty": "1"},
    ]
    responses = {"ka10075_all": {"oso": rows}, "ka10076_all": {"cntr": rows[:1]}}
    # 접미를 뗄 줄 모르는 정규화 — 결과가 6자라 길이 검사로는 안 보인다(AUDIT M5).
    monkeypatch.setattr(
        smoke, "normalize_code", lambda c: "".join(ch for ch in c if ch.isalnum())[-6:]
    )
    assert smoke.parse_check(responses)["code_mismatches"] == {"ka10075_all": {"999999_NX": 1}}
    monkeypatch.setattr(smoke, "normalize_code", lambda c: c.split("_")[0][-6:])
    assert smoke.parse_check(responses)["code_mismatches"] == {}


def test_code_mismatches_flags_unreadable_code(smoke):
    assert smoke.code_mismatches({"cntr": [{"stk_cd": "MASKED"}, {"stk_cd": ""}]}) == {"": 1}


def test_fixture_file_does_not_reveal_row_counts(smoke, monkeypatch, tmp_path):
    """보유 종목 수·당일 체결 건수도 개인 정보다 — 형식·매매구분마다 한 행만 저장한다."""
    holding = {"stk_nm": "가", "rmnd_qty": "3", "pur_pric": "1"}
    fill = {"ord_no": "0000001", "cntr_qty": "1"}
    masked = {
        "kt00018_krx": {"response": {"acnt_evlt_remn_indv_tot": [
            {**holding, "stk_cd": f"A{c}"} for c in ("005930", "000660", "0155E0")]}},
        "ka10076_all": {"response": {"cntr": [
            {**fill, "stk_cd": c, "io_tp_nm": s}
            for c, s in (("005930", "+매수"), ("000660", "+매수"), ("005930_NX", "-매도"))]}},
    }  # fmt: skip
    monkeypatch.setenv("KIWOOM_APP_KEY", "k")
    monkeypatch.setenv("KIWOOM_APP_SECRET", "s")
    monkeypatch.setattr(smoke, "run", lambda **_: (masked, {}, smoke.Masker()))
    assert smoke.main(["--out-dir", str(tmp_path), "--tag", "t"]) == 0
    doc = json.loads((tmp_path / "kiwoom_query_smoke_t.json").read_text(encoding="utf-8"))
    saved = doc["responses"]
    codes = [r["stk_cd"] for r in saved["kt00018_krx"]["response"]["acnt_evlt_remn_indv_tot"]]
    assert codes == ["A005930", "A0155E0"]
    assert [r["io_tp_nm"] for r in saved["ka10076_all"]["response"]["cntr"]] == ["+매수", "-매도"]
