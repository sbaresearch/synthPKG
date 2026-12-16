from __future__ import annotations

import random

from rdflib import BNode, Dataset, Graph, Literal, URIRef, RDF

from experiments.eswc.variants import (evidence_records, persona_splits, record_subjects,
                                       remove_observations)
from privpkg.namespaces import NAMED_GRAPHS

D = "https://w3id.org/synthpkg/data/AT_student/"
P = "https://w3id.org/synthpkg/"
S = "https://schema.org/"
FOAF = "http://xmlns.com/foaf/0.1/"
LLMP = "https://w3id.org/llm-persona#"


def _graph(n=40):
    g = Graph()
    persona = URIRef(D + "persona_001")
    g.add((persona, RDF.type, URIRef(LLMP + "LLMPersona")))
    g.add((persona, RDF.type, URIRef(FOAF + "Person")))
    for i in range(n):
        s = URIRef(f"{D}tx_{i}")
        g.add((s, RDF.type, URIRef(P + "Transaction")))
        g.add((s, URIRef(S + "price"), Literal(i)))
        g.add((s, URIRef(S + "customer"), persona))
        g.add((s, URIRef(S + "location"), URIRef(D + "place_0")))
    for i in range(3):
        c = URIRef(f"{D}contact_{i}")
        g.add((c, RDF.type, URIRef(FOAF + "Person")))
        g.add((c, URIRef(FOAF + "name"), Literal(f"c{i}")))
    g.add((URIRef(D + "place_0"), RDF.type, URIRef(S + "Place")))
    g.add((URIRef(D + "merchant_0"), RDF.type, URIRef(P + "Merchant")))
    # blank node owned by tx_0 only, and one shared with tx_1 and tx_2
    own, shared = BNode(), BNode()
    g.add((URIRef(D + "tx_0"), URIRef(S + "address"), own))
    g.add((own, URIRef(S + "streetAddress"), Literal("x")))
    g.add((URIRef(D + "tx_1"), URIRef(S + "geo"), shared))
    g.add((URIRef(D + "tx_2"), URIRef(S + "geo"), shared))
    g.add((shared, URIRef(S + "latitude"), Literal(1.0)))
    return g


def test_splits_deterministic_and_disjoint():
    ids = [f"p{i}" for i in range(50)]
    a = persona_splits(ids)
    assert a == persona_splits(list(reversed(ids)))
    assert set(a) == {"train", "dev", "test"}
    assert sorted(sum(a.values(), [])) == sorted(ids)
    assert len(a["train"]) == 30 and len(a["dev"]) == 10 and len(a["test"]) == 10
    assert not (set(a["train"]) & set(a["test"]))


def test_remove_zero_is_identity():
    g = _graph()
    out = remove_observations(g, 0.0, 1)
    assert set(out) == set(g)


def test_remove_half_removes_about_half_records():
    g = _graph(100)
    recs = record_subjects(g)
    assert len(recs) == 100
    out = remove_observations(g, 0.5, 7)
    gone = [r for r in recs if (r, None, None) not in out]
    assert 40 <= len(gone) <= 60


def test_remaining_records_keep_all_triples():
    g = _graph(100)
    out = remove_observations(g, 0.5, 3)
    for r in record_subjects(g):
        if (r, None, None) in out:
            assert set(out.triples((r, None, None))) == set(g.triples((r, None, None)))
    # unshared blank node of a removed record is gone; shared one survives while a user remains
    assert not any(isinstance(s, BNode) and (s, None, None) in out and not any(out.triples((None, None, s)))
                   for s in out.subjects())


def test_blank_node_closure_removes_only_unreachable():
    g = _graph(3)
    # force removal of tx_0 and tx_1 only (tx_2 still uses shared bnode)
    from experiments.eswc import variants
    out = variants._remove(g, {URIRef(D + "tx_0"), URIRef(D + "tx_1")})
    assert (URIRef(D + "tx_0"), None, None) not in out
    shared = next(o for o in g.objects(URIRef(D + "tx_1"), URIRef(S + "geo")))
    assert (shared, None, None) in out
    own = next(o for o in g.objects(URIRef(D + "tx_0"), URIRef(S + "address")))
    assert (own, None, None) not in out


