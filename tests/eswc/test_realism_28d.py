"""fuel and driven trips only for people who drive, capped writer meetings, every
employer pinned to the cities where it is."""
from __future__ import annotations

import dataclasses

import pytest

from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
from privpkg.config.locale_config import get_locale

CFG = DEFAULT_GEN_CONFIG.realism


@pytest.fixture(autouse=True)
def _offline():
    """Personas in cities without cached geodata fall back to rule-made addresses instead of fetching."""
    from privpkg import offline
    offline.activate()
    yield
    offline.deactivate()


def _persona(cc, arch, seed):
    from privpkg.generator.personas import PersonaFactory
    return PersonaFactory(seed=seed, locale_config=get_locale(cc)).generate(arch)


# ── a. fuel only for people who drive ────────────────────────────────────────

def test_drives():
    from privpkg.generator.realism import drives
    p = _persona("US", "healthcare_worker", 3)
    assert drives(dataclasses.replace(p, commute_mode="car"))
    for mode in ("public_transit", "bicycle", "walking"):
        assert not drives(dataclasses.replace(p, commute_mode=mode))
    gig = _persona("GB", "gig_worker", 3)
    assert drives(dataclasses.replace(gig, job_title="Delivery Driver"))
    assert not drives(dataclasses.replace(gig, job_title="Delivery Rider"))
    assert drives(dataclasses.replace(_persona("AT", "tradesperson", 3), commute_mode="none"))
    # no commute: a car with the locale's ownership share, the same answer for the same persona
    owners = [drives(_persona("US", "retiree", s)) for s in range(1, 41)]
    assert 0 < sum(owners) < 40
    assert owners == [drives(_persona("US", "retiree", s)) for s in range(1, 41)]


def test_is_car_expense():
    from privpkg.generator.realism import is_car_expense
    assert is_car_expense("fuel", "Shell Gas Station", CFG)
    assert is_car_expense("transport", "Shell Gas Station", CFG)
    assert is_car_expense("vehicle", "Car Wash", CFG)
    assert not is_car_expense("transport", "MTA MetroCard", CFG)
    assert not is_car_expense("grocery", "Whole Foods Market", CFG)


def test_no_car_expenses_without_a_car():
    from types import SimpleNamespace
    from privpkg.generator.finance import split_pool
    from privpkg.generator.realism import drives, is_car_expense
    pool = SimpleNamespace(transactions=[
        {"merchant": "Shell Gas Station", "category": "transport", "amount_eur": 75.0, "recurring": False},
        {"merchant": "Car Wash", "category": "vehicle", "amount_eur": 12.0, "recurring": False},
        {"merchant": "Whole Foods Market", "category": "grocery", "amount_eur": 80.0, "recurring": False}])
    p = _persona("US", "healthcare_worker", 3)
    for mode, kept in (("public_transit", 0), ("car", 2)):
        q = dataclasses.replace(p, commute_mode=mode)
        variable, monthly = split_pool(q, pool)
        assert len([t for t in variable + monthly if is_car_expense(t["category"], t["merchant"], CFG)]) == kept
        assert any(t["merchant"] == "Whole Foods Market" for t in variable)
        assert drives(q) == bool(kept)


def test_non_drivers_do_not_drive_on_trips():
    import random
    from privpkg.generator.realism import drives
    from privpkg.generator.travel import choose_mode
    p = dataclasses.replace(_persona("US", "healthcare_worker", 3), commute_mode="public_transit")
    assert not drives(p)
    modes = {choose_mode(p, city, random.Random(i))[0] for i in range(30) for city in ("Chicago", "Boston", "Austin")}
    assert "car" not in modes


def test_car_check():
    from experiments.eswc import consistency_audit as ca
    tx = [{"name": "Shell Gas Station", "cat": "transport", "price": 60.0, "date": "2025-03-01", "income": False}]
    out = []
    ca.check_car({"archetype": "healthcare_worker", "occupation": "Nurse",
                  "consistency": {"commute_mode": "public_transit", "tx": tx, "trip_modes": []}},
                 lambda k, d: out.append(k), CFG)
    assert out == ["finance.car"]
    out = []
    ca.check_car({"archetype": "healthcare_worker", "occupation": "Nurse",
                  "consistency": {"commute_mode": "bicycle", "tx": [], "trip_modes": ["car"]}},
                 lambda k, d: out.append(k), CFG)
    assert out == ["finance.car"]
    out = []
    ca.check_car({"archetype": "healthcare_worker", "occupation": "Nurse",
                  "consistency": {"commute_mode": "car", "tx": tx, "trip_modes": ["car"]}},
                 lambda k, d: out.append(k), CFG)
    assert out == []


