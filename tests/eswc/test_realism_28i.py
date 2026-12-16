"""job-title gendering, self-employed business names, extra salaries,
document dedup, clinics per specialty, payment visits, narrative length and medical phrasing."""
from __future__ import annotations

from pathlib import Path

import yaml

from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
from privpkg.generator.realism import gendered_title

CFG = DEFAULT_GEN_CONFIG.realism
UNRESOLVED = ("/", "(", "|")


def _titles(cc):
    d = yaml.safe_load((Path("privpkg/config/locales") / f"{cc}.yaml").read_text(encoding="utf-8"))
    return [t for ts in d["job_titles"].values() if isinstance(ts, list) for t in ts]


# ── item 6: labels ───────────────────────────────────────────────────────────

def test_pair_titles_resolve_by_sex():
    assert gendered_title("Électricien|Électricienne", "female") == "Électricienne"
    assert gendered_title("Électricien|Électricienne", "male") == "Électricien"
    assert gendered_title("Rentner/in", "female") == "Rentnerin"


def test_every_job_title_resolves_for_both_sexes():
    for cc in ("at", "de", "fr", "gb", "us"):
        for t in _titles(cc):
            for sex in ("female", "male"):
                g = gendered_title(t, sex)
                assert not any(m in g for m in UNRESOLVED), (cc, t, sex, g)


def test_self_employed_business_name():
    from privpkg.config.locale_config import get_locale
    from privpkg.generator.realism import business_name
    import random
    for cc in ("AT", "DE", "FR", "GB", "US"):
        lc = get_locale(cc)
        for arch, title in (("entrepreneur", "Founder"), ("freelancer", "Freelance Designer"),
                            ("tradesperson", "Electrician")):
            n = business_name(lc, arch, "Anna Berger", title, random.Random(1))
            assert "Berger" in n and n not in ("Self-employed", "Indépendant", "Indépendante"), (cc, arch, n)
            assert n != "Anna Berger"


def test_label_checks():
    from experiments.eswc import consistency_audit as ca
    out = []
    ca.check_labels({"occupation": "Électricien/ne", "employer": "Indépendant", "archetype": "tradesperson"},
                    lambda k, d: out.append(k))
    assert out == ["labels.title", "labels.employer"]
    out = []
    ca.check_labels({"occupation": "Électricienne", "employer": "Entreprise Berger", "archetype": "tradesperson"},
                    lambda k, d: out.append(k))
    assert out == []


# ── item 5: extra salaries ───────────────────────────────────────────────────

def test_extra_salaries_per_locale():
    from privpkg.config.locale_config import get_locale
    from privpkg.generator.realism import extra_salary_payments, payments_per_year
    at = get_locale("AT").salary_config
    assert [e["month"] for e in extra_salary_payments(at, "salary", "remote_employee")] == [6, 11]
    assert payments_per_year(at, "salary", "remote_employee") == 14
    assert payments_per_year(at, "pension", "retiree") == 14
    de = get_locale("DE").salary_config
    assert payments_per_year(de, "salary", "healthcare_worker") == 12.7
    assert payments_per_year(de, "salary", "remote_employee") == 12
    for cc in ("FR", "GB", "US"):
        assert payments_per_year(get_locale(cc).salary_config, "salary", "remote_employee") == 12


def test_austrian_employee_is_paid_14_times():
    import datetime
    from privpkg.config.locale_config import get_locale
    from privpkg.generator.finance import income_schedule, monthly_income
    from privpkg.generator.personas import PersonaFactory
    p = PersonaFactory(seed=3, locale_config=get_locale("AT")).generate("remote_employee")
    sched = income_schedule(p, type("N", (), {"life_events": []})())
    extra = [x for x in sched if "Sonderzahlung" in x["merchant"]]
    assert {x["date"].month for x in extra} <= {6, 11} and extra
    regular = monthly_income(p)
    assert all(abs(x["amount"] - round(regular / 0.7 * 0.78, 2)) < regular for x in extra)


def test_extra_salary_check():
    from experiments.eswc import consistency_audit as ca
    def run(names):
        tx = [{"name": "X – Gehalt", "cat": "salary", "income": True, "date": "2024-06-25", "price": 1}]
        tx += [{"name": n, "cat": "salary", "income": True, "date": "2024-06-25", "price": 1} for n in names]
        out = []
        ca.check_extra_salaries({"locale": "AT", "archetype": "remote_employee", "consistency": {"tx": tx}},
                                lambda k, d: out.append(k))
        return out
    assert run([]) == ["finance.extra_salary"]
    assert run(["Urlaubsgeld (Sonderzahlung)"]) == []


