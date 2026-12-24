"""stats.trials 경계 — 빈 배치·배치 안 중복·지문 형식·지문 없는 줄·note 생략."""

from __future__ import annotations

import json
import string
from datetime import date

from krx_quant_core.stats.trials import (
    LEDGER_NAME,
    config_fingerprint,
    count_trials,
    ledger_path,
    read_trials,
    record_trial,
    record_trials,
)

CFG_A = {"window": 8, "stop": 0.10}
CFG_B = {"window": 8, "stop": 0.20}


def test_empty_batch_writes_nothing(tmp_path):
    assert record_trials("x", [], logs_dir=tmp_path) == []
    assert not (tmp_path / "x").exists()
    assert count_trials("x", logs_dir=tmp_path) == 0


def test_duplicates_inside_one_batch_are_written_once(tmp_path):
    fps = record_trials("x", [CFG_A, CFG_B, CFG_A], logs_dir=tmp_path)
    assert fps == [config_fingerprint(CFG_A), config_fingerprint(CFG_B), config_fingerprint(CFG_A)]
    lines = ledger_path("x", logs_dir=tmp_path).read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert count_trials("x", logs_dir=tmp_path) == 2


def test_record_trial_returns_the_fingerprint(tmp_path):
    assert record_trial("x", CFG_A, logs_dir=tmp_path) == config_fingerprint(CFG_A)
    # 재기록도 같은 지문을 돌려준다(쓰지는 않음)
    assert record_trial("x", CFG_A, logs_dir=tmp_path) == config_fingerprint(CFG_A)
    assert len(read_trials("x", logs_dir=tmp_path)) == 1


def test_fingerprint_is_16_hex_and_value_sensitive():
    fp = config_fingerprint(CFG_A)
    assert len(fp) == 16 and set(fp) <= set(string.hexdigits.lower())
    assert config_fingerprint(CFG_B) != fp
    assert config_fingerprint({}) == config_fingerprint({})
    # 중첩 dict 도 키 순서에 흔들리지 않는다
    nested = config_fingerprint({"o": {"a": 1, "b": 2}})
    assert nested == config_fingerprint({"o": {"b": 2, "a": 1}})


def test_fingerprint_stringifies_non_json_values():
    assert config_fingerprint({"d": date(2026, 8, 17)}) == config_fingerprint({"d": "2026-08-17"})


def test_empty_note_is_omitted(tmp_path):
    record_trial("x", CFG_A, logs_dir=tmp_path, note="")
    record_trial("x", CFG_B, logs_dir=tmp_path, note=None)
    rows = read_trials("x", logs_dir=tmp_path)
    assert all("note" not in r for r in rows)
    assert [r["config"] for r in rows] == [CFG_A, CFG_B]


def test_line_without_fingerprint_is_read_but_not_counted(tmp_path):
    p = ledger_path("x", logs_dir=tmp_path)
    p.parent.mkdir(parents=True)
    p.write_text(json.dumps({"config": {"hand": "written"}}) + "\n   \n", encoding="utf-8")
    record_trial("x", CFG_A, logs_dir=tmp_path)
    assert count_trials("x", logs_dir=tmp_path) == 1
    rows = read_trials("x", logs_dir=tmp_path)
    assert len(rows) == 2 and rows[0] == {"config": {"hand": "written"}}


def test_ledger_path_accepts_str_and_names_file():
    assert ledger_path("lbl", logs_dir="/tmp/logs").as_posix() == f"/tmp/logs/lbl/{LEDGER_NAME}"
    assert LEDGER_NAME == "TRIALS.jsonl"


def test_non_object_json_lines_are_skipped_not_fatal(tmp_path):
    """JSON 이지만 dict 가 아닌 줄(AUDIT L2) — 예전엔 count_trials 가 TypeError 로 죽었다."""
    p = ledger_path("x", logs_dir=tmp_path)
    p.parent.mkdir(parents=True)
    p.write_text(
        "[1, 2]\n"
        '"x"\n'
        "3\n"
        "null\n"
        '{"fingerprint": ["not", "hashable"]}\n',
        encoding="utf-8",
    )
    assert count_trials("x", logs_dir=tmp_path) == 0
    record_trial("x", CFG_A, logs_dir=tmp_path)
    record_trial("x", CFG_A, logs_dir=tmp_path)  # 중복 제거도 그대로
    assert count_trials("x", logs_dir=tmp_path) == 1


def test_append_after_torn_line_does_not_lose_the_new_trial(tmp_path):
    for i in range(3):
        record_trial("a", {"i": i}, logs_dir=tmp_path)
    path = ledger_path("a", logs_dir=tmp_path)
    path.write_bytes(path.read_bytes()[:-10])  # 마지막 행을 쓰다가 끊겼다
    record_trial("a", {"i": 99}, logs_dir=tmp_path)
    assert count_trials("a", logs_dir=tmp_path) == 3  # 온전한 둘 + 새 것
