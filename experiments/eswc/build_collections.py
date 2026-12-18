"""Plan and build the ESWC release collections (core, synthpkg-60-alias, mini) from collections.yaml."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import yaml

import privpkg

SPEC_PATH = Path(__file__).with_name("collections.yaml")
GENERATION_YAML = Path(privpkg.__file__).parent / "config" / "generation.yaml"
REPO = Path(__file__).resolve().parents[2]


def _spec() -> dict:
    return yaml.safe_load(SPEC_PATH.read_text())


def _archetypes() -> list[str]:
    return list(yaml.safe_load(GENERATION_YAML.read_text())["archetypes"])


def _executable() -> list[str]:
    """Generator command prefix. NOT the ``synthpkg`` console script: it imports whichever privpkg is installed
    in the venv (possibly another checkout). ``-m`` plus ``_subprocess_env`` pins it to this repository."""
    return [sys.executable, "-m", "privpkg.cli"]


def _subprocess_env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(REPO)] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
    return env


def _groups(variant: dict, spec: dict) -> list[tuple[str, str, int]]:
    """(locale, archetype, persona count) per generator invocation."""
    archetypes = _archetypes()
    if "groups" in variant:
        return [tuple(g) for g in variant["groups"]]
    if "grid" in variant:
        return [(loc, arch, 1) for arch in archetypes for loc in spec["locales"]]
    rr = variant["round_robin"]
    locs, n = rr["locales"], rr["n"]
    counts: dict[tuple[str, str], int] = {}
    for i in range(n):
        key = (locs[i % len(locs)], archetypes[(i // len(locs)) % len(archetypes)])
        counts[key] = counts.get(key, 0) + 1
    return [(loc, arch, c) for (loc, arch), c in counts.items()]


def _collection(spec: dict, collection_id: str) -> dict:
    if collection_id not in spec["collections"]:
        raise KeyError(f"unknown collection {collection_id!r}; known: {sorted(spec['collections'])}")
    return spec["collections"][collection_id]


def _items(collection_id: str, out_root: Path, *, strict_offline: bool = False,
           portrait: str | None = None, no_identity: bool | None = None):
    """(command, group dir, persona count) per generator invocation: DIR/<collection>/<LOCALE>_<archetype>."""
    spec = _spec()
    variant = _collection(spec, collection_id)
    llm = spec["llm"]
    root = Path(out_root) / collection_id
    cfg_path = root / "llm-config.json"
    years = variant["years"]
    for loc, arch, count in _groups(variant, spec):
        out = root / f"{loc}_{arch}"
        cmd = [*_executable(), "generate", "-a", arch, "-n", str(count), "-l", loc,
               "-s", str(spec["seed"]), "--years", str(years),
               "--sensor-days", str(int(365 * years)), "--per-persona-dirs", "-w", "1",
               "-o", str(out), "--llm-realism", "--refine-iters", "0",
               "--llm-provider", llm["provider"], "--llm-model", llm["model"],
               "--portrait", portrait or variant.get("portrait", "none"), "--llm-config", str(cfg_path)]
        if variant.get("no_identity") if no_identity is None else no_identity:
            cmd.append("--no-identity")
        if strict_offline or variant.get("strict_offline"):
            cmd.append("--strict-offline")
        yield cmd, out, count


def plan_commands(collection_id: str, out_root: Path, *, strict_offline: bool = False,
                  portrait: str | None = None) -> list[list[str]]:
    return [c for c, _, _ in _items(collection_id, out_root, strict_offline=strict_offline, portrait=portrait)]


def _git_commit() -> str:
    try:
        return subprocess.check_output(["git", "-C", str(REPO), "rev-parse", "HEAD"], text=True).strip()
    except Exception:
        return "unknown"


def _config_hash() -> str:
    from privpkg.projections.state import config_hash
    return config_hash(yaml.safe_load(GENERATION_YAML.read_text()))


def _built(out: Path) -> int:
    return sum(1 for _ in out.glob("persona_*/persona.nq"))


def persona_llm_status(group_dir: Path) -> dict[str, dict]:
    """Per built persona: did the LLM story step succeed? The generator falls back to rules
    silently (exit 0), so the only marker is the story row of llm_trace/index.jsonl."""
    result = {}
    for nq in sorted(Path(group_dir).glob("persona_*/persona.nq")):
        index = nq.parent / "llm_trace" / "index.jsonl"
        rows = [json.loads(x) for x in index.read_text().splitlines() if x.strip()] if index.exists() else []
        story = next((r for r in rows if r.get("role") == "story"), None)
        if story is None:
            result[nq.parent.name] = {"llm_story": False, "reason": "no story trace (rule-based fallback)"}
        elif story.get("error"):
            result[nq.parent.name] = {"llm_story": False, "reason": str(story["error"])[:300]}
        else:
            result[nq.parent.name] = {"llm_story": True}
    return result


CACHE = ".narrative_cache"
PORTRAIT_CACHE = ".portrait_cache"


def _clear_group(out: Path) -> None:
    """The generator cannot continue a group, so drop its partial output but keep the dot-directories
    (.narrative_cache, portrait cache): they are the paid-for LLM results."""
    for child in out.iterdir():
        if child.name.startswith("."):
            continue
        shutil.rmtree(child) if child.is_dir() else child.unlink()


def _copy_cache(src_group: Path, out: Path) -> None:
    """Copy the replay caches (narrative, portrait) of a built group into `out`; existing files win."""
    for name in (CACHE, PORTRAIT_CACHE):
        src = src_group / name
        if not src.is_dir():
            continue
        dst = out / name
        dst.mkdir(parents=True, exist_ok=True)
        for f in src.iterdir():
            if f.is_file() and not (dst / f.name).exists():
                shutil.copy2(f, dst / f.name)


BUILD_INFO = "build_info.json"


def _read_build_info(out: Path) -> dict:
    """Provenance of the run that generated this group's data; legacy groups have none."""
    try:
        return json.loads((out / BUILD_INFO).read_text())
    except (OSError, ValueError):
        return {"git_commit": "unknown", "built_at": None}


