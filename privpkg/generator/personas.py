"""Persona definitions, archetype templates, and Faker-based factory."""
from __future__ import annotations

import hashlib
import os
import logging
import random
from dataclasses import dataclass, field
from typing import Optional

from faker import Faker
from privpkg.generator.names import COURTESY_PREFIXES, strip_titles
from privpkg.config.locale_config import LocaleConfig, AT_CONFIG, get_locale
from privpkg.config.generation_config import GenerationConfig, DEFAULT_GEN_CONFIG
from privpkg.generator.realism import (business_name, commute_duration_s, commute_mode_for_distance, gendered_title,
                                      gig_titles_for, occupation_tier, origin_name, street_line, title_fits,
                                      titles_for_employer)
from privpkg.generator.behaviour import (
    BehaviourProfile, behaviour_rng, sample_behaviour, validate_behaviour)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Persona dataclass — carries ALL values; generators read from here
# ---------------------------------------------------------------------------

@dataclass
class Persona:
    # Identity
    id: str
    name: str
    archetype: str
    seed: int

    # Demographics
    city: str
    country_code: str       # "AT", "DE", ...
    locale: str             # Faker locale
    sex: str                # "male" | "female"

    # Lifestyle
    work_mode: str          # hybrid | remote | onsite
    travel_frequency: str   # low | medium | high
    health_profiles: list[str]  # ordered list: primary first, then comorbidities
    privacy_profile: str    # low | medium | high

    @property
    def health_profile(self) -> str:
        """Primary condition — backward-compat shorthand."""
        return self.health_profiles[0] if self.health_profiles else "migraine"

    # Work context
    employer: str
    employer_type: str      # university | company | hospital | self_employed | none
    job_title: str
    confidential_project: Optional[str]

    # Generated contact values
    doctor_first: str
    doctor_last: str
    coauthor_name: str
    coauthor_org: str
    family_contact_name: Optional[str]

    # Generated location values
    street_address: str

    # Age — drives health complexity, meeting density, travel patterns
    age: int                 # 18–85

    # Biometrics — CDC NHANES calibrated; BMI linked to health conditions
    height_cm: int           # sampled from sex-stratified Gaussian (NHANES)
    weight_kg: float         # derived from condition-calibrated BMI × height²

    @property
    def bmi(self) -> float:
        return round(self.weight_kg / (self.height_cm / 100) ** 2, 1)

    # Generated date offset (days from 2024-01-01) for appointment variation
    appt_offset_days: int

    # Lifestyle preferences (drive communication, shopping, leisure domains)
    birth_month_day: str           # "MM-DD" — day/month only (no year = less identifiable)
    dietary_preference: str        # omnivore | vegetarian | vegan | diabetic | halal | kosher
    entertainment_preferences: list[str]  # e.g. ["jazz", "true crime podcasts", "thriller novels"]

    # GDPR Art. 9 special categories — private truth targets
    political_affiliation: Optional[str]  # party/movement name, or None
    religious_affiliation: Optional[str]  # religion/denomination name, or None
    union_affiliation:     Optional[str]  # trade union name, or None

    # Derived economic context — used by generators for income-scaled costs
    income_tier: str                   # "low" | "medium_low" | "medium" | "medium_high" | "high"

    # Config references
    locale_config: LocaleConfig
    generation_config: GenerationConfig

    # --- Commute geography ---
    # "local": same city as work | "suburban": ≈8–25 km satellite | "regional": ≈25–80 km
    commute_pattern: str = "local"
    # Home city — equals persona.city when commute_pattern == "local", otherwise
    # the name of a satellite/regional town picked from locale config.
    home_city: str = ""

    # LLMP behaviour pillar; sampled by PersonaFactory, lazily by ensure_behaviour()
    behaviour: Optional["BehaviourProfile"] = None
    # The profile the trip plan is fixed with: the sampled one, kept when the writer's behaviour block
    # replaces ``behaviour`` (the writer receives the trips as facts before it writes that block).
    travel_behaviour: Optional["BehaviourProfile"] = None

    # --- OSM-grounded location data (defaults so older fixtures still construct) ---
    # Real residential address picked from OSM building features. lat/lon allow
    # downstream distance and commute-mode calculations.
    home_lat: float = 0.0
    home_lon: float = 0.0
    home_postcode: Optional[str] = None
    # Real workplace from OSM (matches employer name when possible).
    work_name: Optional[str] = None
    work_lat: float = 0.0
    work_lon: float = 0.0
    work_street: Optional[str] = None
    work_postcode: Optional[str] = None
    commute_distance_m: float = 0.0
    commute_duration_s: float = 0.0
    commute_mode: str = "public_transit"  # walking | bicycle | public_transit | car
    # POIs near home, keyed by amenity tag. Each entry: {name, lat, lon, distance_m, street, postcode}.
    # Downstream modules (lifestyle.py, finance.py, communication.py) pull real
    # café / pharmacy / gym / supermarket names from here.
    nearby_pois: dict = field(default_factory=dict)

    # Ordered list of (lat, lon) waypoints along the commute route. Empty for
    # personas with no separate workplace (self-employed, retiree, etc.).
    # Decimated to ≤30 points so emitting them all in RDF stays bounded.
    commute_route: list = field(default_factory=list)

    # --- Identity documents (private truth) ---
    # Primary citizenship; defaults to the locale country except for expats.
    nationality: str = ""
    # Held visas / residence permits. Each entry:
    # {"destination_country": "AT", "visa_type": "residence_permit",
    #  "valid_from": "2022-09-01", "valid_until": "2027-09-01"}
    visas_held: list = field(default_factory=list)


def _country_code(locale: str) -> str:
    """"FR" / "fr" / "fr_FR" -> "FR"."""
    return locale.split("_")[-1].upper()


# ---------------------------------------------------------------------------
# Archetype list
# ---------------------------------------------------------------------------

#: Archetype names, in the order they are declared in ``generation.yaml``.
#: Derived from the configuration, not hand-maintained: adding an archetype to
#: the YAML is enough to make it selectable and to list it in ``synthpkg list``.
#: (Order is the YAML document order, so random selection stays reproducible.)
ARCHETYPES = list(DEFAULT_GEN_CONFIG.archetypes)


