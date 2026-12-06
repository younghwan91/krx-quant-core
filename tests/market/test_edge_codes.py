"""market.codes — 종목코드 정규화·형식 검사·시장 표기 파싱의 경계."""

from __future__ import annotations

import pytest

from krx_quant_core.market.codes import Market, is_valid_code, normalize_code


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("005930", "005930"),
        ("  005930 ", "005930"),
        ("A041830", "041830"),   # kt00018 알파벳 접두
        ("a041830", "041830"),   # 소문자 접두도 대문자화 후 뗀다
        ("A-041830", "041830"),  # 영숫자 아닌 문자는 먼저 지운다
        ("41830", "041830"),     # 숫자만이면 6자리로 채운다
        (5930, "005930"),        # int 도 받는다
        ("0155e0", "0155E0"),    # 가운데 알파벳 코드는 숫자만 남기지 않는다
        ("A0155E0", "0155E0"),
    ],
)
def test_normalize_code(raw, expected):
    assert normalize_code(raw) == expected


@pytest.mark.parametrize("raw", [None, "", "   ", "---"])
def test_normalize_code_empty_inputs_give_empty_string(raw):
    assert normalize_code(raw) == ""


def test_normalize_code_is_idempotent():
    for raw in ("A041830", "41830", "0155e0", "005930"):
        once = normalize_code(raw)
        assert normalize_code(once) == once
        assert is_valid_code(once)


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("005930", True),
        ("0155E0", True),
        ("0155e0", False),   # 정규화 없이 본다 — 소문자는 형식 위반
        ("05930", False),
        ("0059300", False),
        ("A041830", False),
        ("", False),
        (5930, False),        # 문자열만
        (None, False),
    ],
)
def test_is_valid_code(code, expected):
    assert is_valid_code(code) is expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("KOSPI", Market.KOSPI),
        ("kospi", Market.KOSPI),
        (" 거래소 ", Market.KOSPI),
        ("유가증권", Market.KOSPI),
        ("코스피", Market.KOSPI),
        ("kosdaq", Market.KOSDAQ),
        ("코스닥", Market.KOSDAQ),
        ("Konex", Market.KONEX),
        ("코넥스", Market.KONEX),
        (Market.KOSDAQ, Market.KOSDAQ),
    ],
)
def test_market_parse_aliases(raw, expected):
    assert Market.parse(raw) is expected


@pytest.mark.parametrize("raw", ["NASDAQ", "", None, "KOSPI200"])
def test_market_parse_unknown_raises(raw):
    with pytest.raises(ValueError, match="unknown KRX market"):
        Market.parse(raw)


def test_market_is_str_enum():
    assert Market.KOSPI == "KOSPI"
    assert str(Market.KOSDAQ) == "KOSDAQ"
    assert {m.value for m in Market} == {"KOSPI", "KOSDAQ", "KONEX"}
