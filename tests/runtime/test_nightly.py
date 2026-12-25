"""runtime.nightly — research/nightly.toml job 격리 실행."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from datetime import date
from pathlib import Path

import pytest

from krx_quant_core.runtime import RunRefused
from krx_quant_core.runtime import nightly as ni

MONDAY = date(2026, 9, 14)
SATURDAY = date(2026, 9, 19)

TOML = """
[[job]]
name = "ok-job"
cmd = ["true"]

[[job]]
name = "fail-job"
cmd = ["false"]

[[job]]
name = "slow-job"
cmd = ["sleep", "5"]
timeout_min = 0.01
"""


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "research").mkdir(parents=True)
    (repo / "research" / "nightly.toml").write_text(TOML, encoding="utf-8")
    return repo


def _sim(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("krx_quant_core.runtime.host.socket.gethostname", lambda: "simnode")


def test_load_jobs_parses_toml(tmp_path):
    repo = _repo(tmp_path)
    jobs = ni.load_jobs(repo)
    assert [j.name for j in jobs] == ["ok-job", "fail-job", "slow-job"]
    assert jobs[0].cmd == ["true"]
    assert jobs[0].timeout_min == 60
    assert jobs[0].weekdays_only is True
    assert jobs[2].timeout_min == 0.01


def test_load_jobs_missing_file_is_empty(tmp_path):
    assert ni.load_jobs(tmp_path) == []


def test_run_nightly_isolates_success_failure_timeout(tmp_path, monkeypatch):
    _sim(monkeypatch)
    repo = _repo(tmp_path)
    out = tmp_path / "out"
    results = ni.run_nightly(repo, out_root=out, today=MONDAY)
    by_name = {r.name: r for r in results}

    assert by_name["ok-job"].rc == 0
    assert by_name["ok-job"].timed_out is False
    assert by_name["ok-job"].skipped is None

    assert by_name["fail-job"].rc == 1
    assert by_name["fail-job"].timed_out is False

    assert by_name["slow-job"].timed_out is True
    assert by_name["slow-job"].secs < 4  # 0.01min=0.6s 타임아웃, sleep 5 까지 안 기다림

    summary = json.loads((out / "2026-09-14" / "repo.json").read_text(encoding="utf-8"))
    assert {row["name"] for row in summary} == {"ok-job", "fail-job", "slow-job"}
    for log_name in ("repo-ok-job.log", "repo-fail-job.log", "repo-slow-job.log"):
        assert (out / "2026-09-14" / log_name).exists()


def test_run_nightly_weekend_skips_weekdays_only(tmp_path, monkeypatch):
    _sim(monkeypatch)
    repo = _repo(tmp_path)
    out = tmp_path / "out"
    results = ni.run_nightly(repo, out_root=out, today=SATURDAY)
    assert all(r.skipped == "weekend" for r in results)
    assert all(r.rc is None and r.timed_out is False for r in results)


def test_run_nightly_only_filters_to_single_job(tmp_path, monkeypatch):
    _sim(monkeypatch)
    repo = _repo(tmp_path)
    out = tmp_path / "out"
    results = ni.run_nightly(repo, out_root=out, today=MONDAY, only="ok-job")
    assert [r.name for r in results] == ["ok-job"]
    assert results[0].rc == 0


def test_run_nightly_only_keeps_other_jobs_summary_rows(tmp_path, monkeypatch):
    """``--only`` 재실행은 그 job 행만 바꾸고 그날 다른 job 행은 남긴다(AUDIT L7)."""
    _sim(monkeypatch)
    repo = _repo(tmp_path)
    out = tmp_path / "out"
    ni.run_nightly(repo, out_root=out, today=MONDAY)
    summary = out / "2026-09-14" / "repo.json"
    before = json.loads(summary.read_text(encoding="utf-8"))
    assert [r["name"] for r in before] == ["ok-job", "fail-job", "slow-job"]

    toml = repo / "research" / "nightly.toml"
    toml.write_text(TOML.replace('["false"]', '["true"]'), encoding="utf-8")
    ni.run_nightly(repo, out_root=out, today=MONDAY, only="fail-job")
    after = json.loads(summary.read_text(encoding="utf-8"))
    assert [r["name"] for r in after] == ["ok-job", "fail-job", "slow-job"]  # 순서 그대로
    assert after[0] == before[0] and after[2] == before[2]
    assert before[1]["rc"] == 1 and after[1]["rc"] == 0
    # 상태표도 그날 세 job 을 다 본다
    names = {s.name for s in ni.read_status(out, today=MONDAY)}
    assert names == {"ok-job", "fail-job", "slow-job"}
    assert not list(summary.parent.glob("*.tmp")), "임시 파일이 남으면 안 된다"


def test_run_nightly_only_appends_job_missing_from_summary(tmp_path, monkeypatch):
    _sim(monkeypatch)
    repo = _repo(tmp_path)
    out = tmp_path / "out"
    ni.run_nightly(repo, out_root=out, today=MONDAY, only="ok-job")
    ni.run_nightly(repo, out_root=out, today=MONDAY, only="fail-job")
    rows = json.loads((out / "2026-09-14" / "repo.json").read_text(encoding="utf-8"))
    assert [r["name"] for r in rows] == ["ok-job", "fail-job"]


def test_run_nightly_only_overwrites_unreadable_summary(tmp_path, monkeypatch):
    _sim(monkeypatch)
    repo = _repo(tmp_path)
    out = tmp_path / "out"
    (out / "2026-09-14").mkdir(parents=True)
    (out / "2026-09-14" / "repo.json").write_text("{broken", encoding="utf-8")
    ni.run_nightly(repo, out_root=out, today=MONDAY, only="ok-job")
    rows = json.loads((out / "2026-09-14" / "repo.json").read_text(encoding="utf-8"))
    assert [r["name"] for r in rows] == ["ok-job"]


def test_run_nightly_full_run_summary_bytes_unchanged(tmp_path, monkeypatch):
    """``--only`` 없는 실행의 요약 바이트는 예전 그대로(병합 없이 전체를 쓴다)."""
    _sim(monkeypatch)
    repo = _repo(tmp_path)
    out = tmp_path / "out"
    (out / SATURDAY.isoformat()).mkdir(parents=True)
    stale = '[{"name": "stale"}]\n'
    (out / SATURDAY.isoformat() / "repo.json").write_text(stale, encoding="utf-8")
    ni.run_nightly(repo, out_root=out, today=SATURDAY)
    expected = (
        "[\n"
        + ",\n".join(
            "  {\n"
            f'    "name": "{n}",\n'
            '    "rc": null,\n    "secs": 0.0,\n    "timed_out": false,\n'
            '    "skipped": "weekend"\n  }'
            for n in ("ok-job", "fail-job", "slow-job")
        )
        + "\n]\n"
    )
    assert (out / SATURDAY.isoformat() / "repo.json").read_text(encoding="utf-8") == expected


def test_run_nightly_dry_run_does_not_execute(tmp_path, monkeypatch):
    _sim(monkeypatch)
    repo = _repo(tmp_path)
    out = tmp_path / "out"
    results = ni.run_nightly(repo, out_root=out, today=MONDAY, dry_run=True)
    assert all(r.skipped == "dry-run" for r in results)
    assert all(r.rc is None for r in results)
    assert not (out / "2026-09-14" / "repo-ok-job.log").exists()


def test_run_nightly_bad_executable_does_not_block_next_job(tmp_path, monkeypatch):
    """cmd 의 실행 파일이 없어도 — job 하나만 실패로 남고 다음 job 은 돌고 요약도 써진다."""
    _sim(monkeypatch)
    repo = tmp_path / "repo"
    (repo / "research").mkdir(parents=True)
    (repo / "research" / "nightly.toml").write_text(
        """
