"""Persona card of one persona: parses persona_card.ttl (LLMP) into the card JSON."""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from rdflib import RDF, RDFS, BNode, Graph, Literal, URIRef
from rdflib.namespace import SKOS

from privpkg.namespaces import DATA, LLMP, SCHEMA, persona_iri_in
from privpkg.portrait import PORTRAIT_FILES, PORTRAIT_SIDECAR

SKOS_DIR = Path(__file__).resolve().parents[1] / "ontology" / "external" / "llmp"
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


def _local(iri) -> str:
    return re.split(r"[#/]", str(iri).rstrip("/#"))[-1]


def _humanise(text: str) -> str:
    """Split camelCase, lower-case the tail words, upper-case the first letter."""
    if " " not in text and _CAMEL.search(text):
        text = " ".join(w.lower() if i else w for i, w in enumerate(_CAMEL.split(text)))
    return text[:1].upper() + text[1:]


class Labels:
    def __init__(self, graph: Graph):
        self._g = graph

    @classmethod
    def load(cls, skos_dir: Path = SKOS_DIR) -> "Labels":
        return _load(Path(skos_dir))

    def label(self, node, graph: Graph | None = None) -> str:
        """Vocabulary prefLabel@en, else the node's own label in `graph`, else its camelCase local name."""
        for g, preds in ((self._g, (SKOS.prefLabel,)),
                         (graph, (RDFS.label, SKOS.prefLabel, SCHEMA.name))):
            if g is None:
                continue
            for p in preds:
                vals = list(g.objects(node, p))
                vals.sort(key=lambda v: getattr(v, "language", None) != "en")
                if vals:
                    return _humanise(str(vals[0]))
        if isinstance(node, Literal):
            return str(node)
        if isinstance(node, BNode):
            return "(unnamed)"
        return _humanise(_local(node))


@lru_cache(maxsize=None)
def _load(skos_dir: Path) -> Labels:
    g = Graph()
    for f in sorted(skos_dir.glob("*-skos.ttl")):
        g.parse(f)
    return Labels(g)


def _text(g: Graph, s, p) -> str | None:
    v = g.value(s, p)
    return None if v is None else str(v)


def _num(g: Graph, s, p, cast):
    v = g.value(s, p)
    return None if v is None else cast(v.toPython())


def _name(g: Graph, s, p) -> str | None:
    n = g.value(s, p)
    return None if n is None else _text(g, n, SCHEMA.name)


def _concept(g: Graph, labels: Labels, s, p) -> str | None:
    c = g.value(s, p)
    return None if c is None else labels.label(c, g)


def _timeline_anchor() -> str:
    from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
    return DEFAULT_GEN_CONFIG.timeline_anchor.isoformat()


def _identity(g, labels, me) -> dict:
    loc = g.value(me, LLMP.hasHomeLocation)
    place = None
    if loc is not None:
        place = ", ".join(x for x in (_text(g, loc, SCHEMA.addressLocality),
                                      _text(g, loc, SCHEMA.addressCountry)) if x) or None
    age = g.value(me, LLMP.hasApparentAge)
    return {
        "full_name": _text(g, me, LLMP.hasFullName),
        "gender": _concept(g, labels, me, LLMP.hasGender),
        "birth_date": _text(g, me, LLMP.hasBirthDate),
        "apparent_age": None if age is None else _num(g, age, SCHEMA.value, int),
        # hasApparentAge is the age at the timeline anchor; the card shows the age on that date.
        "age_reference_date": _timeline_anchor(),
        "agent_type": _concept(g, labels, me, LLMP.hasAgentType),
        "nationality": _name(g, me, LLMP.hasNationality),
        "home_location": place,
        "occupation": _name(g, me, LLMP.hasOccupation),
        "community": _name(g, me, LLMP.hasCommunity),
    }


