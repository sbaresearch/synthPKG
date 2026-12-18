#!/usr/bin/env python
"""One-command reproduction of SynthPKG-2 (no API key, no network).

    python scripts/reproduce.py [--out DIR] [--mini DIR]

1. Regenerates SynthPKG-2 with ``--strict-offline`` from the shipped caches and compares the SHA-256 of every
   regenerated file with ``<mini>/manifest.json["files"]``.
2. Re-runs one deterministic experiment: semantic-quality checks on the regenerated SynthPKG-2 and the
   non-LLM entity-resolution resolvers exact_label / fuzzy_label / tfidf on its no-identity
   (alias) twin, also replayed offline from SynthPKG-2 caches and compares the metrics
   with ``<mini>/expected_results.json`` (floats rounded to 6 decimals).

Exit status 0 only if every hash and every metric matches. LLM-based results are NOT part of the check.

NOT reproducible, excluded from the hash comparison: build_info.json (commit + timestamp), manifest.json, usage.jsonl,
coherence_audit.json/.txt (the audit report names the build directory) and the portrait image (``persona_portrait.png`` /
``.svg``, produced by an image API), its sidecar ``persona_portrait.json`` and ``.portrait_cache/``.
The graph triples that link the portrait ARE compared; they are replayed from the shipped portrait cache.

Needs, in a repository checkout (everything else is part of the repo):
  <mini>/manifest.json, <mini>/expected_results.json   reference hashes and metrics (default: collections/synthpkg-2)
  <mini>/<group>/.narrative_cache/                     released LLM narrative replay cache
  <mini>/<group>/.portrait_cache/                      only when the reference was built with --portrait photo
  <repo>/assets/osm_cache_mini/                        OSM geodata of SynthPKG-2's cities (shipped in git); copied
                                                       into <workdir>/.osm_cache without overwriting anything

Writing the reference (maintainers; run on an OFFLINE rebuild so cached/trace fields match):
    python scripts/reproduce.py --write-reference collections/synthpkg-2
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

COLLECTION = "synthpkg-2"
# Image-API outputs and run stamps (git commit, build time): not byte-reproducible.
EXCLUDED_NAMES = {"manifest.json", "usage.jsonl", "persona_portrait.png", "persona_portrait.svg",
                  "persona_portrait.json", "build_info.json", "README.md", "expected_results.json",
                  # the build's audit report names the output directory; its verdict is the coherence gate
                  "coherence_audit.json", "coherence_audit.txt"}
EXCLUDED_DIRS = {".portrait_cache"}
ER_RESOLVERS = ("exact_label", "fuzzy_label", "tfidf")  # non-LLM only
ROUND = 6
OSM_ASSETS = REPO / "assets" / "osm_cache_mini"


class ReproductionError(Exception):
    """Missing input or failed regeneration (a mismatch is reported, not raised)."""


def excluded_entries() -> list[str]:
    return sorted(EXCLUDED_NAMES) + sorted(d + "/" for d in EXCLUDED_DIRS)


def hash_files(root: Path, excluded: list[str] | None = None) -> dict[str, str]:
    """SHA-256 per reproducible file under `root`, keyed by POSIX relative path. `excluded` (the
    manifest's ``files_excluded``; default: this script's constants): file names, and ``dir/`` entries."""
    excluded = excluded_entries() if excluded is None else excluded
    names = {e for e in excluded if not e.endswith("/")}
    dirs = {e.rstrip("/") for e in excluded if e.endswith("/")}
    out = {}
    for p in sorted(Path(root).rglob("*")):
        rel = p.relative_to(root)
        if (not p.is_file() or p.name in names or dirs & set(rel.parts)):
            continue
        out[rel.as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def _round(x):
    if isinstance(x, float):
        return round(x, ROUND)
    if isinstance(x, dict):
        return {k: _round(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_round(v) for v in x]
    return x


def build_alias_view(mini_dir: Path, out: Path) -> Path:
    """No-identity twin of SynthPKG-2 (the entity-resolution view), replayed offline from SynthPKG-2 caches."""
    from experiments.eswc import build_collections as bc
    path = bc.build(COLLECTION, out, strict_offline=True, cache_from=mini_dir, portrait="none", no_identity=True)
    if json.loads(path.read_text())["failed"]:
        raise ReproductionError("regeneration of the SynthPKG-2 alias view failed")
    return out / COLLECTION


def run_experiment(collection_dir: Path, alias_dir: Path) -> dict:
    """Deterministic, offline metrics: semantic-quality summary of SynthPKG-2 + non-LLM ER resolvers on its alias view."""
    from experiments.eswc import er_resolvers as R
    from experiments.eswc.describe import persona_dirs
    from experiments.eswc.er_benchmark import persona_seed, run as er_run
    from experiments.eswc.semantic_quality import run as sq_run
    from experiments.eswc.variants import RATES

    sq = sq_run(Path(collection_dir), "full")
    for p in sq["personas"].values():
        p.pop("owl_rl_seconds", None)  # wall-clock
    dirs = [d for _, _, d in persona_dirs(Path(alias_dir))]
    resolvers = {k: v for k, v in R.make_resolvers().items() if k in ER_RESOLVERS}
    er = er_run(dirs, {d: persona_seed(d) for d in dirs}, resolvers, list(RATES))
    return _round({"semantic_quality": sq, "entity_resolution": er["rows"]})


def write_reference(collection_dir: Path) -> None:
    """Add per-file hashes to <dir>/manifest.json and write <dir>/expected_results.json."""
    cdir = Path(collection_dir)
    mpath = cdir / "manifest.json"
    from experiments.eswc.release import release_manifest
    import privpkg
    manifest = release_manifest(json.loads(mpath.read_text())) if mpath.is_file() else {}
    for info in sorted(cdir.glob("*/build_info.json")):  # no commit hashes of the build checkout in the repository
        info.write_text(json.dumps({"git_commit": "unknown", "built_at": None,
                                    "generator_version": privpkg.__version__}, indent=2))
    manifest["portrait_mode"] = _portrait_mode(cdir)
    manifest["files_excluded"] = excluded_entries()
    manifest["files"] = hash_files(cdir)
    mpath.write_text(json.dumps(manifest, indent=2))
    with tempfile.TemporaryDirectory(prefix="synthpkg-alias-") as tmp:
        alias = build_alias_view(cdir, Path(tmp))
        results = run_experiment(cdir, alias)
    (cdir / "expected_results.json").write_text(json.dumps(results, indent=1, sort_keys=True))


def _portrait_mode(cdir: Path) -> str:
    return next(("photo" if p.suffix == ".png" else "illustrated"
                 for p in sorted(cdir.glob("*/*/persona_portrait.*")) if p.suffix in (".png", ".svg")), "none")


def ensure_osm_cache(workdir: Path, assets: Path = OSM_ASSETS) -> int:
    """Copy the shipped OSM geodata into <workdir>/.osm_cache (the generator reads ./.osm_cache) without
    overwriting existing files; returns the number of files copied. Fails if neither source has geodata."""
    cache = Path(workdir) / ".osm_cache"
    copied = 0
    if assets.is_dir():
        for src in sorted(assets.rglob("*")):
            dst = cache / src.relative_to(assets)
            if src.is_file() and not dst.exists():
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(src.read_bytes())
                copied += 1
    if not any(cache.glob("*.pkl")):
        raise ReproductionError(f"no OSM geodata: neither {assets} nor {cache} contains <City>_<CC>.pkl files")
    return copied


def _preflight(mini: Path, manifest: dict) -> None:
    import privpkg
    if REPO.resolve() not in Path(privpkg.__file__).resolve().parents:
        raise ReproductionError(f"the importable privpkg is {privpkg.__file__}, not this checkout ({REPO}); "
                                f"run `pip install -e .` here or set PYTHONPATH={REPO}")
    from experiments.eswc import build_collections as bc
    for name in ("manifest.json", "expected_results.json"):
        if not (mini / name).is_file():
            raise ReproductionError(f"missing reference file {mini / name}")
    if "files" not in manifest:
        raise ReproductionError(f"{mini / 'manifest.json'} has no 'files' hashes (run --write-reference)")
    for loc, arch, _ in bc._groups(bc._collection(bc._spec(), COLLECTION), bc._spec()):
        cache = mini / f"{loc}_{arch}" / bc.CACHE
        if not any(cache.glob("*.json")):
            raise ReproductionError(f"missing released narrative cache {cache}")
        if manifest.get("portrait_mode") == "photo" and not any((mini / f"{loc}_{arch}" / bc.PORTRAIT_CACHE).glob("*.png")):
            raise ReproductionError(f"missing portrait cache {mini / f'{loc}_{arch}' / bc.PORTRAIT_CACHE}")


def diff_dicts(expected, actual, path="") -> list[str]:
    if isinstance(expected, dict) and isinstance(actual, dict):
        out = []
        for k in sorted(set(expected) | set(actual)):
            if k not in expected or k not in actual:
                out.append(f"{path}/{k}: {'unexpected' if k not in expected else 'missing'}")
            else:
                out += diff_dicts(expected[k], actual[k], f"{path}/{k}")
        return out
    if isinstance(expected, list) and isinstance(actual, list) and len(expected) == len(actual):
        return [d for i, (e, a) in enumerate(zip(expected, actual)) for d in diff_dicts(e, a, f"{path}[{i}]")]
    return [] if expected == actual else [f"{path}: expected {expected!r}, got {actual!r}"]


def reproduce(mini: Path, out: Path, workdir: Path = REPO) -> int:
    from experiments.eswc import build_collections as bc
    manifest = json.loads((mini / "manifest.json").read_text()) if (mini / "manifest.json").is_file() else {}
    _preflight(mini, manifest)
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    os.chdir(workdir)  # the generator reads ./.osm_cache
    n = ensure_osm_cache(workdir)
    print(f"[0/2] OSM geodata ready in {workdir / '.osm_cache'} ({n} file(s) copied from {OSM_ASSETS.name})")
    print(f"[1/2] regenerating {COLLECTION} offline into {out} (no network, no API key) ...")
    path = bc.build(COLLECTION, out, strict_offline=True, cache_from=mini,
                    portrait=manifest.get("portrait_mode", "none"))
    built = json.loads(path.read_text())
    if built["failed"]:
        tails = {g: e.get("stderr_tail", "") for g, e in built["groups"].items() if e["status"] != "ok"}
        raise ReproductionError(f"regeneration failed for {sorted(tails)}: {json.dumps(tails)[:800]} "
                                f"(missing OSM cache or narrative/portrait cache?)")
    expected, actual = manifest["files"], hash_files(out / COLLECTION, manifest.get("files_excluded"))
    missing = sorted(set(expected) - set(actual))
    extra = sorted(set(actual) - set(expected))
    changed = sorted(f for f in set(expected) & set(actual) if expected[f] != actual[f])
    print(f"      files compared: {len(expected)}; identical: {len(expected) - len(missing) - len(changed)}; "
          f"changed: {len(changed)}; missing: {len(missing)}; unexpected: {len(extra)}")
    print(f"      (excluded, not reproducible: {', '.join(manifest.get('files_excluded') or excluded_entries())})")
    for label, names in (("CHANGED", changed), ("MISSING", missing), ("UNEXPECTED", extra)):
        for n in names[:20]:
            print(f"      {label}: {n}")
    print("[2/2] running semantic-quality checks + non-LLM ER resolvers on the regenerated SynthPKG-2 ...")
    actual_res = run_experiment(out / COLLECTION, build_alias_view(out / COLLECTION, out / "alias"))
    expected_res = json.loads((mini / "expected_results.json").read_text())
    diffs = diff_dicts(expected_res, actual_res)
    checks = actual_res["semantic_quality"]["checks"]
    print("      semantic checks passing: " + ", ".join(f"{k} {v['passing']}/{v['total']}" for k, v in checks.items()))
    best = max((r for r in actual_res["entity_resolution"] if r["rate"] == 0.0), key=lambda r: r["pw_f"], default=None)
    if best:
        print(f"      ER (rate 0): best non-LLM resolver {best['resolver']} (context {best['context']}) pairwise F1 {best['pw_f']:.3f}")
    print(f"      metric mismatches: {len(diffs)}")
    for d in diffs[:20]:
        print(f"      MISMATCH {d}")
    ok = not (missing or changed or extra or diffs)
    print("REPRODUCTION OK: all hashes and metrics match" if ok else "REPRODUCTION FAILED: see mismatches above")
    return 0 if ok else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mini", type=Path, default=REPO / "collections" / COLLECTION,
                    help="released SynthPKG-2 directory holding the reference files and replay caches")
    ap.add_argument("--out", type=Path, default=None, help="directory for the regenerated collection (default: temp dir)")
    ap.add_argument("--workdir", type=Path, default=REPO,
                    help="directory whose .osm_cache the generator reads (default: the repository)")
    ap.add_argument("--write-reference", type=Path, metavar="DIR",
                    help="maintainers: write hashes into DIR/manifest.json and DIR/expected_results.json, then exit")
    a = ap.parse_args(argv)
    try:
        if a.write_reference:
            ensure_osm_cache(a.workdir)
            os.chdir(a.workdir)
            write_reference(a.write_reference)
            print(f"reference written to {a.write_reference}")
            return 0
        out = a.out or Path(tempfile.mkdtemp(prefix="synthpkg-reproduce-"))
        return reproduce(a.mini.resolve(), out.resolve(), a.workdir.resolve())
    except ReproductionError as e:
        print(f"REPRODUCTION FAILED: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
