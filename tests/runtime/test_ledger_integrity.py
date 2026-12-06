"""시행 원장·OOS 잠금 무결성(#56) — D14·D15·L6 과 정상 경로 파일 바이트 고정.

- D14: 상대 ``trials_dir`` 는 ``KQC_RUNS_ROOT`` 기준으로 풀린다(``kqc run`` 일회용 worktree 대비).
- D15: OOS 정의 없는 label 의 ``final=True`` 는 경고한다(v0.11.0 부터 거부).
- L6: 잠금 파일은 ``O_EXCL`` 로 만든다 — 동시에 둘이 만들면 하나만 이긴다.
- 정상 입력에서 ``RUNS.jsonl``·``TRIALS.jsonl``·``OOS.json``·``PREREG.lock``·``FINAL.lock`` 바이트를
  그대로 고정한다(골든 문자열은 수정 전 main 코드로 만든 것).
"""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
import types
import warnings
from datetime import datetime
from pathlib import Path

import pytest

from krx_quant_core.market.session import KST
from krx_quant_core.runtime import oos, runs
from krx_quant_core.runtime.gitstate import label_dir, resolve_trials_dir, runs_root

CFG = {"thr": 0.7, "hold": 300}


def _git_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    g = ["git", "-C", str(path), "-c", "core.hooksPath=/dev/null"]
    subprocess.run([*g, "init", "-q"], check=True)
    subprocess.run([*g, "config", "user.email", "t@example.com"], check=True)
    subprocess.run([*g, "config", "user.name", "t"], check=True)
    (path / "a.py").write_text("x = 1\n")
    subprocess.run([*g, "add", "a.py"], check=True)
    subprocess.run([*g, "commit", "-qm", "init"], check=True)
    return path


@pytest.fixture
def env(monkeypatch):
    monkeypatch.delenv("KQC_RUNS_ROOT", raising=False)
    monkeypatch.delenv("KR_QUANT_DB", raising=False)
    monkeypatch.setattr("krx_quant_core.runtime.host.socket.gethostname", lambda: "simnode")


# ── D14: 상대 trials_dir 와 KQC_RUNS_ROOT ───────────────────────────────────────────


def test_relative_trials_dir_follows_runs_root_env(env, tmp_path, monkeypatch):
    """``kqc run`` 모양: 코드는 일회용 worktree, 기록은 KQC_RUNS_ROOT(원래 체크아웃)."""
    wt = _git_repo(tmp_path / "wt")
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    monkeypatch.setenv("KQC_RUNS_ROOT", str(checkout))
    with runs.start_run("a", CFG, repo_root=wt, trials_dir="research/logs") as run:
        pass
    ledger = checkout / "research" / "logs" / "a" / "TRIALS.jsonl"
    assert ledger.exists()
    assert not (wt / "research" / "logs").exists(), "원장이 일회용 worktree 에 쌓이면 N 이 샌다"
    assert run.n_trials == 1
    # 다음 실행이 다른 worktree(다른 sha)여도 같은 원장을 이어 센다
    wt2 = _git_repo(tmp_path / "wt2")
    with runs.start_run("a", {**CFG, "hold": 301}, repo_root=wt2, trials_dir="research/logs") as r2:
        pass
    assert r2.n_trials == 2