# ── item 3: documents ────────────────────────────────────────────────────────

def test_document_checks():
    from experiments.eswc import consistency_audit as ca
    docs = [{"name": "pension_statement.pdf", "date": "2024-03-01"},
            {"name": "pension_statement_2024.pdf", "date": "2024-04-01"},
            {"name": "medical_summary_february_2025.pdf", "date": "2024-03-23"}]
    out = []
    ca.check_documents({"consistency": {"documents": docs, "tx": [{"date": "2025-03-01"}]}},
                       lambda k, d: out.append(k))
    assert sorted(out) == ["documents.date", "documents.duplicate"]


def test_document_date_follows_the_name():
    import datetime
    import random
    from privpkg.generator.work import document_date
    s, e = datetime.date(2024, 3, 1), datetime.date(2025, 3, 1)
    for k in range(20):
        d = document_date("medical_summary_february_2025.pdf", s, e, random.Random(k))
        assert datetime.date(2025, 2, 1) <= d <= e
        assert s <= document_date("notes.pdf", s, e, random.Random(k)) <= e


# ── item 2: clinics ──────────────────────────────────────────────────────────

def test_clinic_check():
    from experiments.eswc import consistency_audit as ca
    a = {"specialty": "Psychiatric", "date": "2024-05-01", "place": "x", "place_name": "Dr Lee",
         "place_specialty": "PrimaryCare"}
    g = {"specialty": "PrimaryCare", "date": "2024-06-01", "place": "x", "place_name": "Dr Lee",
         "place_specialty": "PrimaryCare"}
    out = []
    ca.check_clinics({"consistency": {"appointments": [a, g], "visit_days": {("x", "2024-06-01")}}},
                     lambda k, d: out.append(d))
    assert len(out) == 3      # wrong specialty, no visit, one facility for two specialties


def test_clinic_places_one_per_specialty():
    from types import SimpleNamespace
    from privpkg.generator.locations import clinic_places
    care = [{"name": "Klinikum Nord", "amenity": "hospital", "lat": 1, "lon": 2, "street": None,
             "housenumber": None, "postcode": None, "distance_m": 900},
            {"name": "Neurologisches Zentrum Süd", "amenity": "clinic", "lat": 1, "lon": 2, "street": None,
             "housenumber": None, "postcode": None, "distance_m": 3000}]
    p = SimpleNamespace(generation_config=DEFAULT_GEN_CONFIG, home_city="Linz", city="Linz", country_code="AT",
                        nearby_pois={"care": care, "doctors": [{"name": "Dr. X", "lat": 1, "lon": 2}]},
                        doctor_last="Huber", health_profiles=["migraine", "hypertension", "anxiety", "depression"],
                        id="p", bmi=24)
    names = {c["key"]: c["name"] for c in clinic_places(p)}
    assert names["clinic"] == "Ordination Dr. Huber"
    assert names["clinic_Neurologic"] == "Neurologisches Zentrum Süd"
    assert names["clinic_Cardiovascular"] == "Klinikum Nord – Kardiologie"
    assert names["clinic_Psychiatric"] == "Klinikum Nord – Psychiatrische Ambulanz"
    assert len(names) == 4


# ── item 4: card payments and visits ─────────────────────────────────────────

def test_payment_place_type():
    from privpkg.generator.finance import is_direct_debit, payment_place_type
    assert payment_place_type("grocery", "Lidl", CFG) == "supermarket"
    assert payment_place_type("books", "Fnac.com", CFG) is None            # online
    assert payment_place_type("entertainment", "Steam", CFG) is None
    assert payment_place_type("transport", "Uber", CFG) is None
    assert payment_place_type("transport", "Aral Tankstelle", CFG) == "fuel_station"
    assert payment_place_type("tax", "HMRC", CFG) is None                 # a transfer
    assert is_direct_debit("http://x/persona_001_tx_m3_2") and not is_direct_debit("http://x/persona_001_tx_3")


