from collections import defaultdict
from pathlib import Path

import pytest
from rdflib import BNode, ConjunctiveGraph, Graph, URIRef, Literal, RDF, XSD

from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
from privpkg.config.locale_config import get_locale
from privpkg.generator.main import _build_narrative
from privpkg.generator.personas import PersonaFactory
from privpkg.namespaces import LLMP, PRIVPKG, SCHEMA
from privpkg.projections import (PROJECTIONS, BackgroundKnowledge,
                                 build_generator_state, run_projections)
from privpkg.provenance import (ALL_LABELS, DOMAINS, EMITTED_BY, SOURCE_PROJECTION,
                                Provenance, record)

EX = "http://example.org/"
S1, S2, PERSON = URIRef(EX + "s1"), URIRef(EX + "s2"), URIRef(EX + "person")
P_TRAVEL, P_SHARED = URIRef(EX + "hasTrip"), RDF.type


def _graphs():
    travel = Graph(); travel.add((PERSON, P_TRAVEL, S1)); travel.add((S1, P_SHARED, URIRef(EX + "Trip")))
    health = Graph(); health.add((S2, P_SHARED, URIRef(EX + "Appt"))); health.add((PERSON, P_SHARED, URIRef(EX + "Persona")))
    return travel, health


def test_record_tags_subjects_and_predicates():
    travel, health = _graphs(); prov = Graph()
    record(prov, "travel", travel); record(prov, "health", health)
    assert set(prov.objects(S1, SOURCE_PROJECTION)) == {Literal("travel", datatype=XSD.string)}
    assert set(prov.objects(PERSON, SOURCE_PROJECTION)) == {Literal("travel", datatype=XSD.string), Literal("health", datatype=XSD.string)}
    assert set(prov.objects(P_TRAVEL, EMITTED_BY)) == {Literal("travel", datatype=XSD.string)}
    assert len(set(prov.objects(P_SHARED, EMITTED_BY))) == 2


def test_attribute_rules():
    travel, health = _graphs(); prov = Graph()
    record(prov, "travel", travel); record(prov, "health", health)
    pv = Provenance(prov)
    assert pv.available
    assert pv.attribute(PERSON, P_TRAVEL) == "travel"      # rule 1: unique predicate
    assert pv.attribute(S2, P_SHARED) == "health"          # rule 2: unique subject
    assert pv.attribute(PERSON, P_SHARED) == "cross_domain"  # rule 3
    assert pv.attribute(URIRef(EX + "nobody"), URIRef(EX + "nothing")) == "unknown"  # rule 4


def test_blank_nodes_are_skipped():
    from rdflib import BNode
    g = Graph(); g.add((BNode(), P_TRAVEL, S1)); prov = Graph()
    record(prov, "travel", g)
    assert not list(prov.subjects(SOURCE_PROJECTION, None))
    assert set(prov.objects(P_TRAVEL, EMITTED_BY)) == {Literal("travel", datatype=XSD.string)}


def test_labels_and_missing_file(tmp_path):
    assert ALL_LABELS[:len(DOMAINS)] == DOMAINS and ALL_LABELS[len(DOMAINS):] == ("core", "cross_domain", "unknown")
    pv = Provenance.load(tmp_path / "source_projection.ttl")
    assert pv.available is False and pv.attribute(S1, P_TRAVEL) == "unknown"


@pytest.fixture(scope="module")
def state_and_kb():
    fac = PersonaFactory(seed=42, locale_config=get_locale("AT"),
                         generation_config=DEFAULT_GEN_CONFIG)
    p = fac.generate_batch(1)[0]
    nar = _build_narrative(p, None, None)
    state = build_generator_state(p, nar, sensor_days=7)
    kb = BackgroundKnowledge(locale_config=p.locale_config,
                             generation_config=p.generation_config)
    return state, kb


def _true_emitters(state, kb):
    """Map (s,p,o) -> set of projection names that really emitted it."""
    truth: dict[tuple, set[str]] = defaultdict(set)
    for name, fn in PROJECTIONS.items():
        res = fn(state, kb)
        for g in (res.observed, res.private):
            for t in g:
                truth[t].add(name)
    return truth


def test_rule_reproduces_emitter(state_and_kb):
    state, kb = state_and_kb
    truth = _true_emitters(state, kb)
    cg, prov = ConjunctiveGraph(), Graph()
    run_projections(state, kb, cg, provenance=prov)
    pv = Provenance(prov)
    wrong, cross, total = [], 0, 0
    for (s, p, o), names in truth.items():
        if isinstance(s, BNode):
            continue
        total += 1
        got = pv.attribute(s, p)
        if got == "cross_domain":
            cross += 1
        elif got not in names:
            wrong.append((str(s)[-40:], str(p)[-30:], got, sorted(names)))
    print(f"cross_domain residue: {cross}/{total}")
    assert wrong == [], wrong[:10]
    # person-level predicates (hasLocationVisit, hasEvent) that two projections emit; 630 of 28,876
    # before the work mail cap removed ~5,700 email triples, the residue itself is unchanged
    assert cross / total < 0.03