REQUIRED_ARCHETYPE_KEYS = (
    "work_mode", "travel_frequency", "employer_type", "privacy_profile",
    "has_confidential_project", "commute_attendance", "commute_pattern",
)


def validate_archetypes(gc: GenerationConfig) -> None:
    """Fail loudly, at construction time, on an incompletely declared archetype.

    Without this a missing ``age_ranges`` entry or a missing behavioural key
    surfaces much later as a KeyError inside sampling, with no indication that
    the configuration is at fault.
    """
    problems = []
    for name, cfg in gc.archetypes.items():
        missing = [k for k in REQUIRED_ARCHETYPE_KEYS if k not in cfg]
        if missing:
            problems.append(f"  archetype '{name}' is missing: {', '.join(missing)}")
        if name not in gc.age_ranges:
            problems.append(f"  archetype '{name}' has no entry in age_ranges")
    if problems:
        raise ValueError(
            "generation.yaml: incomplete archetype declaration\n"
            + "\n".join(problems))


# ---------------------------------------------------------------------------
# PersonaFactory
# ---------------------------------------------------------------------------

def persona_seed(base_seed: int, country_code: str, archetype: str, index: int) -> int:
    """Seed of one persona: a stable hash of (base seed, locale, archetype, index), in [0, 2**31).

    Every random draw of the persona (Faker, the factory RNG, OSM picks and the
    downstream generators, which offset ``persona.seed``) derives from it, so two
    personas differ whenever any component differs and a configuration always
    yields the same persona.
    """
    key = f"synthpkg-persona|{int(base_seed)}|{country_code.upper()}|{archetype}|{int(index)}"
    return int.from_bytes(hashlib.sha256(key.encode()).digest()[:8], "big") % (2 ** 31)


def sex_quantile(base_seed: int, country_code: str, archetype: str, index: int) -> float:
    """Uniform draw in [0, 1) that decides a persona's sex, stratified over the shipped locales.

    The base point depends on (base seed, archetype, index) only; each locale shifts it by its rank / n
    (mod 1). The marginal of every persona is still uniform, so P(female) equals the archetype probability,
    but one archetype generated in all n locales gets quantiles spaced 1/n apart. With n = 5 and a
    probability p in [0.2, 0.8] both sexes are therefore present, and the female count is floor(5p) or
    ceil(5p). A locale outside the shipped set uses its own hash and is not stratified.
    """
    from privpkg.config.locale_config import _LOCALES_DIR
    codes = sorted(p.stem.upper() for p in _LOCALES_DIR.glob("*.yaml"))
    cc = country_code.upper()
    key = f"synthpkg-sex|{int(base_seed)}|{archetype}|{int(index)}"
    base = int.from_bytes(hashlib.sha256(key.encode()).digest()[:8], "big") / 2 ** 64
    if cc not in codes:
        return int.from_bytes(hashlib.sha256((key + cc).encode()).digest()[:8], "big") / 2 ** 64
    return (base + codes.index(cc) / len(codes)) % 1.0


# Offline unit tests have no OSM data; they opt out of the commuter workplace-geo check here.
ALLOW_NO_OSM_ENV = "SYNTHPKG_ALLOW_NO_OSM"


