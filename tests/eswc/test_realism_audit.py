"""Realism checks of the coherence audit: travel, budget, merchants, income, housing, templates, health."""
from __future__ import annotations

import datetime

from experiments.eswc import realism_audit as ra
from privpkg.generator.realism import gendered_title, gig_title_fits, utility_provider
from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
from privpkg.config.locale_config import get_locale
from privpkg.geo import gazetteer

D = datetime.date


def realism(**kw):
    r = {"home_geo": (48.20, 15.63), "trips": [], "income": {"scholarship": 8640.0, "family_support": 5760.0},
         "income_names": {}, "spend": 13000.0, "merchants": {}, "pool_housing": 0,
         "utilities": {"electricity": ["EVN"], "water": ["Stadtwerke St. Pölten"],
                       "internet": ["A1 Telekom"], "rent": ["Studentenheim – Miete"]},
         "rent_months": {"2024-03": 1}, "subjects": [], "projects": [], "docs": [], "work_mode": None,
         "conditions": [], "refills": {}, "appointments": [], "doctors": ["Dr. Milan Varga"],
         "sick_leaves": [], "last_activity": "2025-02-01", "first_activity": "2024-02-01", "tenure": None}
    r.update(kw)
    return r


def persona(**kw):
    p = {"dir": "/c/AT_student/persona_001", "locale": "AT", "archetype": "student", "home_city": "Sankt Pölten",
         "employer": None, "occupation": "Master Student", "age": 23, "tenure": ["student_hall"], "field": "Law",
         "texts": {}, "list_texts": [], "llm_story": None, "realism": realism()}
    realism_kw = kw.pop("realism", {})
    p.update(kw)
    p["realism"] = realism(**realism_kw)
    return p


def checks(p):
    out = []
    ra.check_realism(p, lambda kind, detail: out.append((kind, detail)))
    return out


def kinds(p):
    return sorted({k for k, _ in checks(p)})


def trip(dest, mode, purpose="leisure", lodging=True, carrier=None, start="2024-06-10", end="2024-06-14"):
    return {"iri": f"t_{dest}", "dest": dest, "start": start, "end": end, "purpose": purpose, "mode": mode,
            "lodging": lodging, "carrier": carrier}


def test_clean_student_has_no_violation():
    assert checks(persona()) == []


def test_mode_follows_distance_and_water():
    assert kinds(persona(realism={"trips": [trip("Vienna, Austria", "flight")]})) == ["travel.mode"]
    assert kinds(persona(realism={"trips": [trip("Mallorca, Spain", "train")]})) == ["travel.mode"]
    assert kinds(persona(realism={"trips": [trip("Lisbon, Portugal", "flight", carrier="ÖBB")]})) == ["travel.mode"]
    assert checks(persona(realism={"trips": [trip("Salzburg, Austria", "train", carrier="ÖBB"),
                                             trip("Lisbon, Portugal", "flight", carrier="easyJet")]})) == []


def test_local_trip_with_lodging_and_purpose():
    assert kinds(persona(realism={"trips": [trip("Sankt Pölten Neurology Centre", "train", "medical")]})) \
        == ["travel.local_trip"]
    assert kinds(persona(realism={"trips": [trip("Munich, Germany", "train", "conference")]})) == ["travel.purpose"]
    assert checks(persona(archetype="academic_researcher", employer="Uni Wien",
                          realism={"income": {"salary": 30000.0}, "spend": 25000.0,
                                   "utilities": {}, "trips": [trip("Munich, Germany", "train", "conference")]})) == []


def test_narrative_travel_months_and_cities_must_be_trips():
    p = persona(llm_story={"fact_check": None},
                texts={"backstory": "She travels to Linz for a conference in March.", "personal": None},
                realism={"trips": [trip("Salzburg, Austria", "train")]})
    details = [d for k, d in checks(p) if k == "narrative.travel"]
    assert any("March" in d for d in details) and any("Linz" in d for d in details)
    ok = persona(llm_story={"fact_check": None},
                 texts={"backstory": "She takes the train to Salzburg in June."},
                 realism={"trips": [trip("Salzburg, Austria", "train")]})
    assert checks(ok) == []