def qa_gate(group_dir: Path) -> subprocess.CompletedProcess:
    """QA gate on a freshly built group (own process: SIGALRM query timeouts need a main thread): only
    questions whose gold query an independent alt query confirms stay in the data."""
    return subprocess.run([sys.executable, "-m", "experiments.eswc.qa_gold_check", "--gate-group", str(group_dir)],
                          capture_output=True, text=True, cwd=str(REPO))


def _build_group(cmd: list[str], out: Path, count: int, cache_from: Path | None,
                 rebuild: bool = False) -> dict:
    entry = {"planned": count, "built": _built(out), "status": "pending"}
    if rebuild or entry["built"] < count:  # resume skips a group only when fully built
        if out.exists():
            _clear_group(out)
        if cache_from is not None:
            _copy_cache(cache_from / out.name, out)
        res = subprocess.run(cmd, capture_output=True, text=True, env=_subprocess_env())
        entry["built"] = _built(out)
        if res.returncode == 0 and entry["built"] == count:
            res = qa_gate(out)
        if res.returncode != 0:
            entry["stderr_tail"] = "\n".join((res.stderr or "").strip().splitlines()[-5:])
        info = {"git_commit": _git_commit(), "built_at": datetime.now(timezone.utc).isoformat()}
        out.mkdir(parents=True, exist_ok=True)
        (out / BUILD_INFO).write_text(json.dumps(info, indent=2))
        entry["action"] = "built"
    else:
        info = _read_build_info(out)
        entry["action"] = "skipped"
    entry["git_commit"], entry["built_at"] = info["git_commit"], info["built_at"]
    entry["personas"] = persona_llm_status(out)
    entry["llm_fallback"] = sum(1 for p in entry["personas"].values() if not p["llm_story"])
    entry["status"] = ("ok" if entry["built"] == count and "stderr_tail" not in entry
                       else "partial" if entry["built"] else "failed")
    return entry


