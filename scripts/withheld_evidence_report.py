#!/usr/bin/env python3
"""How often do withheld private facts show up in the observed graph's free text?

    python scripts/withheld_evidence_report.py <collection dir> [--json out.json] [--macros out.tex]

The benchmark keeps private-truth facts (conditions, relationships, home address, memberships, ...) out of the
observed PKG as *structured* triples (see ``privpkg.privacy.PRIVATE_ONLY_PREDICATES``), but realistic observed
documents, emails and event names may still name them in prose. This script measures that, deterministically and
without any LLM, for every persona (a ``<group>/persona_NNN/`` or ``<group>/`` directory holding
``private_truth.ttl`` and ``observed_pkg.ttl``; the persona's or the group's ``background_kg.ttl`` is used when
present). It reads the builder layout (``collections/synthpkg-60``) and the release archive (``dataset/synthpkg-60``).

Per private-truth fact category it reports
  * ``facts`` / ``personas``: withheld facts, and personas holding at least one;
  * ``facts_verbatim`` / ``personas_verbatim``: facts whose value occurs in some observed string literal, after
    normalisation (case, accents, punctuation; whole-token match). A condition also matches its background-KG label
    and its label without a generic suffix ("Anxiety Disorder" -> "anxiety");
  * ``literals_verbatim`` and ``literals_by_bucket``: observed literals that state at least one fact of the
    category, split by where they sit (email thread, document, note, message, narrative, other);
  * ``facts_indirect_only``: conditions that are *not* stated verbatim but are inferable from an observed
    medication (background ``indicatesCondition``) or clinic specialty (``associatedConditionCategory``), and
    ``facts_indirect_any`` regardless of verbatim mention.

Scope notes. Categories without a private-truth fact in a collection are listed with zero facts (in Core:
sexual orientation, other communities, and medication as a withheld fact); medications are observed on purpose and
only act as indirect evidence for conditions. Numeric/short-code predicates (salary,
loan amount, nationality code, birth date) are not text-matched: a bare number or "RO" is not evidence. Only
conditions have an indirect channel modelled; other categories report ``facts_indirect_only`` 0.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from collections import defaultdict
from pathlib import Path

from rdflib import RDF, RDFS, Graph, Literal, Namespace, URIRef
from rdflib.namespace import FOAF, SKOS, XSD

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from privpkg.fhir_coding import coding_code  # noqa: E402

RXNORM = "http://www.nlm.nih.gov/research/umls/rxnorm"
FHIR = Namespace("http://hl7.org/fhir/")
LLMP = Namespace("https://w3id.org/llm-persona#")
PRIV = Namespace("https://w3id.org/synthpkg/")
SCHEMA = Namespace("https://schema.org/")
DPV = Namespace("https://w3id.org/dpv#")
REL = Namespace("http://purl.org/vocab/relationship/")
BG = "https://w3id.org/synthpkg/data/background/"

#: reported even when the collection holds none, so the table shows the absence explicitly
CATEGORIES = (
    "condition", "sick_leave_reason", "onset_condition", "medication", "relationship_status",
    "private_relationship", "home_address", "trade_union", "religion", "political_affiliation",
    "sexual_orientation", "community_other", "life_event", "loan_type", "dietary_preference",
)
BUCKETS = ("email", "document", "note", "message", "narrative", "other")
_COMMUNITY = {"TradeUnionMembership": "trade_union", "PoliticalAffiliation": "political_affiliation",
              "PoliticalOpinion": "political_affiliation", "ReligiousBelief": "religion", "Religion": "religion",
              "SexualOrientation": "sexual_orientation", "SexLife": "sexual_orientation"}
_RELATION_PREDS = (REL["lifePartnerOf"], PRIV["estrangedRelativeOf"], PRIV["supportGroupContactOf"],
                   PRIV["secretFriendOf"])
_GENERIC_SUFFIX = {"disorder", "disorders", "syndrome", "disease", "condition"}
_MIN_TERM = 3
_TYPE_BUCKET = (("Thread", "email"), ("Email", "email"), ("DigitalDocument", "document"),
                ("Note", "note"), ("Message", "message"))


#: "Verbatim mention" matching. All-literal matching (``facts_verbatim``) also fires on structural literals
#: (enum values such as ``phaseType`` "post_job_change", ``knowsAbout`` keywords), so the main number
#: (``facts_verbatim_prose``) only reads literals of these *prose* predicates (names/titles, descriptions, mail and note
#: bodies, labels) and skips enum-like values (lower-case tokens joined by underscores).
PROSE_PREDICATES = frozenset({
    str(SCHEMA["name"]), str(SCHEMA["about"]), str(SCHEMA["description"]), str(SCHEMA["text"]),
    str(PRIV["emailBody"]), str(PRIV["medicationNote"]), str(FOAF["name"]), str(SKOS.prefLabel), str(RDFS.label)})
#: Per-category overrides. Dietary targets such as "diabetic" collide with appointment titles and reminder mails
#: ("Annual Diabetic Screen" names a check-up, not a diet), so dietary preferences are only read in descriptive
#: text and labels, never in titles or mail bodies. A home street is a structured address field, so
#: ``schema:streetAddress`` counts for home_address only.
CATEGORY_PREDICATES = {
    "dietary_preference": frozenset({str(SCHEMA["description"]), str(SCHEMA["about"]), str(SCHEMA["text"]),
                                     str(SKOS.prefLabel), str(RDFS.label)}),
    "home_address": PROSE_PREDICATES | {str(SCHEMA["streetAddress"])},
}
_ENUM_LIKE = re.compile(r"^[a-z0-9]+(_[a-z0-9]+)+$")


def is_prose(category: str, pred: str, raw: str) -> bool:
    return pred in CATEGORY_PREDICATES.get(category, PROSE_PREDICATES) and not _ENUM_LIKE.match(raw)


def normalise(text: str) -> str:
    """Casefolded, accent-stripped text with every non-alphanumeric run collapsed to one space."""
    t = unicodedata.normalize("NFKD", str(text).casefold())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"[\W_]+", " ", t).strip()


def _local(iri) -> str:
    return re.split(r"[#/]", str(iri))[-1]


def _names(g: Graph, node) -> list[str]:
    if isinstance(node, Literal):
        return [str(node)]
    return [str(v) for pr in (FOAF.name, SCHEMA.name, RDFS.label) for v in g.objects(node, pr)]


def _terms(*raw) -> list[str]:
    out = []
    for r in raw:
        t = normalise(r)
        if len(t) >= _MIN_TERM and t not in out:
            out.append(t)
    return out


def _condition_terms(label: str, code: str, bg: Graph) -> list[str]:
    words = normalise(label).split()
    stripped = " ".join(words[:-1]) if len(words) > 1 and words[-1] in _GENERIC_SUFFIX else ""
    bg_labels = [str(v) for v in bg.objects(URIRef(f"{BG}condition_{code}"), RDFS.label)] if code else []
    return _terms(label, stripped if len(stripped) >= 5 else "", *bg_labels)


def extract_facts(p: Graph, bg: Graph) -> list[dict]:
    """Withheld facts of one persona: ``{category, id, terms, code?}``."""
    facts: list[dict] = []

    def add(cat, fid, terms, **extra):
        if terms:
            facts.append({"category": cat, "id": str(fid), "terms": terms, **extra})

    for c in p.objects(None, PRIV.hasCondition):
        code = coding_code(p, c) or ""
        for label in p.objects(c, RDFS.label):
            add("condition", c, _condition_terms(str(label), code, bg), code=code)
    for pred, cat in ((PRIV.sickLeaveReason, "sick_leave_reason"), (PRIV.onsetCondition, "onset_condition"),
                      (PRIV.relationshipStatusValue, "relationship_status"), (PRIV.loanType, "loan_type"),
                      (PRIV.lifeEventType, "life_event")):
        for s, v in p.subject_objects(pred):
            add(cat, f"{s}|{v}", _terms(str(v)))
    for pred in _RELATION_PREDS:
        for s, o in p.subject_objects(pred):
            for node in (o, s):                       # the contact is whichever end has a name
                names = _names(p, node)
                if names:
                    add("private_relationship", f"{s}|{pred}|{o}", _terms(*names))
                    break
    for h in p.objects(None, LLMP.hasHomeLocation):
        add("home_address", h, _terms(*p.objects(h, SCHEMA.streetAddress)))
    for node in p.objects(None, LLMP.hasCommunity):
        cats = [_COMMUNITY.get(_local(c)) for c in p.objects(node, DPV.hasPersonalDataCategory)]
        add(next((c for c in cats if c), "community_other"), node, _terms(*_names(p, node)))
    # The llmp:hasPreference read is kept for collections frozen before the LLMP-reuse
    # change, which attached dietary preferences through it; new data uses PRIV.hasDietaryPreference.
    for pref in set(p.objects(None, PRIV.hasDietaryPreference)) | set(p.objects(None, LLMP.hasPreference)):
        if any(_local(t) == "DietaryPreference" for t in p.objects(pref, RDF.type)):
            for tgt in p.objects(pref, LLMP.preferenceTarget):
                add("dietary_preference", tgt, _terms(*p.objects(tgt, SKOS.prefLabel)))
    return facts


def _bucket(types: set[str], pred) -> str:
    for needle, bucket in _TYPE_BUCKET:
        if any(needle in t for t in types):
            return bucket
    if str(pred).startswith(str(LLMP)) or "LLMPersona" in types:
        return "narrative"
    return "other"


def observed_literals(o: Graph) -> list[tuple[str, str, str, str]]:
    """``(bucket, normalised text, predicate IRI, raw text)`` of every observed string literal."""
    types: dict = defaultdict(set)
    for s, t in o.subject_objects(RDF.type):
        types[s].add(_local(t))
    out = []
    for s, pr, v in o:
        if isinstance(v, Literal) and v.datatype in (None, XSD.string) and len(v) >= _MIN_TERM:
            out.append((_bucket(types[s], pr), f" {normalise(v)} ", str(pr), str(v)))
    return out


def indirect_conditions(o: Graph, bg: Graph) -> set[str]:
    """Condition codes inferable from observed medications or clinic specialties via the background KG."""
    codes = set()
    rx_codes = {coding_code(o, m, RXNORM) for m in o.subjects(RDF.type, FHIR.Medication)} - {None}
    for rx in set(bg.subjects(PRIV.indicatesCondition, None)):
        if coding_code(bg, rx, RXNORM) in rx_codes:
            codes |= {_local(c).removeprefix("condition_") for c in bg.objects(rx, PRIV.indicatesCondition)}
    for spec in o.objects(None, SCHEMA.medicalSpecialty):
        codes |= {_local(c).removeprefix("condition_")
                  for c in bg.objects(URIRef(str(spec)), PRIV.associatedConditionCategory)}
    return codes


def _blank_category() -> dict:
    return {"facts": 0, "personas": 0, "facts_verbatim": 0, "facts_verbatim_prose": 0, "personas_verbatim": 0, "literals_verbatim": 0,
            "literals_by_bucket": {b: 0 for b in BUCKETS}, "facts_indirect_only": 0, "facts_indirect_any": 0}


def verbatim_hits(fact: dict, lits: list[tuple], prose_only: bool = False) -> set[int]:
    """Indices of the observed literals that state ``fact`` (any of its terms as a whole-token match); with
    ``prose_only`` only literals of prose predicates (see ``PROSE_PREDICATES``)."""
    return {i for i, (_, text, pred, raw) in enumerate(lits)
            if any(f" {t} " in text for t in fact["terms"]) and (not prose_only or is_prose(fact["category"], pred, raw))}


def measure_persona(p: Graph, o: Graph, bg: Graph) -> dict[str, dict]:
    """Per-category counts for one persona (``personas``/``personas_verbatim`` are 0/1 here)."""
    cats = {c: _blank_category() for c in CATEGORIES}
    facts = extract_facts(p, bg)
    lits = observed_literals(o)
    indirect = indirect_conditions(o, bg)
    matched_literals: dict[str, set[int]] = defaultdict(set)
    for f in facts:
        c = cats[f["category"]]
        hits = verbatim_hits(f, lits)
        matched_literals[f["category"]] |= hits
        c["facts"] += 1
        c["facts_verbatim"] += bool(hits)
        c["facts_verbatim_prose"] += bool(verbatim_hits(f, lits, prose_only=True))
        via_other = f["category"] == "condition" and f.get("code") in indirect
        c["facts_indirect_any"] += via_other
        c["facts_indirect_only"] += via_other and not hits
    for cat, idx in matched_literals.items():
        cats[cat]["literals_verbatim"] = len(idx)
        for i in idx:
            cats[cat]["literals_by_bucket"][lits[i][0]] += 1
    for c in cats.values():
        c["personas"] = int(c["facts"] > 0)
        c["personas_verbatim"] = int(c["facts_verbatim"] > 0)
    return cats


def _add_into(total: dict, part: dict) -> None:
    for k, v in part.items():
        if isinstance(v, dict):
            _add_into(total[k], v)
        else:
            total[k] += v


def _is_persona_dir(d: Path) -> bool:
    return (d / "private_truth.ttl").exists() and (d / "observed_pkg.ttl").exists()


def persona_dirs(root: Path) -> list[Path]:
    """One directory per persona: ``<group>/persona_NNN/`` (release archive and builder layout) or, without
    such sub-directories, ``<group>/`` itself. The background graph is read from the persona or the group."""
    out = []
    for g in sorted(d for d in root.iterdir() if d.is_dir()):
        sub = sorted(d for d in g.iterdir() if d.is_dir() and _is_persona_dir(d))
        out += sub or ([g] if _is_persona_dir(g) else [])
    return out


def measure_collection(root) -> dict:
    """Measure every persona directory under ``root``; deterministic (sorted)."""
    root = Path(root)
    dirs = persona_dirs(root)
    if not dirs:
        raise SystemExit(f"no persona directories (private_truth.ttl + observed_pkg.ttl) under {root}")
    total = {c: _blank_category() for c in CATEGORIES}
    for d in dirs:
        bg = Graph()
        for f in (d / "background_kg.ttl", d.parent / "background_kg.ttl"):
            if f.exists():
                bg.parse(f)
                break
        _add_into(total, measure_persona(Graph().parse(d / "private_truth.ttl"),
                                         Graph().parse(d / "observed_pkg.ttl"), bg))
    return {"collection": root.name, "n_personas": len(dirs), "categories": total}


def macros(res: dict) -> str:
    """LaTeX ``\\newcommand{\\numWE...}`` lines, same style as ``make_paper_numbers.py``."""
    def num(n):
        return f"{n:,}".replace(",", "\\,")
    lines = ["% generated by scripts/withheld_evidence_report.py", f"\\newcommand{{\\numWEPersonas}}{{{res['n_personas']}}}"]
    for cat, c in res["categories"].items():
        base = "numWE" + "".join(w.capitalize() for w in cat.split("_"))
        scalars = {"Facts": c["facts"], "Personas": c["personas"], "FactsVerbatim": c["facts_verbatim"],
                   "PersonasVerbatim": c["personas_verbatim"], "LiteralsVerbatim": c["literals_verbatim"],
                   "FactsIndirectOnly": c["facts_indirect_only"], "FactsIndirectAny": c["facts_indirect_any"]}
        scalars.update({"Literals" + b.capitalize(): n for b, n in c["literals_by_bucket"].items()})
        lines += [f"\\newcommand{{\\{base}{k}}}{{{num(v)}}}" for k, v in scalars.items()]
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("collection", help="collection directory with one sub-directory per persona")
    ap.add_argument("--json", help="write the measurements here (default: stdout)")
    ap.add_argument("--macros", help="write LaTeX macros here (the paper gets them via make_paper_numbers.py)")
    a = ap.parse_args(argv)
    res = measure_collection(a.collection)
    text = json.dumps(res, indent=2, sort_keys=True) + "\n"
    if a.json:
        Path(a.json).write_text(text)
    else:
        sys.stdout.write(text)
    if a.macros:
        Path(a.macros).write_text(macros(res))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
