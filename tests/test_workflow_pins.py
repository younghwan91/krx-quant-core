"""CI 공급망 — 워크플로의 서드파티 액션은 40자 커밋 SHA 로 고정한다(AUDIT L16).

``@v4``·``@release/v1`` 같은 태그·브랜치는 상류에서 움직일 수 있다. publish.yml 의 배포 잡은
``id-token: write``(PyPI OIDC)를 받으므로, 움직인 참조가 되돌릴 수 없는 배포 권한으로 남의 코드를
돌리게 된다. 새 액션을 더하거나 올릴 때 태그로 되돌아가지 않게 여기서 막는다.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"

# sdist 에는 .github/ 가 없다 — 레포 체크아웃에서만 본다.
pytestmark = pytest.mark.skipif(not WORKFLOWS.is_dir(), reason="레포 체크아웃에서만")

_USES = re.compile(r"^\s*(?:-\s+)?uses:\s*(\S+)(.*)$")
_SHA = re.compile(r"^[0-9a-f]{40}$")


def _uses() -> list[tuple[str, int, str, str]]:
    out = []
    for wf in sorted(WORKFLOWS.glob("*.y*ml")):
        for n, line in enumerate(wf.read_text(encoding="utf-8").splitlines(), 1):
            m = _USES.match(line)
            if m:
                out.append((wf.name, n, m.group(1), m.group(2)))
    return out


def test_workflows_have_uses_lines():
    names = {wf for wf, *_ in _uses()}
    assert {"ci.yml", "publish.yml"} <= names


@pytest.mark.parametrize(("wf", "line", "ref", "rest"), _uses())
def test_third_party_actions_pinned_to_sha(wf, line, ref, rest):
    if ref.startswith(("./", "docker://")):
        return  # 로컬 액션·도커 이미지는 이 검사 밖
    _, _, version = ref.partition("@")
    assert _SHA.match(version), f"{wf}:{line} {ref} — 40자 커밋 SHA 로 고정하고 태그는 주석으로"
    assert re.search(r"#\s*\S", rest), f"{wf}:{line} SHA 옆에 태그 주석(# vX.Y.Z)을 남긴다"


def test_pypi_token_job_runs_no_build_code():
    """``id-token: write`` 잡은 받은 파일을 올리기만 한다 — 빌드 도구는 버전 고정이 없다."""
    text = (WORKFLOWS / "publish.yml").read_text(encoding="utf-8")
    jobs = re.split(r"^  (?=[\w-]+:$)", text.split("\njobs:\n", 1)[1], flags=re.M)
    holders = [j for j in jobs if re.search(r"^\s+id-token: write", j, re.M)]
    assert [j.split(":", 1)[0] for j in holders] == ["publish"]
    assert not re.search(r"^\s+(?:-\s+)?run:|actions/checkout", holders[0], re.M)