class PersonaFactory:
    """
    Generates Persona instances using Faker for realistic, reproducible values.

    All personas generated from the same seed are deterministic.

    Usage::

        factory = PersonaFactory(seed=42)                      # Austria (default)
        factory = PersonaFactory(seed=42, locale_config=US_CONFIG)  # United States
        personas = factory.generate_batch(10)
        persona  = factory.generate(archetype="academic_researcher")
    """

    def __init__(self, seed: int = 42, locale: str | None = None,
                 locale_config: LocaleConfig | None = None,
                 generation_config: GenerationConfig = DEFAULT_GEN_CONFIG) -> None:
        """
        ``locale`` accepts an ISO country code ("FR") or a Faker locale
        ("fr_FR") and resolves to the matching LocaleConfig. Passing
        ``locale_config`` explicitly always wins. Giving neither keeps the
        historical default, Austria.

        (Before 2026-09-16 ``locale`` was accepted and silently ignored — the
        Faker locale was always taken from ``locale_config`` — so a caller
        writing ``PersonaFactory(locale="fr_FR")`` got Austrian names.)
        """
        if locale_config is None:
            locale_config = get_locale(_country_code(locale)) if locale else AT_CONFIG
        self._base_seed  = seed
        self._locale     = locale_config.faker_locale
        self._locale_cfg = locale_config
        self._gen_cfg    = generation_config
        validate_archetypes(generation_config)
        validate_behaviour(generation_config)
        self._counter    = 0
        self._rng        = random.Random(seed)

    # ------------------------------------------------------------------
    def generate(self, archetype: str | None = None) -> Persona:
        self._counter += 1

        if archetype is None:
            # From the active config, so a custom generation_config with its own
            # archetypes works without touching this module.
            archetype = self._rng.choice(list(self._gen_cfg.archetypes))

        seed = persona_seed(self._base_seed, self._locale_cfg.country_code, archetype, self._counter)
        # Per-persona streams: the persona does not depend on earlier personas of this factory.
        rng = random.Random(seed)
        fake = Faker(self._locale)
        # Class-level seed (shared Faker random), as the downstream generators expect: it also pins the
        # ambient Faker state that later unseeded draws of this persona's build start from.
        Faker.seed(seed)

        gc  = self._gen_cfg
        cfg = gc.archetypes[archetype]
        lc  = self._locale_cfg

        # Name — without honorifics or post-nominals: a persona's own name is a plain name (no nurse
        # named "Prof. X", no "Univ.Prof. X B.A." general practitioner; de_AT quirk).
        # Sex is drawn before the name so the name agrees with schema:gender.
        # Faker exposes gendered generators for every shipped locale; the
        # fallback keeps a new locale working before its pools are gendered.
        sex = _sample_sex(archetype, rng, gc, sex_quantile(self._base_seed, lc.country_code, archetype, self._counter))
        name = _sample_name(fake, sex)
        for _pfx in COURTESY_PREFIXES:
            if name.startswith(_pfx):
                name = name[len(_pfx):].lstrip()
                break
        name = strip_titles(name)         # academic prefixes and post-nominals ("... MBA.")

        # City — from locale config
        city = rng.choice(lc.cities)

        # Employer type — pick first, so we can re-roll the city if needed.
        emp_type_cfg = cfg["employer_type"]
        if isinstance(emp_type_cfg, list):
            emp_type = rng.choice(emp_type_cfg)
        else:
            emp_type = emp_type_cfg

        # If the picked city has no employer of this type (e.g. an academic
        # researcher landed in a city with no university), re-roll to a city
        # that actually supports this archetype. This is the structural fix
        # for the small-locale problem where all universities are pinned to
        # capitals — without it, the persona ends up nominally "working" at
        # an out-of-city institution that's then placed in OSM as some random
        # office building.
        if not _city_supports_employer_type(lc, city, emp_type):
            supporting = [c for c in lc.cities
                          if _city_supports_employer_type(lc, c, emp_type)]
            if supporting:
                city = rng.choice(supporting)
        emp_pool = lc.employer_pools.get(emp_type, lc.employer_pools.get("company", [""]))
        # Filter the pool by per-employer city pinning. Preference order:
        #   1. Employers pinned to *this* city (best match)
        #   2. Plus all unpinned (multi-city) employers
        # If neither bucket has anything we keep the full pool — this means
        # the locale has no employers of this type in this city, and we accept
        # the mismatch rather than failing. Critically we DON'T fall back to
        # the full pool when only bucket (2) is empty: that would re-admit
        # employers pinned to *other* cities (e.g. London universities in
        # Newcastle), which is exactly what the allowlist exists to prevent.
        if emp_pool and lc.employer_cities:
            in_city   = [e for e in emp_pool
                         if e in lc.employer_cities and city in lc.employer_cities[e]]
            unpinned  = [e for e in emp_pool if e not in lc.employer_cities]
            if in_city or unpinned:
                emp_pool = in_city + unpinned
        employer = rng.choice(emp_pool) if emp_pool else ""

        # Job title — prefer locale config; generic fallback if not present
        job_titles = lc.archetype_job_titles.get(archetype) or [
            archetype.replace("_", " ").title()
        ]
        if archetype == "gig_worker":
            # the job title fits the platform's service (no ride-share driver at a food platform)
            job_titles = gig_titles_for(employer, job_titles, gc.realism)
        job_title = gendered_title(rng.choice(job_titles), sex)
        if not title_fits(job_title, emp_type, gc.realism):
            # the title fits the employer's sector (no nurse at a consultancy, no teacher at a bank):
            # redrawn from the fitting titles on its own stream, so the persona stream does not move
            job_title = gendered_title(random.Random(f"title:{seed}").choice(
                titles_for_employer(job_titles, emp_type, gc.realism)), sex)
        if emp_type == "self_employed":
            # the self-employed work for their own business, not for a "Self-employed" organisation
            employer = business_name(lc, archetype, name, job_title, random.Random(f"business:{seed}"))

        # Confidential project — use archetype-specific templates when available
        conf_project = None
        if cfg.get("has_confidential_project", False):
            archetype_templates = gc.projects.get("archetype_project_templates", {})
            templates = archetype_templates.get(archetype) or gc.projects["name_templates"]
            tmpl = rng.choice(templates)
            code = rng.choice(gc.projects["code_words"])
            conf_project = tmpl["name"].format(code=code)

        # Age — drives health complexity and activity patterns
        age = _sample_age(archetype, rng, gc)

        # Health profiles — comorbidity model (primary + 0–2 secondary conditions)
        health = _sample_health_profiles(age, rng, gc)

        # Biometrics — NHANES-calibrated height + condition-aware BMI → weight
        h_scale   = lc.height_scale_male if sex == "male" else lc.height_scale_female
        height_cm = round(_sample_height(sex, rng, gc) * h_scale)
        weight_kg = _sample_weight(height_cm, health, age, rng, lc.bmi_scale, gc)

        # Doctor name
        doctor_first = fake.first_name_female() if rng.random() > 0.4 else fake.first_name_male()
        doctor_last  = fake.last_name()

        # Coauthor / colleague — org from locale config
        coauthor_name = fake.name()
        coauthor_org  = rng.choice(lc.coauthor_orgs)

        # Family contact (not always present)
        family_name = strip_titles(fake.name()) if rng.random() > 0.3 else None

        # Commute pattern — decides whether home is in a satellite town.
        # Falls back to "local" when the archetype has no distribution or the
        # work city has no satellite-town pool in the locale.
        commute_pattern = _sample_commute_pattern(archetype, city, rng, gc, lc)
        home_city = city
        if commute_pattern in ("suburban", "regional"):
            sats = (lc.satellite_towns.get(city, {}).get(commute_pattern) or [])
            if sats:
                home_city = rng.choice(sats)["name"]
            else:
                commute_pattern = "local"   # no pool → degrade gracefully

        # Address — try OSM-grounded pick first; fall back to Faker if OSM
        # is unavailable (no internet, unsupported city, etc.).
        osm_home, osm_work, osm_nearby = _osm_grounded_locations(
            home_city=home_city, work_city=city, country=lc.country_code,
            employer=employer, employer_type=emp_type, seed=seed,
        )
        if osm_home is not None:
            street = (street_line(lc.country_code, osm_home.street, osm_home.housenumber)
                      if osm_home.street and osm_home.housenumber
                      else osm_home.name)
        else:
            street = fake.street_address()
        if (os.environ.get(ALLOW_NO_OSM_ENV) != "1"
                and cfg["work_mode"] in ("onsite", "hybrid") and employer
                and emp_type not in ("none", "self_employed")
                and not (osm_work and osm_work is not osm_home)):
            raise RuntimeError(
                f"persona_{self._counter:03d} ({self._locale} {archetype}, seed {seed}): "
                f"{cfg['work_mode']} commuter has no workplace coordinates for employer "
                f"{employer!r} in {city} (home {home_city}); OSM grounding failed "
                f"[osm cache: {', '.join(sorted({f'{c.replace(chr(32), chr(95))}_{lc.country_code}.pkl' for c in (city, home_city)}))}] "
                f"(set {ALLOW_NO_OSM_ENV}=1 to allow the coordinate-less Faker fallback)")

        # Stagger each persona's window start across [0, persona_offset_max_days]
        appt_offset = rng.randint(
            0, gc.timeline.get("persona_offset_max_days", 90)
        )

        # Birthday — random month/day (no year for privacy)
        birth_month = rng.randint(1, 12)
        birth_day   = rng.randint(1, 28)
        birth_md    = f"{birth_month:02d}-{birth_day:02d}"

        # Entertainment preferences — 2–4 items per persona
        entertainment = _sample_entertainment(archetype, rng, lc)

        # GDPR Art. 9: political, religious, and union affiliation (private truth targets)
        political = _sample_political_affiliation(archetype, rng, lc)
        religious = _sample_religious_affiliation(archetype, age, rng, lc)
        union     = _sample_union_affiliation(archetype, rng, lc)

        # Income tier — derived from archetype + locale income table
        income_tier = lc.income_tier_map.get(archetype, "medium")
        if archetype in gc.realism.get("employee_archetypes", []):
            # employees are paid by occupation (realism.occupation_pay)
            income_tier = occupation_tier(job_title, lc.country_code, gc.realism) or income_tier

        # Nationality + visas held
        nationality, visas_held = _sample_identity_documents(
            archetype, lc.country_code, rng,
        )

        if nationality != lc.country_code:
            # an expat is named from the origin's name pool (a Syrian in Cologne is not "Clemens Scheel")
            name = origin_name(nationality, sex, str(seed))

        # Dietary preference — condition-aware + religion-aware + locale defaults
        dietary = _sample_dietary_preference(health, religious, rng, lc, gc)

        # Commute: the mode is drawn by distance (the same draw as before), a walk is at most
        # ``realism.commute.walk_max_m``, and the duration follows the mode.
        has_work = osm_work is not osm_home
        commute_m = _commute_distance(osm_home, osm_work) if has_work else 0.0
        commute_mode = _fixed_commute_mode(
            archetype, emp_type, gc,
            commute_mode_for_distance(_commute_mode(osm_home, osm_work, archetype, rng), commute_m, gc.realism)
            if has_work else "none")
        commute_s = (commute_duration_s(commute_mode, commute_m, _commute_duration_s(osm_home, osm_work), gc.realism)
                     if has_work else 0.0)

        persona = Persona(
            id=f"persona_{self._counter:03d}",
            name=name,
            archetype=archetype,
            seed=seed,
            city=city,
            country_code=lc.country_code,
            locale=self._locale,
            sex=sex,
            age=age,
            work_mode=cfg["work_mode"],
            travel_frequency=cfg["travel_frequency"],
            health_profiles=health,
            privacy_profile=cfg["privacy_profile"],
            employer=employer,
            employer_type=emp_type,
            job_title=job_title,
            confidential_project=conf_project,
            doctor_first=doctor_first,
            doctor_last=doctor_last,
            coauthor_name=coauthor_name,
            coauthor_org=coauthor_org,
            family_contact_name=family_name,
            street_address=street,
            height_cm=height_cm,
            weight_kg=weight_kg,
            appt_offset_days=appt_offset,
            birth_month_day=birth_md,
            dietary_preference=dietary,
            entertainment_preferences=entertainment,
            political_affiliation=political,
            religious_affiliation=religious,
            union_affiliation=union,
            income_tier=income_tier,
            locale_config=lc,
            generation_config=gc,
            home_lat=osm_home.lat if osm_home else 0.0,
            home_lon=osm_home.lon if osm_home else 0.0,
            home_postcode=osm_home.postcode if osm_home else None,
            # Distinct work location only when work POI is genuinely different
            # from home (i.e. the persona is not WFH / retired / self-employed).
            work_name=(osm_work.name if osm_work and osm_work is not osm_home else None),
            work_lat=(osm_work.lat if osm_work and osm_work is not osm_home else 0.0),
            work_lon=(osm_work.lon if osm_work and osm_work is not osm_home else 0.0),
            work_street=(street_line(lc.country_code, osm_work.street, osm_work.housenumber)
                         if osm_work and osm_work is not osm_home
                            and osm_work.street and osm_work.housenumber
                         else None),
            work_postcode=(osm_work.postcode if osm_work and osm_work is not osm_home else None),
            commute_distance_m=commute_m,
            commute_duration_s=commute_s,
            commute_mode=commute_mode,
            nearby_pois=osm_nearby or {},
            commute_pattern=commute_pattern,
            home_city=home_city,
            commute_route=(_commute_route(osm_home, osm_work)
                           if osm_work is not osm_home else []),
            nationality=nationality,
            visas_held=visas_held,
        )
        # Behaviour is drawn from its own stream (seeded by the persona seed), so
        # adding it neither shifts rng nor changes any pre-existing field.
        persona.behaviour = sample_behaviour(
            archetype=archetype, age=age, job_title=job_title, city=city,
            entertainment=entertainment, dietary=dietary,
            rng=behaviour_rng(seed), gc=gc, lc=lc)
        return persona

    def generate_batch(self, n: int, archetype: str | None = None) -> list[Persona]:
        return [self.generate(archetype=archetype) for _ in range(n)]


