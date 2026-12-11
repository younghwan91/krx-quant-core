"""PyPI README 변환 검증 — pyproject 의 fancy-pypi-readme 규칙 후 상대 경로가 남지 않는가.

``hatch-fancy-pypi-readme`` 는 빌드 의존성이라 ``[dev]`` 환경에 없을 수 있다.
``pyproject.toml`` 의 ``fragments``·``substitutions`` 를 표준 라이브러리로 적용해
PyPI 에 올라갈 본문을 재현하고, 상대 링크·상대 이미지·``#앵커``·``<picture>`` 가 남지 않는지 본다.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO_SLUG = "younghwan91/krx-quant-core"


def _render_pypi_readme() -> str:
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert "readme" in pyproject.get("project", {}).get("dynamic", [])
    cfg = pyproject["tool"]["hatch"]["metadata"]["hooks"]["fancy-pypi-readme"]
    parts = [
        (ROOT / frag["path"]).read_text(encoding="utf-8")
        if "path" in frag
        else frag["text"]
        for frag in cfg["fragments"]
    ]
    text = "".join(parts)
    for sub in cfg.get("substitutions", []):
        flags = re.IGNORECASE if sub.get("ignore-case", False) else 0
        text = re.sub(sub["pattern"], sub["replacement"], text, flags=flags)
    return text


def test_pypi_readme_has_no_relative_links_or_images():
    rendered = _render_pypi_readme()
    assert "<picture>" not in rendered and "<source" not in rendered

    md_links = re.findall(r"!?\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)", rendered)
    assert md_links
    for url in md_links:
        assert url.startswith(("https://", "http://")), (
            f"PyPI README 에 상대/앵커 마크다운 링크 잔존: {url}"
        )

    html_urls = re.findall(r"""(?:src|srcset|href)=["']([^"']+)["']""", rendered)
    assert html_urls
    for url in html_urls:
        assert url.startswith(("https://", "http://")), (
            f"PyPI README 에 상대 HTML URL 잔존: {url}"
        )


def test_pypi_readme_repo_urls_point_to_existing_targets():
    if not (ROOT / "docs").is_dir():
        return
    rendered = _render_pypi_readme()
    raw_prefix = f"https://raw.githubusercontent.com/{REPO_SLUG}/main/"
    blob_prefix = f"https://github.com/{REPO_SLUG}/blob/main/"
    tree_prefix = f"https://github.com/{REPO_SLUG}/tree/main/"

    for url in re.findall(r"""src=["']([^"']+)["']""", rendered):
        if url.startswith(raw_prefix):
            rel = url.removeprefix(raw_prefix)
            assert (ROOT / rel).is_file(), f"PyPI 이미지 대상 없음: {rel}"

    for url in re.findall(r"\]\(([^)\s]+)\)", rendered):
        for prefix in (blob_prefix, tree_prefix):
            if url.startswith(prefix):
                rel = url.removeprefix(prefix).partition("#")[0]
                assert (ROOT / rel).exists(), f"PyPI 링크 대상 없음: {rel}"
