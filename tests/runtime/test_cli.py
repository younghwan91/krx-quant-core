"""runtime.cli — kqc 원격 스크립트·로컬 ref 검사·파일 서브커맨드."""

from __future__ import annotations

import json
import subprocess

import pytest

from krx_quant_core.runtime import cli
from krx_quant_core.runtime.gitstate import label_dir
from krx_quant_core.runtime.oos import RunRefused

SHA = "0123456789abcdef0123456789abcdef01234567"


def test_remote_script_shape():
    s = cli.remote_script("scalp-it", SHA, ["uv", "run", "python", "x.py", "--q", "a b; rm -rf /"])
    assert 'WT="$HOME/.kqc/wt/scalp-it-0123456789ab"' in s
    assert f"git worktree add -q --detach \"$WT\" {SHA}" in s
    assert "uv sync -q --frozen" in s
    assert "KR_QUANT_DB=*|DART_API_KEY=*)" in s and "KIWOOM" not in s
    assert "eval" not in s  # .env 값을 셸로 평가하지 않는다(AUDIT L18)
    assert 'export KQC_RUNS_ROOT="$REPO"' in s
    assert "uv run python x.py --q 'a b; rm -rf /'" in s  # 인자는 셸 인용
    assert "exit $rc" in s
    # bash 문법 검사
    subprocess.run(["bash", "-n"], input=s, text=True, check=True)


@pytest.mark.parametrize("repo", ["", "../x", "a/b", ".hidden"])
def test_remote_script_rejects_bad_repo(repo):
    with pytest.raises(ValueError):
        cli.remote_script(repo, SHA, ["true"])


def test_remote_script_rejects_bad_sha_and_empty_cmd():
    with pytest.raises(ValueError):
        cli.remote_script("scalp-it", "main; echo", ["true"])
    with pytest.raises(ValueError):
        cli.remote_script("scalp-it", SHA, [])


def _run_remote_script_offline(tmp_path, env_text: str) -> tuple[str, set[str]]:
    """remote_script 를 가짜 git·uv 로 실제 bash 에서 끝까지 돌린다(네트워크·실레포 없음).

    명령은 넘겨받은 두 변수를 ``<k>=[값]`` 꼴로 찍는다. 돌린 뒤 ``tmp_path`` 에 생긴 파일
    이름 집합을 같이 돌려준다 — ``.env`` 값 속 명령이 실행됐다면 ``pwned*`` 파일이 생긴다.
    """
    home = tmp_path / "home"
    (home / "git" / "scalp-it").mkdir(parents=True)
    (home / "git" / "quant-airflow").mkdir(parents=True)
    (home / "git" / "quant-airflow" / ".env").write_text(env_text, encoding="utf-8")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "git").write_text(
        "#!/usr/bin/env bash\n"
        'for a in "$@"; do\n'
        f'  [ "$a" = rev-parse ] && {{ echo {SHA}; exit 0; }}\n'
        '  [ "$a" = worktree ] && { mkdir -p "${@: -2:1}"; exit 0; }\n'
        "done\nexit 0\n",
        encoding="utf-8",
    )
    (bindir / "uv").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    for f in bindir.iterdir():
        f.chmod(0o755)
    show = 'printf "%s=[%s]\\n" KR_QUANT_DB "$KR_QUANT_DB" DART_API_KEY "$DART_API_KEY"'
    cmd = ["bash", "-c", show]
    script = cli.remote_script("scalp-it", SHA, cmd)
    env = {"HOME": str(home), "PATH": f"{bindir}:/usr/bin:/bin"}
    r = subprocess.run(
        ["bash", "-s"], input=script, text=True, capture_output=True, env=env, cwd=tmp_path,
        check=False,
    )
    assert r.returncode == 0, r.stderr
    return r.stdout, {p.name for p in tmp_path.rglob("*")}


def test_remote_script_does_not_execute_env_values(tmp_path):
    # $(...)·백틱·; 가 든 값은 실행되지 않고 문자열 그대로 들어간다(AUDIT L18).
    out, files = _run_remote_script_offline(
        tmp_path,
        "KR_QUANT_DB=postgresql://u:p@h/db$(touch pwned1)`touch pwned2`; touch pwned3\n"
        "DART_API_KEY=k`touch pwned4`$(touch pwned5)\n"
        "KIWOOM_APP_KEY=$(touch pwned6)\n",
    )
    assert not any(n.startswith("pwned") for n in files), files
    assert "KR_QUANT_DB=[postgresql://u:p@h/db$(touch pwned1)`touch pwned2`; touch pwned3]" in out
    assert "DART_API_KEY=[k`touch pwned4`$(touch pwned5)]" in out