def test_registry_entities_never_removed():
    g = _graph(60)
    recs = {str(r) for r in record_subjects(g)}
    assert D + "persona_001" not in recs and D + "place_0" not in recs and D + "merchant_0" not in recs
    assert not any("contact_" in r for r in recs)
    out = remove_observations(g, 0.5, 5)
    for s in (URIRef(D + "persona_001"), URIRef(D + "place_0"), URIRef(D + "contact_1")):
        assert set(out.triples((s, None, None))) == set(g.triples((s, None, None)))


def _ds(n=3):
    ds = Dataset(default_union=True)
    g = ds.graph(NAMED_GRAPHS["observed_pkg"])
    for i in range(n):
        g.add((URIRef(f"{D}tx_{i}"), URIRef(S + "price"), Literal(i)))
        g.add((URIRef(f"{D}tx_{i}"), URIRef(S + "customer"), URIRef(D + "persona_001")))
    return ds


def _tx(n):
    return {f"{D}tx_{i}" for i in range(n)}


def test_evidence_records_nonempty_for_nonempty_answer():
    ev = evidence_records(f"SELECT ?t WHERE {{ ?t <{S}price> 1 }}", _ds(), _tx(3))
    assert ev["answer"] == [D + "tx_1"] and ev["evidence_status"] == "ok"
    empty = evidence_records(f"SELECT ?t WHERE {{ ?t <{S}nothing> 1 }}", _ds(), _tx(3))
    assert empty["answer"] == [] and empty["empty_reason"] == "no_rows"


def test_evidence_filters_to_removable_records():
    ev = evidence_records(f"SELECT ?c WHERE {{ <{D}tx_0> <{S}customer> ?c }}", _ds(), _tx(3))
    assert ev["answer"] == [] and ev["empty_reason"] == "only_non_removable_iris"


def test_evidence_aggregate_support_lists_counted_records():
    ev = evidence_records(f"SELECT (COUNT(?t) AS ?n) WHERE {{ ?t <{S}price> ?p }}", _ds(), _tx(3))
    assert ev["answer"] == [] and ev["support"] == sorted(_tx(3))


def test_evidence_top1_support_is_only_the_latest():
    ev = evidence_records(f"SELECT ?p WHERE {{ ?t <{S}price> ?p }} ORDER BY DESC(?p) LIMIT 1", _ds(), _tx(3))
    assert ev["support"] == [D + "tx_2"] and ev["evidence_status"] == "ok"


def test_evidence_query_error_is_recorded():
    ev = evidence_records("SELECT ?x WHERE { ?x <urn:p> ?y FILTER(", _ds(), set())
    assert ev["evidence_status"].startswith("query_error")


def test_removal_nested():
    g = _graph(100)
    recs = record_subjects(g)
    gone = lambda r: {x for x in recs if (x, None, None) not in remove_observations(g, r, 11)}
    assert gone(0.25) < gone(0.5) and len(gone(0.25)) == 25


def test_evidence_ask_support_lists_matching_records():
    ev = evidence_records(f"ASK {{ ?t <{S}price> 2 }}", _ds(), _tx(3))
    assert ev["answer"] == [] and ev["support"] == [D + "tx_2"] and ev["evidence_status"] == "ok"


# ---------- benchmark release ----------
import json  # noqa: E402

import pytest  # noqa: E402

from experiments.eswc import variants as V  # noqa: E402

PROJ = [("finance", "tx"), ("health", "visit"), ("travel", "trip"), ("calendar", "ev")]