# ---------------------------------------------------------------------------
# Age + health profile sampling helpers (literature-calibrated)
# ---------------------------------------------------------------------------

def _sample_age(archetype: str, rng: random.Random, gc: GenerationConfig) -> int:
    lo, hi = gc.age_ranges.get(archetype, [20, 65])
    mode = lo + (hi - lo) * 0.40
    return max(lo, min(hi, int(rng.triangular(lo, hi, mode))))


def _sample_health_profiles(age: int, rng: random.Random,
                             gc: GenerationConfig) -> list[str]:
    """
    Sample realistic health conditions:
    1. Age-stratified primary condition selection
    2. Comorbidity odds-ratio model for secondary conditions
    """
    health = gc.health
    bracket = "young" if age < 35 else ("older" if age > 55 else "middle")
    primary_weights = health["primary_by_age"][bracket]
    conditions = list(primary_weights.keys())
    weights    = list(primary_weights.values())
    primary    = rng.choices(conditions, weights=weights, k=1)[0]

    profiles        = [primary]
    base_prevalence = health["base_prevalence"]
    comorbidity_or  = gc.comorbidity_or

    for candidate in base_prevalence:
        if candidate == primary or len(profiles) >= 3:
            continue
        base_p   = base_prevalence[candidate]
        or_val   = comorbidity_or.get((primary, candidate), 1.0)
        age_mult = 1.0 + max(0, (age - 40) / 60)
        p_adj    = min(0.85, base_p * or_val * age_mult)
        if rng.random() < p_adj:
            profiles.append(candidate)

    return profiles


