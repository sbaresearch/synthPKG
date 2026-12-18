"""Static Pages build of the persona viewer: ``python -m viewer.export --collection <dir> --out <dir>``.

Every response the viewer would give for a persona is drawn from the real app (in-process TestClient) and written as
JSON under ``<out>/data``; the front end (``index.html`` + ``static/``) is copied beside it. The layout is read by
``viewer/static/api.js`` in static mode: ``data/index.json``, ``data/<pid>/{card,stats,timeline,exposure,graph}.json``,
``data/<pid>/portrait.png`` and ``data/<pid>/<view>-<key>.json`` (key = ``staticKey``: SOURCES order joined with "+").
"""
from __future__ import annotations

import argparse
import itertools
import json
import shutil
from pathlib import Path

from fastapi.testclient import TestClient

from viewer.app import STATIC_DIR, create_app
from viewer.graph import SOURCES
from viewer.run import load_persona, open_run
from viewer.static_graph import export_graph

VIEWS = ("profile", "policy", "map", "sensors", "rhythm", "finance", "social")
SUBSETS = [[s for s in SOURCES if s in c] for n in range(1, len(SOURCES) + 1) for c in itertools.combinations(SOURCES, n)]


def _dump(value) -> bytes:
    return json.dumps(value, sort_keys=True, indent=None, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _get(client: TestClient, url: str):
    r = client.get(url)
    if r.status_code != 200:
        raise RuntimeError(f"GET {url} -> {r.status_code} {r.text}")
    return r


def export(collection: Path, out: Path, personas: list[str] | None = None) -> dict:
    """Write the static build of ``collection`` to ``out`` (replacing ``out`` itself, nothing around it).

    ``personas`` (optional) fixes the order the static viewer lists them in: it must name every persona of the
    collection exactly once. It is written as ``order`` in index.json; without it the viewer sorts as usual."""
    collection, out = Path(collection).resolve(), Path(out).resolve()
    if out == collection or out in collection.parents:
        raise ValueError(f"--out {out} would overwrite the collection {collection}")
    client = TestClient(create_app(None))
    r = client.post("/run", json={"path": str(collection)})
    if r.status_code != 200:
        raise RuntimeError(f"cannot open {collection}: {r.status_code} {r.text}")
    pids = r.json()["personas"]
    if personas is not None:
        unknown, missing = sorted(set(personas) - set(pids)), sorted(set(pids) - set(personas))
        if unknown or missing or len(set(personas)) != len(personas):
            raise ValueError(f"--personas must list every persona of the collection exactly once (unknown: {unknown}, omitted: {missing}, duplicates: {len(personas) != len(set(personas))})")
        pids = list(personas)
    run = open_run(collection)

    files: dict[str, bytes] = {}
    infos, warnings, statuses = [], {}, []
    for pid in pids:
        r = client.post(f"/run/persona/{pid}")
        if r.status_code != 200:
            raise RuntimeError(f"cannot load persona {pid}: {r.status_code} {r.text}")
        warnings[pid] = r.json()["warnings"]
        infos += _get(client, "/personas").json()
        statuses.append(_get(client, "/status").json())
        base = f"data/{pid}/"
        files[base + "card.json"] = _dump(_get(client, f"/persona/{pid}/card").json())
        portrait = client.get(f"/portrait/{pid}")
        if portrait.status_code == 200:
            files[base + "portrait.png"] = portrait.content
        elif portrait.status_code != 404:
            raise RuntimeError(f"GET /portrait/{pid} -> {portrait.status_code}")
        files[base + "stats.json"] = _dump(_get(client, f"/stats?personas={pid}&depth=1").json())
        files[base + "timeline.json"] = _dump(_get(client, f"/timeline?persona={pid}").json())
        files[base + "exposure.json"] = _dump(_get(client, f"/exposure?persona={pid}").json())
        for view in VIEWS:
            for subset in SUBSETS:
                url = f"/{view}?persona={pid}&sources={','.join(subset)}"
                files[f"{base}{view}-{'+'.join(subset)}.json"] = _dump(_get(client, url).json())
        files[base + "graph.json"] = _dump(export_graph(load_persona(run, pid), pid))
    if any(s != statuses[0] for s in statuses):
        raise RuntimeError("personas disagree on /status; the static build has one status")
    index = {"personas": infos, "status": statuses[0], "warnings": warnings}
    if personas is not None:
        index["order"] = pids
    files["data/index.json"] = _dump(index)

    if out.exists():
        if any(out.iterdir()) and not (out / "data/index.json").is_file():
            raise ValueError(f"--out {out} is not empty and is not a previous export (no data/index.json); refusing to delete it")
        shutil.rmtree(out)
    for rel, data in files.items():
        target = out / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    shutil.copytree(STATIC_DIR, out / "static", ignore=shutil.ignore_patterns("index.html", "__pycache__"))
    shutil.copy2(STATIC_DIR / "index.html", out / "index.html")   # its "static/..." refs resolve against out/
    written = [p for p in out.rglob("*") if p.is_file()]
    return {"personas": len(pids), "files": len(written), "bytes": sum(p.stat().st_size for p in written)}


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m viewer.export", description=__doc__.splitlines()[0])
    ap.add_argument("--collection", required=True, type=Path, help="collection or run folder, e.g. collections/synthpkg-2")
    ap.add_argument("--out", required=True, type=Path, help="folder to (re)write, e.g. docs/viewer")
    ap.add_argument("--personas", type=lambda v: [x.strip() for x in v.split(",") if x.strip()],
                    help="comma-separated persona ids: the order the static viewer lists them in (must name all of them)")
    args = ap.parse_args(argv)
    s = export(args.collection, args.out, args.personas)
    print(f"{s['personas']} personas, {s['files']} files, {s['bytes'] / 1e6:.1f} MB -> {args.out}")


if __name__ == "__main__":
    main()