# ── b. writer meetings are not cloned ────────────────────────────────────────

POOL = [{"title": "1:1 with Lukas Hofer", "category": "work"},
        {"title": "Hiring interview with Nicolas Lefebvre", "category": "work"},
        {"title": "September conference submission deadline review", "category": "work"},
        {"title": "Annual blood pressure review with Dr. Eva Leitner", "category": "work"},
        {"title": "Monthly psychiatry follow-up", "category": "work"},
        {"title": "Patient case review — complex hypertension", "category": "work"},
        {"title": "Dinner and spring travel planning with Anna Gruber", "category": "personal"}]


def test_meeting_cap():
    from privpkg.generator.realism import meeting_cap
    assert meeting_cap("1:1 with Lukas Hofer", CFG) is None
    assert meeting_cap("Hiring interview with Nicolas Lefebvre", CFG) == 2
    assert meeting_cap("Hiring Interview", CFG) == 12
    assert meeting_cap("September conference submission deadline review", CFG) == 2
    assert meeting_cap("Quarterly Business Review", CFG) == 4
    assert meeting_cap("Annual blood pressure review with Dr. Eva Leitner", CFG) == 0
    assert meeting_cap("Monthly psychiatry follow-up", CFG) == 0
    assert meeting_cap("Patient case review — complex hypertension", CFG) == 12
    assert meeting_cap("Conference Call", CFG) == 12


def test_meeting_slots_respect_caps():
    from collections import Counter
    from privpkg.generator.realism import meeting_cap, meeting_slots
    slots = meeting_slots(POOL, 90, CFG, years=1.0)
    assert len(slots) == 90
    n = Counter(s["title"] for s in slots if s is not None)
    for title, k in n.items():
        cap = meeting_cap(title, CFG)
        assert cap is None or k <= cap, (title, k)
    assert n["1:1 with Lukas Hofer"] > 30           # the recurring title fills the rest
    assert "Monthly psychiatry follow-up" not in n
    # a pool without an uncapped title leaves the remaining slots empty
    slots = meeting_slots([{"title": "Investor pitch with Hugues Meyer", "category": "work"}], 10, CFG, 1.0)
    assert sum(s is not None for s in slots) == 2


def test_clone_check():
    from experiments.eswc import consistency_audit as ca
    ev = [{"name": "Hiring interview with Nicolas Lefebvre (Zoom)", "cat": "work", "start": "2025-03-0%d" % i,
           "recurring": False, "mode": "virtual", "adhoc": True, "intent": False} for i in range(1, 6)]
    out = []
    ca.check_meeting_clones({"consistency": {"events": ev}, "window_days": 365}, lambda k, d: out.append(k), CFG)
    assert out == ["calendar.clones"]
    out = []
    ca.check_meeting_clones({"consistency": {"events": ev[:2]}, "window_days": 365}, lambda k, d: out.append(k), CFG)
    assert out == []


# ── c. employers are where the persona works ─────────────────────────────────

def test_every_employer_type_is_city_bound():
    bound = set(CFG["city_bound_employer_types"])
    for cc in ("AT", "DE", "FR", "GB", "US"):
        for kind, pool in get_locale(cc).employer_pools.items():
            if kind in ("none", "self_employed") or not any(pool):
                continue
            assert kind in bound, (cc, kind)


def test_nationwide_employers_exist():
    pools = {e for cc in ("AT", "DE", "FR", "GB", "US") for pool in get_locale(cc).employer_pools.values() for e in pool}
    assert set(CFG["nationwide_employers"]) <= pools, set(CFG["nationwide_employers"]) - pools


def test_city_named_employer_is_in_that_city():
    """An employer whose name carries a locale city ("McKinsey & Company Wien") is pinned to that city."""
    import re
    alias = {"Wien": "Vienna", "München": "Munich", "Köln": "Cologne", "St. Pölten": "Sankt Pölten"}
    for cc in ("AT", "DE", "FR", "GB", "US"):
        lc = get_locale(cc)
        names = set(lc.cities) | set(alias)
        for pool in lc.employer_pools.values():
            for e in pool:
                for n in names:
                    if re.search(rf"\b{re.escape(n)}\b", e):
                        assert alias.get(n, n) in lc.employer_cities.get(e, []), (cc, e, n)


