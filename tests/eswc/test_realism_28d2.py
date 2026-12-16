"""job titles fit the employer's sector, commute durations fit the mode, expats carry names of
their origin, one drug per therapeutic class, template documents do not repeat writer documents, and
colleague replies name the persona's records."""
from __future__ import annotations

import datetime
import re
import random

import pytest

from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
from privpkg.config.locale_config import get_locale

CFG = DEFAULT_GEN_CONFIG.realism
LOCALES = ("AT", "DE", "FR", "GB", "US")


@pytest.fixture(autouse=True)
def _offline():
    from privpkg import offline
    offline.activate()
    yield
    offline.deactivate()


def _persona(cc, arch, seed):
    from privpkg.generator.personas import PersonaFactory
    return PersonaFactory(seed=seed, locale_config=get_locale(cc)).generate(arch)


def _collect(check, p):
    out = []
    check(p, lambda kind, detail: out.append((kind, detail)))
    return out


# ── 1. job title vs employer sector ──────────────────────────────────────────

def test_title_fits():
    from privpkg.generator.realism import title_fits, titles_for_employer
    assert title_fits("Registered Nurse", "hospital", CFG)
    assert not title_fits("Infirmière", "consulting", CFG)
    assert not title_fits("Lehrerin", "consulting", CFG) and not title_fits("Teacher", "financial", CFG)
    assert not title_fits("Hausärztin", "hospital", CFG)            # a GP has a practice
    assert title_fits("Software Engineer", "hospital", CFG) and title_fits("Project Manager", "consulting", CFG)
    assert title_fits("Licensed Pharmacist", "hospital", CFG)
    assert titles_for_employer(["Teacher", "Nurse", "HR Manager"], "consulting", CFG) == ["HR Manager"]


def test_generated_titles_fit_the_employer():
    from privpkg.generator.realism import title_fits
    for cc in LOCALES:
        for arch in ("parent_caregiver", "healthcare_worker", "frequent_traveler", "expat"):
            for seed in (2026,):                     # the release grid (its cities' geodata is cached)
                p = _persona(cc, arch, seed)
                assert title_fits(p.job_title, p.employer_type, CFG), (cc, arch, seed, p.job_title, p.employer)


def test_occupation_sector_check():
    from experiments.eswc.consistency_audit import check_occupation_sector
    p = {"locale": "US", "occupation": "Teacher", "employer": "Accenture"}
    assert [k for k, _ in _collect(lambda p, add: check_occupation_sector(p, add, CFG), p)] == ["occupation.sector"]
    p["occupation"] = "Project Manager"
    assert not _collect(lambda p, add: check_occupation_sector(p, add, CFG), p)


# ── 2. commute duration by mode ──────────────────────────────────────────────

def test_commute_mode_and_duration():
    from privpkg.generator.realism import commute_duration_s, commute_mode_for_distance, commute_problem
    assert commute_mode_for_distance("walking", 1400, CFG) == "walking"
    assert commute_mode_for_distance("walking", 6100, CFG) == "bicycle"
    assert commute_mode_for_distance("walking", 12000, CFG) == "public_transit"
    assert commute_duration_s("walking", 2000, 300, CFG) == pytest.approx(1440)      # 2 km at 5 km/h
    assert commute_duration_s("car", 10000, 600, CFG) == pytest.approx(750)
    for mode in ("walking", "bicycle", "public_transit", "car"):
        for d in (800, 2500) if mode == "walking" else (2000, 8000) if mode == "bicycle" else (3000, 30000):
            assert commute_problem(mode, d, commute_duration_s(mode, d, d / 10, CFG), CFG) is None, (mode, d)
    assert "walks" in commute_problem("walking", 6100, 637, CFG)
    assert commute_problem("public_transit", 1800, 200, CFG)                         # 32 km/h incl. waiting


