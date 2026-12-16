"""Coherence audit: narrative vs structured checks, temporal and household checks, diversity."""
from __future__ import annotations

import json

from experiments.eswc import coherence_audit as ca

CITIES = {"AT": {"Graz", "Vienna", "Salzburg", "Sankt Pölten"}}


def persona(**kw):
    p = {"dir": "/c/AT_student/persona_001", "group": "AT_student", "locale": "AT", "name": "Anna Gruber",
         "birth_date": "1996-01-27", "age": 27, "sex": "female", "home_city": "Graz", "occupation": "Student",
         "employer": None, "archetype": "student", "conditions": ["Anxiety Disorder"],
         "medications": ["Sertraline 50mg"], "relationship_status": "single", "children_birth_years": [],
         "housing_cities": ["Graz"], "contacts": [{"name": "Lukas Bauer", "role": "friend"}],
         "texts": {"backstory": "She studies social work in Graz.", "personal": None, "social": None,
                   "behavior": None},
         "list_texts": [], "activity_dates": ["2024-01-05", "2025-03-01"], "dates_before_birth": [],
         "llm_story": None}
    p.update(kw)
    return p


def checks(p):
    return sorted({v["check"] for v in ca.check_persona(p, CITIES)})


def test_clean_persona_has_no_violations():
    assert checks(persona()) == []


def test_wrong_stated_age_is_caught_but_relatives_are_not():
    assert checks(persona(texts={"backstory": "Anna Gruber is a 22-year-old student."})) == ["narrative.age"]
    assert checks(persona(texts={"backstory": "She is a 28-year-old student; her 3-year-old niece visits."})) == []
    assert checks(persona(texts={"backstory": "She is in her late twenties."})) == []
    assert ca.stated_ages("A 22-year-old student whose 50-year-old mother lives nearby.") == [22]
    assert ca.stated_decades("He is in his early 40s.") == [(40, 44)]


def test_pronoun_majority_must_match_sex():
    assert checks(persona(texts={"backstory": "He studies. His flat is small and he likes it."})) == ["narrative.pronouns"]


def test_home_city_only_for_the_persona():
    assert checks(persona(texts={"backstory": "She lives in Vienna."})) == ["narrative.home"]
    assert checks(persona(texts={"backstory": "Her mother Eva lives in Vienna."})) == []


def test_household_partner_children_and_lives_alone():
    assert checks(persona(texts={"backstory": "She and her husband cook."})) == ["narrative.household"]
    assert checks(persona(texts={"backstory": "Her son visits."})) == ["narrative.household"]
    married = persona(relationship_status="married", texts={"backstory": "She lives alone."})
    assert checks(married) == ["narrative.household"]
    assert checks(persona(relationship_status="bereaved", texts={"backstory": "Her late husband built it."})) == []


def test_health_diagnosis_not_in_data_but_symptoms_pass():
    assert checks(persona(texts={"backstory": "She manages her diabetes."})) == ["narrative.health"]
    assert checks(persona(texts={"backstory": "Worry and insomnia began in 2015."})) == []
    assert checks(persona(texts={"backstory": "She takes Metformin."})) == ["narrative.health"]


def test_years_outside_life_and_window():
    assert checks(persona(texts={"backstory": "She moved in 1990."})) == ["narrative.years"]
    assert checks(persona(texts={"backstory": "She plans a trip in 2027."})) == ["narrative.years"]


def test_work_status():
    retiree = persona(archetype="retiree", age=70, birth_date="1953-05-01",
                      texts={"backstory": "She works as a nurse."})
    assert "narrative.work" in checks(retiree)
    assert "temporal.retired_employed" in checks(persona(archetype="retiree", age=70, birth_date="1953-05-01",
                                                         employer="Acme"))


def test_temporal_and_structure():
    assert checks(persona(activity_dates=["2023-11-01", "2024-06-01"])) == ["temporal.window"]
    assert checks(persona(dates_before_birth=["startDate"])) == ["temporal.before_birth"]
    assert checks(persona(age=45)) == ["temporal.archetype_age"]
    assert checks(persona(contacts=[{"name": "A B", "role": "spouse"}])) == ["structure.partner"]
    two = [{"name": "A B", "role": "spouse"}, {"name": "C D", "role": "partner"}]
    assert checks(persona(relationship_status="married", contacts=two)) == ["structure.partner"]
    assert checks(persona(contacts=[{"name": "A B", "role": "child"}])) == ["structure.children"]
    assert checks(persona(housing_cities=["Vienna"])) == ["structure.housing"]


