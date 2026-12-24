"""research.sweep · research.optuna — grid·캐시·병렬·시행 원장·optuna 통합."""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

import numpy as np
import pytest

from krx_quant_core.research.sweep import grid, run_sweep
from krx_quant_core.runtime import DataSpec
from krx_quant_core.runtime.gitstate import label_dir
from krx_quant_core.stats.trials import count_trials

DATA = DataSpec("2026-08-24", "2026-09-07", "train")


def _host(monkeypatch, name):
    monkeypatch.setattr("krx_quant_core.runtime.host.socket.gethostname", lambda: name)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.delenv("KQC_RUNS_ROOT", raising=False)
    monkeypatch.delenv("KR_QUANT_DB", raising=False)
    monkeypatch.setenv("KQC_CACHE", str(tmp_path / "cache"))
    _host(monkeypatch, "simnode")
    g = ["git", "-C", str(tmp_path), "-c", "core.hooksPath=/dev/null"]
    subprocess.run([*g, "init", "-q"], check=True)
    subprocess.run([*g, "config", "user.email", "t@example.com"], check=True)
    subprocess.run([*g, "config", "user.name", "t"], check=True)
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run([*g, "add", "a.py"], check=True)
    subprocess.run([*g, "commit", "-qm", "init"], check=True)
    return tmp_path


# --- 모듈 최상위 objective — ProcessPoolExecutor 로 자식 프로세스에 피클된다. ---


def objective_ok(cfg: dict) -> dict:
    log = os.environ.get("KQC_CALL_LOG")
    if log:
        p = Path(log)
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as fh:
            fh.write("1\n")
    return {"score": cfg["thr"] * 10}


def objective_with_error(cfg: dict) -> dict:
    if cfg["thr"] == 0.9:
        raise ValueError("boom")
    return {"score": cfg["thr"]}


def objective_returns(cfg: dict) -> dict:
    rng = np.random.default_rng(0)
    R = rng.normal(cfg["thr"], 1.0, size=50)
    return {"score": float(R.mean()), "returns": R.tolist()}


def test_grid_cartesian_product_and_key_order():
    configs = grid(thr=[0.6, 0.7], hold=[300, 600])
    assert configs == [
        {"thr": 0.6, "hold": 300},
        {"thr": 0.6, "hold": 600},
        {"thr": 0.7, "hold": 300},
        {"thr": 0.7, "hold": 600},
    ]


def test_run_sweep_n_jobs_1_and_2_produce_same_frame(repo):
    configs = grid(thr=[0.1, 0.2, 0.3])
    r1 = run_sweep(objective_ok, configs, label="s1", repo_root=repo, data=DATA, n_jobs=1)
    r2 = run_sweep(objective_ok, configs, label="s2", repo_root=repo, data=DATA, n_jobs=2)
    f1 = r1.frame.sort_values("thr").reset_index(drop=True)
    f2 = r2.frame.sort_values("thr").reset_index(drop=True)
    assert f1[["thr", "score"]].equals(f2[["thr", "score"]])


def test_second_run_hits_cache(repo, monkeypatch, tmp_path):
    log = tmp_path / "calls.log"
    monkeypatch.setenv("KQC_CALL_LOG", str(log))
    configs = grid(thr=[0.1, 0.2, 0.3])
    run_sweep(objective_ok, configs, label="cache1", repo_root=repo, data=DATA, n_jobs=1)
    assert log.read_text(encoding="utf-8").count("1") == 3
    run_sweep(objective_ok, configs, label="cache1", repo_root=repo, data=DATA, n_jobs=1)
    # 두 번째는 캐시 적중 — objective 다시 안 불림
    assert log.read_text(encoding="utf-8").count("1") == 3


def test_trials_ledger_counts_distinct_configs(repo):
    # start_run 자신도 스윕 요약 config({"sweep_n":..., "configs_fp":..., "seed":...})를
    # 같은 원장에 한 행 적는다 — 그래서 distinct 개별 config 2개 + 요약 1개 = 3.
    configs = [{"thr": 0.1}, {"thr": 0.1}, {"thr": 0.2}]
    result = run_sweep(objective_ok, configs, label="dedup", repo_root=repo, data=DATA, n_jobs=1)
    assert result.n_trials == 3
    assert count_trials("dedup", logs_dir=label_dir(repo, "dedup").parent) == 3


