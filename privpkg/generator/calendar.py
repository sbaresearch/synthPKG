"""Generate calendar events from persona + narrative.

Calibration:
- Meeting volume: Microsoft Work Trend Index 2022 shows remote workers average
  ~250% more meeting time than pre-COVID; hybrid workers ~170%.
  Total meeting counts updated accordingly vs Karsai et al. 2011 (which predates
  widespread video conferencing).
- Meeting mode (virtual vs in-person): derived from work_mode.
  Remote: ~90% virtual (Microsoft 365 Teams data 2023).
  Hybrid: ~55% virtual (Gallup 2023 workplace survey).
  Onsite: ~20% virtual (video calls for external stakeholders).
- Retirees and students retain personal-schedule patterns with lower meeting density.

Entity links: every event is emitted as (event, schema:attendee, person) —
schema.org direction — plus a person → synthpkg:hasEvent convenience link.
Work meetings pick their participating contact FIRST, then link it via
schema:attendee + synthpkg:involvesEntity; a configurable fraction of ad-hoc
work meetings additionally seed the contact's first name into the title
(deterministic gold mention, written to benchmark_annotations only).
A golden-ratio gate driven by the grounding ``group_share`` factor (1.0 = always,
no extra rng draw) decides which rule-mode work meetings keep the drawn contact.
"""
from __future__ import annotations

import datetime
import random
import re
from typing import Mapping, Sequence
from rdflib import Graph, Literal, RDF, XSD

from privpkg.namespaces import DATA, SCHEMA, PRIVPKG
from privpkg.generator.personas import Persona
from privpkg.generator.narrative import PersonaNarrative
from privpkg.generator.grounding import grounding_factors
from privpkg.generator.policy import (
    assign_slots, emit_motivation, policy_rng, substitute, weight)
from privpkg.generator.places import PlaceRef, place_of_type
from privpkg.calendar_rules import is_blocked, is_workday, overlaps
from privpkg.generator.realism import meeting_slots
from privpkg.generator.temporal import pick_datetime, place_events_bursty, sample_lognormal_count
from privpkg.generator.mentions import (
    AMBIGUOUS, emit_mention, first_name, match_mentions,
)

PERSONAL_ROLE_WORDS: dict[str, tuple[str, ...]] = {
    "daughter": ("child",), "son": ("child",), "kids": ("child",),
    "children": ("child",), "grandchildren": ("child",),
    "partner": ("partner", "spouse"), "wife": ("spouse", "partner"),
    "husband": ("spouse", "partner"),
    "mum": ("parent",), "mom": ("parent",), "mother": ("parent",),
    "dad": ("parent",), "father": ("parent",), "parents": ("parent",),
    "sister": ("sibling",), "brother": ("sibling",), "cousin": ("cousin",),
    "friend": ("friend",), "friends": ("friend",), "neighbour": ("neighbour",),
    "family": ("partner", "spouse", "sibling", "parent", "child", "cousin", "family"),
}

_PERSONAL_ROLES = frozenset({
    "partner", "spouse", "sibling", "parent", "child", "cousin", "family",
    "friend", "neighbour", "gym partner", "travel companion",
})

VIRTUAL_WORDS = ("call", "video", "online", "webinar", "zoom", "teams")


def recurring_series(persona: Persona) -> list[dict]:
    """The persona's recurring work series: the first matching occupation rule
    (``calendar.recurring_meetings_by_occupation``: pattern on the job title, optional archetype and
    locale), else the archetype's series."""
    cal = persona.generation_config.calendar
    for rule in cal.get("recurring_meetings_by_occupation", []):
        if (re.search(rule["pattern"], persona.job_title or "")
                and rule.get("archetype", persona.archetype) == persona.archetype
                and persona.country_code in rule.get("locales", [persona.country_code])):
            return list(rule["series"])
    return list(cal.get("recurring_meetings", {}).get(persona.archetype, []))


def personal_pool(registry) -> list[Mapping]:
    """Registry contacts who can attend a personal event (never private-relationship ones)."""
    return [c for c in (registry or [])
            if c["role"] in _PERSONAL_ROLES and "_contact_private_" not in str(c["uri"])]


