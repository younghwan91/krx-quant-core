"""``kqc`` — simnode 백테스트 실행 기반 CLI.

::

    kqc run scalp-it -- uv run python scripts/research_84/select.py     # trader 에서
    kqc runs ls scalp84-flow --repo-root ~/git/scalp-it
    kqc runs sync ~/git/scalp-it
    kqc oos define scalp84-flow --start 2026-09-08 --end 2026-09-15 --repo-root .
    kqc prereg lock scalp84-flow docs/research/manju/84-...md --repo-root .
    kqc nightly ~/git/scalp-it --dry-run                                    # simnode 에서
    kqc nightly status --days 7                 # 최근 야간 job 결과표, 최근 실패가 있으면 exit 1
    kqc pins                                    # 소비 레포 핀 표, 뒤처진 레포가 있으면 exit 1

``kqc run`` 은 커밋·푸시된 sha 만 돌린다. simnode 에 ``~/.kqc/wt/<repo>-<sha12>`` 일회용
worktree 를
만들어(원래 체크아웃은 건드리지 않음) ``uv sync --frozen`` 뒤 명령을 실행하고, 기록은
``KQC_RUNS_ROOT=~/git/<repo>`` 로 원래 체크아웃의 ``research/runs`` 에 남긴다.
"""

from __future__ import annotations

import argparse
import json
import shlex
import signal
import socket
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from krx_quant_core.market.session import now_kst

from . import oos, runindex
from .gitstate import validate_label
from .host import BACKTEST_HOST
from .nightly import read_status, run_nightly
from .oos import RunRefused
from .pins import format_table, read_pins
from .runs import read_runs

__all__ = ["SSH_TARGET", "local_ref_check", "main", "remote_script"]

#: trader → simnode ssh 별칭(``~/.ssh/config``).
SSH_TARGET = "simnode-local"
#: DB·API 키 중 원격 실행에 넘기는 것만. 주문 키(KIWOOM_*)는 백테스트에 필요 없어 넘기지 않는다.
_ENV_KEYS = ("KR_QUANT_DB", "DART_API_KEY")

Runner = Callable[..., "subprocess.CompletedProcess[str]"]


def _default_runner(args: Sequence[str], **kw: object) -> subprocess.CompletedProcess[str]:
    """명령을 돌려 출력을 텍스트로 잡는다(실패해도 예외 없이 반환 코드로).

    Args:
        args: 실행할 명령과 인자.
        **kw: ``subprocess.run`` 에 넘길 추가 인자.

    Returns:
        완료된 프로세스(``stdout``·``stderr`` 는 str).
    """
    return subprocess.run(list(args), capture_output=True, text=True, check=False, **kw)  # type: ignore[call-overload, no-any-return]


def _validate_repo(repo: str) -> str:
    """레포 이름이 ``~/git`` 아래 디렉터리 이름 하나인지 검사한다.

    Args:
        repo: 레포 디렉터리 이름.

    Returns:
        검사를 통과한 ``repo`` 그대로.

    Raises:
        ValueError: 비었거나 ``/`` 를 담거나 ``.`` 로 시작할 때.
    """
    if not repo or "/" in repo or repo.startswith(".") or not validate_label(repo):
        raise ValueError(f"invalid repo name: {repo!r}")
    return repo


def local_ref_check(repo_dir: Path, ref: str, runner: Runner = _default_runner) -> str:
    """로컬 체크아웃 기준으로 ``ref`` 를 sha 로 풀고, 깨끗하고 origin 에 있는지 확인한다.

    Args:
        repo_dir: 로컬 체크아웃 경로.
        ref: 돌릴 git ref(``HEAD``·브랜치·sha).
        runner: 명령 실행기(테스트에서 바꿔 끼운다).

    Returns:
        ``ref`` 를 푼 커밋 sha.

    Raises:
        RunRefused: git 레포가 아니거나, ``HEAD`` 인데 커밋 안 된 변경이 있거나,
            ref 를 모르거나, 커밋이 origin 에 없을 때.
    """
    g = ["git", "-C", str(repo_dir)]
    st = runner([*g, "status", "--porcelain", "--untracked-files=no"])
    if st.returncode != 0:
        raise RunRefused(f"{repo_dir}: not a git repository ({st.stderr.strip()})")
    if st.stdout.strip() and ref == "HEAD":
        raise RunRefused(f"{repo_dir} has uncommitted changes — commit and push before kqc run")
    rev = runner([*g, "rev-parse", "--verify", f"{ref}^{{commit}}"])
    if rev.returncode != 0:
        raise RunRefused(f"{repo_dir}: unknown ref {ref!r}")
    sha = rev.stdout.strip()
    runner([*g, "fetch", "-q", "origin"])
    remote = runner([*g, "branch", "-r", "--contains", sha])
    if remote.returncode != 0 or not remote.stdout.strip():
        raise RunRefused(f"{sha[:12]} is not on origin — push it first (simnode fetches origin)")
    return sha