def test_generated_commutes_are_plausible():
    from privpkg.generator.realism import commute_problem
    seen = set()
    for cc in LOCALES:
        for arch in ("academic_researcher", "parent_caregiver", "expat", "healthcare_worker", "remote_employee"):
            for seed in (2026,):
                p = _persona(cc, arch, seed)
                if p.commute_mode in ("none", None) or not p.commute_distance_m:
                    continue
                seen.add(p.commute_mode)
                assert commute_problem(p.commute_mode, p.commute_distance_m, p.commute_duration_s, CFG) is None, \
                    (cc, arch, seed, p.commute_mode, p.commute_distance_m, p.commute_duration_s)
    assert {"public_transit", "car"} <= seen


def test_commute_duration_check():
    from experiments.eswc.consistency_audit import check_commute_duration
    p = {"consistency": {"commute_mode": "walking", "commute_m": 6100.0, "commute_s": 637.0}}
    assert [k for k, _ in _collect(lambda p, add: check_commute_duration(p, add, CFG), p)] == ["commute.duration"]
    p["consistency"].update(commute_mode="bicycle", commute_s=6100 / 15 * 3.6)
    assert not _collect(lambda p, add: check_commute_duration(p, add, CFG), p)


# ── 3. names by origin ───────────────────────────────────────────────────────

def test_origin_pools_cover_every_expat_origin():
    from privpkg.generator.personas import _EXPAT_ORIGINS
    from privpkg.generator.realism import origin_name, origin_names
    for cc, pool in _EXPAT_ORIGINS.items():
        for nat in pool:
            assert nat in origin_names(), nat
            assert origin_name(nat, "female", "k") == origin_name(nat, "female", "k")
    with pytest.raises(KeyError):
        origin_name("XX", "male", "k")


def test_expats_have_origin_names_and_locals_locale_names():
    from privpkg.generator.realism import name_origin_problem
    for cc in LOCALES:
        lc = get_locale(cc)
        for arch in ("expat", "healthcare_worker", "academic_researcher", "tradesperson"):
            for seed in (2026,):
                p = _persona(cc, arch, seed)
                assert name_origin_problem(p.name, p.nationality, lc.country_code, lc.faker_locale, p.sex) is None, \
                    (cc, arch, seed, p.name, p.nationality)
                if arch == "expat":
                    assert p.nationality != cc


def test_name_origin_check():
    from experiments.eswc.consistency_audit import check_name_origin
    p = {"locale": "DE", "name": "Clemens Scheel-Drubin", "nationality": "SY", "sex": "male"}
    assert [k for k, _ in _collect(check_name_origin, p)] == ["names.origin"]
    p["name"] = "Karim Haddad"
    assert not _collect(check_name_origin, p)
    nurse = {"locale": "AT", "name": "Prof. Jovana Radl", "nationality": "AT", "sex": "female"}
    assert [k for k, _ in _collect(check_name_origin, nurse)] == ["names.origin"]


# ── 4. one drug per therapeutic class ────────────────────────────────────────

def test_medication_owner():
    from privpkg.generator.realism import drug_class, medication_owner
    conditions = DEFAULT_GEN_CONFIG.health["conditions"]
    assert drug_class("Sertraline 50mg", CFG) == drug_class("Escitalopram 10mg", CFG) == "SSRI"
    assert medication_owner(["anxiety", "migraine", "depression"], conditions, CFG) == [0, 1, 0]
    assert medication_owner(["depression", "hypertension"], conditions, CFG) == [0, 1]


def _ssri_pair_persona():
    for seed in range(1, 200):
        p = _persona("DE", "tradesperson", seed)
        if {"anxiety", "depression"} <= set(p.health_profiles):
            return p
    raise AssertionError("no persona with depression and anxiety")