def _projection_graph(n_each=3):
    """Observed graph with one record family per projection; link predicates carry emittedBy."""
    g, sp = Graph(), Graph()
    persona = URIRef(D + "persona_001")
    g.add((persona, RDF.type, URIRef(LLMP + "LLMPersona")))
    sp.add((persona, V.SOURCE_PROJECTION, Literal("synthpkg-60")))
    for dom, stem in PROJ:
        link = URIRef(P + f"has_{dom}")
        sp.add((link, V.EMITTED_BY, Literal(dom)))
        for i in range(n_each):
            s = URIRef(f"{D}{stem}_{i}")
            g.add((persona, link, s))
            g.add((s, RDF.type, URIRef(P + dom.capitalize())))
            g.add((s, URIRef(S + "name"), Literal(f"{stem}{i}")))
            sp.add((s, V.SOURCE_PROJECTION, Literal(dom)))
    b = BNode()
    g.add((URIRef(D + "tx_0"), URIRef(S + "address"), b))
    g.add((b, URIRef(S + "streetAddress"), Literal("x")))
    return g, sp


def test_domain_subset_only_contains_domain_predicates():
    g, sp = _projection_graph()
    subj, pred = V.projection_maps(sp)
    sub = V.domain_subset(g, subj, pred, ("finance", "travel"))
    dom = {"finance", "travel"}
    assert len(sub) > 0
    for s, p, o in sub:
        if isinstance(s, BNode):                       # closure of a kept record
            continue
        assert subj.get(str(s), set()) & dom or pred.get(str(p), set()) & dom, (s, p, o)
    assert (URIRef(D + "tx_0"), URIRef(S + "address"), None) in sub
    assert any(isinstance(s, BNode) for s in sub.subjects())          # closure keeps the owned bnode
    assert not any(str(s).startswith((D + "visit", D + "ev")) for s in sub.subjects())
    assert not any(str(o).startswith((D + "visit", D + "ev")) for o in sub.objects())
    # every domain-subset question evidence is derived from projection tags
    assert V.evidence_domains({"answer": [D + "tx_1"], "support": [D + "trip_0"]}, subj, set()) == ["finance", "travel"]
    assert V.touches_both(["finance", "travel", "synthpkg-60"], ("finance", "travel"))
    assert not V.touches_both(["finance"], ("finance", "travel"))


@pytest.mark.parametrize("rate", [0.25, 0.5])
def test_incomplete_variant_removes_expected_fraction(rate):
    g = _graph(400)
    recs = record_subjects(g)
    out = remove_observations(g, rate, 11)
    gone = [r for r in recs if (r, None, None) not in out]
    assert abs(len(gone) / len(recs) - rate) <= 0.02


def test_splits_cover_all_personas_once():
    keys = [f"G{i % 12}/persona_{i // 12:03d}" for i in range(60)]
    sp = persona_splits(keys)
    flat = sum(sp.values(), [])
    assert sorted(flat) == sorted(keys) and len(flat) == len(set(flat))
    assert [len(sp[k]) for k in ("train", "dev", "test")] == [36, 12, 12]


def _touch_collection(root, cid, groups):
    for g in groups:
        d = root / cid / g / "persona_001"
        d.mkdir(parents=True)
        (d / "persona.nq").write_text("")


def test_persona_keys_and_splits_shared_between_core_and_alias(tmp_path):
    groups = [f"G{i}" for i in range(10)]
    _touch_collection(tmp_path, "synthpkg-60", groups)
    _touch_collection(tmp_path, "synthpkg-60-alias", groups)
    assert V.persona_key(tmp_path / "synthpkg-60" / "G3" / "persona_001") == "G3/persona_001" == \
        V.persona_key(tmp_path / "synthpkg-60-alias" / "G3" / "persona_001")
    for which in ("test", "dev", "all"):
        a = [V.persona_key(d) for d in V.select_persona_dirs(tmp_path, "synthpkg-60", which)]
        b = [V.persona_key(d) for d in V.select_persona_dirs(tmp_path, "synthpkg-60-alias", which)]
        assert a == b and a
    sets = [{V.persona_key(d) for d in V.select_persona_dirs(tmp_path, "synthpkg-60", w)} for w in ("test", "dev")]
    assert not sets[0] & sets[1]
    with pytest.raises(ValueError):
        V.select_persona_dirs(tmp_path, "synthpkg-60", "validation")