def test_objective_exception_isolated_as_error_row(repo):
    configs = grid(thr=[0.5, 0.9])
    result = run_sweep(
        objective_with_error, configs, label="err", repo_root=repo, data=DATA, n_jobs=1
    )
    frame = result.frame
    ok_row = frame[frame["thr"] == 0.5].iloc[0]
    bad_row = frame[frame["thr"] == 0.9].iloc[0]
    assert ok_row["score"] == 0.5
    assert "boom" in bad_row["error"]


def test_best_with_returns_key_includes_dsr(repo):
    configs = grid(thr=[0.0, 0.5, 1.0])
    result = run_sweep(
        objective_returns, configs, label="dsr", repo_root=repo, data=DATA, n_jobs=1
    )
    best = result.best("score", returns_key="returns")
    assert best["config"]["thr"] == 1.0
    assert best["score"] == pytest.approx(best["config"]["thr"], abs=0.5)
    assert best["dsr"] is not None
    assert best["dsr"]["n_trials"] == 4  # 개별 config 3개 + start_run 자신의 요약 config 1개
    assert "deflated_sharpe" in best["dsr"]


def test_best_without_returns_key_has_no_dsr(repo):
    configs = grid(thr=[0.1, 0.2])
    result = run_sweep(objective_ok, configs, label="nodsr", repo_root=repo, data=DATA, n_jobs=1)
    best = result.best("score")
    assert best["dsr"] is None
    assert best["config"]["thr"] == 0.2


def test_optuna_search_skips_without_optuna(repo):
    pytest.importorskip("optuna")
    from krx_quant_core.research.optuna import optuna_search

    def space(trial):
        return {"thr": trial.suggest_float("thr", 0.1, 0.9)}

    def objective(cfg):
        return {"score": cfg["thr"]}

    result = optuna_search(
        objective,
        space,
        label="opt1",
        repo_root=repo,
        data=DATA,
        n_trials=5,
        seed=0,
    )
    # start_run 자신의 요약 config 1행 + optuna trial 5개(서로 다른 연속값이라 중복 제거 없음).
    assert result.n_trials == 6
    assert len(result.frame) == 5
    best = result.best("score")
    assert 0.1 <= best["config"]["thr"] <= 0.9


def test_optuna_search_isolates_objective_exceptions(repo):
    pytest.importorskip("optuna")
    from krx_quant_core.research.optuna import optuna_search

    def space(trial):
        return {"thr": trial.suggest_float("thr", 0.1, 0.9)}

    def flaky_objective(cfg):
        if cfg["thr"] > 0.5:
            raise ValueError("boom")
        return {"score": cfg["thr"]}

    # 일부 config 가 objective 에서 죽어도 study 전체가 죽지 않고 SweepResult 가 나와야 한다.
    result = optuna_search(
        flaky_objective,
        space,
        label="opt-err",
        repo_root=repo,
        data=DATA,
        n_trials=10,
        seed=0,
    )
    assert len(result.frame) == 10
    assert "error" in result.frame.columns
    error_rows = result.frame[result.frame["error"].notna()]
    ok_rows = result.frame[result.frame["error"].isna()]
    assert not error_rows.empty  # 시드 0·범위 [0.1, 0.9] 에서 최소 하나는 thr > 0.5
    assert (error_rows["thr"] > 0.5).all()
    assert not ok_rows.empty
    assert (ok_rows["thr"] <= 0.5).all()
    best = result.best("score")
    assert best["config"]["thr"] <= 0.5


# ----- 최종 리뷰(v0.5.0): 캐시 --------------------------------------------------


def _calls(log: Path) -> int:
    return len(log.read_text(encoding="utf-8").splitlines()) if log.exists() else 0


def objective_other(cfg: dict) -> dict:
    log = os.environ.get("KQC_CALL_LOG")
    if log:
        with Path(log).open("a", encoding="utf-8") as fh:
            fh.write("1\n")
    return {"score": -cfg["thr"]}


def objective_numpy(cfg: dict) -> dict:
    return {
        "score": np.float64(cfg["thr"]),
        "n": np.int64(3),
        "arr": np.array([1.5, 2.5]),
        "nested": {"flag": np.bool_(True), "xs": [np.int32(1), (np.float32(0.5),)]},
    }


class _Opaque:
    pass


def objective_unserializable(cfg: dict) -> dict:
    return {"score": 1.0, "obj": _Opaque()}


def _cache_files(tmp_path: Path, label: str) -> list[Path]:
    d = tmp_path / "cache" / label
    return sorted(d.iterdir()) if d.exists() else []


