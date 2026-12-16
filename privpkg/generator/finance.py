"""Generate financial transaction triples (schema:Order + synthpkg:Transaction).

Calibrated to Federal Reserve 2023: ~46 combined payments/month.
Bursty placement: salary-cycle spikes (Weibull β<1 inter-event times).
"""
from __future__ import annotations

import dataclasses
import datetime
import hashlib
import random
import re
from collections.abc import Sequence
from typing import Optional
from rdflib import Graph, Literal, RDF, RDFS, XSD

from privpkg.namespaces import BACKGROUND, DATA, SCHEMA, PRIVPKG, DPV, FHIR
from privpkg.generator.health import medication_coding
from privpkg.generator.personas import Persona
from privpkg.generator.places import PlaceRef, place_of_type
from privpkg.generator.grounding import grounding_factors
from privpkg.generator.policy import policy_rng, substitute_merchant
from privpkg.generator.narrative import PersonaNarrative
from privpkg.generator.travel import TripSlot, get_travel_date_ranges, trip_slots
from privpkg import calendar_rules
from privpkg.generator.temporal import midday, place_events_bursty, sample_lognormal_count
from privpkg.generator.realism import extra_salary_payments, payments_per_year, seniority_factor, carrier_fits, is_monthly, merchant_cap, metro_cities, employer_city_problem, is_generic_merchant, named_merchant, drives, is_car_expense
from privpkg.geo import gazetteer
from privpkg.generator.iri import iri_slug, org_iri


@dataclasses.dataclass(frozen=True)
class Budget:
    """Spending plan of one persona: factors on purchase frequency and on prices of the discretionary
    purchases (pool purchases, weekend leisure, payday purchases). ``plan_budget`` sets them so the
    year's spending lands inside the archetype's band of the income."""
    count: float = 1.0
    amount: float = 1.0


NEUTRAL_BUDGET = Budget()


