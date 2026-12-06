"""runtime.pins 경계 — 선택 의존성·환경 마커·맨 이름 요구·밑줄 이름·손상 TOML·표 서식."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from krx_quant_core.runtime import pins


def _write(d: Path, pyproject: str | None = None, lock: str | None = None) -> Path:
    d.mkdir(parents=True, exist_ok=True)
    if pyproject is not None:
        (d / "pyproject.toml").write_text(pyproject, encoding="utf-8")
    if lock is not None:
        (d / "uv.lock").write_text(lock, encoding="utf-8")
    return d


@pytest.mark.parametrize(
    ("v", "expected"),
    [("", ()), ("v1.2", ()), ("1.x.3", (1,)), (" 10.0 ", (10, 0)), ("0.9.0.post1", (0, 9, 0))],
)
def test_parse_version_edges(v, expected):
    assert pins.parse_version(v) == expected


def test_parse_version_is_numeric_not_lexicographic():
    assert pins.parse_version("0.10.0") > pins.parse_version("0.9.9")


def test_requirement_found_in_optional_dependencies(tmp_path):
    d = _write(
        tmp_path / "r",
        '[project]\nname = "r"\ndependencies = ["numpy"]\n'
        '[project.optional-dependencies]\nresearch = ["krx_quant_core==0.7.0"]\n',
    )
    assert pins.read_pin(d).requirement == "==0.7.0"


def test_env_marker_is_stripped(tmp_path):
    d = _write(
        tmp_path / "r",
        '[project]\nname = "r"\n'
        "dependencies = [\"krx-quant-core == 0.8.0 ; python_version >= '3.11'\"]\n",
    )
    assert pins.read_pin(d).requirement == "== 0.8.0"


def test_bare_requirement_is_empty_string_not_none(tmp_path):
    d = _write(tmp_path / "r", '[project]\nname = "r"\ndependencies = ["krx-quant-core"]\n')
    p = pins.read_pin(d)
    assert p.requirement == ""
    assert p.behind("9.9.9") is False  # 잠긴 버전도 == 핀도 없으면 알 수 없음
    text, behind = pins.format_table([p], current="1.0.0")
    assert behind == 0
    assert "(any)" in text and "no uv.lock" in text


def test_pyproject_without_project_table(tmp_path):
    d = _write(tmp_path / "r", '[tool.something]\nx = 1\n')
    assert pins.read_pin(d).requirement is None


def test_lock_matches_underscore_name_and_missing_version(tmp_path):
    lock = 'version = 1\n\n[[package]]\nname = "krx_quant_core"\nversion = "0.6.2"\n'
    d = _write(tmp_path / "r", lock=lock)
    assert pins.read_pin(d).locked == "0.6.2"
    e = _write(tmp_path / "s", lock='version = 1\n\n[[package]]\nname = "krx-quant-core"\n')
    assert pins.read_pin(e).locked is None


def test_malformed_toml_raises(tmp_path):
    d = _write(tmp_path / "r", "[project\nname = ")
    with pytest.raises(tomllib.TOMLDecodeError):
        pins.read_pin(d)


def test_behind_prefers_locked_over_requirement():
    p = pins.Pin(repo="r", requirement="==0.4.0", locked="0.9.0")
    assert p.behind("0.9.0") is False
    q = pins.Pin(repo="r", requirement="==0.4.0", locked=None)
    assert q.behind("0.9.0") is True
    assert pins.Pin(repo="r", requirement=">=0.4", locked=None).behind("0.9.0") is False


def test_read_pins_explicit_list_skips_missing_and_files(tmp_path):
    _write(tmp_path / "a", '[project]\nname = "a"\ndependencies = []\n')
    (tmp_path / "f").write_text("not a dir", encoding="utf-8")
    got = pins.read_pins(tmp_path, ["a", "missing", "f"])
    assert [p.repo for p in got] == ["a"]
    assert got[0] == pins.Pin(repo="a", requirement=None, locked=None)


def test_format_table_empty_and_not_a_dependency():
    text, behind = pins.format_table([], current="1.2.3")
    assert behind == 0
    assert text.splitlines()[0] == "krx-quant-core here: 1.2.3"
    assert len(text.splitlines()) == 2
    text, behind = pins.format_table([pins.Pin("x", None, None)], current="1.2.3")
    assert behind == 0 and "not a dependency" in text


@pytest.mark.parametrize(
    "dep",
    [
        "krx-quant-core-tools==1.0",
        "krx_quant_core_extra>=2",
        "krx-quant-core.x==1",
        "krx-quant-corex",
    ],
)
def test_other_package_with_same_prefix_is_not_this_package(tmp_path, dep):
    """이름 경계(AUDIT L9) — 접두가 같은 다른 패키지를 이 패키지 핀으로 읽지 않는다."""
    d = _write(tmp_path / "r", f'[project]\nname = "r"\ndependencies = ["{dep}"]\n')
    assert pins.read_pin(d).requirement is None


def test_prefixed_package_listed_before_real_pin_is_skipped(tmp_path):
    d = _write(
        tmp_path / "r",
        '[project]\nname = "r"\n'
        'dependencies = ["krx-quant-core-tools==1.0", "krx-quant-core[fast]==0.9.0"]\n',
    )
    assert pins.read_pin(d).requirement == "==0.9.0"


@pytest.mark.parametrize(
    ("dep", "spec"),
    [
        ("krx-quant-core==0.9.0", "==0.9.0"),
        ("krx_quant_core ==0.9.0", "==0.9.0"),
        ("krx-quant-core[fast,db]==0.9.0", "==0.9.0"),
        ("krx-quant-core>=0.8; python_version >= '3.11'", ">=0.8"),
        ("krx-quant-core @ git+https://example.invalid/x@v0.9.0", "@ git+https://example.invalid/x@v0.9.0"),
    ],
)
def test_real_pin_forms_still_parse(tmp_path, dep, spec):
    d = _write(tmp_path / "r", f'[project]\nname = "r"\ndependencies = ["{dep}"]\n')
    assert pins.read_pin(d).requirement == spec
