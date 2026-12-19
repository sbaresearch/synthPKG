#!/usr/bin/env python3
"""Rewrite an archived SynthPKG-60 v1.0 tree into a new directory with neutral laboratory identifiers and typed appointments.

    python scripts/correct_synthpkg60.py --src <zenodo_tree> --dst <out_dir> [--no-verify]

The script rewrites laboratory observation identifiers to neutral identifiers and types appointments as ``schema:Event``.
The source tree is never modified; the output is a new directory (a non-empty ``--dst`` is refused).

1. Lab-observation IRIs ``persona_NNN_lab_<condition-slug>_<n>_<m>`` are renamed to ``persona_NNN_labobs_<k:05d>``;
   ``k`` counts the old IRIs of one persona in one archetype directory in sorted order, from 1. (Persona ids repeat across
   archetype directories, so the mapping is per archetype directory.)
2. Appointments (nodes typed both ``schema:Event`` and ``schema:MedicalClinic``) keep only ``schema:Event``. Facilities that
   are only typed ``schema:MedicalClinic`` are untouched. Each retyped appointment's clinic (its ``schema:location``) also
   gains ``clinic schema:event appointment``, as the fixed generator emits (one added triple per located appointment). The ``alt_query`` texts of ``benchmark/qa/*/*/qa_questions.json``
   that detect appointments by ``schema:MedicalClinic`` (t02, t03, t47, t48) are rewritten to the ``schema:Event`` pattern
   of ``privpkg/generator/qa_alt_queries_blind.py``.

Inputs: a SynthPKG-60 v1.0 tree (``--src``). Outputs: the rewritten tree in ``--dst`` with a regenerated ``SHA256SUMS``,
the input ``EVALUATED-SHA256SUMS`` copied unchanged as ``EVALUATED-SHA256SUMS.original``, and ``lab_iri_mapping.csv``;
the per-step counts are printed as JSON.

All ``.ttl``, ``.nq``, ``.json`` and ``.jsonl`` files are scanned; only the exact IRI pattern is replaced, so unrelated
``_lab_`` strings (``benchmark_lab_protocol.md`` ...) are left alone. Other files are copied byte for byte. With
verification (default) ``SHA256SUMS`` and ``EVALUATED-SHA256SUMS`` of the source are checked first and the run aborts on
any mismatch (``--no-verify`` skips this). The tree is built in a temporary directory next to ``--dst`` and renamed at
the end.

Standard library only.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import shutil
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

SUMS_FILES = ("SHA256SUMS", "EVALUATED-SHA256SUMS")
EVAL_ORIG = "EVALUATED-SHA256SUMS.original"
TEXT_SUFFIXES = {".ttl", ".nq", ".json", ".jsonl"}
ARCH_RE = re.compile(r"^[A-Z]{2}_[A-Za-z0-9_]+$")

LAB_RE = re.compile(
    r"(?<![A-Za-z0-9_])(persona_\d+)_lab_([a-z][a-z0-9_]*?_\d+_\d+)(?![A-Za-z0-9_])")
_TYPE = r"(?:<[^>\s]*>|[A-Za-z][\w-]*:[\w-]*)"
TYPE_STMT_RE = re.compile(rf"(?m)^(\S+)([ \t]+a[ \t]+)({_TYPE}(?:\s*,\s*{_TYPE})*)(?=\s*[;.])")
EVENT = {"schema:Event", "<https://schema.org/Event>", "<http://schema.org/Event>"}
CLINIC = {"schema:MedicalClinic", "<https://schema.org/MedicalClinic>", "<http://schema.org/MedicalClinic>"}
NQ_TYPE = "<http://www.w3.org/1999/02/22-rdf-syntax-ns#type>"
NQ_LOCATION = {"https://schema.org/location", "http://schema.org/location"}


class ChecksumError(RuntimeError):
    pass


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_sums(p: Path) -> list[tuple[str, str]]:
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        if line.strip():
            digest, _, rel = line.partition("  ")
            out.append((digest, rel.strip()))
    return out


def verify_sums(root: Path) -> int:
    """Check every entry of SHA256SUMS / EVALUATED-SHA256SUMS in ``root``; raise ChecksumError on any problem."""
    bad, n = [], 0
    for name in SUMS_FILES:
        sums = root / name
        if not sums.is_file():
            if name == "EVALUATED-SHA256SUMS" and (root / EVAL_ORIG).is_file():
                continue  # corrected tree: SHA256SUMS covers every file
            raise ChecksumError(f"missing {name} in {root}")
        for digest, rel in read_sums(sums):
            n += 1
            f = root / rel
            if not f.is_file():
                bad.append(f"{name}: missing {rel}")
            elif sha256_file(f) != digest:
                bad.append(f"{name}: mismatch {rel}")
    if bad:
        raise ChecksumError(f"{len(bad)} checksum problem(s), e.g. {bad[:5]}")
    return n


def archetype_of(rel: Path) -> str:
    for part in rel.parts[:-1]:
        if ARCH_RE.match(part):
            return part
    return ""


def _is_text(rel: Path) -> bool:
    return rel.suffix in TEXT_SUFFIXES


def collect_labs(files: list[tuple[Path, Path]]) -> dict[tuple[str, str], list[str]]:
    """(archetype, persona) -> sorted unique old local names ``persona_001_lab_<slug>_<n>_<m>``."""
    found: dict[tuple[str, str], set[str]] = defaultdict(set)
    for src, rel in files:
        if not _is_text(rel):
            continue
        arch = archetype_of(rel)
        for m in LAB_RE.finditer(src.read_text(encoding="utf-8")):
            if not arch:
                raise ValueError(f"lab IRI {m.group(0)} in {rel}: archetype directory cannot be determined")
            found[(arch, m.group(1))].add(m.group(0))
    return {k: sorted(v) for k, v in found.items()}


def build_mapping(labs: dict[tuple[str, str], list[str]]) -> dict[tuple[str, str], str]:
    """(archetype, old local name) -> new local name."""
    mapping = {}
    for (arch, persona), olds in sorted(labs.items()):
        for k, old in enumerate(olds, 1):
            mapping[(arch, old)] = f"{persona}_labobs_{k:05d}"
    return mapping


def _drop_clinic_ttl(text: str, retyped: set[str], links: set[tuple[str, str]]) -> str:
    local: set[str] = set()

    def repl(m: re.Match) -> str:
        types = re.split(r"\s*,\s*", m.group(3))
        if not (set(types) & EVENT and set(types) & CLINIC):
            return m.group(0)
        local.add(m.group(1))
        kept = [t for t in types if t not in CLINIC]
        return f"{m.group(1)}{m.group(2)}{', '.join(kept)}"
    text = TYPE_STMT_RE.sub(repl, text)
    retyped |= local
    pred = "schema:event" if re.search(r"(?m)^@prefix schema:", text) else "<https://schema.org/event>"
    loc = r"(?:schema:location|<https?://schema\.org/location>)"
    add = []
    for subj in sorted(local):
        block = re.search(rf"(?m)^{re.escape(subj)}[ \t][^\n]*(?:\n[ \t]+[^\n]*)*", text)
        for clinic in re.findall(rf"{loc}[ \t]+(\S+?)[ \t]*[;.,]?(?=\s|$)", block.group(0) if block else ""):
            links.add((clinic, subj))
            add.append(f"{clinic} {pred} {subj} .\n")
    if add:
        text = text.rstrip("\n") + "\n\n" + "".join(add)
    return text


def _drop_clinic_nq(text: str, retyped: set[str], links: set[tuple[str, str]]) -> str:
    lines = text.splitlines(keepends=True)
    events: set[tuple[str, str]] = set()  # (subject, graph) typed Event
    parsed = []
    for ln in lines:
        parts = ln.split(None, 3)
        parsed.append(parts)
        if len(parts) == 4 and parts[1] == NQ_TYPE and parts[2].strip("<>") in {t.strip("<>") for t in EVENT}:
            events.add((parts[0], parts[3].rsplit(".", 1)[0].strip()))
    out, local = [], set()
    for ln, parts in zip(lines, parsed):
        if (len(parts) == 4 and parts[1] == NQ_TYPE and parts[2] in CLINIC
                and (parts[0], parts[3].rsplit(".", 1)[0].strip()) in events):
            retyped.add(parts[0])
            local.add((parts[0], parts[3].rsplit(".", 1)[0].strip()))
            continue
        out.append(ln)
    add = []
    for parts in parsed:
        if (len(parts) == 4 and parts[1].strip("<>") in NQ_LOCATION
                and (parts[0], parts[3].rsplit(".", 1)[0].strip()) in local):
            graph = parts[3].rsplit(".", 1)[0].strip()
            links.add((parts[2], parts[0]))
            add.append(f"{parts[2]} {parts[1].replace('location', 'event')} {parts[0]} {graph} .\n")
    if add:
        if out and not out[-1].endswith("\n"):
            out[-1] += "\n"
        out.extend(add)
    return "".join(out)


_QA_ALT_REWRITES = (
    # t02: appointments counted by clinic typing
    ("?a a schema:MedicalClinic }", "?a a schema:Event ; schema:medicalSpecialty ?_sp }"),
    # t03 / t47 / t48: appointments with a specialty
    ("?a a schema:MedicalClinic ; schema:medicalSpecialty", "?a a schema:Event ; schema:medicalSpecialty"),
)


def rewrite_qa_queries(text: str) -> str:
    """Make appointment-detecting query texts use schema:Event (the retyped appointments no longer match
    schema:MedicalClinic). Textual, so the JSON layout is kept; works on the escaped JSON form too."""
    for old, new in _QA_ALT_REWRITES:
        text = text.replace(old, new)
    return text


def rewrite_text(rel: Path, text: str, mapping: dict[tuple[str, str], str], retyped: set[str],
                 links: set[tuple[str, str]] | None = None) -> tuple[str, int]:
    links = set() if links is None else links
    arch = archetype_of(rel)
    n_lab = 0

    def sub(m: re.Match) -> str:
        nonlocal n_lab
        n_lab += 1
        return mapping[(arch, m.group(0))]

    new = LAB_RE.sub(sub, text)
    if rel.name == "qa_questions.json":
        new = rewrite_qa_queries(new)
    if rel.suffix == ".ttl":
        new = _drop_clinic_ttl(new, retyped, links)
    elif rel.suffix == ".nq":
        new = _drop_clinic_nq(new, retyped, links)
    elif rel.suffix in (".json", ".jsonl") and new != text:
        # Values are ASCII IRIs, so a textual replacement equals parse -> replace -> dump; keep the file layout and
        # check that the result still parses.
        if rel.suffix == ".json":
            json.loads(new)
        else:
            for ln in new.splitlines():
                if ln.strip():
                    json.loads(ln)
    return new, n_lab


def correct_tree(src: Path, dst: Path, verify: bool = True) -> dict:
    src, dst = Path(src), Path(dst)
    if not src.is_dir():
        raise FileNotFoundError(src)
    if dst.exists() and any(dst.iterdir()):
        raise FileExistsError(f"{dst} exists and is not empty (never overwritten)")
    if verify:
        verify_sums(src)
    dst.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=f".{dst.name}.tmp-", dir=dst.parent))
    try:
        counts = _build(src, work)
        if dst.exists():
            dst.rmdir()  # empty (checked above)
        work.rename(dst)
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        raise
    return counts


def _build(src: Path, dst: Path) -> dict:
    files = [(p, p.relative_to(src)) for p in sorted(src.rglob("*")) if p.is_file()]
    labs = collect_labs(files)
    mapping = build_mapping(labs)

    retyped_nodes: set[tuple[str, str]] = set()
    link_nodes: set[tuple[str, str, str]] = set()
    lab_tokens = rewritten = 0
    for p, rel in files:
        out = dst / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        if rel.as_posix() in SUMS_FILES:
            if rel.as_posix() == "EVALUATED-SHA256SUMS":
                shutil.copy2(p, dst / EVAL_ORIG)
            continue
        if not _is_text(rel):
            shutil.copy2(p, out)
            continue
        text = p.read_text(encoding="utf-8")
        local: set[str] = set()
        file_links: set[tuple[str, str]] = set()
        new, n = rewrite_text(rel, text, mapping, local, file_links)
        lab_tokens += n
        retyped_nodes |= {(archetype_of(rel), re.split(r'[/:#]', s.strip('<>'))[-1]) for s in local}
        link_nodes |= {(archetype_of(rel), *(re.split(r'[/:#]', x.strip('<>'))[-1] for x in l)) for l in file_links}
        if new != text:
            rewritten += 1
            out.write_text(new, encoding="utf-8")
        else:
            shutil.copy2(p, out)

    # post-conditions (fail fast)
    for _, rel in files:
        if _is_text(rel):
            t = (dst / rel).read_text(encoding="utf-8")
            if LAB_RE.search(t):
                raise RuntimeError(f"lab IRI left in {rel}")

    for _, rel in files:
        if rel.name == "qa_questions.json":
            t = (dst / rel).read_text(encoding="utf-8")
            if "MedicalClinic ; schema:medicalSpecialty" in t or "?a a schema:MedicalClinic }" in t:
                raise RuntimeError(f"appointment query still typed MedicalClinic in {rel}")

    # an idempotent re-run (nothing renamed) keeps the mapping copied from the input
    if mapping or not (dst / "lab_iri_mapping.csv").exists():
        with (dst / "lab_iri_mapping.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["archetype_dir", "old_iri", "new_iri"])
            for (arch, old), new in sorted(mapping.items()):
                w.writerow([arch, old, new])

    # regenerate SHA256SUMS over the same path lists; the input EVALUATED-SHA256SUMS is kept as .original
    s = src / "SHA256SUMS"
    if s.is_file():
        lines = []
        for _, rel in read_sums(s):
            rel = EVAL_ORIG if rel == "EVALUATED-SHA256SUMS" else rel
            lines.append(f"{sha256_file(dst / rel)}  {rel}")
        (dst / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="utf-8")

    return {"lab_iris_renamed": len(mapping), "appointments_retyped": len(retyped_nodes),
            "clinic_links_added": len(link_nodes),
            "files_rewritten": rewritten}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], epilog="\n\n".join(__doc__.split("\n\n")[1:]),
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--src", required=True, type=Path)
    ap.add_argument("--dst", required=True, type=Path)
    ap.add_argument("--no-verify", action="store_true", help="skip the SHA256SUMS check of the source")
    a = ap.parse_args(argv)
    try:
        counts = correct_tree(a.src, a.dst, verify=not a.no_verify)
    except (ChecksumError, FileExistsError, FileNotFoundError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(json.dumps(counts))
    return 0


if __name__ == "__main__":
    sys.exit(main())
