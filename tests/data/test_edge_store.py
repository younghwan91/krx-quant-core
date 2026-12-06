"""data.store.ColumnStore 경계 — 경로 가드·빈 키·세대 교체·손상 메타·디스크 쓰기 실패."""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path

import numpy as np
import pytest

from krx_quant_core.data import store as store_mod
from krx_quant_core.data.store import ColumnStore, default_root


def test_default_root_env_override_and_fallback(tmp_path, monkeypatch):
    monkeypatch.setenv("KQC_DATA", str(tmp_path))
    assert default_root() == tmp_path
    assert ColumnStore("x").root == tmp_path
    monkeypatch.delenv("KQC_DATA")
    assert default_root() == Path.home() / ".kqc" / "data"


def test_path_layout_and_version(tmp_path):
    assert ColumnStore("ds", root=tmp_path).path("k") == tmp_path / "ds" / "v1" / "k"
    assert ColumnStore("ds", version=3, root=tmp_path).path("k") == tmp_path / "ds" / "v3" / "k"
    assert ColumnStore("ds", version="2", root=tmp_path).version == 2  # type: ignore[arg-type]


@pytest.mark.parametrize("bad", ["", "a/b", ".hidden", "..", "a\0b"])
def test_bad_path_components_rejected(tmp_path, bad):
    with pytest.raises(ValueError, match="bad store path component"):
        ColumnStore(bad, root=tmp_path)
    st = ColumnStore("ok", root=tmp_path)
    with pytest.raises(ValueError, match="bad store path component"):
        st.path(bad)


def test_missing_key_is_empty_not_error(tmp_path):
    st = ColumnStore("x", root=tmp_path)
    assert st.meta("nope") is None
    assert st.columns("nope") == set()
    assert st.has("nope", []) is True  # 빈 요구는 언제나 충족
    assert st.has("nope", ["a"]) is False
    with pytest.raises(KeyError):
        st.read("nope", ["a"])


def test_corrupt_meta_is_treated_as_missing(tmp_path):
    st = ColumnStore("x", root=tmp_path)
    st.path("k").mkdir(parents=True)
    (st.path("k") / "meta.json").write_text("{not json", encoding="utf-8")
    assert st.meta("k") is None
    assert st.columns("k") == set()
    with pytest.raises(KeyError):
        st.read("k", ["a"])


def test_length_mismatch_rejected_before_touching_disk(tmp_path):
    st = ColumnStore("x", root=tmp_path)
    with pytest.raises(ValueError, match="differ in length"):
        st.write("k", {"a": np.zeros(3), "b": np.zeros(4)})
    assert not st.path("k").exists()


def test_aux_only_write_then_rows_fixed_by_first_column_write(tmp_path):
    st = ColumnStore("x", root=tmp_path)
    st.write("k", {}, aux={"idx": np.arange(2)})
    assert st.meta("k")["rows"] is None
    st.write("k", {"a": np.arange(5, dtype=np.int32)})
    meta = st.meta("k")
    assert meta["rows"] == 5
    assert meta["columns"]["a"] == np.dtype(np.int32).str
    assert st.columns("k") == {"idx", "a"}
    with pytest.raises(ValueError):
        st.write("k", {"b": np.zeros(4)})


def test_zero_row_columns_still_pin_the_row_count(tmp_path):
    st = ColumnStore("x", root=tmp_path)
    st.write("k", {"a": np.zeros(0)})
    assert st.meta("k")["rows"] == 0
    st.write("k", {"b": np.zeros(0, dtype=np.int8)})
    with pytest.raises(ValueError, match="rows != stored 0"):
        st.write("k", {"c": np.zeros(3)})
    assert len(st.read("k", ["a", "b"], mmap=False)["b"]) == 0


def test_append_merges_info_and_keeps_generation(tmp_path):
    st = ColumnStore("x", root=tmp_path)
    st.write("k", {"a": np.ones(2)}, info={"src": "db", "asof": date(2026, 8, 17)})
    st.write("k", {"b": np.ones(2)}, info={"v": 1})
    meta = st.meta("k")
    assert meta["gen"] == 0
    assert meta["info"] == {"src": "db", "asof": "2026-08-17", "v": 1}  # date → str


def test_replace_bumps_generation_drops_old_columns_and_prunes(tmp_path):
    st = ColumnStore("x", root=tmp_path)
    st.write("k", {"a": np.arange(3)}, info={"old": True})
    for i in range(3):
        st.write("k", {"b": np.full(4 + i, i)}, replace=True)
    meta = st.meta("k")
    assert meta["gen"] == 3 and meta["rows"] == 6 and meta["info"] == {}
    assert st.columns("k") == {"b"}
    gens = sorted(p.name for p in st.path("k").glob("g*") if p.is_dir())
    assert gens == ["g2", "g3"]  # 직전 세대 하나만 남긴다
    np.testing.assert_array_equal(st.read("k", ["b"])["b"], np.full(6, 2))


def test_read_without_mmap_is_a_writable_copy(tmp_path):
    st = ColumnStore("x", root=tmp_path)
    st.write("k", {"a": np.arange(4, dtype=np.int64)})
    got = st.read("k", ["a"], mmap=False)["a"]
    assert not isinstance(got, np.memmap)
    got[0] = 99
    np.testing.assert_array_equal(st.read("k", ["a"])["a"], np.arange(4))


def test_read_unknown_or_unsafe_column(tmp_path):
    st = ColumnStore("x", root=tmp_path)
    st.write("k", {"a": np.arange(2)})
    with pytest.raises(FileNotFoundError):
        st.read("k", ["missing"])
    with pytest.raises(ValueError, match="bad store path component"):
        st.read("k", [".a"])


def test_object_dtype_aux_rejected(tmp_path):
    st = ColumnStore("x", root=tmp_path)
    with pytest.raises(TypeError, match="object dtype"):
        st.write("k", {}, aux={"names": np.array(["a", None], dtype=object)})


def test_locked_write_inside_lock(tmp_path):
    st = ColumnStore("x", root=tmp_path)
    with st.lock("k"):
        st.write("k", {"a": np.arange(3)}, locked=True)
    assert (st.path("k") / ".lock").exists()
    assert st.has("k", ["a"])


def test_failed_meta_swap_leaves_previous_generation_readable(tmp_path, monkeypatch):
    st = ColumnStore("x", root=tmp_path)
    st.write("k", {"a": np.arange(3)})
    real_replace = os.replace

    def flaky_replace(src, dst):
        if str(dst).endswith("meta.json"):
            raise OSError("disk full")
        return real_replace(src, dst)

    monkeypatch.setattr(store_mod.os, "replace", flaky_replace)
    with pytest.raises(OSError, match="disk full"):
        st.write("k", {"a": np.arange(5) * 10}, replace=True)
    meta = st.meta("k")
    assert meta["gen"] == 0 and meta["rows"] == 3
    np.testing.assert_array_equal(st.read("k", ["a"])["a"], np.arange(3))
    # 잠금은 예외 뒤에도 풀려 있어야 한다(같은 프로세스의 다음 쓰기가 막히지 않음).
    monkeypatch.undo()
    st.write("k", {"b": np.arange(3)})
    assert st.columns("k") == {"a", "b"}