def test_dirty_tree_skips_cache_read_and_write(repo, monkeypatch, tmp_path):
    log = tmp_path / "calls.log"
    monkeypatch.setenv("KQC_CALL_LOG", str(log))
    configs = grid(thr=[0.1, 0.2])
    run_sweep(objective_ok, configs, label="dirty", repo_root=repo, data=DATA, n_jobs=1)
    assert _calls(log) == 2 and len(_cache_files(tmp_path, "dirty")) == 2
    # 커밋 안 된 변경 — 같은 sha 인데 코드가 다르다
    (repo / "a.py").write_text("x = 2\n", encoding="utf-8")
    for _ in range(2):
        run_sweep(
            objective_ok, configs, label="dirty", repo_root=repo, data=DATA, n_jobs=1,
            allow_dirty=True,
        )
    assert _calls(log) == 6  # 캐시를 읽지도 쓰지도 않는다
    assert len(_cache_files(tmp_path, "dirty")) == 2


def test_numpy_metrics_are_cached_as_plain_json(repo):
    configs = grid(thr=[0.1])
    r1 = run_sweep(objective_numpy, configs, label="np", repo_root=repo, data=DATA, n_jobs=1)
    r2 = run_sweep(objective_numpy, configs, label="np", repo_root=repo, data=DATA, n_jobs=1)
    for r in (r1, r2):
        row = r.frame.iloc[0]
        assert row["arr"] == [1.5, 2.5]
        assert row["nested"] == {"flag": True, "xs": [1, [0.5]]}
        assert row["score"] == pytest.approx(0.1) and row["n"] == 3


def test_unserializable_metrics_raise_type_error(repo):
    with pytest.raises(TypeError, match="_Opaque"):
        run_sweep(
            objective_unserializable, grid(thr=[0.1]), label="bad", repo_root=repo, data=DATA,
            n_jobs=1,
        )


def test_cache_key_includes_objective_identity(repo, monkeypatch, tmp_path):
    log = tmp_path / "calls.log"
    monkeypatch.setenv("KQC_CALL_LOG", str(log))
    configs = grid(thr=[0.1])
    a = run_sweep(objective_ok, configs, label="ident", repo_root=repo, data=DATA, n_jobs=1)
    b = run_sweep(objective_other, configs, label="ident", repo_root=repo, data=DATA, n_jobs=1)
    assert _calls(log) == 2
    assert a.frame["score"].iloc[0] == pytest.approx(1.0)
    assert b.frame["score"].iloc[0] == pytest.approx(-0.1)


def test_cache_write_is_atomic_and_corrupt_file_is_a_miss(repo, monkeypatch, tmp_path):
    import krx_quant_core.research.sweep as sw

    replaced: list[tuple[str, str]] = []
    real_replace = os.replace

    def spy(src, dst):
        replaced.append((str(src), str(dst)))
        real_replace(src, dst)

    monkeypatch.setattr(sw.os, "replace", spy)
    log = tmp_path / "calls.log"
    monkeypatch.setenv("KQC_CALL_LOG", str(log))
    configs = grid(thr=[0.1])
    run_sweep(objective_ok, configs, label="atomic", repo_root=repo, data=DATA, n_jobs=1)
    files = _cache_files(tmp_path, "atomic")
    assert len(files) == 1 and files[0].suffix == ".json"
    assert len(replaced) == 1 and replaced[0][1] == str(files[0])

    files[0].write_text('{"score": 1.', encoding="utf-8")  # 쓰다 죽은 파일
    r = run_sweep(objective_ok, configs, label="atomic", repo_root=repo, data=DATA, n_jobs=1)
    assert _calls(log) == 2  # 손상 파일은 miss — 다시 계산
    assert r.frame["score"].iloc[0] == pytest.approx(1.0)
    assert "error" not in r.frame.columns
    import json as _json

    assert _json.loads(files[0].read_text(encoding="utf-8")) == {"score": 1.0}


def test_optuna_missing_metric_is_error_row(repo):
    pytest.importorskip("optuna")
    from krx_quant_core.research.optuna import optuna_search

    def space(trial):
        return {"thr": trial.suggest_float("thr", 0.1, 0.9)}

    def objective(cfg):
        return {"other": cfg["thr"]}

    result = optuna_search(
        objective, space, label="opt-miss", repo_root=repo, data=DATA, n_trials=3, seed=0
    )
    assert len(result.frame) == 3
    assert result.frame["error"].notna().all()
    assert "score" in result.frame["error"].iloc[0]