def remote_script(repo: str, sha: str, cmd: Sequence[str]) -> str:
    """simnode 에서 ``bash -s`` 로 돌릴 스크립트.

    Args:
        repo: 레포 디렉터리 이름.
        sha: 돌릴 커밋 sha(7자 이상 hex).
        cmd: worktree 안에서 실행할 명령.

    Returns:
        bash 스크립트 문자열.

    Raises:
        ValueError: sha 가 hex 7자 이상이 아니거나 명령이 비었을 때.
    """
    _validate_repo(repo)
    if len(sha) < 7 or not all(c in "0123456789abcdef" for c in sha.lower()):
        raise ValueError(f"invalid sha: {sha!r}")
    if not cmd:
        raise ValueError("empty command")
    short = sha[:12]
    # .env 줄을 셸로 평가하지 않는다 — 값 속 $(...)·백틱·; 가 simnode 에서 실행되면 안 된다.
    # 첫 '=' 앞이 키, 뒤 전부가 값(base64 끝의 '=' 도 그대로). 값 양끝의 짝 맞는 따옴표 한 겹과
    # CRLF 의 \r 만 벗긴다(data.db.resolve_dsn 이 .env 를 읽는 방식과 같은 쪽).
    patterns = "|".join(f"{k}=*" for k in _ENV_KEYS)
    quoted = " ".join(shlex.quote(c) for c in cmd)
    return f"""set -euo pipefail
REPO="$HOME/git/{repo}"
WT="$HOME/.kqc/wt/{repo}-{short}"
LOGDIR="$HOME/.kqc/logs"
mkdir -p "$HOME/.kqc/wt" "$LOGDIR"
cd "$REPO"
git fetch -q origin
if [ ! -d "$WT" ]; then git worktree add -q --detach "$WT" {sha}; fi
cd "$WT"
if [ "$(git rev-parse HEAD)" != "$(git -C "$REPO" rev-parse {sha}^{{commit}})" ]; then
  echo "kqc: worktree $WT is not at {short}" >&2; exit 2
fi
uv sync -q --frozen --all-extras 2>/dev/null || uv sync -q --frozen
ENVF="$HOME/git/quant-airflow/.env"
if [ -r "$ENVF" ]; then
  while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in
      {patterns}) ;;
      *) continue ;;
    esac
    k="${{line%%=*}}"; v="${{line#*=}}"; v="${{v%$'\\r'}}"
    case "$v" in
      \\"*\\") v="${{v#\\"}}"; v="${{v%\\"}}" ;;
      \\'*\\') v="${{v#\\'}}"; v="${{v%\\'}}" ;;
    esac
    export "$k=$v"
  done < "$ENVF"
fi
export KQC_RUNS_ROOT="$REPO"
LOG="$LOGDIR/{repo}-{short}-$(date +%Y%m%d-%H%M%S).log"
echo "kqc: {repo}@{short} on $(hostname) → $LOG" >&2
set +e
{quoted} 2>&1 | tee "$LOG"
rc=${{PIPESTATUS[0]}}
echo "kqc: exit $rc" >&2
exit $rc
"""


def _cmd_run(a: argparse.Namespace) -> int:
    """``kqc run`` — 푸시된 sha 를 simnode 일회용 worktree 에서 돌린다.

    Args:
        a: ``repo``·``ref``·``cmd`` 를 담은 파싱 결과.

    Returns:
        원격(또는 로컬 bash) 명령의 반환 코드.

    Raises:
        ValueError: 실행할 명령이 비었을 때.
        RunRefused: 로컬 체크아웃이 없고 ``--ref`` 로 sha 를 주지 않았을 때.
    """
    repo = _validate_repo(a.repo)
    cmd = list(a.cmd)
    if not cmd:
        raise ValueError("usage: kqc run <repo> [--ref REF] -- <command...>")
    local = Path.home() / "git" / repo
    if local.is_dir():
        sha = local_ref_check(local, a.ref)
    elif len(a.ref) >= 7 and a.ref != "HEAD":
        sha = a.ref
    else:
        raise RunRefused(f"{local} not found here — pass --ref <full sha> to run {repo} on simnode")
    script = remote_script(repo, sha, cmd)
    if socket.gethostname() == BACKTEST_HOST:
        argv = ["bash", "-s"]
    else:
        argv = ["ssh", "-o", "BatchMode=yes", SSH_TARGET, "bash", "-s"]
    return subprocess.run(argv, input=script, text=True, check=False).returncode