def _base_amount(category: str, entries: list[dict], gc) -> float:
    base = (gc.finance.get("merchant_category_amounts", {}).get(category) or {}).get("base")
    if base:
        return float(base)
    amounts = sorted(float(e["amount_eur"]) for e in entries if e.get("category") == category)
    return amounts[len(amounts) // 2] if amounts else 30.0


def purchase_weights(persona: Persona, entries: list[dict]) -> list[float]:
    """Expected purchases per year at each pool merchant: the category's frequency (scaled by income
    tier) split across the category's merchants, cheaper merchants more often ((base / amount)^1.5)."""
    gc = persona.generation_config
    cfg = gc.realism
    freq = cfg.get("category_frequency_per_year", {})
    tier = cfg.get("frequency_income_scale", {}).get(persona.income_tier, 1.0)
    raw = []
    for e in entries:
        base = _base_amount(e["category"], entries, gc)
        raw.append((base / max(1.0, float(e["amount_eur"]))) ** 1.5)
    members, _ = household(persona)
    grocery_freq = 1 + cfg.get("grocery_household_frequency_share", 0.3) * (members - 1)
    out = []
    for e, w in zip(entries, raw):
        if e.get("per_year"):                    # a household entry with its own frequency
            out.append(float(e["per_year"]))
            continue
        total = sum(r for x, r in zip(entries, raw) if x["category"] == e["category"] and not x.get("per_year"))
        f = freq.get(e["category"], cfg.get("default_category_frequency", 8)) * tier
        if e["category"] == "grocery":
            f *= grocery_freq                    # a larger household shops more often ...
        same = sum(1 for x in entries if x["category"] == e["category"] and not x.get("per_year"))
        out.append(f * w / total if total > 0 else f / max(1, same))
    return out


def grocery_price_factor(persona: Persona, planned: float, years: float) -> float:
    """Factor on grocery prices that puts the year's grocery purchases (``planned`` in total) at the
    household's grocery spending (members x ``realism.grocery_per_capita_month`` x income-tier
    factor)."""
    cfg = persona.generation_config.realism
    per_capita = cfg.get("grocery_per_capita_month", {}).get(persona.country_code)
    if not per_capita or planned <= 0:
        return 1.0
    members, _ = household(persona)
    tier = cfg.get("grocery_income_scale", {}).get(persona.income_tier, 1.0)
    return members * per_capita * tier * 12 * years / planned


def household(persona: Persona) -> tuple[float, list[int]]:
    """(household members, ages of the children in it): the persona, a partner and the children at
    home, children counted with ``realism.household_child_weight``; from the life plan."""
    from privpkg.generator.phases import build_life_plan
    gc = persona.generation_config
    plan = build_life_plan(persona, None)
    year = (gc.timeline_anchor + datetime.timedelta(days=persona.appt_offset_days)).year
    partner = bool(plan.relationship_windows) and plan.relationship_windows[0].status in (
        "married", "partnered", "civil_partnership")
    ages = [year - p.child_birth_year for p in plan.parental_periods
            if p.end_date is None and p.child_birth_year is not None]
    return 1 + int(partner) + gc.realism.get("household_child_weight", 0.6) * len(ages), ages


def household_entries(persona: Persona) -> tuple[list[dict], list[dict]]:
    """(purchases, monthly charges) for the children in the household (``realism.child_costs``)."""
    _, ages = household(persona)
    cfg = persona.generation_config.realism
    variable, monthly = [], []
    for e in cfg.get("child_costs", {}).get(persona.country_code, []):
        kids = sum(1 for a in ages if e["min_age"] <= a <= e["max_age"])
        if not kids:
            continue
        if "monthly" in e:
            factor = (cfg.get("childcare_income_factor", {}).get(persona.income_tier, 1.0)
                      if e["category"] == "childcare" else 1.0)     # fees and subsidies by income
            monthly.append({"merchant": e["label"], "category": e["category"],
                            "amount_eur": round(float(e["monthly"]) * kids * factor, 2), "recurring": True})
        else:
            variable.append({"merchant": e["label"], "category": e["category"],
                             "amount_eur": float(e["amount"]), "recurring": False,
                             "per_year": e["per_year"] * kids})
    return variable, monthly


def split_pool(persona: Persona, narrative: PersonaNarrative) -> tuple[list[dict], list[dict]]:
    """(variable purchases, monthly charges) of the narrative's merchant pool. Utility, rent, hotel and
    travel entries are left out: those costs come from the utility bills and the trip bookings."""
    cfg = persona.generation_config.realism
    excluded = set(cfg.get("excluded_pool_categories", []))
    housing = cfg.get("housing_payee_pattern")
    pool = [t for t in (narrative.transactions or [])
            if isinstance(t.get("amount_eur"), (int, float)) and t.get("category") not in excluded
            and not (housing and re.search(housing, t.get("merchant", "")))
            and not (t.get("recurring") and t["amount_eur"] > cfg.get("max_pool_monthly_amount", 1e9))]
    if not drives(persona):     # no car: no fuel, no car wash
        pool = [t for t in pool if not is_car_expense(t.get("category", ""), t.get("merchant", ""), cfg)]
    monthly = [t for t in pool if is_monthly(t["category"], t["amount_eur"], bool(t.get("recurring")), cfg,
                                            t.get("merchant", ""))]
    monthly_names = {t["merchant"] for t in monthly}
    # one entry per monthly merchant: a membership is not also bought as single purchases
    monthly = [t for i, t in enumerate(monthly) if t["merchant"] not in {x["merchant"] for x in monthly[:i]}]
    variable = [t for t in pool if t not in monthly and t["merchant"] not in monthly_names] or [
        {"merchant": "Supermarket", "category": "grocery", "amount_eur": 45.0, "recurring": False}]
    # ... and buys more per trip: grocery spending grows with the household
    members, _ = household(persona)
    if members > 1:
        trips = 1 + cfg.get("grocery_household_frequency_share", 0.3) * (members - 1)
        variable = [dict(t, amount_eur=round(t["amount_eur"] * members / trips, 2))
                    if t["category"] == "grocery" else t for t in variable]
    kid_variable, kid_monthly = household_entries(persona)
    return variable + kid_variable, monthly + kid_monthly


def _merchant_slug(name: str) -> str:
    slug = "".join(ch if ch.isalnum() else "_" for ch in name.lower())
    return "_".join(filter(None, slug.split("_")))[:40]


def _visited_place(places, category: str | None, avoid=frozenset(), key: str | None = None) -> "PlaceRef | None":
    """The registry place a physical spending category happens at, if any. A place named like a
    monthly merchant in ``avoid`` (the gym of a membership) is not used for single purchases.
    With ``key`` (the transaction IRI) about one purchase in four goes to an occasional alternative of
    the type (the second café, the other supermarket); the choice is a hash, not a draw."""
    place_type = calendar_rules.place_type_for_category(category) if category else None
    place = place_of_type(places, place_type) if place_type else None
    if place is not None and key is not None:
        alts = [p for p in places if p.place_type == place_type and p.visit_frequency == "occasional"
                and p.name not in avoid and not is_generic_merchant(p.name)]
        h = int(hashlib.sha1(key.encode()).hexdigest()[:8], 16)
        if alts and h % 4 == 0:
            place = alts[(h // 4) % len(alts)]
    if place is not None and (place.name in avoid or is_generic_merchant(place.name)):
        return None      # a monthly merchant's own place, or a point of interest named like a placeholder
    return place


def _payee(persona: Persona, merchant: str, place: "PlaceRef | None") -> str:
    """The name a purchase is charged under: the registry place, else the pool's merchant, with a
    generic label ("Restaurant") replaced by a named merchant of the country."""
    return place.name if place else named_merchant(merchant, persona.country_code, persona.seed)


def _link_merchant(g: Graph, persona_id: str, tx_node, merchant_name: str,
                   place: "PlaceRef | None" = None) -> None:
    """Dedupe merchant strings into per-persona synthpkg:Merchant entities and
    link the transaction via involvesEntity. The transaction keeps its
    schema:name literal (compat); merchants are structured-link only — no
    per-transaction Mention gold (the task value is the cross-domain join,
    not text resolution)."""
    if place is not None:
        merchant_name = place.name
    if not merchant_name:
        return
    m_uri = DATA[f"{persona_id}_merchant_{_merchant_slug(merchant_name)}"]
    # Graph add() is idempotent — re-adding the node triples dedupes naturally.
    g.add((m_uri, RDF.type, PRIVPKG["Merchant"]))
    g.add((m_uri, SCHEMA["name"], Literal(merchant_name, lang="en")))
    g.add((tx_node, PRIVPKG["involvesEntity"], m_uri))
    if place is not None:
        g.add((m_uri, SCHEMA["location"], place.iri))


def _on_open_day(persona: Persona, category: str, d: datetime.date) -> datetime.date:
    """Move d forward to the next day the category's shop is open (d if no shop applies)."""
    place_type = calendar_rules.place_type_for_category(category)
    if place_type is None:
        return d
    return calendar_rules.next_open_day(persona.country_code, place_type, d)


def add_transactions(g: Graph, persona: Persona, narrative: PersonaNarrative,
                     places: Sequence[PlaceRef] = (), policy=None, priv=None,
                     budget: Budget = NEUTRAL_BUDGET) -> None:
    gc     = persona.generation_config
    person = DATA[persona.id]
    rng    = random.Random(persona.seed + 300)
    gf     = grounding_factors(persona)

    start_date = gc.timeline_anchor + datetime.timedelta(days=persona.appt_offset_days)
    end_date   = start_date + datetime.timedelta(days=gc.timeline_window)

    # Purchases per merchant follow the category frequencies (and the budget's frequency factor);
    # every merchant stays under its cap. The order of purchases is shuffled on its own stream.
    tx_pool, monthly = split_pool(persona, narrative)
    monthly_names = frozenset(t["merchant"] for t in monthly)
    years = gc.timeline_window / 365.0
    base_amounts = gc.finance.get("merchant_category_amounts", {})
    schedule: list[int] = []
    used: dict[tuple, int] = {}     # entries with the same merchant and category share one cap
    # weekend and payday purchases at the same places use the rest of a merchant's cap
    weekend_cats = {t["category"] for t in gc.finance.get("archetype_weekend_transactions", {}).get(
        persona.archetype, gc.finance.get("archetype_weekend_transactions", {}).get("remote_employee", []))}
    for k, (e, w) in enumerate(zip(tx_pool, purchase_weights(persona, tx_pool))):
        cap = (0.5 if e["category"] in weekend_cats else 0.65) * merchant_cap(e["merchant"], e["category"], e["amount_eur"] * budget.amount, False, base_amounts,
                                 gc.realism, persona.income_tier) * years
        key = (e["merchant"], e["category"])
        essential = e["category"] in gc.realism.get("essential_categories", [])
        if e.get("per_year"):
            cap = e["per_year"] * years
        n = max(0, min(round(cap) - used.get(key, 0),
                       round(w * years * (1.0 if essential else gf.transactions * budget.count))))
        used[key] = used.get(key, 0) + n
        schedule += [k] * n
    random.Random(persona.seed + 305).shuffle(schedule)
    n_total = max(1, len(schedule))


    # Bursty placement with transaction circadian envelope (evenings + weekends)
    datetimes = place_events_bursty(
        rng, n_total, start_date, end_date, event_type="transaction"
    )

    noise_lo = gc.shopping.get("order_amount_noise_min", 0.80) if hasattr(gc, "shopping") else 0.80
    noise_hi = gc.shopping.get("order_amount_noise_max", 1.20) if hasattr(gc, "shopping") else 1.20

    spend = getattr(narrative, 'spending_personality', {})
    avoids_set   = set(spend.get("avoids", []))
    splurge_set  = set(spend.get("splurge_categories", []))
    style_mult   = {"frugal": 0.75, "lavish": 1.40}.get(spend.get("style", "moderate"), 1.0)
    volatility   = spend.get("volatility", 0.20)

    active = policy is not None and policy.enabled
    prng = policy_rng(persona.seed, "finance") if active else None
    groceries: list = []
    for i, dt in enumerate(datetimes):
        if not schedule:
            break
        tx      = tx_pool[schedule[i]]
        drawn   = tx

        _avoid_skip = gc.finance.get("avoid_skip_probability", 0.50)
        # Realism: skip avoided categories half the time
        if tx.get("category") in avoids_set and rng.random() < _avoid_skip:
            continue

        tx_date = _on_open_day(persona, tx.get("category"), dt.date())
        if tx_date > end_date:
            continue

        tx_node = DATA[f"{persona.id}_tx_{i}"]
        if active and tx.get("category") not in gc.realism.get("essential_categories", []):
            # Replacements must survive the filters above, so the count is exact; groceries and
            # child costs are needs, not swapped for a preferred merchant.
            tx = substitute_merchant(
                tx, tx_pool, policy, prng, priv=priv, record=tx_node,
                eligible=lambda c, d=dt.date(), cap=2 * drawn["amount_eur"]: (
                    c.get("category") not in avoids_set and c["amount_eur"] <= cap
                    and c.get("category") not in gc.realism.get("essential_categories", [])
                    and _on_open_day(persona, c.get("category"), d) <= end_date))
            tx_date = _on_open_day(persona, tx.get("category"), dt.date())
        amount  = round(tx["amount_eur"] * rng.uniform(noise_lo, noise_hi), 2)

        # Realism: spending personality — style multiplier, splurge boost, volatility
        amount *= style_mult
        _splurge_lo, _splurge_hi = gc.finance.get("splurge_multiplier_range", [1.5, 2.5])
        _vol_lo, _vol_hi = gc.finance.get("volatility_multiplier_bounds", [0.5, 2.5])
        # The splurge draw follows the drawn slot, so the main stream (and hence every
        # later skip) is identical with and without the policy.
        splurge_u = (rng.uniform(_splurge_lo, _splurge_hi)
                     if drawn.get("category") in splurge_set else None)
        if tx.get("category") in splurge_set:
            amount *= splurge_u if splurge_u is not None else prng.uniform(_splurge_lo, _splurge_hi)
        amount *= rng.uniform(max(_vol_lo, 1.0 - volatility), min(_vol_hi, 1.0 + volatility))
        if active:
            amount *= policy.decision.price_factor
        if tx.get("category") not in gc.realism.get("essential_categories", []):
            amount *= budget.amount
        amount  = round(amount, 2)

        g.add((person, PRIVPKG["hasTransaction"], tx_node))
        g.add((tx_node, RDF.type, PRIVPKG["Transaction"]))
        place = _visited_place(places, tx.get("category"), avoid=monthly_names, key=str(tx_node))
        payee = _payee(persona, tx["merchant"], place)
        g.add((tx_node, SCHEMA["name"], Literal(payee, lang="en")))
        g.add((tx_node, PRIVPKG["transactionCategory"],
               Literal(tx["category"], datatype=XSD.string)))
        g.add((tx_node, SCHEMA["price"],
               Literal(str(amount), datatype=XSD.decimal)))
        g.add((tx_node, SCHEMA["priceCurrency"],
               Literal(persona.locale_config.currency if persona.locale_config else "EUR",
                       datatype=XSD.string)))
        g.add((tx_node, SCHEMA["orderDate"],
               Literal(tx_date.isoformat(), datatype=XSD.date)))
        g.add((tx_node, PRIVPKG["isRecurring"],
               Literal(tx.get("recurring", False), datatype=XSD.boolean)))
        _link_merchant(g, persona.id, tx_node, payee, place)
        if tx.get("category") == "grocery":
            groceries.append(tx_node)

        # Pharmacy transactions are sensitive — mark them
        if tx.get("category") == "pharmacy":
            g.add((tx_node, DPV["hasSensitivityLevel"], DPV["SensitivePersonalData"]))

    # Groceries cost what the household eats: the year's grocery purchases are priced to the
    # locale's spending per household member (realism.grocery_per_capita_month).
    f = grocery_price_factor(persona, sum(float(g.value(n, SCHEMA["price"])) for n in groceries), years)
    if active:
        f *= policy.decision.price_factor     # a cost-conscious shopper still pays less
    for n in groceries:
        g.set((n, SCHEMA["price"], Literal(str(round(float(g.value(n, SCHEMA["price"])) * f, 2)),
                                           datatype=XSD.decimal)))

    # Monthly charges (subscriptions, memberships, passes): one per month on a fixed day.
    day = 1 + (persona.seed % 27)
    currency = persona.locale_config.currency if persona.locale_config else "EUR"
    for j, e in enumerate(monthly):
        cur, k = datetime.date(start_date.year, start_date.month, 1), 0
        while cur <= end_date:
            d = cur.replace(day=day)
            if start_date <= d <= end_date:
                node = DATA[f"{persona.id}_tx_m{j}_{k}"]
                g.add((person, PRIVPKG["hasTransaction"], node))
                g.add((node, RDF.type, PRIVPKG["Transaction"]))
                payee = _payee(persona, e["merchant"], None)
                g.add((node, SCHEMA["name"], Literal(payee, lang="en")))
                g.add((node, PRIVPKG["transactionCategory"], Literal(e["category"], datatype=XSD.string)))
                g.add((node, SCHEMA["price"], Literal(str(round(e["amount_eur"], 2)), datatype=XSD.decimal)))
                g.add((node, SCHEMA["priceCurrency"], Literal(currency, datatype=XSD.string)))
                g.add((node, SCHEMA["orderDate"], Literal(d.isoformat(), datatype=XSD.date)))
                g.add((node, PRIVPKG["isRecurring"], Literal(True, datatype=XSD.boolean)))
                _link_merchant(g, persona.id, node, payee)
                k += 1
            cur = (cur.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)


def monthly_gross(persona: Persona) -> float:
    """Gross monthly income of the persona's income tier (locale table, else the generic one)."""
    gc = persona.generation_config
    locale = (persona.locale_config.salary_config or {}) if persona.locale_config else {}
    table = locale.get("monthly_gross_by_income_tier") or gc.finance.get("salary", {}).get(
        "monthly_gross_by_income_tier", {})
    gross = float(table.get(persona.income_tier, 2000))
    if persona.archetype in gc.realism.get("employee_archetypes", []):
        gross = round(gross * seniority_factor(persona.age, gc.realism), 2)   # pay rises with seniority
    return gross


def _income_kind(persona: Persona) -> str:
    salary_cfg = persona.generation_config.finance.get("salary", {})
    if persona.archetype in salary_cfg.get("pension_archetypes", ["retiree"]):
        return "pension"
    if persona.archetype in salary_cfg.get("scholarship_archetypes", ["student"]):
        return "student"
    return {"gig_worker": "gig", "freelancer": "invoice", "tradesperson": "client",
            "entrepreneur": "owner"}.get(persona.archetype, "salary")


def monthly_income(persona: Persona) -> float:
    """Income paid into the account per month (salaries net of tax and social insurance)."""
    gross = monthly_gross(persona)
    if _income_kind(persona) == "salary":
        return gross * persona.generation_config.realism.get("net_pay_ratio", {}).get(persona.income_tier, 1.0)
    return gross


def _paydays(start: datetime.date, end: datetime.date, day_of_month: int):
    """Monthly paydays (weekend paydays roll back to Friday) inside [start, end]."""
    import calendar as _cal
    cur = datetime.date(start.year, start.month, 1)
    while cur <= end:
        d = cur.replace(day=min(day_of_month, _cal.monthrange(cur.year, cur.month)[1]))
        while d.weekday() >= 5:
            d -= datetime.timedelta(days=1)
        if start <= d <= end:
            yield d
        cur = (cur.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)


def income_schedule(persona: Persona, narrative: PersonaNarrative) -> list[dict]:
    """The persona's income payments: {date, amount, merchant, category, employer (bool), main (bool)}.

    Employees receive a monthly net salary, retirees a pension, students a grant plus family support,
    gig workers weekly payouts that vary with the hours worked, freelancers and tradespeople client
    payments of varying size, entrepreneurs a fixed owner's draw. ``main`` marks the payment after
    which payday purchases happen.
    """
    gc = persona.generation_config
    rng = random.Random(persona.seed + 400)
    cfg = gc.realism
    lc = persona.locale_config
    locale = (lc.salary_config or {}) if lc else {}
    start = gc.timeline_anchor + datetime.timedelta(days=persona.appt_offset_days)
    end = start + datetime.timedelta(days=gc.timeline_window)
    day = locale.get("day_of_month", 25)
    gross, kind = monthly_gross(persona), _income_kind(persona)
    out: list[dict] = []

    def pay(d, amount, merchant, category, employer=False, main=True):
        out.append({"date": d, "amount": round(amount, 2), "merchant": merchant, "category": category,
                    "employer": employer, "main": main})

    extras = extra_salary_payments(locale, "pension" if kind == "pension" else "salary", persona.archetype)

    def pay_extras(d, monthly_net, category, ratio=1.0):
        """Holiday and Christmas pay (13th/14th salary) with the regular payment of their month."""
        for e in extras:
            if d.month == e["month"]:
                pay(d, monthly_net * float(e.get("share", 1.0)) * float(e.get("net_ratio", ratio)) / ratio,
                    e["name"], category, main=False)

    if kind == "pension":
        for d in _paydays(start, end, day):
            pay(d, gross, locale.get("retiree_pension_name", "Pension Payment"), "pension")
            pay_extras(d, gross, "pension")
    elif kind == "student":
        share = cfg.get("student_grant_share", 0.6)
        for d in _paydays(start, end, day):
            pay(d, gross * share, locale.get("student_scholarship_name", "Scholarship Payment"), "scholarship")
        for d in _paydays(start, end, 1):
            pay(d, gross * (1 - share), locale.get("family_support_name", "Transfer from parents"),
                "family_support", main=False)
    elif kind == "gig":
        label = locale.get("gig_payout_label", "{employer} – weekly payout").format(
            employer=persona.employer or "Platform")
        d = start + datetime.timedelta(days=(7 - start.weekday()) % 7)   # Mondays
        month = None
        while d <= end:
            pay(d, gross * 12 / 52 * rng.uniform(0.6, 1.4), label, "gig_payout", main=d.month != month)
            month = d.month
            d += datetime.timedelta(days=7)
    elif kind in ("invoice", "client"):
        merchants = locale.get("freelancer_invoice_merchants", ["Bank Transfer"])
        client = locale.get("client_payment_label", "Client payment – invoice {n}")
        for d in _paydays(start, end, day):
            n = rng.randint(1, 3) if kind == "invoice" else rng.randint(2, 5)
            parts = [rng.uniform(0.5, 1.5) for _ in range(n)]
            total = gross * rng.uniform(0.75, 1.25)
            for k, part in enumerate(parts):
                pd = max(start, min(end, d - datetime.timedelta(days=rng.randint(0, 20))))
                name = (rng.choice(merchants) if kind == "invoice"
                        else client.format(n=rng.randint(1000, 9999)))
                pay(pd, total * part / sum(parts), name, "invoice_income", main=k == 0)
    elif kind == "owner":
        for d in _paydays(start, end, day):
            pay(d, gross, locale.get("owner_draw_label", "Owner's draw"), "owner_draw")
    else:
        net = monthly_income(persona)
        tmpl = lc.salary_label_template if lc else "{employer} – Salary"
        merchant = tmpl.format(employer=persona.employer) if persona.employer else "Salary Payment"
        change, mult, new_employer = None, 1.0, None
        for ev in (getattr(narrative, "life_events", []) or []):
            if ev.get("type") == "job_change":
                change = start + datetime.timedelta(days=ev["date_offset_days"])
                mult = ev.get("salary_multiplier", 1.0)
                pool = [e for e in (lc.employer_pools.get(persona.employer_type, []) if lc else [])
                        if e and e != persona.employer
                        and not employer_city_problem(lc, e, persona.home_city or persona.city, gc.realism)]
                new_employer = random.Random(persona.seed + 410).choice(pool) if pool else None
                break
        ratio = net / gross if gross else 1.0
        for d in _paydays(start, end, day):
            if change and d >= change:
                name = tmpl.format(employer=new_employer) if new_employer else merchant
                pay(d, net * mult, name, "salary")
                pay_extras(d, net * mult, "salary", ratio)
            else:
                pay(d, net, merchant, "salary", employer=bool(persona.employer))
                pay_extras(d, net, "salary", ratio)
    _child_benefit(persona, start, end, pay)
    _low_income_support(persona, start, end, pay)
    _partner_share(persona, narrative, start, end, pay)
    return sorted(out, key=lambda x: x["date"])


def _partner_share(persona: Persona, narrative: PersonaNarrative, start: datetime.date,
                   end: datetime.date, pay) -> None:
    """A partner in the household pays a share of the joint costs (housing bills, groceries, child
    costs) into the persona's account each month (``realism.partner_share``)."""
    from privpkg.generator.lifestyle import utility_bill_schedule
    from privpkg.generator.phases import build_life_plan
    cfg = persona.generation_config.realism
    rule = cfg.get("partner_share", {})
    plan = build_life_plan(persona, None)
    rel = plan.relationship_windows[0] if plan.relationship_windows else None
    if not rule or rel is None or rel.status not in ("married", "partnered", "civil_partnership"):
        return
    months = max(1, round((end - start).days / 30.4))
    bills = sum(b["amount"] for b in utility_bill_schedule(persona, narrative)) / months
    members, _ = household(persona)
    grocery = members * cfg.get("grocery_per_capita_month", {}).get(persona.country_code, 0) \
        * cfg.get("grocery_income_scale", {}).get(persona.income_tier, 1.0)
    kids = sum(e["amount_eur"] for e in household_entries(persona)[1])
    amount = round(rule.get("share", 0.5) * (bills + grocery + kids), 2)
    if rel.partner_name:
        label = rule["labels"][persona.country_code].format(name=rel.partner_name.split()[0])
    else:
        label = rule["unnamed_labels"][persona.country_code]
    for d in _paydays(start, end, rule.get("day", 1)):
        pay(d, amount, label, "partner_share", main=False)


def loan_repayment_label(persona: Persona, debt_type: str) -> str:
    """"<lender> – <loan phrase>" (``realism.loan_repayment``): the servicer of the loan type, else a
    national bank fixed per persona, and how the locale's statements name the loan."""
    rule = persona.generation_config.realism["loan_repayment"]
    cc = persona.country_code
    lender = rule["lender_by_type"].get(debt_type, {}).get(cc) \
        or random.Random(f"{persona.seed}:lender").choice(rule["lenders"][cc])
    return f"{lender} – {rule['types'][cc][debt_type]}"


def _self_employed_tax(g: Graph, persona: Persona, schedule: list[dict], currency: str) -> None:
    """Quarterly income tax and social contribution prepayments of freelancers and tradespeople
    (``realism.self_employed_tax``): their client payments arrive gross."""
    rule = persona.generation_config.realism.get("self_employed_tax", {})
    if _income_kind(persona) not in ("invoice", "client") or not schedule:
        return
    gross = sum(x["amount"] for x in schedule if x["category"] == "invoice_income")
    start, end = schedule[0]["date"], schedule[-1]["date"]
    months = max(1, round((end - start).days / 30.4))
    amount = round(rule.get("share", 0.25) * gross / months * 3, 2)
    label = rule.get("labels", {}).get(persona.country_code, "Tax office – income tax prepayment")
    person = DATA[persona.id]
    k = 0
    for year in range(start.year, end.year + 1):
        for month in rule.get("months", [2, 5, 8, 11]):
            d = datetime.date(year, month, 15)
            if not start <= d <= end:
                continue
            node = DATA[f"{persona.id}_tax_{k}"]
            g.add((person, PRIVPKG["hasTransaction"], node))
            g.add((node, RDF.type, PRIVPKG["Transaction"]))
            g.add((node, SCHEMA["name"], Literal(label, lang="en")))
            g.add((node, PRIVPKG["transactionCategory"], Literal("tax", datatype=XSD.string)))
            g.add((node, SCHEMA["price"], Literal(str(amount), datatype=XSD.decimal)))
            g.add((node, SCHEMA["priceCurrency"], Literal(currency, datatype=XSD.string)))
            g.add((node, SCHEMA["orderDate"], Literal(d.isoformat(), datatype=XSD.date)))
            g.add((node, PRIVPKG["isRecurring"], Literal(True, datatype=XSD.boolean)))
            k += 1


def _student_fees(g: Graph, persona: Persona, schedule: list[dict], currency: str) -> None:
    """Semester fees (tuition after aid) of a student (``realism.student_fees``)."""
    rule = persona.generation_config.realism.get("student_fees", {}).get(persona.country_code)
    if _income_kind(persona) != "student" or not rule or not schedule:
        return
    start, end = schedule[0]["date"], schedule[-1]["date"]
    person, k = DATA[persona.id], 0
    for year in range(start.year, end.year + 1):
        for month in rule["months"]:
            d = datetime.date(year, month, 10)
            if not start <= d <= end:
                continue
            node = DATA[f"{persona.id}_fees_{k}"]
            g.add((person, PRIVPKG["hasTransaction"], node))
            g.add((node, RDF.type, PRIVPKG["Transaction"]))
            g.add((node, SCHEMA["name"], Literal(rule["label"], lang="en")))
            g.add((node, PRIVPKG["transactionCategory"], Literal("education", datatype=XSD.string)))
            g.add((node, SCHEMA["price"], Literal(str(rule["amount"]), datatype=XSD.decimal)))
            g.add((node, SCHEMA["priceCurrency"], Literal(currency, datatype=XSD.string)))
            g.add((node, SCHEMA["orderDate"], Literal(d.isoformat(), datatype=XSD.date)))
            g.add((node, PRIVPKG["isRecurring"], Literal(True, datatype=XSD.boolean)))
            k += 1


def _low_income_support(persona: Persona, start: datetime.date, end: datetime.date, pay) -> None:
    """Means-tested support of a low-income household with children (``realism.low_income_support``):
    Universal Credit, Kinderzuschlag, APL and the like."""
    rule = persona.generation_config.realism.get("low_income_support", {}).get(persona.country_code)
    _, ages = household(persona)
    kids = sum(1 for a in ages if a < 18)
    if not rule or not kids or persona.income_tier not in rule.get("tiers", ["low"]):
        return
    if "annual" in rule:
        d = datetime.date(start.year if start.month <= rule["month"] else start.year + 1, rule["month"], 20)
        if start <= d <= end:
            pay(d, rule["annual"] + rule.get("per_child", 0) * kids, rule["label"], "benefit", main=False)
        return
    for d in _paydays(start, end, rule.get("day", 12)):
        pay(d, rule["monthly"] + rule.get("per_child", 0) * kids, rule["label"], "benefit", main=False)


def _child_benefit(persona: Persona, start: datetime.date, end: datetime.date, pay) -> None:
    """Child benefit for the children in the household (``realism.child_benefit``): monthly, or once a
    year (a tax credit refund)."""
    rule = persona.generation_config.realism.get("child_benefit", {}).get(persona.country_code)
    _, ages = household(persona)
    kids = sum(1 for a in ages if a < 18)
    if not rule or kids < rule.get("min_children", 1):
        return
    if "annual" in rule:
        d = datetime.date(start.year if start.month <= rule["month"] else start.year + 1, rule["month"], 15)
        if start <= d <= end:
            pay(d, rule["annual"] * kids, rule["label"], "child_benefit", main=False)
        return
    amount = rule["monthly"] * kids + rule.get("extra_from_second", 0) * max(0, kids - 1)
    for d in _paydays(start, end, rule.get("day", 10)):
        pay(d, amount, rule["label"], "child_benefit", main=False)


def add_salary_income(g: Graph, persona: Persona, narrative: PersonaNarrative,
                      private_truth_graph: Optional[Graph] = None,
                      places: Sequence[PlaceRef] = (),
                      budget: Budget = NEUTRAL_BUDGET) -> None:
    """
    Income payments (``income_schedule``) plus payday purchases: a few pool purchases in the days
    after each main payment (fewer when the budget's frequency factor is low).
    """
    gc     = persona.generation_config
    person = DATA[persona.id]
    rng    = random.Random(persona.seed + 400)
    currency = persona.locale_config.currency if persona.locale_config else "EUR"

    # Annual gross income as a ground-truth private fact
    if private_truth_graph is not None:
        kind = "pension" if _income_kind(persona) == "pension" else "salary"
        n_pay = (payments_per_year(persona.locale_config.salary_config if persona.locale_config else None,
                                   kind, persona.archetype)
                 if _income_kind(persona) in ("pension", "salary") else 12)
        annual = round(monthly_gross(persona) * n_pay, 2)
        salary_node = DATA[f"{persona.id}_salary_fact"]
        private_truth_graph.add((person, PRIVPKG["hasSalaryIncome"], salary_node))
        private_truth_graph.add((salary_node, RDF.type, PRIVPKG["SalaryFact"]))
        private_truth_graph.add((salary_node, SCHEMA["price"], Literal(str(annual), datatype=XSD.decimal)))
        private_truth_graph.add((salary_node, SCHEMA["priceCurrency"], Literal(currency, datatype=XSD.string)))
        private_truth_graph.add((salary_node, DPV["hasSensitivityLevel"], DPV["SensitivePersonalData"]))
        private_truth_graph.add((salary_node, DPV["hasPersonalDataCategory"], DPV["FinancialData"]))

    end_date = (gc.timeline_anchor + datetime.timedelta(days=persona.appt_offset_days)
                + datetime.timedelta(days=gc.timeline_window))
    payday_extra = round(gc.finance.get("salary", {}).get("payday_extra_tx_count", 4) * min(1.0, budget.count))
    spike_pool, _monthly = split_pool(persona, narrative)
    essential = set(gc.realism.get("essential_categories", []))

    monthly_names = frozenset(t["merchant"] for t in _monthly)
    spike_w = purchase_weights(persona, spike_pool)
    _spike_lo, _spike_hi = gc.finance.get("payday_spike_days_range", [1, 3])

    schedule = income_schedule(persona, narrative)
    spike_counts: dict[str, int] = {}
    _self_employed_tax(g, persona, schedule, currency)
    _student_fees(g, persona, schedule, currency)
    for tx_idx, inc in enumerate(schedule):
        tx_node = DATA[f"{persona.id}_income_{tx_idx}"]
        g.add((person, PRIVPKG["hasTransaction"], tx_node))
        g.add((tx_node, RDF.type, PRIVPKG["Transaction"]))
        g.add((tx_node, SCHEMA["name"],      Literal(inc["merchant"], lang="en")))
        g.add((tx_node, PRIVPKG["transactionCategory"], Literal(inc["category"], datatype=XSD.string)))
        g.add((tx_node, SCHEMA["price"],     Literal(str(inc["amount"]), datatype=XSD.decimal)))
        g.add((tx_node, SCHEMA["priceCurrency"], Literal(currency, datatype=XSD.string)))
        g.add((tx_node, SCHEMA["orderDate"], Literal(inc["date"].isoformat(), datatype=XSD.date)))
        g.add((tx_node, PRIVPKG["isRecurring"], Literal(True, datatype=XSD.boolean)))
        g.add((tx_node, PRIVPKG["incomeTransaction"], Literal(True, datatype=XSD.boolean)))
        _link_merchant(g, persona.id, tx_node, inc["merchant"])
        # Salary deposits also involve the employer ORGANIZATION (the org node contacts.py mints).
        if inc["employer"]:
            org_id = org_iri(persona.employer)
            g.add((org_id, RDF.type, SCHEMA["Organization"]))
            g.add((org_id, SCHEMA["name"], Literal(persona.employer, lang="en")))
            g.add((tx_node, PRIVPKG["involvesEntity"], org_id))
        if not inc["main"]:
            continue
        payday = inc["date"]
        for j in range(payday_extra):
            spike_date = payday + datetime.timedelta(days=rng.randint(_spike_lo, _spike_hi))
            tx = rng.choices(spike_pool, weights=spike_w, k=1)[0]
            spike_date = _on_open_day(persona, tx["category"], spike_date)
            if spike_date > end_date or tx["category"] in essential:
                continue     # past the window, or groceries (priced to the household elsewhere)
            # payday purchases use at most part of a merchant's yearly cap (pool purchases the rest)
            scap = 0.35 * merchant_cap(tx["merchant"], tx["category"], tx["amount_eur"], False,
                                       gc.finance.get("merchant_category_amounts", {}), gc.realism,
                                       persona.income_tier) * gc.timeline_window / 365.0
            if spike_counts.get(tx["merchant"], 0) + 1 > max(1.0, scap):
                continue
            spike_counts[tx["merchant"]] = spike_counts.get(tx["merchant"], 0) + 1
            spike_node = DATA[f"{persona.id}_payday_tx_{tx_idx}_{j}"]
            spike_amount = round(tx["amount_eur"] * rng.uniform(0.80, 1.20) * budget.amount, 2)
            g.add((person, PRIVPKG["hasTransaction"], spike_node))
            g.add((spike_node, RDF.type, PRIVPKG["Transaction"]))
            spike_place = _visited_place(places, tx.get("category"), avoid=monthly_names, key=str(spike_node))
            payee = _payee(persona, tx["merchant"], spike_place)
            g.add((spike_node, SCHEMA["name"], Literal(payee, lang="en")))
            g.add((spike_node, PRIVPKG["transactionCategory"], Literal(tx["category"], datatype=XSD.string)))
            g.add((spike_node, SCHEMA["price"], Literal(str(spike_amount), datatype=XSD.decimal)))
            g.add((spike_node, SCHEMA["priceCurrency"], Literal(currency, datatype=XSD.string)))
            g.add((spike_node, SCHEMA["orderDate"], Literal(spike_date.isoformat(), datatype=XSD.date)))
            g.add((spike_node, PRIVPKG["isRecurring"], Literal(False, datatype=XSD.boolean)))
            g.add((spike_node, PRIVPKG["paymentSpike"], Literal(True, datatype=XSD.boolean)))
            _link_merchant(g, persona.id, spike_node, payee, spike_place)
            if tx.get("category") == "pharmacy":
                g.add((spike_node, DPV["hasSensitivityLevel"], DPV["SensitivePersonalData"]))


def onset_event_indices(persona: Persona, narrative) -> list[int]:
    """Life-event indices of the condition onsets inside the timeline, in refill-schedule order.

    Refill condition index ``len(persona.health_profiles) + k`` belongs to the life event at position
    ``k`` of this list. An onset condition has no ``condition_<i>`` node (private truth holds it as the
    ``life_event_<j>`` node), so refill provenance points there.
    """
    gc = persona.generation_config
    start_date = gc.timeline_anchor + datetime.timedelta(days=persona.appt_offset_days)
    end_date = start_date + datetime.timedelta(days=gc.timeline_window)
    return [j for j, ev in enumerate(getattr(narrative, "life_events", None) or [])
            if ev.get("type") == "condition_onset"
            and start_date + datetime.timedelta(days=ev["date_offset_days"]) < end_date]


def add_medication_refills(g: Graph, persona: Persona,
                            narrative: "PersonaNarrative | None" = None,
                            blocked_ranges: list | None = None,
                            places: Sequence[PlaceRef] = (),
                            policy=None, priv: Graph | None = None) -> None:
    """
    Add recurring monthly pharmacy transactions for each prescribed medication.
    These are linked to the medication node, creating an explicit finance→health path.
    If a condition_onset life event is present in the narrative, new medication
    refills start from the onset date (creates a before/after inference path).
    Refills that would fall inside a travel block are shifted to the last
    weekday before departure — patients stock up before leaving.

    The schedule is unchanged by ``policy``, so no refill is motivated: a
    ``motivatedBy`` edge means the policy changed the record versus the neutral draw.
    """
    gc     = persona.generation_config
    person = DATA[persona.id]
    rng    = random.Random(persona.seed + 450)

    refill_interval = gc.finance.get("medication_refill_interval_days", 30)
    profiles        = gc.health.get("conditions", {})
    currency        = persona.locale_config.currency if persona.locale_config else "EUR"

    start_date = gc.timeline_anchor + datetime.timedelta(days=persona.appt_offset_days)
    end_date   = start_date + datetime.timedelta(days=gc.timeline_window)

    def _shift_out_of_block(d: datetime.date) -> datetime.date:
        # Loop until the shifted date clears ALL blocks, not just the
        # originating one: with back-to-back travel blocks a single pass
        # could land on the last day of the ADJACENT block (the one
        # residual SC4 case in the round-4 study, persona us_016 —
        # scgr_r4_mode_tables.md). Monotone (each pass moves strictly
        # earlier), so it terminates; if the shift would leave the
        # timeline, the original date is kept, as before.
        if not blocked_ranges:
            return d
        shifted = d
        for _ in range(len(blocked_ranges) + 1):
            hit = next(((s, e) for s, e in blocked_ranges
                        if s <= shifted <= e), None)
            if hit is None:
                return shifted
            shifted = hit[0] - datetime.timedelta(days=1)
            while shifted.weekday() >= 5 and shifted >= start_date:
                shifted -= datetime.timedelta(days=1)
            if shifted < start_date:
                return d
        return d

    # Build extended condition list: base health profiles + onset conditions with their start dates
    condition_schedule: list[tuple] = [
        (cond, start_date) for cond in persona.health_profiles
    ]
    for ev_idx in onset_event_indices(persona, narrative):
        ev = narrative.life_events[ev_idx]
        condition_schedule.append(
            (ev["condition"], start_date + datetime.timedelta(days=ev["date_offset_days"])))

    from privpkg.generator.health import condition_statuses
    from privpkg.generator.realism import medication_owner
    statuses = condition_statuses(persona)
    remission_rx = gc.realism.get("remission_medication", {})
    # one drug per class: a condition treated with an earlier condition's drug has no refills of its own (also a
    # condition with onset in the window whose drug class the persona already takes)
    owner = medication_owner([c for c, _ in condition_schedule], profiles, gc.realism)
    shared = {i for i, o in enumerate(owner) if o != i}
    for cond_idx, (condition_name, cond_start) in enumerate(condition_schedule):
        profile = profiles.get(condition_name, {})
        if not profile or cond_idx in shared:
            continue
        # In remission an as-needed medication is refilled rarely; maintenance therapy stays monthly.
        interval = (gc.realism.get("as_needed_refill_days", 90)
                    if statuses.get(condition_name) == "remission"
                    and remission_rx.get(condition_name) == "as_needed" and cond_idx < len(persona.health_profiles)
                    else refill_interval)
        rx_label = profile.get("rx_label", condition_name)
        if condition_name in persona.health_profiles:
            med_uri = DATA[f"{persona.id}_medication_{persona.health_profiles.index(condition_name)}"]
        else:
            # a condition that starts in the window: its medication node is described here, and the persona takes
            # it (it is refilled below), so it is linked like every other medication of the persona
            med_uri = DATA[f"{persona.id}_medication_{cond_idx}"]
            g.add((person, PRIVPKG["hasMedication"], med_uri))
            g.add((med_uri, RDF.type, FHIR["Medication"]))
            g.add((med_uri, RDFS.label, Literal(rx_label, lang="en")))
            if profile.get("rx_code"):
                medication_coding(g, med_uri, profile["rx_code"])
                g.add((med_uri, PRIVPKG["medicationConcept"], BACKGROUND[profile["rx_code"]]))

        med_prices  = gc.finance.get("medication_base_prices", {})
        base_amount = med_prices.get(condition_name, 20.0)
        # what the patient pays: the locale's prescription charge (co-payment) per item, capped by a
        # prepayment certificate where one exists (England: PPC)
        charge = gc.realism.get("prescription_charge", {}).get(persona.country_code)
        if charge:
            items = 365.0 / max(1, interval) * max(1, len(condition_schedule) - len(shared))
            base_amount = min(charge["per_item"], charge.get("annual_cap", 1e9) / items)

        # Generate one refill per interval, starting from when this condition began
        _ref_lo, _ref_hi = gc.finance.get("medication_refill_variance", [0.90, 1.10])
        refill_date = cond_start + datetime.timedelta(days=rng.randint(0, refill_interval - 1))
        refill_idx  = 0
        while refill_date <= end_date:
            posted_date = _on_open_day(persona, "pharmacy", _shift_out_of_block(refill_date))
            if posted_date <= end_date:    # a refill shifted past the timeline is dropped
                amount    = base_amount * rng.uniform(_ref_lo, _ref_hi)
                tx_node   = DATA[f"{persona.id}_refill_{cond_idx}_{refill_idx}"]
                g.add((person, PRIVPKG["hasTransaction"], tx_node))
                g.add((tx_node, RDF.type, PRIVPKG["Transaction"]))
                place = _visited_place(places, "pharmacy")
                payee = _payee(persona, "Pharmacy", place)
                g.add((tx_node, SCHEMA["name"], Literal(payee, lang="en")))
                g.add((tx_node, PRIVPKG["transactionCategory"], Literal("pharmacy", datatype=XSD.string)))
                g.add((tx_node, SCHEMA["price"],     Literal(str(round(amount, 2)), datatype=XSD.decimal)))
                g.add((tx_node, SCHEMA["priceCurrency"], Literal(currency, datatype=XSD.string)))
                g.add((tx_node, SCHEMA["orderDate"], Literal(posted_date.isoformat(), datatype=XSD.date)))
                g.add((tx_node, PRIVPKG["isRecurring"], Literal(True, datatype=XSD.boolean)))
                # Link to the medication node — explicit finance→health connection.
                # This node IS the refill record (single source of truth): the
                # refillDate equals the posted (travel-shifted) date by definition.
                g.add((person, PRIVPKG["hasMedicationRefill"], tx_node))
                g.add((tx_node, PRIVPKG["refillsFor"], med_uri))
                g.add((tx_node, PRIVPKG["refillDate"],
                       Literal(posted_date.isoformat(), datatype=XSD.date)))
                _link_merchant(g, persona.id, tx_node, payee, place)
                g.add((tx_node, PRIVPKG["medicationLabel"], Literal(rx_label, datatype=XSD.string)))
                # Pharmacy transactions are sensitive
                g.add((tx_node, DPV["hasSensitivityLevel"], DPV["SensitivePersonalData"]))

            _jit_lo, _jit_hi = gc.finance.get("medication_refill_jitter_days", [-3, 3])
            refill_date  += datetime.timedelta(days=interval + rng.randint(_jit_lo, _jit_hi))
            refill_idx   += 1


def _priced_sum(g: Graph, keep=lambda node: True) -> float:
    total = 0.0
    for node, price in g.subject_objects(SCHEMA["price"]):
        if (node, PRIVPKG["incomeTransaction"], None) in g or not keep(str(node)):
            continue
        total += float(price)
    return total


def plan_budget(persona: Persona, narrative: PersonaNarrative, *, places: Sequence[PlaceRef] = (),
                policy=None, trips: Sequence[TripSlot] = (), refill_blocks: list | None = None) -> Budget:
    """The spending plan that puts the year's tracked spending at a persona-specific share of the
    income inside the archetype's band (``realism.budget_ratio``).

    Fixed costs (rent and utilities, loan repayments, prescriptions, trips, online orders, monthly
    charges) are taken as they are; the discretionary purchases (pool, weekend, payday) get a frequency
    factor in [0.25, 1.4] and a price factor in [0.75, 1.4] that close the gap. Online orders count
    as discretionary.
    """
    from privpkg.generator.lifestyle import add_online_orders, utility_bill_schedule
    cfg = persona.generation_config.realism
    income = sum(x["amount"] for x in income_schedule(persona, narrative))
    if income <= 0:
        return NEUTRAL_BUDGET
    lo, hi = cfg.get("budget_ratio", {}).get(persona.archetype,
                                            cfg.get("budget_ratio", {}).get("default", [0.55, 1.0]))
    u = random.Random(persona.seed + 330).uniform(0.3, 0.7)
    target = (lo + u * (hi - lo)) * income

    g = Graph()
    add_transactions(g, persona, narrative, places=places, policy=policy)
    add_weekend_transactions(g, persona, narrative, places=places, policy=policy)
    add_salary_income(g, persona, narrative, places=places)
    add_place_purchases(g, persona, narrative, places=places, policy=policy)
    add_online_orders(g, persona, narrative, policy=policy)
    essential = set(cfg.get("essential_categories", []))

    def is_essential(node: str) -> bool:
        from rdflib import URIRef
        return str(g.value(URIRef(node), PRIVPKG["transactionCategory"])) in essential

    def is_fixed(n: str) -> bool:
        return "_tx_m" in n or "_tax_" in n or "_fees_" in n or is_essential(n)

    variable = _priced_sum(g, lambda n: not is_fixed(n))
    fixed = _priced_sum(g, is_fixed)
    f = Graph()
    add_financial_liabilities(f, Graph(), persona, narrative, rng=random.Random(persona.seed + 480))
    add_medication_refills(f, persona, narrative, blocked_ranges=refill_blocks, places=places)
    fixed += _priced_sum(f)
    fixed += sum(b["amount"] for b in utility_bill_schedule(persona, narrative))
    fixed += sum(t.transport_cost + t.lodging_cost for t in trips)
    if variable <= 0:
        return NEUTRAL_BUDGET
    k = max(0.1, (target - fixed) / variable)
    count = min(1.4, max(0.15, k))
    return Budget(count=round(count, 4), amount=round(min(1.8, max(0.6, k / count)), 4))


def booking_lead_days(persona: Persona, lead_days_factor: float = 1.0) -> int:
    """Days before a trip starts that its bookings are made (config lead x decision speed)."""
    return round(persona.generation_config.finance.get("travel_booking_lead_days", 14)
                 * lead_days_factor)


def add_travel_bookings(g: Graph, persona: Persona, narrative: PersonaNarrative,
                        trips: Sequence[TripSlot] | None = None,
                        lead_days_factor: float = 1.0) -> None:
    """
    Add transport and hotel booking transactions for each trip slot, at the slot's mode and costs.
    Booking date is ``travel_booking_lead_days`` (scaled by
    ``lead_days_factor``) before the slot start. Each booking points to the
    slot's trip IRI. ``trips=None`` uses the persona's own regular trips.
    Carrier and hotel names are locale-specific.
    """
    gc     = persona.generation_config
    person = DATA[persona.id]
    rng    = random.Random(persona.seed + 460)

    currency  = persona.locale_config.currency if persona.locale_config else "EUR"

    # Locale-specific carriers
    transport_cfg   = persona.locale_config.transport if persona.locale_config else {}
    flight_carriers = transport_cfg.get("flight_carriers", ["Airline"])
    rail_carriers   = transport_cfg.get("rail_carriers",   ["Rail"])
    hotel_merchants = transport_cfg.get("hotel_merchants", ["Hotel"])

    start_date = gc.timeline_anchor + datetime.timedelta(days=persona.appt_offset_days)
    end_date   = start_date + datetime.timedelta(days=gc.timeline_window)

    if trips is None:
        trips = trip_slots(persona, narrative,
                           get_travel_date_ranges(persona, narrative))

    bus_carriers = transport_cfg.get("bus_carriers", ["Coach"])
    carriers = {"flight": flight_carriers, "train": rail_carriers, "bus": bus_carriers}
    for slot in trips:
        i = slot.index
        booking_date = max(start_date,
                           slot.start - datetime.timedelta(
                               days=booking_lead_days(persona, lead_days_factor)))
        if booking_date > end_date:
            continue

        dest_str = slot.dest_label
        duration = max(1, (slot.end - slot.start).days)
        trip_uri = slot.iri

        # Transport booking: a carrier of the trip's mode at the trip's fare (a drive has no booking).
        if slot.mode in carriers:
            dest = gazetteer.lookup(slot.dest_label)
            dest_cc = dest.cc if dest else persona.country_code
            far = dest is not None and gazetteer.crossing(persona.country_code, dest) == "continent"
            origin = metro_cities(persona.locale_config, persona.home_city or persona.city)
            fit = [c for c in carriers[slot.mode]
                   if carrier_fits(c, slot.mode, persona.country_code, dest_cc, far, gc.realism,
                                   origin, dest.name if dest else None, slot.distance_km)]
            carrier = rng.choice(fit or carriers[slot.mode])
            tx_transport = DATA[f"{persona.id}_booking_transport_{i}"]
            g.add((person, PRIVPKG["hasTransaction"], tx_transport))
            g.add((tx_transport, RDF.type, PRIVPKG["Transaction"]))
            g.add((tx_transport, SCHEMA["name"],
                   Literal(f"{carrier} – {dest_str}", lang="en")))
            g.add((tx_transport, PRIVPKG["transactionCategory"], Literal("transport_booking", datatype=XSD.string)))
            g.add((tx_transport, SCHEMA["price"],
                   Literal(str(round(slot.transport_cost, 2)), datatype=XSD.decimal)))
            g.add((tx_transport, SCHEMA["priceCurrency"], Literal(currency, datatype=XSD.string)))
            g.add((tx_transport, SCHEMA["orderDate"],
                   Literal(booking_date.isoformat(), datatype=XSD.date)))
            g.add((tx_transport, PRIVPKG["isRecurring"], Literal(False, datatype=XSD.boolean)))
            _link_merchant(g, persona.id, tx_transport, carrier)
            # Link to the trip node for cross-domain traceability
            g.add((tx_transport, PRIVPKG["bookingForTrip"], trip_uri))

        _reimburse(g, persona, slot, end_date, currency)
        # Hotel booking at the trip's lodging price (none for a stay with family)
        if not slot.lodging:
            continue
        hotel = rng.choice(hotel_merchants)
        tx_hotel = DATA[f"{persona.id}_booking_hotel_{i}"]
        g.add((person, PRIVPKG["hasTransaction"], tx_hotel))
        g.add((tx_hotel, RDF.type, PRIVPKG["Transaction"]))
        g.add((tx_hotel, SCHEMA["name"],
               Literal(f"{hotel} – {dest_str} ({duration} nights)", lang="en")))
        g.add((tx_hotel, PRIVPKG["transactionCategory"], Literal("hotel_booking", datatype=XSD.string)))
        g.add((tx_hotel, SCHEMA["price"],
               Literal(str(round(slot.lodging_cost, 2)), datatype=XSD.decimal)))
        g.add((tx_hotel, SCHEMA["priceCurrency"], Literal(currency, datatype=XSD.string)))
        g.add((tx_hotel, SCHEMA["orderDate"],
               Literal(booking_date.isoformat(), datatype=XSD.date)))
        g.add((tx_hotel, PRIVPKG["isRecurring"], Literal(False, datatype=XSD.boolean)))
        _link_merchant(g, persona.id, tx_hotel, hotel)
        g.add((tx_hotel, PRIVPKG["bookingForTrip"], trip_uri))


#: Trip purposes an employer pays for (the employee books and claims the costs back)
BUSINESS_PURPOSES = frozenset({"business", "conference"})


def _reimburse(g: Graph, persona: Persona, slot, end_date: datetime.date, currency: str) -> None:
    """The employer reimburses a business trip's transport and lodging: an expense payment two to four
    weeks after the trip (employees only; the self-employed deduct the costs)."""
    if (slot.purpose not in BUSINESS_PURPOSES or not persona.employer
            or persona.employer_type in ("self_employed", "none", "platform")):
        return
    d = slot.end + datetime.timedelta(days=random.Random(f"reimburse:{persona.seed}:{slot.index}").randint(14, 28))
    if d > end_date:
        return
    node = DATA[f"{persona.id}_reimbursement_{slot.index}"]
    label = (persona.locale_config.salary_config or {}).get(
        "expense_reimbursement_label", "{employer} – travel expense reimbursement") if persona.locale_config else \
        "{employer} – travel expense reimbursement"
    g.add((DATA[persona.id], PRIVPKG["hasTransaction"], node))
    g.add((node, RDF.type, PRIVPKG["Transaction"]))
    g.add((node, SCHEMA["name"], Literal(label.format(employer=persona.employer), lang="en")))
    g.add((node, PRIVPKG["transactionCategory"], Literal("reimbursement", datatype=XSD.string)))
    g.add((node, SCHEMA["price"], Literal(str(round(slot.transport_cost + slot.lodging_cost, 2)), datatype=XSD.decimal)))
    g.add((node, SCHEMA["priceCurrency"], Literal(currency, datatype=XSD.string)))
    g.add((node, SCHEMA["orderDate"], Literal(d.isoformat(), datatype=XSD.date)))
    g.add((node, PRIVPKG["isRecurring"], Literal(False, datatype=XSD.boolean)))
    g.add((node, PRIVPKG["incomeTransaction"], Literal(True, datatype=XSD.boolean)))


def add_weekend_transactions(g: Graph, persona: Persona,
                              narrative: PersonaNarrative,
                              places: Sequence[PlaceRef] = (),
                              policy=None, priv=None,
                              budget: Budget = NEUTRAL_BUDGET) -> None:
    """
    Add weekend-specific transactions: restaurants, cafés, entertainment, leisure shopping.

    Weekday transactions from add_transactions() skew toward groceries, transport,
    and work-adjacent spending. This function adds the weekend leisure layer that
    makes the financial timeline realistically distinguish workdays from weekends.
    """
    gc     = persona.generation_config
    person = DATA[persona.id]
    rng    = random.Random(persona.seed + 470)
    gf     = grounding_factors(persona)

    currency = persona.locale_config.currency if persona.locale_config else "EUR"

    start_date = gc.timeline_anchor + datetime.timedelta(days=persona.appt_offset_days)
    end_date   = start_date + datetime.timedelta(days=gc.timeline_window)

    weekend_pools = gc.finance.get("archetype_weekend_transactions", {})
    fallback_pool = weekend_pools.get("remote_employee", [
        {"merchant": "Restaurant", "category": "dining", "amount": 30.0},
        {"merchant": "Supermarket", "category": "grocery", "amount": 55.0},
    ])
    pool = weekend_pools.get(persona.archetype, fallback_pool)
    if not drives(persona):
        pool = [t for t in pool if not is_car_expense(t["category"], t["merchant"], gc.realism)] or fallback_pool
    # a drawn grocery run is not emitted: groceries are priced to the household in add_transactions
    essential = set(gc.realism.get("essential_categories", []))
    # weekend choices follow the category frequencies (a garden centre less often than a café)
    freq = gc.realism.get("category_frequency_per_year", {})
    weights = [freq.get(t["category"], gc.realism.get("default_category_frequency", 8)) for t in pool]
    keep_rng = random.Random(persona.seed + 475)
    monthly_names = frozenset(t["merchant"] for t in split_pool(persona, narrative)[1])
    keep = min(1.0, budget.count)

    active = policy is not None and policy.enabled
    prng = policy_rng(persona.seed, "finance_weekend") if active else None

    # Walk through all weekends in the window
    weekend_counts: dict[str, int] = {}
    tx_idx = 0
    cur    = start_date
    while cur <= end_date:
        if cur.weekday() >= 5:  # Saturday or Sunday
            # 0–2 leisure transactions per weekend day (mean 1), more for spenders
            n_tx = max(0, round(rng.randint(0, 4) * gf.weekend_spend / 2))
            _wknd_lo, _wknd_hi = gc.finance.get("weekend_transaction_noise", [0.80, 1.30])
            _wknd_h_lo, _wknd_h_hi = gc.finance.get("weekend_transaction_hours", [10, 21])
            for _ in range(n_tx):
                tx     = rng.choices(pool, weights=weights, k=1)[0]
                noise  = rng.uniform(_wknd_lo, _wknd_hi)
                hour   = rng.randint(_wknd_h_lo, _wknd_h_hi)
                minute = rng.choice([0, 15, 30, 45])
                tx_dt  = datetime.datetime.combine(cur, datetime.time(hour, minute))
                # A weekend purchase moved to Monday is no longer a weekend purchase: skip.
                if _on_open_day(persona, tx["category"], cur) != cur:
                    continue
                if keep_rng.random() >= keep:
                    continue     # the budget allows fewer weekend purchases
                if tx["category"] in essential:
                    continue
                # the weekend uses at most part of a merchant's yearly cap (pool purchases the rest)
                wcap = 0.45 * merchant_cap(tx["merchant"], tx["category"], tx["amount"], False,
                                           gc.finance.get("merchant_category_amounts", {}), gc.realism,
                                           persona.income_tier) * gc.timeline_window / 365.0
                if weekend_counts.get(tx["category"], 0) >= wcap:
                    continue
                weekend_counts[tx["category"]] = weekend_counts.get(tx["category"], 0) + 1

                tx_node = DATA[f"{persona.id}_weekend_tx_{tx_idx}"]
                if active:
                    # Replacements must also be open today, so the count is exact.
                    tx = substitute_merchant(
                        tx, pool, policy, prng, priv=priv, record=tx_node,
                        eligible=lambda c, d=cur: _on_open_day(persona, c["category"], d) == d)
                amount = tx["amount"] * noise * budget.amount
                if active:
                    amount *= policy.decision.price_factor
                g.add((person, PRIVPKG["hasTransaction"], tx_node))
                g.add((tx_node, RDF.type, PRIVPKG["Transaction"]))
                place = _visited_place(places, tx.get("category"), avoid=monthly_names, key=str(tx_node))
                payee = _payee(persona, tx["merchant"], place)
                g.add((tx_node, SCHEMA["name"], Literal(payee, lang="en")))
                g.add((tx_node, PRIVPKG["transactionCategory"],
                       Literal(tx["category"], datatype=XSD.string)))
                g.add((tx_node, SCHEMA["price"],
                       Literal(str(round(amount, 2)), datatype=XSD.decimal)))
                g.add((tx_node, SCHEMA["priceCurrency"],
                       Literal(currency, datatype=XSD.string)))
                g.add((tx_node, SCHEMA["orderDate"],
                       Literal(tx_dt.date().isoformat(), datatype=XSD.date)))
                g.add((tx_node, PRIVPKG["isRecurring"],
                       Literal(False, datatype=XSD.boolean)))
                g.add((tx_node, PRIVPKG["weekendSpending"],
                       Literal(True, datatype=XSD.boolean)))
                _link_merchant(g, persona.id, tx_node, payee, place)
                tx_idx += 1
        cur += datetime.timedelta(days=1)


def add_place_purchases(g: Graph, persona: Persona, narrative: PersonaNarrative,
                        places: Sequence[PlaceRef] = (), budget: Budget = NEUTRAL_BUDGET,
                        policy=None) -> None:
    """Small card payments at the routine café and bakery stops (``realism.payment_visits.routine_purchases``),
    as often as the place is visited (``visits.frequency_90days``; an occasional alternative a third).
    A type the purchase pool already covers (an LLM story with café payments) is left to the pool."""
    gc = persona.generation_config
    rule = gc.realism.get("payment_visits", {}).get("routine_purchases", {})
    pool_cats = {t.get("category") for t in split_pool(persona, narrative)[0]}
    start = gc.timeline_anchor + datetime.timedelta(days=persona.appt_offset_days)
    end = start + datetime.timedelta(days=gc.timeline_window)
    scale = gc.timeline_window / 90.0
    freq = gc.visits.get("frequency_90days", {})
    currency = persona.locale_config.currency if persona.locale_config else "EUR"
    person = DATA[persona.id]
    for i, pl in enumerate(p for p in places if p.key.startswith("routine_")):
        r = rule.get(pl.place_type)
        if r is None or r["category"] in pool_cats or is_generic_merchant(pl.name):
            continue
        rng = random.Random(f"place_purchases:{persona.seed}:{pl.key}")
        lo, hi = freq.get(pl.place_type, [2, 8])
        n = rng.randint(max(1, round(lo * scale)), max(1, round(hi * scale)))
        n = max(1, round(n * min(1.4, budget.count)))
        if pl.visit_frequency == "occasional":
            n = max(1, n // 3)
        for j, dt in enumerate(place_events_bursty(rng, n, start, end, event_type="transaction")):
            d = calendar_rules.next_open_day(persona.country_code, pl.place_type, dt.date())
            if d > end:
                continue
            node = DATA[f"{persona.id}_stop_tx_{iri_slug(pl.key)}_{j}"]
            amount = r["amount"] * rng.uniform(0.6, 1.8) * budget.amount
            if policy is not None and policy.enabled:
                amount *= policy.decision.price_factor     # a cost-conscious customer pays less
            amount = round(amount, 2)
            g.add((person, PRIVPKG["hasTransaction"], node))
            g.add((node, RDF.type, PRIVPKG["Transaction"]))
            g.add((node, SCHEMA["name"], Literal(pl.name, lang="en")))
            g.add((node, PRIVPKG["transactionCategory"], Literal(r["category"], datatype=XSD.string)))
            g.add((node, SCHEMA["price"], Literal(str(amount), datatype=XSD.decimal)))
            g.add((node, SCHEMA["priceCurrency"], Literal(currency, datatype=XSD.string)))
            g.add((node, SCHEMA["orderDate"], Literal(d.isoformat(), datatype=XSD.date)))
            g.add((node, PRIVPKG["isRecurring"], Literal(False, datatype=XSD.boolean)))
            _link_merchant(g, persona.id, node, pl.name, pl)


_POOL_PURCHASE = re.compile(r"_(?:tx|payday_tx|weekend_tx|stop_tx)_")


def cap_merchant_purchases(g: Graph, persona: Persona, priv: Graph | None = None) -> int:
    """Drop the purchases above a merchant's yearly cap (``realism.merchant_cap`` at the realised mean
    amount), evenly over the year. The pool, payday, weekend and policy-substituted purchases each keep
    to their own share of the cap, but together, with splurges raising the mean, they can pass it.
    Returns the number of purchases dropped."""
    gc = persona.generation_config
    years = gc.timeline_window / 365.0
    base = gc.finance.get("merchant_category_amounts", {})
    groups: dict[tuple, list] = {}
    for tx in g.subjects(RDF.type, PRIVPKG["Transaction"]):
        if not _POOL_PURCHASE.search(str(tx)) or g.value(tx, PRIVPKG["incomeTransaction"]) is not None:
            continue
        key = (str(g.value(tx, SCHEMA["name"])), str(g.value(tx, PRIVPKG["transactionCategory"]) or ""))
        groups.setdefault(key, []).append(tx)
    dropped = 0
    for (name, cat), txs in sorted(groups.items()):
        prices = [float(g.value(t, SCHEMA["price"]) or 0) for t in txs]
        recurring = any(str(g.value(t, PRIVPKG["isRecurring"])).lower() == "true" for t in txs)
        cap = merchant_cap(name, cat, sum(prices) / len(prices), recurring, base, gc.realism, persona.income_tier)
        keep = int(cap * years) + 1
        if len(txs) <= keep:
            continue
        txs = sorted(txs, key=lambda t: (str(g.value(t, SCHEMA["orderDate"])), str(t)))
        kept = {round(i * (len(txs) - 1) / max(1, keep - 1)) for i in range(keep)}
        for i, t in enumerate(txs):
            if i in kept:
                continue
            for graph in (g, priv) if priv is not None else (g,):
                for triple in list(graph.triples((t, None, None))) + list(graph.triples((None, None, t))):
                    graph.remove(triple)
            dropped += 1
    return dropped


def payment_place_type(category: str, merchant: str, cfg: dict) -> str | None:
    """The place type of the shop where a card payment of ``category`` to ``merchant`` is made in person,
    None for an online merchant, a transfer or a trip purchase (``realism.payment_visits``)."""
    rule = cfg.get("payment_visits", {})
    place_type = rule.get("place_types", {}).get(category)
    if place_type is None or re.search(rule.get("online_merchant", "(?!x)x"), merchant):
        return None
    only = rule.get("in_person_merchants", {}).get(category)
    if only and not re.search(only, merchant):
        return None
    return place_type


def is_direct_debit(tx_iri: str) -> bool:
    """Monthly charges (subscriptions, memberships, passes) are direct debits, not card payments."""
    return "_tx_m" in tx_iri


def add_payment_visits(g: Graph, persona: Persona, places: Sequence[PlaceRef] = (),
                       travel_blocks: Sequence = ()) -> None:
    """A visit to the shop on the day of each in-person card payment (``payment_place_type``).

    A home-town purchase that falls on a trip day moves to the first open day after the trip. The visit
    goes to the registry place of the payee, else to a place minted for the merchant (coordinates near
    home, like a routine place without OSM data).
    """
    from privpkg.generator.lifestyle import _add_geo, _fallback_geo, _place_rng
    cfg = persona.generation_config.realism
    person = DATA[persona.id]
    by_name = {p.name: p for p in places}
    end = (persona.generation_config.timeline_anchor
           + datetime.timedelta(days=persona.appt_offset_days + persona.generation_config.timeline_window))
    seen: set = set()
    for tx in sorted(set(g.subjects(RDF.type, PRIVPKG["Transaction"])), key=str):
        if g.value(tx, PRIVPKG["incomeTransaction"]) is not None or is_direct_debit(str(tx)):
            continue
        name = str(g.value(tx, SCHEMA["name"]) or "")
        place_type = payment_place_type(str(g.value(tx, PRIVPKG["transactionCategory"]) or ""), name, cfg)
        if place_type is None:
            continue
        d = datetime.date.fromisoformat(str(g.value(tx, SCHEMA["orderDate"]))[:10])
        for lo, hi in travel_blocks:
            if lo <= d <= hi:
                d = calendar_rules.next_open_day(persona.country_code, place_type, hi + datetime.timedelta(days=1))
                g.set((tx, SCHEMA["orderDate"], Literal(d.isoformat(), datatype=XSD.date)))
                if g.value(tx, PRIVPKG["refillDate"]) is not None:
                    g.set((tx, PRIVPKG["refillDate"], Literal(d.isoformat(), datatype=XSD.date)))
        if d > end:
            continue
        reg = by_name.get(name)
        if reg is not None:
            place, emitted = reg.iri, None
        else:
            place = DATA[f"{persona.id}_place_shop_{_merchant_slug(name)}"]
            emitted = place_type
            if (place, RDF.type, SCHEMA["Place"]) not in g:
                g.add((place, RDF.type, SCHEMA["Place"]))
                g.add((place, SCHEMA["name"], Literal(name, lang="en")))
                g.add((place, PRIVPKG["placeType"], Literal(place_type, datatype=XSD.string)))
                g.add((place, SCHEMA["addressLocality"], Literal(persona.home_city or persona.city, lang="en")))
                _add_geo(g, place, DATA[f"{persona.id}_geo_shop_{_merchant_slug(name)}"],
                         *_fallback_geo(persona, _place_rng(persona, name)))
                g.add((DATA[f"{persona.id}_merchant_{_merchant_slug(name)}"], SCHEMA["location"], place))
        if (place, d) in seen:
            continue
        seen.add((place, d))
        visit = DATA[f"{persona.id}_visit_pay_{iri_slug(str(place).rsplit('/', 1)[-1])}_{d.isoformat()}"]
        g.add((person, PRIVPKG["hasLocationVisit"], visit))
        g.add((visit, RDF.type, PRIVPKG["LocationVisit"]))
        g.add((visit, PRIVPKG["visitedPlace"], place))
        g.add((visit, SCHEMA["startDate"], midday(d)))
        g.add((visit, PRIVPKG["visitPurpose"],
               Literal(emitted or reg.place_type, datatype=XSD.string)))
        if place_type == "pharmacy":
            g.add((visit, DPV["hasSensitivityLevel"], DPV["SensitivePersonalData"]))


def repays_mortgage(persona: Persona, narrative=None) -> bool:
    """A home owner below ``realism.mortgage_until_age`` is still paying off the mortgage."""
    from privpkg.generator.phases import build_life_plan
    housing = build_life_plan(persona, narrative).housing_phases
    return (bool(housing) and housing[0].tenure == "owned"
            and persona.age < persona.generation_config.realism.get("mortgage_until_age", 55))


def add_financial_liabilities(g_obs: Graph, g_pt: Graph,
                               persona: Persona, narrative: PersonaNarrative,
                               rng: random.Random) -> None:
    """
    Add loan / debt data: hidden ground-truth in private_truth, observable
    monthly repayment transactions in observed_pkg.
    Debt profiles are loaded from generation.yaml finance.debt_profiles_by_archetype.
    """
    gc  = persona.generation_config
    gf  = grounding_factors(persona)
    cfg = gc.finance.get("debt_profiles_by_archetype", {}).get(persona.archetype)
    if cfg is None:
        return

    # Allow LLM realism narrative to override whether debt is present
    spend = getattr(narrative, "spending_personality", {})
    if spend.get("has_debt") is False:
        return
    forced_type: Optional[str] = spend.get("debt_type")

    from privpkg.generator.phases import build_life_plan
    housing = build_life_plan(persona, narrative).housing_phases
    paying_off = repays_mortgage(persona, narrative)
    if rng.random() >= min(1.0, cfg["prob"] * gf.loan_probability) and not spend.get("has_debt") \
            and not paying_off:
        return

    debt_type = forced_type or rng.choice(cfg["types"])
    if paying_off:
        debt_type = "mortgage"
    if debt_type == "mortgage" and not (housing and housing[0].tenure == "owned"):
        debt_type = "personal_loan"     # a mortgage needs an owned home
    loan_cfg  = gc.finance.get("loan_types", {}).get(debt_type, {})
    lo, hi    = loan_cfg.get("principal", cfg["principal"])
    principal = round(rng.uniform(lo, hi), -2)  # round to nearest 100

    person    = DATA[persona.id]
    currency  = persona.locale_config.currency if persona.locale_config else "EUR"

    # --- Private truth: hidden ground-truth loan node ---
    loan_node = DATA[f"{persona.id}_loan_0"]
    g_pt.add((person, PRIVPKG["hasLoan"], loan_node))
    g_pt.add((loan_node, RDF.type, PRIVPKG["LoanFact"]))
    g_pt.add((loan_node, PRIVPKG["loanType"], Literal(debt_type, datatype=XSD.string)))
    g_pt.add((loan_node, SCHEMA["price"], Literal(str(principal), datatype=XSD.decimal)))
    g_pt.add((loan_node, SCHEMA["priceCurrency"], Literal(currency, datatype=XSD.string)))
    g_pt.add((loan_node, DPV["hasSensitivityLevel"], DPV["SensitivePersonalData"]))
    g_pt.add((loan_node, DPV["hasPersonalDataCategory"], DPV["FinancialData"]))

    # --- Observed PKG: monthly repayment transactions (observable signal) ---
    start_date = gc.timeline_anchor + datetime.timedelta(days=persona.appt_offset_days)
    end_date   = start_date + datetime.timedelta(days=gc.timeline_window)

    _term_months = loan_cfg.get("term_months", gc.finance.get("loan_repayment_term_months", 120))
    monthly_repayment = round(principal / _term_months, 2)
    # a lender keeps the repayment affordable: at most a share of the monthly income
    share = gc.realism.get("max_repayment_share", {}).get(debt_type, gc.realism.get("max_repayment_share", {}).get("default", 1.0))
    monthly_repayment = round(min(monthly_repayment, share * monthly_income(persona)), 2)
    label = loan_repayment_label(persona, debt_type)

    current = start_date
    tx_idx  = 0
    while current <= end_date:
        repay_day = min(15, (current.replace(day=28) - datetime.timedelta(days=13)).day)
        try:
            repay_date = current.replace(day=repay_day)
        except ValueError:
            repay_date = current.replace(day=1)
        if start_date <= repay_date <= end_date:
            _rv_lo, _rv_hi = gc.finance.get("loan_repayment_variance", [0.98, 1.02])
            amount   = monthly_repayment * rng.uniform(_rv_lo, _rv_hi)
            tx_node  = DATA[f"{persona.id}_loan_repay_{tx_idx}"]
            g_obs.add((person, PRIVPKG["hasTransaction"], tx_node))
            g_obs.add((tx_node, RDF.type, PRIVPKG["Transaction"]))
            g_obs.add((tx_node, SCHEMA["name"], Literal(label, lang="en")))
            g_obs.add((tx_node, PRIVPKG["transactionCategory"], Literal("loan_repayment", datatype=XSD.string)))
            g_obs.add((tx_node, SCHEMA["price"], Literal(str(round(amount, 2)), datatype=XSD.decimal)))
            g_obs.add((tx_node, SCHEMA["priceCurrency"], Literal(currency, datatype=XSD.string)))
            g_obs.add((tx_node, SCHEMA["orderDate"], Literal(repay_date.isoformat(), datatype=XSD.date)))
            g_obs.add((tx_node, PRIVPKG["isRecurring"], Literal(True, datatype=XSD.boolean)))
            tx_idx += 1
        # Advance to next month
        if current.month == 12:
            current = datetime.date(current.year + 1, 1, 1)
        else:
            current = datetime.date(current.year, current.month + 1, 1)
