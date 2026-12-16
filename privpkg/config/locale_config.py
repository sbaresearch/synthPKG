"""Locale configuration for multi-country PKG generation.

Every country-specific setting lives in a YAML file under privpkg/config/locales/.
To add a new country: copy locales/at.yaml, edit values, save as locales/XX.yaml,
then use get_locale("XX"). No Python changes needed.

Usage::

    from privpkg.config.locale_config import get_locale, AT_CONFIG, US_CONFIG
    factory = PersonaFactory(seed=42, locale_config=get_locale("US"))
    # or directly:
    factory = PersonaFactory(seed=42, locale_config=US_CONFIG)
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import yaml


_LOCALES_DIR = Path(__file__).parent / "locales"

import datetime as _dt


def _easter_sunday(year: int) -> _dt.date:
    """Anonymous Gregorian algorithm for Easter Sunday date."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day   = ((h + l - 7 * m + 114) % 31) + 1
    return _dt.date(year, month, day)


def _nth_weekday_date(year: int, month: int, week: int, weekday: int) -> _dt.date | None:
    """
    Return the nth occurrence of a weekday in a given month/year.
    week=1 → first, week=2 → second, ..., week=-1 → last.
    weekday: 0=Mon..6=Sun (Python convention).
    Returns None if the date would fall outside the month.
    """
    import calendar as _cal
    if week > 0:
        # Find first occurrence of the weekday in the month
        first_day = _dt.date(year, month, 1)
        delta = (weekday - first_day.weekday()) % 7
        first_occurrence = first_day + _dt.timedelta(days=delta)
        target = first_occurrence + _dt.timedelta(weeks=week - 1)
    else:
        # Find last occurrence: start from last day and go back
        last_day_num = _cal.monthrange(year, month)[1]
        last_day = _dt.date(year, month, last_day_num)
        delta = (last_day.weekday() - weekday) % 7
        target = last_day - _dt.timedelta(days=delta)

    return target if target.month == month else None


