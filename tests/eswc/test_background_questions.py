"""Background-graph questions: the answer needs ontology/background_kg.ttl, not just the persona's
observed graph (medication code -> indicated condition, specialty -> managed condition)."""
import json
from pathlib import Path

import pytest
from rdflib import Graph, URIRef

from privpkg.generator import qa_benchmark as qb
from privpkg.namespaces import BACKGROUND, NAMED_GRAPHS, persona_iri_in

REPO = Path(__file__).resolve().parents[2]
BLIND_SPEC = REPO / "experiments/eswc/qa_blind_input.json"
CORE = REPO / "collections/synthpkg-60"


def _gold(template: tuple, pid: str) -> str:
    _, _, sparql_tmpl, _ = template
    return qb._SPARQL_PREFIXES + sparql_tmpl.format(pid=pid, name="X")


def _rows(g: Graph, sparql: str) -> set:
    res = g.query(sparql)
    if res.type == "ASK":
        return {bool(res.askAnswer)}
    return {tuple(str(v) for v in r) for r in res}


def _persona_graphs(ds):
    """(observed alone, observed + background) as plain graphs."""
    obs = Graph()
    for t in ds.graph(NAMED_GRAPHS["observed_pkg"]):
        obs.add(t)
    both = Graph()
    for t in obs:
        both.add(t)
    for t in ds.graph(NAMED_GRAPHS["background_kg"]):
        both.add(t)
    return obs, both


def _has_condition(ds) -> bool:
    fhir_cond = URIRef("https://w3id.org/synthpkg/hasCondition")
    return any(ds.triples((None, fhir_cond, None)))


def check_persona(ds, pid: str, answered_ids: set | None = None) -> tuple[int, int]:
    """(# background templates answered non-empty with the background, same count); asserts for every
    answered template that the answer on observed alone is DIFFERENT. ``answered_ids`` collects
    the answered template indexes."""
    obs, both = _persona_graphs(ds)
    answered = 0
    for i, tpl in enumerate(qb.BACKGROUND_TEMPLATES):
        q = _gold(tpl, pid)
        with_bg, alone = _rows(both, q), _rows(obs, q)
        if not with_bg:
            continue
        answered += 1
        if answered_ids is not None:
            answered_ids.add(i)
        assert with_bg != alone, f"{tpl[1]!r}: same answer without the background graph"
    return answered, answered


def test_templates_are_tagged_and_numbered_after_the_rest():
    base = len(qb._QUESTION_TEMPLATES) + len(qb._CROSS_DOMAIN_TEMPLATES)
    assert len(qb.BACKGROUND_TEMPLATES) >= 3
    assert qb.REQUIRES_BACKGROUND == {f"t{base + i:02d}" for i in range(len(qb.BACKGROUND_TEMPLATES))}
    assert qb.all_templates()[base:] == qb.BACKGROUND_TEMPLATES
    for dom, nl, sparql, _ in qb.BACKGROUND_TEMPLATES:
        assert dom == "health" and "{name}" in nl and "synthpkg:indicatesCondition" in sparql


def test_blind_spec_lists_every_background_template():
    spec = {t["template_id"]: t for t in json.loads(BLIND_SPEC.read_text())["templates"]}
    for tid in qb.REQUIRES_BACKGROUND:
        assert tid in spec, f"{tid} missing from qa_blind_input.json"
        entry = spec[tid]
        assert {"question_template", "example_instantiation", "answer_type", "answer_shape",
                "column_semantics"} <= set(entry)
        assert "SELECT" not in json.dumps(entry) and "synthpkg:" not in json.dumps(entry)


def test_gate_and_export_carry_the_tag():
    from experiments.eswc import qa_gold_check as qgc
    assert "requires_background" in qgc.EXPORT_FIELDS


@pytest.mark.slow
def test_background_questions_need_background(tmp_path):
    """On fresh data of all 12 archetypes: every persona with a health condition gets >= 1 background
    question, and each one's answer differs once the background graph is removed."""
    from experiments.eswc.semantic_quality import load_persona_dataset
    from privpkg.generator.main import generate
    from privpkg.generator.personas import ARCHETYPES, PersonaFactory

    factory = PersonaFactory(seed=777)
    personas = [factory.generate(archetype=a) for a in ARCHETYPES]
    generate(tmp_path, personas=personas, seed=777, use_llm_narrative=False, sensor_days=120,
             workers=1, per_persona_dirs=True)
    covered, seen = 0, set()
    for nq in sorted(tmp_path.glob("persona_*/persona.nq")):
        ds = load_persona_dataset(nq, tmp_path / "background_kg.ttl")
        if not _has_condition(ds):
            continue
        answered, _ = check_persona(ds, str(persona_iri_in(ds.graph(NAMED_GRAPHS["observed_pkg"]), nq.parent.name)), seen)
        assert answered >= 1, f"{nq.parent.name}: no background question has an answer"
        covered += 1
    assert covered == 12
    assert seen == set(range(len(qb.BACKGROUND_TEMPLATES))), "a background template never answers"


@pytest.mark.skipif(not CORE.is_dir(), reason="collections/synthpkg-60 not available")
def test_core_background_questions_count():
    """Every SynthPKG-60 persona with a condition has >= 1 background question (count recorded in the plan)."""
    from experiments.eswc.semantic_quality import load_persona_dataset
    n_q = 0
    missing = []
    for nq in sorted(CORE.glob("*/persona_*/persona.nq")):
        ds = load_persona_dataset(nq, nq.parent.parent / "background_kg.ttl")
        if not _has_condition(ds):
            continue
        answered, _ = check_persona(ds, str(persona_iri_in(ds.graph(NAMED_GRAPHS["observed_pkg"]), nq.parent.name)))
        n_q += answered
        if not answered:
            missing.append(str(nq))
    assert not missing, missing
    print("core background questions:", n_q)


def test_background_medications_carry_the_rxnorm_code_a_persona_medication_carries():
    """Every background medication node has an RxNorm Coding equal to the table's code for its local name
    (the Coding a persona's observed medication carries), so a Coding join links observed and background."""
    import csv
    from privpkg.fhir_coding import coding_code
    table = {r["slug"]: r["rxcui"] for r in csv.DictReader((REPO / "ontology/data/rxnorm_codes.csv").open())}
    g = Graph().parse(REPO / "ontology/background_kg.ttl", format="turtle")
    meds = {s for s in g.subjects() if str(s).startswith(str(BACKGROUND) + "rx_")}
    assert len(meds) >= 9
    for rx in meds:
        local = str(rx)[len(str(BACKGROUND)):]
        assert coding_code(g, rx) == table[local], rx