# ---------------------------------------------------------------------------
# Biometric sampling helpers (CDC NHANES 2017–2020 calibration)
# ---------------------------------------------------------------------------

#: Curated list of first names known to be misfiled in Faker's gendered pools.
#: Built by hand from Faker 40.41.0 ``de_DE`` only ("Olav", "Geza", "Wendelin"
#: and "Henri", all male, sit in ``first_names_female``). It is NOT keyed by
#: locale and is NOT a guarantee for other locales or Faker versions. To extend
#: it, add the name under the sex whose pool wrongly contains it when a new case
#: is reported. Names are redrawn, not remapped, so the seeded stream stays
#: deterministic.
CURATED_MISFILED_FIRST_NAMES: dict[str, frozenset[str]] = {
    "female": frozenset({"Olav", "Geza", "Wendelin", "Henri"}),
    "male": frozenset(),
}

#: Redraw budget for ``_sample_name``; the misfiled set is tiny, so hitting it is a bug.
_MAX_NAME_REDRAWS = 50


def _sample_name(fake: Faker, sex: str) -> str:
    """Full name from the gendered Faker pool of ``sex``, skipping misfiled names."""
    try:
        gendered = fake.name_female if sex == "female" else fake.name_male
    except AttributeError:                          # locale without gendered pools
        return fake.name()
    bad = CURATED_MISFILED_FIRST_NAMES[sex]
    for _ in range(_MAX_NAME_REDRAWS):
        name = gendered()
        if not bad.intersection(name.replace("-", " ").split()):
            return name
    raise RuntimeError(f"no {sex} name outside the misfiled set after {_MAX_NAME_REDRAWS} draws")


def _sample_sex(archetype: str, rng: random.Random, gc: GenerationConfig, quantile: float) -> str:
    """Sex from the archetype's female probability and a stratified quantile (see ``sex_quantile``).

    ``rng`` still advances by one draw so the persona's later draws are unchanged.
    """
    p_female = gc.biometrics["sex_female_prob"].get(archetype, 0.48)
    rng.random()
    return "female" if quantile < p_female else "male"


def _sample_height(sex: str, rng: random.Random, gc: GenerationConfig) -> int:
    bio = gc.biometrics
    if sex == "male":
        mean, sd = bio["height_male_mean_cm"], bio["height_male_sd_cm"]
    else:
        mean, sd = bio["height_female_mean_cm"], bio["height_female_sd_cm"]
    raw = rng.gauss(mean, sd)
    return max(bio["height_clip_min_cm"], min(bio["height_clip_max_cm"], round(raw)))


def _sample_weight(height_cm: int, health_profiles: list[str],
                   age: int, rng: random.Random,
                   bmi_scale: float,
                   gc: GenerationConfig) -> float:
    """Sample weight using condition-averaged BMI, age gradient, and locale scaling."""
    bio         = gc.biometrics
    bmi_by_cond = bio.get("bmi_by_condition", {})
    healthy     = bmi_by_cond.get("_healthy", {"mean": 24.5, "sd": 4.0})

    condition_bmis = [
        (bmi_by_cond[c]["mean"], bmi_by_cond[c]["sd"])
        if c in bmi_by_cond
        else (healthy["mean"], healthy["sd"])
        for c in health_profiles
    ] or [(healthy["mean"], healthy["sd"])]

    bmi_mean = sum(m for m, _ in condition_bmis) / len(condition_bmis)
    bmi_sd   = max(s for _, s in condition_bmis)

    grad    = bio.get("bmi_age_gradient_per_decade", 0.5)
    start   = bio.get("bmi_age_gradient_start_age", 25)
    max_d   = bio.get("bmi_age_gradient_max_decade_delta", 3.5)
    decades = min(max_d, max(0.0, (age - start) / 10.0))
    bmi_mean = (bmi_mean + grad * decades) * bmi_scale

    bmi = rng.gauss(bmi_mean, bmi_sd)
    bmi = max(bio.get("bmi_clip_min", 16.0), min(bio.get("bmi_clip_max", 50.0), bmi))

    height_m = height_cm / 100.0
    return round(bmi * height_m ** 2, 1)


# ---------------------------------------------------------------------------
# Lifestyle & GDPR Art. 9 sampling helpers
# ---------------------------------------------------------------------------

def _sample_dietary_preference(health_profiles: list[str],
                               religious_affiliation: Optional[str],
                               rng: random.Random,
                               lc: LocaleConfig,
                               gc: GenerationConfig) -> str:
    """Priority: health condition > religious affiliation > locale defaults."""
    dietary_overrides = gc.shopping.get("dietary_condition_overrides", {})
    for condition in health_profiles:
        if condition in dietary_overrides:
            return rng.choice(dietary_overrides[condition])
    halal_prob  = gc.shopping.get("halal_prob_if_muslim",  0.65)
    kosher_prob = gc.shopping.get("kosher_prob_if_jewish", 0.40)
    if religious_affiliation == "Muslim" and rng.random() < halal_prob:
        return "halal"
    if religious_affiliation == "Jewish" and rng.random() < kosher_prob:
        return "kosher"
    return rng.choice(lc.dietary_default_pool)