def test_one_ssri_for_depression_and_anxiety():
    from rdflib import Graph, RDFS
    from privpkg.generator.finance import add_medication_refills
    from privpkg.generator.health import add_observed_signals
    from privpkg.generator.narrative import build_fallback_narrative
    from privpkg.generator.persona_facts import _conditions
    from privpkg.namespaces import PRIVPKG
    p = _ssri_pair_persona()
    meds = {c["medication"] for c in _conditions(p) if c["label"] in ("Anxiety Disorder", "Depressive Disorder")}
    assert len(meds) == 1
    g = Graph()
    narrative = build_fallback_narrative(p.archetype, p.health_profiles, p.coauthor_name, p.coauthor_org, None,
                                         locale_config=p.locale_config, seed=p.seed)
    add_observed_signals(g, p, narrative)
    labels = [str(g.value(m, RDFS.label)) for m in g.objects(None, PRIVPKG["hasMedication"])
              if not str(m).split("_")[-2] == "otc"]
    ssris = [l for l in labels if l.split()[0] in ("Sertraline", "Escitalopram")]
    assert len(ssris) == 1, labels
    f = Graph()
    add_medication_refills(f, p, narrative)
    refilled = {str(o) for o in f.objects(None, PRIVPKG["medicationLabel"])}
    assert len({l for l in refilled if l.split()[0] in ("Sertraline", "Escitalopram")}) == 1


def test_drug_class_check():
    from experiments.eswc.consistency_audit import check_drug_class
    p = {"medications": ["Escitalopram 10mg", "Sertraline 50mg", "Sumatriptan 100mg"]}
    assert [k for k, _ in _collect(lambda p, add: check_drug_class(p, add, CFG), p)] == ["health.drug_class"]
    p["medications"] = ["Sertraline 50mg", "Sumatriptan 100mg"]
    assert not _collect(lambda p, add: check_drug_class(p, add, CFG), p)


# ── 5. documents and work mail ───────────────────────────────────────────────

@pytest.mark.parametrize("a,b,dup", [
    ("job_quote.pdf", "apartment_rewiring_quote.pdf", True),
    ("invoice.pdf", "client_invoice_2024_117.pdf", True),
    ("certification.pdf", "trade_certification_register.pdf", True),
    ("warranty_record.pdf", "installation_warranty_register.xlsx", True),
    ("school_contacts.pdf", "school_contact_list.txt", True),
    ("referee_report.txt", "anonymous_peer_review_report.docx", True),
    ("shift_handover_notes.pdf", "pharmacy_shift_handover_template.docx", True),
    ("cap_table.xlsx", "lighthouse_cap_table.xlsx", True),
    ("pension_statement.pdf", "pension_statement_2024.pdf", True),
    ("pension_statement.pdf", "bank_statement.pdf", False),
    ("travel_grant_app.pdf", "courtyard_grant_application.pdf", False),
    ("lecture_slides.pptx", "architecture_seminar_slides.pptx", False),
    ("notes.txt", "meeting_notes.txt", False),
])
def test_doc_duplicates(a, b, dup):
    from privpkg.generator.realism import doc_duplicates, doc_topic
    assert doc_duplicates(doc_topic(a), [doc_topic(b)]) is dup
    assert doc_duplicates(doc_topic(b), [doc_topic(a)]) is dup


def test_template_documents_skip_writer_topics():
    from types import SimpleNamespace
    from privpkg.generator.work import narrative_documents, work_documents
    p = _persona("DE", "tradesperson", 3)
    narrative = SimpleNamespace(health_doc=None, documents=[
        {"filename": "apartment_rewiring_quote.pdf"}, {"filename": "client_invoice_2024_117.pdf"},
        {"filename": "trade_certification_register.pdf"}, {"filename": "installation_warranty_register.xlsx"},
        {"filename": "household_budget.xlsx"}, {"filename": "medication_review_notes.txt"}])
    kept, _ = narrative_documents(p, narrative)
    assert len(kept) == 6
    names = work_documents(p, narrative)
    assert "household_budget.xlsx" not in names and "medication_review_notes.txt" not in names
    assert not {"job_quote.pdf", "invoice.pdf", "certification.pdf", "warranty_record.pdf"} & set(names)
    assert "apartment_rewiring_quote.pdf" in names


