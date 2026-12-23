"""The docs must not drift from the code: local links resolve, the README example prints what the README shows, the
printed Claude Code environment is the real one, and every option, environment variable, default, limit and quoted
error message in the docs is the code's."""

from __future__ import annotations

import argparse
import http.client
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

import copilot_proxy as cp

ROOT = Path(__file__).resolve().parent.parent
PAGES = [ROOT / "README.md", ROOT / "CONTRIBUTING.md", ROOT / "SECURITY.md", *sorted((ROOT / "docs").glob("*.md"))]
SOURCE = (ROOT / "copilot_proxy.py").read_text(encoding="utf-8")
REFERENCE = ROOT / "docs" / "reference.md"
GETTING_STARTED = ROOT / "docs" / "getting-started.md"
# Quoted in the troubleshooting table, but written by another program: Copilot, Claude Code, argparse, the OS.
EXTERNAL = (
    "The requested model is not supported. (model_not_supported)",
    "API Error: 400",
    "does not support reasoning effort",
    "adaptive thinking is not supported",
    "copilot_proxy.py: error: unrecognized arguments: -v",
    "Address already in use",
    "event: error",
)


def text(page: Path) -> str:
    return page.read_text(encoding="utf-8")


def section(page: Path, heading: str) -> str:
    """The text under a heading (any level), up to the next heading of the same or a higher level."""
    lines = text(page).split("\n")
    start = next(i for i, line in enumerate(lines) if line.lstrip("#").strip() == heading and line.startswith("#"))
    level = len(lines[start]) - len(lines[start].lstrip("#"))
    out = []
    for line in lines[start + 1:]:
        if line.startswith("#") and len(line) - len(line.lstrip("#")) <= level:
            break
        out.append(line)
    return "\n".join(out)


