"""``KiwoomBroker`` — kiwoom-client 위의 실매매 :class:`~.broker.Broker` 어댑터.

trader 데몬(scalp-it·daytrade-it)이 ``kiwoom_client.KiwoomAPI`` 호환 객체
(``api.order.buy_order(**body)``·``api.account.evaluation_balance_detail(**kw)`` 등)를
주면, 이 클래스가 :class:`~.broker.Broker` 프로토콜로 감싼다. 테스트는 진짜
``kiwoom_client`` 없이 ``SimpleNamespace(order=..., account=...)`` 가짜 api 로 돈다.

실계좌 안전 규칙(바꾸지 않는다)
==============================

* **제출(주문·취소)은 절대 재시도하지 않는다.** 응답을 못 받아도 다시 보내지
  않는다 — 이중 주문이 실포지션 사고로 이어진다. 예외는 ``OrderResult``로
  감싸 돌려줄 뿐, 여기서 삼키거나 재시도하지 않는다. ``kiwoom_client`` 자체가
  HTTP 429·401·``return_code==5``(요청개수초과)에서 **주문이 접수되기 전에**
  내부적으로 재시도하는 것은 별개다(``base.py`` ``BaseClient.request``) —
  그건 아직 접수 안 된 요청의 전송 재시도이지, 접수된 주문을 다시 내는 게
  아니라서 이중 주문 위험이 없다. 여기서 금지하는 건 **응답을 이미 받았거나
  모호한 상태에서 우리가 다시 부르는 것**뿐이다.
* **조회(holdings·open_orders·poll_fills)는 예외 시 1회만 재시도한다**
  (``_read``). 재시도해도 이중 주문 위험이 없다.
* **토큰을 폐기(logout/revoke)하는 메서드는 만들지 않는다.**
  :data:`~.kiwoom_spec.TOKEN_SHARING_WARNING` — scalp-it·daytrade-it 이 같은
  appkey 로 동시에 실매매하므로, 한쪽이 revoke 하면 다른 쪽 세션이 죽는다.
  토큰 갱신은 kiwoom-client 가 알아서 한다.
* ``dry_run=True``(기본)면 주문 제출·취소는 POST 하지 않고
  ``OrderResult(dry_run=True, submitted=False)`` 를 돌려준다. 조회 메서드는
  dry-run 과 무관하게 정상 동작한다(읽기는 계좌에 해를 끼치지 않는다).
* ``cancel`` 은 ``intent.qty``(원주문 수량)를 그대로 취소바디에 보낸다
  (``OrderIntent.cancel_body``) — 부분체결 후 남은 수량이 아니다. 호출부가
  남은 수량으로 ``intent`` 를 다시 만들어 넘겨야 한다.

예외 → ``OrderResult`` 매핑
============================

``kiwoom_client`` 는 ``return_code`` 가 0이 아니면 ``KiwoomAPIError(code,
message, response)`` 를 던진다(``base.py`` ``_check_return_code``) — 즉
"거부"도 파이썬 예외로 온다. 이걸 타임아웃 같은 진짜 전송 실패와 구분 못 하면
``return_code`` 가 늘 ``None`` 이 되어 재시도 판단·로그가 무의미해진다. 그래서
예외에서 ``.code``·``.response``·``.message`` 속성을 덕타이핑으로 읽는다
(``KiwoomAPIError`` 를 직접 import 하지 않는다 — 테스트 가짜 예외도 같은
속성만 있으면 된다). 없으면(순수 네트워크 예외 등) 기존처럼
``f"{type(exc).__name__}: {exc}"`` 로 감싼다.

성공 응답이라도 ``return_code`` 가 숫자가 아니거나 응답 자체가 dict 가 아니면
(``resp.get``/``int()`` 가 터지면) 파싱 예외가 호출부로 새는 대신
``submitted=True, return_code=None, return_msg=repr(원본 응답)`` 로 떨어진다
— 주문은 이미 나갔을 수 있으니 예외를 던져 ``ord_no`` 를 잃어버리면 안 된다.

미검증 필드 — kiwoom-client 실호출로 확인 안 됨
================================================

* 매수/매도 판별 필드(``ka10075`` 미체결·``ka10076`` 체결 공통) — 실호출로
  확인 안 됐다. ``io_tp_nm``·``sell_tp_nm``(사람이 읽는 "매수"/"매도" 텍스트로
  추정) 다음 ``sell_tp``(코드값 — 키움 관례상 ``"1"``\\=매도·``"2"``\\=매수로
  추정, 이것도 미확인)를 순서대로 본다(:func:`_side_from_row`). **어느 후보도
  판별이 안 되면 그 행은 버린다(절대 추측하지 않는다)** —
  ``KiwoomBroker.skipped_rows`` 로 몇 건 버렸는지 셀 수 있다. 체결(``ka10076``)
  은 버린 증분마다 경고 로그(주문번호·수량·종목·판별값)를 남긴다 — 커서는 이미
  넘어가 그 체결은 다시 나오지 않고 장부·킬 밖에 남기 때문이다. ``trde_tp`` 는
  후보에서 뺐다 — 이건 매매구분이 아니라 **주문유형**(``"0"``\\=보통/지정가
  같은) 텍스트("보통" 등)라 매수/매도 판별에 못 쓴다.
* ``ka10075`` 지정가 필드명 ``ord_pric`` — 브리프 지시값, 실호출 미확인.
* ``ka10076``(체결) 목록 키 ``cntr`` 는 2026-12-07 조회 스모크로 확인했다(아래
  조회 바디가 거부되지 않고 ``cntr`` 빈 목록이 왔다 — :mod:`.kiwoom_spec` "조회 실서버
  스모크"). 행 필드인 주문번호 ``ord_no``, 누적 체결수량 ``cntr_qty``, 체결단가
  ``cntr_pric`` 는 밤이라 행이 없어 **아직 실호출로 확인 안 됐다**. 시각 필드도
  미확인이라 없으면 ``now_kst()`` 로 채운다. ``cntr_pric`` 는 한 번의 응답에 같은
  주문의 체결 행이 여러 개 묶여 오면(:func:`_diff_fills` 가 합산) 마지막 행 값을
  그대로 쓴다 — 진짜 평균단가가 아니라 근사치다.
* ``poll_fills``/``prime`` 의 ``filled_orders`` 조회 바디
  (``stk_cd=""``·``qry_tp="0"``·``sell_tp="0"``·``ord_no=""``·``stex_tp="0"``)
  는 키움 REST 문서상 ``ka10076`` 필드명을 참고한 추정값이다 —
  ``kiwoom-client`` 패키지 자체에는 ``ka10076`` 바디 예시가 없다(``**kwargs``
  그대로 전달하는 얇은 래퍼라 필드명 정보가 없다 — ``domestic/account.py``).
  2026-12-07 실서버에서 이 바디로 ``return_code`` 0 을 받았다(필드명은 받아들여진다).
  **체결 행 필드를 실호출로 확인하기 전에는 ``poll_fills`` 를 실주문 데몬에 쓰지 말 것.**
  그래서 ``fills_verified=False``(기본)면 ``poll_fills``·``prime`` 은 조회하지 않고
  ``[]`` 를 돌려주며 처음 한 번 경고 로그를 남긴다 — :class:`~.engine.EngineCore` 가
  이벤트마다 ``oms.sync()`` 로 부르는데, 틀린 필드로 읽은 체결이 장부·킬스위치에
  들어가는 편보다 체결이 안 들어오는 편(대사로 드러난다)이 덜 위험하다.
* ``ka10075``(미체결) 행이 있는데 **전부** 매수/매도 판별에 실패하면 경고 로그를
  남긴다. 조용히 빈 목록이 되면 걸린 매도 잔량 예약이 0 이 되어 중복 청산 주문이
  나간다 — 이게 실패 모드다.

``poll_fills``·``prime`` 은 브로커 안의 잠금으로 직렬화된다 — 누적 기준선
(``_cum_filled``)을 읽고 고치는 사이에 다른 스레드가 끼면 같은 증분을 두 번 낸다.
제출·취소는 이 잠금을 잡지 않는다(주문 직렬화는 ``OrderManager`` 몫).
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Mapping
from datetime import date, datetime
from typing import Any, Literal

from ..market.codes import normalize_code
from ..market.session import now_kst
from .events import Fill, Holding, OpenOrder, normalize_ord_no
from .kiwoom_spec import (
    BALANCE_ROWS_KEY,
    CANCEL_API_ID,
    UNFILLED_ROWS_KEY,
    strip_sign,
    validate_order_body,
)
from .orders import OrderIntent, OrderResult

__all__ = ["KiwoomBroker"]

_log = logging.getLogger(__name__)

#: ``ka10076`` 체결 목록 키. **미검증**(브리프 지시값) — 모듈 docstring 참고.
FILLED_ROWS_KEY = "cntr"

#: 목록 조회 한 번에 이어 읽을 최대 페이지 수. 넘으면 예외(잘린 목록을 쓰지 않는다).
_MAX_PAGES = 50

#: ``ka10076`` 조회 바디. **미검증** — 모듈 docstring 참고.
_FILLED_QUERY_BODY: dict[str, str] = {
    "stk_cd": "",
    "qry_tp": "0",
    "sell_tp": "0",
    "ord_no": "",
    "stex_tp": "0",
}

#: 매수/매도 코드값 판별(``sell_tp``). 키움 관례상 ``1``\\=매도·``2``\\=매수로
#: 추정 — 실호출 미확인(모듈 docstring 참고).
_SELL_TP_CODES: dict[str, Literal["buy", "sell"]] = {"1": "sell", "2": "buy"}


def _first(row: dict[str, Any], *keys: str) -> Any:
    """``row`` 에서 ``keys`` 를 순서대로 봐서 처음 값이 있는 것을 돌려준다.

    필드명이 미검증인 응답에서 후보 키를 차례로 시도할 때 쓴다. 값이
    ``None``·빈 문자열이면 없는 것으로 치고 다음 후보로 넘어간다.

    Args:
        row: 응답 행.
        *keys: 차례로 시도할 후보 키.

    Returns:
        처음으로 값이 있는 키의 값. 없으면 None.
    """
    for key in keys:
        value = row.get(key)
        if value not in (None, ""):
            return value
    return None


def _side_from_row(row: dict[str, Any]) -> Literal["buy", "sell"] | None:
    """미체결/체결 행에서 매수/매도를 판별한다. 모르면 ``None``(절대 추측 안 함).

    **미검증** — 모듈 docstring "미검증 필드" 참고.

    Args:
        row: 미체결(``ka10075``) 또는 체결(``ka10076``) 응답 행.

    Returns:
        ``"buy"``·``"sell"``. 판별 못 하면 None.
    """
    for key in ("io_tp_nm", "sell_tp_nm"):
        text = row.get(key)
        if text not in (None, ""):
            text = str(text)
            if "매도" in text:
                return "sell"
            if "매수" in text:
                return "buy"
    code = row.get("sell_tp")
    if code not in (None, ""):
        side = _SELL_TP_CODES.get(str(code).strip())
        if side is not None:
            return side
    return None


class KiwoomBroker:
    """``kiwoom_client.KiwoomAPI`` 호환 객체를 감싸는 실매매 :class:`Broker` 어댑터.

    ``fills_verified`` 는 ``ka10076`` 체결 조회 필드를 모의계좌 실호출로 확인했다는
    호출부의 선언이다. ``False``(기본)면 ``poll_fills``·``prime`` 은 ``[]``/무동작이다
    (모듈 docstring "미검증 필드").

    Attributes:
        skipped_rows: 매수/매도를 판별 못 해 버린 행 수.

    Args:
        api: ``kiwoom_client.KiwoomAPI`` 호환 객체(``order``·``account`` 를 가진다).
        dry_run: True 면 주문·취소를 POST 하지 않는다.
        fills_verified: ``ka10076`` 체결 조회 필드를 실호출로 확인했다는 선언.
    """

    def __init__(self, api: Any, *, dry_run: bool = True, fills_verified: bool = False) -> None:
        self._api = api
        self._dry_run = dry_run
        self._fills_verified = fills_verified
        self._warned_unverified = False
        #: 정규화 주문번호 → 지금까지 본 누적 체결수량. ``poll_fills`` 증분 계산용.
        self._cum_filled: dict[str, int] = {}
        #: 마지막으로 ``_cum_filled`` 를 채운 날짜(KST). 날짜가 바뀌면 초기화한다
        #: (키움 체결 조회는 당일 기준이라, 전날 누적을 들고 있으면 다음날 첫
        #: 체결의 증분이 음수/0 으로 계산될 수 있다).
        self._fills_date: date | None = None
        #: poll_fills·prime 직렬화 — 누적 기준선 읽기→갱신이 원자적이어야 한 체결을 두 번 안 낸다.
        self._fills_lock = threading.Lock()
        #: 매수/매도를 판별 못 해 버린 행 수(디버깅·모니터링용 카운터).
        self.skipped_rows: int = 0

    @property
    def dry_run(self) -> bool:
        """``True`` 면 주문·취소를 POST 하지 않는다. ``OrderManager`` 가 차단 결과에 옮겨 적는다.

        Returns:
            dry-run 여부.
        """
        return self._dry_run

    # ----- 제출/취소 — 재시도 없음 -------------------------------------------

    def submit(self, intent: OrderIntent) -> OrderResult:
        """주문을 낸다. **재시도 없음.** ``dry_run`` 이면 POST 하지 않는다.

        바디가 공식 스펙 필드와 안 맞으면(:func:`~.kiwoom_spec.validate_order_body`) POST 전에
        :class:`~.kiwoom_spec.InvalidOrderBody` 를 올린다 — dry-run 이어도.

        Args:
            intent: 낼 주문.

        Returns:
            제출 결과. 호출 예외도 결과로 감싼다(재시도 없음).
        """
        # 바디 검사는 dry-run 보다 먼저 — 틀린 필드명은 dry-run 에서도 드러나야 한다.
        # 실패하면 InvalidOrderBody 를 올린다(아무것도 안 나갔다). 재시도와 무관하다.
        body = intent.body()
        validate_order_body(intent.api_id(), body)
        if self._dry_run:
            return OrderResult(intent=intent, dry_run=True, submitted=False)
        fn = self._api.order.buy_order if intent.side == "buy" else self._api.order.sell_order
        try:
            resp = fn(**body)
        except Exception as exc:  # 의도적 광범위 except — 어떤 예외든 결과로 감싼다. 재시도 안 함.
            return self._result_from_exception(intent, exc, fallback_ord_no=None)
        return self._result_from_response(intent, resp, fallback_ord_no=None)

    def cancel(self, ord_no: str, intent: OrderIntent) -> OrderResult:
        """미체결 주문을 취소한다. **재시도 없음.** ``dry_run`` 이면 POST 하지 않는다.

        바디 검사는 :meth:`submit` 과 같다(kt10003 필드).

        Args:
            ord_no: 취소할 원주문번호.
            intent: 원주문의 intent(``intent.qty`` 를 그대로 취소 수량으로 보낸다).

        Returns:
            취소 결과. 호출 예외도 결과로 감싼다(재시도 없음).
        """
        body = intent.cancel_body(ord_no)
        validate_order_body(CANCEL_API_ID, body)  # 서브클래스가 바디를 바꿔도 여기서 막힌다
        if self._dry_run:
            return OrderResult(intent=intent, dry_run=True, submitted=False)
        try:
            resp = self._api.order.cancel_order(**body)
        except Exception as exc:  # 의도적 광범위 except — 재시도 안 함, 결과로 감싼다.
            return self._result_from_exception(intent, exc, fallback_ord_no=str(ord_no))
        return self._result_from_response(intent, resp, fallback_ord_no=str(ord_no))

    @staticmethod
    def _result_from_exception(
        intent: OrderIntent, exc: Exception, *, fallback_ord_no: str | None
    ) -> OrderResult:
        """``kiwoom_client`` 의 ``KiwoomAPIError``(``.code``·``.message``·
        ``.response``)를 덕타이핑으로 풀어 ``return_code`` 를 살린다. 그런
        속성이 없는 예외(네트워크 오류 등)는 기존처럼 문자열로만 감싼다.

        Args:
            intent: 내려던 주문.
            exc: 제출·취소 호출 중 난 예외.
            fallback_ord_no: 예외 응답에 주문번호가 없을 때 쓸 번호.

        Returns:
            ``submitted=True`` 인 결과(``return_code`` 는 살릴 수 있을 때만).
        """
        code = getattr(exc, "code", None)
        response = getattr(exc, "response", None)
        # 서버 응답이 딸려 온 코드만 믿는다. kiwoom-client 는 HTTP 200 본문이 JSON 객체가 아니면
        # 응답 없이 code=-1 을 던진다 — 주문은 나갔을 수 있어 "거부"로 읽으면 안 된다(UNKNOWN).
        if code is None or not isinstance(response, dict):
            return OrderResult(
                intent=intent,
                dry_run=False,
                submitted=True,
                ord_no=fallback_ord_no,
                return_code=None,
                return_msg=f"{type(exc).__name__}: {exc}",
            )
        try:
            return_code: int | None = int(code)
        except (TypeError, ValueError):
            return_code = None
        ord_no = fallback_ord_no
        raw_ord_no = response.get("ord_no")
        if raw_ord_no not in (None, ""):
            ord_no = str(raw_ord_no).strip()
        message = getattr(exc, "message", None)
        return_msg = str(message) if message not in (None, "") else f"{type(exc).__name__}: {exc}"
        return OrderResult(
            intent=intent,
            dry_run=False,
            submitted=True,
            ord_no=ord_no,
            return_code=return_code,
            return_msg=return_msg,
        )

    @staticmethod
    def _result_from_response(
        intent: OrderIntent, resp: Any, *, fallback_ord_no: str | None
    ) -> OrderResult:
        """응답이 예상 모양(dict, 숫자 ``return_code``)이 아니어도 예외를 올리지
        않는다 — 주문이 이미 나갔을 수 있어, 파싱 실패로 ``ord_no`` 를 통째로
        잃어버리면 안 된다.

        Args:
            intent: 낸 주문.
            resp: 키움 응답(보통 dict).
            fallback_ord_no: 응답에 주문번호가 없을 때 쓸 번호.

        Returns:
            ``submitted=True`` 인 결과. 파싱 실패면 ``return_code=None``.
        """
        ord_no = fallback_ord_no
        try:
            raw_ord_no = resp.get("ord_no")
            if raw_ord_no not in (None, ""):
                ord_no = str(raw_ord_no).strip()
            rc = resp.get("return_code")
            return_code = int(rc) if rc is not None else None
            return_msg = str(resp.get("return_msg") or "")
        except (AttributeError, TypeError, ValueError):
            return OrderResult(
                intent=intent,
                dry_run=False,
                submitted=True,
                ord_no=ord_no,  # 주문번호까지는 읽었을 수 있다 — 잃으면 그 체결이 남의 것이 된다
                return_code=None,
                return_msg=repr(resp),
            )
        return OrderResult(
            intent=intent,
            dry_run=False,
            submitted=True,
            ord_no=ord_no,
            return_code=return_code,
            return_msg=return_msg,
        )

    # ----- 조회 — 예외 시 1회 재시도 -----------------------------------------

    def _read(self, fn: Callable[..., dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
        """조회 호출. 예외면 1회만 재시도한다(제출과 달리 재시도해도 안전하다).

        Args:
            fn: kiwoom-client 조회 메서드.
            **kwargs: 조회 바디.

        Returns:
            조회 응답.
        """
        try:
            return fn(**kwargs)
        except Exception:  # 의도적 광범위 except — 1회 재시도, 두 번째도 실패하면 올린다.
            return fn(**kwargs)

    def _read_rows(
        self, fn: Callable[..., dict[str, Any]], rows_key: str, **kwargs: Any
    ) -> list[dict[str, Any]]:
        """목록 조회를 ``cont-yn`` 이 ``"Y"`` 인 동안 이어 읽어 전체 행을 돌려준다.

        첫 페이지만 보면 뒤쪽 보유·미체결이 조용히 빠져 청산이 "보유 초과"로 막히거나 매도
        잔량 예약이 0 이 된다. 연속 키는 ``kiwoom_client`` 가 응답 헤더에서 옮겨 담은 값이다.

        Args:
            fn: kiwoom-client 조회 메서드.
            rows_key: 응답에서 행 목록이 담긴 키.
            **kwargs: 조회 바디.

        Returns:
            모든 페이지의 행.

        Raises:
            RuntimeError: :data:`_MAX_PAGES` 를 넘겨도 다음 페이지가 남았을 때(잘린 목록을
                전부인 것처럼 돌려주지 않는다).
        """
        rows: list[dict[str, Any]] = []
        page: dict[str, Any] = {}
        for _ in range(_MAX_PAGES):
            resp = self._read(fn, **kwargs, **page)
            rows.extend(resp.get(rows_key) or [])
            next_key = resp.get("next-key")
            if resp.get("cont-yn") != "Y" or not next_key:
                return rows
            page = {"cont_yn": "Y", "next_key": next_key}
        raise RuntimeError(f"{rows_key}: {_MAX_PAGES}페이지를 넘겨도 다음 페이지가 남았다")

    def holdings(self) -> dict[str, Holding]:
        """``kt00018`` 계좌평가잔고내역 → 보유 종목(종목코드 → :class:`Holding`).

        수량 0인 행(완전 청산됐지만 계좌 응답에 잔존하는 행)은 뺀다.

        Returns:
            종목코드 → 보유.
        """
        rows = self._read_rows(
            self._api.account.evaluation_balance_detail,
            BALANCE_ROWS_KEY,
            qry_tp="1",
            dmst_stex_tp="KRX",
        )
        out: dict[str, Holding] = {}
        for row in rows:
            code = normalize_code(row.get("stk_cd"))
            if not code:
                continue
            qty = strip_sign(row.get("rmnd_qty"))
            if qty == 0:
                continue
            avg_price = _strip_sign_float(row.get("pur_pric"))
            out[code] = Holding(code=code, qty=qty, avg_price=avg_price)
        return out

    def open_orders(self) -> list[OpenOrder]:
        """``ka10075`` 미체결요청 → 미체결 주문 목록.

        종목코드가 비었거나 매수/매도 판별이 안 되는 행은 버린다
        (``skipped_rows`` 에 판별 실패분만 센다).

        Returns:
            미체결 주문 목록.
        """
        rows = self._read_rows(
            self._api.account.unfilled_orders,
            UNFILLED_ROWS_KEY,
            all_stk_tp="0",
            trde_tp="0",
            stex_tp="0",
        )
        out: list[OpenOrder] = []
        unknown_side = 0
        for row in rows:
            ord_no = str(row.get("ord_no") or "").strip()
            if not ord_no:
                continue
            code = normalize_code(row.get("stk_cd"))
            if not code:
                continue
            side = _side_from_row(row)
            if side is None:
                self.skipped_rows += 1
                unknown_side += 1
                continue
            out.append(
                OpenOrder(
                    ord_no=ord_no,
                    code=code,
                    side=side,
                    qty=strip_sign(row.get("ord_qty")),
                    remaining=strip_sign(_first(row, "oso_qty", "ord_remnq")),
                    price=strip_sign(row.get("ord_pric")),
                )
            )
        if unknown_side and not out:
            # 조용한 0 이 실패 모드다 — 걸린 매도 잔량 예약이 사라져 중복 청산이 나간다.
            _log.warning(
                "open_orders: ka10075 미체결 %d행 전부 매수/매도 판별 실패 — 빈 목록을 돌려준다"
                "(매도 잔량 예약 0). 판별 필드(io_tp_nm·sell_tp_nm·sell_tp) 확인 필요",
                unknown_side,
            )
        return out

    def _filled_rows(self) -> list[dict[str, Any]]:
        """``ka10076`` 당일 체결 행 전체."""
        return self._read_rows(
            self._api.account.filled_orders, FILLED_ROWS_KEY, **_FILLED_QUERY_BODY
        )

    def prime(self, baseline: Mapping[str, int] | None = None) -> None:
        """``poll_fills`` 의 누적 체결수량 기준선을 **Fill 을 내지 않고** 채운다.

        데몬 재시작 직후, ``poll_fills`` 를 처음 부르기 **전에 딱 한 번**
        호출한다. 안 하면 재시작 전에 이미 체결된 수량이 "새 체결"로 오인돼
        중복 처리된다(재시작 시점의 누적 체결수량을 ``0`` 으로 보기 때문).
        ``fills_verified=False`` 면 무동작이다(경고 1회).

        ``baseline`` 없이 부르면 **지금까지의 체결 전부**가 기준선이라, 프로세스가 내려가 있던
        사이의 체결은 :meth:`poll_fills` 로 나오지 않는다(대사로만 드러난다). 장부를 journal 로
        되살렸으면 ``baseline=book.filled_qty(오늘)`` 을 넘긴다 — 조회 없이 "장부에 반영한
        만큼"을 기준선으로 삼아, 다음 :meth:`poll_fills` 가 그 뒤 체결만 낸다(장부에 없는 다른
        주체의 당일 체결도 한 번 나오고, ``OrderManager`` 가 ``foreign_fills`` 로 뺀다).

        Args:
            baseline: 주문번호 → 이미 반영한 당일 누적 체결수량. None 이면 조회해서 채운다.
        """
        if not self._fills_enabled():
            return
        with self._fills_lock:
            now = now_kst()
            self._reset_if_new_day(now)
            if baseline is not None:
                self._cum_filled = {normalize_ord_no(k): int(v) for k, v in baseline.items()}
                return
            self._diff_fills(self._filled_rows(), emit=False, ts=now)

    def poll_fills(self) -> list[Fill]:
        """``ka10076`` 체결요청 → 지난 호출 이후 새로 늘어난 체결만 :class:`Fill` 로.

        키움 응답은 주문별 **누적** 체결수량을 준다고 가정한다(추정 — 모듈
        docstring 미검증 목록 참고). 같은 응답 안에 같은 주문번호 행이 여러 개면
        (한 번에 여러 체결 기록이 나뉘어 온 것으로 보고) 그 ``cntr_qty`` 를
        합산한 값을 그 주문의 이번 누적으로 삼는다. 지난번 누적보다 늘어난
        만큼만 ``Fill`` 로 낸다. 매일 첫 호출에서 날짜가 바뀐 걸 감지하면 누적을
        초기화한다(당일 기준 조회라서). 재시작 후 첫 호출 전엔 :meth:`prime` 을
        불러 기준선부터 잡을 것.

        ``fills_verified=False``(기본)면 조회하지 않고 ``[]`` 를 돌려준다(경고 1회).

        Returns:
            지난 호출 이후 새로 늘어난 체결.
        """
        if not self._fills_enabled():
            return []
        with self._fills_lock:
            now = now_kst()
            self._reset_if_new_day(now)
            return self._diff_fills(self._filled_rows(), emit=True, ts=now)

    def _fills_enabled(self) -> bool:
        """체결 조회를 켜도 되는가. 꺼져 있으면 처음 한 번 경고 로그를 남긴다.

        Returns:
            ``fills_verified`` 값.
        """
        if self._fills_verified:
            return True
        if not self._warned_unverified:
            self._warned_unverified = True
            _log.warning(
                "KiwoomBroker: ka10076 체결 조회가 미검증이라 poll_fills/prime 을 끈다"
                "(fills_verified=False). 모의계좌 실호출 확인 후 fills_verified=True 로 켤 것"
            )
        return False

    def _reset_if_new_day(self, now: datetime) -> None:
        """날짜가 바뀌었으면 누적 체결수량 기준선을 비운다.

        Args:
            now: 현재 시각(KST).
        """
        today = now.date()
        if self._fills_date != today:
            self._cum_filled.clear()
            self._fills_date = today

    def _diff_fills(
        self, filled_rows: list[dict[str, Any]], *, emit: bool, ts: datetime
    ) -> list[Fill]:
        """체결 응답의 주문별 누적 체결수량을 기준선과 비교해 증분을 :class:`Fill` 로 낸다.

        Args:
            filled_rows: ``ka10076`` 체결 행 전체.
            emit: False 면 기준선만 갱신하고 Fill 을 내지 않는다(:meth:`prime`).
            ts: Fill 에 붙일 시각.

        Returns:
            증분 체결. ``emit=False`` 면 빈 목록.
        """
        groups: dict[str, list[dict[str, Any]]] = {}
        order: list[str] = []
        for row in filled_rows:
            raw_ord_no = str(row.get("ord_no") or "").strip()
            if not raw_ord_no:
                continue
            key = normalize_ord_no(raw_ord_no)
            if key not in groups:
                groups[key] = []
                order.append(key)
            groups[key].append(row)

        fills: list[Fill] = []
        for key in order:
            rows = groups[key]
            raw_ord_no = str(rows[0].get("ord_no") or "").strip()
            cum_qty = sum(strip_sign(r.get("cntr_qty")) for r in rows)
            prev_qty = self._cum_filled.get(key, 0)
            delta = cum_qty - prev_qty
            if emit and delta > 0:
                last = rows[-1]
                code = normalize_code(last.get("stk_cd"))
                side = _side_from_row(last)
                if not code or side is None:
                    self.skipped_rows += 1
                    # 기준선은 아래에서 전진한다 — 이 증분은 다시 나오지 않으니 흔적을 남긴다.
                    _log.warning(
                        "poll_fills: ka10076 체결 판별 실패 — ord_no=%s qty=%d stk_cd=%r "
                        "code=%r side=%r(io_tp_nm=%r sell_tp_nm=%r sell_tp=%r). "
                        "장부·킬스위치에 반영하지 않는다 — 대사 필요",
                        raw_ord_no,
                        delta,
                        last.get("stk_cd"),
                        code,
                        side,
                        last.get("io_tp_nm"),
                        last.get("sell_tp_nm"),
                        last.get("sell_tp"),
                    )
                else:
                    fills.append(
                        Fill(
                            ord_no=raw_ord_no,
                            code=code,
                            side=side,
                            qty=delta,
                            price=strip_sign(last.get("cntr_pric")),
                            ts=ts,
                        )
                    )
            self._cum_filled[key] = max(cum_qty, prev_qty)
        return fills


def _strip_sign_float(value: Any) -> float:
    """:func:`~.kiwoom_spec.strip_sign` 의 실수 버전.

    평단가 같은 필드는 소수점을 가질 수 있어 ``strip_sign`` 의 ``int()`` 로
    자르면 안 된다. 천단위 구분자(``","``)도 뗀다 — daytrade-it
    ``kiwoom_broker.py`` 의 ``_to_decimal`` 이 실계좌 응답에서 본 형태.

    Args:
        value: 부호·천단위 구분자가 붙었을 수 있는 숫자 값.

    Returns:
        부호·구분자를 뗀 실수. 빈 값이면 0.0.

    Raises:
        ValueError: 숫자로 읽을 수 없는 값일 때.
    """
    text = str(value if value is not None else "").strip()
    if not text:
        return 0.0
    text = text.lstrip("+-").replace(",", "")
    if not text:
        return 0.0
    try:
        return float(text)
    except ValueError as exc:
        raise ValueError(f"숫자로 읽을 수 없는 값이다: {value!r}") from exc
