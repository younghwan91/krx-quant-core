"""키움 **조회 전용** 실서버 스모크 — ``ka10075``·``ka10076``·``kt00018`` 응답 형식을 확인한다.

이슈 #54. ``KiwoomBroker`` 의 체결·미체결·잔고 파싱과 ``normalize_code`` 의 거래소 접미 처리는
실서버 응답으로 확인하기 전에는 실매매 코드에 넣지 않는다(AGENTS.md "브로커 API 가설" 규칙).
이 스크립트는 그 확인만 한다.

안전 장치(바꾸지 않는다)
======================

* **주문 TR 을 부르지 않는다.** 모든 HTTP POST 는 :func:`_post` 한 곳을 지나고, 그 앞에서
  :func:`assert_query_only` 가 허용 목록(:data:`QUERY_TRS`) 밖의 api-id, 주문 경로
  (:data:`~krx_quant_core.execution.kiwoom_spec.ORDER_PATH`), 주문 TR(``kt10000``~``kt10003``),
  토큰 폐기 경로를 :class:`OrderTRRefused` 로 막는다. 테스트
  ``tests/test_kiwoom_query_smoke.py`` 가 이 가드를 고정한다.
* **토큰을 폐기하지 않는다.** 발급만 한다(``/oauth2/token``). 키움은 유효기간 안에 다시 발급해도
  **같은 토큰**을 주고 기존 토큰도 계속 유효하다(kiwoom-client 0.2.1 CHANGELOG 2026-08-15
  실서버 확인, :mod:`krx_quant_core.execution.kiwoom_spec` 2026-09-13 재확인) — 그래서 같은
  앱키로 도는 데몬의 토큰을 죽이지 않는다. ``KIWOOM_TOKEN_CACHE`` 가 있으면 kiwoom-client
  토큰 캐시를 다시 쓴다.
* **원본 응답을 디스크에 쓰지 않는다.** 메모리에서 :func:`mask_response` 로 가린 뒤에만 저장하고,
  저장 전에 원본의 계좌번호·주문번호·종목코드·종목명·금액이 가린 JSON 에 남았는지
  :func:`find_leaks` 로 다시 본다. 하나라도 남으면 쓰지 않는다.
* 시크릿은 환경 변수로만 읽고 찍지 않는다.

쓰는 법::

    set -a; . ~/git/quant-airflow/.env; set +a
    uv run python scripts/kiwoom_query_smoke.py                  # 요약만 출력
    uv run python scripts/kiwoom_query_smoke.py --out-dir tests/execution/data   # 가린 픽스처 저장

장중에 돌리면 ``ka10076``(당일 체결)·``ka10075``(미체결)에 행이 생겨 매수/매도 판별 필드와
NXT 접미 형식까지 확인할 수 있다. 밤에는 둘 다 빈 목록일 수 있다.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.request
from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from krx_quant_core.execution.kiwoom_broker import _FILLED_QUERY_BODY, KiwoomBroker
from krx_quant_core.execution.kiwoom_spec import (
    ACCOUNT_PATH,
    BALANCE_API_ID,
    KIWOOM_BASE,
    KIWOOM_MOCK_BASE,
    ORDER_BODY_FIELDS,
    ORDER_PATH,
    UNFILLED_API_ID,
)
from krx_quant_core.market import normalize_code

#: 체결요청 TR. ``kiwoom_broker`` 는 이 id 를 상수로 두지 않는다(``account.filled_orders``).
FILLED_API_ID = "ka10076"

#: 부를 수 있는 TR 전부 — api-id → 경로. 여기 없는 id 는 :func:`assert_query_only` 가 막는다.
QUERY_TRS: Mapping[str, str] = {
    UNFILLED_API_ID: ACCOUNT_PATH,
    FILLED_API_ID: ACCOUNT_PATH,
    BALANCE_API_ID: ACCOUNT_PATH,
}

#: 토큰 발급 경로. 폐기(``/oauth2/revoke``)는 어떤 경우에도 부르지 않는다.
TOKEN_PATH = "/oauth2/token"

#: 스모크가 보내는 요청 — ``KiwoomBroker`` 가 실제로 보내는 바디와 같게 둔다(이름, api-id, 바디).
#: ``kt00018`` 의 ``NXT`` 변형은 보유 종목코드에 NXT 접미가 붙는지 보려고 더한 것이다.
REQUESTS: tuple[tuple[str, str, dict[str, str]], ...] = (
    ("kt00018_krx", BALANCE_API_ID, {"qry_tp": "1", "dmst_stex_tp": "KRX"}),
    ("kt00018_nxt", BALANCE_API_ID, {"qry_tp": "1", "dmst_stex_tp": "NXT"}),
    ("ka10075_all", UNFILLED_API_ID, {"all_stk_tp": "0", "trde_tp": "0", "stex_tp": "0"}),
    ("ka10076_all", FILLED_API_ID, dict(_FILLED_QUERY_BODY)),
)


class OrderTRRefused(RuntimeError):
    """조회 전용 스모크가 주문·정정·취소·토큰 폐기 또는 허용 밖 TR 을 부르려 했다."""


def assert_query_only(api_id: str | None, path: str) -> None:
    """``(api_id, path)`` 가 조회 허용 목록 안인지 본다. 아니면 :class:`OrderTRRefused`.

    토큰 발급은 ``api_id=None, path=TOKEN_PATH`` 로 부른다. 그 밖의 경로는 모두 api-id 가
    :data:`QUERY_TRS` 에 있고 경로까지 표와 같아야 한다.

    Args:
        api_id: 키움 api-id 헤더 값. 토큰 발급이면 None.
        path: POST 할 경로(베이스 URL 뒤).

    Raises:
        OrderTRRefused: 주문 TR·주문 경로·토큰 폐기·허용 밖 TR·경로 불일치일 때.
    """
    norm_path = "/" + path.strip().lstrip("/").rstrip("/").lower()
    norm_id = (api_id or "").strip().lower()
    if norm_id in ORDER_BODY_FIELDS or norm_id.startswith("kt1"):
        raise OrderTRRefused(f"주문 TR 은 조회 스모크에서 부르지 않는다: {api_id!r}")
    if norm_path.startswith(ORDER_PATH.lower()):
        raise OrderTRRefused(f"주문 경로는 조회 스모크에서 부르지 않는다: {path!r}")
    if "revoke" in norm_path:
        raise OrderTRRefused("토큰 폐기는 부르지 않는다 — 같은 앱키의 데몬 세션이 죽는다")
    if api_id is None:
        if norm_path != TOKEN_PATH:
            raise OrderTRRefused(f"api-id 없는 요청은 토큰 발급만 허용한다: {path!r}")
        return
    allowed = QUERY_TRS.get(norm_id)
    if allowed is None:
        raise OrderTRRefused(f"조회 허용 목록 밖 TR: {api_id!r} (허용: {sorted(QUERY_TRS)})")
    if norm_path != allowed:
        raise OrderTRRefused(f"{api_id} 의 경로는 {allowed} 여야 한다: {path!r}")


Transport = Callable[[str, dict[str, str], dict[str, Any]], tuple[dict[str, Any], dict[str, str]]]


def _urllib_transport(
    url: str, headers: dict[str, str], body: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, str]]:
    """표준 라이브러리 POST. (응답 JSON, 소문자 응답 헤더) 를 돌려준다."""
    req = urllib.request.Request(
        url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST"
    )
    with urllib.request.urlopen(req, timeout=30) as resp:  # _post 가 키움 베이스만 허용한다
        payload = json.loads(resp.read().decode("utf-8"))
        return payload, {k.lower(): v for k, v in resp.headers.items()}


def _post(
    base: str,
    path: str,
    api_id: str | None,
    body: dict[str, Any],
    *,
    token: str | None = None,
    transport: Transport = _urllib_transport,
) -> tuple[dict[str, Any], dict[str, str]]:
    """**모든** POST 가 지나는 한 곳. 보내기 전에 :func:`assert_query_only` 를 부른다.

    Args:
        base: 베이스 URL(:data:`KIWOOM_BASE`·:data:`KIWOOM_MOCK_BASE`).
        path: 경로.
        api_id: api-id 헤더. 토큰 발급이면 None.
        body: JSON 바디.
        token: 접근 토큰(조회 TR).
        transport: 실제 전송 함수(테스트가 가짜로 바꾼다).

    Returns:
        (응답 JSON, 소문자 응답 헤더).
    """
    assert_query_only(api_id, path)
    if base.rstrip("/") not in (KIWOOM_BASE, KIWOOM_MOCK_BASE):
        raise OrderTRRefused(f"키움 베이스 URL 이 아니다: {base!r}")
    headers = {"Content-Type": "application/json;charset=UTF-8"}
    if api_id is not None:
        headers.update({"api-id": api_id, "cont-yn": "N", "next-key": ""})
    if token is not None:
        headers["authorization"] = f"Bearer {token}"
    return transport(base.rstrip("/") + path, headers, body)


def _issue_token(base: str, app_key: str, app_secret: str, transport: Transport) -> str:
    """토큰을 발급(또는 kiwoom-client 토큰 캐시에서 재사용)한다. 폐기는 하지 않는다."""
    cache = os.environ.get("KIWOOM_TOKEN_CACHE")
    if cache:
        from kiwoom_client import _token_file  # 같은 캐시 파일을 쓰는 데몬과 토큰을 나눈다

        found = _token_file.load(Path(cache).expanduser(), _token_file.entry_id(base, app_key))
        if found is not None and found[1] - time.time() > 120:
            return found[0]
    data, _ = _post(
        base,
        TOKEN_PATH,
        None,
        {"grant_type": "client_credentials", "appkey": app_key, "secretkey": app_secret},
        transport=transport,
    )
    token = data.get("token") or data.get("access_token")
    if not token:
        raise RuntimeError(
            f"토큰 발급 실패: return_code={data.get('return_code')!r} "
            f"return_msg={data.get('return_msg')!r}"
        )
    return str(token)


# ----- 가리기 --------------------------------------------------------------------

#: 식별자 — 같은 원본 값은 같은 가짜 값(길이 유지)으로 바꿔 TR 사이 연결(주문번호)을 남긴다.
ID_KEYS = frozenset(
    {"acnt_no", "ord_no", "orig_ord_no", "cntr_no", "mang_empno", "ori_ord", "fr_ord_no"}
)
#: 종목 식별 — 보유 구성은 개인 정보다. 형식(알파벳 접두·거래소 접미·가운데 알파벳)만 남긴다.
CODE_KEYS = frozenset({"stk_cd"})
NAME_KEYS = frozenset({"stk_nm", "acnt_nm", "brch_nm"})
#: 그대로 두는 값 — 응답 코드·구분 텍스트·플래그(형식 확인이 목적이라 개인 정보가 아니다).
KEEP_KEYS = frozenset(
    {
        "return_code", "return_msg", "io_tp_nm", "sell_tp_nm", "sell_tp", "trde_tp", "ord_stt",
        "tsk_tp", "stex_tp", "stex_tp_txt", "sor_yn", "crd_tp", "crd_tp_nm", "dmst_stex_tp",
        "acpt_tp", "mdfy_cncl", "comm_ord_tp", "cont-yn", "cont_yn",
    }
)
_NUMERIC_RE = re.compile(r"^[+-]?[0-9,]*\.?[0-9]*$")
_CODE_RE = re.compile(r"^([A-Za-z]?)([0-9A-Za-z]{6})((?:_[A-Za-z]+)?)$")
#: 가린 종목코드로 쓸 공개 대형주 코드(숫자만) — 접두·접미는 원본 형식 그대로 붙인다.
_FAKE_DIGIT_CODES = ("005930", "000660", "035420", "005380", "051910", "006400", "035720")
#: 가운데 알파벳이 있는 원본 코드용 가짜 값(형식이 다르다는 사실만 남긴다).
_FAKE_ALPHA_CODES = ("0155E0", "0009K0", "0004V0")


def _mask_numeric(text: str) -> str:
    """부호·자릿수·구분자·소수점 형식은 남기고 값만 지운다. 0 은 0, 0 아닌 값은 끝자리 1."""
    if not any(ch.isdigit() and ch != "0" for ch in text):
        return text
    chars = ["0" if ch.isdigit() else ch for ch in text]
    for i in range(len(chars) - 1, -1, -1):
        if chars[i] == "0":
            chars[i] = "1"
            break
    return "".join(chars)


class Masker:
    """응답 하나 이상을 같은 대응표로 가린다(주문번호·종목코드 연결을 TR 사이에 유지)."""

    def __init__(self) -> None:
        self._ids: dict[str, str] = {}
        self._codes: dict[str, str] = {}
        #: 원본에서 나온 민감 문자열 — :func:`find_leaks` 가 가린 결과에서 찾는다.
        self.secrets: set[str] = set()

    def _fake_id(self, text: str) -> str:
        if not text.strip():
            return text
        if text not in self._ids:
            self._ids[text] = str(len(self._ids) + 1).zfill(max(len(text), 1))
        self.secrets.add(text)
        stripped = text.lstrip("0")
        if len(stripped) >= 4:
            self.secrets.add(stripped)
        return self._ids[text]

    def _fake_code(self, text: str) -> str:
        m = _CODE_RE.match(text.strip())
        if m is None:
            if text.strip():
                self.secrets.add(text.strip())
            return "MASKED" if text.strip() else text
        prefix, core, suffix = m.groups()
        core_u = core.upper()
        if core_u not in self._codes:
            pool = _FAKE_DIGIT_CODES if core_u.isdigit() else _FAKE_ALPHA_CODES
            used = sum(1 for v in self._codes.values() if v in pool)
            self._codes[core_u] = pool[used % len(pool)]
        if self._codes[core_u] != core_u:
            self.secrets.add(core_u)
        return f"{prefix}{self._codes[core_u]}{suffix}"

    def mask(self, value: Any, key: str | None = None) -> Any:
        """``value`` 를 재귀로 가린다. ``key`` 는 그 값이 담긴 dict 키."""
        if isinstance(value, dict):
            return {k: self.mask(v, k) for k, v in value.items()}
        if isinstance(value, list):
            return [self.mask(v, key) for v in value]
        if value is None or isinstance(value, bool):
            return value
        if key in KEEP_KEYS and isinstance(value, (int, float)):
            return value  # return_code 같은 숫자 코드는 타입까지 그대로
        if isinstance(value, (int, float)):
            masked_num = self.mask(str(value), key)
            try:
                return type(value)(masked_num)
            except ValueError:
                return masked_num
        if not isinstance(value, str):
            return "MASKED"
        if key in KEEP_KEYS:
            # 메시지에 계좌번호 같은 긴 숫자가 섞이면 지운다.
            return re.sub(r"[0-9]{6,}", lambda mm: "0" * len(mm.group()), value)
        if key in ID_KEYS:
            return self._fake_id(value)
        if key in CODE_KEYS:
            return self._fake_code(value)
        if key in NAME_KEYS:
            if value.strip():
                self.secrets.add(value.strip())
                return "MASKED"
            return value
        if key in ("next-key", "next_key"):
            return "" if not value else "MASKED"
        if _NUMERIC_RE.match(value.strip()):
            digits = value.replace(",", "").replace(".", "").lstrip("+-").lstrip("0")
            if len(digits) >= 4:
                self.secrets.add(value.strip())
            return _mask_numeric(value)
        if value.strip():
            self.secrets.add(value.strip())
            return "MASKED"
        return value


def mask_response(resp: Any, masker: Masker | None = None) -> Any:
    """응답을 가린다(:class:`Masker` 한 번 쓰기). 여러 응답을 묶어 가리려면 ``masker`` 를 넘긴다.

    Args:
        resp: 키움 원본 응답(JSON 으로 읽은 값).
        masker: 공유할 대응표. None 이면 새로 만든다.

    Returns:
        가린 응답(원본은 건드리지 않는다).
    """
    return (masker or Masker()).mask(resp)


def find_leaks(masked: Any, secrets: set[str]) -> list[str]:
    """가린 결과를 JSON 으로 쓴 문자열에 원본 민감 값이 남았는지. 남은 값 목록(가린 형태로).

    Args:
        masked: 가린 응답.
        secrets: :attr:`Masker.secrets`.

    Returns:
        남아 있는 민감 값마다 앞 두 글자만 보이는 표시(없으면 빈 목록).
    """
    dumped = json.dumps(masked, ensure_ascii=False)
    return [s[:2] + "…" for s in sorted(secrets) if len(s) >= 4 and s in dumped]


def trim_rows(resp: Any) -> Any:
    """목록마다 (종목코드 형식, 매매구분)별 첫 행만 — 행 수는 보유 종목·체결 건수라 공개하지 않는다.

    Args:
        resp: 가린 응답.

    Returns:
        행을 줄인 응답(원본은 건드리지 않는다).
    """
    if not isinstance(resp, dict):
        return resp
    out = dict(resp)
    for key, rows in resp.items():
        if isinstance(rows, list) and rows and isinstance(rows[0], dict):
            kinds: dict[tuple[str, ...], dict[str, Any]] = {}
            for row in rows:
                side = (str(row.get(k, "")) for k in ("io_tp_nm", "sell_tp_nm", "sell_tp"))
                kinds.setdefault((code_shape(row.get("stk_cd")), *side), row)
            out[key] = list(kinds.values())
    return out


# ----- 요약 ------------------------------------------------------------------------


def code_shape(code: Any) -> str:
    """종목코드 형식만 — 숫자는 ``9``, 가운데 알파벳은 ``X``, 접두·접미 글자는 그대로."""
    text = str(code if code is not None else "")
    m = _CODE_RE.match(text.strip())
    if m is None:
        return re.sub(r"[0-9]", "9", text)
    prefix, core, suffix = m.groups()
    return prefix + "".join("9" if ch.isdigit() else "X" for ch in core) + suffix


def _rows(resp: Mapping[str, Any]) -> list[dict[str, Any]]:
    for value in resp.values():
        if isinstance(value, list) and value and isinstance(value[0], dict):
            return value
    return []


def summarize(name: str, resp: Mapping[str, Any], headers: Mapping[str, str]) -> dict[str, Any]:
    """응답에서 개인 정보 없는 형식 정보만 뽑는다(출력·이슈 기록용)."""
    rows = _rows(resp)
    shapes: dict[str, int] = {}
    enums: dict[str, dict[str, int]] = {}
    for row in rows:
        if "stk_cd" in row:
            s = code_shape(row.get("stk_cd"))
            shapes[s] = shapes.get(s, 0) + 1
        for k in ("io_tp_nm", "sell_tp_nm", "sell_tp", "trde_tp", "stex_tp", "stex_tp_txt",
                  "ord_stt", "sor_yn"):
            if k in row:
                enums.setdefault(k, {})
                v = str(row.get(k))
                enums[k][v] = enums[k].get(v, 0) + 1
    list_keys = [k for k, v in resp.items() if isinstance(v, list)]
    return {
        "name": name,
        "return_code": resp.get("return_code"),
        "return_msg": resp.get("return_msg"),
        "list_keys": list_keys,
        "rows": len(rows),
        "row_keys": sorted(rows[0]) if rows else [],
        "top_keys": sorted(resp),
        "stk_cd_shapes": shapes,
        "enum_values": enums,
        "cont_yn": headers.get("cont-yn"),
    }


def code_mismatches(resp: Mapping[str, Any]) -> dict[str, int]:
    """``normalize_code`` 가 6자리 코드를 못 살린 행의 원본 형식 → 행 수(없으면 빈 dict).

    길이만 보면 못 잡는다 — ``"005930_NX"`` 는 ``"5930NX"`` 로 망가져도 6자다.
    """
    bad: dict[str, int] = {}
    for row in _rows(resp):
        if "stk_cd" not in row:
            continue
        m = _CODE_RE.match(str(row["stk_cd"] or "").strip())
        if m is None or normalize_code(row["stk_cd"]) != m.group(2).upper():
            shape = code_shape(row["stk_cd"])
            bad[shape] = bad.get(shape, 0) + 1
    return bad


def parse_check(responses: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """가린 응답을 ``KiwoomBroker`` 파서에 그대로 먹여 본다(가짜 api, 주문 메서드 없음).

    ``code_mismatches`` 가 비어 있지 않으면 그 TR 의 종목코드를 ``normalize_code`` 가 다른 코드로
    바꾼다는 뜻이다(이슈 #54 의 접미 판정).
    """
    def _reader(name: str) -> Callable[..., Mapping[str, Any]]:
        return lambda **_: responses.get(name, {})

    api = SimpleNamespace(
        account=SimpleNamespace(
            evaluation_balance_detail=_reader("kt00018_krx"),
            unfilled_orders=_reader("ka10075_all"),
            filled_orders=_reader("ka10076_all"),
        )
    )
    broker = KiwoomBroker(api, dry_run=True, fills_verified=True)
    holdings = broker.holdings()
    opens = broker.open_orders()
    fills = broker.poll_fills()
    return {
        "holdings": len(holdings),
        "code_mismatches": {
            name: bad for name, resp in responses.items() if (bad := code_mismatches(resp))
        },
        "open_orders": len(opens),
        "fills": len(fills),
        "skipped_rows": broker.skipped_rows,
    }


def run(
    *,
    base: str,
    app_key: str,
    app_secret: str,
    transport: Transport = _urllib_transport,
    pause: float = 1.1,
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]], Masker]:
    """:data:`REQUESTS` 를 차례로 부르고 (가린 응답, 요약, 대응표) 를 돌려준다.

    원본 응답은 이 함수 밖으로 나가지 않는다.
    """
    token = _issue_token(base, app_key, app_secret, transport)
    masker = Masker()
    masked: dict[str, dict[str, Any]] = {}
    summary: dict[str, dict[str, Any]] = {}
    for i, (name, api_id, body) in enumerate(REQUESTS):
        if i:
            time.sleep(pause)  # TR 별 초당 제한(1 req/s)보다 느리게
        try:
            resp, headers = _post(base, QUERY_TRS[api_id], api_id, body, token=token,
                                  transport=transport)
        except OrderTRRefused:
            raise
        except Exception as exc:  # 조회 실패는 기록만 하고 다음 TR 로 — 재시도 없음
            summary[name] = {"name": name, "error": f"{type(exc).__name__}: {exc}"}
            continue
        summary[name] = summarize(name, resp, headers)
        masked[name] = {
            "api_id": api_id,
            "request": body,
            "response": masker.mask(resp),
            "response_headers": {"cont-yn": headers.get("cont-yn", "")},
        }
    return masked, summary, masker


def main(argv: list[str] | None = None) -> int:
    """CLI 진입점."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--mock", action="store_true", help="모의투자 서버(mockapi.kiwoom.com)")
    ap.add_argument("--key-env", default="KIWOOM_APP_KEY")
    ap.add_argument("--secret-env", default="KIWOOM_APP_SECRET")
    ap.add_argument("--out-dir", type=Path, help="가린 픽스처를 쓸 디렉터리(없으면 출력만)")
    ap.add_argument("--tag", default=None, help="픽스처 파일명 꼬리(기본 YYYYMMDD)")
    args = ap.parse_args(argv)

    app_key = os.environ.get(args.key_env, "").strip()
    app_secret = os.environ.get(args.secret_env, "").strip()
    if not (app_key and app_secret):
        print(f"{args.key_env}/{args.secret_env} 가 비어 있다 — .env 를 set -a 로 읽을 것",
              file=sys.stderr)
        return 2
    base = KIWOOM_MOCK_BASE if args.mock else KIWOOM_BASE
    started = datetime.now().astimezone()
    masked, summary, masker = run(base=base, app_key=app_key, app_secret=app_secret)

    record = {
        "run_at": started.isoformat(timespec="seconds"),
        "server": "mock" if args.mock else "live",
        "base": base,
        "trs": [api_id for _, api_id, _ in REQUESTS],
        "summary": summary,
        "parse_check": parse_check({k: v["response"] for k, v in masked.items()}),
    }
    print(json.dumps(record, ensure_ascii=False, indent=2))

    if args.out_dir is not None:
        leaks = find_leaks(masked, masker.secrets)
        if leaks:
            print(f"가린 결과에 원본 값이 남았다 — 쓰지 않는다: {leaks}", file=sys.stderr)
            return 3
        tag = args.tag or started.strftime("%Y%m%d")
        args.out_dir.mkdir(parents=True, exist_ok=True)
        out = args.out_dir / f"kiwoom_query_smoke_{tag}.json"
        doc = {
            "_note": (
                "scripts/kiwoom_query_smoke.py 출력. "
                "계좌·주문번호·종목코드·종목명·금액·수량은 형식만 남기고 가렸다"
                "(0 은 0, 0 아닌 값은 끝자리 1). 응답 코드·구분 텍스트는 원본. "
                "행은 종목코드 형식·매매구분별 하나만 남겼다."
            ),
            "run_at": record["run_at"],
            "server": record["server"],
            "responses": {
                k: {**v, "response": trim_rows(v["response"])} for k, v in masked.items()
            },
        }
        out.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"wrote {out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
