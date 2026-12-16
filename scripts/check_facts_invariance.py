"""Prove that ontology/generator changes leave the facts given to the story writer unchanged.

The LLM story cache is keyed on the persona facts, so identical facts and cache keys mean a regeneration
replays every cached story and writes no new text. The script dumps, per persona of a collection, the facts,
the prompt version and the story cache key at HEAD and at a reference tree (default: the data-freeze-11
worktree), then diffs the two dumps. Exit 0: identical; exit 1: the differing personas and fields are listed.

Only APIs that already exist at data-freeze-11 are used by ``dump_facts`` (``persona_facts``,
``PROMPT_VERSION``, ``NarrativeGenerator._cache_key``), so a later helper change cannot break the reference
side. The reference side runs as a subprocess of this same script (taken from HEAD) with PYTHONPATH and cwd
set to the reference tree, so its generation.yaml, privpkg and collection spec are freeze-11's own.
Nothing here calls an LLM or the network: personas are built by ``PersonaFactory`` and the writer is only
asked for its cache key.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

from privpkg.generator.narrative import PROMPT_VERSION, NarrativeGenerator
from privpkg.generator.persona_facts import persona_facts

REPO = Path(__file__).resolve().parents[1]
DEFAULT_REF = REPO.parent / "wt-data-freeze-11"
DEFAULT_OUT = REPO / "out" / "facts-invariance"


def _personas(collection: str):
    """(group, persona) for every persona the collection's builder would generate (same seeds, years, locale)."""
    from experiments.eswc.build_collections import _items
    from privpkg.cli import _gen_config_with_years
    from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
    from privpkg.config.locale_config import get_locale
    from privpkg.generator.personas import PersonaFactory
    for cmd, out, count in _items(collection, Path("unused")):
        flag = {cmd[i]: cmd[i + 1] for i in range(1, len(cmd) - 1) if cmd[i].startswith("-")}
        factory = PersonaFactory(seed=int(flag["-s"]), locale_config=get_locale(flag["-l"].upper()),
                                 generation_config=_gen_config_with_years(DEFAULT_GEN_CONFIG, float(flag["--years"])))
        with _route_misses() as misses:
            batch = factory.generate_batch(int(flag["-n"]), archetype=flag["-a"])
        if misses:
            raise SystemExit(
                f"{len(misses)} route lookup(s) found no cached OSRM route while building {out.name} "
                f"({', '.join(p.id for p in batch)}): the generator fell back to haversine, so commute facts "
                f"would depend on the network. Fill .osm_cache/routes ({misses[0]})")
        for persona in batch:
            yield out.name, persona


@contextlib.contextmanager
def _route_misses():
    """Collect every ``osm.route`` call that returned None (uncached route offline -> haversine fallback)."""
    from privpkg.geo import osm
    real, misses = osm.route, []

    def route(*args, **kwargs):
        result = real(*args, **kwargs)
        if result is None:
            misses.append(f"route{args[:2]}")
        return result
    osm.route = route
    try:
        yield misses
    finally:
        osm.route = real


def _writer():
    """The story writer exactly as the collection builder configures it (offline: no key, no client call)."""
    from experiments.eswc.build_collections import _spec
    from privpkg.llm import model_spec
    llm = _spec()["llm"]
    spec = model_spec(llm["config"]["writer_refiner"])
    return NarrativeGenerator(cache_dir=_scratch_cache(),
                              api_key="offline-replay", realism=True, provider=spec.provider, model=spec.model,
                              model_spec=spec, max_tokens=llm["config"]["max_tokens"]["story"])


def _scratch_cache() -> Path:
    import tempfile
    return Path(tempfile.mkdtemp(prefix="facts-invariance-"))