def test_resolve_trials_dir_paths(env, tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    # 변수 없음 — 예전과 같은 경로(repo_root 기준)
    assert resolve_trials_dir(repo, "research/logs") == repo / "research" / "logs"
    assert resolve_trials_dir(repo, None) == runs_root(repo)
    absolute = tmp_path / "abs"
    assert resolve_trials_dir(repo, absolute) == absolute
    # 변수 있음 — 상대는 기록 루트 기준, 절대·None 은 그대로 규칙
    monkeypatch.setenv("KQC_RUNS_ROOT", str(tmp_path / "root"))
    assert resolve_trials_dir(repo, "research/logs") == tmp_path / "root" / "research" / "logs"
    assert resolve_trials_dir(repo, None) == tmp_path / "root" / "research" / "runs"
    assert resolve_trials_dir(repo, absolute) == absolute
    # 빈 문자열은 없는 것과 같다
    monkeypatch.setenv("KQC_RUNS_ROOT", "")
    assert resolve_trials_dir(repo, "research/logs") == repo / "research" / "logs"


# ── D15: OOS 정의 없는 label 의 final ─────────────────────────────────────────────


def test_final_without_oos_definition_warns(env, tmp_path):
    with pytest.warns(oos.OOSUndefinedWarning, match="v0.11.0"):
        oos.check("typo-label", "2026-09-08", "2026-09-15", repo_root=tmp_path, final=True)
    assert issubclass(oos.OOSUndefinedWarning, FutureWarning)
    # 아직은 통과만 한다 — 잠금 파일을 만들지 않는다
    assert not label_dir(tmp_path, "typo-label").exists()


def test_non_final_without_oos_definition_is_silent(env, tmp_path):
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        oos.check("a", "2026-09-08", "2026-09-15", repo_root=tmp_path)


def test_final_with_oos_definition_does_not_warn(env, tmp_path):
    oos.define_oos("a", "2026-09-08", "2026-09-15", repo_root=tmp_path)
    doc = tmp_path / "prereg.md"
    doc.write_text("rules", encoding="utf-8")
    oos.lock_prereg("a", doc, repo_root=tmp_path)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        oos.check("a", "2026-09-08", "2026-09-15", repo_root=tmp_path, final=True)
        oos.check("a", "2026-08-01", "2026-08-15", repo_root=tmp_path, final=True)


def test_start_run_final_without_oos_definition_warns(env, tmp_path):
    repo = _git_repo(tmp_path / "repo")
    data = runs.DataSpec("2026-09-08", "2026-09-15", "final")
    with pytest.warns(oos.OOSUndefinedWarning):
        with runs.start_run("a", CFG, repo_root=repo, data=data, final=True):
            pass


# ── L6: 잠금 파일 배타 생성 ────────────────────────────────────────────────────────


def test_write_new_is_exclusive_even_if_exists_check_is_stale(tmp_path, monkeypatch):
    """두 실행이 같은 순간 '없다' 를 본 상황 — 예전 확인-후-쓰기면 두 번째가 덮어썼다."""
    p = tmp_path / "x" / "FINAL.lock"
    monkeypatch.setattr(Path, "exists", lambda self: False)
    oos._write_new(p, {"run_id": "first", "ts": "t", "git_sha": None}, "FINAL lock")
    with pytest.raises(oos.RunRefused, match="already exists"):
        oos._write_new(p, {"run_id": "second", "ts": "t", "git_sha": None}, "FINAL lock")
    monkeypatch.undo()
    assert json.loads(p.read_text(encoding="utf-8"))["run_id"] == "first"


_RACER = textwrap.dedent(
    """
    import sys, time
    from pathlib import Path
    from krx_quant_core.runtime import oos
    repo, go, run_id = sys.argv[1], Path(sys.argv[2]), sys.argv[3]
    while not go.exists():
        time.sleep(0.001)
    try:
        oos.check("a", "2026-09-08", "2026-09-15", repo_root=repo, final=True, run_id=run_id)
    except oos.RunRefused as exc:
        print("refused", type(exc).__name__)
    else:
        print("ok")
    """
)


def test_two_concurrent_final_runs_only_one_wins(env, tmp_path):
    repo = tmp_path / "repo"
    oos.define_oos("a", "2026-09-08", "2026-09-15", repo_root=repo)
    doc = repo / "prereg.md"
    doc.write_text("rules", encoding="utf-8")
    oos.lock_prereg("a", doc, repo_root=repo)
    go = tmp_path / "go"
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", _RACER, str(repo), str(go), f"r{i}"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for i in range(2)
    ]
    go.touch()
    outs = []
    for p in procs:
        out, err = p.communicate(timeout=60)
        assert p.returncode == 0, err
        outs.append(out.strip())
    assert sorted(outs) == ["ok", "refused RunRefused"]
    winner = json.loads((label_dir(repo, "a") / "FINAL.lock").read_text(encoding="utf-8"))
    assert winner["run_id"] == f"r{outs.index('ok')}"


# ── 정상 경로 파일 바이트 고정 ────────────────────────────────────────────────────