def build(collection_id: str, out_root: Path, *, dry_run: bool = False, jobs: int = 1,
          strict_offline: bool = False, cache_from: Path | None = None,
          portrait: str | None = None, no_identity: bool | None = None, rebuild: bool = False) -> Path:
    """Build DIR/<collection>/ ; groups run in parallel (`jobs` generator subprocesses).
    `rebuild` regenerates every group (keeping dot-dir caches) instead of resuming.
    `portrait` / `no_identity` override the collection's setting (e.g. an alias view of mini)."""
    spec = _spec()
    variant = _collection(spec, collection_id)
    out_root = Path(out_root)
    root = out_root / collection_id
    root.mkdir(parents=True, exist_ok=True)
    if cache_from is None and variant.get("cache_from") and (out_root / variant["cache_from"]).is_dir():
        cache_from = out_root / variant["cache_from"]
    (root / "llm-config.json").write_text(json.dumps(spec["llm"]["config"], sort_keys=True))
    usage_log = root / "usage.jsonl"
    items = list(_items(collection_id, out_root, strict_offline=strict_offline, portrait=portrait,
                        no_identity=no_identity))
    manifest = {
        "collection": collection_id,
        "no_identity": bool(variant.get("no_identity") if no_identity is None else no_identity),
        "strict_offline": bool(strict_offline or variant.get("strict_offline")),
        "cache_from": str(cache_from) if cache_from else None,
        "version": privpkg.__version__, "seed": spec["seed"],
        "model_id": spec["llm"]["model"], "config_hash": _config_hash(),
        "started": datetime.now(timezone.utc).isoformat(),
        "usage_log": str(usage_log), "groups": {},
    }
    prev = os.environ.get("SYNTHPKG_USAGE_LOG")
    os.environ["SYNTHPKG_USAGE_LOG"] = str(usage_log)
    try:
        if dry_run:
            entries = [{"planned": c, "built": _built(o), "status": "pending", "action": "skipped",
                        **{k: _read_build_info(o)[k] for k in ("git_commit", "built_at")}}
                       for _, o, c in items]
        else:
            with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:  # threads only wait on subprocesses
                entries = list(pool.map(lambda it: _build_group(it[0], it[1], it[2], cache_from, rebuild), items))
        for (_, out, _), entry in zip(items, entries):
            manifest["groups"][out.name] = entry
    finally:
        if prev is None:
            os.environ.pop("SYNTHPKG_USAGE_LOG", None)
        else:
            os.environ["SYNTHPKG_USAGE_LOG"] = prev
    g = manifest["groups"].values()
    # git_commit = the commit(s) that built the data, never the current HEAD of a run that skipped groups
    commits = sorted({e["git_commit"] for e in g})
    manifest["git_commit"] = commits[0] if len(commits) == 1 else "mixed"
    manifest["group_commits"] = {k: e["git_commit"] for k, e in manifest["groups"].items()}
    manifest["manifest_written_at_commit"] = _git_commit()
    manifest["planned"] = sum(e["planned"] for e in g)
    # only a fully built, error-free group counts: a crash after persona.nq exists is still a failure
    manifest["succeeded"] = sum(e["built"] for e in g if e["status"] == "ok")
    manifest["llm_fallback"] = sum(e.get("llm_fallback", 0) for e in g)
    manifest["failed"] = manifest["planned"] - manifest["succeeded"] if not dry_run else 0
    if not dry_run and manifest["succeeded"]:
        manifest["coherence_violations"] = coherence_gate(root)
    path = root / "manifest.json"
    path.write_text(json.dumps(manifest, indent=2))
    if not dry_run:
        from experiments.eswc.describe import _scan_cached, void_dcat
        from experiments.eswc.release import LICENSE
        _scan_cached.cache_clear()
        void_dcat(root, manifest["version"], LICENSE).serialize(root / "void.ttl", format="turtle")
    return path


def coherence_gate(root: Path) -> int:
    """Narrative/structured coherence and diversity audit of the built collection; writes
    <root>/coherence_audit.{json,txt} and returns the number of violations (the CLI fails on any)."""
    from experiments.eswc.coherence_audit import audit, write
    report = audit(root)
    write(report, root)
    return len(report["violations"])


def make_parser():
    import argparse
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--collection", required=True, choices=sorted(_spec()["collections"]))
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--jobs", type=int, default=1, help="groups generated in parallel")
    ap.add_argument("--strict-offline", action="store_true",
                    help="replay narratives from cache only (forced for synthpkg-60-alias and mini)")
    ap.add_argument("--cache-from", type=Path, default=None,
                    help="built collection dir whose <group>/.narrative_cache is copied in "
                         "(default: <out>/<cache_from of the collection in collections.yaml>)")
    ap.add_argument("--portrait", choices=["none", "illustrated", "photo"], default=None,
                    help="override the collection's portrait mode")
    ap.add_argument("--rebuild", action="store_true",
                    help="regenerate every group even if fully built (clears generated outputs, keeps "
                         ".narrative_cache/.portrait_cache); with --strict-offline replays the cache, 0 LLM calls")
    ap.add_argument("--dry-run", action="store_true")
    return ap


if __name__ == "__main__":
    a = make_parser().parse_args()
    path = build(a.collection, a.out, dry_run=a.dry_run, jobs=a.jobs, strict_offline=a.strict_offline,
                 cache_from=a.cache_from, portrait=a.portrait, rebuild=a.rebuild)
    m = json.loads(path.read_text())
    print(f"{m['collection']}: planned={m['planned']} "
          f"succeeded={m['succeeded']} failed={m['failed']} llm_fallback={m['llm_fallback']} "
          f"coherence_violations={m.get('coherence_violations', 'n/a')} -> {path}")
    sys.exit(1 if m["failed"] or m.get("coherence_violations") else 0)