def test_remote_script_env_parsing_matches_dotenv_conventions(tmp_path):
    # 짝 맞는 따옴표 한 겹·CRLF 는 벗기고, 값 속 '='(base64 끝)은 그대로. 넘기지 않는 키는 무시.
    out, _ = _run_remote_script_offline(
        tmp_path,
        "# comment\n"
        'KR_QUANT_DB="postgresql://u:p@h:5432/db?sslmode=require"\r\n'
        "DART_API_KEY_2=other\n"
        "DART_API_KEY='abc=='",  # 마지막 줄에 개행이 없어도 읽는다
    )
    assert "KR_QUANT_DB=[postgresql://u:p@h:5432/db?sslmode=require]" in out
    assert "DART_API_KEY=[abc==]" in out


class _Fake:
    def __init__(self, dirty="", rev=SHA, remote="  origin/main\n"):
        self.out = {"status": dirty, "rev-parse": rev, "fetch": "", "branch": remote}
        self.calls = []

    def __call__(self, args, **kw):
        self.calls.append(args)
        key = args[3]
        code = 0
        if key == "rev-parse" and not self.out[key]:
            code = 1
        return subprocess.CompletedProcess(args, code, stdout=self.out[key] + "\n", stderr="")


def test_local_ref_check_ok(tmp_path):
    assert cli.local_ref_check(tmp_path, "HEAD", _Fake()) == SHA


def test_local_ref_check_refuses_dirty_and_unpushed(tmp_path):
    with pytest.raises(RunRefused, match="uncommitted"):
        cli.local_ref_check(tmp_path, "HEAD", _Fake(dirty=" M a.py"))
    with pytest.raises(RunRefused, match="origin"):
        cli.local_ref_check(tmp_path, "HEAD", _Fake(remote=""))
    with pytest.raises(RunRefused, match="unknown ref"):
        cli.local_ref_check(tmp_path, "nope", _Fake(rev=""))


