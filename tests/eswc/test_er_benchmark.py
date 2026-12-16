"""E-ER: cross-domain entity resolution benchmark (metrics, resolvers, loader, CLI)."""
from __future__ import annotations

import json

import pytest
from rdflib import RDF, Graph, Literal, URIRef

from experiments.eswc import er_resolvers as R
from experiments.eswc.er_benchmark import (_views, bcubed, build_instance, load_er_instance, pairwise_prf, strip_alias,
                                           verify_gold)
from experiments.eswc.er_resolvers import ERInstance

DATA = "https://w3id.org/synthpkg/data/AT_student/"
FOAF = "http://xmlns.com/foaf/0.1/"
SCHEMA = "https://schema.org/"
PRIV = "https://w3id.org/synthpkg/"


def u(x):
    return URIRef(DATA + x)


def toy_instance():
    """Registry contacts c1 'Miriam Hofer', c2 'Nadia Windisch'; aliases of c1 in two domains."""
    c1, c2 = u("p_contact_1"), u("p_contact_2")
    a1, a2, a3 = u("p_contact_1__cal"), u("p_contact_1__comm"), u("p_contact_2__comm")
    labels = {c1: ["Miriam Hofer"], c2: ["Nadia Windisch"], a2: ["Miriam  Hofer"], a3: ["nadia windisch"]}
    context = {a1: [("attendee", "Lunch with Miriam Hofer", "Event")], a2: [], a3: [], c1: [], c2: []}
    gold = {c1: c1, c2: c2, a1: c1, a2: c1, a3: c2}
    return ERInstance(aliases=[c1, c2, a1, a2, a3], labels=labels, context=context, gold=gold)


def test_pairwise_toy_known_values():
    gold = {"a": 1, "b": 1, "c": 2, "d": 2}
    pred = {"a": 1, "b": 1, "c": 1, "d": 2}
    p, r, f = pairwise_prf(pred, gold)
    assert (p, r) == (pytest.approx(1 / 3), pytest.approx(1 / 2))
    assert f == pytest.approx(0.4)


def test_bcubed_toy_known_values():
    gold = {"a": 1, "b": 1, "c": 2, "d": 2}
    pred = {"a": 1, "b": 1, "c": 1, "d": 2}
    p, r, f = bcubed(pred, gold)
    assert p == pytest.approx(2 / 3) and r == pytest.approx(0.75)
    assert f == pytest.approx(2 * (2 / 3) * 0.75 / (2 / 3 + 0.75))


def test_metrics_perfect_and_singletons():
    gold = {"a": 1, "b": 1, "c": 2}
    assert pairwise_prf(gold, gold) == (1.0, 1.0, 1.0)
    assert bcubed(gold, gold) == (1.0, 1.0, 1.0)
    single = {"a": 0, "b": 1, "c": 2}
    assert pairwise_prf(single, gold)[1] == 0.0
    assert bcubed(single, gold)[0] == 1.0


def test_exact_label_on_toy():
    inst = toy_instance()
    c1, c2, a1, a2, a3 = inst.aliases
    out = R.exact_label(inst, use_context=False)
    assert out[c1] == out[a2] and out[c2] == out[a3] and out[c1] != out[c2]
    assert out[a1] not in (out[c1], out[c2])          # unlabelled alias stays singleton without context
    ctx = R.exact_label(inst, use_context=True)
    assert ctx[a1] == ctx[c1]                          # name found in neighbour label


def test_fuzzy_label_threshold():
    inst = toy_instance()
    c1 = inst.aliases[0]
    inst.labels[inst.aliases[3]] = ["Miriam Hofer."]    # typo-level difference
    out = R.fuzzy_label(inst, use_context=False)
    assert out[c1] == out[inst.aliases[3]]


def test_tfidf_resolver_groups_similar_names():
    inst = toy_instance()
    c1, c2, a1, a2, a3 = inst.aliases
    out = R.tfidf(inst, use_context=False)
    assert out[c1] == out[a2] and out[c2] == out[a3] and out[c1] != out[c2]
    assert R.TFIDF_METHOD


def _fake(text, calls=None):
    def complete(spec, prompt, max_tokens, **kw):
        if calls is not None:
            calls.append(prompt)
        return R.Completion(text=text, input_tokens=100, output_tokens=20, model="m",
                            finish_reason="stop", usage={})
    return complete


def test_llm_unparseable_output_yields_singletons_and_counts_failure(monkeypatch):
    monkeypatch.setattr(R, "complete", _fake("sorry, I cannot do that"))
    inst = toy_instance()
    res = R.LLMResolver(backoff=0)
    out = res(inst, use_context=True)
    assert len(set(out.values())) == len(inst.aliases)
    assert res.parse_failures == 1 and res.calls == 1 and res.tokens_in == 300 and res.retries == 2   # 3 attempts, all billed


