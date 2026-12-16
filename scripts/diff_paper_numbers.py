#!/usr/bin/env python3
"""Diff of the generated paper numbers against the paper's current ones (macro by macro, old -> new).

    python scripts/diff_paper_numbers.py OLD_TABLES_DIR NEW_TABLES_DIR [--out diff.md]

Compares ``numbers.tex`` (changed / added / removed macros) and reports which other generated table files differ.
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

MACRO = re.compile(r"\\newcommand\{\\num(\w+)\}\{(.*)\}\s*$")


def parse_macros(text: str) -> dict[str, str]:
    return {m.group(1): m.group(2) for line in text.splitlines() if (m := MACRO.match(line))}


def diff_macros(old: dict, new: dict):
    changed = {k: (old[k], new[k]) for k in old.keys() & new.keys() if old[k] != new[k]}
    return changed, {k: new[k] for k in new.keys() - old.keys()}, {k: old[k] for k in old.keys() - new.keys()}


def used_macros(paper_dir: Path, skip: Path) -> set[str]:
    """Names of the ``\\num<Name>`` macros the paper's .tex files use (the generated numbers files excluded)."""
    names: set[str] = set()
    for f in paper_dir.rglob("*.tex"):
        if f.resolve() != skip.resolve() and f.name not in ("numbers.tex", "numbers-pending.tex", "eqone-numbers.tex"):
            names |= set(re.findall(r"\\num([A-Za-z]+)", f.read_text(errors="ignore")))
    return names


def render(old_dir: Path, new_dir: Path, paper_dir: Path | None = None) -> str:
    old, new = (parse_macros((d / "numbers.tex").read_text()) for d in (old_dir, new_dir))
    changed, added, removed = diff_macros(old, new)
    L = [f"# Paper numbers diff: {old_dir} -> {new_dir}", "",
         f"{len(old)} old macros, {len(new)} new: {len(changed)} changed, {len(added)} added, {len(removed)} removed, "
         f"{len(old) - len(changed) - len(removed)} unchanged.", ""]
    L += [f"## Changed ({len(changed)}), old -> new", ""] + [f"- `{k}`: {o} -> {n}" for k, (o, n) in sorted(changed.items())]
    L += ["", f"## Removed ({len(removed)}), only in old", ""] + [f"- `{k}`: {v}" for k, v in sorted(removed.items())]
    L += ["", f"## Added ({len(added)}), only in new", ""] + [f"- `{k}`: {v}" for k, v in sorted(added.items())]
    if paper_dir:
        used = used_macros(paper_dir, old_dir / "numbers.tex")
        L += ["", f"## Used by the paper text ({paper_dir}) and changed or removed", ""]
        L += [f"- `{k}`: {o} -> {n}" for k, (o, n) in sorted(changed.items()) if k in used]
        L += [f"- `{k}`: {v} -> REMOVED" for k, v in sorted(removed.items()) if k in used]
    L += ["", "## Other table files", ""]
    for p in sorted(set(f.name for f in old_dir.glob("*.tex")) | set(f.name for f in new_dir.glob("*.tex"))):
        if p == "numbers.tex":
            continue
        a, b = old_dir / p, new_dir / p
        state = "new only" if not a.is_file() else "old only" if not b.is_file() else "identical" if a.read_text() == b.read_text() else "differs"
        L.append(f"- `{p}`: {state}")
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("old", type=Path)
    ap.add_argument("new", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--paper", type=Path, help="paper source dir: also list the changed/removed macros its text uses")
    a = ap.parse_args()
    text = render(a.old, a.new, a.paper)
    a.out.write_text(text) if a.out else print(text)