def test_fact_echo_from_trace():
    ok = {"fact_check": {"age": 28, "sex": "female", "home_city": "Graz"}}
    assert checks(persona(llm_story=ok)) == []
    bad = {"fact_check": {"age": 22, "sex": "female", "home_city": "Graz"}}
    assert checks(persona(llm_story=bad)) == ["narrative.echo"]


def test_diversity_flags_duplicates_and_near_duplicate_text():
    same = [persona(dir=f"/c/AT_{i}/persona_001", llm_story={}) for i in range(4)]
    metrics, v = ca.diversity(same)
    kinds = {x["check"] for x in v}
    assert {"diversity.names", "diversity.home_city", "diversity.birth_dates", "diversity.contact_names"} <= kinds
    text = "She walks along the river every morning before she starts her study day."
    dup = [persona(dir=f"/c/AT_{i}/persona_001", name=f"N{i} X", birth_date=f"199{i}-01-01", home_city=c,
                   contacts=[], llm_story={}, texts={"backstory": text},
                   sex="male" if i % 2 else "female", relationship_status="single" if i % 2 else "married")
           for i, c in enumerate(["Graz", "Vienna", "Salzburg", "Sankt Pölten"])]
    metrics, v = ca.diversity(dup)
    # the repeated sentence is also a stock phrase (task 28h)
    assert {x["check"] for x in v} == {"diversity.near_duplicate_text", "diversity.phrases"}
    assert metrics["near_duplicate_sentences"]["pairs"] == 6


def test_audit_cli_writes_json_and_fails_on_violations(tmp_path, monkeypatch):
    monkeypatch.setattr(ca, "persona_dirs", lambda c: [("c", "AT_student", tmp_path / "p")])
    monkeypatch.setattr(ca, "extract", lambda d: persona(texts={"backstory": "Anna is a 22-year-old student."}))
    monkeypatch.setattr(ca, "ProcessPoolExecutor", _Serial)
    assert ca.main([str(tmp_path), "--out", str(tmp_path / "out"), "--jobs", "1"]) == 1
    r = json.loads((tmp_path / "out" / "coherence_audit.json").read_text())
    assert r["violation_counts"] == {"narrative.age": 1}
    assert "narrative.age" in (tmp_path / "out" / "coherence_audit.txt").read_text()


class _Serial:
    def __init__(self, **kw):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def map(self, f, xs):
        return map(f, xs)


def test_meta_language_and_contact_relations():
    assert checks(persona(texts={"backstory": "She was 28 when the observation window began."})) == ["narrative.meta"]
    eva = [{"name": "Eva Gruber", "role": "Mother"}, {"name": "Eva Gruber", "role": "sibling"}]
    assert checks(persona(contacts=eva, texts={"social": "Her mother Eva is close."})) == [
        "contacts.one_node_per_name", "narrative.contact_role", "structure.contact_roles"]
    assert checks(persona(contacts=eva[:1], texts={"social": "Her mother Eva is close."})) == []


def test_stated_relations():
    from privpkg.generator.contacts import relation_role, stated_relations
    text = ("Anna Leitner is her trusted coursework partner, Lukas Gruber is her closest friend, "
            "her mother Eva remains a support and Thomas Reisner is her brother in Salzburg.")
    got = stated_relations(text, ["Anna Leitner", "Lukas Gruber", "Eva Gruber", "Thomas Reisner"])
    assert got == {"Lukas Gruber": "friend", "Eva Gruber": "parent", "Thomas Reisner": "sibling"}
    assert stated_relations("Lena Gruber is her closest study friend.", ["Lena Gruber"]) == {"Lena Gruber": "friend"}
    assert stated_relations("Sarah Bennett is a friend he meets.", ["Sarah Bennett"]) == {"Sarah Bennett": "friend"}
    assert relation_role("Adult son and secondary school teacher") == "child"
    assert relation_role("Secondary school teacher") is None


def test_dated_past_ages_follow_the_birth_year():
    ok = "Her anxiety disorder was diagnosed on 8 November 2016, aged 20."
    assert checks(persona(texts={"backstory": ok})) == []
    bad = "Her anxiety disorder was diagnosed in 2016, aged 15."
    assert checks(persona(texts={"backstory": bad})) == ["narrative.age"]