def test_released_er_variant_equals_on_the_fly_removal(tmp_path):
    """er_gold/<key>/observed_pkg.rNNN.ttl (built) and load_er_instance's on-the-fly removal agree."""
    from experiments.eswc.er_benchmark import load_er_instance, persona_seed
    from tests.eswc.test_er_benchmark import _write_persona
    for cid in ("synthpkg-60", "synthpkg-60-alias"):
        d = _write_persona(tmp_path / "c" / cid / "G_a" / "persona_001")
        (d / "persona.nq").write_text("")
    core, alias = tmp_path / "c" / "synthpkg-60" / "G_a" / "persona_001", tmp_path / "c" / "synthpkg-60-alias" / "G_a" / "persona_001"
    (alias / "source_projection.ttl").write_text("")
    (core / "source_projection.ttl").write_text("")
    out = tmp_path / "bench"
    V.write_variants(core, out, alias)
    gold = json.loads((out / "er_gold" / "G_a" / "persona_001" / "gold.json").read_text())
    assert gold and all(a.rsplit("__", 1)[0] == g or a == g for a, g in gold.items())
    for rate in V.RATES:
        built = load_er_instance(out / "er_gold" / "G_a" / "persona_001", rate)
        fly = load_er_instance(alias, rate, persona_seed(alias))
        assert built.aliases == fly.aliases and built.labels == fly.labels and built.gold == fly.gold
    assert (out / "incomplete" / "0" / "G_a" / "persona_001" / "observed_pkg.ttl").is_file()
    assert (out / "incomplete" / "50" / "G_a" / "persona_001" / "removed.json").is_file()
    assert (out / "domains" / "finance-health" / "G_a" / "persona_001" / "observed_pkg.ttl").is_file()


def test_persona_iri_never_contributes_a_projection():
    """The persona node is bound by every query and tagged by many projections; identity nodes never count."""
    g, sp = _projection_graph()
    for dom in ("health", "calendar", "communication"):
        sp.add((URIRef(D + "persona_001"), V.SOURCE_PROJECTION, Literal(dom)))
    c = URIRef(D + "contact_1")
    g.add((c, RDF.type, URIRef(FOAF + "Person")))
    sp.add((c, V.SOURCE_PROJECTION, Literal("contacts")))
    subj, _ = V.projection_maps(sp)
    identity = V.identity_nodes(g)
    assert D + "persona_001" in identity and str(c) in identity and D + "tx_1" not in identity
    ev = {"answer": [D + "persona_001", str(c)], "support": [D + "persona_001", D + "tx_1"]}
    assert V.evidence_domains(ev, subj, identity) == ["finance"]
    assert V.evidence_domains({"answer": [], "support": [D + "persona_001"]}, subj, identity) == []


def test_keys_chunks_merge_summaries_instead_of_overwriting(tmp_path):
    import json
    from experiments.eswc import variants as v
    label = next(iter(v.DOMAIN_COMBOS))
    cross = lambda k: {lb: ({k: ["q1"]} if lb == label else {}) for lb in v.DOMAIN_COMBOS}
    v.write_summaries(tmp_path, {"g/p1": {"n": 1}}, cross("g/p1"), False, partial=True)
    v.write_summaries(tmp_path, {"g/p2": {"n": 2}}, cross("g/p2"), False, partial=True)
    stats = json.loads((tmp_path / "stats.json").read_text())
    assert set(stats["personas"]) == {"g/p1", "g/p2"} and stats["cross_domain_questions"][label] == 2
    assert set(json.loads((tmp_path / "domains" / label / "questions.json").read_text())) == {"g/p1", "g/p2"}
    v.write_summaries(tmp_path, {"g/p3": {"n": 3}}, cross("g/p3"), False, partial=False)  # a full run replaces
    assert set(json.loads((tmp_path / "stats.json").read_text())["personas"]) == {"g/p3"}


def test_benchmark_refuses_an_incomplete_alias_collection(tmp_path):
    """A persona missing from synthpkg-60-alias (e.g. while it is being rebuilt) would lose its ER gold silently."""
    _touch_collection(tmp_path, "synthpkg-60", ["G1", "G2"])
    _touch_collection(tmp_path, "synthpkg-60-alias", ["G1"])
    with pytest.raises(FileNotFoundError, match="G2/persona_001"):
        V.build_benchmark(tmp_path, tmp_path / "out")
