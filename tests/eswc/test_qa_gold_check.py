"""Independent gold verification gate: a question is kept only if its stored gold query and its
independently written alt query return the same answer on the persona's graph."""
from rdflib import RDF, XSD, Dataset, Literal, URIRef

from experiments.eswc import qa_gold_check as qgc
from privpkg.generator.qa_alt_queries_blind import ALT_BY_ID
from privpkg.generator import qa_benchmark as qb

D = "https://w3id.org/synthpkg/data/AT_student/"
P = URIRef(D + "persona_001")
SCH = "https://schema.org/"
PFX = "PREFIX schema: <https://schema.org/>\n"


def _ds() -> Dataset:
    ds = Dataset(default_union=True)
    g = ds.graph(URIRef("https://w3id.org/synthpkg/graph/observed_pkg"))
    for i, name in enumerate(["Ann", "Bob", "Cy"]):
        c = URIRef(f"{D}c{i}")
        g.add((P, URIRef(SCH + "knows"), c))
        g.add((c, URIRef(SCH + "name"), Literal(name)))
    return ds


def _q(gold: str, alt: str | None, **kw) -> dict:
    return {"qid": "persona_001_qa_0", "persona_iri": str(P), "gold_query": PFX + gold,
            "alt_query": None if alt is None else PFX + alt, **kw}


NAMES = "SELECT ?n WHERE { <PERSON> schema:knows ?c . ?c schema:name ?n %s }"


def test_agreeing_question_kept():
    q = _q(NAMES.replace("<PERSON>", f"<{P}>") % "", NAMES % "")
    res = qgc.check_gold(q, _ds())
    assert res.agree and res.reason == "agree" and len(res.gold_rows) == 3
    kept, dropped = qgc.filter_agreeing([q], _ds())
    assert kept == [q] and dropped == []


def test_disagreeing_question_dropped():
    q = _q(NAMES.replace("<PERSON>", f"<{P}>") % "", NAMES % "FILTER(?n != 'Cy')")
    res = qgc.check_gold(q, _ds())
    assert not res.agree and "differ" in res.reason
    assert len(res.gold_rows) == 3 and len(res.alt_rows) == 2
    kept, dropped = qgc.filter_agreeing([q], _ds())
    assert kept == [] and [d["qid"] for d in dropped] == ["persona_001_qa_0"]


def test_unordered_rows_compare_equal():
    asc = "SELECT ?n WHERE { <%s> schema:knows ?c . ?c schema:name ?n } ORDER BY ?n" % P
    desc = "SELECT ?n WHERE { <PERSON> schema:knows ?c . ?c schema:name ?n } ORDER BY DESC(?n)"
    res = qgc.check_gold(_q(asc, desc), _ds())
    assert res.agree and len(res.gold_rows) == 3


def test_missing_or_broken_alt_drops():
    gold = NAMES.replace("<PERSON>", f"<{P}>") % ""
    assert not qgc.check_gold(_q(gold, None), _ds()).agree
    broken = qgc.check_gold(_q(gold, "SELECT WHERE {"), _ds())
    assert not broken.agree and "alt_query error" in broken.reason


def test_every_template_has_an_alt_query():
    """Each question template (single-domain, cross-domain, background, negative yes/no, behaviour) is
    covered, none orphaned."""
    ids = {f"t{i:02d}" for i in range(len(qb.all_templates()))} | set(qb.PARAM_OF)
    assert ids | {"behaviour_why", "behaviour_which"} == set(ALT_BY_ID)


def test_alt_lookup_binds_template_and_behaviour_argument():
    sparql = qgc.alt_query_for("t15", "How many contacts does Ann Example have?")
    assert sparql is not None and "<PERSON>" in sparql and sparql.startswith("PREFIX")
    why = qgc.alt_query_for("behaviour_why", "Why does Ann go to Billa?" + qb.WHY_NOTE)
    assert why is not None and '"Billa"' in why and "{arg}" not in why
    which = qgc.alt_query_for("behaviour_which", 'Which activities of Ann are explained by "a \"x\" b"?')
    assert which is not None and "{arg}" not in which
    assert qgc.alt_query_for("behaviour_never", "Which of Ann's rules rules out x?") is None
    assert qgc.alt_query_for("behaviour_why", "Why not?") is None


def _template(nl_start: str):
    return next(t for t in qb.all_templates() if t[1].startswith(nl_start))


