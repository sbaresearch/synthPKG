"""Balanced yes/no questions: each parameterised template replaces an unparameterised base ASK that was true for
almost every persona and is asked twice per persona with the same wording, once with a value that holds and once
with one that does not, so every yes/no template is 50/50 (a per-template majority baseline learns nothing).
Also the background link: a persona's medication points by IRI to its drug concept in the background KG."""
import json
import random
import re
from pathlib import Path

import pytest
from rdflib import Graph, Literal, Namespace, RDF, RDFS, URIRef, XSD

from experiments.eswc import qa_gold_check as qgc
from privpkg.generator import qa_benchmark as qb
from privpkg.generator.qa_alt_queries_blind import ALT_BY_ID
from privpkg.namespaces import DATA, PRIVPKG, SCHEMA

REPO = Path(__file__).resolve().parents[2]
BLIND_SPEC = REPO / "experiments/eswc/qa_blind_input.json"
FHIR = Namespace("http://hl7.org/fhir/")
PID = DATA["persona_t"]


def test_param_ids_continue_after_every_other_template():
    n = len(qb.all_templates())
    assert list(qb.PARAM_OF) == [f"t{n + i:02d}" for i in range(len(qb.PARAM_TEMPLATES))]
    assert [qb.PARAM_OF[t] for t in qb.PARAM_OF] == [nt.base for nt in qb.PARAM_TEMPLATES]
    assert qb.MERGED_INTO == {b: t for t, b in qb.PARAM_OF.items()}


def test_every_boolean_base_template_is_merged_or_has_a_reason():
    booleans = {f"t{i:02d}" for i, t in enumerate(qb.all_templates()) if t[3] == "boolean"}
    covered = set(qb.PARAM_OF.values())
    assert covered <= booleans
    # dropped (always false) and the two already balanced templates are the only exceptions
    assert booleans - covered == {"t08", "t17", "t23", "t39"}
    assert {"t08", "t17"} <= set(qb.DROPPED_TEMPLATES)


def test_merged_base_templates_are_not_generated():
    from types import SimpleNamespace
    g = Graph()
    qb.add_qa_benchmark(g, SimpleNamespace(id="p", name="Alex", seed=1), None)
    tids = {qb.template_id(str(q).rsplit("/", 1)[1], "x", "") for q in g.subjects(RDF.type, PRIVPKG["BenchmarkQuestion"])}
    assert not tids & set(qb.MERGED_INTO) and len(tids) == len(qb.all_templates()) - len(qb.MERGED_INTO)


def test_template_id_of_a_parameterised_instance():
    assert qb.template_id("p_qa_49_1", "health", "") == "t49" and qb.template_id("p_qa_04", "health", "") == "t04"


def test_template_family_maps_param_to_base():
    for tid, base in qb.PARAM_OF.items():
        assert qb.template_family(tid) == base
    assert qb.template_family("t01") == "t01"


@pytest.mark.parametrize("nt", qb.PARAM_TEMPLATES, ids=lambda nt: nt.base)
def test_question_shows_the_argument_as_its_first_quoted_span(nt):
    nl = nt.nl.format(name="Alex Example", arg="Some value")
    tid = next(t for t, b in qb.PARAM_OF.items() if b == nt.base)
    alt = qgc.alt_query_for(tid, nl) if tid in ALT_BY_ID else None
    assert qgc._QUOTED_ARG.search(nl).group("arg") == "Some value"
    if alt is not None:
        assert '"Some value"' in alt and "{arg}" not in alt


def test_blind_spec_lists_every_param_template_without_its_gold():
    spec = {t["template_id"]: t for t in json.loads(BLIND_SPEC.read_text())["templates"]}
    for tid in qb.PARAM_OF:
        entry = spec[tid]
        assert entry["answer_type"] == "boolean" and entry.get("parameterised") is True
        text = json.dumps(entry)
        assert "ASK {" not in text and "synthpkg:" not in text and "FILTER" not in text


def test_every_param_template_has_a_blind_alt_query():
    assert set(qb.PARAM_OF) <= set(ALT_BY_ID)


# ---- generation on a hand-made persona graph ----------------------------------------------------

def _persona_graph() -> Graph:
    g = Graph()
    g.add((PID, RDF.type, URIRef("https://w3id.org/llm-persona#LLMPersona")))
    appt = DATA["appt_1"]
    g.add((appt, SCHEMA["attendee"], PID))
    g.add((appt, SCHEMA["medicalSpecialty"], SCHEMA["Psychiatric"]))
    g.add((appt, SCHEMA["name"], Literal("Psychiatry check-up")))
    g.add((appt, SCHEMA["startDate"], Literal("2024-03-05T10:00:00", datatype=XSD.dateTime)))
    meet = DATA["meet_1"]
    g.add((meet, SCHEMA["attendee"], PID))
    g.add((meet, SCHEMA["name"], Literal("Team stand-up")))
    g.add((meet, PRIVPKG["isRecurring"], Literal(True)))
    return g


