"""Preference faithfulness: lift of stated-preference evidence, policy run vs neutral ablation.

Reads two stored output directories (``observed_pkg.ttl`` + ``policy_report.json``);
never generates anything.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from rdflib import Graph, Literal, RDF, URIRef

from privpkg.namespaces import DATA, PRIVPKG, SCHEMA, persona_iri_in
from privpkg.policy_vocab import Evidence, Vocabulary

_PREFIXES = {"schema": str(SCHEMA), "synthpkg": str(PRIVPKG)}
_NEGATIVE_POLARITY = {"dislikes", "avoids"}
_NEGATIVE_FACETS = {"must_not_do", "should_not_do"}


def _iri(curie: str) -> URIRef:
    prefix, _, local = curie.partition(":")
    if prefix not in _PREFIXES:
        raise ValueError(f"unknown evidence prefix in {curie!r}")
    return URIRef(_PREFIXES[prefix] + local)


def evidence_count(observed: Graph, persona_iri: URIRef, ev: Evidence) -> int:
    """Distinct persona-linked subjects of type ``ev.cls`` whose ``ev.predicate`` matches ``ev.regex``."""
    linked = set(observed.objects(persona_iri, None))
    linked.update(observed.subjects(SCHEMA["attendee"], persona_iri))
    pred, pattern = _iri(ev.predicate), re.compile(ev.regex)
    return sum(
        1 for s in observed.subjects(RDF.type, _iri(ev.cls))
        if s in linked and any(isinstance(v, Literal) and pattern.search(str(v))
                               for v in observed.objects(s, pred)))


def _keys_count(observed: Graph, persona_iri: URIRef, keys, vocab: Vocabulary) -> int | None:
    """Summed evidence over ``keys`` (None when none of them has evidence patterns)."""
    evs = [e for k in keys if k in vocab.activities for e in vocab.activities[k].evidence]
    if not evs:
        return None
    return sum(evidence_count(observed, persona_iri, e) for e in dict.fromkeys(evs))


def _load(d: Path) -> tuple[Graph, dict]:
    d = Path(d)
    ttl, rep = d / "observed_pkg.ttl", d / "policy_report.json"
    for f in (ttl, rep):
        if not f.is_file():
            raise ValueError(f"{d}: missing {f.name}")
    g = Graph()
    g.parse(str(ttl), format="turtle")
    return g, json.loads(rep.read_text(encoding="utf-8"))


def _mean(xs):
    xs = list(xs)
    return sum(xs) / len(xs) if xs else None


def score(policy_dir: Path, neutral_dir: Path, vocab: Vocabulary) -> dict:
    pol_g, pol_rep = _load(policy_dir)
    neu_g, neu_rep = _load(neutral_dir)
    if set(pol_rep) != set(neu_rep):
        raise ValueError(
            f"persona sets differ: only in policy {sorted(set(pol_rep) - set(neu_rep))}, "
            f"only in neutral {sorted(set(neu_rep) - set(pol_rep))}")
    personas: dict = {}
    for pid in sorted(pol_rep):
        me, rep = persona_iri_in(pol_g, pid) or DATA[pid], pol_rep[pid]
        items, no_evidence = [], []
        for t in rep.get("mapped", []):
            keys = t["keys"]
            pol = _keys_count(pol_g, me, keys, vocab)
            if pol is None:
                no_evidence.append({"facet": t["facet"], "source": t["source"], "keys": keys})
                continue
            neu = _keys_count(neu_g, me, keys, vocab)
            lift = (pol + 1) / (neu + 1)
            if t.get("polarity") in _NEGATIVE_POLARITY or t["facet"] in _NEGATIVE_FACETS:
                lift = 1 / lift
            item = {"facet": t["facet"], "source": t["source"], "keys": keys,
                    "policy": pol, "neutral": neu, "lift": lift}
            if pol == 0 and neu == 0:
                item["no_evidence"] = True
            overlap = sorted({o for k in keys for o in vocab.shared_evidence.get(k, ())} - set(keys))
            if overlap:
                item["shared_evidence"] = overlap
            items.append(item)
        independent = [i for i in items
                       if "shared_evidence" not in i and not i.get("no_evidence")]
        facets = sorted({i["facet"] for i in items})
        by_facet = {f: _mean(i["lift"] for i in independent if i["facet"] == f) for f in facets}
        violations = sum(
            _keys_count(pol_g, me, [k], vocab) or 0
            for k, lvl in rep.get("forbidden", {}).items() if lvl == "hard")
        personas[pid] = {"items": items, "by_facet": by_facet,
                         "overall": _mean(i["lift"] for i in independent),
                         "violations": violations, "no_evidence": no_evidence}
    return {"personas": personas,
            "overall": _mean(p["overall"] for p in personas.values() if p["overall"] is not None)}