def test_honorific_contact_is_matched_by_first_name():
    """Regression: 'Dr. Anna Berg' has first name Anna (the old gold took 'Dr.' and matched nothing)."""
    ds = Dataset(default_union=True)
    g = ds.graph(URIRef("https://w3id.org/synthpkg/graph/observed_pkg"))
    c, e = URIRef(D + "c1"), URIRef(D + "e1")
    g.add((P, URIRef(SCH + "knows"), c))
    g.add((c, URIRef("http://xmlns.com/foaf/0.1/name"), Literal("Dr. Anna Berg")))
    g.add((e, URIRef(SCH + "attendee"), P))
    g.add((P, URIRef("https://w3id.org/synthpkg/hasEvent"), e))
    g.add((e, URIRef("https://w3id.org/synthpkg/eventCategory"), Literal("work", datatype=XSD.string)))
    g.add((e, URIRef(SCH + "name"), Literal("Lunch with Anna")))
    _dom, nl, sparql, _ = _template("Which of {name}'s contacts are named in the title of a work meeting")
    q = {"qid": "persona_001_qa_31", "persona_iri": str(P),
         "gold_query": qb._SPARQL_PREFIXES + sparql.format(pid=P, name="X"),
         "alt_query": qgc.alt_query_for("t31", nl.format(name="X"))}
    res = qgc.check_gold(q, ds)
    assert res.agree and len(res.gold_rows) == 1, res.reason


def test_abbreviated_first_name_is_matched_whole():
    """Regression (task 28e): 'Hans-J. Kranz' is named in 'Re: Hans-J. — notes' (the gold regex had a word
    boundary after the dot and found nothing); 'Hans-Jx' does not name him (the dot is no wildcard)."""
    ds = Dataset(default_union=True)
    g = ds.graph(URIRef("https://w3id.org/synthpkg/graph/observed_pkg"))
    c = URIRef(D + "c1")
    g.add((P, URIRef(SCH + "knows"), c))
    g.add((c, URIRef("http://xmlns.com/foaf/0.1/name"), Literal("Hans-J. Kranz")))
    _dom, nl, sparql, _ = _template("Which of {name}'s contacts are mentioned by name in an email subject")
    for i, (subject, named) in enumerate((("Re: Hans-J. — notes", True), ("Hans-Jx call", False))):
        t = URIRef(f"{D}t{i}")
        g.add((P, URIRef("https://w3id.org/synthpkg/hasEmailThread"), t))
        g.add((t, URIRef(SCH + "name"), Literal(subject)))
        q = {"qid": "persona_001_qa_30", "persona_iri": str(P),
             "gold_query": qb._SPARQL_PREFIXES + sparql.format(pid=P, name="X"),
             "alt_query": qgc.alt_query_for("t30", nl.format(name="X"))}
        res = qgc.check_gold(q, ds)
        if named:
            assert res.agree and len(res.gold_rows) == 1, (subject, res.reason)
        else:
            assert res.gold_rows == [] and res.alt_rows == [], subject
        g.remove((P, None, t))


# ---- both-empty loophole, timeouts, release export ------------------------------------------------

def test_both_empty_agreement_is_not_verification():
    empty = "SELECT ?n WHERE { <PERSON> schema:nothing ?n }"
    gold = empty.replace("<PERSON>", f"<{P}>")
    res = qgc.check_gold(_q(gold, empty), _ds())
    assert not res.agree and res.result_kind == "both_empty" and "both_empty" in res.reason


def test_both_empty_allowed_only_for_marked_template():
    empty = "SELECT ?n WHERE { <PERSON> schema:nothing ?n }"
    gold = empty.replace("<PERSON>", f"<{P}>")
    ok = qgc.check_gold(_q(gold, empty, may_be_empty="a persona may lack it"), _ds())
    assert ok.agree and ok.result_kind == "both_empty"
    assert all(qb.MAY_BE_EMPTY.values())   # every exemption carries a justification


def test_false_and_zero_answers_still_verify():
    res = qgc.check_gold(_q("ASK { <%s> schema:nothing ?n }" % P, "ASK { <PERSON> schema:nothing ?n }"), _ds())
    assert res.agree and res.result_kind == "boolean"
    cnt = qgc.check_gold(_q("SELECT (COUNT(?x) AS ?n) WHERE { <%s> schema:nothing ?x }" % P,
                            "SELECT (COUNT(?y) AS ?n) WHERE { <PERSON> schema:nothing ?y }"), _ds())
    assert cnt.agree


HEAVY = "SELECT (COUNT(*) AS ?n) WHERE { ?a ?p1 ?x . ?b ?p2 ?y . ?c ?p3 ?z . ?d ?p4 ?w }"


def _heavy_ds() -> Dataset:
    ds = _ds()
    g = ds.graph(URIRef("https://w3id.org/synthpkg/graph/observed_pkg"))
    for i in range(40):
        g.add((URIRef(f"{D}n{i}"), URIRef(SCH + "knows"), URIRef(f"{D}n{i + 1}")))
    return ds


