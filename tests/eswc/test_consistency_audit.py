"""Consistency checks (task 28h): emails, contacts, pay, household, calendar, worship, narrative numbers,
and the generator rules they verify."""
from __future__ import annotations

import random

from experiments.eswc import consistency_audit as ca
from experiments.eswc.coherence_audit import shared_hobbies, stock_phrases
from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
from privpkg.generator.contacts import relation_role, role_kind
from privpkg.generator.realism import (matching_body, occupation_tier, seniority_factor, subject_cap,
                                       subject_key, worship_rule)

CFG = DEFAULT_GEN_CONFIG.realism


def consistency(**kw):
    c = {"contacts": [], "emails": [], "dangling": [], "tx": [], "rent_bills": [], "bill_payees": [],
         "sellers": [], "salary_gross": None, "relationship_status": "single", "children": [], "religion": None,
         "events": [], "visits": [], "commute_mode": None, "steps_mean": None, "sleep_mean": None}
    c.update(kw)
    return c


def persona(**kw):
    p = {"dir": "/c/US_healthcare_worker/persona_001", "locale": "US", "archetype": "healthcare_worker",
         "occupation": "Registered Nurse", "employer": "St. David's", "employer_type": "hospital", "age": 40,
         "texts": {}, "list_texts": [], "llm_story": None, "realism": {"conditions": []}}
    c = kw.pop("consistency", {})
    p.update(kw)
    p["consistency"] = consistency(**c)
    return p


def checks(p):
    out = []
    ca.check_consistency(p, lambda kind, detail: out.append((kind, detail)))
    return out


def kinds(p):
    return {k for k, _ in checks(p)}


def mail(subject, body, category="health", role=None, doctor=False, date="2024-05-01"):
    return {"subject": subject, "body": body, "category": category, "sender_role": role,
            "sender_is_doctor": doctor, "date": date}


# ── rules shared by generator and audit ──────────────────────────────────────

def test_role_kind():
    assert role_kind("partner") == "family" and role_kind("Spouse") == "family"
    assert role_kind("sibling") == "family" and role_kind("parent") == "family"
    assert role_kind("business partner") == "work" and role_kind("external partner") == "work"
    assert role_kind("gym partner") == "personal" and role_kind("travel companion") == "personal"
    assert role_kind("other parent") == "personal" and role_kind("neighbour") == "personal"
    assert role_kind("investor") == "work" and role_kind("doctor") == "doctor"
    assert relation_role("study partner") is None


def test_subject_caps():
    assert subject_key("Re: Anna — Re: happy anniversary — let's celebrate") == "happy anniversary — let's celebrate"
    assert subject_cap("happy anniversary", partnered=False, cfg=CFG) == 0
    assert subject_cap("happy anniversary", partnered=True, cfg=CFG) == 1
    assert subject_cap("Re: pension statement Q3", True, CFG) == 1
    assert subject_cap("Rota for next month", True, CFG) == 13


def test_matching_body_keeps_topic():
    rng = random.Random(1)
    bodies = ["Your payout for last week has been processed.", "Please book the inspection slot.",
              "See you on Monday."]
    for _ in range(20):
        assert matching_body("Vehicle inspection reminder", bodies, rng) == "Please book the inspection slot."


def test_occupation_pay_bands():
    assert occupation_tier("Physician Assistant", "US", CFG) == "high"
    assert occupation_tier("Registered Nurse", "US", CFG) == "medium_high"
    assert occupation_tier("Registered Nurse", "AT", CFG) == "medium"
    assert occupation_tier("Analyste financière", "FR", CFG) == "medium_high"
    assert seniority_factor(25, CFG) < seniority_factor(45, CFG)


def test_job_titles_have_pay_bands():
    import yaml
    from pathlib import Path
    employee = set(CFG["employee_archetypes"])
    from privpkg.generator.realism import gendered_title
    for cc in ("at", "de", "fr", "gb", "us"):
        d = yaml.safe_load((Path("privpkg/config/locales") / f"{cc}.yaml").read_text(encoding="utf-8"))
        for arch, titles in d["job_titles"].items():
            if arch not in employee or not isinstance(titles, list):
                continue
            for t in titles:
                for sex in ("female", "male"):
                    title = gendered_title(t, sex)
                    assert occupation_tier(title, cc.upper(), CFG), (cc, arch, title)


