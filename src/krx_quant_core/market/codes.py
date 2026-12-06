"""KRX 종목코드와 시장 구분.

``normalize_code`` 는 scalp-it(``adapters/kiwoom_order.py``)과 daytrade-it
(``brokers/kiwoom_broker.py``)에 같은 구현이 두 벌 있던 것을 여기로 모았다.
"""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Any

__all__ = ["Market", "is_valid_code", "normalize_code"]

_CODE_RE = re.compile(r"^[0-9A-Z]{6}$")
#: 숫자 뒤의 ".0"·".00" 같은 소수부 0(float 를 문자열로 바꾼 흔적).
_TRAILING_ZERO_DECIMAL = re.compile(r"(?<=\d)\.0+$")


class Market(StrEnum):
    """KRX 주식 시장. 값은 영문 대문자라 로그·설정에서 그대로 쓴다.

    Attributes:
        KOSPI: 유가증권시장.
        KOSDAQ: 코스닥시장.
        KONEX: 코넥스시장.
    """

    KOSPI = "KOSPI"
    KOSDAQ = "KOSDAQ"
    KONEX = "KONEX"

    @classmethod
    def parse(cls, value: Any) -> Market:
        """``"코스닥"``·``"kosdaq"``·``"거래소"`` 같은 표기를 :class:`Market` 으로.

        quant-airflow ``stocks.market`` 은 한글(``거래소``/``코스닥``/``코넥스``)이고
        daytrade-it 은 영문 enum 을 쓴다 — 둘 다 받는다. 모르는 값은 ``ValueError``.

        Args:
            value: 시장 표기(한글·영문 문자열 또는 :class:`Market`).

        Returns:
            대응하는 :class:`Market`.

        Raises:
            ValueError: 알 수 없는 시장 표기일 때.
        """
        if isinstance(value, cls):
            return value
        text = str(value).strip().upper()
        aliases = {
            "KOSPI": cls.KOSPI, "거래소": cls.KOSPI, "유가증권": cls.KOSPI, "코스피": cls.KOSPI,
            "KOSDAQ": cls.KOSDAQ, "코스닥": cls.KOSDAQ,
            "KONEX": cls.KONEX, "코넥스": cls.KONEX,
        }
        try:
            return aliases[text]
        except KeyError:
            raise ValueError(f"unknown KRX market: {value!r}") from None


def normalize_code(code: Any) -> str:
    """종목코드를 6자리로 정규화한다.

    kt00018 응답은 ``"A041830"`` 처럼 알파벳 **접두**가 붙는다. 그것만 떼고 6자리를
    그대로 둔다.

    **알파벳을 무조건 지우면 안 된다.** KRX 코드에는 가운데에 알파벳이 들어가는
    것이 실재한다(2026-08-27 기준 55종목). 숫자만 남기는 옛 구현은
    ``0155E0``(해치텍) → ``001550``(조비) 로 **완전히 다른 회사 코드**를 만들었다.
    보유종목 차단이 걸린 실주문 경로라 조용히 넘길 자리가 아니다.

    거래소 접미(``"039490_NX"`` 같은 형식)는 **아직 처리하지 않는다**(AUDIT M5). 2026-12-07
    실서버 조회 스모크에서 ``kt00018`` 은 ``dmst_stex_tp`` 가 KRX·NXT 어느 쪽이든 ``"A"`` 접두
    6자리만 줬고 접미는 없었다. ``ka10075``(``stex_tp="0"``)·``ka10076`` 은 밤이라 행이 없어
    접미 여부를 보지 못했다 — 장중 스모크로 접미가 실재하는지 확인한 뒤에 바꾼다(이슈 #54).
    지금은 ``"005930_NX"`` → ``"5930NX"`` 처럼 어떤 종목과도 맞지 않는 값이 나온다.

    정수값 float(``5930.0``·``np.float64(5930.0)``)와 ``"5930.0"`` 같은 문자열은 소수부를
    떼고 정규화한다 — 결측이 섞인 pandas 열에서 코드가 float 로 오는 경우다.

    Args:
        code: 원본 종목코드(문자열·숫자·None).

    Returns:
        6자리 코드. 남는 글자가 없으면 빈 문자열.
    """
    if isinstance(code, float) and code.is_integer():
        # 결측이 섞인 pandas 열은 코드가 float 로 온다. str(5930.0) 의 "." 만 지우면
        # "59300" → "059300" 처럼 **다른 종목**이 된다(D17). 정수로 먼저 되돌린다.
        code = int(code)
    text = str(code if code is not None else "").strip().upper()
    # 같은 이유로 문자열 "5930.0"(CSV 등)도 소수부 0 을 먼저 뗀다.
    text = _TRAILING_ZERO_DECIMAL.sub("", text)
    text = "".join(ch for ch in text if ch.isalnum())
    if not text:
        return ""
    # 7자리 + 알파벳 접두 = kt00018 형식("A041830"). 접두 한 글자만 뗀다.
    if len(text) == 7 and text[0].isalpha():
        text = text[1:]
    if len(text) > 6:
        text = text[-6:]
    # 숫자만인 코드는 6자리로 채운다("41830" → "041830"). 알파벳이 섞인 코드는
    # 이미 6자리 규격이라 그대로 둔다.
    return text.zfill(6) if text.isdigit() else text


def is_valid_code(code: Any) -> bool:
    """정규화 **없이** 이미 6자리 KRX 코드 형식인지(숫자·대문자 6자).

    Args:
        code: 검사할 값.

    Returns:
        6자리 숫자·대문자 문자열이면 True.
    """
    return isinstance(code, str) and bool(_CODE_RE.match(code))