def test_payment_visit_check():
    from experiments.eswc import consistency_audit as ca
    tx = [{"iri": "a_tx_1", "name": "Lidl", "cat": "grocery", "income": False, "date": "2024-05-02", "price": 30},
          {"iri": "a_tx_m1_0", "name": "PureGym", "cat": "fitness", "income": False, "date": "2024-05-01", "price": 20},
          {"iri": "a_tx_2", "name": "Amazon.de", "cat": "books", "income": False, "date": "2024-05-03", "price": 9}]
    visits = [{"name": "Lidl", "type": "supermarket", "start": "2024-05-02"},
              {"name": "Café Mila", "type": "cafe", "start": "2024-05-04"}]
    out = []
    ca.check_payment_visits({"consistency": {"tx": tx, "visits": visits}}, lambda k, d: out.append(d), CFG)
    assert out == ["1 visits to 'Café Mila' without a payment that day"]
    out = []
    ca.check_payment_visits({"consistency": {"tx": tx, "visits": visits[1:]}}, lambda k, d: out.append(d), CFG)
    assert "1 grocery payments at 'Lidl' without a visit that day" in out


# ── C3: screening scores follow the phase ────────────────────────────────────

def test_score_phase_check():
    from experiments.eswc import consistency_audit as ca
    c = {"scores": [{"name": "GAD-7 Score", "date": "2025-02-19", "value": 19.9},
                    {"name": "GAD-7 Score", "date": "2024-05-22", "value": 12.0}],
         "phases": {"Anxiety Disorder": [("2024-01-01", "2024-09-30", "active"), ("2024-10-01", "2025-06-01", "remission")]}}
    out = []
    ca.check_scores({"consistency": c}, lambda k, d: out.append(d))
    assert out == ["GAD-7 Score 19.9 on 2025-02-19 in remission (band 1-6)"]


# ── C4: employer city ────────────────────────────────────────────────────────

def test_known_employer_city_check():
    from experiments.eswc import consistency_audit as ca
    out = []
    ca.check_employer_city({"employer": "UCSF Medical Center", "locale": "US", "home_city": "San Jose"},
                           lambda k, d: out.append(k), CFG)
    assert out == ["employer.known_city"]
    out = []
    ca.check_employer_city({"employer": "Santa Clara Valley Medical Center", "locale": "US", "home_city": "San Jose"},
                           lambda k, d: out.append(k), CFG)
    assert out == []


def test_pinned_employers_are_in_their_known_city():
    from privpkg.config.locale_config import get_locale
    for cc in ("AT", "DE", "FR", "GB", "US"):
        for emp, pins in get_locale(cc).employer_cities.items():
            known = CFG["employer_known_city"].get(emp)
            assert known is None or known in pins, (cc, emp, pins, known)


# ── C2: the partner is a contact ─────────────────────────────────────────────

def test_stated_partner():
    from privpkg.generator.contacts import stated_partner
    assert stated_partner("He is partnered with Carina Rausch and likes films.") == "Carina Rausch"
    assert stated_partner("shares a rental home in San Jose with his partner, Julia Palmer.") == "Julia Palmer"
    assert stated_partner("He meets his study partner Tom on Fridays.") is None


def test_partner_checks():
    from experiments.eswc import consistency_audit as ca
    def run(contacts, text="He is partnered with Carina Rausch."):
        p = {"llm_story": {}, "texts": {"personal": text},
             "consistency": {"relationship_status": "partnered", "contacts": contacts}}
        out = []
        ca.check_partner_and_relatives(p, lambda k, d: out.append(k))
        return out
    assert run([]) == ["contacts.partner_present", "contacts.named_relation"]
    assert run([{"name": "Carina Rausch", "role": "partner", "layer": "close"}]) == []
    assert run([{"name": "Carina Rausch", "role": "friend", "layer": "friend"}]) == \
        ["contacts.partner_present", "contacts.named_relation"]


def test_partnered_persona_has_partner_contact():
    from privpkg.config.locale_config import get_locale
    from privpkg.generator.contacts import add_contacts, relation_role
    from privpkg.generator.main import _build_narrative
    from privpkg.generator.personas import PersonaFactory
    from rdflib import Graph
    found = 0
    for seed in range(1, 30):
        p = PersonaFactory(seed=seed, locale_config=get_locale("AT")).generate("student")
        nar = _build_narrative(p, None, None)
        from privpkg.generator.contacts import household_roles
        role, _, _ = household_roles(p, nar)
        if not role:
            continue
        reg = add_contacts(Graph(), p, nar)
        assert any(relation_role(c["role"]) in ("partner", "spouse") and c["layer"] == "close" for c in reg), seed
        found += 1
        if found >= 3:
            break
    assert found


# ── C1: work mail ────────────────────────────────────────────────────────────