def rows(block: str) -> list[list[str]]:
    """The body rows of the Markdown tables in a block, as lists of cells (an escaped \\| stays in its cell)."""
    out = []
    for line in block.split("\n"):
        if line.startswith("|") and not line.startswith("|---"):
            out.append([c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", line.strip())[1:-1]])
    return [r for r in out if r and r[0] not in ("Option", "Variable", "Limit", "What you see", "File")]


def code_spans(cell: str) -> list[str]:
    return re.findall(r"`([^`]+)`", cell)


def anchors(page: Path) -> set[str]:
    heads = re.findall(r"^#+ (.+)$", text(page), re.MULTILINE)
    return {re.sub(r"[^\w\- ]", "", h.strip().lower()).replace(" ", "-") for h in heads}


@pytest.mark.parametrize("page", PAGES, ids=lambda p: p.relative_to(ROOT).as_posix())
def test_local_links_resolve(page: Path) -> None:
    body = text(page)
    targets = re.findall(r"\]\(([^)\s]+)\)", body) + re.findall(r'(?:src|href)="([^"]+)"', body)
    assert targets
    for target in targets:
        if target.startswith(("http://", "https://", "mailto:")):
            continue
        path, _, frag = target.partition("#")
        dest = (page.parent / path).resolve() if path else page
        assert dest.exists(), f"{page.name}: broken link {target}"
        if frag:
            assert frag in anchors(dest), f"{page.name}: no heading #{frag} in {dest.name}"


def test_readme_example_prints_what_the_readme_shows() -> None:
    shown = re.findall(r"<!-- output: python3 (\S+) -->\n```text\n(.*?)\n```", text(ROOT / "README.md"), re.DOTALL)
    assert len(shown) == 1
    script, output = shown[0]
    run = subprocess.run([sys.executable, str(ROOT / script)], cwd=ROOT, capture_output=True, text=True, timeout=60,
                         check=False)
    assert run.returncode == 0, run.stderr
    assert run.stdout.rstrip("\n") == output


def test_claude_code_environment_shown_is_what_start_c_prints() -> None:
    block = re.search(r"<!-- env: start -c -->\n```bash\n(.*?)\n```", text(GETTING_STARTED), re.DOTALL)
    assert block
    lines = [line.rstrip(" \\") for line in block[1].split("\n")]
    assert lines[-1] == "claude"
    shown = dict(line.split("=", 1) for line in lines[:-1])
    args = cp.build_parser().parse_args(["start", "-c"])
    catalog = cp.ModelCatalog(cp.TokenManager("unused"), args.model, args.small_model, args.any_model)
    base = f"http://{args.host}:{args.port}"
    assert shown == cp.claude_code_env(base, catalog, args.model, args.small_model, args.subagent_model)


def parsers(monkeypatch: pytest.MonkeyPatch) -> dict[str, argparse.ArgumentParser]:
    """The parser of each reference section, built with no environment overrides and HOME=/HOME."""
    for name in re.findall(r"\b(COPILOT_PROXY_\w+|XDG_\w+)", SOURCE):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", "/HOME")
    top = cp.build_parser()
    sub = next(a for a in top._actions if isinstance(a, argparse._SubParsersAction))
    return {"Global options": top, **{f"`{name}` options": p for name, p in sub.choices.items()}}


def shown_default(action: argparse.Action) -> str:
    if action.default in (None, False):
        return "-"
    return str(action.default).replace("/HOME", "~")


def test_every_option_has_a_reference_row_with_its_default(monkeypatch: pytest.MonkeyPatch) -> None:
    for heading, parser in parsers(monkeypatch).items():
        table = {}
        for cells in rows(section(REFERENCE, heading)):
            names = tuple(s.split()[0] for s in code_spans(cells[0]) if s.startswith("-"))
            table[names] = cells[1].strip("`")
        actions = [a for a in parser._actions if a.option_strings and not isinstance(a, argparse._HelpAction)]
        expected = {tuple(a.option_strings): shown_default(a) for a in actions}
        assert table == expected, heading


def env_rows() -> dict[str, list[str]]:
    out = {}
    for cells in rows(section(REFERENCE, "Environment variables")):
        for name in code_spans(cells[0]):
            out[name] = cells
    return out


def test_every_environment_variable_has_a_reference_row_with_its_default() -> None:
    table = env_rows()
    read = set(re.findall(r'os\.environ(?:\.get\(|\[)"(\w+)"', SOURCE)) | set(re.findall(r'_env_int\("(\w+)"', SOURCE))
    assert read - set(table) == set(), "variables read by the code with no row in docs/reference.md"
    for name, default in re.findall(r'os\.environ\.get\("(\w+)", "([^"]*)"\)', SOURCE):
        assert table[name][1] == f"`{default}`", name
    for name, default, lo, hi in re.findall(r'_env_int\("(\w+)", ([\d_]+), ([\d_]+), ([\d_]+)\)', SOURCE):
        assert table[name][1] == f"`{int(default)}`", name
        assert f"({int(lo)} to {int(hi)})" in table[name][2], name


LIMITS: dict[str, Any] = {
    "MAX_BODY": f"{cp.MAX_BODY // 2**20} MB",
    "MAX_JSON_ITEMS": str(cp.MAX_JSON_ITEMS),
    "CLIENT_TIMEOUT": f"{cp.CLIENT_TIMEOUT} s",
    "CONNECT_TIMEOUT": f"{cp.CONNECT_TIMEOUT} s",
    "REQUEST_TIMEOUT": f"{cp.REQUEST_TIMEOUT} s",
    "MAX_RETRY_WAIT": f"{cp.MAX_RETRY_WAIT:g} s",
    "POOL_MAX_IDLE": str(cp.POOL_MAX_IDLE),
    "POOL_IDLE_SECONDS": f"{cp.POOL_IDLE_SECONDS:g} s",
    "ModelCatalog.MAX_AGE": f"{cp.ModelCatalog.MAX_AGE:g} s",
    "http.client": f"{http.client._MAXHEADERS}, {http.client._MAXLINE}",  # type: ignore[attr-defined]
}


def test_limits_in_the_reference_are_the_code_constants() -> None:
    table = {code_spans(cells[2])[0]: cells[1] for cells in rows(section(REFERENCE, "Limits and timeouts"))}
    assert table == LIMITS


def rendered_source() -> str:
    """The code with each constant in an f-string replaced by its value and any other placeholder by '...'."""
    values = {name: str(getattr(cp, name)) for name in ("CLIENT_TIMEOUT", "MAX_BODY", "MAX_JSON_ITEMS")}
    return re.sub(r"\{([^{}]*)\}", lambda m: values.get(m[1], "..."), SOURCE)


def test_messages_in_the_troubleshooting_table_are_the_code_messages() -> None:
    code = rendered_source()
    quoted = [s for cells in rows(section(GETTING_STARTED, "Troubleshooting")) for s in code_spans(cells[0])]
    assert len(quoted) >= 20
    fragments = []
    for message in quoted:
        if message.startswith("/"):
            continue  # a route, not a message
        for external in EXTERNAL:
            message = message.replace(external, "...")
        fragments += [f.strip() for f in message.split("...") if len(f.strip()) >= 4]
    assert [f for f in fragments if f not in code] == [], "quoted in docs/getting-started.md, not in copilot_proxy.py"


def test_every_test_file_has_a_row_in_contributing() -> None:
    listed = {code_spans(cells[0])[0] for cells in rows(section(ROOT / "CONTRIBUTING.md", "Check your change"))}
    assert listed == {p.name for p in (ROOT / "tests").glob("test_*.py")}


def test_pages_the_code_points_to_have_the_section_it_names() -> None:
    named = re.findall(r'see "\s*"(docs/[\w-]+\.md), ([^."]+)\.', SOURCE)
    assert named
    for page, heading in named:
        assert section(ROOT / page, heading)
    assert "see README" not in SOURCE