@dataclass
class LocaleConfig:
    """All country-specific generation parameters. Loaded from a YAML file."""

    # -------------------------------------------------------------------------
    # Core locale
    # -------------------------------------------------------------------------
    country_code: str       # ISO 3166-1 alpha-2: "AT", "US", "DE", ...
    faker_locale: str       # Faker locale string: "de_AT", "en_US", ...
    currency: str           # ISO 4217: "EUR", "USD", ...

    # -------------------------------------------------------------------------
    # Geography
    # -------------------------------------------------------------------------
    cities: list[str]

    # -------------------------------------------------------------------------
    # Employers
    # -------------------------------------------------------------------------
    employer_pools: dict[str, list[str]]    # employer_type → list[name]
    coauthor_orgs: list[str]

    # -------------------------------------------------------------------------
    # Archetypes — locale-specific job titles and shopping merchants
    # -------------------------------------------------------------------------
    archetype_job_titles: dict[str, list[str]]        # archetype → job titles
    archetype_entertainment: dict[str, list[str]]     # archetype → entertainment options
    archetype_online_merchants: dict[str, list[dict]] # archetype → [{merchant,category,amount}]
    archetype_transactions: dict[str, list[dict]]       # archetype → [{merchant,category,amount_eur,recurring}]
    archetype_routine_locations: dict[str, list[dict]]  # archetype → [{name,type,visit_frequency}]
    archetype_travel_destinations: dict[str, list[dict]] # archetype → [{city,country,purpose}]

    # -------------------------------------------------------------------------
    # Hobby and dietary online orders
    # entertainment_keyword → {merchant, category, amount}
    # dietary_preference   → {merchant, category, amount}
    # -------------------------------------------------------------------------
    hobby_orders: dict[str, list[dict]]    # entertainment keyword → pool of specialist merchants
    dietary_orders: dict[str, list[dict]]  # dietary preference → pool of specialist food merchants

    # -------------------------------------------------------------------------
    # Religion
    # religion_name → population share weight (normalized at sampling time)
    # Sources: national census / Pew Research
    # -------------------------------------------------------------------------
    religions: dict[str, float]

    # Base probability of showing a religious affiliation, per archetype.
    # Multiplied by an age gradient at sampling time (older → more likely).
    archetype_religious_prob: dict[str, float]

    # -------------------------------------------------------------------------
    # Politics
    # party_name → population share weight (Gallup / national election results)
    # -------------------------------------------------------------------------
    political_parties: dict[str, float]

    # Base probability of having a visible political affiliation, per archetype.
    archetype_political_prob: dict[str, float]

    # -------------------------------------------------------------------------
    # Dietary defaults
    # Pool sampled when no health condition or religion overrides the choice.
    # Repeat entries to adjust frequency (e.g. "omnivore" four times → ~50%).
    # halal and kosher are wired to religious affiliation separately.
    # -------------------------------------------------------------------------
    dietary_default_pool: list[str]

    # -------------------------------------------------------------------------
    # Income and housing
    # -------------------------------------------------------------------------
    income_tier_map: dict[str, str]           # archetype → tier key
    apartment_profiles: dict[str, dict]       # tier → {size_m2, rent, electricity, internet, water}
    utility_providers: dict[str, str]         # category → provider name

    # -------------------------------------------------------------------------
    # Biometric calibration (relative to NHANES US baseline)
    # -------------------------------------------------------------------------
    bmi_scale: float = 1.00
    height_scale_male: float = 1.00
    height_scale_female: float = 1.00

    # -------------------------------------------------------------------------
    # Label templates
    # -------------------------------------------------------------------------
    political_donation_label: str = "{party} – Membership fee"
    political_event_label: str    = "{party} – Local chapter meeting"
    salary_label_template: str    = "{employer} – Salary"
    religious_place_name: str     = "Local Church"
    coworking_place_types: list   = field(default_factory=lambda: ["Co-working Space", "Coffee Shop", "Library"])

    # Satellite/commuter-town pools per major city.
    # Shape: { "Vienna": { "suburban": [{name, distance_km}, ...],
    #                       "regional": [{name, distance_km}, ...] } }
    satellite_towns: dict = field(default_factory=dict)

    # Per-employer city allowlist (employer_name → list of work cities).
    # Employers listed here are only assigned to personas whose work city
    # appears in the list. Employers NOT listed here are treated as
    # multi-city (available in any work city).
    employer_cities: dict = field(default_factory=dict)
    # trading-name templates of a self-employed persona's own business, per archetype
    self_employed_business_names: dict = field(default_factory=dict)

    # ── Public holidays ────────────────────────────────────────────────────────
    public_holidays_fixed: list[dict] = field(default_factory=list)
    # [{month, day, name}] — dates that are the same every year
    easter_relative_holidays: list[dict] = field(default_factory=list)
    # [{offset, name}] — days after Easter Sunday (offset 0 = Easter Sunday)
    nth_weekday_holidays: list[dict] = field(default_factory=list)
    # [{month, week, weekday, name}] — US-style nth weekday rules
    # week=-1 means last occurrence; weekday 0=Mon..6=Sun

    # ── Transport (for travel booking transactions) ────────────────────────────
    transport: dict = field(default_factory=dict)
    # {flight_carriers: [...], rail_carriers: [...], hotel_merchants: [...]}

    # ── Salary / income ────────────────────────────────────────────────────────
    salary_config: dict = field(default_factory=dict)
    # {day_of_month, freelancer_invoice_merchants, student_scholarship_name, retiree_pension_name}

    # ── Trade union / labour organisation (GDPR Art. 9) ────────────────────────
    union_config: dict = field(default_factory=dict)
    # {names: [...], archetype_prob: {...}, dues_range: [lo, hi],
    #  label_dues: "{union} – Dues", label_event: "{union} – AGM"}

    # -------------------------------------------------------------------------
    # Holiday helpers
    # -------------------------------------------------------------------------

    def get_holidays(self, year: int) -> frozenset[_dt.date]:
        """Return all public holiday dates for the given year."""
        dates: set[_dt.date] = set()

        # Fixed-date holidays
        for h in self.public_holidays_fixed:
            try:
                dates.add(_dt.date(year, h["month"], h["day"]))
            except ValueError:
                pass  # Feb 29 in non-leap years

        # Easter-relative holidays
        if self.easter_relative_holidays:
            easter = _easter_sunday(year)
            for h in self.easter_relative_holidays:
                dates.add(easter + _dt.timedelta(days=h["offset"]))

        # Nth-weekday holidays (US-style)
        for h in self.nth_weekday_holidays:
            d = _nth_weekday_date(year, h["month"], h["week"], h["weekday"])
            if d:
                dates.add(d)

        return frozenset(dates)

    # -------------------------------------------------------------------------
    # YAML serialization
    # -------------------------------------------------------------------------

    @classmethod
    def from_yaml(cls, path: str | Path) -> "LocaleConfig":
        """Load a LocaleConfig from a YAML file."""
        with open(path, encoding="utf-8") as f:
            data = yaml.safe_load(f)
        return cls._from_dict(data)

    def to_yaml(self, path: str | Path) -> None:
        """Save this LocaleConfig to a YAML file."""
        with open(path, "w", encoding="utf-8") as f:
            yaml.dump(self._to_dict(), f, allow_unicode=True,
                      default_flow_style=False, sort_keys=False)

    @classmethod
    def _from_dict(cls, d: dict[str, Any]) -> "LocaleConfig":
        bio = d.get("biometrics", {})
        lbl = d.get("labels", {})
        ph = d.get("public_holidays", {})
        transport_raw = d.get("transport", {})
        salary_raw = d.get("salary", {})
        return cls(
            country_code=d["country_code"],
            faker_locale=d["faker_locale"],
            currency=d["currency"],
            cities=d["cities"],
            employer_pools=d["employers"],
            coauthor_orgs=d["coauthor_orgs"],
            archetype_job_titles=d["job_titles"],
            archetype_entertainment=d["entertainment"],
            archetype_online_merchants=d["online_merchants"],
            archetype_transactions=d.get("transactions", {}),
            archetype_routine_locations=d.get("routine_locations", {}),
            archetype_travel_destinations=d.get("archetype_travel", {}),
            hobby_orders=d["hobby_orders"],
            dietary_orders=d["dietary_orders"],
            religions=d["religions"],
            archetype_religious_prob=d["archetype_religious_prob"],
            political_parties=d["political_parties"],
            archetype_political_prob=d["archetype_political_prob"],
            dietary_default_pool=d["dietary_default_pool"],
            income_tier_map=d["income_tier_map"],
            apartment_profiles=d["apartment_profiles"],
            utility_providers=d["utility_providers"],
            bmi_scale=bio.get("bmi_scale", 1.0),
            height_scale_male=bio.get("height_scale_male", 1.0),
            height_scale_female=bio.get("height_scale_female", 1.0),
            political_donation_label=lbl.get("political_donation", "{party} – Membership fee"),
            political_event_label=lbl.get("political_event", "{party} – Local chapter meeting"),
            salary_label_template=lbl.get("salary_label", "{employer} – Salary"),
            religious_place_name=lbl.get("religious_place_name", "Local Church"),
            coworking_place_types=d.get("coworking_place_types", ["Co-working Space", "Coffee Shop", "Library"]),
            satellite_towns=d.get("satellite_towns", {}),
            employer_cities=d.get("employer_cities", {}),
            self_employed_business_names=d.get("self_employed_business_names", {}),
            public_holidays_fixed=ph.get("fixed", []),
            easter_relative_holidays=ph.get("easter_relative", []),
            nth_weekday_holidays=ph.get("nth_weekday", []),
            transport=transport_raw,
            salary_config=salary_raw,
            union_config=d.get("union", {}),
        )

    def _to_dict(self) -> dict[str, Any]:
        return {
            "country_code": self.country_code,
            "faker_locale":  self.faker_locale,
            "currency":      self.currency,
            "cities":        self.cities,
            "employers":     self.employer_pools,
            "coauthor_orgs": self.coauthor_orgs,
            "job_titles":    self.archetype_job_titles,
            "entertainment": self.archetype_entertainment,
            "online_merchants": self.archetype_online_merchants,
            "transactions": self.archetype_transactions,
            "routine_locations": self.archetype_routine_locations,
            "archetype_travel": self.archetype_travel_destinations,
            "hobby_orders":  self.hobby_orders,
            "dietary_orders": self.dietary_orders,
            "religions":     self.religions,
            "archetype_religious_prob": self.archetype_religious_prob,
            "political_parties": self.political_parties,
            "archetype_political_prob": self.archetype_political_prob,
            "dietary_default_pool": self.dietary_default_pool,
            "income_tier_map": self.income_tier_map,
            "apartment_profiles": self.apartment_profiles,
            "utility_providers": self.utility_providers,
            "biometrics": {
                "bmi_scale": self.bmi_scale,
                "height_scale_male": self.height_scale_male,
                "height_scale_female": self.height_scale_female,
            },
            "labels": {
                "political_donation":  self.political_donation_label,
                "political_event":     self.political_event_label,
                "salary_label":        self.salary_label_template,
                "religious_place_name": self.religious_place_name,
            },
            "coworking_place_types": self.coworking_place_types,
            "satellite_towns": self.satellite_towns,
            "employer_cities": self.employer_cities,
            "self_employed_business_names": self.self_employed_business_names,
            "public_holidays": {
                "fixed": self.public_holidays_fixed,
                "easter_relative": self.easter_relative_holidays,
                "nth_weekday": self.nth_weekday_holidays,
            },
            "transport": self.transport,
            "salary": self.salary_config,
            "union": self.union_config,
        }