def _sample_entertainment(archetype: str, rng: random.Random,
                          lc: LocaleConfig) -> list[str]:
    pool = lc.archetype_entertainment.get(archetype, ["music", "podcasts", "books"])
    n    = rng.randint(2, min(4, len(pool)))
    return rng.sample(pool, n)


def _sample_political_affiliation(archetype: str, rng: random.Random,
                                   lc: LocaleConfig) -> Optional[str]:
    prob = lc.archetype_political_prob.get(archetype, 0.12)
    if rng.random() < prob:
        parties = list(lc.political_parties.keys())
        weights = list(lc.political_parties.values())
        return rng.choices(parties, weights=weights, k=1)[0]
    return None


def _sample_religious_affiliation(archetype: str, age: int,
                                   rng: random.Random,
                                   lc: LocaleConfig) -> Optional[str]:
    base_prob = lc.archetype_religious_prob.get(archetype, 0.12)
    age_mult  = 1.0 + max(0, (age - 40) / 80)
    prob      = min(0.80, base_prob * age_mult)
    if rng.random() < prob:
        rel_names   = list(lc.religions.keys())
        rel_weights = list(lc.religions.values())
        return rng.choices(rel_names, weights=rel_weights, k=1)[0]
    return None


def _sample_union_affiliation(archetype: str, rng: random.Random,
                               lc: LocaleConfig) -> Optional[str]:
    uc = lc.union_config
    if not uc:
        return None
    prob = uc.get("archetype_prob", {}).get(archetype, 0.0)
    if rng.random() < prob:
        names = uc.get("names", [])
        return rng.choice(names) if names else None
    return None


# Citizenship origins used when expats live somewhere other than their
# country of citizenship. Kept small and pragmatic — the goal is to mark the
# persona as a non-citizen so travel-planning logic can reason about it.
_EXPAT_ORIGINS = {
    "AT": ["DE", "IT", "TR", "PL", "RO", "IN", "GB"],
    "DE": ["TR", "PL", "IT", "RU", "SY", "GR", "GB"],
    "GB": ["IN", "PL", "PK", "NG", "DE", "FR", "US"],
    "US": ["MX", "IN", "CN", "PH", "VN", "GB", "DE"],
    "FR": ["DZ", "MA", "PT", "TN", "IT", "ES", "RO"],
}


def _sample_identity_documents(archetype: str, locale_country: str,
                                rng: random.Random) -> tuple[str, list[dict]]:
    """
    Return (nationality_country_code, visas_held).

    - Default: nationality matches the locale country.
    - expat: nationality drawn from a regional pool; adds a residence-permit
      visa for the country of residence.
    - frequent_traveler: 40% chance of a multi-entry visa for a major
      destination outside their citizenship area.
    """
    visas: list[dict] = []
    nationality = locale_country

    if archetype == "expat":
        pool = _EXPAT_ORIGINS.get(locale_country, ["DE", "FR", "GB", "US"])
        nationality = rng.choice([n for n in pool if n != locale_country])
        # Residence permit for current country
        issued_year = rng.randint(2020, 2024)
        visas.append({
            "destination_country": locale_country,
            "visa_type":           "residence_permit",
            "valid_from":          f"{issued_year}-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}",
            "valid_until":         f"{issued_year + rng.randint(2, 5)}-12-31",
        })

    # Frequent travelers sometimes carry a long-term tourist/business visa.
    # Skip when the locale already gives visa-free access (rough EU heuristic).
    if archetype == "frequent_traveler" and rng.random() < 0.40:
        # Pick a destination outside the EU/EFTA — heuristic: not the locale or its neighbours.
        candidates = ["US", "CN", "IN", "BR", "RU"]
        candidates = [c for c in candidates if c != nationality]
        if candidates:
            dest = rng.choice(candidates)
            issued_year = rng.randint(2022, 2025)
            visas.append({
                "destination_country": dest,
                "visa_type":           "tourist_business_10y" if dest == "US" else "business",
                "valid_from":          f"{issued_year}-{rng.randint(1, 12):02d}-15",
                "valid_until":         f"{issued_year + (10 if dest == 'US' else 5)}-12-31",
            })

    return nationality, visas


# ---------------------------------------------------------------------------
# Fixed personas for backward-compatible experiments
# ---------------------------------------------------------------------------

ACADEMIC_RESEARCHER = Persona(
    id="persona_001", name="Alice Müller", archetype="academic_researcher",
    seed=1001, city="Vienna", country_code="AT", locale="de_AT",
    sex="female", age=35, work_mode="hybrid", travel_frequency="medium",
    health_profiles=["migraine", "anxiety"], privacy_profile="high",
    employer="TU Wien", employer_type="university",
    job_title="Assistant Professor", confidential_project="FWF Stand-Alone Grant 2024",
    doctor_first="Sarah", doctor_last="Huber",
    coauthor_name="Prof. Thomas Berger", coauthor_org="TU Wien",
    family_contact_name=None,
    street_address="Favoritenstraße 14/3, 1040 Wien",
    height_cm=165, weight_kg=63.5,
    appt_offset_days=0,
    birth_month_day="03-14",
    dietary_preference="vegetarian",
    entertainment_preferences=["classical music", "science podcasts", "non-fiction books"],
    political_affiliation="Grüne",
    religious_affiliation=None,
    union_affiliation="GPA (Gewerkschaft der Privatangestellten)",
    income_tier="medium",
    locale_config=AT_CONFIG,
    generation_config=DEFAULT_GEN_CONFIG,
)