_TS = datetime(2026, 9, 16, 9, 30, 0, tzinfo=KST)
_SHA = "0123456789abcdef0123456789abcdef01234567"

_GOLDEN_OOS = (
    '{\n  "defined_at": "2026-09-16T09:30:00+09:00",\n  "end": "2026-09-15",\n'
    '  "label": "gold",\n  "start": "2026-09-08"\n}\n'
)
_GOLDEN_PREREG = (
    '{\n  "doc": "docs/prereg.md",\n  "git_sha": "0123456789abcdef0123456789abcdef01234567",\n'
    '  "locked_at": "2026-09-16T09:30:00+09:00",\n'
    '  "sha256": "f49e2b8d74482d75d25449bef5e2b4b8d30925d23a5ba5e923ef276383c4e10e"\n}\n'
)
_GOLDEN_FINAL = (
    '{\n  "git_sha": "0123456789abcdef0123456789abcdef01234567",\n  "run_id": "abc123def456",\n'
    '  "ts": "2026-09-16T09:30:00+09:00"\n}\n'
)
_GOLDEN_TRIALS = (
    '{"config": {"hold": 300, "thr": 0.7}, "fingerprint": "47069f7495fcd7fc"}\n'
)
_GOLDEN_RUNS = (
    '{"argv": ["golden"], "config": {"hold": 300, "thr": 0.7}, "data": {"end": "2026-09-15", '
    '"split": "final", "start": "2026-09-08"}, "dirty": false, "event": "start", "final": true, '
    '"fingerprint": "47069f7495fcd7fc", "git_sha": "0123456789abcdef0123456789abcdef01234567", '
    '"host": "simnode", "label": "gold", "n_trials": 1, "repo": "golden-repo", '
    '"run_id": "abc123def456", "seed": 7, "ts": "2026-09-16T09:30:00+09:00", '
    '"versions": {"python": "3.x"}}\n'
    '{"duration_s": 0.0, "error": null, "event": "end", "label": "gold", '
    '"result": {"mean_bp": -3.1, "n": 812}, "run_id": "abc123def456", "status": "ok", '
    '"ts": "2026-09-16T09:30:00+09:00"}\n'
)


def test_success_path_files_are_byte_identical(env, tmp_path, monkeypatch):
    repo = _git_repo(tmp_path / "golden-repo")
    doc = repo / "docs" / "prereg.md"
    doc.parent.mkdir()
    doc.write_bytes(b"# prereg\nthreshold 0.7\n")
    monkeypatch.setattr(oos, "now_kst", lambda: _TS)
    monkeypatch.setattr(oos, "git_head", lambda repo_root: _SHA)
    monkeypatch.setattr(runs, "now_kst", lambda: _TS)
    monkeypatch.setattr(runs, "git_head", lambda repo_root: _SHA)
    monkeypatch.setattr(runs, "_versions", lambda: {"python": "3.x"})
    monkeypatch.setattr(runs, "time", types.SimpleNamespace(monotonic=lambda: 100.0))
    monkeypatch.setattr(runs.uuid, "uuid4", lambda: types.SimpleNamespace(hex="abc123def456" * 3))
    monkeypatch.setattr(sys, "argv", ["golden"])

    oos.define_oos("gold", "2026-09-08", "2026-09-15", repo_root=repo)
    oos.lock_prereg("gold", "docs/prereg.md", repo_root=repo)
    data = runs.DataSpec("2026-09-08", "2026-09-15", "final")
    with runs.start_run("gold", CFG, repo_root=repo, data=data, seed=7, final=True) as run:
        run.log_result({"mean_bp": -3.1, "n": 812})

    d = label_dir(repo, "gold")
    assert (d / "OOS.json").read_text(encoding="utf-8") == _GOLDEN_OOS
    assert (d / "PREREG.lock").read_text(encoding="utf-8") == _GOLDEN_PREREG
    assert (d / "FINAL.lock").read_text(encoding="utf-8") == _GOLDEN_FINAL
    assert (d / "TRIALS.jsonl").read_text(encoding="utf-8") == _GOLDEN_TRIALS
    assert (d / "RUNS.jsonl").read_text(encoding="utf-8") == _GOLDEN_RUNS
