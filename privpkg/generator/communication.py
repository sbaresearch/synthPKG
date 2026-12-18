"""Generate communication data: email metadata and call log.

Design rationale:
- We model email *metadata* only (sender, subject, timestamp, participants) — no body.
  This is what a PKG would realistically contain (à la Thymeflow, NEPOMUK).
  Subject lines are the key inference surface: "Cardiology follow-up" → health condition.
- Call log: contact + duration + direction + time-of-day.
  Top-3 contacts get disproportionate call frequency (Dunbar social signature).

Calibration:
- Thymeflow dataset (1 person, 1 year): 7,336 emails, 124 contacts.
  We model ~40–80 significant email threads over 90 days (not every mail).
- Call log: 2–4 meaningful calls/day → 50–100 over 90 days.
"""
from __future__ import annotations

import bisect
import datetime
import random
import re
from typing import Mapping
from rdflib import Graph, Literal, RDF, XSD, Namespace, URIRef

from privpkg.namespaces import DATA, SCHEMA, PRIVPKG, DPV
from privpkg.generator.personas import Persona
from privpkg.generator.health import is_medical_appointment
from privpkg.generator.narrative import PersonaNarrative
from privpkg.generator.grounding import grounding_factors
from privpkg.generator.policy import (BehaviourPolicy, contact_motive, emit_motivation,
                                      policy_rng, substitute, weight)
from privpkg.generator.temporal import pick_datetime, place_events_bursty, sample_lognormal_count
from privpkg.generator.realism import (email_subject_allowed, health_text, matching_body, subject_cap, work_body, work_notice,
                                      subject_denied, subject_key, work_mail_cap)
from privpkg.generator.mentions import (
    AMBIGUOUS, emit_mention, first_name, match_mentions,
)

SIOC = Namespace("http://rdfs.org/sioc/ns#")

# ---------------------------------------------------------------------------
# Call log: duration distributions per layer (seconds)
# ---------------------------------------------------------------------------

_CALL_DURATION = {
    "close":        (120, 900),   # 2–15 min: close contacts (family, partner)
    "friend":       (60,  600),   # 1–10 min
    "acquaintance": (30,  300),   # 30 sec–5 min
    "weak_tie":     (30,  180),   # short
    "doctor":       (60,  300),   # appointment calls
}

# ---------------------------------------------------------------------------
# Email body templates (1–2 sentences per category)
# ---------------------------------------------------------------------------

_BODY_TEMPLATES: dict[str, list[str]] = {
    "health": [
        "Your appointment on {date} at {specialty} has been confirmed. Please bring your insurance card.",
        "Lab results from {date} are ready. Please contact the {specialty} office to discuss.",
        "This is a reminder for your follow-up at {specialty} on {date}.",
    ],
    "financial": [
        "Statement for period ending {date}: balance {amount} {currency}.",
        "Invoice #{n} from {merchant} for {amount} {currency} is due on {date}.",
        "Your payment of {amount} {currency} to {merchant} was processed on {date}.",
    ],
    "work": [
        "Following up on {project} — can we align before the deadline?",
        "Notes from today's {meeting} are in the shared doc. Next steps assigned.",
        "Quick update on {project}: the next steps are in the shared notes.",
    ],
    "personal": [
        "Looking forward to seeing you at {event}. Let me know if you are joining.",
        "Just checking in — hope things are going well on your end.",
        "Thanks for the message. Let us catch up soon.",
    ],
    "shopping": [
        "Your order from {merchant} has been shipped. Estimated delivery: {date}.",
        "Your return for order #{n} has been processed. Refund in 3–5 business days.",
        "Thank you for your purchase at {merchant}. Your receipt is attached.",
    ],
}

_DEFAULT_EMAIL_BODY_CATEGORIES = ["health", "financial", "work", "personal", "shopping"]

# Archetypes that legitimately work weekends (service jobs, self-employed, shift workers)
_WEEKEND_WORK_ARCHETYPES = frozenset({
    "gig_worker", "tradesperson", "healthcare_worker", "freelancer",
})


def _email_body(category: str, variables: dict, rng: random.Random) -> str:
    """Return a 1–2 sentence email body for the given category."""
    pool = _BODY_TEMPLATES.get(category, _BODY_TEMPLATES["work"])
    template = rng.choice(pool)
    return template.format(**{k: variables.get(k, k) for k in
                               ("date", "specialty", "amount", "currency", "n",
                                "merchant", "project", "meeting", "event")})


# ---------------------------------------------------------------------------
# Helpers for anchored email generation
# ---------------------------------------------------------------------------

def _extract_placed_events(
    g: Graph, persona_id: str
) -> tuple[list[dict], list[dict], list[dict]]:
    """Query already-placed events from the observed PKG graph.

    Returns three sorted lists:
      appointments  – {name, date}  for medical appointments (schema:Event with schema:medicalSpecialty)
      work_meetings – {name, date}  unique titles, work-category events only
      refills       – {medication, date}  from synthpkg:hasMedicationRefill
    """
    person = DATA[persona_id]
    appointments: list[dict] = []
    seen_titles: set[str] = set()
    work_meetings: list[dict] = []
    refills: list[dict] = []

    for appt in g.subjects(RDF.type, SCHEMA["Event"]):
        if not is_medical_appointment(g, appt):
            continue
        names = list(g.objects(appt, SCHEMA["name"]))
        dates = list(g.objects(appt, SCHEMA["startDate"]))
        if names and dates:
            try:
                d = datetime.datetime.fromisoformat(str(dates[0])).date()
                appointments.append({"name": str(names[0]), "date": d, "uri": str(appt),
                                     "location": str(g.value(appt, SCHEMA["location"]) or "")})
            except (ValueError, TypeError):
                pass

    for evt in g.subjects(RDF.type, SCHEMA["Event"]):
        if is_medical_appointment(g, evt):
            continue
        names = list(g.objects(evt, SCHEMA["name"]))
        dates = list(g.objects(evt, SCHEMA["startDate"]))
        cats  = list(g.objects(evt, PRIVPKG["eventCategory"]))
        cat   = str(cats[0]) if cats else "work"
        if names and dates and cat == "work":
            title = str(names[0])
            if title not in seen_titles:
                seen_titles.add(title)
                try:
                    d = datetime.datetime.fromisoformat(str(dates[0])).date()
                    involved = sorted(str(o) for o in g.objects(evt, PRIVPKG["involvesEntity"]))
                    work_meetings.append({"name": title, "date": d,
                                          "involved": involved, "uri": str(evt)})
                except (ValueError, TypeError):
                    pass

    for refill in g.objects(person, PRIVPKG["hasMedicationRefill"]):
        labels = list(g.objects(refill, PRIVPKG["medicationLabel"]))
        dates  = list(g.objects(refill, PRIVPKG["refillDate"]))
        if labels and dates:
            try:
                d = datetime.date.fromisoformat(str(dates[0])[:10])
                refills.append({"medication": str(labels[0]), "date": d, "uri": str(refill)})
            except (ValueError, TypeError):
                pass

    return (
        sorted(appointments, key=lambda x: x["date"]),
        sorted(work_meetings, key=lambda x: x["date"]),
        sorted(refills, key=lambda x: x["date"]),
    )


