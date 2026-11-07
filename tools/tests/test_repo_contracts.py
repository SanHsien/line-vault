"""Repository governance and maintenance contract tests."""

import re
from pathlib import Path

from tools.check_links import find_broken_links

REPO_ROOT = Path(__file__).resolve().parents[2]

REQUIRED_FILES = (
    "README.md",
    "README.en.md",
    "AGENTS.md",
    "SECURITY.md",
    "CONTRIBUTING.md",
    "REVIEW.md",
    "docs/DEVELOPMENT.md",
    "docs/DECISIONS.md",
    "docs/ROADMAP.md",
    "docs/ROADMAP.en.md",
    "tools/dev_check.ps1",
    "tools/test_product.ps1",
    "tools/bootstrap_dev.ps1",
    "tools/check_links.py",
    "tools/check_dependency_freshness.py",
)

FORBIDDEN_PATTERNS = [
    re.compile(r"\bos\.system\s*\("),
    re.compile(r"\bshell\s*=\s*True\b"),
    re.compile(r"\beval\s*\("),
    re.compile(r"\bexec\s*\("),
    re.compile(r"except\s+Exception\s*:\s*pass"),
    # AGENTS.md: catch explicit exception types; a blanket handler hides program defects.
    re.compile(r"except\s+(?:Exception|BaseException)\b"),
]


def test_required_governance_files_exist():
    """Verify all required documentation and maintenance scripts exist."""
    missing = [rel for rel in REQUIRED_FILES if not (REPO_ROOT / rel).is_file()]
    assert not missing, f"Missing required repository files: {missing}"


def test_markdown_links_integrity():
    """Verify check_links.py finds zero broken relative links across maintained documents."""
    broken = find_broken_links()
    assert broken == [], f"Broken relative links found: {broken}"


def test_no_forbidden_code_patterns_in_codebase():
    """Verify no Python files in line_vault/ or tools/ use unsafe or prohibited code constructs."""
    violations: list[str] = []
    scan_dirs = [REPO_ROOT / "line_vault", REPO_ROOT / "tools"]

    for s_dir in scan_dirs:
        for py_path in s_dir.rglob("*.py"):
            if py_path.resolve() == Path(__file__).resolve():
                continue
            text = py_path.read_text(encoding="utf-8")
            for pattern in FORBIDDEN_PATTERNS:
                match = pattern.search(text)
                if match:
                    violations.append(
                        f"{py_path.relative_to(REPO_ROOT)}: forbidden pattern '{match.group(0)}' matched"
                    )

    assert violations == [], "Prohibited code patterns found:\n" + "\n".join(violations)


def test_ci_workflow_contracts():
    """Verify CI workflow is configured for windows-latest and defines read-only permissions."""
    ci_path = REPO_ROOT / ".github" / "workflows" / "ci.yml"
    assert ci_path.is_file(), "Missing .github/workflows/ci.yml"
    ci_text = ci_path.read_text(encoding="utf-8")

    assert "windows-latest" in ci_text
    assert "permissions:" in ci_text
    assert "contents: read" in ci_text


def _package_version() -> str:
    init_text = (REPO_ROOT / "line_vault" / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'^__version__\s*=\s*"([^"]+)"', init_text, re.MULTILINE)
    assert match, "line_vault/__init__.py must define __version__"
    return match.group(1)


def test_version_has_a_single_source():
    """`__version__` is the only place a version number is written by hand."""
    pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    project_section = pyproject.split("[project]", 1)[1].split("\n[", 1)[0]
    assert not re.search(r"^version\s*=", project_section, re.MULTILINE), "pyproject.toml must not hardcode a version"
    assert re.search(r'^dynamic\s*=\s*\[[^\]]*"version"', pyproject, re.MULTILINE)
    assert re.search(r'^version\s*=\s*\{\s*attr\s*=\s*"line_vault\.__version__"\s*\}', pyproject, re.MULTILINE)

    release_script = (REPO_ROOT / "tools" / "build_release.ps1").read_text(encoding="utf-8")
    assert not re.search(r'\$Version\s*=\s*"\d', release_script), "build_release.ps1 must not default to a literal version"

    version = _package_version()
    static_dir = REPO_ROOT / "line_vault" / "static"
    index_html = (static_dir / "index.html").read_text(encoding="utf-8")
    stale = sorted({v for v in re.findall(r"(?<![\w.])v?(\d+\.\d+\.\d+)(?![\w.])", index_html) if v != version})
    assert stale == [], f"index.html carries versions other than {version}: {stale}"
    app_js = (static_dir / "app.js").read_text(encoding="utf-8")
    assert not re.search(r'\|\|\s*"\d+\.\d+\.\d+"', app_js), "app.js must not fall back to a literal version"


def test_docs_do_not_hardcode_a_release_version():
    """Docs say 'single latest Release/Tag' without a version, so they cannot go stale."""
    names = ("README.md", "README.en.md", "AGENTS.md", "CONTRIBUTING.md", "docs/DEVELOPMENT.md")
    offenders = []
    for name in names:
        text = (REPO_ROOT / name).read_text(encoding="utf-8")
        for match in re.finditer(r"(?<![\w.])v?\d+\.\d+\.\d+(?![\w.])", text):
            offenders.append(f"{name}: {match.group(0)}")
    assert offenders == [], f"Hardcoded release versions in docs: {offenders}"