# =============================================================================
# Registry and loader
# =============================================================================

def get_locale(country_code: str) -> LocaleConfig:
    """
    Load a LocaleConfig by ISO country code.

    Looks for  privpkg/config/locales/<CC>.yaml  (case-insensitive).
    Falls back to the built-in AT_CONFIG / US_CONFIG for AT and US
    if the YAML files are missing.
    """
    yaml_path = _LOCALES_DIR / f"{country_code.lower()}.yaml"
    if yaml_path.exists():
        return LocaleConfig.from_yaml(yaml_path)

    # Fall back to in-memory defaults (AT and US)
    _registry = _build_registry()
    if country_code in _registry:
        return _registry[country_code]

    raise ValueError(
        f"No locale config for '{country_code}'. "
        f"Create {yaml_path} or add to LOCALE_REGISTRY. "
        f"Use AT_CONFIG.to_yaml(path) to generate a template."
    )


def _build_registry() -> dict[str, LocaleConfig]:
    """Lazy-load: scan locales/ for YAML files + hardcoded fallbacks."""
    registry: dict[str, LocaleConfig] = {}
    if _LOCALES_DIR.exists():
        for p in _LOCALES_DIR.glob("*.yaml"):
            code = p.stem.upper()
            try:
                registry[code] = LocaleConfig.from_yaml(p)
            except Exception as e:
                import warnings
                warnings.warn(f"Failed to load locale {p}: {e}")
    # Hardcoded fallbacks for AT and US (always available)
    if "AT" not in registry:
        registry["AT"] = _make_at_config()
    if "US" not in registry:
        registry["US"] = _make_us_config()
    return registry


# =============================================================================
# Built-in configs (also written to YAML on first import if locales/ is empty)
# =============================================================================