def _cmd_runs_ls(a: argparse.Namespace) -> int:
    """``kqc runs ls`` — label 의 실행 기록을 한 줄씩 출력한다.

    Args:
        a: ``label``·``repo_root`` 를 담은 파싱 결과.

    Returns:
        늘 0.
    """
    for r in read_runs(a.label, repo_root=a.repo_root):
        res = json.dumps(r.get("result"), ensure_ascii=False, default=str)
        print(
            f"{r.get('started_at', '?')[:19]}  {r.get('run_id')}  {str(r.get('status')):6}  "
            f"{str(r.get('git_sha', ''))[:10]}  trials={r.get('n_trials')}  {res}"
        )
    return 0


def _cmd_runs_sync(a: argparse.Namespace) -> int:
    """``kqc runs sync`` — 실행 기록을 DB 색인에 동기화한다.

    Args:
        a: ``repo_root`` 를 담은 파싱 결과.

    Returns:
        늘 0.
    """
    print(f"synced {runindex.sync(a.repo_root)} rows")
    return 0


def _cmd_oos_define(a: argparse.Namespace) -> int:
    """``kqc oos define`` — label 의 OOS 구간을 정의한다.

    Args:
        a: ``label``·``start``·``end``·``repo_root`` 를 담은 파싱 결과.

    Returns:
        늘 0.
    """
    print(oos.define_oos(a.label, a.start, a.end, repo_root=a.repo_root))
    return 0


def _cmd_prereg_lock(a: argparse.Namespace) -> int:
    """``kqc prereg lock`` — 사전등록 문서를 잠근다.

    Args:
        a: ``label``·``doc``·``repo_root`` 를 담은 파싱 결과.

    Returns:
        늘 0.
    """
    print(oos.lock_prereg(a.label, a.doc, repo_root=a.repo_root))
    return 0


def _cmd_nightly(a: argparse.Namespace) -> int:
    """``kqc nightly`` — 야간 job 을 돌리고 날짜 붙은 결과 줄을 출력한다.

    ``repo_root`` 가 ``"status"`` 면 :func:`_cmd_nightly_status` 로 넘긴다.

    Args:
        a: ``repo_root``·``only``·``dry_run`` 등을 담은 파싱 결과.

    Returns:
        실패한 job 이 있으면 1, 없으면 0.
    """
    if a.repo_root == "status":
        return _cmd_nightly_status(a)
    # 날짜를 한 번 정해 run_nightly 와 출력 줄에 같이 쓴다. cron 은 이 출력을 날짜 없는 파일에
    # 이어 붙인다 — 날짜가 없으면 `tail` 에 보이는 2주 전 FAILED 줄이 어젯밤 실패로 읽힌다
    # (2026-11-27: 11-09 DB 장애 한 번이 "매일 실패"로 보고됐다).
    today = now_kst().date()
    day = today.isoformat()
    # SIGTERM 은 파이썬 예외가 아니라서 그냥 두면 돌던 job 이 고아로 남는다 — 예외로 바꾼다.
    previous = signal.signal(signal.SIGTERM, _raise_exit)
    try:
        results = run_nightly(a.repo_root, only=a.only, dry_run=a.dry_run, today=today)
    finally:
        signal.signal(signal.SIGTERM, previous)
    failed: list[str] = []
    for r in results:
        status = r.skipped or ("timeout" if r.timed_out else "ok" if r.rc == 0 else f"rc={r.rc}")
        print(f"{day}  {r.name:20}  {status:10}  {r.secs:8.1f}s")
        if r.skipped is None and (r.timed_out or r.rc != 0):
            failed.append(f"{r.name}({status})")
    if failed:
        # cron 로그에서 grep 한 줄로 잡히게 — 요약 JSON 만 보고는 아무도 실패를 못 봤다.
        repo = Path(a.repo_root).resolve().name
        print(f"{day}  kqc nightly: {repo} FAILED {' '.join(failed)}", file=sys.stderr)
    return min(len(failed), 1)


def _raise_exit(signum: int, _frame: object) -> None:
    """시그널을 ``SystemExit(128+signum)`` 으로 바꾼다."""
    raise SystemExit(128 + signum)


def _cmd_nightly_status(a: argparse.Namespace) -> int:
    """``kqc nightly status`` — 최근 야간 job 결과표를 출력한다.

    Args:
        a: ``out``·``days`` 를 담은 파싱 결과.

    Returns:
        가장 최근 결과가 실패인 job 이 있으면 1, 없으면 0.
    """
    rows = read_status(a.out, days=a.days, warn=lambda m: print(m, file=sys.stderr))
    if not rows:
        print("kqc nightly status: 기록 없음")
        return 0
    dates = sorted({d for r in rows for d in r.by_date})
    short = [d[5:] for d in dates]  # MM-DD
    width = max(len(f"{r.repo}/{r.name}") for r in rows)
    print(f"{'repo/job':{width}}  " + "  ".join(f"{d:>7}" for d in short) + "  streak")
    failed = 0
    for r in rows:
        cells = []
        for d in dates:
            s = r.by_date.get(d, "-")
            cells.append(f"{(s if len(s) <= 7 else s[:7]):>7}")
        mark = f"{r.fail_streak}d FAIL" if r.latest_failed else ""
        print(f"{r.repo + '/' + r.name:{width}}  " + "  ".join(cells) + f"  {mark}")
        failed += r.latest_failed
    return min(failed, 1)


