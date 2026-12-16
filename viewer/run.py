"""Run-folder discovery: ``<run>/llm-config.json`` plus ``<run>/out/persona_NNN/`` graphs."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from rdflib import Graph

from privpkg.card import CARD_NAME
from privpkg.provenance import SIDECAR_NAME
from viewer.card import card_full_name
from viewer.graph import FILES, GraphStore, group_facts, StorePaths, UnknownPersona

CONFIG_NAME = "llm-config.json"
PERSONA_RE = re.compile(r"^persona_\d+$")
ANNOTATIONS_NAME = "persona.nq"
GROUP_RE = re.compile(r"^([A-Z]{2})_(.+?)(?:_persona_\d+)?$")


class NotARun(ValueError):
    """The folder has no ``out/persona_*`` directories."""


@dataclass(frozen=True)
class RunInfo:
    path: Path
    out_dir: Path
    config: dict | None
    background: Path | None
    personas: tuple[str, ...]
    layout: str = "run"                                    # "run": out/persona_NNN; "collection": <group>/persona_NNN
    dirs: tuple[tuple[str, Path], ...] = ()                # collection layout: (id, persona folder), found without parsing any graph


def _persona_folders(out_dir: Path) -> tuple[str, ...]:
    return tuple(sorted(
        d.name for d in out_dir.iterdir()
        if d.is_dir() and PERSONA_RE.match(d.name)
        and ((d / FILES["observed"]).is_file() or (d / CARD_NAME).is_file())))


def is_flat_folder(path: Path | str | None) -> bool:
    """A single generated persona folder (``synthpkg generate -o out/demo``): it holds observed_pkg.ttl itself."""
    return bool(path) and (Path(path) / FILES["observed"]).is_file()


def is_run_folder(path: Path) -> bool:
    out = Path(path) / "out"
    return out.is_dir() and bool(_persona_folders(out))


def _read_config(config_path: Path) -> dict | None:
    if not config_path.is_file():
        return None
    try:
        return json.loads(config_path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise ValueError(f"viewer: cannot parse {CONFIG_NAME}") from exc


def _collection_dirs(root: Path) -> tuple[tuple[str, Path], ...]:
    """``<root>/<group>/persona_NNN`` folders (builder layout and exported releases): a directory listing only.
    A group with one persona is named by the group; with several, ``<group>_<persona_NNN>``."""
    found = []
    for group in sorted(d for d in root.iterdir() if d.is_dir() and not d.name.startswith(".")):
        personas = _persona_folders(group)
        for name in personas:
            found.append((group.name if len(personas) == 1 else f"{group.name}_{name}", group / name))
    return tuple(found)


def open_run(path: Path) -> RunInfo:
    root = Path(path).resolve()
    if not root.exists():
        raise FileNotFoundError(f"viewer: no such folder {root}")
    out = root / "out"
    personas = _persona_folders(out) if out.is_dir() else ()
    if not personas:
        dirs = _collection_dirs(root) if root.is_dir() else ()
        if not dirs:
            raise NotARun("no out/persona_* found here")
        config_path = root / CONFIG_NAME
        config = _read_config(config_path)
        return RunInfo(root, root, config, None, tuple(pid for pid, _ in dirs), "collection", dirs)
    config = _read_config(root / CONFIG_NAME)
    background = out / FILES["background"]
    return RunInfo(root, out, config, background if background.is_file() else None, personas)


def parse_persona_id(pid: str) -> tuple[str | None, str | None]:
    """``(country, archetype)`` of a collection id such as ``AT_frequent_traveler``; ``(None, None)`` otherwise."""
    m = GROUP_RE.match(pid)
    return (m[1], m[2].replace("_", " ")) if m else (None, None)


def _parse(path: Path) -> Graph:
    g = Graph()
    try:
        g.parse(path, format="turtle")
    except Exception:   # unreadable or malformed file: no grouping facts
        pass
    return g


@lru_cache(maxsize=512)
def _group_from_files(card: Path, truth: Path, stamp: tuple) -> tuple[str | None, str | None]:
    """``(country, archetype)`` read from persona_card.ttl and private_truth.ttl; ``stamp`` keys the cache on mtimes."""
    country = archetype = None
    if card.is_file():
        country = group_facts(_parse(card))[0]
    if truth.is_file():
        archetype = group_facts(_parse(truth))[1]
    return country, archetype


def _group_of(folder: Path) -> tuple[str | None, str | None]:
    card, truth = folder / CARD_NAME, folder / FILES["private"]
    stamp = tuple(p.stat().st_mtime_ns if p.is_file() else 0 for p in (card, truth))
    return _group_from_files(card, truth, stamp)


def persona_info(run: RunInfo) -> list[dict]:
    rows = []
    for pid in run.personas:
        country, archetype = parse_persona_id(pid)
        if country is None:
            country, archetype = _group_of(persona_dir(run, pid))
        name = card_full_name(persona_dir(run, pid) / CARD_NAME)
        rows.append({"id": pid, "country": country, "archetype": archetype, "name": name or pid})
    return rows


def run_summary(run: RunInfo) -> dict:
    warnings = []
    if run.config is None:
        warnings.append("no llm-config.json")
    if run.background is None and run.layout == "run":
        warnings.append("no background graph")
    return {"path": str(run.path), "config": run.config, "background": run.background is not None,
            "layout": run.layout,
            "personas": list(run.personas), "persona_info": persona_info(run), "warnings": warnings}


def persona_dir(run: RunInfo, pid: str) -> Path:
    if pid not in run.personas:
        raise KeyError(pid)
    return dict(run.dirs)[pid] if run.layout == "collection" else run.out_dir / pid


def _collection_paths(d: Path, pid: str) -> StorePaths:
    """Persona folder of a collection: shared background sits in the group folder; an observed-only export has
    no private graph, which opens as an empty one."""
    sidecar, nquads, private = d / SIDECAR_NAME, d / ANNOTATIONS_NAME, d / FILES["private"]
    background = d.parent / FILES["background"]
    return StorePaths(
        observed=d / FILES["observed"], private=private if private.is_file() else None,
        background=background if background.is_file() else None,
        sidecar=sidecar if sidecar.is_file() else None,
        annotations=nquads if nquads.is_file() else None,
        portrait_dir=d, persona_alias=(d.name, pid))


def persona_paths(run: RunInfo, pid: str) -> StorePaths:
    d = persona_dir(run, pid)
    if run.layout == "collection":
        return _collection_paths(d, pid)
    sidecar, nquads = d / SIDECAR_NAME, d / ANNOTATIONS_NAME
    return StorePaths(
        observed=d / FILES["observed"], private=d / FILES["private"],
        background=run.background,
        sidecar=sidecar if sidecar.is_file() else None,
        annotations=nquads if nquads.is_file() else None,
        portrait_root=run.out_dir)


def load_persona(run: RunInfo, pid: str) -> GraphStore:
    store = GraphStore.from_paths(persona_paths(run, pid))
    store._iri(pid)   # (collection layout: the store answers to the group id) raises UnknownPersona when the graphs hold no such persona
    return store
