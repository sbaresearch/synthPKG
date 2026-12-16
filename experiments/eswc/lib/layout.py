"""One reader for both on-disk layouts of a SynthPKG collection, so every evaluator runs on either.

builder   ``<root>/<cid>/<LOC>_<archetype>/<persona>/persona.nq`` (+ ttl exports), alias twin in ``<root>/synthpkg-60-alias``
archive   the extracted ``synthpkg-60-v*.tar.gz``: ``dataset/synthpkg-60/<group>/<persona>/{observed_pkg,private_truth,
          benchmark_annotations,...}.ttl`` + ``background_kg.ttl`` per group, and ``benchmark/`` (the alias view of the
          ER benchmark is ``benchmark/er_gold/<group>/<persona>``)

``collection_dir`` maps (root, collection id) to the directory of persona dirs, ``persona_dirs`` lists them and
``load_persona_dataset`` returns the persona's named graphs as one rdflib Dataset, whichever layout it is.
"""
from __future__ import annotations

import os
from pathlib import Path

from rdflib import Dataset, URIRef

from privpkg.namespaces import NAMED_GRAPHS

BACKGROUND_GRAPH = "https://w3id.org/synthpkg/graph/background_kg"
# per-persona graph -> file of the archive layout (the builder keeps them all in persona.nq)
GRAPH_FILES = {"observed_pkg": "observed_pkg.ttl", "private_truth": "private_truth.ttl",
               "benchmark_annotations": "benchmark_annotations.ttl"}
ARCHIVE_ALIAS_VIEW = ("benchmark", "er_gold")


def is_archive(root: Path) -> bool:
    """True for an extracted release archive (has ``dataset/`` and ``benchmark/``)."""
    return (Path(root) / "dataset").is_dir() and (Path(root) / "benchmark").is_dir()


def collection_dir(root: Path, cid: str) -> Path:
    """Directory holding the persona dirs of collection ``cid`` under ``root`` (a collections root or an
    extracted archive). In an archive ``synthpkg-60-alias`` is the ER alias view ``benchmark/er_gold``."""
    root = Path(root)
    if not is_archive(root):
        return root / cid
    if cid == "synthpkg-60-alias":
        return root.joinpath(*ARCHIVE_ALIAS_VIEW)
    d = root / "dataset" / cid
    if not d.is_dir():
        raise SystemExit(f"{root} is a release archive without collection {cid!r} (has: "
                         f"{sorted(p.name for p in (root / 'dataset').iterdir())})")
    return d


def benchmark_dir(root: Path) -> Path:
    """``benchmark/`` of an extracted archive (the builder keeps it elsewhere: pass ``--benchmark``)."""
    return Path(root) / "benchmark"


def data_root(default: Path) -> Path:
    """Where the drivers read persona data: ``$SYNTHPKG_DATA`` (builder collections root or extracted
    archive) or ``default``."""
    return Path(os.environ.get("SYNTHPKG_DATA", default))


def persona_dirs(collection: Path):
    """(variant, group, persona_dir) for every persona of a collection directory.

    Builder: ``<collection>/<LOC>_<archetype>/<persona>/persona.nq`` (variant = collection name; the legacy
    ``<collection>/<variant>/<group>/<persona>/`` layout is still read). Archive: persona dirs carry
    ``observed_pkg.ttl`` (dataset/synthpkg-60) or ``gold.json`` (benchmark/er_gold) instead."""
    collection = Path(collection)
    found = False
    for nq in sorted(collection.glob("*/*/persona.nq")):
        found = True
        yield collection.name, nq.parents[1].name, nq.parent
    for nq in sorted(collection.glob("*/*/*/persona.nq")):
        found = True
        p = nq.parent
        yield p.parents[1].name, p.parent.name, p
    if found:
        return
    marker = "gold.json" if collection.name == ARCHIVE_ALIAS_VIEW[-1] else "observed_pkg.ttl"
    for f in sorted(collection.glob(f"*/persona_*/{marker}")):
        yield collection.name, f.parents[1].name, f.parent


def load_persona_dataset(path: Path, background: bool = True) -> Dataset:
    """The persona's named graphs (observed_pkg, private_truth, benchmark_annotations) as a union Dataset, plus
    the group's full background KG in graph:background_kg (as in the released dataset.nq) when ``background``.

    ``path`` is a persona dir of either layout (persona.nq when present, else the per-graph ttl files) or a
    persona.nq / dataset.nq file; the background is ``<persona dir>/../background_kg.ttl`` when it exists."""
    path = Path(path)
    ds = Dataset(default_union=True)
    if path.is_file():
        ds.parse(str(path), format="nquads")
        pdir = path.parent
    else:
        pdir = path
        nq = pdir / "persona.nq"
        if nq.is_file():
            ds.parse(str(nq), format="nquads")
        else:
            missing = [f for f in GRAPH_FILES.values() if not (pdir / f).is_file()]
            if missing:
                raise FileNotFoundError(f"{pdir}: neither persona.nq nor {missing}")
            for name, f in GRAPH_FILES.items():
                ds.graph(NAMED_GRAPHS[name]).parse(str(pdir / f), format="turtle")
    bg = pdir.parent / "background_kg.ttl"
    if background and bg.is_file():
        ds.graph(URIRef(BACKGROUND_GRAPH)).parse(str(bg), format="turtle")
    return ds