[[job]]
name = "missing-executable"
cmd = ["/no/such/binary-xyz"]

[[job]]
name = "ok-job"
cmd = ["true"]
""",
        encoding="utf-8",
    )
    out = tmp_path / "out"
    results = ni.run_nightly(repo, out_root=out, today=MONDAY)
    by_name = {r.name: r for r in results}

    assert by_name["missing-executable"].rc != 0
    assert by_name["missing-executable"].timed_out is False
    assert by_name["ok-job"].rc == 0

    summary = json.loads((out / "2026-09-14" / "repo.json").read_text(encoding="utf-8"))
    assert {row["name"] for row in summary} == {"missing-executable", "ok-job"}


def test_run_nightly_only_unknown_job_raises_value_error(tmp_path, monkeypatch):
    _sim(monkeypatch)
    repo = _repo(tmp_path)
    with pytest.raises(ValueError, match="nope"):
        ni.run_nightly(repo, out_root=tmp_path / "out", today=MONDAY, only="nope")


def test_cli_nightly_bad_executable_is_exit_1(tmp_path, monkeypatch):
    _sim(monkeypatch)
    repo = tmp_path / "repo"
    (repo / "research").mkdir(parents=True)
    (repo / "research" / "nightly.toml").write_text(
        """
[[job]]
name = "missing-executable"
cmd = ["/no/such/binary-xyz"]

