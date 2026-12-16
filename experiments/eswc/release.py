"""Release packaging: one Core tarball (all graphs per persona + benchmark metadata), VoID, stats, LaTeX table.

CLI: .venv/bin/python -m experiments.eswc.release <CID> [--all] [--archive v1.0]
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import shutil
import tarfile
from pathlib import Path

from rdflib import Dataset

from experiments.eswc.describe import (archive_name, collection_stats, collections_tex,
                                       _scan_cached, manifest, merge_stats, persona_dirs,
                                       void_dcat)
from experiments.eswc.lib.layout import load_persona_dataset
from privpkg.namespaces import NAMED_GRAPHS
from privpkg.turtle import serialize_turtle

REPO = Path(__file__).resolve().parents[2]
COLLECTIONS = REPO / "collections"
RELEASE = REPO / "release"
PAPER = (REPO.parent / "paper" / "eswc-resource-paper" / "_ESWC__PKG_semantic_resource")  # default --out of the paper-table evaluators; release does not write it
LICENSE = "https://creativecommons.org/licenses/by/4.0/"

README = """# SynthPKG-60 {version}

60 synthetic personas (12 archetypes x 5 locales, one year each), all graphs per persona, and the benchmark
metadata. Generator, ontology and dataset version: {version}. Format: Turtle, one file per graph.

    dataset/synthpkg-60/<LOC>_<archetype>/persona_001/   observed_pkg.ttl, private_truth.ttl, benchmark_annotations.ttl,
                                                 persona_card.ttl, source_projection.ttl
    dataset/synthpkg-60/<LOC>_<archetype>/background_kg.ttl   background graph of the group
    benchmark/qa/<group>/persona_001/  qa_questions.json: verified questions (nl, gold_query, alt_query,
                                   gold_answer = the gold query's result on the persona's full dataset with the
                                   background graph); evidence.json: record IRIs an answer depends on (used to
                                   mark questions affected by removed records)
    benchmark/qa_gate_report.json  per persona: questions asked, kept, and the dropped ones with the reason
    benchmark/er_gold/             ER reference identities (gold.json) and the per-domain-alias view of
                                   observed_pkg (observed_pkg.r000/r025/r050.ttl); the hard-case view with name
                                   variants and homonyms (observed_pkg.hard.rNNN.ttl, listed in hard_cases.json)
    benchmark/splits.json          persona splits 60/20/20 (seed 2026)
    benchmark/incomplete/{{0,25,50}}/  observed_pkg with that share of records removed
    benchmark/domains/             domain subsets of observed_pkg
    benchmark/stats.json
    narrative_cache/               LLM story replay cache (offline regeneration with --cache-from)
    void.ttl, manifest.json        VoID/DCAT description, build parameters
    LICENSE, LICENSE-DATA, NOTICE, CITATION.cff

IRIs. Every persona has its own namespace, https://w3id.org/synthpkg/data/<LOC>_<archetype>/ (the persona is
<...>/persona_001, its records <...>/persona_001_<kind>_<n>), so the graphs of several personas can be loaded
into one store without merging resources. The background graph uses https://w3id.org/synthpkg/data/background/.
Vocabulary: https://w3id.org/synthpkg/ (synthpkg:).

Named graphs. Each file holds one graph; a loader gives it the graph IRI
https://w3id.org/synthpkg/graph/<file stem>: observed_pkg, private_truth, benchmark_annotations and
background_kg (as in void.ttl). persona_card.ttl and source_projection.ttl are files, not named graphs.

Access boundary. A system under test receives only observed_pkg.ttl (or the incomplete, domain or alias-view
variants derived from it) and background_kg.ttl. Everything else is the answer key: private_truth.ttl,
benchmark_annotations.ttl, persona_card.ttl, source_projection.ttl (it names private-only entities), the QA gold
queries, answers and evidence, and the narrative cache (the LLM stories name private facts). The evaluators
give the QA answerer and the ER resolvers observed-only exports.