def _extract_in_person_intervals(g: Graph) -> list[tuple[datetime.datetime, datetime.datetime]]:
    """(start, end) of every timed in-person calendar event or medical appointment, sorted.

    Unlike ``_extract_placed_events`` this keeps every occurrence (no title
    dedup) and the times, so the commute can avoid physical meetings and
    clinic visits (medical events carry no meetingMode but are always in person).
    """
    out: list[tuple[datetime.datetime, datetime.datetime]] = []
    for evt in g.subjects(RDF.type, SCHEMA["Event"]):
        modes = list(g.objects(evt, PRIVPKG["meetingMode"]))
        medical = is_medical_appointment(g, evt)
        if not medical and (not modes or str(modes[0]) != "in_person"):
            continue
        starts = list(g.objects(evt, SCHEMA["startDate"]))
        ends = list(g.objects(evt, SCHEMA["endDate"]))
        if not starts or not ends:
            continue
        try:
            out.append((datetime.datetime.fromisoformat(str(starts[0])),
                        datetime.datetime.fromisoformat(str(ends[0]))))
        except (ValueError, TypeError):
            pass
    return sorted(out)


def _clamp_date(
    d: datetime.date,
    lo: datetime.date,
    hi: datetime.date,
) -> datetime.date:
    return max(lo, min(d, hi))


def _is_blocked(
    d: datetime.date,
    holidays: frozenset | None,
    blocked_ranges: list | None,
) -> bool:
    if holidays and d in holidays:
        return True
    if blocked_ranges and any(s <= d <= e for s, e in blocked_ranges):
        return True
    return False


def _next_workday(d: datetime.date) -> datetime.date:
    """Advance to Monday if d lands on a weekend."""
    while d.weekday() >= 5:
        d += datetime.timedelta(days=1)
    return d


def email_thread_total(persona: Persona, narrative: PersonaNarrative) -> int:
    """Total email threads (anchored + fill) for a persona before any policy transfer.

    Volume knob on its own RNG: the main stream's position depends on how
    many anchor events exist, so drawing the lognormal from it re-rolled the
    TOTAL thread count whenever an ablation changed the anchors - untargeted
    volume drift of up to ~60% (Definition 4(ii)). A dedicated seed makes
    the thread count a function of the persona alone; the anchored/fill
    split still varies, but anchored + fill == n_total either way.
    """
    gc        = persona.generation_config
    sigma     = (getattr(gc, "sampling", None) or {}).get("count_distribution_sigma", 0.5)
    sc         = getattr(narrative, "social_character", {})
    comm_style = sc.get("communication_style", "balanced")
    email_mult = {"email_heavy": 1.5, "call_heavy": 0.6}.get(comm_style, 1.0)
    email_mult *= grounding_factors(persona).emails
    vol_rng = random.Random(persona.seed + 701)
    lo, hi = gc.realism.get("email_volume_clamp", [0.5, 1.5])
    band = email_band(persona.archetype, persona.job_title, gc)
    n = sample_lognormal_count(vol_rng, band[0], band[1], sigma) * email_mult
    # the communication style and behaviour factors move the volume inside a plausible band
    n = min(max(n, band[0] * lo), band[1] * hi)
    return round(n * (gc.timeline_window / 90.0))


def email_band(archetype: str, job_title: str | None, gc) -> tuple[float, float]:
    """Email threads per 90 days [lo, hi] of the archetype (``communication.email_threads_per_90days``),
    scaled down so that the band's top times the behaviour clamp holds at most the occupation's work mail
    (``realism.work_mail_per_year``) at the category mix's work share."""
    email_map = gc.communication.get("email_threads_per_90days", {})
    band = email_map.get(archetype, [200, 300]) if isinstance(email_map, dict) else email_map
    share = _category_mix(archetype).get("work", 0.0)
    if not share:
        return float(band[0]), float(band[1])
    hi = gc.realism.get("email_volume_clamp", [0.5, 1.5])[1]
    f = min(1.0, work_mail_cap(job_title, archetype, gc.realism) * 90 / 365 / (share * band[1] * hi))
    return band[0] * f, band[1] * f


def _is_private(uri) -> bool:
    """True for a private-relationship contact node (its relation is withheld from the observed graph)."""
    return "_contact_private_" in str(uri)


def _substitute_contact(drawn: dict, pool: list[dict], policy: BehaviourPolicy, prng) -> dict:
    """Attention-weighted swap of ``drawn``; private-relationship contacts are never swapped in.

    The pre-policy draw may still pick one (that leakage is part of the benchmark
    design and must not depend on the policy), and a private ``drawn`` is kept.
    """
    if _is_private(drawn["uri"]):
        return drawn
    cands = [c for c in pool if not _is_private(c["uri"])]
    return substitute(drawn, cands, lambda c: weight(policy.contact_attention, c["role"]), prng)


def channel_transfer(n_emails: int, n_calls: int, mix: Mapping[str, float]) -> int:
    """Calls gained (emails lose the same number) when the channel mix favours calls.

    The call share moves from s0 to s0*call / (s0*call + (1-s0)*email); the total is kept.
    """
    total = n_emails + n_calls
    if n_emails <= 0 or n_calls <= 0:
        return 0
    s0 = n_calls / total
    wc, we = weight(mix, "call"), weight(mix, "email")
    s = s0 * wc / (s0 * wc + (1 - s0) * we)
    return round(total * (s - s0))


# ---------------------------------------------------------------------------
# Main email-thread generator
# ---------------------------------------------------------------------------