def test_money_mail_numbers_are_unique(tmp_path):
    """Two invoices or orders of one persona never share a number (AT healthcare worker, seed 11, had
    'Invoice #3808' from the property manager and 'Return request #3808' from a bookshop)."""
    import re
    from collections import Counter
    from privpkg.generator.main import generate
    out = tmp_path / "AT_healthcare_worker"
    generate(out, count=1, seed=11, archetype="healthcare_worker", use_llm_narrative=False,
             sensor_days=30, per_persona_dirs=True)
    text = next(out.glob("persona_*/observed_pkg.ttl")).read_text(encoding="utf-8")
    bodies = re.findall(r'emailBody "([^"]*)"', text)
    nums = Counter(m for b in bodies for m in set(re.findall(r"#\s?(\d{3,})", b)))
    assert nums and max(nums.values()) == 1, nums.most_common(3)


def test_fact_echo_accepts_city_with_country():
    from privpkg.generator.persona_facts import check_fact_echo
    facts = {"age_at_window_start": 40, "sex": "male", "home_city": "Cardiff", "relationship_status": "single",
             "children": []}
    echo = {"age": 40, "sex": "male", "home_city": "Cardiff, GB", "relationship_status": "single", "children": 0}
    assert check_fact_echo(echo, facts) == []
    assert check_fact_echo(dict(echo, home_city="Swansea, GB"), facts)


def test_writer_partner_is_public_and_single():
    """A partner the texts name ("Dorothée Bouchet is her wife") is the one close partner contact, not a
    private acquaintance, and a rule-made family partner does not become a second spouse."""
    from types import SimpleNamespace
    from privpkg.generator.contacts import stated_partner
    assert stated_partner("Dorothée Bouchet is her wife, and they share childcare.") == "Dorothée Bouchet"
    assert stated_partner("She lives with her wife, Dorothée Bouchet, and two children.") == "Dorothée Bouchet"


def test_missing_condition_closes_the_backstory():
    from privpkg.generator.persona_facts import _conditions, missing_condition_sentences
    p = _persona("US", "tradesperson", 5)
    conds = _conditions(p)
    assert conds
    s = missing_condition_sentences(p, "He runs a plumbing business in Houston.")
    assert all(c["label"].lower() in s for c in conds) and "remission" not in s
    words = " ".join(c["label"] for c in conds)
    assert missing_condition_sentences(p, words) == ""


def test_merchant_purchases_are_capped():
    """Pool, payday and weekend purchases at one restaurant together stay under its yearly cap."""
    from rdflib import Graph, Literal, RDF, XSD
    from privpkg.generator.finance import cap_merchant_purchases
    from privpkg.generator.realism import merchant_cap
    from privpkg.namespaces import DATA, PRIVPKG, SCHEMA
    p = _persona("US", "retiree", 3)
    g, priv = Graph(), Graph()
    for i, kind in enumerate(["tx", "payday_tx", "weekend_tx"] * 10):
        t = DATA[f"{p.id}_{kind}_{i}"]
        g.add((DATA[p.id], PRIVPKG["hasTransaction"], t))
        g.add((t, RDF.type, PRIVPKG["Transaction"]))
        g.add((t, SCHEMA["name"], Literal("Town Story", lang="en")))
        g.add((t, PRIVPKG["transactionCategory"], Literal("restaurant", datatype=XSD.string)))
        g.add((t, SCHEMA["price"], Literal("95.0", datatype=XSD.decimal)))
        g.add((t, SCHEMA["orderDate"], Literal(f"2024-{1 + i % 12:02d}-10", datatype=XSD.date)))
        priv.add((t, PRIVPKG["motivatedBy"], DATA["x"]))
    cap = merchant_cap("Town Story", "restaurant", 95.0, False,
                       p.generation_config.finance["merchant_category_amounts"], CFG, p.income_tier)
    keep = int(cap * p.generation_config.timeline_window / 365.0) + 1
    assert cap_merchant_purchases(g, p, priv) == 30 - keep
    left = set(g.subjects(RDF.type, PRIVPKG["Transaction"]))
    assert len(left) == keep and set(priv.subjects()) <= left
