"""종목코드 정규화·형식 검사·시장 구분 — 실주문 경로(보유종목 차단)에서 쓰는 동작을 고정한다."""

from __future__ import annotations

import numpy as np
import pytest

from krx_quant_core.market.codes import Market, is_valid_code, normalize_code

# ---- normalize_code -----------------------------------------------------------


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("A041830", "041830"),  # kt00018 응답의 알파벳 접두 한 글자만 뗀다
        ("a041830", "041830"),  # 소문자 접두도 대문자로 올린 뒤 뗀다
        ("41830", "041830"),  # 숫자만이면 6자리로 채운다
        (41830, "041830"),  # int 도 받는다
        ("005930", "005930"),
        (" 005930 ", "005930"),  # 앞뒤 공백
        ("0155E0", "0155E0"),  # 가운데 알파벳은 지우지 않는다(해치텍 ≠ 조비 001550)
        ("0155e0", "0155E0"),  # 소문자는 대문자로
        ("A0155E0", "0155E0"),  # 접두 + 알파벳 코드
        ("005-930", "005930"),  # 영숫자가 아닌 문자는 버린다
        (None, ""),
        ("", ""),
        ("   ", ""),
    ],
)
def test_normalize_code(raw, expected):
    assert normalize_code(raw) == expected


def test_normalize_code_never_strips_inner_letters():
    # 옛 구현(숫자만 남기기)으로 돌아가면 다른 회사 코드가 된다 — 사고 재발 방지.
    assert normalize_code("0155E0") != "001550"


@pytest.mark.parametrize("raw", ["A041830", "41830", 41830, "0155E0", " 005930 "])
def test_normalize_code_output_is_valid_and_idempotent(raw):
    once = normalize_code(raw)
    assert is_valid_code(once)
    assert normalize_code(once) == once


# ---- is_valid_code ------------------------------------------------------------


@pytest.mark.parametrize(
    "code,expected",
    [
        ("005930", True),
        ("0155E0", True),
        ("5930", False),  # 6자리가 아니다 — 정규화하지 않는다
        ("a05930", False),  # 소문자는 형식 밖
        ("A041830", False),  # 접두 붙은 7자리
        (" 005930", False),  # 공백도 정규화하지 않는다
        ("00593!", False),
        ("", False),
        (5930, False),  # str 만
        (5930.0, False),
        (None, False),
    ],
)
def test_is_valid_code(code, expected):
    assert is_valid_code(code) is expected


# ---- Market.parse -------------------------------------------------------------


@pytest.mark.parametrize(
    "value,expected",
    [
        ("거래소", Market.KOSPI),
        ("유가증권", Market.KOSPI),
        ("코스피", Market.KOSPI),
        ("KOSPI", Market.KOSPI),
        ("kospi", Market.KOSPI),
        ("코스닥", Market.KOSDAQ),
        ("kosdaq", Market.KOSDAQ),
        ("KosDaq", Market.KOSDAQ),
        (" 코스닥 ", Market.KOSDAQ),
        ("코넥스", Market.KONEX),
        ("konex", Market.KONEX),
        (Market.KONEX, Market.KONEX),
    ],
)
def test_market_parse(value, expected):
    assert Market.parse(value) is expected


@pytest.mark.parametrize("value", ["NASDAQ", "", "코스닥150", None, 1])
def test_market_parse_unknown_raises(value):
    with pytest.raises(ValueError, match="unknown KRX market"):
        Market.parse(value)


def test_market_values_are_upper_english():
    assert [m.value for m in Market] == ["KOSPI", "KOSDAQ", "KONEX"]
    assert Market.KOSDAQ == "KOSDAQ"


# ---- normalize_code: float 로 온 코드 (D17) ------------------------------------


@pytest.mark.parametrize(
    "raw,expected",
    [
        (5930.0, "005930"),  # 예전엔 "059300" — 다른 종목
        (41830.0, "041830"),
        (np.float64(5930.0), "005930"),
        (np.float32(5930.0), "005930"),
        ("5930.0", "005930"),  # CSV 에서 읽은 문자열
        ("005930.00", "005930"),
        (" 5930.0 ", "005930"),
    ],
)
def test_normalize_code_float_inputs_keep_the_same_company(raw, expected):
    assert normalize_code(raw) == expected


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("005930", "005930"),
        (5930, "005930"),
        ("A041830", "041830"),
        ("0155E0", "0155E0"),
        ("5930.5", "059305"),  # 소수부가 0 이 아니면 예전 그대로(코드가 아닌 값)
        (None, ""),
    ],
)
def test_normalize_code_non_float_inputs_unchanged(raw, expected):
    assert normalize_code(raw) == expected