def test_work_body_is_about_its_subject():
    import random
    from privpkg.generator.realism import work_body, work_notice
    parts = DEFAULT_GEN_CONFIG.communication["work_body_parts"]
    rng = random.Random(1)
    bodies = {work_body("Re: site visit on Thursday", "Tom", rng, parts) for _ in range(30)}
    assert all("site visit on Thursday" in b and b.endswith("Tom") for b in bodies) and len(bodies) > 15
    assert work_notice("Platform policy update") and not work_notice("Re: delivery zone change")
    assert "Platform policy update" in work_body("Platform policy update", None, rng, parts)


def test_work_mail_checks():
    from experiments.eswc import consistency_audit as ca
    def mail(subject, body, role=None, name=None):
        return {"subject": subject, "body": body, "category": "work", "sender_role": role,
                "sender_name": name, "sender_org": None, "sender_is_doctor": False, "date": "2024-05-01"}
    emails = [mail("Re: app login problem", "Please upload a valid insurance certificate.", "colleague", "Ann"),
              mail("Platform policy update", "Notice: Platform policy update.", "regular customer", "Bo"),
              mail("Re: Board Meeting — action items", "Notes from Board Meeting on 2024-04-30, with the next steps."),
              mail("Re: zone", "")]
    out = []
    ca.check_work_mail({"archetype": "gig_worker", "consistency": {"emails": emails, "events": []}},
                       lambda k, d: out.append(k), CFG)
    assert set(out) == {"email.work_subject_body", "email.work_sender", "email.work_calendar", "email.work_body"}


# ── item 1: narrative shape and stock wording ────────────────────────────────

def test_narrative_shape_check():
    from experiments.eswc import consistency_audit as ca
    short = {"backstory": "Repeated high readings led to his hypertension diagnosis. He lives in Graz.",
             "personal": "He likes films.", "social": "", "behavior": ""}
    out = []
    ca.check_narrative_shape({"llm_story": {}, "texts": short}, lambda k, d: out.append(k))
    assert "narrative.length" in out and "narrative.diagnosis_lead" in out
    long = " ".join(["Marcel grew up in a village near Linz with two older sisters and a dog."] * 5)
    out = []
    ca.check_narrative_shape({"llm_story": {}, "texts": {k: long for k in short}}, lambda k, d: out.append(k))
    assert out == []


def test_stock_patterns_across_personas():
    from experiments.eswc.coherence_audit import stock_patterns
    texts = ["Repeated high blood pressure readings led to the diagnosis.", "Repeated readings at work.",
             "Repeated elevated readings during a check.", "She paints."]
    ps = [{"texts": {"backstory": t}, "list_texts": []} for t in texts]
    assert ("repeated high readings", 3) in stock_patterns(ps)


# ── should-fix: trip lengths and business travel ─────────────────────────────

def test_trip_lengths_vary():
    from privpkg.config.locale_config import get_locale
    from privpkg.generator.personas import PersonaFactory
    from privpkg.generator.travel import get_travel_date_ranges
    lengths = set()
    for seed in range(1, 8):
        p = PersonaFactory(seed=seed, locale_config=get_locale("GB")).generate("frequent_traveler")
        lengths |= {(e - s).days for s, e in get_travel_date_ranges(p, None)}
    assert len(lengths) >= 3


def test_reimbursement_check():
    from experiments.eswc import consistency_audit as ca
    trip = {"purpose": "conference", "end": "2024-05-10", "dest": "Berlin"}
    def run(tx):
        out = []
        ca.check_reimbursement({"archetype": "frequent_traveler", "employer": "Deliveroo",
                                "realism": {"trips": [trip]},
                                "consistency": {"tx": tx + [{"date": "2024-12-01", "income": False, "cat": "x"}]}},
                               lambda k, d: out.append(k))
        return out
    assert run([]) == ["finance.reimbursement"]
    assert run([{"date": "2024-05-30", "income": True, "cat": "reimbursement"}]) == []


def test_writer_text_check():
    from privpkg.generator.persona_facts import check_story_texts
    life = " ".join(["Marcel grew up near Linz with two sisters and studies business in Sankt Pölten."] * 5)
    conds = [{"label": "Hypertension"}]
    ok = {k: life + " He keeps an eye on his blood pressure." for k in ("backstory", "personal", "social", "behavior")}
    assert check_story_texts(ok, conds) == []
    bad = dict(ok, backstory="Hypertension was diagnosed in 2016. He lives in Graz.")
    errs = check_story_texts({k: v.replace("blood pressure", "health") for k, v in bad.items()}, conds)
    assert any("opens with health" in e for e in errs) and any("not mentioned" not in e for e in errs)
