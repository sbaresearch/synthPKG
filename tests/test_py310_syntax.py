"""Every tracked .py file must be valid for Python 3.10/3.11.

`ast.parse(feature_version=...)` does not reject PEP 701 f-strings or PEP 695 syntax when run on a newer
interpreter, so those 3.12-only constructs are checked explicitly on the AST.
"""
import ast
import re
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
FILES = subprocess.run(["git", "ls-files", "*.py"], cwd=REPO, capture_output=True, text=True, check=True).stdout.split()
_QUOTE = re.compile(r'^[A-Za-z]*("""|\'\'\'|"|\')')


def py312_only(src: str) -> list[str]:
    tree = ast.parse(src, feature_version=(3, 10))
    problems = []
    for node in ast.walk(tree):
        if isinstance(node, ast.TypeAlias) or getattr(node, "type_params", None):
            problems.append(f"line {node.lineno}: PEP 695 syntax")
        if isinstance(node, ast.JoinedStr):
            seg = ast.get_source_segment(src, node) or ""
            m = _QUOTE.match(seg)
            quote = m.group(1) if m else '"'
            for part in node.values:
                if isinstance(part, ast.FormattedValue):
                    expr = ast.get_source_segment(src, part.value) or ""
                    if "\\" in expr:
                        problems.append(f"line {part.lineno}: backslash in f-string expression")
                    elif len(quote) == 1 and quote in expr:
                        problems.append(f"line {part.lineno}: f-string expression reuses the outer quote")
    return problems


def test_checker_detects_known_312_constructs():
    assert py312_only("x = f\"{c.replace('_', r'\\_')}\"")
    assert py312_only('x = f"{d["k"]}"')
    assert not py312_only("x = f\"{d['k']}\"")


@pytest.mark.parametrize("rel", FILES)
def test_valid_for_py310(rel):
    assert py312_only((REPO / rel).read_text(encoding="utf-8")) == []