def resolve_personal_attendee(title: str, pool: Sequence[Mapping], k: int) -> Mapping | None:
    """Contact whose role matches a role word in the title, else round robin. No rng."""
    if not pool:
        return None
    low = title.lower()
    for word, roles in PERSONAL_ROLE_WORDS.items():
        if re.search(rf"\b{re.escape(word)}\b", low):
            for c in pool:
                if c["role"] in roles:
                    return c
    return pool[k % len(pool)]


def add_work_calendar(
    g: Graph,
    persona: Persona,
    narrative: PersonaNarrative,
    holidays: frozenset | None = None,
    blocked_ranges: list | None = None,
    contact_registry: list | None = None,
    ann_graph: Graph | None = None,
    project_uri=None,
    project_name: str | None = None,
    busy: Sequence[tuple[datetime.datetime, datetime.datetime]] = (),
    places: Sequence[PlaceRef] = (),
    policy=None,
    priv: Graph | None = None,
) -> None:
    """
    Generate calendar events for the persona.

    - Skips public holidays and travel periods (holidays + blocked_ranges)
    - Generates recurring meeting series from generation.yaml config
    - Links work meetings to registry contacts (attendee + involvesEntity),
      recurring series keep the SAME contact across all occurrences
    - ``busy`` (e.g. medical appointments) plus every emitted in-person event
      form a running ``occupied`` list: an in-person recurring occurrence that
      overlaps it is skipped; an in-person ad-hoc meeting is shifted +15 min
      (max 8, no rng draw) and skipped if still overlapping. Virtual events
      neither occupy nor get blocked.
    - ``policy`` (optional): recurring calendar intents replace the title,
      category, place and attendee of personal ad-hoc slots (counts, dates and
      durations unchanged; ``priv`` receives ``synthpkg:motivatedBy``); the
      channel mix shifts the work virtual probability.
    - Seeds ~calendar.title_mention_prob of ad-hoc work meeting titles with the
      linked contact's first name and emits the gold Mention into ann_graph
    """
    gc     = persona.generation_config
    cal    = gc.calendar
    person = DATA[persona.id]
    rng    = random.Random(persona.seed + 200)

    start_date = gc.timeline_anchor + datetime.timedelta(days=persona.appt_offset_days)
    end_date   = start_date + datetime.timedelta(days=gc.timeline_window)

    gf = grounding_factors(persona)
    virtual_prob = cal["virtual_prob_by_work_mode"].get(persona.work_mode, 0.40)
    virtual_prob = min(0.95, max(0.05, virtual_prob + gf.virtual_shift))
    platforms    = cal.get("virtual_platforms", ["Zoom", "MS Teams", "Google Meet", "Webex"])
    dur_vals     = cal["meeting_duration_minutes"]["values"]
    dur_weights  = cal["meeting_duration_minutes"]["weights"]
    mention_prob = cal.get("title_mention_prob", 0.3)

    event_type = "work" if persona.archetype != "retiree" else "personal"
    event_idx  = 0   # global counter for unique IDs
    occupied   = list(busy)   # in-person intervals: busy + emitted so far

    # Work-layer contacts eligible to appear in meetings (same pool the
    # communication domain draws work senders from).
    from privpkg.generator.contacts import role_kind
    work_pool = [c for c in (contact_registry or [])
                 if role_kind(c["role"]) == "work" and c["layer"] in ("friend", "acquaintance")]
    in_person_only = re.compile(gc.realism.get("in_person_meeting_pattern", "$^"))
    personal_contacts = personal_pool(contact_registry)
    personal_k = 0   # counts personal events
    registry_by_uri = {str(c["uri"]): c for c in (contact_registry or [])}
    workplace = place_of_type(places, "workplace")

    def _emit_event(eid, title: str, dt: datetime.datetime,
                    end: datetime.datetime, category: str,
                    is_virt: bool, recurring: bool, contact: dict | None) -> None:
        g.add((eid, SCHEMA["attendee"], person))
        g.add((person, PRIVPKG["hasEvent"], eid))
        g.add((eid, RDF.type, SCHEMA["Event"]))
        g.add((eid, SCHEMA["name"],      Literal(title, lang="en")))
        g.add((eid, SCHEMA["startDate"], Literal(dt.isoformat(),  datatype=XSD.dateTime)))
        g.add((eid, SCHEMA["endDate"],   Literal(end.isoformat(), datatype=XSD.dateTime)))
        g.add((eid, PRIVPKG["eventCategory"],  Literal(category, datatype=XSD.string)))
        g.add((eid, PRIVPKG["meetingMode"],    Literal("virtual" if is_virt else "in_person", datatype=XSD.string)))
        if not is_virt:
            occupied.append((dt, end))
            if workplace is not None and category == "work":
                g.add((eid, SCHEMA["location"], workplace.iri))
        g.add((eid, PRIVPKG["isRecurring"],    Literal(recurring, datatype=XSD.boolean)))
        if contact:
            g.add((eid, SCHEMA["attendee"], contact["uri"]))
            g.add((eid, SCHEMA["organizer"], contact["uri"]))
            g.add((eid, PRIVPKG["involvesEntity"], contact["uri"]))
        if project_uri and project_name and project_name in title:
            g.add((eid, PRIVPKG["involvesEntity"], project_uri))
            if ann_graph is not None:
                # idx 9 avoids colliding with contact-mention indices 0..n
                emit_mention(ann_graph, eid, SCHEMA["name"], project_uri,
                             project_name, "deterministic", 9)

    # ── 1. Recurring meeting series ──────────────────────────────────────────
    series = recurring_series(persona)

    for rec in series:
        title         = rec["title"]
        frequency     = rec.get("frequency", "weekly")
        hour          = rec.get("hour", 9)
        duration_min  = rec.get("duration_min", 60)
        is_virt       = rng.random() < virtual_prob and not in_person_only.search(title)
        if is_virt:
            platform = rng.choice(platforms)
            title    = f"{title} ({platform})"

        # A series has a stable counterpart: the SAME contact on every occurrence (the draw is made for a
        # personal series too, so the stream does not move; a school run has no colleague).
        series_contact = rng.choice(work_pool) if work_pool else None
        category = rec.get("category", "work")
        if category != "work":
            series_contact = None

        if frequency in ("weekly", "biweekly"):
            dow   = rec["day_of_week"]
            step  = 7 if frequency == "weekly" else 14
            # Find the first occurrence on or after start_date
            delta = (dow - start_date.weekday()) % 7
            cur   = start_date + datetime.timedelta(days=delta)
            while cur <= end_date:
                # Skip holidays and travel periods
                if (holidays and cur in holidays) or (
                        is_blocked(cur, blocked_ranges)):
                    cur += datetime.timedelta(days=step)
                    continue
                dt  = datetime.datetime.combine(cur, datetime.time(hour, 0))
                end = dt + datetime.timedelta(minutes=duration_min)
                if not is_virt and overlaps(occupied, dt, end):
                    cur += datetime.timedelta(days=step)
                    continue
                eid = DATA[f"{persona.id}_event_rec_{event_idx}"]
                _emit_event(eid, title, dt, end, category, is_virt, True, series_contact)
                event_idx += 1
                cur += datetime.timedelta(days=step)

        elif frequency == "monthly":
            dom = rec.get("day_of_month", 1)
            cur_month_start = datetime.date(start_date.year, start_date.month, 1)
            while cur_month_start <= end_date:
                try:
                    cur = datetime.date(cur_month_start.year, cur_month_start.month, dom)
                except ValueError:
                    import calendar as _cal
                    last = _cal.monthrange(cur_month_start.year, cur_month_start.month)[1]
                    cur  = datetime.date(cur_month_start.year, cur_month_start.month, last)

                # Work series roll forward to the next workday (Sat/Sun/holiday)
                while not is_workday(persona.country_code, cur):
                    cur += datetime.timedelta(days=1)

                if start_date <= cur <= end_date:
                    if not ((holidays and cur in holidays) or (
                            is_blocked(cur, blocked_ranges))):
                        dt  = datetime.datetime.combine(cur, datetime.time(hour, 0))
                        end = dt + datetime.timedelta(minutes=duration_min)
                        if is_virt or not overlaps(occupied, dt, end):
                            eid = DATA[f"{persona.id}_event_rec_{event_idx}"]
                            _emit_event(eid, title, dt, end, category, is_virt, True, series_contact)
                            event_idx += 1

                # Advance to next month
                if cur_month_start.month == 12:
                    cur_month_start = datetime.date(cur_month_start.year + 1, 1, 1)
                else:
                    cur_month_start = datetime.date(cur_month_start.year, cur_month_start.month + 1, 1)

    # ── 2. Bursty ad-hoc meetings ────────────────────────────────────────────
    _sigma     = (getattr(gc, "sampling", None) or {}).get("count_distribution_sigma", 0.5)
    lo, hi     = cal["meeting_count_90days"].get(persona.archetype, [15, 35])
    # Volume knob on its own RNG: the calendar stream's position depends on the
    # contact pool (series-contact draws), so drawing the count from it re-rolled
    # the total whenever contact layers changed (b486c2e: 77 -> 42 meetings).
    n_meetings = sample_lognormal_count(random.Random(persona.seed + 202), lo, hi, _sigma)
    work_k = 0   # index of the work meeting that draws a contact (group-share gate)

    envelope = policy.hour_envelope if policy is not None else None
    # meetings the archetype never has (a solo founder's stand-up, a driver's 1:1) are left out
    deny = [x.lower() for x in gc.realism.get("meeting_denylist", {}).get(persona.archetype, [])]
    meeting_pool = [m for m in (narrative.meetings or []) if not any(d in m["title"].lower() for d in deny)] \
        or [{"title": "Team Meeting", "category": "work"}]

    datetimes = place_events_bursty(
        rng, n_meetings, start_date, end_date,
        event_type=event_type,
        holidays=holidays,
        blocked_ranges=blocked_ranges,
        hour_envelope=envelope,
    )

    # Work meetings only on workdays: resample non-workday placements, then drop.
    if event_type == "work":
        kept = []
        for dt in datetimes:
            for _try in range(50):
                if is_workday(persona.country_code, dt.date()):
                    kept.append(dt)
                    break
                dt = pick_datetime(rng, start_date, end_date, event_type,
                                   holidays=holidays, blocked_ranges=blocked_ranges,
                                   hour_envelope=envelope)
                if dt is None:   # no free day in the window: drop the item
                    break
        datetimes = sorted(kept)

    # Realism: work_personality adjustments
    wp = getattr(narrative, 'work_personality', {})
    peak_months = set(wp.get("peak_months", []))
    after_hours = wp.get("after_hours_work", False)
    meet_pref   = wp.get("meeting_preference", "balanced")

    if peak_months:
        extra     = [dt for dt in datetimes if dt.month in peak_months and rng.random() < 0.40]
        datetimes = sorted(datetimes + extra)[:int(hi * 1.5)]

    if after_hours:
        _ah_freq = cal.get("after_hours_work_frequency", 5)
        _ah_lo, _ah_hi = cal.get("after_hours_hour_range", [18, 21])
        datetimes = [dt.replace(hour=rng.randint(_ah_lo, _ah_hi)) if i % _ah_freq == 0 else dt
                     for i, dt in enumerate(datetimes)]

    _wfl = cal.get("duration_weights_few_long",   [2, 4, 8, 15, 20])
    _wms = cal.get("duration_weights_many_short",  [20, 15, 8, 4, 2])
    if meet_pref == "few_long":
        dur_weights = _wfl[:len(dur_vals)]
    elif meet_pref == "many_short":
        dur_weights = _wms[:len(dur_vals)]

    # one pool title per slot, each title at most its yearly cap (no cloned one-off meetings)
    slots = meeting_slots(meeting_pool, len(datetimes), gc.realism, gc.timeline_window / 365.0)

    active = policy is not None and policy.enabled
    virtual_prob_adhoc = virtual_prob
    slot_intent: dict[int, object] = {}
    if active:
        virtual_prob_adhoc = min(0.95, max(0.05, virtual_prob
                                           / weight(policy.channel_mix, "in_person")))
        personal_idx = [i for i in range(len(datetimes))
                        if slots[i] is not None and (event_type != "work"
                                                     or slots[i].get("category", "work") != "work")]
        # an intent whose event the archetype never has (a tradesperson's focus block) stays unrealised
        intents = [it for it in policy.recurring_intents if it.domain == "calendar"
                   and not any(d in (it.event_title or "").lower() for d in deny)]
        weeks = gc.timeline_window / 7
        for i, it in zip(personal_idx, assign_slots(
                len(personal_idx), intents, weeks, policy.decision.adherence)):
            if it is not None:
                slot_intent[i] = it
    prng = policy_rng(persona.seed, "calendar") if active else None
    intent_k = 0   # counts intent slots (companion gate)

    for i, dt in enumerate(datetimes):
        meeting      = slots[i]
        if meeting is None:
            continue
        category     = meeting.get("category", "work")
        # Non-working archetypes (event_type "personal") never get work events,
        # even when the LLM labels one "work"; relabel before any work-only draw.
        if event_type != "work" and category == "work":
            category = "personal"
        duration_min = rng.choices(dur_vals, weights=dur_weights, k=1)[0]
        end          = dt + datetime.timedelta(minutes=duration_min)
        is_virt      = rng.random() < virtual_prob_adhoc and not in_person_only.search(meeting["title"])

        eid   = DATA[f"{persona.id}_event_meeting_{event_idx}"]
        title = meeting["title"]

        # If the (LLM-authored) title already names a registry contact, THAT
        # contact is the participant — registry-match gold. Rule-mode template
        # titles contain no registry names, so this is a no-op there.
        title_hits = [h for h in match_mentions(title, contact_registry or [])
                      if h[0] is not AMBIGUOUS]

        # Otherwise choose the participating contact FIRST; title and link
        # stay coupled either way.
        contact = None
        mention_surface = None
        if title_hits and str(title_hits[0][0]) in registry_by_uri:
            contact = registry_by_uri[str(title_hits[0][0])]
        elif work_pool and category == "work":
            contact = work_pool[rng.randrange(len(work_pool))]
            # Rule-mode mention seeding: append the contact's first name.
            seeded = rng.random() < mention_prob
            # Group share: golden-ratio sequence, deterministic, no extra draw.
            grouped = ((work_k * 0.6180339887) % 1.0) < gf.group_share
            work_k += 1
            if not grouped:
                contact = None
            elif seeded:
                mention_surface = first_name(contact["name"])
                title = f"{title} with {mention_surface}"

        personal_contact = None
        if category != "work" and not title_hits:
            personal_contact = resolve_personal_attendee(title, personal_contacts, personal_k)
            personal_k += 1

        intent = slot_intent.get(i)
        if intent is not None:
            if category == "work":
                raise ValueError(f"calendar intent {intent.key} assigned to a work slot")
            title, category, title_hits, mention_surface = intent.event_title, "personal", [], None
            contact = None
            solo = re.search(gc.realism.get("solo_event_pattern", "$^"), title)   # time alone has no attendee
            personal_contact = None if solo else resolve_personal_attendee(title, personal_contacts, intent_k)
            if intent.with_role and personal_contacts and not solo and (
                    (intent_k * 0.6180339887) % 1.0) < policy.decision.companion_share:
                drawn = next((c for c in personal_contacts if c["role"] == intent.with_role),
                             personal_contacts[intent_k % len(personal_contacts)])
                personal_contact = substitute(
                    drawn, personal_contacts,
                    lambda c: weight(policy.contact_attention, c["role"]), prng)
            intent_k += 1

        if category != "work":
            # Personal events are in person unless the title itself says otherwise.
            is_virt = intent is None and any(w in title.lower() for w in VIRTUAL_WORDS)
        elif is_virt:
            platform = rng.choice(platforms)
            title    = f"{title} ({platform})"

        if not is_virt:
            # All draws above are kept even for a meeting that ends up skipped.
            _skip = False
            for _shift in range(8):
                if not overlaps(occupied, dt, end):
                    break
                dt  += datetime.timedelta(minutes=15)
                end += datetime.timedelta(minutes=15)
                if dt.hour >= 22 or end.date() != dt.date():
                    _skip = True      # never push a meeting into the night
                    break
            else:
                _skip = overlaps(occupied, dt, end)
            if _skip:
                continue

        _emit_event(eid, title, dt, end, category, is_virt, False, contact)
        if intent is not None:
            place = place_of_type(places, intent.place_type) if intent.place_type else None
            if place is not None:
                g.add((eid, SCHEMA["location"], place.iri))
            if priv is not None:
                emit_motivation(priv, eid, intent.source_iri)
        if personal_contact is not None:
            g.add((eid, SCHEMA["attendee"], personal_contact["uri"]))
            g.add((eid, PRIVPKG["involvesEntity"], personal_contact["uri"]))

        if ann_graph is not None:
            midx = 0
            if mention_surface:
                emit_mention(ann_graph, eid, SCHEMA["name"], contact["uri"],
                             mention_surface, "deterministic", midx)
                midx += 1
            for uri, surface in title_hits:
                emit_mention(ann_graph, eid, SCHEMA["name"], uri, surface,
                             "registry-match", midx)
                if str(uri) in registry_by_uri:
                    g.add((eid, PRIVPKG["involvesEntity"], uri))
                midx += 1

        event_idx += 1