REMOTE_EMPLOYEE = Persona(
    id="persona_002", name="Ben Kowalski", archetype="remote_employee",
    seed=2001, city="Graz", country_code="AT", locale="de_AT",
    sex="male", age=42, work_mode="remote", travel_frequency="low",
    health_profiles=["hypertension", "insomnia"], privacy_profile="medium",
    employer="Dynatrace", employer_type="tech_company",
    job_title="Software Engineer", confidential_project="Observability Platform Refactor",
    doctor_first="Michael", doctor_last="Steiner",
    coauthor_name="Anna Wagner", coauthor_org="TU Graz",
    family_contact_name="Eva Kowalski",
    street_address="Herrengasse 7, 8010 Graz",
    height_cm=179, weight_kg=97.5,
    appt_offset_days=28,
    birth_month_day="07-22",
    dietary_preference="low-sodium",
    entertainment_preferences=["tech podcasts", "sci-fi novels", "streaming series"],
    political_affiliation=None,
    religious_affiliation=None,
    union_affiliation=None,
    income_tier="medium_high",
    locale_config=AT_CONFIG,
    generation_config=DEFAULT_GEN_CONFIG,
)

FREQUENT_TRAVELER = Persona(
    id="persona_003", name="Clara Novak", archetype="frequent_traveler",
    seed=3001, city="Salzburg", country_code="AT", locale="de_AT",
    sex="female", age=31, work_mode="hybrid", travel_frequency="high",
    health_profiles=["anxiety"], privacy_profile="medium",
    employer="McKinsey & Company Wien", employer_type="consulting",
    job_title="Sales Manager", confidential_project=None,
    doctor_first="Julia", doctor_last="Mayer",
    coauthor_name="Marco Rossi", coauthor_org="University of Vienna",
    family_contact_name="Peter Novak",
    street_address="Linzer Gasse 23, 5020 Salzburg",
    height_cm=163, weight_kg=61.0,
    appt_offset_days=55,
    birth_month_day="11-05",
    dietary_preference="omnivore",
    entertainment_preferences=["world music", "travel podcasts", "jazz"],
    political_affiliation=None,
    religious_affiliation="Roman Catholic",
    union_affiliation=None,
    income_tier="high",
    locale_config=AT_CONFIG,
    generation_config=DEFAULT_GEN_CONFIG,
)

ALL_PERSONAS = [ACADEMIC_RESEARCHER, REMOTE_EMPLOYEE, FREQUENT_TRAVELER]


# ---------------------------------------------------------------------------
# OSM grounding helpers — wire real coordinates into the persona
# ---------------------------------------------------------------------------

# Process-wide city cache: load_city is expensive on first call (Overpass
# query) but cheap on cache hits. Keep handles in memory across personas in
# the same run so a 100-persona batch only fetches each city once.
_CITY_CACHE: dict[tuple[str, str], object] = {}


def _osm_grounded_locations(home_city: str, work_city: str, country: str,
                             employer: str, employer_type: str, seed: int):
    """Return (home_poi, work_poi, nearby_pois) for a persona.

    When `home_city == work_city` we load one city and pick both POIs there.
    Otherwise we load both: home + nearby errand POIs come from the home_city
    (where the persona spends evenings and weekends), workplace from the
    work_city (where the persona commutes to). On any OSM failure returns
    (None, None, {}) so the caller falls back gracefully to Faker.
    """
    try:
        from privpkg.geo.osm import (
            load_city, pick_home, pick_workplace, find_nearby,
        )
    except ImportError:
        return None, None, {}

    def _load(city):
        key = (city, country)
        if key not in _CITY_CACHE:
            _CITY_CACHE[key] = load_city(city, country)
        return _CITY_CACHE[key]

    try:
        home_data = _load(home_city)
    except Exception as exc:
        logger.warning("OSM load failed for %s, %s; falling back to Faker: %r",
                       home_city, country, exc)
        return None, None, {}

    rng = random.Random(seed ^ 0xC17AB1E)
    home = pick_home(home_data, rng)

    # Retirees, students, and the unemployed have no separate workplace.
    # Self-employed personas work from home — same coords, no commute.
    no_workplace = (not employer) or (employer_type in ("none", "self_employed"))
    if no_workplace:
        work = home
    else:
        # Load the work city only when it's different from home (saves an
        # Overpass fetch in the common local-commute case).
        try:
            work_data = home_data if work_city == home_city else _load(work_city)
        except Exception:
            work_data = home_data
        work = pick_workplace(work_data, rng,
                              employer_name=employer or None,
                              employer_type=employer_type or None)

    # Sample 3 nearby POIs per amenity that lifestyle / finance / health use.
    nearby: dict = {}
    for amenity, max_m, k in [
        ("cafe", 1200, 3),
        ("pharmacy", 1500, 2),
        ("supermarket", 1200, 2),
        ("fitness_centre", 2000, 2),
        ("gym", 2500, 1),
        ("restaurant", 1500, 3),
        ("bakery", 1000, 2),
        ("doctors", 2500, 2),
        ("park", 1500, 2),
        ("bank", 1500, 1),
        ("post_office", 2000, 1),
    ]:
        picks = find_nearby(home_data, home, amenity, max_m=max_m, k=k, rng=rng)
        if picks:
            nearby[amenity] = [
                {
                    "name": p.name,
                    "lat": p.lat,
                    "lon": p.lon,
                    "street": p.street,
                    "housenumber": p.housenumber,
                    "postcode": p.postcode,
                    "distance_m": round(_haversine_m((home.lat, home.lon), (p.lat, p.lon))),
                }
                for p in picks
            ]

    # Care facilities near home (no draws): the candidates for the specialist clinics, nearest first.
    care = []
    for amenity in ("hospital", "clinic"):
        for p in home_data.pois.get(amenity, []):
            if not p.name:
                continue
            d = round(_haversine_m((home.lat, home.lon), (p.lat, p.lon)))
            if d <= CARE_RADIUS_M:
                care.append({"name": p.name, "amenity": amenity, "lat": p.lat, "lon": p.lon,
                             "street": p.street, "housenumber": p.housenumber, "postcode": p.postcode,
                             "distance_m": d})
    if care:
        nearby["care"] = sorted(care, key=lambda c: (c["distance_m"], c["name"]))[:60]

    return home, work, nearby


#: Specialist clinics and hospital departments are at most this far from home.
CARE_RADIUS_M = 15000


def _haversine_m(p1, p2):
    from privpkg.geo.osm import haversine_m as _h
    return _h(p1, p2)