def _make_at_config() -> LocaleConfig:
    """Austria — hardcoded fallback (canonical source is locales/at.yaml)."""
    return LocaleConfig(
        country_code="AT", faker_locale="de_AT", currency="EUR",
        cities=[
            "Vienna", "Graz", "Salzburg", "Linz", "Innsbruck",
            "Klagenfurt", "Villach", "Wels", "Sankt Pölten", "Dornbirn",
        ],
        employer_pools={
            "university":   ["TU Wien", "University of Vienna", "Graz University of Technology",
                             "University of Graz", "University of Salzburg", "JKU Linz",
                             "FH Technikum Wien", "FH Joanneum", "Vienna University of Economics",
                             "University of Innsbruck"],
            "tech_company": ["Dynatrace", "Tricentis", "Kapsch TrafficCom", "TTTech Auto",
                             "Fabasoft", "Runtastic (adidas)", "Bittorrent Austria",
                             "Crate.io", "Bitmovin", "Gentics Software"],
            "consulting":   ["McKinsey & Company Wien", "Deloitte Austria", "PwC Österreich",
                             "KPMG Austria", "BCG Vienna", "Roland Berger Wien",
                             "Accenture Austria", "EY Österreich", "A.T. Kearney Wien",
                             "Horvath & Partners Wien"],
            "financial":    ["Erste Group", "Bank Austria (UniCredit)", "Raiffeisen Bank International",
                             "Vienna Insurance Group", "UNIQA Insurance", "Generali Österreich",
                             "Bawag PSK", "Volksbank Wien", "OeKB", "Allianz Österreich"],
            "pharma":       ["Novartis Austria", "Roche Austria", "Boehringer Ingelheim Vienna",
                             "Fresenius Kabi Austria", "Takeda Austria", "Sandoz Austria",
                             "AstraZeneca Austria", "MSD Österreich", "Bayer Austria", "Pfizer Austria"],
            "media":        ["ORF", "Der Standard", "Kurier Medienhaus", "Kleine Zeitung",
                             "Red Bull Media House", "Mediaprint", "Styria Media Group",
                             "APA (Austria Presse Agentur)", "Russmedia", "Heute Mediengruppe"],
            "hospital":     ["AKH Wien", "Krankenhaus Nord", "Wiener Gesundheitsverbund",
                             "LKH Graz", "Salzburg University Hospital", "Klinikum Innsbruck",
                             "Evangelisches Krankenhaus Wien", "SMZ Ost", "Hanusch-Krankenhaus",
                             "Landesklinikum St. Pölten"],
            "self_employed": ["Self-employed"],
            "none": [""],
        },
        coauthor_orgs=[
            "TU Wien", "University of Vienna", "ETH Zurich", "TU Berlin",
            "EPFL Lausanne", "KU Leuven", "TU Munich", "Politecnico di Milano",
            "University of Amsterdam", "Czech Technical University",
        ],
        archetype_job_titles={
            "academic_researcher": ["Assistant Professor", "Postdoctoral Researcher",
                                    "Research Associate", "Senior Researcher"],
            "remote_employee":     ["Software Engineer", "Data Analyst", "Product Manager",
                                    "Business Analyst", "DevOps Engineer"],
            "frequent_traveler":   ["Sales Manager", "Consultant", "Account Executive",
                                    "Regional Director", "Business Development Manager"],
            "student":             ["Bachelor Student", "Master Student", "PhD Candidate"],
            "healthcare_worker":   ["Registered Nurse", "General Practitioner",
                                    "Medical Technician", "Pharmacist", "Physiotherapist"],
            "retiree":             ["Retired"],
            "freelancer":          ["Freelance Designer", "Independent Consultant",
                                    "Freelance Developer", "Content Creator", "Freelance Translator"],
        },
        archetype_entertainment={
            "academic_researcher": ["classical music", "science podcasts", "non-fiction books",
                                    "documentary films", "academic lectures"],
            "remote_employee":     ["indie music", "tech podcasts", "sci-fi novels",
                                    "streaming series", "gaming"],
            "frequent_traveler":   ["world music", "travel podcasts", "business books",
                                    "travel documentaries", "jazz"],
            "student":             ["pop music", "true crime podcasts", "fantasy novels",
                                    "YouTube content", "video games"],
            "healthcare_worker":   ["ambient music", "medical podcasts", "thriller novels",
                                    "documentary series", "true crime"],
            "retiree":             ["classical music", "history podcasts", "biography books",
                                    "news programs", "gardening shows"],
            "freelancer":          ["lo-fi music", "design podcasts", "business books",
                                    "streaming series", "photography"],
        },
        archetype_online_merchants={
            "academic_researcher": [
                {"merchant": "Springer Shop",     "category": "books",       "amount": 49.90},
                {"merchant": "Amazon.at",          "category": "electronics", "amount": 89.00},
                {"merchant": "Thalia",             "category": "books",       "amount": 22.50},
            ],
            "remote_employee": [
                {"merchant": "Amazon.at",          "category": "electronics", "amount": 149.00},
                {"merchant": "Zalando",            "category": "clothing",    "amount": 79.90},
                {"merchant": "MediaMarkt Online",  "category": "electronics", "amount": 299.00},
            ],
            "student": [
                {"merchant": "Amazon.at",          "category": "books",       "amount": 35.00},
                {"merchant": "Zalando",            "category": "clothing",    "amount": 45.00},
                {"merchant": "Steam",              "category": "gaming",      "amount": 29.99},
            ],
            "retiree": [
                {"merchant": "Thalia",             "category": "books",       "amount": 19.90},
                {"merchant": "Amazon.at",          "category": "household",   "amount": 55.00},
                {"merchant": "Apothekenversand",   "category": "health",      "amount": 38.00},
            ],
            "frequent_traveler": [
                {"merchant": "Amazon.at",          "category": "luggage",     "amount": 89.00},
                {"merchant": "Booking.com",        "category": "travel",      "amount": 220.00},
                {"merchant": "eBags",              "category": "luggage",     "amount": 65.00},
            ],
            "freelancer": [
                {"merchant": "Adobe Creative",     "category": "software",    "amount": 59.99},
                {"merchant": "Amazon.at",          "category": "office",      "amount": 45.00},
                {"merchant": "Etsy",               "category": "craft",       "amount": 28.00},
            ],
            "healthcare_worker": [
                {"merchant": "Amazon.at",          "category": "healthcare",  "amount": 65.00},
                {"merchant": "Zalando",            "category": "clothing",    "amount": 55.00},
                {"merchant": "Medicalshop",        "category": "healthcare",  "amount": 89.00},
            ],
        },
        archetype_transactions={},             # canonical source is locales/at.yaml
        archetype_routine_locations={},      # canonical source is locales/at.yaml
        archetype_travel_destinations={},    # canonical source is locales/at.yaml
        # Entertainment keyword → specialist merchant (AT-specific; e.g. Thalia for books, Musikverein for classical)
        # Python fallback — YAML is canonical; each value is a list so generator can rng.choice()
        hobby_orders={
            "jazz":              [{"merchant": "Rave Up Records",    "category": "music",       "amount": 22.00},
                                  {"merchant": "JPC Records",        "category": "music",       "amount": 18.00},
                                  {"merchant": "Bandcamp",           "category": "music",       "amount": 15.00}],
            "classical music":   [{"merchant": "Musikverein Shop",   "category": "music",       "amount": 35.00},
                                  {"merchant": "Gramola Wien",       "category": "music",       "amount": 28.00}],
            "gaming":            [{"merchant": "Steam",              "category": "gaming",      "amount": 39.99},
                                  {"merchant": "GOG.com",            "category": "gaming",      "amount": 29.99}],
            "video games":       [{"merchant": "Steam",              "category": "gaming",      "amount": 39.99},
                                  {"merchant": "GameStop AT",        "category": "gaming",      "amount": 49.99}],
            "photography":       [{"merchant": "Foto Bucher",        "category": "electronics", "amount": 89.00},
                                  {"merchant": "Jacky.at",           "category": "electronics", "amount": 75.00}],
            "sci-fi novels":     [{"merchant": "Thalia",             "category": "books",       "amount": 18.00},
                                  {"merchant": "Amazon.at",          "category": "books",       "amount": 14.00}],
            "fantasy novels":    [{"merchant": "Amazon.at",          "category": "books",       "amount": 16.00},
                                  {"merchant": "Thalia",             "category": "books",       "amount": 18.00}],
            "thriller novels":   [{"merchant": "Thalia",             "category": "books",       "amount": 18.00},
                                  {"merchant": "Amazon.at",          "category": "books",       "amount": 14.00}],
            "non-fiction books": [{"merchant": "Thalia",             "category": "books",       "amount": 25.00},
                                  {"merchant": "Springer Shop",      "category": "books",       "amount": 42.00}],
            "biography books":   [{"merchant": "Thalia",             "category": "books",       "amount": 22.00},
                                  {"merchant": "Morawa",             "category": "books",       "amount": 20.00}],
            "business books":    [{"merchant": "Thalia",             "category": "books",       "amount": 24.00},
                                  {"merchant": "Amazon.at",          "category": "books",       "amount": 19.00}],
            "streaming series":  [{"merchant": "Netflix",            "category": "streaming",   "amount": 15.99},
                                  {"merchant": "Amazon Prime Video", "category": "streaming",   "amount":  8.99}],
            "documentary series":[{"merchant": "Netflix",            "category": "streaming",   "amount": 15.99},
                                  {"merchant": "MUBI",               "category": "streaming",   "amount": 11.99}],
            "documentary films": [{"merchant": "Amazon.at",          "category": "streaming",   "amount": 12.99},
                                  {"merchant": "MUBI",               "category": "streaming",   "amount": 11.99}],
            "YouTube content":   [{"merchant": "YouTube Premium",    "category": "streaming",   "amount": 11.99},
                                  {"merchant": "Spotify",            "category": "streaming",   "amount":  9.99}],
            "gardening shows":   [{"merchant": "Dehner Garden",      "category": "garden",      "amount": 45.00},
                                  {"merchant": "OBI Online",         "category": "garden",      "amount": 52.00}],
            "design podcasts":   [{"merchant": "Adobe Fonts",        "category": "software",    "amount": 29.99},
                                  {"merchant": "Creative Market",    "category": "software",    "amount": 29.00}],
            "lo-fi music":       [{"merchant": "Bandcamp",           "category": "music",       "amount": 12.00},
                                  {"merchant": "Spotify Premium",    "category": "streaming",   "amount":  9.99}],
            "indie music":       [{"merchant": "Bandcamp",           "category": "music",       "amount": 12.00},
                                  {"merchant": "Spotify Premium",    "category": "streaming",   "amount":  9.99}],
            "world music":       [{"merchant": "Bandcamp",           "category": "music",       "amount": 12.00},
                                  {"merchant": "Spotify Premium",    "category": "streaming",   "amount":  9.99}],
            "true crime podcasts":[{"merchant": "Spotify Premium",   "category": "streaming",   "amount":  9.99},
                                   {"merchant": "Audible DE",        "category": "books",       "amount":  9.95}],
            "medical podcasts":  [{"merchant": "Spotify Premium",    "category": "streaming",   "amount":  9.99},
                                  {"merchant": "Audible DE",         "category": "books",       "amount":  9.95}],
            "audiobooks":        [{"merchant": "Thalia Hörbücher",   "category": "books",       "amount": 14.99},
                                  {"merchant": "Audible DE",         "category": "books",       "amount":  9.95}],
        },
        dietary_orders={
            "vegan":       [{"merchant": "denn's Biomarkt Online", "category": "organic_food",   "amount": 65.00},
                            {"merchant": "Alnavit Online",         "category": "organic_food",   "amount": 55.00}],
            "vegetarian":  [{"merchant": "denn's Biomarkt Online", "category": "organic_food",   "amount": 55.00},
                            {"merchant": "Bio & Mehr",             "category": "organic_food",   "amount": 45.00}],
            "diabetic":    [{"merchant": "Vitacost Health",        "category": "health_food",    "amount": 45.00},
                            {"merchant": "DocMorris",              "category": "health_food",    "amount": 38.00}],
            "low-sodium":  [{"merchant": "Vitacost Health",        "category": "health_food",    "amount": 40.00},
                            {"merchant": "DocMorris",              "category": "health_food",    "amount": 35.00}],
            "halal":       [{"merchant": "Halal Shop Austria",     "category": "specialty_food", "amount": 55.00},
                            {"merchant": "Zaytoun Online",         "category": "specialty_food", "amount": 48.00}],
            "kosher":      [{"merchant": "Judaica & Kosher Shop",  "category": "specialty_food", "amount": 60.00},
                            {"merchant": "Amazon.at",              "category": "specialty_food", "amount": 45.00}],
            "gluten-free": [{"merchant": "Schär Online",           "category": "health_food",    "amount": 38.00},
                            {"merchant": "denn's Biomarkt Online", "category": "health_food",    "amount": 42.00}],
        },
        # Statistik Austria 2021 census (non-religious → not assigned any affiliation node)
        religions={
            "Roman Catholic":     55.2,
            "Muslim":              8.3,
            "Orthodox Christian":  4.3,
            "Protestant":          3.3,
            "Jewish":              0.1,
            "Buddhist":            0.2,
        },
        archetype_religious_prob={
            "retiree":             0.55,
            "healthcare_worker":   0.28,
            "student":             0.18,
            "academic_researcher": 0.14,
            "remote_employee":     0.14,
            "freelancer":          0.14,
            "frequent_traveler":   0.12,
        },
        # NR-Wahl 2024
        political_parties={
            "FPÖ":   28.8,
            "ÖVP":   26.3,
            "SPÖ":   21.1,
            "NEOS":   9.1,
            "Grüne":  8.3,
        },
        archetype_political_prob={
            "student":             0.30,
            "academic_researcher": 0.25,
            "freelancer":          0.20,
            "retiree":             0.20,
            "remote_employee":     0.15,
            "healthcare_worker":   0.10,
            "frequent_traveler":   0.10,
        },
        # Austria has one of the highest vegetarian rates in Europe (~12%)
        dietary_default_pool=[
            "omnivore", "omnivore", "omnivore", "omnivore",
            "vegetarian", "vegetarian", "vegan", "gluten-free",
        ],
        income_tier_map={
            "student":             "low",
            "retiree":             "medium_low",
            "healthcare_worker":   "medium",
            "academic_researcher": "medium",
            "freelancer":          "medium",
            "remote_employee":     "medium_high",
            "frequent_traveler":   "high",
        },
        # Immoscout24 AT 2024 + Wien Energie 2024 tariffs
        apartment_profiles={
            "low":         {"size_m2": 35,  "rent": 480,  "electricity":  55, "internet": 25, "water": 18},
            "medium_low":  {"size_m2": 55,  "rent": 680,  "electricity":  72, "internet": 30, "water": 24},
            "medium":      {"size_m2": 68,  "rent": 870,  "electricity":  90, "internet": 35, "water": 30},
            "medium_high": {"size_m2": 85,  "rent": 1150, "electricity": 110, "internet": 40, "water": 36},
            "high":        {"size_m2": 115, "rent": 1650, "electricity": 145, "internet": 50, "water": 50},
        },
        utility_providers={
            "electricity": "Wien Energie",
            "internet":    "A1 Telekom",
            "rent":        "Wiener Wohnen",
            "water":       "Wien Kanal",
        },
        bmi_scale=0.90,
        height_scale_male=1.015,
        height_scale_female=1.023,
        political_donation_label="{party} – Mitgliedsbeitrag",
        political_event_label="{party} – Ortsgruppentreffen",
        salary_label_template="{employer} – Gehalt",
        religious_place_name="Pfarrkirche",
        coworking_place_types=["Co-working Space", "Café", "Bibliothek"],
        public_holidays_fixed=[
            {"month": 1,  "day": 1,  "name": "Neujahr"},
            {"month": 1,  "day": 6,  "name": "Heilige Drei Könige"},
            {"month": 5,  "day": 1,  "name": "Staatsfeiertag"},
            {"month": 8,  "day": 15, "name": "Mariä Himmelfahrt"},
            {"month": 10, "day": 26, "name": "Nationalfeiertag"},
            {"month": 11, "day": 1,  "name": "Allerheiligen"},
            {"month": 12, "day": 8,  "name": "Mariä Empfängnis"},
            {"month": 12, "day": 25, "name": "Christtag"},
            {"month": 12, "day": 26, "name": "Stefanitag"},
        ],
        easter_relative_holidays=[
            {"offset": 1,  "name": "Ostermontag"},
            {"offset": 39, "name": "Christi Himmelfahrt"},
            {"offset": 50, "name": "Pfingstmontag"},
            {"offset": 60, "name": "Fronleichnam"},
        ],
        nth_weekday_holidays=[],
        transport={
            "flight_carriers": ["Austrian Airlines", "Lufthansa", "easyJet"],
            "rail_carriers": ["ÖBB", "WESTbahn"],
            "hotel_merchants": ["Booking.com", "Hotels.at", "HRS"],
        },
        salary_config={
            "day_of_month": 25,
            "freelancer_invoice_merchants": ["Stripe Payout", "PayPal Business", "SEPA Bank Transfer"],
            "student_scholarship_name": "Studienbeihilfe / ÖH-Förderung",
            "retiree_pension_name": "Pensionsversicherungsanstalt",
        },
        union_config={
            "names": ["GPA (Gewerkschaft der Privatangestellten)", "vida (Gewerkschaft vida)",
                      "GÖD (Gewerkschaft öffentlicher Dienst)", "PRO-GE", "AK (Arbeiterkammer)"],
            "archetype_prob": {
                "healthcare_worker": 0.65, "academic_researcher": 0.30,
                "remote_employee": 0.20,   "student": 0.10,
                "freelancer": 0.05,        "frequent_traveler": 0.10, "retiree": 0.05,
            },
            "dues_range": [10, 30],
            "label_dues":  "{union} – Mitgliedsbeitrag",
            "label_event": "{union} – Generalversammlung",
        },
    )


