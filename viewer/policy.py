"""Preference-policy report of one persona joined to the observed actions it motivated (GET /policy)."""
from __future__ import annotations

import json
from pathlib import Path

from rdflib import RDF, URIRef
from rdflib.graph import ReadOnlyGraphAggregate

from privpkg.generator.qa_benchmark import _activity_label, _first_text, _source_label
from privpkg.namespaces import PRIVPKG
from viewer.graph import GraphStore, iso_day, _local
from viewer.timeline import RULES, _first

REPORT_NAME = "policy_report.json"


_EMPTY = {"available": False, "enabled": None, "preferences": [], "intents": [], "unmapped": [],
          "dropped": [], "questions": {}}


def read_report(path: Path, pid: str) -> dict | None:
    """The persona's report from a single-persona file or a combined file keyed by persona id."""
    if not path.is_file():
        return None
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path.name} is not valid JSON: {exc}") from exc
    if not isinstance(obj, dict):
        raise ValueError(f"{path.name} must hold a JSON object")
    if "persona" in obj:
        return obj if obj["persona"] == pid else None
    entry = obj.get(pid)
    return entry if isinstance(entry, dict) else None


def _start(graphs, s) -> str | None:
    """Start literal of the first matching timeline rule (same order as the Timeline tab)."""
    types = {t for g in graphs.values() for t in g.objects(s, RDF.type)}
    for kinds, p_start, _ in RULES:
        if types & kinds:
            begin = _first(graphs, s, p_start)
            if begin is not None:
                return begin
    return None


def _actions(store: GraphStore, union, source: str) -> list[dict]:
    out = []
    for a in store.graphs["private"].subjects(PRIVPKG.motivatedBy, URIRef(source)):
        out.append({"id": str(a), "label": _activity_label(union, a) or store._label(a) or _local(str(a)), "type": store._type_of(a, store.graphs),
                    "date": iso_day(_start(store.graphs, a))})
    out.sort(key=lambda x: (x["date"] or "", x["id"]))
    return out


def _build(store: GraphStore, pid: str) -> dict:
    report = read_report(store.paths.observed.parent / REPORT_NAME, pid)
    if report is None:
        return dict(_EMPTY)
    union = ReadOnlyGraphAggregate(list(store.graphs.values()))
    prefs = []
    for m in report.get("mapped", []):
        actions = _actions(store, union, m["source"])
        src = URIRef(m["source"])
        # facet and text come from the source node, as the behaviour questions name it (a refaceted rule
        # keeps its report facet but lives in a different constraint node)
        kind = _first_text(union, src, PRIVPKG["constraintKind"])
        prefs.append({"facet": kind or m["facet"], "source": m["source"], "text": _source_label(union, src) or m["text"], "polarity": m.get("polarity", ""),
                      "keys": list(m.get("keys", [])), "count": len(actions), "actions": actions})
    unrealised = {(u["key"], u["source"]) for u in report.get("unrealised", [])}
    intents = [{"key": i["key"], "domain": i["domain"], "source": i["source"], "realised": i["realised"],
                "unrealised": (i["key"], i["source"]) in unrealised} for i in report.get("intents", [])]
    return {
        "available": True, "enabled": report.get("enabled"), "preferences": prefs, "intents": intents,
        "unmapped": [{"facet": u["facet"], "source": u["source"], "text": u["text"]} for u in report.get("unmapped", [])],
        "dropped": [{"facet": d["facet"], "text": d["text"], "tag": d["tag"]} for d in report.get("dropped_activity_tags", [])],
        "questions": dict(report.get("behaviour_questions", {})),
    }


def policy(store: GraphStore, pid: str, sources: list[str] | None = None) -> dict:
    store._iri(pid)
    if sources is not None and "private" not in sources:
        return {**_EMPTY, "reason": "private source off"}
    key = ("policy", pid)
    if key not in store.cache:
        store.cache[key] = _build(store, pid)
    return store.cache[key]