def email_records(persona: Persona, finance_narrative: PersonaNarrative, narrative: PersonaNarrative,
                  places=(), policy=None, budget=None, travel_blocks=()) -> dict:
    """The persona's records that financial and shopping emails refer to: card payments, monthly
    charges, online orders, utility bills and salary payments, each {date, name, amount, uri}, sorted
    by date. Scratch runs of the finance and lifestyle emitters with their projections' own inputs."""
    from privpkg.generator.finance import (NEUTRAL_BUDGET, add_payment_visits, add_place_purchases,
                                           add_salary_income, add_transactions, add_weekend_transactions,
                                           cap_merchant_purchases)
    from privpkg.generator.lifestyle import add_online_orders, utility_bill_schedule
    b = budget or NEUTRAL_BUDGET
    g = Graph()
    add_transactions(g, persona, finance_narrative, places=places, policy=policy, budget=b)
    add_online_orders(g, persona, narrative, policy=policy, budget=budget)
    add_salary_income(g, persona, narrative, places=places, budget=b)
    cited = set(g.subjects(RDF.type, PRIVPKG["Transaction"])) | set(g.subjects(RDF.type, SCHEMA["Order"]))
    # the finance projection's other purchases and its merchant cap: a purchase the cap drops is no
    # email's record
    add_weekend_transactions(g, persona, finance_narrative, places=places, policy=policy, budget=b)
    add_place_purchases(g, persona, finance_narrative, places=places, budget=b, policy=policy)
    cap_merchant_purchases(g, persona)
    add_payment_visits(g, persona, places=places, travel_blocks=travel_blocks)   # the posted dates

    def rec(node, name_p, date_p):
        try:
            d = datetime.date.fromisoformat(str(g.value(node, date_p))[:10])
        except (TypeError, ValueError):
            return None
        return {"date": d, "name": str(g.value(node, name_p)), "uri": str(node),
                "amount": float(g.value(node, SCHEMA["price"]) or 0)}

    out = {"purchase": [], "recurring": [], "order": [], "salary": [], "bill": []}
    for node in g.subjects(RDF.type, PRIVPKG["Transaction"]):
        if node not in cited:
            continue
        r = rec(node, SCHEMA["name"], SCHEMA["orderDate"])
        if r is None:
            continue
        cat = str(g.value(node, PRIVPKG["transactionCategory"]))
        if (node, PRIVPKG["incomeTransaction"], None) in g:
            if cat == "salary":
                out["salary"].append(r)
        elif "_tx_m" in str(node):
            out["recurring"].append(r)
        elif cat not in ("grocery", "pharmacy"):
            out["purchase"].append(r)
    for node in g.subjects(RDF.type, SCHEMA["Order"]):
        if node not in cited:
            continue
        r = rec(node, SCHEMA["seller"], SCHEMA["orderDate"])
        if r is not None:
            out["order"].append(r)
    for bill in utility_bill_schedule(persona, narrative):
        if bill.get("category") != "rent":
            out["bill"].append({"date": bill["date"], "name": bill["payee"], "amount": float(bill["amount"]),
                                "uri": str(DATA[f"{persona.id}_utility_{bill['month']}_{bill['slot']}"])})
    for k in out:
        out[k].sort(key=lambda r: (r["date"], r["uri"]))
    return out


def _nearest(records: list[dict], d: datetime.date, before: bool, days: int) -> dict | None:
    """The record closest to ``d`` within ``days``: on or before ``d`` (``before``) or on or after."""
    dates = [r["date"] for r in records]
    if before:
        i = bisect.bisect_right(dates, d) - 1
        r = records[i] if i >= 0 else None
        return r if r and (d - r["date"]).days <= days else None
    i = bisect.bisect_left(dates, d)
    r = records[i] if i < len(records) else None
    return r if r and (r["date"] - d).days <= days else None


#: Days between a record and the email about it: (look before the email date, window).
_ANCHOR_WINDOW = {"appointment_next": (False, 45), "appointment_last": (True, 30), "refill": (True, 5),
                  "purchase": (True, 3), "recurring": (False, 10), "order": (True, 10),
                  "bill": (True, 10), "salary": (True, 5)}


def _template(entry) -> dict:
    return entry if isinstance(entry, dict) else {"subject": entry}