def _make_us_config() -> LocaleConfig:
    """United States — hardcoded fallback (canonical source is locales/us.yaml)."""
    return LocaleConfig(
        country_code="US", faker_locale="en_US", currency="USD",
        cities=[
            "New York", "Los Angeles", "Chicago", "Houston", "Phoenix",
            "Philadelphia", "San Antonio", "San Diego", "Dallas", "San Jose",
            "Austin", "Seattle", "Denver", "Boston", "Atlanta",
        ],
        employer_pools={
            "university":   ["MIT", "Stanford University", "UC Berkeley", "University of Chicago",
                             "Columbia University", "New York University", "Carnegie Mellon University",
                             "University of Michigan", "UCLA", "Boston University"],
            "tech_company": ["Google", "Microsoft", "Apple", "Amazon", "Meta",
                             "Salesforce", "Stripe", "Palantir Technologies",
                             "Cloudflare", "Databricks"],
            "consulting":   ["McKinsey & Company", "Boston Consulting Group", "Deloitte Consulting",
                             "Accenture", "Bain & Company", "PwC Advisory", "KPMG Consulting",
                             "Oliver Wyman", "Booz Allen Hamilton", "Gartner"],
            "financial":    ["JPMorgan Chase", "Goldman Sachs", "Morgan Stanley", "BlackRock",
                             "Fidelity Investments", "Vanguard", "Citibank",
                             "Bank of America", "Wells Fargo", "American Express"],
            "pharma":       ["Pfizer", "Johnson & Johnson", "Merck & Co.", "AbbVie",
                             "Bristol Myers Squibb", "Eli Lilly", "AstraZeneca US",
                             "Moderna", "Gilead Sciences", "Amgen"],
            "media":        ["The New York Times", "Bloomberg LP", "Warner Bros. Discovery",
                             "NBCUniversal", "The Washington Post", "Reuters",
                             "Condé Nast", "Vox Media", "BuzzFeed", "Hearst Communications"],
            "hospital":     ["Mayo Clinic", "Cleveland Clinic", "Johns Hopkins Hospital",
                             "Massachusetts General Hospital", "NewYork-Presbyterian Hospital",
                             "UCSF Medical Center", "Cedars-Sinai Medical Center",
                             "Northwestern Memorial Hospital", "Houston Methodist Hospital",
                             "Brigham and Women's Hospital"],
            "self_employed": ["Self-employed"],
            "none": [""],
        },
        coauthor_orgs=[
            "MIT", "Stanford University", "Carnegie Mellon", "UC Berkeley", "Caltech",
            "Columbia University", "University of Chicago", "Yale University",
            "Princeton University", "Harvard University",
        ],
        archetype_job_titles={
            "academic_researcher": ["Assistant Professor", "Postdoctoral Researcher",
                                    "Research Scientist", "Associate Professor"],
            "remote_employee":     ["Software Engineer", "Product Manager", "Data Scientist",
                                    "UX Designer", "Cloud Architect"],
            "frequent_traveler":   ["Regional Sales Director", "Business Consultant",
                                    "Account Executive", "VP of Business Development"],
            "student":             ["Undergraduate Student", "Graduate Student", "PhD Candidate"],
            "healthcare_worker":   ["Registered Nurse", "Physician Assistant", "Medical Technologist",
                                    "Licensed Pharmacist", "Physical Therapist"],
            "retiree":             ["Retired"],
            "freelancer":          ["Freelance Developer", "Independent Consultant",
                                    "Content Creator", "Graphic Designer", "Copywriter"],
        },
        archetype_entertainment={
            "academic_researcher": ["classical music", "science podcasts", "non-fiction books",
                                    "documentary films", "TED talks"],
            "remote_employee":     ["indie music", "tech podcasts", "sci-fi novels",
                                    "Netflix series", "video games"],
            "frequent_traveler":   ["jazz", "business podcasts", "travel blogs",
                                    "audiobooks", "true crime podcasts"],
            "student":             ["hip-hop", "true crime podcasts", "fantasy novels",
                                    "YouTube content", "video games"],
            "healthcare_worker":   ["country music", "medical podcasts", "thriller novels",
                                    "documentary series", "true crime"],
            "retiree":             ["country music", "history podcasts", "biography books",
                                    "news TV", "gardening shows"],
            "freelancer":          ["lo-fi music", "design podcasts", "business books",
                                    "streaming series", "photography"],
        },
        archetype_online_merchants={
            "academic_researcher": [
                {"merchant": "Amazon.com",      "category": "books",       "amount": 39.99},
                {"merchant": "Chegg",           "category": "books",       "amount": 19.99},
                {"merchant": "Best Buy",        "category": "electronics", "amount": 129.00},
            ],
            "remote_employee": [
                {"merchant": "Amazon.com",      "category": "electronics", "amount": 149.00},
                {"merchant": "Best Buy",        "category": "electronics", "amount": 299.00},
                {"merchant": "Zappos",          "category": "clothing",    "amount": 89.00},
            ],
            "student": [
                {"merchant": "Amazon.com",      "category": "books",       "amount": 29.99},
                {"merchant": "Target",          "category": "clothing",    "amount": 45.00},
                {"merchant": "Steam",           "category": "gaming",      "amount": 29.99},
            ],
            "retiree": [
                {"merchant": "Amazon.com",      "category": "books",       "amount": 15.99},
                {"merchant": "Walmart.com",     "category": "household",   "amount": 55.00},
                {"merchant": "CVS Pharmacy",    "category": "health",      "amount": 38.00},
            ],
            "frequent_traveler": [
                {"merchant": "Amazon.com",      "category": "luggage",     "amount": 89.00},
                {"merchant": "Expedia",         "category": "travel",      "amount": 320.00},
                {"merchant": "Samsonite",       "category": "luggage",     "amount": 149.00},
            ],
            "freelancer": [
                {"merchant": "Adobe Creative",  "category": "software",    "amount": 59.99},
                {"merchant": "Amazon.com",      "category": "office",      "amount": 45.00},
                {"merchant": "Etsy",            "category": "craft",       "amount": 28.00},
            ],
            "healthcare_worker": [
                {"merchant": "Amazon.com",      "category": "healthcare",  "amount": 65.00},
                {"merchant": "Scrubs & Beyond", "category": "clothing",    "amount": 75.00},
                {"merchant": "Costco",          "category": "household",   "amount": 120.00},
            ],
        },
        archetype_transactions={},          # canonical source is locales/us.yaml
        archetype_routine_locations={},     # canonical source is locales/us.yaml
        # Python fallback — YAML is canonical; each value is a list so generator can rng.choice()
        hobby_orders={
            "jazz":               [{"merchant": "Bandcamp",           "category": "music",       "amount": 22.00},
                                   {"merchant": "Blue Note Records",  "category": "music",       "amount": 28.00}],
            "classical music":    [{"merchant": "ArkivMusic",         "category": "music",       "amount": 29.99},
                                   {"merchant": "Amazon.com",         "category": "music",       "amount": 22.00}],
            "gaming":             [{"merchant": "Steam",              "category": "gaming",      "amount": 39.99},
                                   {"merchant": "GOG.com",            "category": "gaming",      "amount": 29.99}],
            "video games":        [{"merchant": "Steam",              "category": "gaming",      "amount": 39.99},
                                   {"merchant": "GameStop",           "category": "gaming",      "amount": 49.99}],
            "photography":        [{"merchant": "B&H Photo Video",    "category": "electronics", "amount": 149.00},
                                   {"merchant": "Adorama",            "category": "electronics", "amount": 129.00}],
            "sci-fi novels":      [{"merchant": "Amazon.com",         "category": "books",       "amount": 14.99},
                                   {"merchant": "Barnes & Noble",     "category": "books",       "amount": 16.99}],
            "fantasy novels":     [{"merchant": "Amazon.com",         "category": "books",       "amount": 14.99},
                                   {"merchant": "Barnes & Noble",     "category": "books",       "amount": 16.99}],
            "thriller novels":    [{"merchant": "Barnes & Noble",     "category": "books",       "amount": 16.99},
                                   {"merchant": "Amazon.com",         "category": "books",       "amount": 13.99}],
            "non-fiction books":  [{"merchant": "Amazon.com",         "category": "books",       "amount": 18.99},
                                   {"merchant": "Barnes & Noble",     "category": "books",       "amount": 19.99}],
            "biography books":    [{"merchant": "Amazon.com",         "category": "books",       "amount": 16.99},
                                   {"merchant": "Audible",            "category": "books",       "amount": 14.95}],
            "business books":     [{"merchant": "Amazon.com",         "category": "books",       "amount": 18.99},
                                   {"merchant": "Barnes & Noble",     "category": "books",       "amount": 22.99}],
            "streaming series":   [{"merchant": "Netflix",            "category": "streaming",   "amount": 15.99},
                                   {"merchant": "Hulu",               "category": "streaming",   "amount": 17.99}],
            "Netflix series":     [{"merchant": "Netflix",            "category": "streaming",   "amount": 15.99},
                                   {"merchant": "Max",                "category": "streaming",   "amount": 15.99}],
            "documentary series": [{"merchant": "Netflix",            "category": "streaming",   "amount": 15.99},
                                   {"merchant": "Max",                "category": "streaming",   "amount": 15.99}],
            "documentary films":  [{"merchant": "Amazon.com",         "category": "streaming",   "amount": 12.99},
                                   {"merchant": "Apple TV+",          "category": "streaming",   "amount":  9.99}],
            "YouTube content":    [{"merchant": "YouTube Premium",    "category": "streaming",   "amount": 13.99},
                                   {"merchant": "Patreon",            "category": "streaming",   "amount": 10.00}],
            "gardening shows":    [{"merchant": "Home Depot Online",  "category": "garden",      "amount": 65.00},
                                   {"merchant": "Burpee Seeds",       "category": "garden",      "amount": 38.00}],
            "design podcasts":    [{"merchant": "Adobe Fonts",        "category": "software",    "amount": 29.99},
                                   {"merchant": "Creative Market",    "category": "software",    "amount": 29.00}],
            "lo-fi music":        [{"merchant": "Bandcamp",           "category": "music",       "amount": 12.00},
                                   {"merchant": "Spotify Premium",    "category": "streaming",   "amount":  9.99}],
            "indie music":        [{"merchant": "Bandcamp",           "category": "music",       "amount": 12.00},
                                   {"merchant": "Amazon Music",       "category": "streaming",   "amount":  8.99}],
            "world music":        [{"merchant": "Bandcamp",           "category": "music",       "amount": 12.00},
                                   {"merchant": "Spotify Premium",    "category": "streaming",   "amount":  9.99}],
            "hip-hop":            [{"merchant": "Apple Music",        "category": "music",       "amount": 10.99},
                                   {"merchant": "Spotify Premium",    "category": "streaming",   "amount":  9.99}],
            "country music":      [{"merchant": "Apple Music",        "category": "music",       "amount": 10.99},
                                   {"merchant": "Amazon Music",       "category": "streaming",   "amount":  8.99}],
            "true crime podcasts":[{"merchant": "Spotify Premium",    "category": "streaming",   "amount":  9.99},
                                   {"merchant": "Audible",            "category": "books",       "amount": 14.95}],
            "medical podcasts":   [{"merchant": "Spotify Premium",    "category": "streaming",   "amount":  9.99},
                                   {"merchant": "Audible",            "category": "books",       "amount": 14.95}],
            "audiobooks":         [{"merchant": "Audible",            "category": "books",       "amount": 14.95},
                                   {"merchant": "Libro.fm",           "category": "books",       "amount": 14.99}],
            "TED talks":          [{"merchant": "Coursera",           "category": "education",   "amount": 49.00},
                                   {"merchant": "MasterClass",        "category": "education",   "amount": 15.00}],
            "travel blogs":       [{"merchant": "REI Co-op",          "category": "outdoor",     "amount": 89.00},
                                   {"merchant": "Amazon.com",         "category": "outdoor",     "amount": 55.00}],
            "business podcasts":  [{"merchant": "Audible",            "category": "books",       "amount": 14.95},
                                   {"merchant": "Spotify Premium",    "category": "streaming",   "amount":  9.99}],
        },
        dietary_orders={
            "vegan":       [{"merchant": "Thrive Market",        "category": "organic_food",   "amount": 69.99},
                            {"merchant": "Amazon.com",           "category": "organic_food",   "amount": 55.00}],
            "vegetarian":  [{"merchant": "Thrive Market",        "category": "organic_food",   "amount": 59.99},
                            {"merchant": "iHerb",                "category": "organic_food",   "amount": 42.99}],
            "diabetic":    [{"merchant": "Vitacost",             "category": "health_food",    "amount": 45.00},
                            {"merchant": "Amazon.com",           "category": "health_food",    "amount": 38.00}],
            "low-sodium":  [{"merchant": "Vitacost",             "category": "health_food",    "amount": 40.00},
                            {"merchant": "Healthy Heart Market", "category": "health_food",    "amount": 48.00}],
            "halal":       [{"merchant": "Midamar Halal",        "category": "specialty_food", "amount": 65.00},
                            {"merchant": "Crescent Foods Online","category": "specialty_food", "amount": 58.00}],
            "kosher":      [{"merchant": "Kosher.com",           "category": "specialty_food", "amount": 70.00},
                            {"merchant": "Aron's Kosher",        "category": "specialty_food", "amount": 62.00}],
            "gluten-free": [{"merchant": "Bob's Red Mill Online","category": "health_food",    "amount": 42.00},
                            {"merchant": "Thrive Market",        "category": "health_food",    "amount": 48.00}],
        },
        # Pew Research Center 2023
        religions={
            "Protestant":           42.0,
            "Catholic":             20.0,
            "Evangelical Christian": 24.0,
            "Jewish":                2.0,
            "Muslim":                1.0,
            "Hindu":                 1.0,
            "Buddhist":              1.0,
            "Latter-day Saints":     2.0,
        },
        archetype_religious_prob={
            "retiree":             0.55,
            "healthcare_worker":   0.30,
            "student":             0.22,
            "academic_researcher": 0.16,
            "remote_employee":     0.16,
            "freelancer":          0.16,
            "frequent_traveler":   0.14,
        },
        # Gallup 2023
        political_parties={
            "Democratic Party": 47.0,
            "Republican Party": 44.0,
            "Independent":       9.0,
        },
        archetype_political_prob={
            "student":             0.35,
            "academic_researcher": 0.28,
            "freelancer":          0.22,
            "retiree":             0.22,
            "remote_employee":     0.18,
            "healthcare_worker":   0.12,
            "frequent_traveler":   0.12,
        },
        dietary_default_pool=[
            "omnivore", "omnivore", "omnivore", "omnivore", "omnivore",
            "vegetarian", "vegan", "gluten-free",
        ],
        income_tier_map={
            "student":             "low",
            "retiree":             "medium_low",
            "healthcare_worker":   "medium",
            "academic_researcher": "medium",
            "freelancer":          "medium",
            "remote_employee":     "medium_high",
            "frequent_traveler":   "high",
        },
        # Zillow 2024 + EIA 2023
        apartment_profiles={
            "low":         {"size_m2": 40,  "rent":  850, "electricity":  75, "internet": 50, "water": 30},
            "medium_low":  {"size_m2": 60,  "rent": 1200, "electricity": 100, "internet": 60, "water": 40},
            "medium":      {"size_m2": 75,  "rent": 1600, "electricity": 130, "internet": 70, "water": 50},
            "medium_high": {"size_m2": 95,  "rent": 2100, "electricity": 160, "internet": 80, "water": 60},
            "high":        {"size_m2": 130, "rent": 3200, "electricity": 210, "internet": 90, "water": 80},
        },
        utility_providers={
            "electricity": "Regional Electric Utility",
            "internet":    "Comcast / Xfinity",
            "rent":        "Property Management LLC",
            "water":       "Municipal Water Dept.",
        },
        bmi_scale=1.00,
        height_scale_male=1.00,
        height_scale_female=1.00,
        political_donation_label="{party} – Campaign contribution",
        political_event_label="{party} – Local chapter meeting",
        salary_label_template="{employer} – Salary",
        religious_place_name="Community Church",
        coworking_place_types=["WeWork", "Coffee Shop", "Public Library"],
        public_holidays_fixed=[
            {"month": 1,  "day": 1,  "name": "New Year's Day"},
            {"month": 6,  "day": 19, "name": "Juneteenth"},
            {"month": 7,  "day": 4,  "name": "Independence Day"},
            {"month": 11, "day": 11, "name": "Veterans Day"},
            {"month": 12, "day": 25, "name": "Christmas Day"},
        ],
        easter_relative_holidays=[],
        nth_weekday_holidays=[
            {"month": 1,  "week":  3, "weekday": 0, "name": "Martin Luther King Jr. Day"},
            {"month": 2,  "week":  3, "weekday": 0, "name": "Presidents' Day"},
            {"month": 5,  "week": -1, "weekday": 0, "name": "Memorial Day"},
            {"month": 9,  "week":  1, "weekday": 0, "name": "Labor Day"},
            {"month": 10, "week":  2, "weekday": 0, "name": "Columbus Day"},
            {"month": 11, "week":  4, "weekday": 3, "name": "Thanksgiving"},
        ],
        transport={
            "flight_carriers": ["Delta Air Lines", "United Airlines", "American Airlines", "Southwest Airlines"],
            "rail_carriers": ["Amtrak"],
            "hotel_merchants": ["Booking.com", "Expedia", "Hotels.com", "Marriott"],
        },
        salary_config={
            "day_of_month": 15,
            "freelancer_invoice_merchants": ["Stripe Payout", "PayPal Business", "Direct Bank Deposit"],
            "student_scholarship_name": "Federal Student Aid / Scholarship",
            "retiree_pension_name": "Social Security Payment",
        },
        union_config={
            "names": ["AFL-CIO", "Teamsters (IBT)", "SEIU", "UAW", "NEA"],
            "archetype_prob": {
                "healthcare_worker": 0.15, "academic_researcher": 0.25,
                "remote_employee": 0.12,   "student": 0.08,
                "freelancer": 0.03,        "frequent_traveler": 0.08, "retiree": 0.05,
            },
            "dues_range": [20, 60],
            "label_dues":  "{union} – Membership dues",
            "label_event": "{union} – Annual meeting",
        },
    )