def test_oos_prereg_and_runs_subcommands(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("KQC_RUNS_ROOT", raising=False)
    root = str(tmp_path)
    assert cli.main(["oos", "define", "lab", "--start", "2026-09-08", "--end", "2026-09-15",
                     "--repo-root", root]) == 0  # fmt: skip
    assert cli.main(["oos", "define", "lab", "--start", "2026-09-08", "--end", "2026-09-15",
                     "--repo-root", root]) == 2  # fmt: skip
    doc = tmp_path / "p.md"
    doc.write_text("x", encoding="utf-8")
    assert cli.main(["prereg", "lock", "lab", str(doc), "--repo-root", root]) == 0
    prereg = json.loads((label_dir(tmp_path, "lab") / "PREREG.lock").read_text(encoding="utf-8"))
    assert prereg["doc"] == "p.md"
    rows = [
        {"event": "start", "run_id": "r1", "ts": "2026-09-15T23:00:00+09:00", "git_sha": SHA,
         "n_trials": 3},
        {"event": "end", "run_id": "r1", "status": "ok", "result": {"mean_bp": 1.5}},
    ]  # fmt: skip
    (label_dir(tmp_path, "lab") / "RUNS.jsonl").write_text(
        "\n".join(json.dumps(r) for r in rows) + "\n",
        encoding="utf-8",
    )
    capsys.readouterr()
    assert cli.main(["runs", "ls", "lab", "--repo-root", root]) == 0
    out = capsys.readouterr().out
    assert "r1" in out and "ok" in out and "trials=3" in out and "mean_bp" in out


def test_run_splits_command_at_double_dash(monkeypatch):
    seen = {}

    def fake_run(a):
        seen["repo"], seen["ref"], seen["cmd"] = a.repo, a.ref, a.cmd
        return 0

    monkeypatch.setattr(cli, "_cmd_run", fake_run)  # _parser() 가 호출 시점에 전역을 읽는다
    argv = ["run", "scalp-it", "--ref", SHA, "--", "uv", "run", "pytest", "--ref", "x"]
    assert cli.main(argv) == 0
    assert seen == {"repo": "scalp-it", "ref": SHA, "cmd": ["uv", "run", "pytest", "--ref", "x"]}


def test_run_without_command_is_usage_error(capsys):
    assert cli.main(["run", "scalp-it"]) == 2
    assert "usage" in capsys.readouterr().err


def test_nightly_status_subcommand_exit_code_and_table(tmp_path, capsys):
    import json

    out = tmp_path / "nightly"
    ok = {"name": "smoke", "rc": 0, "secs": 1.0, "timed_out": False, "skipped": None}
    (out / "2026-09-23").mkdir(parents=True)
    (out / "2026-09-23" / "dt.json").write_text(json.dumps([{**ok, "rc": 127}]), encoding="utf-8")
    (out / "2026-09-23" / "sc.json").write_text(json.dumps([ok]), encoding="utf-8")

    assert cli.main(["nightly", "status", "--out", str(out), "--days", "30"]) == 1
    text = capsys.readouterr().out
    assert "dt/smoke" in text and "rc=127" in text and "1d FAIL" in text
    assert "sc/smoke" in text

    (out / "2026-09-23" / "dt.json").write_text(json.dumps([ok]), encoding="utf-8")
    assert cli.main(["nightly", "status", "--out", str(out), "--days", "30"]) == 0


def test_nightly_prints_failed_line_to_stderr(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("krx_quant_core.runtime.host.socket.gethostname", lambda: "simnode")
    monkeypatch.setenv("HOME", str(tmp_path))  # ~/.kqc/nightly 를 tmp 로
    repo = tmp_path / "myrepo"
    (repo / "research").mkdir(parents=True)
    (repo / "research" / "nightly.toml").write_text(
        '[[job]]\nname = "bad"\ncmd = ["false"]\nweekdays_only = false\n',
        encoding="utf-8",
    )
    assert cli.main(["nightly", str(repo)]) == 1
    err = capsys.readouterr().err
    assert "kqc nightly: myrepo FAILED bad(rc=1)" in err


def test_nightly_output_lines_carry_the_run_date(tmp_path, monkeypatch, capsys):
    """cron 은 출력을 날짜 없는 로그에 이어 붙인다.

    줄마다 날짜가 없으면 옛 FAILED 가 오늘 것으로 읽힌다(2026-11-27).
    """
    import datetime as dt

    monkeypatch.setattr("krx_quant_core.runtime.host.socket.gethostname", lambda: "simnode")
    monkeypatch.setenv("HOME", str(tmp_path))
    fixed = dt.datetime(2026, 11, 9, 18, 30)
    monkeypatch.setattr(cli, "now_kst", lambda: fixed)
    repo = tmp_path / "myrepo"
    (repo / "research").mkdir(parents=True)
    (repo / "research" / "nightly.toml").write_text(
        '[[job]]\nname = "bad"\ncmd = ["false"]\nweekdays_only = false\n'
        '[[job]]\nname = "good"\ncmd = ["true"]\nweekdays_only = false\n',
        encoding="utf-8",
    )
    assert cli.main(["nightly", str(repo)]) == 1  # 실제 실패는 여전히 exit 1
    cap = capsys.readouterr()
    rows = [ln for ln in cap.out.splitlines() if ln.strip()]
    assert len(rows) == 2 and all(ln.startswith("2026-11-09  ") for ln in rows)
    assert cap.err.startswith("2026-11-09  kqc nightly: myrepo FAILED bad(rc=1)")
    # 요약 JSON 도 같은 날짜 디렉터리에 남는다(출력 날짜와 어긋나지 않게).
    assert (tmp_path / ".kqc" / "nightly" / "2026-11-09" / "myrepo.json").is_file()


def test_pins_with_mistyped_repo_is_an_error(tmp_path, capsys):
    (tmp_path / "swing-it").mkdir()
    assert cli.main(["pins", "--root", str(tmp_path), "swing-it", "swing-ti"]) == 2
    assert "swing-ti" in capsys.readouterr().err


def test_runs_sync_without_db_is_a_message_not_a_traceback(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("KR_QUANT_DB", raising=False)
    assert cli.main(["runs", "sync", str(tmp_path)]) == 2
    assert "KR_QUANT_DB" in capsys.readouterr().err