def test_llm_parses_clusters_and_hides_iris(monkeypatch):
    calls = []
    inst = toy_instance()
    # reply with ids by reading the prompt: cluster the two 'Miriam' entries
    def complete(spec, prompt, max_tokens, **kw):
        calls.append(prompt)
        ids = [line.split(" |")[0] for line in prompt.splitlines() if line.startswith("e") and "Hofer" in line]
        return R.Completion(text="```json\n" + json.dumps({"clusters": [ids]}) + "\n```",
                            input_tokens=5, output_tokens=5, model="m", finish_reason="stop", usage={})
    monkeypatch.setattr(R, "complete", complete)
    res = R.LLMResolver()
    out = res(inst, use_context=True)
    c1, c2, a1, a2, a3 = inst.aliases
    assert out[c1] == out[a2] and out[c2] != out[c1] and res.parse_failures == 0
    assert "__cal" not in calls[0] and "w3id.org/synthpkg" not in calls[0]


def _write_persona(root, with_registry=True):
    g = Graph()
    c1 = u("p_contact_1")
    al = u("p_contact_1__comm")
    call = u("p_call_1")
    g.add((c1, RDF.type, URIRef(FOAF + "Person")))
    g.add((c1, URIRef(FOAF + "name"), Literal("Miriam Hofer")))
    g.add((al, RDF.type, URIRef(FOAF + "Person")))
    g.add((u("persona"), RDF.type, URIRef("https://w3id.org/llm-persona#LLMPersona")))
    g.add((call, RDF.type, URIRef(PRIV + "CallEvent")))
    g.add((call, URIRef(PRIV + "callWith"), al))
    g.add((call, URIRef(PRIV + "contactName"), Literal("Miriam Hofer")))
    root.mkdir(parents=True)
    g.serialize(root / "observed_pkg.ttl", format="turtle")
    return root


def test_load_er_instance_gold_and_context(tmp_path):
    d = _write_persona(tmp_path / "all" / "AT_x" / "persona_001")
    inst = load_er_instance(d, 0.0)
    c1, al = u("p_contact_1"), u("p_contact_1__comm")
    assert set(inst.aliases) == {c1, al}                      # persona excluded
    assert inst.gold[al] == c1 and inst.gold[c1] == c1
    assert inst.labels[al] == ["Miriam Hofer"]                # contactName of the linking call
    assert any(p == "callWith" for p, _, _ in inst.context[al])
    assert strip_alias(al) == c1


def test_load_er_instance_removal_variant_keeps_aliases(tmp_path):
    d = _write_persona(tmp_path / "all" / "AT_x" / "persona_001")
    inst = load_er_instance(d, 0.5, seed=1)
    assert len(inst.aliases) == 2


def test_verify_gold_agreement(tmp_path):
    ann = "https://w3id.org/synthpkg/graph/benchmark_annotations"
    men = f"<{PRIV}mentionsEntity>"
    (tmp_path / "noid").mkdir(); (tmp_path / "c1").mkdir()
    (tmp_path / "noid" / "persona.nq").write_text(
        f"<{DATA}m1> {men} <{DATA}c1__cal> <{ann}> .\n<{DATA}m2> {men} <{DATA}c2__life> <{ann}> .\n")
    (tmp_path / "c1" / "persona.nq").write_text(
        f"<{DATA}m1> {men} <{DATA}c1> <{ann}> .\n<{DATA}m2> {men} <{DATA}c3> <{ann}> .\n")
    res = verify_gold(tmp_path / "noid", tmp_path / "c1")
    assert res == {"mentions": 2, "agree": 1}


def test_cli_writes_json_and_table(tmp_path, monkeypatch):
    from experiments.eswc import er_benchmark as B
    d = _write_persona(tmp_path / "all" / "AT_x" / "persona_001")
    out, tex = tmp_path / "r.json", tmp_path / "er.tex"
    B.main(["--persona-dirs", str(d), "--out", str(out), "--table", str(tex), "--resolvers", "exact_label,fuzzy_label",
            "--rates", "0,0.5"])
    res = json.loads(out.read_text())
    assert {r["resolver"] for r in res["rows"]} == {"exact_label", "fuzzy_label"}
    assert len(res["rows"]) == 2 * 2 * 2
    assert "\\begin{tabular}" in tex.read_text()


def test_llm_transport_error_counts_and_yields_singletons(monkeypatch):
    def boom(*a, **k):
        raise TimeoutError("read timed out")
    monkeypatch.setattr(R, "complete", boom)
    inst = toy_instance()
    res = R.LLMResolver(backoff=0)
    out = res(inst, use_context=False)
    assert len(set(out.values())) == len(inst.aliases)
    assert res.llm_errors == 1 and res.parse_failures == 0 and res.calls == 1 and res.retries == 2


def test_llm_missing_credential_still_fails_fast(monkeypatch):
    def nokey(*a, **k):
        raise ValueError("missing credential: AZURE_API_KEY")
    monkeypatch.setattr(R, "complete", nokey)
    with pytest.raises(ValueError):
        R.LLMResolver()(toy_instance(), use_context=False)