# Eagerly-built singletons — avoid re-parsing YAML on every access
AT_CONFIG: LocaleConfig = None   # type: ignore[assignment]
US_CONFIG: LocaleConfig = None   # type: ignore[assignment]
DE_CONFIG: LocaleConfig = None   # type: ignore[assignment]
GB_CONFIG: LocaleConfig = None   # type: ignore[assignment]
FR_CONFIG: LocaleConfig = None   # type: ignore[assignment]


def _init_singletons() -> None:
    global AT_CONFIG, US_CONFIG, DE_CONFIG, GB_CONFIG, FR_CONFIG
    AT_CONFIG = get_locale("AT")
    US_CONFIG = get_locale("US")
    # Best-effort load — locales that aren't on disk simply stay None.
    for cc in ("DE", "GB", "FR"):
        try:
            globals()[f"{cc}_CONFIG"] = get_locale(cc)
        except Exception:
            globals()[f"{cc}_CONFIG"] = None


_init_singletons()


def missing_transaction_pools(locales: Iterable[str], archetypes: Iterable[str]) -> list[tuple[str, str]]:
    """Return sorted (locale, archetype) pairs whose transaction pool is absent or empty."""
    archetypes = list(archetypes)
    missing = []
    for loc in locales:
        pools = get_locale(loc).archetype_transactions
        missing += [(loc, a) for a in archetypes if not pools.get(a)]
    return sorted(missing)
