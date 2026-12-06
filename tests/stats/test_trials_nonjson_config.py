"""numpy 정수·날짜가 든 config 도 시행 원장에 기록된다 (AUDIT_MASTER H6).

``start_run(final=True)`` 은 ``FINAL.lock`` 을 쓴 **뒤에** 원장을 쓴다.
원장 쓰기가 ``TypeError`` 로 죽으면 label 의 단 한 번 OOS 가 기록 없이 소진됐다.
``grid(x=np.arange(...))`` 스윕도 같은 원인이었다.
"""

from __future__ import annotations

import json
from datetime import date

import numpy as np

from krx_quant_core.stats.trials import (
    config_fingerprint,
    count_trials,
    ledger_path,
    read_trials,
    record_trial,
    record_trials,
)


def test_numpy_int_and_date_configs_are_recorded(tmp_path):
    cfgs = [{"hold": np.int64(5)}, {"start": date(2026, 1, 2)}]
    fps = record_trials("alpha", cfgs, logs_dir=tmp_path)
    assert fps == [config_fingerprint(c) for c in cfgs]
    assert count_trials("alpha", logs_dir=tmp_path) == 2
    rows = read_trials("alpha", logs_dir=tmp_path)
    assert [r["config"] for r in rows] == [{"hold": "5"}, {"start": "2026-01-02"}]


def test_recording_same_numpy_config_twice_counts_once(tmp_path):
    record_trial("alpha", {"hold": np.int64(5)}, logs_dir=tmp_path)
    record_trial("alpha", {"hold": np.int64(5)}, logs_dir=tmp_path)
    assert count_trials("alpha", logs_dir=tmp_path) == 1


def test_plain_json_rows_are_byte_identical(tmp_path):
    cfg = {"b": 2, "a": [1, 2.5], "name": "한글"}
    record_trial("alpha", cfg, logs_dir=tmp_path)
    line = ledger_path("alpha", logs_dir=tmp_path).read_text(encoding="utf-8")
    row = {"fingerprint": config_fingerprint(cfg), "config": cfg}
    assert line == json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n"