def test_worship_rule():
    assert worship_rule("Muslim", CFG)["place_type"] == "mosque"
    assert worship_rule("Muslim", CFG)["weekday"] == 4
    assert worship_rule("Roman Catholic", CFG)["service"] == "Sunday Mass"
    assert worship_rule("Protestant", CFG)["place_type"] == "church"


# ── email checks ─────────────────────────────────────────────────────────────

def test_pharmacy_subject_with_appointment_body():
    p = persona(consistency={"emails": [mail("Pharmacy: Sumatriptan 50mg ready for collection",
                                             "Your appointment on 2024-04-25 at Neurology has been confirmed.")]})
    assert "email.subject_body" in kinds(p)


def test_body_names_other_specialty():
    p = persona(consistency={"emails": [mail("Re: Psychiatry – Review — follow-up notes",
                                             "This is a reminder for your follow-up at Neurology.")]})
    assert "email.subject_body" in kinds(p)


def test_consistent_email_passes():
    p = persona(consistency={"emails": [mail("Pharmacy: Sertraline 50mg ready for collection",
                                             "Your prescription for Sertraline 50mg is ready for collection at CVS.")]})
    assert "email.subject_body" not in kinds(p)


def test_one_amount_for_many_merchants():
    mails = [mail(f"Payment confirmation — {m}", f"Your card payment of 225.00 USD to {m} was successful.",
                  category="financial") for m in ["Target", "Walmart", "CVS", "Costco", "Kroger", "Safeway",
                                                  "Aldi", "Trader Joe's", "Publix"]]
    p = persona(consistency={"emails": mails, "tx": [{"name": m, "cat": "shopping", "price": 1, "date": "",
                                                      "income": False} for m in
                                                     ["Target", "Walmart", "CVS", "Costco", "Kroger", "Safeway",
                                                      "Aldi", "Trader Joe's", "Publix"]]})
    assert any(k == "email.repetition" and "amount" in d for k, d in checks(p))


def test_anniversary_for_single_person():
    p = persona(consistency={"emails": [mail("Re: happy anniversary — let's celebrate", "", "personal")]})
    assert "email.repetition" in kinds(p)


def test_sender_roles():
    p = persona(archetype="student", consistency={"emails": [
        mail("Re: Study Group Session — action items", "Notes", "work", role="gym partner"),
        mail("Re: Weekend plans", "Are you free?", "personal", role="investor"),
        mail("Medication review — migraine log attached", "", "work", role="teaching assistant"),
        mail("Re: Lab results — Psychiatry", "Your lab results are ready.", "health", doctor=True)]})
    details = [d for k, d in checks(p) if k == "email.sender_role"]
    assert len(details) == 4, details


# ── contacts, references, finance ────────────────────────────────────────────

def contact(name, role, layer, org=None, iri=None):
    return {"iri": iri or f"x/persona_001_contact_{name}", "name": name, "role": role, "layer": layer,
            "org": org, "org_iri": f"x/org_{org}" if org is not None else None}


def test_contact_layers():
    p = persona(consistency={"contacts": [contact("Justin Rose", "Partner", "acquaintance", "independent"),
                                          contact("Sarah Wheeler", "sibling", "friend", "Newcastle City Council"),
                                          contact("Franz Gute", "family", "close"),
                                          contact("Anna Bauer", "neighbour", "friend", "Mayer GmbH")],
                             "dangling": ["x/persona_001_contact_narrative_3"]})
    got = checks(p)
    assert sum(1 for k, _ in got if k == "contacts.layer") >= 5
    assert ("refs.dangling", "persona_001_contact_narrative_3 is referenced but not described") in got


def test_income_band():
    p = persona(occupation="Physician Assistant", consistency={"salary_gross": 42000.0})
    assert "finance.income_band" in kinds(p)
    p = persona(occupation="Physician Assistant", age=40, consistency={"salary_gross": 12000 * 1.12 * 12})
    assert "finance.income_band" not in kinds(p)