def test_views_alias_only_excludes_registry_singletons():
    inst = toy_instance()
    c1, c2, a1, a2, a3 = inst.aliases
    pred = {a: i for i, a in enumerate(inst.aliases)}            # all singletons
    v = _views(pred, inst)
    assert v["all"]["bcubed"][0] == 1.0                           # singletons are pure
    assert v["alias_only"]["pairwise"][1] == 0.0                  # a1,a2 share gold c1, never joined
    assert v["n_singleton_gold"] == 1                             # a3's gold has no other alias


def test_removing_only_naming_record_leaves_alias_unlabelled(tmp_path):
    from experiments.eswc.variants import _remove
    d = _write_persona(tmp_path / "all" / "AT_x" / "persona_001")
    g = Graph()
    g.parse(str(d / "observed_pkg.ttl"), format="turtle")
    al = u("p_contact_1__comm")
    assert build_instance(g).labels[al] == ["Miriam Hofer"]
    gone = build_instance(_remove(g, {u("p_call_1")}))
    assert gone.labels[al] == [] and gone.context[al] == [] and al in gone.gold


def test_exclusion_fails_fast_and_is_recorded(tmp_path):
    from experiments.eswc import er_benchmark as B
    d = _write_persona(tmp_path / "all" / "AT_x" / "persona_001")
    args = ["--persona-dirs", str(d), "--out", str(tmp_path / "r.json"), "--resolvers", "exact_label", "--rates", "0"]
    with pytest.raises(SystemExit):
        B.main(args + ["--exclude", "AT_x/persona_001"])
    res = B.main(args)                                          # default: nothing excluded
    assert res["meta"]["excluded_personas"] == []
    assert B.load_excluded(None) == [] and B.load_excluded("pilot") == json.loads(B.PILOT_FILE.read_text())["personas"]


def _alias_collection(root, groups=("G_a", "G_b", "G_c", "G_d", "G_e")):
    for g in groups:
        d = _write_persona(root / "synthpkg-60-alias" / g / "persona_001")
        (d / "persona.nq").write_text("")
    return root


def test_evaluator_default_is_all_personas(tmp_path):
    from experiments.eswc import er_benchmark as B
    assert B.build_parser().parse_args(["--out", "x"]).personas == "all"
    root = _alias_collection(tmp_path)
    res = B.main(["--collections", str(root), "--out", str(tmp_path / "r.json"), "--resolvers", "exact_label", "--rates", "0"])
    assert len(res["meta"]["personas"]) == 5 and res["meta"]["persona_set"] == "all"
    test = B.main(["--collections", str(root), "--personas", "test", "--out", str(tmp_path / "t.json"),
                   "--resolvers", "exact_label", "--rates", "0"])
    assert 0 < len(test["meta"]["personas"]) < 5


def test_alias_anchored_scores_alias_to_contact_link():
    inst = toy_instance()
    c1, c2, a1, a2, a3 = inst.aliases
    perfect = {c1: 0, a1: 0, a2: 0, c2: 1, a3: 1}
    assert _views(perfect, inst)["alias_anchored"]["pairwise"] == (1.0, 1.0, 1.0)
    # one alias a2 and its registry contact c1 only: a2 linked to c1 is recall 1 anchored, 0 alias_only
    toy = ERInstance(aliases=[c1, a2], labels={}, context={}, gold={c1: c1, a2: c1})
    v = _views({c1: 0, a2: 0}, toy)
    assert v["alias_anchored"]["pairwise"] == (1.0, 1.0, 1.0)
    # two aliases of c1, only a2-c1 linked: gold anchored pairs c1a2,c1a3,a2a3 -> recall 1/3; alias_only recall 0
    toy2 = ERInstance(aliases=[c1, a2, a3], labels={}, context={}, gold={c1: c1, a2: c1, a3: c1})
    v = _views({c1: 0, a2: 0, a3: 1}, toy2)
    assert v["alias_anchored"]["pairwise"][1] == pytest.approx(1 / 3)
    assert v["alias_only"]["pairwise"][1] == 0.0
    # B-cubed over alias items only: a2's cluster {c1,a2} vs gold {c1,a2,a3}
    assert v["alias_anchored"]["bcubed"][0] == pytest.approx((1.0 + 1.0) / 2)


def test_llm_transient_error_is_retried_and_not_counted(monkeypatch):
    inst = toy_instance()
    calls = {"n": 0}
    ok = _fake('{"clusters": [["e1", "e2"]]}')

    def flaky(*a, **k):
        calls["n"] += 1
        if calls["n"] < 3:
            raise TimeoutError("read timed out")
        return ok(*a, **k)
    monkeypatch.setattr(R, "complete", flaky)
    res = R.LLMResolver(backoff=0)
    res(inst, use_context=False)
    assert calls["n"] == 3 and res.llm_errors == 0 and res.retries == 2 and res.calls == 1


def test_llm_unparseable_then_valid_is_retried(monkeypatch):
    texts = iter(["garbage", '{"clusters": [["e1", "e2"]]}'])
    monkeypatch.setattr(R, "complete", lambda *a, **k: _fake(next(texts))(*a, **k))
    res = R.LLMResolver(backoff=0)
    res(toy_instance(), use_context=False)
    assert res.parse_failures == 0 and res.retries == 1 and res.calls == 1