def test_timeout_is_reported_not_silent(monkeypatch):
    monkeypatch.setattr(qgc, "GATE_TIMEOUT_S", 1)
    res = qgc.check_gold(_q(HEAVY, NAMES % ""), _heavy_ds())
    assert not res.agree and res.timed_out and "timeout" in res.reason
    recs = qgc.verify_questions([_q(HEAVY, NAMES % "")], _heavy_ds())
    assert recs[0]["timed_out"] and not recs[0]["verified"]


def test_report_lists_timeouts_with_persona_and_qid(tmp_path, monkeypatch):
    monkeypatch.setattr(qgc, "GATE_TIMEOUT_S", 1)
    ds = _heavy_ds()
    ann = ds.graph(URIRef("https://w3id.org/synthpkg/graph/benchmark_annotations"))
    q = URIRef(f"{D}persona_001_qa_15")
    prv = "https://w3id.org/synthpkg/"
    ann.add((q, RDF.type, URIRef(prv + "BenchmarkQuestion")))
    ann.add((q, URIRef(prv + "nlQuestion"), Literal("How many contacts does Ann Example have?")))
    ann.add((q, URIRef(prv + "sparqlQuery"), Literal(HEAVY)))
    ann.add((q, URIRef(prv + "domain"), Literal("contacts")))
    ann.add((q, URIRef(prv + "answerType"), Literal("integer")))
    f = tmp_path / "persona.nq"
    ds.serialize(f, format="nquads")
    res = qgc.report([f])
    assert res["n_timeouts"] == 1 and res["timeouts"][0]["qid"] == "persona_001_qa_15"
    assert res["timeouts"][0]["persona"] == str(f) and res["n_kept"] == 0


def test_export_persona_carries_only_verified_questions():
    ds = _ds()
    ann = ds.graph(URIRef("https://w3id.org/synthpkg/graph/benchmark_annotations"))
    prv = "https://w3id.org/synthpkg/"

    def add(i, nl, sparql, dom):
        q = URIRef(f"{D}persona_001_qa_{i}")
        ann.add((q, RDF.type, URIRef(prv + "BenchmarkQuestion")))
        ann.add((q, URIRef(prv + "nlQuestion"), Literal(nl)))
        ann.add((q, URIRef(prv + "sparqlQuery"), Literal(sparql)))
        ann.add((q, URIRef(prv + "domain"), Literal(dom)))
        ann.add((q, URIRef(prv + "answerType"), Literal("integer")))
    cnt = "SELECT (COUNT(DISTINCT ?c) AS ?n) WHERE { <%s> <%sknows> ?c }" % (P, SCH)
    add(15, "How many contacts does Ann Example have?", cnt, "contacts")          # agrees
    add(19, "How many of Ann Example's contacts have the role 'colleague'?", cnt, "contacts")  # gold wrong
    add(2, "Unknown wording", cnt, "health")                                       # no alt
    recs, ann_out, summary = qgc.export_persona(ds)
    assert [r["qid"] for r in recs] == ["persona_001_qa_15"]
    r = recs[0]
    assert r["verified"] is True and r["result_kind"] == "single_row" and r["template_id"] == "t15"
    assert r["gold_query"] == cnt and "<PERSON>" in r["alt_query"]
    nodes = {str(s) for s in ann_out.subjects()}
    assert nodes == {f"{D}persona_001_qa_15"}
    assert summary["asked"] == 3 and summary["kept"] == 1
    assert {d["qid"] for d in summary["dropped"]} == {"persona_001_qa_19", "persona_001_qa_2"}


def test_dropped_templates_never_verify():
    """t08/t17 are trivially False on all Core data, t36 empty on 57/60, behaviour_never unverifiable."""
    assert {"t08", "t17", "t32", "t36", "behaviour_never"} <= set(qb.DROPPED_TEMPLATES)
    q = _q("ASK { <%s> schema:nothing ?n }" % P, "ASK { <PERSON> schema:nothing ?n }", template_id="t08")
    res = qgc.check_gold(q, _ds())
    assert not res.agree and res.result_kind == "dropped" and "template dropped" in res.reason


def test_titled_names_use_the_stated_title_list():
    """'Frau Anna Berg' has first name Anna (German title without a dot is in the stated list)."""
    for t in ("Frau", "Herr", "Mme", "Univ.Prof.", "Dipl.-Ing."):
        assert t.rstrip(".").split(".")[0] in qb.FIRST_NAME_NOTE


def test_report_reads_the_group_background_graph():
    """t45-t48 join the persona's medication to the background graph; the batch report must load it
    (the release gate does), otherwise these released questions are reported as dropped."""
    from pathlib import Path
    persona = Path(__file__).resolve().parents[2] / "collections" / "synthpkg-2" / "AT_student" / "persona_001"
    r = qgc.report([persona], only={"t45", "t46", "t47", "t48"})
    assert r["n_asked"] > 0
    assert r["n_kept"] == r["n_asked"]