def test_one_person_one_relation():
    two = [{"name": "Lukas Aigner", "role": "friend"}, {"name": "Lukas Aigner", "role": "partner"}]
    assert checks(persona(relationship_status="partnered", contacts=two)) == [
        "contacts.one_node_per_name", "structure.contact_roles"]
    same = [{"name": "Lukas Aigner", "role": "partner"}, {"name": "Lukas Aigner", "role": "partner"}]
    assert checks(persona(relationship_status="partnered", contacts=same)) == ["contacts.one_node_per_name"]


def test_privacy_scan_flags_private_relation_signals():
    from rdflib import Graph, Literal
    from rdflib.namespace import FOAF
    from privpkg.namespaces import DATA, PRIVPKG, REL, SCHEMA
    node = DATA["persona_001_contact_l3_40"]
    private = Graph()
    private.add((DATA["persona_001"], REL["lifePartnerOf"], node))
    private.add((node, FOAF.name, Literal("Lukas Aigner", lang="en")))
    # an ordinary acquaintance with a call: allowed
    obs = Graph()
    obs.add((node, FOAF.name, Literal("Lukas Aigner", lang="en")))
    obs.add((node, PRIVPKG["contactRole"], Literal("acquaintance")))
    obs.add((node, PRIVPKG["contactLayer"], Literal("acquaintance")))
    obs.add((DATA["persona_001_call_3"], PRIVPKG["callWith"], node))
    assert ca.private_relation_leaks(obs, private) == []
    obs.set((node, PRIVPKG["contactRole"], Literal("partner")))
    obs.set((node, PRIVPKG["contactLayer"], Literal("close")))
    obs.add((node, PRIVPKG["isPrivateContact"], Literal(True)))
    obs.add((DATA["persona_001_contact_l1_8"], FOAF.name, Literal("Lukas Aigner", lang="en")))
    obs.add((DATA["persona_001_email_1"], SCHEMA.name, Literal("Lukas Aigner — our secret weekend")))
    obs.add((DATA["persona_001_x"], PRIVPKG["involvesEntity"], DATA["persona_001_contact_private_0"]))
    out = " | ".join(ca.private_relation_leaks(obs, private))
    for want in ("relation role", "close layer", "isPrivateContact", "name of a private contact",
                 "relation word", "contact_private_0"):
        assert want in out, (want, out)


def test_duplicate_contact_nodes_and_titles_are_violations():
    dup = persona(contacts=[{"name": "Lukas Bauer", "role": "friend"}, {"name": "Lukas Bauer", "role": "partner"}])
    assert "contacts.one_node_per_name" in checks(dup)
    assert checks(persona(contacts=[{"name": "Ing. Ylvie Weber", "role": "roommate"}])) == ["contacts.titles"]
    assert checks(persona(contacts=[{"name": "Prof. Klaus Holt MBA.", "role": "friend"}])) == ["contacts.titles"]
    assert checks(persona(contacts=[{"name": "Dr. Eva Maier", "role": "doctor"}])) == []


def test_privacy_leak_is_a_violation():
    p = persona(privacy_leaks=["involvesEntity link e -> c"])
    assert checks(p) == ["privacy.private_relation"]


def _group(n, **kw):
    return [persona(dir=f"/c/g/persona_{i}", name=f"N{i}", birth_date=f"1990-01-{i + 1:02d}", **kw)
            for i in range(n)]


def test_single_sex_archetype_is_a_diversity_violation():
    ps = _group(5, archetype="retiree", sex="female")
    _, v = ca.diversity(ps)
    assert "diversity.sex" in {x["check"] for x in v}
    mixed = [dict(p, sex="male" if i % 2 else "female") for i, p in enumerate(ps)]
    metrics, v = ca.diversity(mixed)
    assert "diversity.sex" not in {x["check"] for x in v}
    assert metrics["sex_balance"]["retiree"] == {"female": 3, "male": 2}
    assert "tenure_by_archetype" in metrics and "children_by_archetype" in metrics


def test_small_groups_are_only_reported():
    _, v = ca.diversity(_group(2, archetype="retiree", sex="female"))
    assert "diversity.sex" not in {x["check"] for x in v}