def test_budget_band_and_income_categories():
    assert kinds(persona(realism={"spend": 43000.0})) == ["finance.budget"]
    assert kinds(persona(archetype="gig_worker", employer="Mjam", occupation="Food Delivery Rider",
                         tenure=["rental"],
                         realism={"income": {"salary": 14400.0}, "spend": 12000.0,
                                  "utilities": {"rent": ["Hausverwaltung – Miete"]}})) == ["finance.income"]


def test_merchant_caps():
    m = {"Steirereck|restaurant": {"n": 34, "sum": 14625.0, "cat": "restaurant", "recurring": False},
         "Spotify Student|streaming": {"n": 126, "sum": 684.0, "cat": "streaming", "recurring": True},
         "Kwik Fit|other": {"n": 51, "sum": 11521.0, "cat": "other", "recurring": False},
         "Billa|grocery": {"n": 120, "sum": 4000.0, "cat": "grocery", "recurring": True}}
    flagged = {d.split(" (")[0] for k, d in checks(persona(realism={"merchants": m})) if k == "finance.merchants"}
    assert flagged == {"Steirereck", "Spotify Student", "Kwik Fit"}


def test_housing_payees():
    r = {"utilities": {"water": ["Wien Kanal", "Stadtwerke St. Pölten"], "rent": ["Wiener Wohnen"]},
         "rent_months": {"2024-05": 4}, "pool_housing": 3}
    details = [d for k, d in checks(persona(realism=r)) if k == "finance.housing"]
    assert len(details) == 5   # rent payee, two water payees, wrong water payee, 4 rents a month, card rent
    assert utility_provider(get_locale("GB"), "Newcastle", "water") == "Northumbrian Water"
    assert utility_provider(get_locale("AT"), "Mödling", "water") == "Wasserversorgung Mödling"
    assert utility_provider(get_locale("AT"), "Mödling", "electricity") == "Wien Energie"


def test_archetype_templates():
    r = {"subjects": ["Your salary slip for this month", "Re: pension statement Q3", "Re: Lecture — notes"],
         "docs": [{"name": "lab_report.pdf", "about": "laboratory report", "projects": [], "sensitivity": "normal"}],
         "projects": []}
    details = [d for k, d in checks(persona(realism=r)) if k == "archetype.templates"]
    assert len(details) == 3
    retiree = persona(archetype="retiree", age=77, tenure=["rental"],
                      realism={"income": {"pension": 22800.0}, "spend": 20000.0, "utilities": {},
                               "subjects": ["Re: sick note for employer"], "projects": ["p0"], "work_mode": "remote"})
    assert len([1 for k, _ in checks(retiree) if k == "archetype.templates"]) == 3


def test_gig_titles_and_gendered_labels():
    cfg = DEFAULT_GEN_CONFIG.realism
    assert not gig_title_fits("Rideshare Driver", "Just Eat UK", cfg)
    assert gig_title_fits("Food Delivery Driver", "Just Eat UK", cfg)
    assert not gig_title_fits("Paketbote", "Lieferando (Just Eat)", cfg)
    assert gig_title_fits("Courier", "Amazon Flex UK", cfg)
    assert gendered_title("Rentner/in", "female") == "Rentnerin"
    assert gendered_title("Paketbote/in", "female") == "Paketbotin"
    assert gendered_title("Livreur/se", "female") == "Livreuse"
    assert gendered_title("Étudiant(e) en master", "male") == "Étudiant en master"
    assert gendered_title("Coursier/ère", "female") == "Coursière"


