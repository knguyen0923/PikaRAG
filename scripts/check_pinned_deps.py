"""Fail if any `==`-pinned line in requirements.txt lacks an explanatory comment.

Forces every pinned dependency to record *why* it's pinned (a real
compatibility reason, not "# pinned") the same way the torch pin already
does, so future readers don't have to dig through git history to find out.
"""
import re
import sys
from pathlib import Path

PIN_RE = re.compile(r"^[A-Za-z0-9_.\-]+==")

_ROOT = Path(__file__).resolve().parent.parent
REQUIREMENTS_PATH = _ROOT / "requirements.txt"
# Needs Python >= 3.10 (the mcp SDK), so it lives apart from requirements.txt.
MCP_REQUIREMENTS_PATH = _ROOT / "requirements-mcp.txt"
LANGGRAPH_REQUIREMENTS_PATH = _ROOT / "requirements-langgraph.txt"


def find_undocumented_pins(lines: list[str]) -> list[str]:
    undocumented = []
    for i, line in enumerate(lines):
        if not PIN_RE.match(line.strip()):
            continue
        preceding = lines[i - 1].strip() if i > 0 else ""
        if not preceding.startswith("#"):
            undocumented.append(line.strip())
    return undocumented


def collect_undocumented_pins(paths: list) -> list[str]:
    undocumented = []
    for path in paths:
        if path.exists():
            undocumented += find_undocumented_pins(path.read_text().splitlines())
    return undocumented


def main(extra_paths=None) -> int:
    paths = [REQUIREMENTS_PATH, MCP_REQUIREMENTS_PATH, LANGGRAPH_REQUIREMENTS_PATH] + [Path(p) for p in (extra_paths or [])]
    missing = [path for path in paths if not path.exists()]
    if missing:
        for path in missing:
            print(f"Requirements file not found: {path}", file=sys.stderr)
        return 1
    undocumented = collect_undocumented_pins(paths)
    if undocumented:
        print("Pinned dependencies missing an explanatory comment:", file=sys.stderr)
        for dep in undocumented:
            print(f"  - {dep}", file=sys.stderr)
        print(
            "\nAdd a comment line directly above each pin explaining why it's "
            "pinned (see the torch pin in requirements.txt for the pattern).",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