def test_work_body_names_a_record():
    from privpkg.generator.realism import work_body
    parts = DEFAULT_GEN_CONFIG.communication["work_body_parts"]
    rng = random.Random(1)
    day = datetime.date(2024, 5, 15)
    records = {"date": day, "meetings": [("Sprint Review", datetime.date(2024, 5, 8)),
                                         ("Budget Call", datetime.date(2024, 9, 1))],
               "documents": ["q3_forecast.xlsx"], "project": "Project Lumen"}
    bodies = {work_body("Re: release checklist", "Tom", rng, parts, records) for _ in range(60)}
    assert all("release checklist" in b and b.endswith("Tom") for b in bodies)
    assert all(any(r in b for r in ("Sprint Review on 8 May", "q3_forecast.xlsx", "Project Lumen")) for b in bodies)
    assert not any("Budget Call" in b for b in bodies)              # not within four weeks of the mail
    assert len(bodies) > 40


def test_work_grounding_check():
    from experiments.eswc.consistency_audit import check_work_grounding
    mails = [{"subject": f"Re: item {i}", "body": "Hi, about “item”: fine. Thanks, Tom", "category": "work",
              "sender_name": "Tom Berg", "sender_role": "colleague"} for i in range(12)]
    p = {"consistency": {"emails": mails, "events": [{"name": "Sprint Review", "cat": "work"}],
                         "documents": [{"name": "q3_forecast.xlsx"}], "projects": []}}
    assert [k for k, _ in _collect(lambda p, add: check_work_grounding(p, add, CFG), p)] == ["email.work_grounding"]
    for m in mails[:8]:
        m["body"] = "Hi, about “item”: the figures are in q3_forecast.xlsx. Thanks, Tom"
    assert not _collect(lambda p, add: check_work_grounding(p, add, CFG), p)


# ── found in the Core run ────────────────────────────────────────────────────

def test_first_name_skips_a_title_without_a_dot():
    from privpkg.generator.mentions import first_name
    assert first_name("Dr Luke Moss") == first_name("Dr. Luke Moss") == "Luke"


def test_email_records_skip_purchases_the_merchant_cap_drops():
    """An email cites only a purchase the finance projection keeps (DE_expat: 19 dangling payments)."""
    from privpkg.generator.communication import email_records
    from privpkg.generator.finance import add_transactions, add_place_purchases, add_weekend_transactions, \
        cap_merchant_purchases, NEUTRAL_BUDGET
    from privpkg.generator.narrative import build_fallback_narrative
    from rdflib import Graph
    p = _persona("DE", "expat", 2026)
    nar = build_fallback_narrative(p.archetype, p.health_profiles, p.coauthor_name, p.coauthor_org, None,
                                   locale_config=p.locale_config, seed=p.seed)
    g = Graph()
    add_transactions(g, p, nar, budget=NEUTRAL_BUDGET)
    add_weekend_transactions(g, p, nar, budget=NEUTRAL_BUDGET)
    add_place_purchases(g, p, nar, budget=NEUTRAL_BUDGET)
    cap_merchant_purchases(g, p)
    kept = {str(s) for s in g.subjects()}
    recs = email_records(p, nar, nar)
    assert all(r["uri"] in kept for r in recs["purchase"] + recs["recurring"])


def test_missing_condition_sentence_names_the_diagnosis_year():
    from privpkg.generator.persona_facts import _conditions, missing_condition_sentences
    p = _persona("DE", "tradesperson", 2026)
    s = missing_condition_sentences(p, "He runs an electrical business.")
    assert all(c["diagnosed"][:4] in s for c in _conditions(p))