Licence. CC BY 4.0, except place names, addresses, coordinates and routes derived from OpenStreetMap
((c) OpenStreetMap contributors, ODbL 1.0) and six SNOMED CT code-term pairs (SNOMED International's terms);
see LICENSE-DATA. Cite as in CITATION.cff.
"""

# Only these files are ever exported: group-level builder output (dataset.nq, group observed_pkg /
# private_truth / source_projection, policy_report.json, llm_trace/) is never copied.
PORTRAIT_FILES = ("persona_portrait.png", "persona_portrait.json")
CACHE = ".narrative_cache"


# Build fields that do not travel with an archive: local paths and git commits of the build checkout.
_LOCAL_FIELDS = ("usage_log", "cache_from", "git_commit", "group_commits", "manifest_written_at_commit")


def release_manifest(m: dict) -> dict:
    """The build manifest as shipped: without local paths and commit hashes (the release is identified by
    its version and archive digest), and without per-group commit/time stamps."""
    out = {k: v for k, v in m.items() if k not in _LOCAL_FIELDS}
    out["groups"] = {g: {k: v for k, v in e.items() if k not in ("git_commit", "built_at")}
                     for g, e in m.get("groups", {}).items()}
    return out


def _copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)


def _export(collection_dir: Path, out_dir: Path, per_persona: tuple[str, ...],
            optional: tuple[str, ...] = (), clear: bool = True) -> Path:
    collection_dir, out_dir = Path(collection_dir), Path(out_dir)
    if clear and out_dir.exists():
        shutil.rmtree(out_dir)
    groups = set()
    for variant, group, p in persona_dirs(collection_dir):
        for name in per_persona:
            _copy(p / name, out_dir / variant / group / p.name / name)
        for name in optional:
            if (p / name).is_file():
                _copy(p / name, out_dir / variant / group / p.name / name)
        groups.add((variant, group))
    for variant, group in sorted(groups):
        _copy(next(g for g in (collection_dir / group, collection_dir / variant / group)
                   if (g / "background_kg.ttl").is_file()) / "background_kg.ttl",
              out_dir / variant / group / "background_kg.ttl")
    return out_dir


def export_observed(collection_dir: Path, out_dir: Path) -> Path:
    """Observed-only export (observed graph + shared background): exactly what a system under test
    (the QA answerer) may see. Used by the evaluators and the leakage tests; NOT shipped as a package."""
    return _export(collection_dir, out_dir, ("observed_pkg.ttl",))


def _write_annotations(job: tuple) -> tuple[str, dict | None]:
    """Write one persona's benchmark_annotations.ttl; returns (key, gate summary). The builder already applied
    the QA gate (``qa_gold_check.gate_group``): the annotation graph holds only verified questions, and the
    gate summary is the persona's ``qa_gate.json`` (required with ``verify``)."""
    collection_dir, variant, group, p, target, verify = job
    key = f"{variant}/{group}/{p.name}"
    summary = None
    if verify:
        from experiments.eswc.qa_gold_check import GATE_REPORT
        if not (p / GATE_REPORT).is_file():
            raise SystemExit(f"{p}: no {GATE_REPORT}; the collection was built without the QA gate")
        summary = json.loads((p / GATE_REPORT).read_text())
    # Parse only the annotation quads, not the whole persona file again.
    suffix = f"<{NAMED_GRAPHS['benchmark_annotations']}> ."
    lines = [ln for ln in (p / "persona.nq").read_text().splitlines() if ln.endswith(suffix)]
    ds = Dataset()
    ds.parse(data="\n".join(lines), format="nquads")
    serialize_turtle(ds.graph(NAMED_GRAPHS["benchmark_annotations"]), target / "benchmark_annotations.ttl")
    return key, summary


def export_dataset(collection_dir: Path, out_dir: Path, verify: bool = True, workers: int = 1) -> tuple[Path, dict]:
    """The full dataset: every graph per persona (observed_pkg, private_truth, benchmark_annotations,
    persona_card, source_projection, + portrait when present) and the shared background_kg per group.
    Builder duplicates are not copied (group-level observed_pkg/private_truth/source_projection are the
    persona's graphs re-serialised, isomorphic; dataset.nq/persona.nq are the same graphs as one N-Quads file).

    The annotations are the builder's, already gated (only questions whose gold query is confirmed by an
    independent alt query). With ``verify`` (the release setting) the per-persona gate summaries are
    returned as ``(out_dir, gate)``; the caller writes them to benchmark/qa_gate_report.json."""
    out = _export(collection_dir, out_dir,
                  ("observed_pkg.ttl", "persona_card.ttl", "private_truth.ttl", "source_projection.ttl"),
                  optional=PORTRAIT_FILES)
    jobs = [(Path(collection_dir), v, g, p, out / v / g / p.name, verify)
            for v, g, p in persona_dirs(collection_dir)]
    if workers > 1:
        from concurrent.futures import ProcessPoolExecutor
        with ProcessPoolExecutor(workers) as ex:
            results = list(ex.map(_write_annotations, jobs))
    else:
        results = [_write_annotations(j) for j in jobs]
    return out, {k: v for k, v in results if v is not None}


def export_narrative_cache(collection_dir: Path, out_dir: Path) -> int:
    """Copy each group's `.narrative_cache/*.json` to `out_dir/<group>/.narrative_cache/` so the
    tree can be passed as `--cache-from` and offline regeneration needs no API key. The stories
    hold private-only facts: they ship in the Core tarball next to, not inside, dataset/.
    Only the entries the build replayed are copied (a cache entry whose content is a persona's story
    response in its ``llm_trace``); stories of earlier builds stay behind. A traced story without its
    cache entry fails: the shipped cache would not replay the data."""
    collection_dir, out_dir = Path(collection_dir), Path(out_dir)
    n = 0
    for group_dir in sorted(p for p in collection_dir.glob("*/*") if (p / CACHE).is_dir()
                            ) + sorted(p for p in collection_dir.glob("*") if (p / CACHE).is_dir()):
        traces = [json.loads(f.read_text()) for f in sorted(group_dir.glob("persona_*/llm_trace/*.json"))]
        stories = {t["response"] for t in traces if t.get("role") == "story" and t.get("response")}
        used = [f for f in sorted((group_dir / CACHE).glob("*.json"))
                if json.loads(f.read_text()).get("content") in stories]
        if len({json.loads(f.read_text())["content"] for f in used}) < len(stories):
            raise ValueError(f"{group_dir.name}: a traced story has no entry in {CACHE}")
        for f in used:
            _copy(f, out_dir / group_dir.name / CACHE / f.name)
            n += 1
    return n


LEGAL = ("LICENSE", "LICENSE-DATA", "NOTICE", "CITATION.cff")  # copied from the repository root into the archive
INCLUDE = ("dataset", "benchmark", "narrative_cache", "README.md", "void.ttl", "manifest.json") + LEGAL  # top-level entries of release/<cid>/ in the tarball


ARCHIVE_MTIME = 1767225600  # 2026-01-01T00:00:00Z: fixed member time, so the same tree always packs to the same bytes


def _anonymous(info: tarfile.TarInfo) -> tarfile.TarInfo:
    """Normalised member: owned by root (0/0, no names), fixed mtime, mode 0644 (0755 for directories)."""
    info.uid = info.gid = 0
    info.uname = info.gname = ""
    info.mtime = ARCHIVE_MTIME
    info.mode = 0o755 if info.isdir() else 0o644
    return info


def make_archive(src_dir: Path, tar_path: Path, include: tuple[str, ...] | None = None) -> str:
    """Byte-deterministic sorted-order .tar.gz of src_dir (top-level folder = tar stem), limited to the top-level
    entries in ``include``: members are normalised (``_anonymous``) and the gzip header carries mtime 0 and no file
    name. Returns the sha256 and writes `<tar>.sha256` in `sha256sum` format."""
    src_dir, tar_path = Path(src_dir), Path(tar_path)
    top = tar_path.name.removesuffix(".tar.gz")
    roots = [src_dir / n for n in include] if include is not None else [src_dir]
    files = sorted(f for r in roots for f in ([r] if r.is_file() else r.rglob("*")))
    with open(tar_path, "wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as gz, \
            tarfile.open(fileobj=gz, mode="w") as tf:
        for f in files:
            tf.add(f, arcname=f"{top}/{f.relative_to(src_dir).as_posix()}", recursive=False, filter=_anonymous)
    digest = hashlib.sha256(tar_path.read_bytes()).hexdigest()
    Path(str(tar_path) + ".sha256").write_text(f"{digest}  {tar_path.name}\n")
    return digest


VARIANT_PARTS = ("splits.json", "stats.json", "incomplete", "domains", "qa", "er_gold")


def check_benchmark_complete(rdir: Path, cid: str) -> None:
    """Core's benchmark/ metadata must carry the variants (splits, incomplete, domains, QA, ER gold); the
    export step clears benchmark/, so they must be built after it. Fail rather than ship half a benchmark."""
    if cid != "synthpkg-60":
        return
    missing = [n for n in VARIANT_PARTS if not (Path(rdir) / "benchmark" / n).exists()]
    if missing:
        raise SystemExit(f"{cid}: benchmark/ lacks {missing}: refusing to archive an incomplete benchmark. "
                         f"Run `python -m experiments.eswc.release {cid} --archive VERSION` (builds the variants "
                         f"after the export), or variants.build_benchmark after the export.")


def make_package(cid: str, version: str, release_root: Path = RELEASE) -> str:
    """Pack release/<cid>/ into the single tarball synthpkg-<cid>-<version>.tar.gz (+ .sha256); returns the sha256."""
    rdir = Path(release_root) / cid
    check_benchmark_complete(rdir, cid)
    return make_archive(rdir, Path(release_root) / archive_name(cid, version), INCLUDE)


def release(cid: str, collections: Path = COLLECTIONS, release_root: Path = RELEASE,
            paper: Path | None = None, archive_version: str = "v1.0", variants: bool = False,
            workers: int = 1) -> dict:
    """Export collection ``cid`` to <release_root>/<cid> (dataset/, narrative_cache/, void.ttl, manifest.json). ``variants``
    adds the benchmark metadata (splits, incomplete and domain variants, QA and ER gold; only Core has them) in benchmark/.
    ``paper`` (a paper source dir) additionally gets the collection stats merged and collections.tex written."""
    _scan_cached.cache_clear()
    cdir = Path(collections) / cid
    rdir = Path(release_root) / cid
    _, gate = export_dataset(cdir, rdir / "dataset", workers=workers)
    if gate:
        (rdir / "benchmark").mkdir(parents=True, exist_ok=True)
        (rdir / "benchmark" / "qa_gate_report.json").write_text(json.dumps(gate, indent=1, sort_keys=True))
    export_narrative_cache(cdir, rdir / "narrative_cache")
    # build manifest (seed, version, commit, writer model, config hash; no private facts)
    (rdir / "manifest.json").write_text(json.dumps(release_manifest(manifest(cdir)), indent=2))
    version = manifest(cdir).get("version", "unknown")
    void_dcat(cdir, version, LICENSE, archive_version).serialize(rdir / "void.ttl", format="turtle")
    (rdir / "README.md").write_text(README.format(version=archive_version))
    for name in LEGAL:
        _copy(REPO / name, rdir / name)
    if variants:
        from experiments.eswc.variants import build_benchmark
        build_benchmark(Path(collections), Path(release_root), core=cid, workers=workers)
    stats = collection_stats(cdir)
    if paper is not None:
        all_stats = merge_stats(Path(paper) / "data" / "collections" / "stats.json", cid, stats)
        tex = Path(paper) / "tables" / "collections.tex"
        tex.parent.mkdir(parents=True, exist_ok=True)
        tex.write_text(collections_tex(all_stats))
    return stats


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("cid", nargs="?", help="collection id, e.g. core, synthpkg-60-alias or mini")
    ap.add_argument("--all", action="store_true", help="every collection directory present")
    ap.add_argument("--archive", metavar="VERSION",
                    help="also write <out>/synthpkg-<cid>-VERSION.tar.gz (+ .sha256): dataset/, benchmark/, "
                         "narrative_cache/, README.md, void.ttl, manifest.json")
    ap.add_argument("--out", type=Path, default=RELEASE, help="release root (default: <repo>/release)")
    ap.add_argument("--workers", type=int, default=1, help="personas processed in parallel (QA verification, variants)")
    ap.add_argument("--no-variants", action="store_true",
                    help="skip building the benchmark variants (Core only; --archive then refuses to pack)")
    ap.add_argument("--paper", type=Path, default=None,
                    help="paper source dir: merge the collection stats into <dir>/data/collections/stats.json and "
                         "write <dir>/tables/collections.tex (not written by default)")
    a = ap.parse_args(argv)
    if a.archive and a.all:
        ap.error("--archive writes named tarballs; give a single collection id")
    if a.all:
        cids = sorted(d.name for d in COLLECTIONS.iterdir() if (d / "manifest.json").is_file())
    elif a.cid:
        cids = [a.cid]
    else:
        ap.error("give a collection id or --all")
    for cid in cids:
        s = release(cid, release_root=a.out, archive_version=a.archive or "v1.0", paper=a.paper, workers=a.workers,
                    variants=cid == "synthpkg-60" and not a.no_variants)
        print(f"{cid}: {s['personas']} personas, {s['observed_triples_total']} observed triples, "
              f"llm_fallback={s['llm_fallback']}")
        if a.archive:
            print(f"{archive_name(cid, a.archive)}: sha256 {make_package(cid, a.archive, a.out)}")


if __name__ == "__main__":
    main()
