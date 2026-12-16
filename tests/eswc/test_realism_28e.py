"""French and German job titles in the feminine form for women, a plausible yearly volume of work
mail per occupation, and SSRIs indicated for both depression and anxiety in the background graph."""
from __future__ import annotations

import re

import pytest
from rdflib import Graph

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


def _collect(check, p, *args):
    out = []
    check(p, lambda kind, detail: out.append((kind, detail)), *args)
    return out


# ── 1. feminine job titles ───────────────────────────────────────────────────

#: Masculine words that have a distinct feminine form (a woman is never "Directeur" or "Doktorand").
MASCULINE = {
    "FR": r"\b(?:Directeur|Chercheur|Chargé|Développeur|Ingénieur|Chef|Consultant|Chauffeur|Livreur|Coursier"
          r"|Étudiant|Doctorant|Fondateur|Cofondateur|Enseignant|Infirmier|Électricien|Plombier|Charpentier"
          r"|Pharmacien|Technicien|Traducteur|Créateur|financier|Retraité|diplômé"
          r"|postdoctoral|indépendant)\b",
    "DE": r"\b(?:Juniorprofessor|Postdoktorand|Wissenschaftlicher|Mitarbeiter|Unternehmensberater|Student"
          r"|Doktorand|Hausarzt|Krankenpfleger|Apotheker|Physiotherapeut|Rentner|Designer|Berater|Entwickler"
          r"|Übersetzer|Lieferfahrer|Fahrer|Kurier|Paketbote|Softwareentwickler|Projektmanager|Lehrer"
          r"|Sachbearbeiter|Elektriker|Klempner|Tischler|Heizungsinstallateur|Maler|Gründer|Mitgründer"
          r"|Geschäftsführer|Finanzanalyst|Produktmanager|Freiberuflicher|Selbständiger)\b",
}


@pytest.mark.parametrize("cc", ["FR", "DE"])
def test_feminine_titles_have_no_masculine_word(cc):
    from privpkg.generator.realism import gendered_title
    for arch, titles in get_locale(cc).archetype_job_titles.items():
        for t in titles:
            fem = gendered_title(t, "female")
            assert not re.search(MASCULINE[cc], fem), (cc, arch, t, fem)


def _classes(title: str, cc: str, arch: str) -> tuple:
    """Everything the generator and the audits derive from a job title."""
    from privpkg.generator.phases import _student_level
    from privpkg.generator.realism import gig_title_fits, occupation_tier, title_fits, work_mail_cap
    lc = get_locale(cc)
    occ_rules = DEFAULT_GEN_CONFIG.calendar.get("recurring_meetings_by_occupation", [])
    occ_rule = next((i for i, r in enumerate(occ_rules) if re.search(r["pattern"], title)), None)
    gig = tuple(gig_title_fits(title, e, CFG) for e in (lc.employer_pools.get("platform") or []))
    return (tuple(title_fits(title, t, CFG) for t in sorted(lc.employer_pools)), occupation_tier(title, cc, CFG),
            bool(re.search(CFG["driving_title_pattern"], title)), occ_rule, _student_level(title), gig,
            work_mail_cap(title, arch, CFG))


@pytest.mark.parametrize("cc", LOCALES)
def test_title_rules_treat_both_forms_alike(cc):
    """Pay band, sector, driving, meeting series, student level, platform and mail cap do not depend on
    the grammatical gender of the title."""
    from privpkg.generator.realism import gendered_title
    for arch, titles in get_locale(cc).archetype_job_titles.items():
        for t in titles:
            m, f = gendered_title(t, "male"), gendered_title(t, "female")
            assert _classes(m, cc, arch) == _classes(f, cc, arch), (cc, arch, m, f)


def test_title_sector_pool_uses_resolved_forms():
    from privpkg.generator.realism import titles_for_employer
    assert titles_for_employer(["Consultant|Consultante", "Chef de projet|Cheffe de projet"], "hospital",
                               CFG) == ["Chef de projet|Cheffe de projet"]


def test_women_get_the_feminine_title():
    from privpkg.generator.personas import PersonaFactory
    seen = 0
    for cc in ("FR", "DE"):
        for arch in DEFAULT_GEN_CONFIG.archetypes:
            p = PersonaFactory(seed=2026, locale_config=get_locale(cc)).generate(arch)   # the release grid
            if p.sex == "female":
                seen += 1
                assert not re.search(MASCULINE[cc], p.job_title), (cc, arch, p.job_title)
    assert seen > 5


def test_masculine_title_check():
    from experiments.eswc.consistency_audit import check_labels
    base = {"locale": "FR", "archetype": "academic_researcher", "employer": "CNRS"}
    assert ("labels.gender", "occupation 'Directeur de recherche' is the masculine form for a woman") in \
        _collect(check_labels, {**base, "occupation": "Directeur de recherche", "sex": "female"})
    assert not _collect(check_labels, {**base, "occupation": "Directrice de recherche", "sex": "female"})
    assert not _collect(check_labels, {**base, "occupation": "Directeur de recherche", "sex": "male"})
    assert not _collect(check_labels, {**base, "occupation": "Maître de conférences", "sex": "female"})


# ── 2. work mail per year ────────────────────────────────────────────────────