def _cmd_pins(a: argparse.Namespace) -> int:
    """``kqc pins`` — 소비 레포의 krx-quant-core 핀 표를 출력한다.

    Args:
        a: ``root``·``repos`` 를 담은 파싱 결과.

    Returns:
        뒤처진 레포가 있으면 1, 없으면 0.
    """
    root = Path(a.root).expanduser()
    missing = [r for r in a.repos or [] if not (root / r).is_dir()]
    if missing:  # 오타를 조용히 빼면 "뒤처진 레포 없음"(exit 0)으로 읽힌다
        raise ValueError(f"no such repo under {root}: {', '.join(missing)}")
    pins = read_pins(root, a.repos or None)
    text, behind = format_table(pins)
    print(text)
    return min(behind, 1)


def _parser() -> argparse.ArgumentParser:
    """``kqc`` 인자 파서를 만든다.

    Returns:
        하위 명령을 모두 등록한 파서.
    """
    p = argparse.ArgumentParser(prog="kqc", description="simnode backtest run infrastructure")
    sub = p.add_subparsers(dest="cmd_name", required=True)

    r = sub.add_parser(
        "run",
        help="run a command on simnode at a pushed git sha",
        usage="kqc run [-h] [--ref REF] repo -- command ...",
    )
    r.add_argument("repo")
    r.add_argument("--ref", default="HEAD")
    r.set_defaults(func=_cmd_run, cmd=[])

    runs_p = sub.add_parser("runs").add_subparsers(dest="runs_cmd", required=True)
    ls = runs_p.add_parser("ls")
    ls.add_argument("label")
    ls.add_argument("--repo-root", default=".")
    ls.set_defaults(func=_cmd_runs_ls)
    sy = runs_p.add_parser("sync")
    sy.add_argument("repo_root")
    sy.set_defaults(func=_cmd_runs_sync)

    oos_p = sub.add_parser("oos").add_subparsers(dest="oos_cmd", required=True)
    de = oos_p.add_parser("define")
    de.add_argument("label")
    de.add_argument("--start", required=True)
    de.add_argument("--end", required=True)
    de.add_argument("--repo-root", default=".")
    de.set_defaults(func=_cmd_oos_define)

    pr = sub.add_parser("prereg").add_subparsers(dest="prereg_cmd", required=True)
    lk = pr.add_parser("lock")
    lk.add_argument("label")
    lk.add_argument("doc")
    lk.add_argument("--repo-root", default=".")
    lk.set_defaults(func=_cmd_prereg_lock)

    ni = sub.add_parser(
        "nightly",
        help="run research/nightly.toml jobs on simnode; `kqc nightly status` shows recent results",
    )
    ni.add_argument("repo_root", help="repo path, or the word 'status'")
    ni.add_argument("--only", default=None)
    ni.add_argument("--dry-run", action="store_true")
    ni.add_argument("--days", type=int, default=7, help="status: how many recent days")
    ni.add_argument("--out", default=None, help="status: nightly out dir (default ~/.kqc/nightly)")
    ni.set_defaults(func=_cmd_nightly)

    pi = sub.add_parser("pins", help="show which krx-quant-core version each consumer repo pins")
    pi.add_argument("repos", nargs="*", help="repo dir names under --root (default: consumers)")
    pi.add_argument("--root", default="~/git")
    pi.set_defaults(func=_cmd_pins)
    return p


def main(argv: list[str] | None = None) -> int:
    """``kqc`` 진입점.

    Args:
        argv: 명령행 인자(``None`` 이면 ``sys.argv[1:]``). ``--`` 뒤는 원격 명령.

    Returns:
        종료 코드(거절·잘못된 인자는 2).
    """
    argv = list(sys.argv[1:] if argv is None else argv)
    # ``--`` 뒤는 원격 명령이다. argparse 에 넘기면 옵션(--ref)과 섞이므로 먼저 떼어 낸다.
    cmd: list[str] = []
    if "--" in argv:
        i = argv.index("--")
        argv, cmd = argv[:i], argv[i + 1 :]
    a = _parser().parse_args(argv)
    if a.cmd_name == "run":
        a.cmd = cmd
    try:
        return int(a.func(a))
    except (RunRefused, ValueError, runindex.IndexUnavailable) as exc:
        print(f"kqc: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