def dump_facts(collection: str, out: Path) -> None:
    from privpkg import offline
    offline.activate()  # any outbound connection raises instead of going out
    writer = _writer()
    dump = {}
    for group, persona in _personas(collection):
        facts = persona_facts(persona)
        key = writer._cache_key(
            persona.archetype, persona.employer, persona.city, persona.health_profile, persona.seed,
            realism=True, years_factor=round(max(1.0, persona.generation_config.timeline_window / 365.0), 1),
            facts=facts)
        # the cache key omits parts of the prompt (archetype guidance, facts formatting, flags): hash it whole
        system, user = writer._story_prompts(
            persona.archetype, persona.name, persona.employer, persona.city, persona.locale_config.country_code,
            persona.health_profile, persona.job_title, bool(persona.confidential_project), True,
            persona.generation_config.timeline_window / 365.0, facts=facts)
        dump[f"{group}/{persona.id}"] = {
            "facts": facts, "prompt_version": PROMPT_VERSION, "story_key": key,
            "prompt_hash": hashlib.sha256(f"{system}\n\x00\n{user}".encode()).hexdigest()}
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(dump, indent=2, sort_keys=True, ensure_ascii=False, default=str))


def _flatten(value, path=""):
    if isinstance(value, dict):
        for k, v in value.items():
            yield from _flatten(v, f"{path}.{k}" if path else str(k))
    else:
        yield path, value


def diff_dumps(head: dict, ref: dict) -> list[str]:
    """One line per differing persona or field (dotted path), empty when the dumps are identical."""
    lines = []
    for pid in sorted(set(head) | set(ref)):
        if pid not in head or pid not in ref:
            lines.append(f"{pid}: only in {'HEAD' if pid in head else 'reference'}")
            continue
        a, b = dict(_flatten(head[pid])), dict(_flatten(ref[pid]))
        for field in sorted(set(a) | set(b)):
            if a.get(field) != b.get(field):
                lines.append(f"{pid}: {field}: HEAD={a.get(field)!r} reference={b.get(field)!r}")
    return lines


def _require_geodata(root: Path, what: str) -> None:
    """Persona addresses and commutes are grounded on <root>/.osm_cache (city pkls and cached OSRM routes)."""
    cache = root / ".osm_cache"
    if not any(cache.glob("*.pkl")):
        raise SystemExit(f"{what} lacks its untracked input {cache} (<City>_<CC>.pkl files): copy it from a full checkout")
    if not any((cache / "routes").glob("*.json")):
        raise SystemExit(f"{what} lacks {cache}/routes (cached OSRM routes): without them commutes fall back to "
                         "haversine and the facts depend on the network")


def _dump_reference(collection: str, ref: Path, out: Path) -> Path:
    path = out / "ref" / "head.json"
    path.unlink(missing_ok=True)  # never compare against a previous run's dump
    cmd = [sys.executable, str(Path(__file__).resolve()), "--dump-only", "--collection", collection,
           "--out", str(path.parent)]
    res = subprocess.run(cmd, cwd=ref, env={**os.environ, "PYTHONPATH": str(ref)}, capture_output=True, text=True)
    if res.returncode != 0:
        tail = "\n".join(res.stderr.strip().splitlines()[-8:])
        raise SystemExit(f"reference dump failed in {ref} (a missing untracked input there?):\n{tail}")
    return path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--collection", required=True)
    ap.add_argument("--ref", type=Path, default=DEFAULT_REF, help="reference tree (default: ../wt-data-freeze-11)")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--dump-only", action="store_true", help="write <out>/head.json and stop")
    args = ap.parse_args(argv)
    args.out = args.out.resolve()  # the reference subprocess runs in another cwd
    head = args.out / "head.json"
    _require_geodata(Path.cwd(), "this checkout")
    if not args.dump_only:
        if not (args.ref / "privpkg").is_dir():
            raise SystemExit(f"reference tree not found: {args.ref} (need a data-freeze-11 checkout)")
        _require_geodata(args.ref, "the reference tree")
    dump_facts(args.collection, head)
    if args.dump_only:
        return 0
    ref = _dump_reference(args.collection, args.ref.resolve(), args.out)
    lines = diff_dumps(json.loads(head.read_text()), json.loads(ref.read_text()))
    if lines:
        print(f"FACTS DIFFER ({len(lines)}):", file=sys.stderr)
        print("\n".join(lines), file=sys.stderr)
        return 1
    print(f"identical: {len(json.loads(head.read_text()))} personas, facts, prompt version and story keys")
    return 0


if __name__ == "__main__":
    sys.exit(main())