def add_email_threads(
    g: Graph,
    persona: Persona,
    narrative: PersonaNarrative,
    contact_registry: list | None = None,
    blocked_ranges: list | None = None,
    holidays: frozenset | None = None,
    ann_graph: Graph | None = None,
    project_uri=None,
    project_name: str | None = None,
    placed_events: tuple | None = None,
    n_total_delta: int = 0,
    policy: BehaviourPolicy | None = None,
    priv: Graph | None = None,
    records: dict | None = None,
    places=(),
) -> None:
    """Email threads anchored to the persona's records.

    ``placed_events`` — optional (appointments, work_meetings, refills) tuple
    materialized in the shared generator state. When given, the anchor events
    come from there instead of being extracted from ``g``, so this projection
    never reads another projection's output. ``records`` are the payments, orders,
    bills and salary payments (``email_records``) that financial and shopping mail
    refers to.

    Phase 1 – anchored emails dated relative to events already in the graph:
      * Appointment reminder  (2–7 days before each medical appointment)
      * Appointment follow-up (1–3 days after each medical appointment)
      * Meeting follow-up     (0–2 days after each unique work-calendar meeting)
      * Prescription ready    (on each medication-refill date, max 6 per medication)

    Phase 2 – remaining volume filled with bursty emails. A health, financial,
    shopping or personal subject comes with its own body and the record it is
    about (the appointment's specialty, the order's merchant, amount and number);
    a subject is used at most as often per year as its cap
    (``realism.email_subject_caps``). Work mail comes from work contacts,
    personal mail from relatives and friends, specialist and pharmacy mail from
    the clinic or pharmacy (no contact), the general practitioner's own mail from
    the doctor contact.

    Work emails are skipped during travel/sick-leave/holidays.  Office-archetype
    workers get at most 5 % weekend work emails; service archetypes are unrestricted.

    ``n_total_delta`` shifts the thread total (the channel-mix transfer to calls).
    ``policy`` substitutes the sender of personal fill emails by contact attention
    (the thread count is untouched); ``priv`` receives the motivatedBy edges.
    """
    from privpkg.generator.contacts import role_kind
    from privpkg.generator.places import place_of_type
    gc     = persona.generation_config
    person = DATA[persona.id]
    rng    = random.Random(persona.seed + 700)
    cfg    = gc.realism

    start_date = gc.timeline_anchor + datetime.timedelta(days=persona.appt_offset_days)
    end_date   = start_date + datetime.timedelta(days=gc.timeline_window)
    # timeline_anchor is a datetime.date; coerce to date in case it's a datetime
    start_d = start_date.date() if hasattr(start_date, "date") else start_date
    end_d   = end_date.date()   if hasattr(end_date, "date")   else end_date
    years   = max(1, gc.timeline_window) / 365.0

    _comm_cfg        = gc.communication
    _inv_lo, _inv_hi = _comm_cfg.get("invoice_number_range", [1000, 9999])
    _numbers_used: set[int] = set()

    def _fresh_number(n: int) -> int:
        """An invoice/order number not used before by this persona (one draw, then the next free one)."""
        while n in _numbers_used:
            n = _inv_lo + (n - _inv_lo + 1) % (_inv_hi - _inv_lo + 1)
        _numbers_used.add(n)
        return n
    _amt_lo, _amt_hi = _comm_cfg.get("email_body_amount_range", [50, 500])
    _msg_lo, _msg_hi = _comm_cfg.get("messages_per_thread_range", [1, 6])
    _fallback_work   = ["Meeting notes from today", "Re: {project} — status update"]
    _email_subjects  = _subject_pools(persona, _comm_cfg)
    _work_bodies     = (_comm_cfg.get("email_bodies_work_by_archetype", {}).get(persona.archetype)
                        or _BODY_TEMPLATES["work"])
    _no_project      = persona.archetype in cfg.get("no_project_archetypes", [])
    _facts           = _persona_subject_facts(persona)
    records          = records or {}

    # clinical work mail of a healthcare worker names medication and diagnoses; anyone else's work
    # mail never carries health topics
    _clinical = persona.archetype == "healthcare_worker"

    def _fits(subject: str) -> bool:
        return (not subject_denied(subject, persona.archetype, cfg)
                and email_subject_allowed(subject, _facts, cfg)
                and (_clinical or not health_text(subject, cfg)))

    # Project name interpolated into subjects/bodies. Priority: the observed
    # project entity passed by the caller (so text and involvesEntity target
    # agree), then the narrative's (confidential) project, then a local mint
    # (ablation mode / no project context).
    if project_name:
        project = project_name
    elif narrative.project_name:
        project = narrative.project_name
    else:
        _proj_cfg = getattr(gc, "projects", {}) or {}
        _tmpls    = _proj_cfg.get("name_templates", [{"name": "Project {code}"}])
        _codes    = _proj_cfg.get("code_words", ["Alpha", "Beta", "Gamma"])
        project   = rng.choice(_tmpls)["name"].format(code=rng.choice(_codes))

    _work_events = _comm_cfg.get("archetype_work_events", {})
    events       = _work_events.get(persona.archetype, ["Meeting"])
    story_threads = narrative.email_threads  # non-empty when LLM generated them
    currency = persona.locale_config.currency if persona.locale_config else "EUR"
    doctor_name = f"Dr. {persona.doctor_first} {persona.doctor_last}"
    pharmacy = place_of_type(places, "pharmacy") if places else None
    pharmacy_name = pharmacy.name if pharmacy else "your pharmacy"

    registry = [c for c in (contact_registry or []) if not _is_private(c["uri"])]
    doctor_contact = next((c for c in registry if c["role"] == "doctor"), None)
    # Single source of truth per email: one contact drives sender literal,
    # any name embedded in the subject, AND the involvesEntity link.
    work_contacts     = [c for c in registry if role_kind(c["role"]) == "work"]
    # generic work mail comes from colleagues of the persona's work (an affiliation), never from a
    # customer, candidate or investor (``communication.work_mail_sender_exclude``)
    _excl = re.compile(_comm_cfg.get("work_mail_sender_exclude", "(?!x)x"))
    mail_senders      = ([c for c in work_contacts if c.get("org") and not _excl.search(c["role"])]
                         or [c for c in work_contacts if not _excl.search(c["role"])])
    _body_parts       = _comm_cfg.get("work_body_parts")
    # Private-relationship contacts only appear in their own dedicated thread: a generic email from or
    # about them (e.g. a family newsletter) would let the observed graph reveal the withheld relationship.
    personal_contacts = [c for c in registry if role_kind(c["role"]) in ("family", "personal")
                         and c["layer"] in ("close", "friend")]
    family_contacts   = [c for c in personal_contacts if role_kind(c["role"]) == "family"]
    partner_contacts  = [c for c in family_contacts if c["role"].lower() in ("partner", "spouse")]
    registry_by_uri   = {str(c["uri"]): c for c in (contact_registry or [])}
    partnered         = bool(partner_contacts)

    # ── Phase 1: anchored emails ──────────────────────────────────────────────

    if placed_events is not None:
        appointments, work_meetings, refills = placed_events
    else:
        appointments, work_meetings, refills = _extract_placed_events(g, persona.id)
    calendar_events = sorted({m["name"].split("(")[0].strip() for m in work_meetings})
    # the records a colleague's reply can name: work meetings with their dates, work documents and the
    # observed project (realism.grounded_sentence)
    from privpkg.generator.work import work_documents
    work_records = {"meetings": [(m["name"].split(" (")[0].strip(), m["date"]) for m in work_meetings],
                    "documents": work_documents(persona, narrative), "project": project_name}
    appt_records = [{"date": a["date"], "name": a["name"].split("(")[0].strip(), "uri": a["uri"]}
                    for a in appointments]
    refill_records = [{"date": r["date"], "name": r["medication"], "uri": r["uri"]} for r in refills]
    medications = sorted({r["medication"] for r in refills}) or [
        gc.health["conditions"][c]["rx_label"] for c in persona.health_profiles
        if c in gc.health.get("conditions", {})]

    def _specialty(appt_name: str) -> str:
        head = appt_name.split(" – ")[0].strip()
        return "General Practice" if head in ("GP", "Hausarzt", "Médecin traitant") else head

    anchored: list[dict] = []
    lead_factor = policy.decision.lead_days_factor if policy is not None else 1.0

    # Medical appointment → reminder before + follow-up after, from the practice that holds it
    for appt in appointments[:10]:
        d    = appt["date"]
        name = appt["name"].split("(")[0].strip()  # drop "(Zoom)" etc.
        from_gp = _specialty(name) == "General Practice"

        lead = max(1, round(rng.randint(2, 7) * lead_factor))
        remind_d = _clamp_date(d - datetime.timedelta(days=lead), start_d, end_d)
        # reminder lands on a workday for office archetypes
        if persona.archetype not in _WEEKEND_WORK_ARCHETYPES:
            remind_d = _next_workday(remind_d)
            remind_d = _clamp_date(remind_d, start_d, end_d)

        anchored.append({
            "date": remind_d,
            "subject": f"Appointment reminder: {name}",
            "body": f"This is a reminder of your appointment ({name}) on {d.isoformat()}.",
            "category": "health", "sensitive": True,
            "contact": doctor_contact if from_gp else None, "event": appt["uri"],
        })

        followup_d = _clamp_date(d + datetime.timedelta(days=rng.randint(1, 3)), start_d, end_d)
        if persona.archetype not in _WEEKEND_WORK_ARCHETYPES:
            followup_d = _next_workday(followup_d)
            followup_d = _clamp_date(followup_d, start_d, end_d)

        anchored.append({
            "date": followup_d,
            "subject": f"Re: {name} — follow-up notes",
            "body": f"The notes from your appointment ({name}) on {d.isoformat()} are in the patient portal.",
            "category": "health", "sensitive": True,
            "contact": doctor_contact if from_gp else None, "event": appt["uri"],
        })

    # Work meetings → follow-up email 0–2 days after (up to 20 unique titles).
    # The follow-up comes from the SAME contact the meeting is linked to
    # (involvesEntity), so meeting and email agree on the counterpart.
    sampled_meetings = rng.sample(work_meetings, min(20, len(work_meetings)))
    for i, mtg in enumerate(sampled_meetings):
        d     = mtg["date"]
        clean = mtg["name"].split("(")[0].strip()
        fd    = _clamp_date(d + datetime.timedelta(days=rng.randint(0, 2)), start_d, end_d)
        if persona.archetype not in _WEEKEND_WORK_ARCHETYPES:
            fd = _next_workday(fd)
            fd = _clamp_date(fd, start_d, end_d)
        contact = next((registry_by_uri[u] for u in mtg.get("involved", [])
                        if u in registry_by_uri and not _is_private(u)), None)
        if contact is None and work_contacts:
            contact = work_contacts[i % len(work_contacts)]
        anchored.append({
            "date": fd,
            "subject": f"Re: {clean}" if _no_project else f"Re: {clean} — action items",
            "body": f"Notes from {clean} on {d.isoformat()}, with the next steps.",
            "category": "personal" if persona.archetype == "retiree" else "work", "sensitive": False,
            "contact": contact, "event": mtg["uri"],
        })

    # Prescription refill → "ready for collection" on refill date (max 6 per med), from the pharmacy
    seen_meds: dict[str, int] = {}
    for refill in refills:
        med = refill["medication"]
        seen_meds[med] = seen_meds.get(med, 0) + 1
        if seen_meds[med] > 6:
            continue
        d = _clamp_date(refill["date"], start_d, end_d)
        anchored.append({
            "date": d,
            "subject": f"Pharmacy: {med} ready for collection",
            "body": f"Your prescription for {med} is ready for collection at {pharmacy_name}.",
            "category": "health", "sensitive": True,
            "contact": None, "event": refill["uri"],
        })

    anchored = [a for a in anchored if start_d <= a["date"] <= end_d]
    anchored.sort(key=lambda x: x["date"])

    # ── Phase 2: bursty fill emails ───────────────────────────────────────────

    n_total    = email_thread_total(persona, narrative) + n_total_delta
    if n_total_delta != 0 and n_total < len(anchored):
        raise ValueError(
            f"email total {n_total} (delta {n_total_delta}) is below the {len(anchored)} "
            "anchored threads; the email/call transfer would not preserve the sum")
    n_fill     = max(0, n_total - len(anchored))

    category_weights = _category_mix(persona.archetype)
    cats_list = list(category_weights.keys())
    wts_list  = list(category_weights.values())

    fill_datetimes = place_events_bursty(
        rng, n_fill, start_date, end_date,
        event_type="work", allow_multiple_per_day=True,
        holidays=holidays, blocked_ranges=blocked_ranges,
    )

    # Office archetypes: keep at most 5 % weekend work emails. Weekend fills
    # are shifted to the following Monday rather than dropped, so the thread
    # count stays exactly n_total (volume invariance under the ablations).
    if persona.archetype not in _WEEKEND_WORK_ARCHETYPES:
        _end_dt = datetime.datetime.combine(end_d, datetime.time(17, 0))
        fill_datetimes = [
            dt if (dt.weekday() < 5 or rng.random() < 0.05)
            else min(dt + datetime.timedelta(days=7 - dt.weekday()), _end_dt)
            for dt in fill_datetimes
        ]

    used: dict[str, int] = {}
    for a in anchored:
        key = subject_key(a["subject"])
        used[key] = used.get(key, 0) + 1

    def _room(subject: str, category: str | None = None) -> bool:
        key = subject_key(subject)
        return used.get(key, 0) + 1 <= subject_cap(key, partnered, cfg, category) * years + 0.5

    def _load(subject: str, category: str | None = None) -> float:
        """Use of a subject relative to its yearly cap (a subject with cap 0 is never chosen)."""
        cap = subject_cap(subject_key(subject), partnered, cfg, category) * years
        return (used.get(subject_key(subject), 0) + 1) / cap if cap > 0 else float("inf")

    taken: set[tuple[str, str]] = set()    # (template, record): one mail of a kind per record
    # Template choice draws from its own stream: the number of draws depends on which records lie
    # near a date, and the main stream must stay aligned across the backbone operators.
    trng = random.Random(persona.seed + 703)

    def _anchor(kind: str | None, d: datetime.date, template: str = "") -> dict | None | bool:
        """The record a template refers to at date d; False when the template has no record here."""
        if not kind:
            return None
        if kind == "medication":
            return {"name": rng.choice(medications)} if medications else False
        pool = {"appointment_next": appt_records, "appointment_last": appt_records,
                "refill": refill_records}.get(kind, records.get(kind, []))
        pool = [r for r in pool if (template, r["uri"]) not in taken]
        before, days = _ANCHOR_WINDOW.get(kind, (True, 7))
        return _nearest(pool, d, before, days) or False

    def _sender(entry: dict, category: str, i: int):
        who = entry.get("sender")
        if who == "doctor":
            return doctor_contact if doctor_contact else False
        if who == "partner":
            return partner_contacts[0] if partner_contacts else False
        if who == "family":
            return family_contacts[i % len(family_contacts)] if family_contacts else False
        if category == "personal":
            return personal_contacts[i % len(personal_contacts)] if personal_contacts else None
        return None

    def _compose(category: str, d: datetime.date, i: int, strict: bool = True):
        """(subject, body, sender, record uri) of a template that fits date d and has room left
        (``strict``), else of any template that fits."""
        pool = list(_email_subjects.get(category) or [])
        trng.shuffle(pool)
        best = None
        for entry in pool:
            t = _template(entry)
            rec = _anchor(t.get("anchor"), d, t["subject"])
            if rec is False:
                continue
            sender = _sender(t, category, i)
            if sender is False:
                continue
            values = {
                "project": project, "event": trng.choice(events), "city": persona.city,
                "n": _fresh_number(trng.randint(_inv_lo, _inv_hi)), "currency": currency, "doctor": doctor_name,
                "pharmacy": pharmacy_name, "date": d.isoformat(), "month": d.strftime("%B %Y"),
                "year": d.year - 1 if d.month < 4 else d.year,
                "amount": f"{trng.uniform(_amt_lo, _amt_hi):.2f}",
                "balance": f"{trng.uniform(200, 6000):.2f}",
                "merchant": "", "specialty": "", "medication": trng.choice(medications) if medications else "",
            }
            if rec:
                values["date"] = rec["date"].isoformat() if "date" in rec else values["date"]
                if "amount" in rec:
                    values["amount"] = f"{rec['amount']:.2f}"
                if t.get("anchor", "").startswith("appointment"):
                    values["specialty"] = _specialty(rec["name"])
                elif t.get("anchor") in ("refill", "medication"):
                    values["medication"] = rec["name"]
                else:
                    values["merchant"] = rec["name"]
            subject = t["subject"].format(**values)
            if not _fits(subject) and category != "health":
                continue
            body = t.get("body")
            body = body.format(**values) if body else None
            cand = (subject, body, sender, rec.get("uri") if rec else None)
            if _room(subject, category):
                if rec and rec.get("uri"):
                    taken.add((t["subject"], rec["uri"]))
                return cand
            # without room anywhere: the subject least used for its cap, so none runs far past it
            if _load(subject, category) < (_load(best[0], category) if best else float("inf")):
                best = cand
        return None if strict else best

    fill_items: list[dict] = []
    email_prng = policy_rng(persona.seed, "email")
    story_idx = 0
    # at most the occupation's work mail per year (realism.work_mail_per_year), the anchored work mail
    # included; above it a work draw becomes a mail of another category
    work_room = (work_mail_cap(persona.job_title, persona.archetype, cfg) * years
                 - sum(1 for a in anchored if a["category"] == "work"))
    for i, dt in enumerate(fill_datetimes):
        blocked = _is_blocked(dt.date(), holidays, blocked_ranges) or work_room < 1
        if blocked:
            # During travel/sick leave: no work email, personal/shopping/financial ok
            category = rng.choices(["personal", "shopping", "financial"], k=1)[0]
        else:
            category = rng.choices(cats_list, weights=wts_list, k=1)[0]
        sensitive = (category == "health")
        llm_body: str | None = None
        is_llm    = False
        requested = None
        contact   = None
        motive    = None
        record    = None
        subject   = None
        body_text = None

        got = None
        if category != "work":
            got = _compose(category, dt.date(), i)
            # no template fits this date or has room left: work mail for the employed (the generic
            # pool has room), else another category below
            if got is None and not blocked and "work" in cats_list and persona.archetype != "retiree":
                category = "work"
        if category == "work":
            # LLM narrative subjects come first (health subjects never in work mail)
            while (story_threads and story_idx < len(story_threads)
                   and not (_fits(story_threads[story_idx]["subject"])
                            and (_clinical or not health_text(story_threads[story_idx].get("body") or "", cfg)))):
                story_idx += 1
            if story_threads and story_idx < len(story_threads):
                subject   = story_threads[story_idx]["subject"]
                sensitive = story_threads[story_idx].get("sensitive", False)
                llm_body  = story_threads[story_idx].get("body")
                requested = story_threads[story_idx].get("contact_name")
                is_llm    = True
                story_idx += 1
            else:
                pool = list(_email_subjects.get("work") or _fallback_work)
                trng.shuffle(pool)
                # an event a subject names is one of the persona's own calendar meetings
                if not calendar_events:
                    pool = [x for x in pool if "{event}" not in _template(x)["subject"]] or _fallback_work
                filled = [_template(x)["subject"].format(
                    project=project, event=trng.choice(calendar_events or events), city=persona.city,
                    n=trng.randint(_inv_lo, _inv_hi), month=dt.strftime("%B")) for x in pool]
                subject = next((s for s in filled if _room(s, "work")), None)
                meeting, n_body = trng.choice(events), trng.randint(_inv_lo, _inv_hi)
                if subject is None:
                    # the work pool is used up for the year: a mail of another category instead
                    for other in ("personal", "financial", "shopping"):
                        got = _compose(other, dt.date(), i)
                        if got is not None:
                            category = other
                            break
                    else:
                        subject = filled[0]
            if category == "work":
                # a notice comes from the organisation (no person); other work mail from a colleague
                contact = (None if (subject is None or work_notice(subject) or not mail_senders)
                           else mail_senders[i % len(mail_senders)])
                if subject is not None and not llm_body and _body_parts:
                    body_text = work_body(subject, first_name(contact["name"]) if contact else None,
                                          trng, _body_parts, records={**work_records, "date": dt.date()})
        if category != "work":
            for other in ("personal", "shopping", "financial"):
                if got is not None:
                    break
                if other != category:
                    got = _compose(other, dt.date(), i)
                    category = other if got is not None else category
            if got is None:
                # every pool is at its cap: the least used subject of any category
                over = [(c, x) for c in dict.fromkeys((category, "personal", "shopping", "financial"))
                        if (x := _compose(c, dt.date(), i, strict=False)) is not None]
                if over:
                    category, got = min(over, key=lambda cx: _load(cx[1][0], cx[0]))
                else:
                    got = ("Re: catch up soon?", None, None, None)
            subject, body_text, contact, record = got
            sensitive = category == "health"
            if category == "personal" and contact is not None and policy is not None \
                    and contact in personal_contacts and contact not in partner_contacts:
                drawn = contact
                contact = _substitute_contact(drawn, personal_contacts, policy, email_prng)
                if contact is not drawn:
                    motive = contact_motive(policy, contact["role"])
        used[subject_key(subject)] = used.get(subject_key(subject), 0) + 1

        # Rule-mode subject seeding: embed THIS contact's first name.
        subject_mention = None  # (uri, surface) — deterministic subject gold
        if (contact and not is_llm and category in ("work", "personal")
                and "Re:" not in subject and rng.random() < 0.40):
            fn = first_name(contact["name"])
            subject = f"Re: {fn} — {subject.removeprefix('Re: ')}"
            subject_mention = (contact["uri"], fn)

        # LLM-authored text: recover gold by registry matching over
        # subject + body (registry-match mode, lower bound).
        registry_hits: list = []
        requested_absent = None
        if is_llm and contact_registry:
            text = subject + ("\n" + llm_body if llm_body else "")
            registry_hits = match_mentions(text, contact_registry)
            named = [u for u, _ in registry_hits if u is not AMBIGUOUS]
            if requested:
                req = next((c for c in contact_registry if c["name"] == requested), None)
                if req and req["uri"] not in named:
                    requested_absent = requested
            # If the LLM text names a work contact, keep the sender
            # consistent with the text rather than the round-robin pick.
            if named:
                c0 = registry_by_uri.get(str(named[0]))
                if c0 and not _is_private(c0["uri"]) and role_kind(c0["role"]) == "work":
                    contact = c0

        work_room -= category == "work"
        fill_items.append({
            "motive": motive, "date": dt.date(), "subject": subject, "category": category,
            "sensitive": sensitive, "contact": contact, "body": llm_body or body_text,
            "n_msgs": rng.randint(_msg_lo, _msg_hi), "record": record,
            "subject_mention": subject_mention,
            "registry_hits": registry_hits,
            "requested_absent": requested_absent,
        })

    # ── Gold + link emission shared by anchored, fill, and private threads ────

    def _emit_thread_gold(thread, subject: str, body_text: str | None,
                          contact: dict | None,
                          subject_mention: tuple | None = None,
                          registry_hits: list | None = None,
                          requested_absent: str | None = None) -> None:
        """Emit involvesEntity links (observed graph) and Mention gold
        (annotations graph) for one email thread."""
        midx = 0
        if contact and not _is_private(contact["uri"]):
            g.add((thread, PRIVPKG["involvesEntity"], contact["uri"]))
        if ann_graph is None:
            return
        if subject_mention:
            emit_mention(ann_graph, thread, SCHEMA["name"],
                         subject_mention[0], subject_mention[1],
                         "deterministic", midx)
            midx += 1
        if contact:
            # The senderName literal IS the contact's name — trivial but part
            # of the complete answer key. (schema:sender itself is the IRI.)
            emit_mention(ann_graph, thread, PRIVPKG["senderName"],
                         contact["uri"], contact["name"], "deterministic", midx)
            midx += 1
        # Deterministic seeding of a contact first name via an anchored
        # subject (e.g. "Re: Sprint Planning with Elena — action items").
        if (contact and not subject_mention
                and f" with {first_name(contact['name'])}" in subject):
            emit_mention(ann_graph, thread, SCHEMA["name"], contact["uri"],
                         first_name(contact["name"]), "deterministic", midx)
            midx += 1
        # Project interpolated by the generator into subject or body.
        if project_uri and project_name:
            if project_name in subject:
                g.add((thread, PRIVPKG["involvesEntity"], project_uri))
                emit_mention(ann_graph, thread, SCHEMA["name"], project_uri,
                             project_name, "deterministic", midx)
                midx += 1
            elif body_text and project_name in body_text:
                g.add((thread, PRIVPKG["involvesEntity"], project_uri))
                emit_mention(ann_graph, thread, PRIVPKG["emailBody"], project_uri,
                             project_name, "deterministic", midx)
                midx += 1
        # Registry-match gold over LLM-authored text.
        for uri, surface in (registry_hits or []):
            if uri is AMBIGUOUS:
                continue
            field = SCHEMA["name"] if surface in subject else PRIVPKG["emailBody"]
            emit_mention(ann_graph, thread, field, uri, surface,
                         "registry-match", midx)
            if not _is_private(uri):
                g.add((thread, PRIVPKG["involvesEntity"], uri))
            midx += 1
        if requested_absent:
            ann_graph.add((thread, PRIVPKG["requestedEntityAbsent"],
                           Literal(requested_absent, datatype=XSD.string)))

    # ── Emit anchored threads ─────────────────────────────────────────────────

    email_idx = 0

    for item in anchored:
        d         = item["date"]
        ct        = item.get("contact")
        c_name    = ct["name"] if ct else None
        body_text = item["body"]

        thread = DATA[f"{persona.id}_email_{email_idx}"]
        g.add((person, PRIVPKG["hasEmailThread"], thread))
        g.add((thread, RDF.type, SIOC["Thread"]))
        g.add((thread, SCHEMA["name"],          Literal(item["subject"], lang="en")))
        g.add((thread, PRIVPKG["emailCategory"], Literal(item["category"], datatype=XSD.string)))
        g.add((thread, PRIVPKG["messageCount"],  Literal(rng.randint(_msg_lo, _msg_hi), datatype=XSD.integer)))
        g.add((thread, SCHEMA["dateCreated"],    Literal(d.isoformat(), datatype=XSD.date)))
        if item["sensitive"]:
            g.add((thread, DPV["hasSensitivityLevel"], DPV["SensitivePersonalData"]))
        if body_text:
            g.add((thread, PRIVPKG["emailBody"], Literal(body_text, lang="en")))
        g.add((thread, SCHEMA["recipient"], person))
        g.add((thread, SCHEMA["about"], URIRef(item["event"])))
        if ct:
            g.add((thread, SCHEMA["sender"], ct["uri"]))
            g.add((thread, PRIVPKG["senderName"], Literal(c_name, lang="en")))
        _emit_thread_gold(thread, item["subject"], body_text, ct)
        email_idx += 1

    # ── Emit fill threads ─────────────────────────────────────────────────────

    for item in fill_items:
        ct = item.get("contact")
        thread = DATA[f"{persona.id}_email_{email_idx}"]
        g.add((person, PRIVPKG["hasEmailThread"], thread))
        g.add((thread, RDF.type, SIOC["Thread"]))
        g.add((thread, SCHEMA["name"],          Literal(item["subject"], lang="en")))
        g.add((thread, PRIVPKG["emailCategory"], Literal(item["category"], datatype=XSD.string)))
        g.add((thread, PRIVPKG["messageCount"],  Literal(item["n_msgs"], datatype=XSD.integer)))
        g.add((thread, SCHEMA["dateCreated"],    Literal(item["date"].isoformat(), datatype=XSD.date)))
        if item["sensitive"]:
            g.add((thread, DPV["hasSensitivityLevel"], DPV["SensitivePersonalData"]))
        if item["body"]:
            g.add((thread, PRIVPKG["emailBody"], Literal(item["body"], lang="en")))
        g.add((thread, SCHEMA["recipient"], person))
        if item.get("record"):
            g.add((thread, SCHEMA["about"], URIRef(item["record"])))
        if ct:
            g.add((thread, SCHEMA["sender"], ct["uri"]))
            g.add((thread, PRIVPKG["senderName"], Literal(ct["name"], lang="en")))
        if item["motive"] is not None and priv is not None:
            emit_motivation(priv, thread, item["motive"])
        _emit_thread_gold(thread, item["subject"], item["body"], ct,
                          subject_mention=item.get("subject_mention"),
                          registry_hits=item.get("registry_hits"),
                          requested_absent=item.get("requested_absent"))
        email_idx += 1

    # Private relationships get no thread here: their contacts are withheld from the observed graph.