def test_health_phases_medication_doctors_appointments_leave():
    cond = {"key": "migraine", "label": "Migraine", "status": "active", "onset": "2017-01-01",
            "phases": [(D(2017, 1, 1), D(2017, 3, 1), "active"), (D(2017, 3, 1), D(2017, 9, 27), "remission")]}
    details = [d for k, d in checks(persona(realism={"conditions": [cond]})) if k == "health.phases"]
    assert len(details) == 2      # ends before the window, ends in remission while active
    chronic = {"key": "diabetes", "label": "Type 2 Diabetes Mellitus", "status": "remission", "onset": "2017-01-01",
               "phases": []}
    rem = {"key": "migraine", "label": "Migraine", "status": "remission", "onset": "2017-01-01", "phases": []}
    r = {"conditions": [chronic, rem], "refills": {"Sumatriptan 100mg": [D(2024, m, 1) for m in range(1, 13)]},
         "doctors": ["Dr. Milan Varga", "Claudia Winter"],
         "appointments": [{"name": "Cardiology – Follow-up", "specialty": "Cardiovascular", "gp": False},
                          {"name": "Neurology – Review", "specialty": "Neurologic", "gp": True}],
         "sick_leaves": [(D(2024, 10, 5), D(2024, 10, 20)), (D(2024, 10, 20), D(2024, 10, 28))]}
    got = sorted(k for k, _ in checks(persona(realism=r)))
    assert got.count("health.medication") == 2
    assert got.count("health.doctors") == 1
    assert got.count("health.appointments") == 2
    assert got.count("health.sick_leave") == 2   # adjacent leaves; a student has no sick leave (28h)


def test_gazetteer_modes():
    vienna, mallorca, london = (gazetteer.lookup(x) for x in ("Vienna", "Mallorca, Spain", "London"))
    assert gazetteer.lookup("Graz Neurology Centre").name == "Graz"
    assert gazetteer.lookup("Lisbonne").name == "Lisbon"
    assert gazetteer.plausible_modes(60, "AT", vienna) == gazetteer.GROUND_MODES
    assert gazetteer.plausible_modes(900, "DE", mallorca) == ("flight",)
    assert gazetteer.crossing("FR", london) == "none"
    assert gazetteer.crossing("GB", gazetteer.lookup("Barcelona")) == "sea"
    assert gazetteer.plausible_modes(1300, "AT", london) == ("flight",)


def test_street_number_order_follows_the_locale():
    from privpkg.generator.realism import street_line
    assert street_line("GB", "Beaufront Gardens", "13") == "13 Beaufront Gardens"
    assert street_line("AT", "Herrengasse", "7") == "Herrengasse 7"
    assert kinds(persona(locale="GB", home_city="Newcastle", realism={"street": "Beaufront Gardens 13"})) \
        == ["finance.housing", "locale.address"]


def test_carriers_follow_the_route():
    from privpkg.generator.realism import carrier_fits
    cfg = DEFAULT_GEN_CONFIG.realism
    assert not carrier_fits("Eurostar", "train", "FR", "FR", False, cfg)
    assert carrier_fits("Eurostar", "train", "FR", "GB", False, cfg)
    assert not carrier_fits("WESTbahn", "train", "AT", "DE", False, cfg)
    assert not carrier_fits("Ryanair", "flight", "AT", "AE", True, cfg)
    assert gendered_title("Fondateur/rice & PDG", "female") == "Fondatrice & PDG"
    assert kinds(persona(realism={"trips": [trip("Munich, Germany", "train", carrier="WESTbahn")]})) \
        == ["travel.mode"]


def test_employer_is_in_the_home_city():
    def employer_kinds(**kw):
        return [k for k in kinds(persona(**kw)) if k == "employer.city"]
    assert employer_kinds(locale="US", home_city="Austin", employer="Johns Hopkins Hospital",
                          archetype="healthcare_worker") == ["employer.city"]
    assert employer_kinds(locale="US", home_city="Boston", employer="Massachusetts General Hospital",
                          archetype="healthcare_worker") == []
    lc = get_locale("AT")     # a commuter town counts as its city
    town = next(t["name"] for towns in lc.satellite_towns.get("Vienna", {}).values() for t in towns)
    assert employer_kinds(home_city=town, employer="TU Wien", archetype="academic_researcher") == []
    assert employer_kinds(locale="US", home_city="Austin", employer="McKinsey & Company") == []   # a branch network