def _nt(base: str) -> qb.ParamTemplate:
    return next(nt for nt in qb.PARAM_TEMPLATES if nt.base == base)


def _pair(base: str, seed: int = 1):
    return qb.param_questions(_nt(base), _persona_graph(), str(PID), "Alex", random.Random(seed))


def test_specialty_pair_has_one_yes_and_one_no_with_the_same_wording():
    g = _persona_graph()
    pair = _pair("t12")
    assert sorted(gold for _, _, gold in pair) == [False, True]
    for nl, sparql, gold in pair:
        assert g.query(sparql).askAnswer is gold
        assert re.sub(r'"[^"]*"', '""', nl) == re.sub(r'"[^"]*"', '""', pair[0][0])
    args = {gold: qgc._QUOTED_ARG.search(nl).group("arg") for nl, _, gold in pair}
    assert args[True] == "Psychiatric" and args[False] in qb._cand_specialty(g, str(PID))


def test_title_pair_uses_own_recurring_and_own_non_recurring_titles():
    args = {gold: qgc._QUOTED_ARG.search(nl).group("arg") for nl, _, gold in _pair("t14")}
    assert args == {True: "Team stand-up", False: "Psychiatry check-up"}


def test_no_pair_when_no_value_holds():
    assert _pair("t27") is None        # no emails at all: neither instance is asked


def test_holding_values_come_from_the_same_pool_as_the_others():
    assert qb._holding_in_pool(["Omega-3 Fish Oil", "metformin 500mg"], ["Metformin 500mg", "Insulin"]) == ["metformin 500mg"]


def test_pair_is_deterministic_for_a_seed():
    assert _pair("t12", 7) == _pair("t12", 7)


def test_distractor_that_differs_only_in_case_is_not_used():
    assert qb._not_own(["Hypertension", "Insomnia"], ["hypertension "]) == ["Insomnia"]


def test_argument_with_a_double_quote_is_never_used():
    assert not qb._usable('Say "hi"') and qb._usable("Team stand-up")


# ---- background link ---------------------------------------------------------------------------

def test_medication_concept_is_declared_with_domain_and_range():
    onto = Graph().parse(REPO / "ontology/synthpkg.ttl", format="turtle")
    p = PRIVPKG["medicationConcept"]
    assert (p, RDFS.domain, FHIR["Medication"]) in onto and (p, RDFS.range, FHIR["MedicationKnowledge"]) in onto


def test_background_gold_joins_by_iri_not_by_code_literal():
    for _, _, sparql, _ in qb.BACKGROUND_TEMPLATES:
        assert "synthpkg:medicationConcept" in sparql and "fhir:code ?code" not in sparql


# ---- fresh data -----------------------------------------------------------------------------------

@pytest.mark.slow
def test_fresh_personas_get_balanced_pairs_that_the_blind_gate_verifies(tmp_path):
    """12 archetypes offline: each persona gets yes/no pairs, exactly half are true on the full data, and the
    blind alt query agrees with every one; every persona medication links to a background drug concept."""
    from experiments.eswc.semantic_quality import load_persona_dataset
    from privpkg.fhir_coding import coding_code
    from privpkg.generator.main import generate
    from privpkg.generator.personas import ARCHETYPES, PersonaFactory

    factory = PersonaFactory(seed=777)
    personas = [factory.generate(archetype=a) for a in ARCHETYPES]
    generate(tmp_path, personas=personas, seed=777, use_llm_narrative=False, sensor_days=120,
             workers=4, per_persona_dirs=True)
    bg = Graph().parse(tmp_path / "background_kg.ttl", format="turtle")
    n_yes = n_no = 0
    for nq in sorted(tmp_path.glob("persona_*/persona.nq")):
        ds = load_persona_dataset(nq, tmp_path / "background_kg.ttl")
        qs = [q for q in qgc.question_dicts(ds) if q["template_id"] in qb.PARAM_OF]
        assert len(qs) >= 12 and not {q["template_id"] for q in qgc.question_dicts(ds)} & set(qb.MERGED_INTO), nq
        golds = []
        for q in qs:
            res = qgc.check_gold(q, ds)
            assert res.agree, (nq.parent.name, q["qid"], q["nl"], res.reason)
            golds.append(res.gold_rows)
        assert golds.count(True) == golds.count(False), nq
        n_yes, n_no = n_yes + golds.count(True), n_no + golds.count(False)
        for m in ds.objects(None, PRIVPKG["hasMedication"]):
            concepts = set(ds.objects(m, PRIVPKG["medicationConcept"]))
            assert len(concepts) == 1 and coding_code(bg, next(iter(concepts))) == coding_code(ds, m), m
    assert n_yes == n_no >= 12 * 6