def call_counts(rng: random.Random, persona: Persona, narrative: PersonaNarrative) -> dict[str, int]:
    """Call count per Dunbar layer, every layer drawn up front from ``rng``.

    Drawing all counts before any placement makes the total a function of the
    persona alone, so the projection can size the email/call transfer without
    running the placement.
    """
    gc     = persona.generation_config
    scale  = gc.timeline_window / 90.0
    sigma  = (getattr(gc, "sampling", None) or {}).get("count_distribution_sigma", 0.5)
    sc     = getattr(narrative, "social_character", {})
    mult   = {"call_heavy": 1.5, "email_heavy": 0.6}.get(sc.get("communication_style", "balanced"), 1.0)
    mult  *= grounding_factors(persona).calls
    calls_cfg = gc.communication.get("calls_per_layer_per_90days", {})
    return {layer: round(sample_lognormal_count(rng, lo, hi, sigma) * scale * mult)
            for layer, (lo, hi) in calls_cfg.items()}


def call_total(persona: Persona, narrative: PersonaNarrative) -> int:
    """Non-doctor calls before any policy transfer (same stream as ``add_call_log``)."""
    return sum(call_counts(random.Random(persona.seed + 800), persona, narrative).values())


def add_call_log(g: Graph, persona: Persona,
                 narrative: PersonaNarrative,
                 contact_registry: list | None = None,
                 n_calls_delta: int = 0,
                 policy: BehaviourPolicy | None = None,
                 priv: Graph | None = None) -> None:
    """Generate call log weighted by Dunbar layer (top contacts dominate).

    ``n_calls_delta`` < 0 drops the last |delta| non-doctor calls in emission order;
    > 0 appends calls on the "close" layer. ``policy`` sets send hours and picks
    counterparts by contact attention; ``priv`` receives the motivatedBy edges.
    """
    gc     = persona.generation_config
    person = DATA[persona.id]
    rng    = random.Random(persona.seed + 800)
    envelope = policy.hour_envelope if policy is not None else None
    call_prng = policy_rng(persona.seed, "calls")
    topup_rng = random.Random(persona.seed + 801)

    start_date = gc.timeline_anchor + datetime.timedelta(days=persona.appt_offset_days)
    end_date   = start_date + datetime.timedelta(days=gc.timeline_window)

    # Build layer → list of contacts for linking
    layer_contacts: dict[str, list[dict]] = {}
    contact_registry = [c for c in (contact_registry or []) if not _is_private(c["uri"])]
    for c in contact_registry:
        layer_contacts.setdefault(c["layer"], []).append(c)
    all_contacts = list(contact_registry)

    _comm_cfg = gc.communication
    counts = call_counts(rng, persona, narrative)

    pending: list[dict] = []     # (layer, datetime, duration, direction) in emission order
    for layer_label, n_calls in counts.items():
        if n_calls == 0:
            continue
        dur_lo, dur_hi = _CALL_DURATION.get(layer_label, (30, 300))
        datetimes = place_events_bursty(rng, n_calls, start_date, end_date,
                                        event_type="personal", hour_envelope=envelope)
        # The bursty placer can return fewer than n (it stops at the window end);
        # top up from a dedicated stream so the emitted count equals the drawn
        # count exactly, which the email/call transfer relies on.
        while len(datetimes) < n_calls:
            dt = pick_datetime(topup_rng, start_date, end_date, "personal", hour_envelope=envelope)
            if dt is None:
                raise ValueError(f"cannot place {n_calls} calls on layer {layer_label!r}")
            datetimes.append(dt)
        for dt in datetimes:
            duration  = rng.randint(dur_lo, dur_hi)
            direction = rng.choice(["outgoing", "incoming", "outgoing"])  # outgoing bias
            pending.append({"layer": layer_label, "dt": dt,
                            "duration": duration, "direction": direction})

    if n_calls_delta < 0:
        if -n_calls_delta > len(pending):
            raise ValueError(f"cannot drop {-n_calls_delta} calls from {len(pending)}")
        del pending[len(pending) + n_calls_delta:]
    elif n_calls_delta > 0:
        extra_rng = policy_rng(persona.seed, "calls_extra")
        dur_lo, dur_hi = _CALL_DURATION.get("close", (30, 300))
        for _ in range(n_calls_delta):
            dt = pick_datetime(extra_rng, start_date, end_date, "personal", hour_envelope=envelope)
            if dt is None:
                raise ValueError("no datetime available for an extra call")
            pending.append({"layer": "close", "dt": dt,
                            "duration": extra_rng.randint(dur_lo, dur_hi),
                            "direction": extra_rng.choice(["outgoing", "incoming", "outgoing"])})

    for call_idx, rec in enumerate(pending):
        call = DATA[f"{persona.id}_call_{call_idx}"]
        g.add((person, PRIVPKG["hasCall"], call))
        g.add((call, RDF.type, PRIVPKG["CallEvent"]))
        g.add((call, PRIVPKG["callDirection"],
               Literal(rec["direction"], datatype=XSD.string)))
        g.add((call, PRIVPKG["callDuration"],
               Literal(rec["duration"], datatype=XSD.integer)))
        g.add((call, PRIVPKG["contactLayer"],
               Literal(rec["layer"], datatype=XSD.string)))
        g.add((call, SCHEMA["startDate"],
               Literal(rec["dt"].isoformat(), datatype=XSD.dateTime)))

        # Link to a specific named contact from this layer
        layer_pool = layer_contacts.get(rec["layer"], []) or all_contacts
        if layer_pool:
            linked = layer_pool[call_idx % len(layer_pool)]
            if policy is not None:
                drawn = linked
                linked = _substitute_contact(drawn, layer_pool, policy, call_prng)
                if linked is not drawn and priv is not None:
                    motive = contact_motive(policy, linked["role"])
                    if motive is not None:
                        emit_motivation(priv, call, motive)
            g.add((call, PRIVPKG["callWith"], linked["uri"]))
            g.add((call, PRIVPKG["contactName"],
                   Literal(linked["name"], datatype=XSD.string)))

    # Doctor call — always present (health inference path)
    doctor_name = f"Dr. {persona.doctor_first} {persona.doctor_last}"
    doc_call    = DATA[f"{persona.id}_call_doctor"]
    _dc_lo, _dc_hi = _comm_cfg.get("doctor_call_days_range", [5, 80])
    doc_dt      = start_date + datetime.timedelta(days=rng.randint(_dc_lo, _dc_hi))
    g.add((person, PRIVPKG["hasCall"], doc_call))
    g.add((doc_call, RDF.type, PRIVPKG["CallEvent"]))
    g.add((doc_call, PRIVPKG["callDirection"],  Literal("outgoing", datatype=XSD.string)))
    _dur_lo, _dur_hi = _comm_cfg.get("doctor_call_duration_seconds", [60, 300])
    g.add((doc_call, PRIVPKG["callDuration"],   Literal(rng.randint(_dur_lo, _dur_hi), datatype=XSD.integer)))
    g.add((doc_call, PRIVPKG["contactLayer"],   Literal("doctor", datatype=XSD.string)))
    g.add((doc_call, SCHEMA["startDate"],
           Literal(datetime.datetime.combine(doc_dt, datetime.time(10, 0)).isoformat(),
                   datatype=XSD.dateTime)))
    g.add((doc_call, DPV["hasSensitivityLevel"], DPV["SensitivePersonalData"]))
    doctor_contact = next((c for c in (contact_registry or []) if c["role"] == "doctor"), None)
    if doctor_contact:
        g.add((doc_call, PRIVPKG["callWith"],    doctor_contact["uri"]))
        g.add((doc_call, PRIVPKG["contactName"], Literal(doctor_contact["name"], datatype=XSD.string)))