def test_city_bound_employers_are_all_pinned():
    cfg = DEFAULT_GEN_CONFIG.realism
    bound = set(cfg["city_bound_employer_types"])
    for cc in ("AT", "DE", "FR", "GB", "US"):
        lc = get_locale(cc)
        for kind, pool in lc.employer_pools.items():
            for e in pool:
                if kind in bound and e and e not in cfg["nationwide_employers"]:
                    assert e in lc.employer_cities, (cc, kind, e)


def test_carriers_serve_the_route():
    from privpkg.generator.realism import carrier_fits, metro_cities
    cfg = DEFAULT_GEN_CONFIG.realism

    def fits(carrier, mode, cc, home, dest, dist, **kw):
        d = gazetteer.lookup(dest)
        return carrier_fits(carrier, mode, cc, d.cc, kw.get("far", False), cfg,
                            metro_cities(get_locale(cc), home), d.name, dist)
    assert not fits("Avanti West Coast", "train", "GB", "Newcastle", "Manchester", 200)
    assert fits("Avanti West Coast", "train", "GB", "London", "Manchester", 260)
    assert fits("LNER", "train", "GB", "Newcastle", "London", 400)
    assert not fits("WESTbahn", "train", "AT", "Graz", "Linz", 140)
    assert fits("WESTbahn", "train", "AT", "Vienna", "Salzburg", 250)
    assert not fits("Ryanair", "flight", "GB", "London", "Edinburgh", 530)
    assert not fits("Lufthansa", "flight", "AT", "Vienna", "Innsbruck", 390)
    assert not fits("Virgin Atlantic", "flight", "GB", "London", "Tokyo", 9600, far=True)
    assert not fits("TER Régional", "train", "FR", "Paris", "Marseille", 660)
    # the audit flags an impossible pair
    t = trip("Manchester", "train", carrier="Avanti West Coast")
    got = [k for k in kinds(persona(locale="GB", home_city="Newcastle", realism={"trips": [t]})) if k == "travel.mode"]
    assert got == ["travel.mode"]


def test_network_cities_are_in_the_gazetteer():
    for name, net in DEFAULT_GEN_CONFIG.realism["carrier_networks"].items():
        for city in net.get("cities", []):
            assert gazetteer.lookup(city) is not None, (name, city)


def test_generic_merchant_names_are_flagged():
    m = {"n": 3, "sum": 90.0, "cat": "entertainment", "recurring": False}
    bad = [k for k in kinds(persona(realism={"merchants": {"Cinema|entertainment": m}}))
           if k == "finance.generic_merchant"]
    assert bad == ["finance.generic_merchant"]
    assert not [k for k in kinds(persona(realism={"merchants": {"Cineplexx|entertainment": m}}))
                if k == "finance.generic_merchant"]
    assert [k for k in kinds(persona(realism={"merchants": {"Shop Locally|shopping": m}}))
            if k == "finance.generic_merchant"]


def test_every_generic_label_of_the_pools_has_names_in_every_locale():
    from privpkg.generator.realism import is_generic_merchant, named_merchant
    labels = {t["merchant"] for pool in DEFAULT_GEN_CONFIG.finance["archetype_weekend_transactions"].values()
              for t in pool}
    for cc in ("AT", "DE", "FR", "GB", "US"):
        lc = get_locale(cc)
        labels |= {t["merchant"] for pool in lc.archetype_transactions.values() for t in pool}
        for label in sorted(labels):
            if is_generic_merchant(label):
                name = named_merchant(label, cc, 7)
                assert name != label and not is_generic_merchant(name), (cc, label)
    assert named_merchant("Cinema", "AT", 7) == named_merchant("Cinema", "AT", 7)
    assert named_merchant("Billa", "AT", 7) == "Billa"