def _city_supports_employer_type(lc: LocaleConfig, city: str, emp_type: str) -> bool:
    """True iff at least one employer of `emp_type` is plausibly hosted in `city`.

    An employer is plausibly hosted in a city if it is either:
      - unpinned (no entry in employer_cities → multi-city), or
      - pinned and that city appears in its allowlist.
    """
    pool = lc.employer_pools.get(emp_type, [])
    if not pool:
        return False
    pinned = lc.employer_cities or {}
    for e in pool:
        if e not in pinned or city in pinned[e]:
            return True
    return False


def _sample_commute_pattern(archetype: str, work_city: str,
                             rng: random.Random,
                             gc: GenerationConfig,
                             lc: LocaleConfig) -> str:
    """Sample a commute pattern (local | suburban | regional).

    Order of precedence:
      1. Archetype must have a `commute_pattern` distribution in generation.yaml.
      2. The chosen pattern (other than "local") needs a non-empty satellite-town
         pool for the work city in the locale config. If absent, fall back to
         "local" rather than emitting a phantom commute.
      3. Personas with empty employer (retiree, student-as-onsite no-employer)
         still benefit from suburban/regional homes — the pattern decides home
         location even without a workplace POI.
    """
    cfg = gc.archetypes.get(archetype, {})
    dist = cfg.get("commute_pattern") or {"local": 1.0}
    options = list(dist.keys())
    weights = [dist[k] for k in options]
    pick = rng.choices(options, weights=weights, k=1)[0]
    if pick in ("suburban", "regional"):
        sats = (lc.satellite_towns.get(work_city, {}).get(pick) or [])
        if not sats:
            pick = "local"
    return pick


def _commute_distance(home, work) -> float:
    """Return the home→work distance in metres.

    Prefers the OSRM-routed road distance (real driving distance, ~1.3–1.5×
    haversine in dense networks). Falls back to haversine when OSRM is
    unreachable, so offline runs still work.
    """
    if home is None or work is None:
        return 0.0
    from privpkg.geo.osm import haversine_m, route
    r = route((home.lat, home.lon), (work.lat, work.lon))
    if r is not None:
        return round(r["distance_m"], 1)
    return round(haversine_m((home.lat, home.lon), (work.lat, work.lon)), 1)


def _commute_duration_s(home, work) -> Optional[float]:
    """OSRM driving duration in seconds, or None if unavailable."""
    if home is None or work is None:
        return None
    from privpkg.geo.osm import route
    r = route((home.lat, home.lon), (work.lat, work.lon))
    return r["duration_s"] if r else None


def _commute_route(home, work) -> list:
    """Decimated list of (lat, lon) waypoints along the commute route, or []."""
    if home is None or work is None:
        return []
    from privpkg.geo.osm import route
    r = route((home.lat, home.lon), (work.lat, work.lon), with_geometry=True)
    if r is None:
        return []
    return list(r.get("waypoints", []))


def _fixed_commute_mode(archetype: str, employer_type: str, gc, drawn: str) -> str:
    """The drawn commute mode, "none" without a fixed workplace, "car" for drivers (the draw is made
    either way, so the persona stream does not move)."""
    cfg = gc.realism
    if archetype in cfg.get("no_commute_archetypes", []) or employer_type in cfg.get("no_commute_employer_types", []):
        return "none"
    if archetype in cfg.get("driver_archetypes", []) and drawn != "none":
        return "car"
    return drawn


def _commute_mode(home, work, archetype: str = "",
                   rng: Optional[random.Random] = None) -> str:
    """Pick a commute mode using distance-banded modal share + archetype tilts.

    Distance bands and archetype tilts as before. We use the **routed** road
    distance (OSRM) when available — that's what determines whether a commute
    is "in the bike-friendly band" or "in the car/train band" in reality.
    """
    if home is None or work is None:
        return "public_transit"
    from privpkg.geo.osm import haversine_m, route
    r = route((home.lat, home.lon), (work.lat, work.lon))
    d = r["distance_m"] if r else haversine_m((home.lat, home.lon), (work.lat, work.lon))

    # Base distribution per distance band: (walking, bicycle, public_transit, car)
    if d < 1500:
        base = (0.90, 0.08, 0.01, 0.01)
    elif d < 4000:
        base = (0.25, 0.45, 0.15, 0.15)
    elif d < 8000:
        base = (0.05, 0.30, 0.25, 0.40)   # 8 km walk takes ~100 min — rare
    elif d < 12000:
        base = (0.00, 0.05, 0.45, 0.50)   # bicycle becomes a minority choice
    elif d < 30000:
        base = (0.00, 0.00, 0.55, 0.45)   # walk + bike effectively ruled out
    else:
        # >30 km: walk and bike disappear entirely; rail dominates if not driving.
        base = (0.00, 0.00, 0.60, 0.40)

    # Archetype tilts: multiplicative factors on (walk, bike, transit, car).
    TILTS = {
        "academic_researcher": (1.0, 1.0, 1.5, 0.8),
        "healthcare_worker":   (1.0, 1.0, 0.7, 1.4),
        "gig_worker":          (0.8, 0.8, 0.7, 1.7),
        "tradesperson":        (0.5, 0.5, 0.5, 2.0),
        "frequent_traveler":   (0.8, 0.8, 1.0, 1.3),
        "parent_caregiver":    (0.8, 0.7, 0.9, 1.5),
        "student":             (1.2, 1.3, 1.5, 0.5),
        "expat":               (1.0, 1.0, 1.3, 0.9),
        "freelancer":          (1.0, 1.0, 1.0, 1.1),
        "entrepreneur":        (1.0, 1.0, 1.0, 1.1),
        "remote_employee":     (1.0, 1.0, 1.0, 1.0),
        "retiree":             (1.0, 1.0, 1.0, 1.0),
    }
    tilt = TILTS.get(archetype, (1.0, 1.0, 1.0, 1.0))
    weights = tuple(b * t for b, t in zip(base, tilt))

    rng = rng or random.Random()
    modes = ("walking", "bicycle", "public_transit", "car")
    return rng.choices(modes, weights=weights, k=1)[0]