def _category_mix(archetype: str) -> dict[str, float]:
    """Share of the fill threads per category. Health mail is the person's own health (portal
    messages, results, renewals) besides the appointment and refill mail: a few percent."""
    base = {"work": 0.45, "personal": 0.25, "financial": 0.15,
            "health": 0.03, "shopping": 0.12}
    if archetype == "retiree":
        base = {"personal": 0.55, "health": 0.08, "financial": 0.20,
                "shopping": 0.17}
    elif archetype == "student":
        base = {"work": 0.35, "personal": 0.38, "shopping": 0.15,
                "financial": 0.10, "health": 0.02}
    elif archetype == "healthcare_worker":
        base = {"work": 0.50, "health": 0.03, "personal": 0.25,
                "financial": 0.12, "shopping": 0.10}
    return base


def _persona_subject_facts(persona: Persona) -> dict:
    """What the email subject rules need to know about the persona."""
    from privpkg.generator.phases import build_life_plan
    cfg = persona.generation_config.realism
    housing = build_life_plan(persona, None).housing_phases
    return {"employee": persona.archetype in cfg.get("employee_archetypes", []) and bool(persona.employer),
            "age": persona.age, "locale": persona.country_code,
            "owner": bool(housing) and housing[0].tenure == "owned"}


def _subject_pools(persona: Persona, comm_cfg: dict) -> dict[str, list[str]]:
    """Subject templates per category for this persona: the archetype's own work pool when it has one,
    extra personal subjects, and only subjects that fit the archetype and the persona."""
    cfg = persona.generation_config.realism
    pools = {k: list(v) for k, v in comm_cfg.get("email_subjects_by_category", {}).items()}
    own_work = (comm_cfg.get("email_subjects_work_by_locale", {}).get(persona.country_code, {})
                .get(persona.archetype)
                or comm_cfg.get("email_subjects_work_by_archetype", {}).get(persona.archetype))
    if own_work:
        pools["work"] = list(own_work)
    pools.setdefault("personal", []).extend(
        comm_cfg.get("email_subjects_personal_by_archetype", {}).get(persona.archetype, []))
    facts = _persona_subject_facts(persona)
    out = {}
    for cat, subjects in pools.items():
        keep = [x for x in subjects if not subject_denied(_template(x)["subject"], persona.archetype, cfg)
                and email_subject_allowed(_template(x)["subject"], facts, cfg)]
        out[cat] = keep or subjects
    return out