def test_sidecar_is_order_independent(state_and_kb):
    state, kb = state_and_kb
    outs = []
    for order in (list(PROJECTIONS), list(reversed(PROJECTIONS))):
        prov = Graph()
        run_projections(state, kb, ConjunctiveGraph(), order=order, provenance=prov)
        outs.append(sorted(prov.serialize(format="nt").splitlines()))
    assert outs[0] == outs[1]


def test_persona_type_triple_is_cross_domain(state_and_kb):
    state, kb = state_and_kb
    cg, prov = ConjunctiveGraph(), Graph()
    run_projections(state, kb, cg, provenance=prov)
    person = next(cg.subjects(RDF.type, LLMP.LLMPersona))
    assert Provenance(prov).attribute(person, RDF.type) == "cross_domain"


def test_run_projections_without_provenance_is_unchanged(state_and_kb):
    state, kb = state_and_kb
    a, b = ConjunctiveGraph(), ConjunctiveGraph()
    run_projections(state, kb, a)
    run_projections(state, kb, b, provenance=Graph())
    assert sorted(a.quads()) == sorted(b.quads())


# ── generate() writes the sidecar ────────────────────────────────────────────
import hashlib

from privpkg.generator.main import generate
from privpkg.provenance import SIDECAR_NAME


def _hash_graphs(out_dir: Path) -> str:
    h = hashlib.sha256()
    for name in ("private_truth.ttl", "observed_pkg.ttl", "background_kg.ttl", "dataset.nq"):
        h.update((out_dir / name).read_bytes())
    return h.hexdigest()


def _gen(out: Path, count=1, **kw):
    generate(out, count=count, seed=21, use_llm_narrative=False, sensor_days=14, **kw)
    return out


def test_sidecar_written_flat_and_per_persona(tmp_path):
    out = _gen(tmp_path / "out", per_persona_dirs=True)
    assert (out / SIDECAR_NAME).is_file()
    persona_dirs = [d for d in out.iterdir() if d.is_dir() and (d / "persona.nq").is_file()]
    assert persona_dirs and all((d / SIDECAR_NAME).is_file() for d in persona_dirs)


def test_sidecar_flat_only_top_level(tmp_path):
    out = _gen(tmp_path / "out")
    assert (out / SIDECAR_NAME).stat().st_size > 0


def _emitters(path: Path) -> set[str]:
    g = Graph(); g.parse(path, format="turtle")
    return {str(o) for o in g.objects(None, EMITTED_BY)}


def test_sidecar_with_two_workers(tmp_path):
    out = _gen(tmp_path / "out", count=2, workers=2, per_persona_dirs=True)
    merged = _emitters(out / SIDECAR_NAME)
    per = [_emitters(d / SIDECAR_NAME) for d in out.iterdir()
           if d.is_dir() and (d / SIDECAR_NAME).is_file()]
    assert len(per) == 2 and merged
    assert merged == set().union(*per)


def test_named_graphs_unchanged_by_sidecar(tmp_path):
    """The four graphs and dataset.nq are deterministic and carry no provenance."""
    out = _gen(tmp_path / "a")
    out2 = _gen(tmp_path / "b")
    assert _hash_graphs(out2) == _hash_graphs(out)
    assert b"emittedBy" not in (out2 / "dataset.nq").read_bytes()


def test_sidecar_covers_every_predicate(tmp_path):
    out = _gen(tmp_path / "out")
    obs = Graph(); obs.parse(out / "observed_pkg.ttl", format="turtle")
    obs.parse(out / "private_truth.ttl", format="turtle")
    pv = Provenance.load(out / SIDECAR_NAME)
    missing = {str(p) for p in obs.predicates() if not pv._by_predicate.get(str(p))}
    assert missing == set()
    for p in (LLMP["hasCommunity"], LLMP["hasLifeEvent"], PRIVPKG["hasEmploymentRole"],
              LLMP["hasResidenceEvent"], PRIVPKG["hasPersonalRelationship"],
              LLMP["hasRelationshipEvent"], SCHEMA["memberOf"], PRIVPKG["hasSickLeave"]):
        local = p.split("#")[-1].split("/")[-1]
        assert (None, p, None) in obs, f"{local} absent from generated data"
        s = next(obs.subjects(p, None))
        assert pv.attribute(s, p) != "unknown", local


def test_social_graph_triples_attribute_to_network(tmp_path):
    from privpkg.namespaces import NAMED_GRAPHS
    out = _gen(tmp_path / "out", count=2, archetype="academic_researcher")  # guarantees an academic_peers pair
    pv = Provenance.load(out / SIDECAR_NAME)
    cg = ConjunctiveGraph()
    cg.parse(str(out / "dataset.nq"), format="nquads")
    obs = cg.get_context(NAMED_GRAPHS["observed_pkg"])
    links = list(obs.triples((None, PRIVPKG.crossPersonaLink, None)))
    assert links, "wire_social_graph added no crossPersonaLink for this seed"
    assert {pv.attribute(s, p) for s, p, _ in links} == {"network"}
    unknown = [t for g in (obs, cg.get_context(NAMED_GRAPHS["private_truth"]))
               for t in g if not isinstance(t[0], BNode)
               and pv.attribute(t[0], t[1]) == "unknown"]
    assert unknown == [], unknown[:5]
    print("crossPersonaLink:", len(links), "network triples:", sum(1 for t in obs if pv.attribute(t[0], t[1]) == "network"))