def test_grounded_reply_starts_each_sentence_in_upper_case():
    import re
    from privpkg.generator.realism import work_body
    parts = DEFAULT_GEN_CONFIG.communication["work_body_parts"]
    rng = random.Random(3)
    records = {"date": datetime.date(2024, 5, 15), "meetings": [], "documents": ["q3_forecast.xlsx"], "project": None}
    for _ in range(40):
        assert not re.search(r"[.!?] [a-z]", work_body("Re: release checklist", "Tom", rng, parts, records))


def test_partner_named_with_a_title():
    from privpkg.generator.contacts import stated_partner
    assert stated_partner("She lives with her partner, Prof. Amelie Sager MBA., in a flat.") == "Amelie Sager"


def test_private_relationship_names_carry_no_title():
    from privpkg.generator.names import has_title
    from privpkg.generator.persona_facts import _private
    for cc in LOCALES:
        for arch in ("healthcare_worker", "academic_researcher", "expat"):
            assert not any(has_title(r["name"]) for r in _private(_persona(cc, arch, 2026)))


def test_work_documents_leave_out_personal_library_documents():
    from types import SimpleNamespace
    from privpkg.generator.work import work_documents
    p = _persona("US", "parent_caregiver", 2026)
    names = work_documents(p, SimpleNamespace(health_doc=None, documents=[]))
    assert not any(re.search(r"(?i)child|school|extracurricular", n) for n in names)


def test_service_providers_send_no_generic_work_mail():
    import re as _re
    excl = _re.compile(DEFAULT_GEN_CONFIG.communication["work_mail_sender_exclude"])
    assert excl.search("pediatrician") and excl.search("Tax advisor") and not excl.search("team member")


def test_grounded_reply_skips_meetings_with_outsiders():
    from privpkg.generator.realism import grounded_sentence
    parts = DEFAULT_GEN_CONFIG.communication["work_body_parts"]
    day = datetime.date(2024, 3, 5)
    records = {"date": day, "meetings": [("Hiring interview with Alberto Anders", datetime.date(2024, 2, 29))],
               "documents": [], "project": None}
    assert grounded_sentence(records, random.Random(1), parts) is None


def test_lower_case_sentence_check_ignores_post_nominals():
    from experiments.eswc.consistency_audit import lower_case_sentence
    assert not lower_case_sentence("the interview with Alberto Anders B.Sc. on 29 February")
    assert not lower_case_sentence("the review with Marietta Mielcarek B.Eng. on 14 January")
    assert lower_case_sentence("I updated plan.xlsx. the numbers changed")
    assert lower_case_sentence("I updated it accordingly. is there anything else?")


def test_school_runs_are_family_events_without_a_colleague():
    from rdflib import Graph
    from privpkg.generator.calendar import add_work_calendar
    from privpkg.generator.narrative import build_fallback_narrative
    from privpkg.namespaces import PRIVPKG, SCHEMA
    p = _persona("US", "parent_caregiver", 2026)
    nar = build_fallback_narrative(p.archetype, p.health_profiles, p.coauthor_name, p.coauthor_org, None,
                                   locale_config=p.locale_config, seed=p.seed)
    g = Graph()
    add_work_calendar(g, p, nar)
    rx = re.compile(CFG["personal_event_pattern"])
    school = [e for e, n in g.subject_objects(SCHEMA["name"]) if rx.search(str(n))]
    assert school
    for e in school:
        assert str(g.value(e, PRIVPKG["eventCategory"])) == "personal"
        assert g.value(e, SCHEMA["attendee"]) is None or all("contact" not in str(a) for a in g.objects(e, SCHEMA["attendee"]))


def test_service_providers_and_organisers_are_personal_contacts():
    from privpkg.generator.contacts import role_kind
    for role in ("Teacher", "pediatrician", "Tax advisor", "Community meetup organiser", "local contact"):
        assert role_kind(role) == "personal", role
    for role in ("team member", "Community Manager", "agile coach", "physician"):
        assert role_kind(role) == "work", role