def _portrait(card_dir: Path | None) -> dict:
    out = {"available": card_dir is not None and any((card_dir / f).is_file() for f in PORTRAIT_FILES.values()),
           "backend": None, "model": None, "size": None}
    side = None if card_dir is None else card_dir / PORTRAIT_SIDECAR
    if side is not None and side.is_file():
        try:
            meta = json.loads(side.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            meta = None   # unreadable sidecar: the image is still shown, its metadata is not
        if isinstance(meta, dict):
            for k in ("backend", "model", "size"):
                out[k] = meta.get(k)
    return out


def _goals(g, labels, me, pred, type_pred, extra=None) -> list[dict]:
    rows = []
    for n in g.objects(me, pred):
        row = {"label": _text(g, n, RDFS.label), "type": _concept(g, labels, n, type_pred),
               "priority": _num(g, n, LLMP.hasPriority, int)}
        if extra:
            row["trigger"] = _text(g, n, extra)
        rows.append(row)
    return sorted(rows, key=lambda r: (-(r["priority"] or 0), r["label"] or ""))


def _statements(g, labels, me, pred, with_kind: bool) -> list[dict]:
    rows = []
    for n in g.objects(me, pred):
        target = g.value(n, LLMP.preferenceTarget)
        pol = g.value(n, LLMP.preferencePolarity)
        row = {"target": None if target is None else labels.label(target, g),
               "polarity": None if pol is None else _local(pol),
               "strength": _num(g, n, LLMP.preferenceStrength, float)}
        if with_kind:
            extra = sorted(_local(t) for t in g.objects(n, RDF.type) if t != LLMP.PreferenceStatement)
            row["kind"] = extra[0] if extra else None
        rows.append(row)
    return sorted(rows, key=lambda r: r["target"] or "")


def _traits(g, labels, me) -> list[dict]:
    rows = [{"trait": _concept(g, labels, n, LLMP.assessesTrait),
             "intensity": _num(g, n, LLMP.hasTraitIntensity, int),
             "expression": _text(g, n, LLMP.hasTraitExpression)}
            for n in g.objects(me, LLMP.hasTraitAssessment)]
    return sorted(rows, key=lambda r: r["trait"] or "")


def read_card(path: Path, pid: str, labels: Labels | None = None, local: str | None = None) -> dict:
    """``local`` is the persona's IRI name when it differs from ``pid`` (collection layout: persona_001)."""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(path)
    labels = labels or Labels.load()
    g = Graph()
    try:
        g.parse(path, format="turtle")
    except Exception as exc:   # rdflib parse errors subclass SyntaxError and others
        raise ValueError(f"viewer: cannot parse {path.name}") from exc
    me = persona_iri_in(g, local or pid) or DATA[local or pid]
    if (me, None, None) not in g:
        raise ValueError(f"viewer: no persona {local or pid} in {path.name}")
    return _build(g, labels, me, pid, path.parent)


def card_full_name(path: Path) -> str | None:
    """The persona's ``llmp:hasFullName`` from one card file; None if the file is missing, unparsable or nameless."""
    path = Path(path)
    if not path.is_file():
        return None
    g = Graph()
    try:
        g.parse(path, format="turtle")
    except Exception:   # rdflib parse errors subclass SyntaxError and others
        return None
    return next((str(o) for o in g.objects(None, LLMP.hasFullName) if isinstance(o, Literal)), None)


def empty_card(pid: str, card_dir: Path | None = None, local: str | None = None) -> dict:
    """The contract with every field empty, for a persona whose card file is absent."""
    return _build(Graph(), Labels.load(), DATA[local or pid], pid, card_dir)


def _build(g: Graph, labels: Labels, me, pid: str, card_dir: Path | None) -> dict:
    levels = {"autonomy": LLMP.hasAutonomyLevel, "confidence": LLMP.hasConfidenceLevel,
              "persistence": LLMP.hasPersistenceLevel,
              "information_seeking": LLMP.hasInformationSeekingLevel}
    rules = {"must": LLMP.mustDo, "must_not": LLMP.mustNotDo, "should": LLMP.shouldDo,
             "should_not": LLMP.shouldNotDo, "may": LLMP.mayDo}
    return {
        "id": pid,
        "identity": _identity(g, labels, me),
        "portrait": _portrait(card_dir),
        "descriptions": {"personal": _text(g, me, LLMP.hasPersonalDescription),
                         "backstory": _text(g, me, LLMP.hasBackstory),
                         "behavior": _text(g, me, LLMP.hasBehaviorDescription),
                         "social": _text(g, me, LLMP.hasSocialDescription)},
        "goals": _goals(g, labels, me, LLMP.hasGoal, LLMP.hasGoalType),
        "needs": _goals(g, labels, me, LLMP.hasNeed, LLMP.hasNeedType, LLMP.hasNeedTrigger),
        "interests": _statements(g, labels, me, LLMP.hasInterest, False),
        "preferences": _statements(g, labels, me, LLMP.hasPreference, True),
        "traits": _traits(g, labels, me),
        "decision_style": {
            "speed": _concept(g, labels, me, LLMP.hasDecisionSpeed),
            "risk_attitude": _concept(g, labels, me, LLMP.hasRiskAttitude),
            "collaboration": _concept(g, labels, me, LLMP.hasCollaborationPreference),
            "criteria": sorted(labels.label(c, g) for c in g.objects(me, LLMP.usesDecisionCriterion)),
        },
        "levels": {k: _num(g, me, p, float) for k, p in levels.items()},
        "constraints": {k: sorted(str(v) for v in g.objects(me, p)) for k, p in rules.items()},
    }