def test_optuna_search_trials_dir(repo):
    pytest.importorskip("optuna")
    from krx_quant_core.research.optuna import optuna_search

    def space(trial):
        return {"thr": trial.suggest_float("thr", 0.1, 0.9)}

    def objective(cfg):
        return {"score": cfg["thr"]}

    result = optuna_search(
        objective, space, label="opt-td", repo_root=repo, data=DATA, n_trials=2, seed=0,
        trials_dir="research/logs",
    )
    assert result.n_trials == 3
    assert count_trials("opt-td", logs_dir=repo / "research" / "logs") == 3


# --- mp_context(감사 L8): 기본은 예전 시작 방식, "spawn" 은 옵트인 ---


def test_run_sweep_default_mp_context_is_unchanged(repo, monkeypatch):
    import krx_quant_core.research.sweep as sweep_mod

    seen = []
    real = sweep_mod.ProcessPoolExecutor

    def spy(*args, **kwargs):
        seen.append(kwargs)
        return real(*args, **kwargs)

    monkeypatch.setattr(sweep_mod, "ProcessPoolExecutor", spy)
    configs = grid(thr=[0.6, 0.7])
    run_sweep(objective_ok, configs, label="mp0", repo_root=repo, data=DATA, n_jobs=2)
    assert seen == [{"max_workers": 2, "mp_context": None}]  # = ProcessPoolExecutor 기본값


@pytest.mark.parametrize("ctx", ["spawn", "forkserver"])
def test_run_sweep_spawn_context_gives_same_frame(repo, ctx):
    import multiprocessing

    configs = grid(thr=[0.6, 0.7, 0.8])
    r1 = run_sweep(objective_ok, configs, label=f"mp1-{ctx}", repo_root=repo, data=DATA, n_jobs=1)
    r2 = run_sweep(
        objective_ok, configs, label=f"mp2-{ctx}", repo_root=repo, data=DATA, n_jobs=2,
        mp_context=ctx,
    )  # fmt: skip
    r3 = run_sweep(
        objective_ok, configs, label=f"mp3-{ctx}", repo_root=repo, data=DATA, n_jobs=2,
        mp_context=multiprocessing.get_context(ctx),
    )  # fmt: skip
    cols = ["thr", "score"]
    assert r1.frame[cols].equals(r2.frame[cols]) and r1.frame[cols].equals(r3.frame[cols])


def test_run_sweep_bad_mp_context_fails_before_any_ledger_row(repo):
    with pytest.raises(ValueError):
        run_sweep(objective_ok, grid(thr=[0.6, 0.7]), label="mpbad", repo_root=repo, data=DATA,
                  n_jobs=2, mp_context="threads")  # fmt: skip
    from krx_quant_core.runtime.gitstate import resolve_trials_dir

    assert count_trials("mpbad", logs_dir=resolve_trials_dir(repo, None)) == 0


def _load_objective(path: Path, factor: int):
    """git 이 추적하지 않는 스크립트의 objective(``__main__.objective`` 처럼 이름이 늘 같다)."""
    path.write_text(f"def objective(cfg):\n    return {{'v': cfg['x'] * {factor}}}\n",
                    encoding="utf-8")
    ns: dict = {"__name__": "__main__"}
    exec(compile(path.read_text(encoding="utf-8"), str(path), "exec"), ns)
    return ns["objective"]


def test_cache_follows_untracked_script_source(repo):
    def values(name: str, factor: int) -> list[int]:
        fn = _load_objective(repo / name, factor)
        r = run_sweep(fn, grid(x=[1, 2]), label="src", repo_root=repo, data=DATA, n_jobs=1)
        return list(r.frame["v"])

    assert values("exp.py", 1) == [1, 2]
    assert values("exp.py", 100) == [100, 200]  # 같은 파일을 고쳤다
    assert values("other.py", 7) == [7, 14]  # 이름이 같은 다른 스크립트


def objective_first_is_fatal(cfg: dict) -> dict:
    time.sleep(0.05)
    with open(cfg["log"], "a", encoding="utf-8") as f:  # 환경 변수는 forkserver 에 안 닿는다
        f.write("1")
    return {"v": object() if cfg["x"] == 0 else 1}


def test_fatal_error_cancels_queued_configs(repo, tmp_path):
    log = tmp_path / "calls.log"
    with pytest.raises(TypeError):
        run_sweep(objective_first_is_fatal, grid(x=list(range(60)), log=[str(log)]), label="fatal",
                  repo_root=repo, data=DATA, n_jobs=2)
    assert len(log.read_text(encoding="utf-8")) < 40
