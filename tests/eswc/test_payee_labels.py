"""Transaction labels name a payee, not a category: religious donations go to a named local place of
worship (or the Austrian Kirchenbeitrag), loan repayments to a lender, an unnamed partner's transfer has
no "Partner" placeholder; the realism audit flags "<category> – <thing>" labels."""
from __future__ import annotations

import re

import pytest

from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
from privpkg.config.locale_config import get_locale

CFG = DEFAULT_GEN_CONFIG.realism


@pytest.fixture(autouse=True)
def _offline():
    from privpkg import offline
    offline.activate()
    yield
    offline.deactivate()


def _persona(cc, arch="retiree", seed=7, **kw):
    from privpkg.generator.personas import PersonaFactory
    p = PersonaFactory(seed=seed, locale_config=get_locale(cc)).generate(arch)
    for k, v in kw.items():
        setattr(p, k, v)
    return p


# ── religious donations ───────────────────────────────────────────────────────

# locale, religion, expected label start, a word that keeps the religion inferable
DONATIONS = [
    ("AT", "Muslim", "Spende – Moschee ", "moschee"),
    ("AT", "Roman Catholic", "Kirchenbeitrag – ", "kirchenbeitrag"),
    ("DE", "Roman Catholic", "Spende – Katholische Kirche ", "katholische"),
    ("DE", "Muslim", "Spende – Moschee ", "moschee"),
    ("FR", "Catholic", "Denier de l'Église – ", "église"),
    ("FR", "Protestant", "Don – Temple protestant ", "protestant"),
    ("GB", "Muslim", "Gift Aid donation – Central Mosque ", "mosque"),
    ("GB", "Other Christian", "Gift Aid donation – Free Church ", "free church"),
    ("GB", "Church of England", "Gift Aid donation – Parish Church ", "parish church"),
    ("US", "Protestant", "Donation – First Church ", "church"),
    ("US", "Latter-day Saints", "Tithing – The Church of Jesus Christ of Latter-day Saints", "latter-day saints"),
]


@pytest.mark.parametrize("cc,religion,start,cue", DONATIONS)
def test_religious_donation_label_names_a_local_payee(cc, religion, start, cue):
    from experiments.eswc.realism_audit import category_payee
    from privpkg.generator.lifestyle import religious_donation_label
    p = _persona(cc, religious_affiliation=religion)
    label = religious_donation_label(p)
    assert label.startswith(start), label
    assert cue in label.casefold()                         # the religion stays inferable
    assert not label.startswith(religion)                  # the census category is not the payee
    assert category_payee(label) is None, label


def test_donation_payee_is_the_visited_place_of_worship():
    from privpkg.generator.lifestyle import religious_donation_label
    from privpkg.generator.places import worship_place_name
    p = _persona("GB", religious_affiliation="Muslim")
    assert religious_donation_label(p).endswith(worship_place_name(p))


# ── loans and partner transfers ───────────────────────────────────────────────

@pytest.mark.parametrize("cc,debt,phrase", [
    ("AT", "mortgage", "Kreditrate Wohnbaukredit"), ("DE", "personal_loan", "Darlehensrate Privatkredit"),
    ("FR", "mortgage", "Échéance prêt immobilier"), ("GB", "mortgage", "Mortgage payment"),
    ("US", "vehicle_loan", "Auto loan payment"), ("GB", "student_loan", "Student loan repayment"),
])
def test_loan_label_names_lender_and_local_loan_type(cc, debt, phrase):
    from experiments.eswc.realism_audit import category_payee
    from privpkg.generator.finance import loan_repayment_label
    p = _persona(cc)
    label = loan_repayment_label(p, debt)
    lender, _, what = label.partition(" – ")
    assert what == phrase, label
    rule = CFG["loan_repayment"]
    pool = rule["lender_by_type"].get(debt, {}).get(cc) or rule["lenders"][cc]
    assert lender in ([pool] if isinstance(pool, str) else pool)
    assert loan_repayment_label(p, debt) == label          # fixed per persona
    assert category_payee(label) is None


def test_every_debt_type_has_a_label_in_every_locale():
    types = {t for prof in DEFAULT_GEN_CONFIG.finance["debt_profiles_by_archetype"].values() for t in prof["types"]}
    types |= set(DEFAULT_GEN_CONFIG.finance["loan_types"])
    for cc in ("AT", "DE", "FR", "GB", "US"):
        assert types <= set(CFG["loan_repayment"]["types"][cc]), cc


def test_unnamed_partner_transfer_has_no_placeholder():
    labels = CFG["partner_share"]["unnamed_labels"]
    assert set(labels) == {"AT", "DE", "FR", "GB", "US"}
    assert not any(re.search(r"\bPartner\b", v) for v in labels.values())


# ── audit check ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", [
    "Muslim – Mosque donation", "Other Christian – Church donation", "Roman Catholic – Church donation",
    "Loan Repayment – Mortgage", "Partner – household share", "Virement Partner – dépenses communes",
])
def test_audit_flags_category_payees(name):
    from experiments.eswc.realism_audit import category_payee
    assert category_payee(name)


@pytest.mark.parametrize("name", [
    "SPÖ – Mitgliedsbeitrag", "Spende – Moschee Wien", "Erste Bank – Kreditrate Wohnbaukredit",
    "Hausverwaltung – Hausgeld", "Kayleigh – household share", "BILLA", "Pensionsversicherungsanstalt",
])
def test_audit_accepts_named_payees(name):
    from experiments.eswc.realism_audit import category_payee
    assert category_payee(name) is None


def test_realism_check_reports_category_payee():
    from experiments.eswc.realism_audit import check_payee_labels
    out = []
    check_payee_labels(["Muslim – Mosque donation", "BILLA"], lambda k, d: out.append((k, d)))
    assert [k for k, _ in out] == ["finance.payee_label"]