[[job]]
name = "ok-job"
cmd = ["true"]
""",
        encoding="utf-8",
    )
    from krx_quant_core.runtime import cli

    out = tmp_path / "out"
    monkeypatch.setattr(
        cli, "run_nightly", lambda repo_root, **kw: ni.run_nightly(repo, out_root=out, today=MONDAY)
    )
    assert cli.main(["nightly", str(repo)]) == 1


def test_run_nightly_refuses_off_simnode(tmp_path, monkeypatch):
    monkeypatch.setattr("krx_quant_core.runtime.host.socket.gethostname", lambda: "trader")
    repo = _repo(tmp_path)
    with pytest.raises(RunRefused, match="simnode"):
        ni.run_nightly(repo, out_root=tmp_path / "out", today=MONDAY)


def test_cli_nightly_exit_code(tmp_path, monkeypatch, capsys):
    """CLI 는 ``nightly.run_nightly`` 를 그대로 호출한다 — 실패 유무만 종료코드로 옮긴다."""
    from krx_quant_core.runtime import cli

    ok_results = [ni.JobResult(name="ok-job", rc=0, secs=0.1, timed_out=False)]
    bad_results = [
        ni.JobResult(name="ok-job", rc=0, secs=0.1, timed_out=False),
        ni.JobResult(name="fail-job", rc=1, secs=0.1, timed_out=False),
        ni.JobResult(name="slow-job", rc=None, secs=1.0, timed_out=True),
        ni.JobResult(name="weekend-job", rc=None, secs=0.0, timed_out=False, skipped="weekend"),
    ]

    calls = []
    monkeypatch.setattr(
        cli, "run_nightly", lambda repo_root, **kw: calls.append(kw) or ok_results
    )
    assert cli.main(["nightly", "repo", "--only", "ok-job"]) == 0
    assert calls[-1]["only"] == "ok-job" and calls[-1]["dry_run"] is False

    monkeypatch.setattr(cli, "run_nightly", lambda repo_root, **kw: bad_results)
    assert cli.main(["nightly", "repo"]) == 1  # 실패 2건이어도 최대 1
    out = capsys.readouterr().out
    assert "ok-job" in out and "fail-job" in out and "weekend" in out


# ----- 최종 리뷰(v0.5.0) --------------------------------------------------------


@pytest.mark.parametrize(
    ("body", "missing"),
    [('[[job]]\nname = "a"\ncmd = ["true"]\n\n[[job]]\ncmd = ["true"]\n', "name"),
     ('[[job]]\nname = "a"\n', "cmd")],
)
def test_load_jobs_missing_name_or_cmd_names_job_index(tmp_path, body, missing):
    (tmp_path / "research").mkdir()
    (tmp_path / "research" / "nightly.toml").write_text(body, encoding="utf-8")
    idx = 1 if missing == "name" else 0
    with pytest.raises(ValueError, match=rf"job\[{idx}\].*{missing}"):
        ni.load_jobs(tmp_path)


def test_run_nightly_missing_repo_root_raises(tmp_path, monkeypatch):
    _sim(monkeypatch)
    with pytest.raises(ValueError, match="repo_root"):
        ni.run_nightly(tmp_path / "nope", out_root=tmp_path / "out", today=MONDAY)


def test_run_nightly_summary_is_utf8(tmp_path, monkeypatch):
    _sim(monkeypatch)
    repo = tmp_path / "레포"
    (repo / "research").mkdir(parents=True)
    (repo / "research" / "nightly.toml").write_text(
        '[[job]]\nname = "잡"\ncmd = ["true"]\n', encoding="utf-8"
    )
    seen: list[object] = []
    real = Path.open

    def spy(self, mode="r", buffering=-1, encoding=None, errors=None, newline=None):
        if "x" in mode or "w" in mode:
            seen.append(encoding)
        return real(self, mode, buffering, encoding, errors, newline)

    # 요약은 임시 파일(open "x") → os.replace 로 쓴다(L7). 그 쓰기의 인코딩을 본다.
    monkeypatch.setattr(Path, "open", spy)
    ni.run_nightly(repo, out_root=tmp_path / "out", today=SATURDAY)
    assert seen == ["utf-8"]  # 로케일이 UTF-8 이 아닌 cron 환경에서도 한글 job 이름이 안 깨진다
    summary = tmp_path / "out" / SATURDAY.isoformat() / "레포.json"
    assert json.loads(summary.read_bytes().decode("utf-8"))[0]["name"] == "잡"


# ---- 실행 파일 해석(PATH) · 상태 읽기 -------------------------------------------------------


def test_augmented_path_appends_extra_dirs_after_current(monkeypatch):
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    got = ni.augmented_path().split(":")
    assert got[:2] == ["/usr/bin", "/bin"]
    assert str(Path.home() / ".local" / "bin") in got
    assert len(got) == len(set(got))  # 중복 없음


def test_run_nightly_finds_executable_outside_cron_path(tmp_path, monkeypatch):
    """cron PATH(/usr/bin:/bin) 밖의 ~/.local/bin 류 명령도 찾는다 — daytrade-it rc=127 사고."""
    _sim(monkeypatch)
    extra = tmp_path / "localbin"
    extra.mkdir()
    exe = extra / "my-uv"
    exe.write_text("#!/bin/sh\necho ran-with-path=$PATH\n", encoding="utf-8")
    exe.chmod(0o755)
    monkeypatch.setattr(ni, "EXTRA_PATH_DIRS", (str(extra),))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")

    repo = tmp_path / "repo"
    (repo / "research").mkdir(parents=True)
    (repo / "research" / "nightly.toml").write_text(
        '[[job]]\nname = "needs-path"\ncmd = ["my-uv"]\n',
        encoding="utf-8",
    )
    out = tmp_path / "out"
    (res,) = ni.run_nightly(repo, out_root=out, today=MONDAY)
    assert res.rc == 0
    log = (out / "2026-09-14" / "repo-needs-path.log").read_text(encoding="utf-8")
    assert str(extra) in log  # 자식에게도 보탠 PATH 가 넘어간다


def test_run_nightly_missing_executable_logs_searched_path(tmp_path, monkeypatch):
    _sim(monkeypatch)
    repo = tmp_path / "repo"
    (repo / "research").mkdir(parents=True)
    (repo / "research" / "nightly.toml").write_text(
        '[[job]]\nname = "nope"\ncmd = ["no-such-binary-xyz-123"]\n',
        encoding="utf-8",
    )
    out = tmp_path / "out"
    (res,) = ni.run_nightly(repo, out_root=out, today=MONDAY)
    assert res.rc == 127
    log = (out / "2026-09-14" / "repo-nope.log").read_text(encoding="utf-8")
    assert "executable not found: no-such-binary-xyz-123" in log
    assert "searched PATH=" in log


def _write_summary(out: Path, day: str, repo: str, rows: list[dict]) -> None:
    (out / day).mkdir(parents=True, exist_ok=True)
    (out / day / f"{repo}.json").write_text(json.dumps(rows), encoding="utf-8")


def test_read_status_groups_by_repo_job_and_counts_fail_streak(tmp_path):
    out = tmp_path / "nightly"
    ok = {"name": "smoke", "rc": 0, "secs": 1.0, "timed_out": False, "skipped": None}
    bad = {**ok, "rc": 127}
    to = {**ok, "rc": -9, "timed_out": True}
    skip = {**ok, "rc": None, "skipped": "weekend"}
    _write_summary(out, "2026-09-22", "dt", [ok])
    _write_summary(out, "2026-09-23", "dt", [bad])
    _write_summary(out, "2026-09-24", "dt", [bad])
    _write_summary(out, "2026-09-27", "dt", [skip])  # 주말 — 연속 실패 계산에서 건너뛴다
    _write_summary(out, "2026-09-24", "sc", [to, {**ok, "name": "sweep"}])
    (out / "junk").mkdir()  # 날짜가 아닌 디렉터리는 무시
    (out / "2026-09-25").mkdir()
    # 깨진 파일은 경고 후 건너뜀
    (out / "2026-09-25" / "dt.json").write_text("{not json", encoding="utf-8")

    warnings: list[str] = []
    rows = ni.read_status(out, days=30, today=date(2026, 9, 30), warn=warnings.append)
    by = {(r.repo, r.name): r for r in rows}
    assert set(by) == {("dt", "smoke"), ("sc", "smoke"), ("sc", "sweep")}
    dt = by[("dt", "smoke")]
    assert list(dt.by_date.items()) == [
        ("2026-09-22", "ok"),
        ("2026-09-23", "rc=127"),
        ("2026-09-24", "rc=127"),
        ("2026-09-27", "skipped:weekend"),
    ]
    assert dt.latest_failed is True
    assert dt.fail_streak == 2
    assert by[("sc", "smoke")].by_date["2026-09-24"] == "timeout"
    assert by[("sc", "sweep")].latest_failed is False
    assert by[("sc", "sweep")].fail_streak == 0
    assert warnings and "2026-09-25" in warnings[0]


def test_read_status_days_window_and_future_dates(tmp_path):
    out = tmp_path / "nightly"
    ok = {"name": "j", "rc": 0, "secs": 0, "timed_out": False, "skipped": None}
    for d in ("2026-09-20", "2026-09-21", "2026-09-22", "2026-10-09"):
        _write_summary(out, d, "r", [ok])
    (r,) = ni.read_status(out, days=2, today=date(2026, 9, 30))
    assert list(r.by_date) == ["2026-09-21", "2026-09-22"]


def test_read_status_missing_dir_is_empty(tmp_path):
    assert ni.read_status(tmp_path / "none") == []


# ----- 도중에 죽어도·dry-run 이어도 그날 실패가 남는다 -------------------------------


def _toml(tmp_path: Path, body: str) -> Path:
    repo = tmp_path / "repo"
    (repo / "research").mkdir(parents=True)
    (repo / "research" / "nightly.toml").write_text(body, encoding="utf-8")
    return repo


def test_dry_run_keeps_the_days_real_result(tmp_path, monkeypatch):
    _sim(monkeypatch)
    repo, out = _repo(tmp_path), tmp_path / "out"
    ni.run_nightly(repo, out_root=out, today=MONDAY, only="fail-job")
    ni.run_nightly(repo, out_root=out, today=MONDAY, dry_run=True)
    (status,) = ni.read_status(out, today=MONDAY)
    assert status.name == "fail-job" and status.latest_failed


@pytest.mark.parametrize("bad", ['cmd = ["echo", 20]', 'cmd = "echo hi"'])
def test_load_jobs_rejects_malformed_cmd_before_running(tmp_path, bad):
    repo = _toml(tmp_path, f'[[job]]\nname = "a"\ncmd = ["true"]\n[[job]]\nname = "b"\n{bad}\n')
    with pytest.raises(ValueError, match=r"job\[1\] cmd"):
        ni.load_jobs(repo)


def test_load_jobs_rejects_name_unusable_as_file(tmp_path):
    with pytest.raises(ValueError, match=r"job\[0\] name"):
        ni.load_jobs(_toml(tmp_path, '[[job]]\nname = "a/b"\ncmd = ["true"]\n'))


def test_sigterm_keeps_earlier_results_and_leaves_no_orphan(tmp_path):
    """두 번째 job 도중 SIGTERM — 첫 job 결과는 요약에 남고 돌던 자식은 죽는다."""
    pidfile = tmp_path / "pid"
    repo = _toml(
        tmp_path,
        '[[job]]\nname = "first"\ncmd = ["false"]\nweekdays_only = false\n'
        '[[job]]\nname = "second"\nweekdays_only = false\n'
        f"cmd = [\"sh\", \"-c\", \"echo $$ > {pidfile}.t; mv {pidfile}.t {pidfile}; "
        'exec sleep 60\"]\n',
    )
    code = (
        "import sys, krx_quant_core.runtime.host as h; h.socket.gethostname = lambda: 'simnode';"
        "from krx_quant_core.runtime.cli import main; sys.exit(main(sys.argv[1:]))"
    )
    env = {**os.environ, "HOME": str(tmp_path)}
    proc = subprocess.Popen([sys.executable, "-c", code, "nightly", str(repo)], env=env)
    try:
        deadline = time.monotonic() + 60
        while not pidfile.exists():
            assert proc.poll() is None and time.monotonic() < deadline
            time.sleep(0.05)
        proc.send_signal(signal.SIGTERM)
        assert proc.wait(timeout=30) == 128 + signal.SIGTERM
    finally:
        proc.kill()
    with pytest.raises(ProcessLookupError):
        os.kill(int(pidfile.read_text(encoding="utf-8")), 0)
    (summary,) = (tmp_path / ".kqc" / "nightly").glob("*/repo.json")
    rows = json.loads(summary.read_text(encoding="utf-8"))
    assert [(r["name"], r["rc"]) for r in rows] == [("first", 1)]