def test_work_mail_cap_by_title_then_archetype():
    from privpkg.generator.realism import work_mail_cap
    assert work_mail_cap("Registered Nurse", "parent_caregiver", CFG) < work_mail_cap("Software Engineer",
                                                                                     "parent_caregiver", CFG)
    assert work_mail_cap("Courier", "gig_worker", CFG) <= 150
    assert work_mail_cap("Retired", "retiree", CFG) == 0
    for arch in DEFAULT_GEN_CONFIG.archetypes:
        assert work_mail_cap("Anything", arch, CFG) <= 500, arch


def _work_threads(cc, arch, seed=2026):
    from privpkg.generator.communication import add_email_threads
    from privpkg.generator.narrative import build_fallback_narrative
    from privpkg.generator.personas import PersonaFactory
    from privpkg.namespaces import PRIVPKG
    p = PersonaFactory(seed=seed, locale_config=get_locale(cc)).generate(arch)
    nar = build_fallback_narrative(p.archetype, p.health_profiles, p.coauthor_name, p.coauthor_org, None,
                                   locale_config=p.locale_config, seed=p.seed)
    nar.social_character = {"communication_style": "email_heavy"}
    g = Graph()
    meetings = [{"name": f"Team Sync ({i})", "date": p.generation_config.timeline_anchor, "uri": f"urn:m{i}"}
                for i in range(30)]
    add_email_threads(g, p, nar, placed_events=([], meetings, []))
    cats = [str(o) for o in g.objects(None, PRIVPKG["emailCategory"])]
    return p, cats


@pytest.mark.parametrize("cc,arch", [("FR", "academic_researcher"), ("US", "remote_employee"),
                                     ("AT", "gig_worker"), ("DE", "entrepreneur")])
def test_work_mail_stays_under_the_cap(cc, arch):
    from privpkg.generator.realism import work_mail_cap
    p, cats = _work_threads(cc, arch)
    years = p.generation_config.timeline_window / 365
    assert cats, "no email category recorded"
    assert cats.count("work") <= work_mail_cap(p.job_title, arch, CFG) * years + 0.5, (p.job_title, cats.count("work"))
    assert len(cats) <= 1.4 * work_mail_cap(p.job_title, arch, CFG) * years / 0.45 + 60


def test_email_band_scales_to_the_work_mail_cap():
    from privpkg.generator.communication import _category_mix, email_band
    hi = CFG["email_volume_clamp"][1]
    for arch in DEFAULT_GEN_CONFIG.archetypes:
        lo_b, hi_b = email_band(arch, "Anything", DEFAULT_GEN_CONFIG)
        raw = DEFAULT_GEN_CONFIG.communication["email_threads_per_90days"][arch]
        assert lo_b / hi_b == pytest.approx(raw[0] / raw[1]) and hi_b <= raw[1]
        share = _category_mix(arch).get("work", 0)
        assert share * hi_b * hi * 365 / 90 <= work_mail_cap_for("Anything", arch) + 1e-6


def work_mail_cap_for(title, arch):
    from privpkg.generator.realism import work_mail_cap
    return work_mail_cap(title, arch, CFG)


def test_work_volume_check():
    from experiments.eswc.consistency_audit import check_work_volume
    emails = [{"category": "work"}] * 700 + [{"category": "personal"}] * 300
    p = {"archetype": "academic_researcher", "occupation": "Directrice de recherche",
         "consistency": {"emails": emails}}
    out = _collect(check_work_volume, p, CFG)
    assert out and out[0][0] == "email.work_volume"
    p["consistency"]["emails"] = emails[300:]
    assert not _collect(check_work_volume, p, CFG)


# ── 3. background KG: SSRIs for both depression and anxiety ─────────────────

def test_ssris_indicate_depression_and_anxiety():
    from privpkg.config.background_facts import DEFAULT_BACKGROUND_TTL
    from privpkg.namespaces import BACKGROUND as DATA, PRIVPKG
    g = Graph().parse(str(DEFAULT_BACKGROUND_TTL), format="turtle")
    conds = DEFAULT_GEN_CONFIG.health["conditions"]
    for rx in ("rx_escitalopram", "rx_sertraline"):
        got = set(g.objects(DATA[rx], PRIVPKG["indicatesCondition"]))
        assert got == {DATA[f"condition_{conds[c]['snomed']}"] for c in ("depression", "anxiety")}, rx


def test_each_condition_keeps_its_prescribed_drug():
    """A condition several drugs indicate is treated with the drug generation.yaml names (unchanged data)."""
    conds = DEFAULT_GEN_CONFIG.health["conditions"]
    assert (conds["depression"]["rx_code"], conds["depression"]["rx_label"]) == ("rx_escitalopram", "Escitalopram 10mg")
    assert (conds["anxiety"]["rx_code"], conds["anxiety"]["rx_label"]) == ("rx_sertraline", "Sertraline 50mg")


def test_ambiguous_drug_without_a_choice_fails(tmp_path, monkeypatch):
    from privpkg.config import generation_config as gcm
    d = {"health": {"conditions": {"depression": {"snomed": "35489007"}}}}
    with pytest.raises(ValueError, match="several medications"):
        gcm._merge_condition_facts(d)
    d = {"health": {"conditions": {"depression": {"snomed": "35489007", "rx_code": "rx_metformin"}}}}
    with pytest.raises(ValueError, match="does not indicate"):
        gcm._merge_condition_facts(d)