def test_rent_payee_and_household():
    tx = [{"name": "Foncia Nice", "cat": "financial", "price": 960.0, "date": "2024-03-01", "income": False},
          {"name": "Tesco", "cat": "grocery", "price": 526.0, "date": "2024-03-01", "income": False}]
    p = persona(locale="GB", consistency={"tx": tx, "relationship_status": "single",
                                          "children": [{"birth_year": 2011, "in_household": True},
                                                       {"birth_year": 2018, "in_household": True}]})
    got = [d for k, d in checks(p) if k in ("finance.rent_payee", "finance.household")]
    assert any("Foncia" in d for d in got)
    assert any("groceries" in d for d in got) and any("child costs" in d for d in got)


# ── calendar, commute, worship ───────────────────────────────────────────────

def test_meetings_commute_worship():
    events = [{"name": "Daily Standup", "cat": "work", "start": "2024-05-06T09:00", "recurring": True, "mode": "virtual"},
              {"name": "School Drop-off (Zoom)", "cat": "work", "start": "2024-05-07T08:00", "recurring": True,
               "mode": "virtual"},
              {"name": "Muslim Service", "cat": "religious", "start": "2024-05-05T10:30", "recurring": False,
               "mode": ""}]
    visits = [{"type": "church", "name": "Evangelische Kirche", "purpose": "church", "geo": True,
               "start": f"2024-05-{d:02d}"} for d in (6, 7, 8, 9)]
    visits += [{"type": "", "name": "Indépendant", "purpose": "commute_arrive", "geo": False, "start": "2024-05-06"}]
    p = persona(archetype="entrepreneur", employer_type="self_employed", locale="DE",
                consistency={"events": events, "visits": visits, "religion": "Muslim", "commute_mode": "car"})
    got = checks(p)
    assert sum(1 for k, _ in got if k == "calendar.meetings") >= 2
    assert sum(1 for k, _ in got if k == "commute.mode") >= 2
    assert sum(1 for k, _ in got if k == "religion.worship") >= 3


# ── narrative numbers and diversity ──────────────────────────────────────────

def test_narrative_numbers():
    p = persona(llm_story={"fact_check": {}},
                texts={"backstory": "He walks roughly 7,800 daily steps and sleeps about 8 hours. "
                                    "He swims three times a week at the Südbad."},
                consistency={"steps_mean": 3374.0, "sleep_mean": 6.4,
                             "visits": [{"type": "pool", "name": "Südbad", "purpose": "pool", "geo": True,
                                         "start": "2024-05-01"}] * 2})
    assert sum(1 for k, _ in checks(p) if k == "narrative.numbers") == 3


def test_narrative_wording():
    p = persona(llm_story={"fact_check": {}}, texts={"backstory": "He has no children and a hybrid job."},
                realism={"conditions": [{"key": "migraine", "label": "Migraine"}]})
    got = [k for k, _ in checks(p)]
    assert got.count("narrative.wording") == 2 and "narrative.conditions" in got


def test_stock_phrases_and_hobbies():
    text = "He becomes more sedentary when stressed and plays chess with friends on Sundays."
    ps = [{"texts": {"backstory": text + f" Unique {i}."}, "list_texts": []} for i in range(6)]
    assert stock_phrases(ps)
    assert ("chess", 6) in shared_hobbies(ps)


# ── generator: built personas pass the consistency and realism checks ───────

import pytest


@pytest.mark.parametrize("archetype,seed", [("gig_worker", 3), ("parent_caregiver", 5),
                                            ("entrepreneur", 7), ("healthcare_worker", 11)])
def test_generated_persona_is_consistent(tmp_path, archetype, seed):
    from experiments.eswc.coherence_audit import _cities, _metros, check_persona, extract
    from privpkg.generator.main import generate
    out = tmp_path / f"AT_{archetype}"     # the audit reads the locale from the group directory
    generate(out, count=1, seed=seed, archetype=archetype, use_llm_narrative=False,
             sensor_days=30, per_persona_dirs=True)
    pdir = next(out.glob("persona_*"))
    p = extract(pdir)
    found = [v for v in check_persona(p, _cities(), _metros())
             if v["check"].split(".")[0] in ("email", "contacts", "refs", "commute", "religion", "documents",
                                             "labels")
             or v["check"] in ("health.clinic", "health.score_phase", "finance.extra_salary", "finance.payment_visit")
             or v["check"] in ("finance.income_band", "finance.rent_payee", "finance.household",
                               "calendar.meetings")]
    assert not found, found[:5]
