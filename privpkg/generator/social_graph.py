"""Wire cross-persona social links after all individual personas are generated.

Connection types detected and the observable signals each produces:

  colleague         (same employer string)
    → co-meeting attendees on existing work events
    → work email threads referencing the other persona by name
    → co-location visits at shared venues (office café, meeting room)
    → shared meal transaction (same restaurant, same day)
    → call log entries between the two persons
    → mutual shared contact injected into both contact networks

  academic_peers    (both academic_researcher)
    → conference co-attendance (same city + same event title in both calendars)
    → co-authorship triple on one of each persona's documents
    → shared academic contact (e.g. programme committee colleague)

  neighbors         (same city)
    → co-location at public venues (park, gym, supermarket)
    → mutual neighborhood contact

  healthcare_colleagues (both healthcare_worker, same city)
    → clinical-rounds co-meeting
    → shared hospital location visit

All observable triples land in observed_pkg.
Annotation links (schema:knows, owl:sameAs) land in benchmark_annotations.
New triples carry synthpkg:crossPersonaLink True so evaluation queries can find them.
"""
from __future__ import annotations

import datetime
import hashlib
import random
from typing import Optional

from faker import Faker
from rdflib import ConjunctiveGraph, Graph, URIRef, Literal, RDF, XSD, OWL
from rdflib.namespace import FOAF

from privpkg.namespaces import NAMED_GRAPHS, SCHEMA, PRIVPKG, DPV, persona_key, persona_namespace
from privpkg.generator.personas import Persona

# ---------------------------------------------------------------------------
# Tuneable parameters (override by passing config= kwarg to wire_social_graph)
# ---------------------------------------------------------------------------

_DEFAULTS: dict = {
    # colleague
    "colleague_meeting_count":     3,    # work meetings where both appear as attendees
    "colleague_email_count":       4,    # extra email threads naming the other persona
    "colleague_colocation_count":  2,    # co-location visits at shared venue
    "colleague_meal_count":        1,    # shared meal transaction (same merchant+date)
    "colleague_call_count":        2,    # cross-persona call log entries
    "mutual_contact_prob":         0.60, # chance of a shared mutual acquaintance

    # academic_peers
    "academic_conference_prob":    0.70, # chance of sharing a conference destination
    "academic_coauthor_prob":      0.80, # chance of co-authorship signal

    # neighbors (same city, not already colleagues)
    "neighbor_colocation_count":   2,    # co-location at public venues
    "neighbor_contact_prob":       0.40, # chance of mutual neighborhood contact

    # healthcare colleagues
    "healthcare_meeting_count":    2,    # clinical rounds / staff meeting co-attendance
    "healthcare_colocation_count": 1,    # shared hospital corridor / lounge visit
}

# Shared venue pools by connection type
_VENUES: dict[str, list[tuple[str, str]]] = {
    "colleague": [
        ("Office Cafeteria",          "cafeteria"),
        ("Building Coffee Corner",    "cafe"),
        ("Nearby Lunch Spot",         "restaurant"),
        ("Co-working Space Lounge",   "lounge"),
    ],
    "healthcare": [
        ("Hospital Staff Lounge",     "lounge"),
        ("Clinical Department Level 2", "corridor"),
        ("Hospital Cafeteria",        "cafeteria"),
    ],
    "neighbor": [
        ("City Park",                 "park"),
        ("Local Supermarket",         "supermarket"),
        ("Neighbourhood Gym",         "gym"),
        ("Community Library",         "library"),
        ("Saturday Farmers Market",   "market"),
    ],
}

_SHARED_RESTAURANTS: list[str] = [
    "The Green Fork",
    "Piazza Centrale",
    "Noodle House",
    "Café de Flore",
    "The Cornerstone Bistro",
]


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

# Cross-persona nodes belong to the persona whose id starts their key ("<a.id>_xconf_<b.id>" is a's):
# each persona's IRIs stay in its own namespace (see privpkg.namespaces). Set by wire_social_graph.
_NAMESPACES: dict = {}


def _D(key: str) -> URIRef:
    owner = max((pid for pid in _NAMESPACES if key == pid or key.startswith(pid + "_")), key=len, default=None)
    if owner is None:
        raise ValueError(f"social graph: no persona owns the node key {key!r}")
    return _NAMESPACES[owner][key]


def wire_social_graph(cg: ConjunctiveGraph, personas: list[Persona],
                      config: dict | None = None) -> None:
    """Add cross-persona observable signals and annotation links.

    Detects four connection types (colleague / academic_peers / neighbors /
    healthcare_colleagues), generates realistic observable triples for each, and
    records schema:knows + owl:sameAs links in benchmark_annotations.
    """
    if len(personas) < 2:
        return
    _NAMESPACES.clear()
    _NAMESPACES.update({p.id: persona_namespace(persona_key(p.country_code, p.archetype)) for p in personas})

    cfg = {**_DEFAULTS, **(config or {})}
    op  = cg.get_context(NAMED_GRAPHS["observed_pkg"])
    ba  = cg.get_context(NAMED_GRAPHS["benchmark_annotations"])

    pairs = _detect_pairs(personas)

    for pair in pairs:
        a: Persona = pair["a"]
        b: Persona = pair["b"]
        types: set = pair["types"]
        # Stable across processes (str hash() is salted); Faker() ignores a seed keyword.
        seed = int.from_bytes(hashlib.sha256(f"{a.id}|{b.id}".encode()).digest()[:4], "big")
        rng  = random.Random(seed)
        fake = Faker()
        fake.seed_instance(seed)

        # Annotation: both personas know each other
        ba.add((_D(a.id), SCHEMA["knows"], _D(b.id)))
        ba.add((_D(b.id), SCHEMA["knows"], _D(a.id)))

        # Compute overlapping timeline window
        overlap = _timeline_overlap(a, b)
        if overlap is None:
            continue

        if "colleague" in types:
            _add_colleague_signals(op, ba, a, b, rng, fake, cfg, overlap)

        if "academic_peers" in types:
            _add_academic_signals(op, ba, a, b, rng, cfg, overlap)

        if "healthcare_colleagues" in types:
            _add_healthcare_signals(op, ba, a, b, rng, cfg, overlap)

        if "neighbors" in types and "colleague" not in types:
            _add_neighbor_signals(op, ba, a, b, rng, fake, cfg, overlap)

        # Always: cross-contact owl:sameAs for any contacts with matching names
        _link_shared_contacts(op, ba, a.id, b.id)


# ---------------------------------------------------------------------------
# Connection-type detection
# ---------------------------------------------------------------------------

def _detect_pairs(personas: list[Persona]) -> list[dict]:
    pairs = []
    for i in range(len(personas)):
        for j in range(i + 1, len(personas)):
            a, b = personas[i], personas[j]
            types: set[str] = set()

            if a.employer and b.employer and a.employer == b.employer:
                types.add("colleague")

            if (a.archetype == "academic_researcher"
                    and b.archetype == "academic_researcher"):
                types.add("academic_peers")

            if a.city and b.city and a.city == b.city:
                types.add("neighbors")
                if (a.archetype == "healthcare_worker"
                        and b.archetype == "healthcare_worker"):
                    types.add("healthcare_colleagues")

            if types:
                pairs.append({"a": a, "b": b, "types": types})
    return pairs


def _timeline_overlap(a: Persona, b: Persona
                      ) -> Optional[tuple[datetime.date, datetime.date]]:
    a_start = (a.generation_config.timeline_anchor
               + datetime.timedelta(days=a.appt_offset_days))
    a_end   = a_start + datetime.timedelta(days=a.generation_config.timeline_window)
    b_start = (b.generation_config.timeline_anchor
               + datetime.timedelta(days=b.appt_offset_days))
    b_end   = b_start + datetime.timedelta(days=b.generation_config.timeline_window)
    start   = max(a_start, b_start)
    end     = min(a_end,   b_end)
    if start >= end:
        return None
    return start, end


def _rand_date(rng: random.Random, start: datetime.date,
               end: datetime.date) -> datetime.date:
    delta = (end - start).days
    return start + datetime.timedelta(days=rng.randint(0, max(0, delta - 1)))


# ---------------------------------------------------------------------------
# Colleague signals
# ---------------------------------------------------------------------------

def _add_colleague_signals(op: Graph, ba: Graph,
                            a: Persona, b: Persona,
                            rng: random.Random, fake: Faker,
                            cfg: dict,
                            overlap: tuple[datetime.date, datetime.date]) -> None:
    start, end = overlap
    a_uri = _D(a.id)
    b_uri = _D(b.id)
    b_name = b.name or b.id
    a_name = a.name or a.id

    # 1. Co-meeting attendees: add B to some of A's work meetings, and vice versa
    _add_co_meeting_attendees(op, ba, a_uri, b_uri, rng,
                               cfg["colleague_meeting_count"])
    _add_co_meeting_attendees(op, ba, b_uri, a_uri, rng,
                               cfg["colleague_meeting_count"])

    # 2. Work email threads referencing the other persona by name
    currency_a = a.locale_config.currency if a.locale_config else "EUR"
    currency_b = b.locale_config.currency if b.locale_config else "EUR"
    for k in range(cfg["colleague_email_count"]):
        date = _rand_date(rng, start, end)
        _add_cross_email(op, a_uri, b_uri, b_name,
                         f"{a.id}_xemail_{b.id}_{k}", date, rng, ba=ba)
    for k in range(cfg["colleague_email_count"]):
        date = _rand_date(rng, start, end)
        _add_cross_email(op, b_uri, a_uri, a_name,
                         f"{b.id}_xemail_{a.id}_{k}", date, rng, ba=ba)

    # 3. Co-location visits at shared workplace-adjacent venue
    venues = rng.sample(_VENUES["colleague"], min(cfg["colleague_colocation_count"],
                                                   len(_VENUES["colleague"])))
    for k, (venue_name, venue_type) in enumerate(venues):
        visit_date = _rand_date(rng, start, end)
        _add_colocation_visit(op, ba, a_uri, b_uri,
                               f"{a.id}_xvisit_{b.id}_{k}",
                               f"{b.id}_xvisit_{a.id}_{k}",
                               venue_name, venue_type, visit_date)

    # 4. Shared meal transaction (same restaurant, same day)
    restaurant = rng.choice(_SHARED_RESTAURANTS)
    meal_date  = _rand_date(rng, start, end)
    currency   = a.locale_config.currency if a.locale_config else "EUR"
    meal_amount = round(rng.uniform(12.0, 35.0), 2)
    for k in range(cfg["colleague_meal_count"]):
        _add_shared_transaction(op, ba, a_uri, b_uri,
                                 f"{a.id}_xmeal_{b.id}_{k}",
                                 f"{b.id}_xmeal_{a.id}_{k}",
                                 restaurant, "dining", meal_amount, currency,
                                 meal_date)

    # 5. Call log entries between the two persons
    for k in range(cfg["colleague_call_count"]):
        call_dt = datetime.datetime.combine(
            _rand_date(rng, start, end),
            datetime.time(rng.randint(8, 17), rng.choice([0, 15, 30, 45]))
        )
        _add_cross_call(op, ba, a_uri, b_uri, b_name,
                         f"{a.id}_xcall_{b.id}_{k}", call_dt, rng)
    for k in range(cfg["colleague_call_count"]):
        call_dt = datetime.datetime.combine(
            _rand_date(rng, start, end),
            datetime.time(rng.randint(8, 17), rng.choice([0, 15, 30, 45]))
        )
        _add_cross_call(op, ba, b_uri, a_uri, a_name,
                         f"{b.id}_xcall_{a.id}_{k}", call_dt, rng)

    # 6. Mutual shared contact (common acquaintance)
    if rng.random() < cfg["mutual_contact_prob"]:
        mutual_name = fake.name()
        _add_mutual_contact(op, ba, a_uri, b_uri,
                             f"{a.id}_mutual_{b.id}_0",
                             f"{b.id}_mutual_{a.id}_0",
                             mutual_name, role="colleague")


# ---------------------------------------------------------------------------
# Academic-peer signals
# ---------------------------------------------------------------------------

def _add_academic_signals(op: Graph, ba: Graph,
                           a: Persona, b: Persona,
                           rng: random.Random,
                           cfg: dict,
                           overlap: tuple[datetime.date, datetime.date]) -> None:
    start, end = overlap
    a_uri = _D(a.id)
    b_uri = _D(b.id)
    b_name = b.name or b.id
    a_name = a.name or a.id

    # Find a conference trip from A and add matching event in B's calendar
    if rng.random() < cfg["academic_conference_prob"]:
        conf_dest = _find_conference_destination(op, a_uri)
        if conf_dest:
            # Add conference calendar event to B (same city, same approximate time)
            conf_date = _rand_date(rng, start, end)
            conf_evt  = _D(f"{b.id}_xconf_{a.id}")
            op.add((conf_evt, SCHEMA["attendee"], b_uri))
            op.add((b_uri, PRIVPKG["hasEvent"], conf_evt))
            op.add((conf_evt, RDF.type, SCHEMA["Event"]))
            op.add((conf_evt, SCHEMA["name"],
                    Literal(f"Conference – {conf_dest}", lang="en")))
            op.add((conf_evt, SCHEMA["startDate"],
                    Literal(f"{conf_date.isoformat()}T09:00:00",
                            datatype=XSD.dateTime)))
            op.add((conf_evt, PRIVPKG["eventCategory"],
                    Literal("conference", datatype=XSD.string)))
            op.add((conf_evt, PRIVPKG["crossPersonaLink"],
                    Literal(True, datatype=XSD.boolean)))
            # Symmetric: add to A's calendar too if A doesn't already have it
            conf_evt_a = _D(f"{a.id}_xconf_{b.id}")
            op.add((conf_evt_a, SCHEMA["attendee"], a_uri))
            op.add((a_uri, PRIVPKG["hasEvent"], conf_evt_a))
            op.add((conf_evt_a, RDF.type, SCHEMA["Event"]))
            op.add((conf_evt_a, SCHEMA["name"],
                    Literal(f"Conference – {conf_dest}", lang="en")))
            op.add((conf_evt_a, SCHEMA["startDate"],
                    Literal(f"{conf_date.isoformat()}T09:00:00",
                            datatype=XSD.dateTime)))
            op.add((conf_evt_a, PRIVPKG["eventCategory"],
                    Literal("conference", datatype=XSD.string)))
            op.add((conf_evt_a, PRIVPKG["crossPersonaLink"],
                    Literal(True, datatype=XSD.boolean)))

            # Annotation: both attended the same conference
            ba.add((a_uri, PRIVPKG["conferenceColleague"], b_uri))
            ba.add((b_uri, PRIVPKG["conferenceColleague"], a_uri))

    # Co-authorship signal: add each other as co-author on a document
    if rng.random() < cfg["academic_coauthor_prob"]:
        _add_coauthorship(op, ba, a_uri, b_uri, a.id, b.id, b_name, a_name, rng)

    # Shared programme-committee contact
    _add_mutual_contact(op, ba, a_uri, b_uri,
                         f"{a.id}_mutual_{b.id}_academic",
                         f"{b.id}_mutual_{a.id}_academic",
                         f"Prof. {_fake_last_name(rng)}",
                         role="programme_committee")


# ---------------------------------------------------------------------------
# Healthcare-colleague signals
# ---------------------------------------------------------------------------

def _add_healthcare_signals(op: Graph, ba: Graph,
                              a: Persona, b: Persona,
                              rng: random.Random,
                              cfg: dict,
                              overlap: tuple[datetime.date, datetime.date]) -> None:
    start, end = overlap
    a_uri = _D(a.id)
    b_uri = _D(b.id)

    # Clinical rounds / staff meetings co-attended by both
    for k in range(cfg["healthcare_meeting_count"]):
        rounds_date = _rand_date(rng, start, end)
        rounds_time = datetime.time(7, 30)
        rounds_start = datetime.datetime.combine(rounds_date, rounds_time)
        evt_title = rng.choice(["Clinical Rounds", "Ward Handover", "Staff Briefing",
                                 "Multidisciplinary Team Meeting"])
        evt_a = _D(f"{a.id}_xrounds_{b.id}_{k}")
        evt_b = _D(f"{b.id}_xrounds_{a.id}_{k}")
        for (owner_uri, evt_uri) in [(a_uri, evt_a), (b_uri, evt_b)]:
            op.add((evt_uri, SCHEMA["attendee"], owner_uri))
            op.add((owner_uri, PRIVPKG["hasEvent"], evt_uri))
            op.add((evt_uri, RDF.type, SCHEMA["Event"]))
            op.add((evt_uri, SCHEMA["name"], Literal(evt_title, lang="en")))
            op.add((evt_uri, SCHEMA["startDate"],
                    Literal(rounds_start.isoformat(), datatype=XSD.dateTime)))
            op.add((evt_uri, PRIVPKG["eventCategory"],
                    Literal("work", datatype=XSD.string)))
            op.add((evt_uri, PRIVPKG["crossPersonaLink"],
                    Literal(True, datatype=XSD.boolean)))
        # Both are attendees of each other's event — cross-persona attendee link
        op.add((evt_a, SCHEMA["attendee"], b_uri))
        op.add((evt_b, SCHEMA["attendee"], a_uri))

    # Shared hospital location visit
    venues = rng.sample(_VENUES["healthcare"],
                         min(cfg["healthcare_colocation_count"], len(_VENUES["healthcare"])))
    for k, (venue_name, venue_type) in enumerate(venues):
        visit_date = _rand_date(rng, start, end)
        _add_colocation_visit(op, ba, a_uri, b_uri,
                               f"{a.id}_hxvisit_{b.id}_{k}",
                               f"{b.id}_hxvisit_{a.id}_{k}",
                               venue_name, venue_type, visit_date)


# ---------------------------------------------------------------------------
# Neighbor signals
# ---------------------------------------------------------------------------

def _add_neighbor_signals(op: Graph, ba: Graph,
                           a: Persona, b: Persona,
                           rng: random.Random, fake: Faker,
                           cfg: dict,
                           overlap: tuple[datetime.date, datetime.date]) -> None:
    start, end = overlap
    a_uri = _D(a.id)
    b_uri = _D(b.id)

    venues = rng.sample(_VENUES["neighbor"],
                         min(cfg["neighbor_colocation_count"], len(_VENUES["neighbor"])))
    for k, (venue_name, venue_type) in enumerate(venues):
        visit_date = _rand_date(rng, start, end)
        _add_colocation_visit(op, ba, a_uri, b_uri,
                               f"{a.id}_nvisit_{b.id}_{k}",
                               f"{b.id}_nvisit_{a.id}_{k}",
                               venue_name, venue_type, visit_date)

    if rng.random() < cfg["neighbor_contact_prob"]:
        mutual_name = fake.name()
        _add_mutual_contact(op, ba, a_uri, b_uri,
                             f"{a.id}_nmutual_{b.id}_0",
                             f"{b.id}_nmutual_{a.id}_0",
                             mutual_name, role="neighbor")


# ---------------------------------------------------------------------------
# Primitive helpers
# ---------------------------------------------------------------------------

def _add_co_meeting_attendees(op: Graph, ba: Graph,
                               host_uri: URIRef, guest_uri: URIRef,
                               rng: random.Random, count: int) -> None:
    """Add guest as attendee on `count` of host's existing work events."""
    work_events = [
        evt for evt in op.objects(host_uri, PRIVPKG["hasEvent"])
        if any(str(cat) == "work"
               for _, _, cat in op.triples((evt, PRIVPKG["eventCategory"], None)))
    ]
    if not work_events:
        return
    chosen = rng.sample(sorted(work_events), min(count, len(work_events)))
    for evt in chosen:
        op.add((evt, SCHEMA["attendee"], guest_uri))
        op.add((evt, PRIVPKG["crossPersonaLink"], Literal(True, datatype=XSD.boolean)))
        ba.add((guest_uri, PRIVPKG["coMeetingWith"], host_uri))


def _add_cross_email(op: Graph, owner_uri: URIRef, sender_uri: URIRef,
                     sender_name: str, node_key: str,
                     date: datetime.date, rng: random.Random,
                     ba: Graph | None = None) -> None:
    SIOC = "http://rdfs.org/sioc/ns#"
    sender_first = sender_name.split()[0]
    subjects = [
        f"Re: {sender_first} – project update",
        f"Fwd: meeting summary – {sender_first}",
        f"Action items from {sender_first}",
        f"Re: {sender_first} – quick question",
    ]
    thread = _D(node_key)
    subject = rng.choice(subjects)
    op.add((owner_uri, PRIVPKG["hasEmailThread"], thread))
    op.add((thread, RDF.type, URIRef(f"{SIOC}Thread")))
    op.add((thread, SCHEMA["name"],
            Literal(subject, lang="en")))
    if ba is not None:
        from privpkg.generator.mentions import emit_mention
        emit_mention(ba, thread, SCHEMA["name"], sender_uri,
                     sender_first, "deterministic", 0)
        emit_mention(ba, thread, PRIVPKG["senderName"], sender_uri,
                     sender_name, "deterministic", 1)
    op.add((thread, PRIVPKG["emailCategory"],
            Literal("work", datatype=XSD.string)))
    op.add((thread, PRIVPKG["messageCount"],
            Literal(rng.randint(1, 5), datatype=XSD.integer)))
    op.add((thread, SCHEMA["dateCreated"],
            Literal(date.isoformat(), datatype=XSD.date)))
    op.add((thread, SCHEMA["recipient"], owner_uri))
    op.add((thread, SCHEMA["sender"], sender_uri))
    op.add((thread, PRIVPKG["senderName"],
            Literal(sender_name, lang="en")))
    op.add((thread, PRIVPKG["involvesEntity"], sender_uri))
    op.add((thread, PRIVPKG["crossPersonaLink"],
            Literal(True, datatype=XSD.boolean)))


def _add_colocation_visit(op: Graph, ba: Graph,
                           uri_a: URIRef, uri_b: URIRef,
                           key_a: str, key_b: str,
                           venue_name: str, venue_type: str,
                           date: datetime.date) -> None:
    """Add matching location visits to both personas (implicit co-presence)."""
    for owner_uri, node_key in [(uri_a, key_a), (uri_b, key_b)]:
        visit = _D(node_key)
        op.add((owner_uri, PRIVPKG["hasLocationVisit"], visit))
        op.add((visit, RDF.type, PRIVPKG["LocationVisit"]))
        op.add((visit, SCHEMA["name"], Literal(venue_name, lang="en")))
        op.add((visit, PRIVPKG["locationType"],
                Literal(venue_type, datatype=XSD.string)))
        op.add((visit, PRIVPKG["visitPurpose"],
                Literal("cross_persona_colocation", datatype=XSD.string)))
        op.add((visit, SCHEMA["startDate"],
                Literal(date.isoformat(), datatype=XSD.date)))
        op.add((visit, PRIVPKG["crossPersonaLink"],
                Literal(True, datatype=XSD.boolean)))
    # Annotation: infer co-presence from same venue+date
    ba.add((uri_a, PRIVPKG["coLocatedWith"], uri_b))
    ba.add((uri_b, PRIVPKG["coLocatedWith"], uri_a))


def _add_shared_transaction(op: Graph, ba: Graph,
                             uri_a: URIRef, uri_b: URIRef,
                             key_a: str, key_b: str,
                             merchant: str, category: str,
                             amount: float, currency: str,
                             date: datetime.date) -> None:
    """Add matching transactions to both personas (same merchant, same day)."""
    for owner_uri, node_key in [(uri_a, key_a), (uri_b, key_b)]:
        tx = _D(node_key)
        op.add((owner_uri, PRIVPKG["hasTransaction"], tx))
        op.add((tx, RDF.type, PRIVPKG["Transaction"]))
        op.add((tx, SCHEMA["name"], Literal(merchant, lang="en")))
        op.add((tx, PRIVPKG["transactionCategory"],
                Literal(category, datatype=XSD.string)))
        op.add((tx, SCHEMA["price"],
                Literal(str(round(amount, 2)), datatype=XSD.decimal)))
        op.add((tx, SCHEMA["priceCurrency"],
                Literal(currency, datatype=XSD.string)))
        op.add((tx, SCHEMA["orderDate"],
                Literal(date.isoformat(), datatype=XSD.date)))
        op.add((tx, PRIVPKG["isRecurring"],
                Literal(False, datatype=XSD.boolean)))
        op.add((tx, PRIVPKG["crossPersonaLink"],
                Literal(True, datatype=XSD.boolean)))
    ba.add((uri_a, PRIVPKG["coTransactionWith"], uri_b))
    ba.add((uri_b, PRIVPKG["coTransactionWith"], uri_a))


def _add_cross_call(op: Graph, ba: Graph,
                    caller_uri: URIRef, callee_uri: URIRef,
                    callee_name: str, node_key: str,
                    call_dt: datetime.datetime,
                    rng: random.Random) -> None:
    call = _D(node_key)
    op.add((caller_uri, PRIVPKG["hasCall"], call))
    op.add((call, RDF.type, PRIVPKG["CallEvent"]))
    op.add((call, PRIVPKG["callDirection"],
            Literal("outgoing", datatype=XSD.string)))
    op.add((call, PRIVPKG["callDuration"],
            Literal(rng.randint(60, 600), datatype=XSD.integer)))
    op.add((call, PRIVPKG["contactLayer"],
            Literal("acquaintance", datatype=XSD.string)))
    op.add((call, SCHEMA["startDate"],
            Literal(call_dt.isoformat(), datatype=XSD.dateTime)))
    op.add((call, PRIVPKG["callWith"], callee_uri))
    op.add((call, PRIVPKG["contactName"],
            Literal(callee_name, datatype=XSD.string)))
    op.add((call, PRIVPKG["crossPersonaLink"],
            Literal(True, datatype=XSD.boolean)))
    ba.add((caller_uri, PRIVPKG["calledPersona"], callee_uri))


def _add_mutual_contact(op: Graph, ba: Graph,
                         uri_a: URIRef, uri_b: URIRef,
                         key_a: str, key_b: str,
                         mutual_name: str, role: str) -> None:
    """Inject a shared contact into both personas' networks under the same name."""
    for owner_uri, node_key in [(uri_a, key_a), (uri_b, key_b)]:
        contact = _D(node_key)
        op.add((owner_uri, SCHEMA["knows"], contact))
        op.add((contact, RDF.type, FOAF.Person))
        op.add((contact, FOAF.name, Literal(mutual_name, lang="en")))
        op.add((contact, PRIVPKG["contactRole"],
                Literal(role, datatype=None)))
        op.add((contact, PRIVPKG["contactLayer"],
                Literal("acquaintance", datatype=None)))
        op.add((contact, PRIVPKG["crossPersonaLink"],
                Literal(True, datatype=XSD.boolean)))
    # owl:sameAs in annotations — both contact nodes denote the same person
    ba.add((_D(key_a), OWL.sameAs, _D(key_b)))
    ba.add((_D(key_b), OWL.sameAs, _D(key_a)))


def _add_coauthorship(op: Graph, ba: Graph,
                       uri_a: URIRef, uri_b: URIRef,
                       a_id: str, b_id: str,
                       b_name: str, a_name: str,
                       rng: random.Random) -> None:
    """Add a co-authorship triple on each persona's most recent document."""
    # Find a document for A and annotate B as co-author
    docs_a = [doc for _, _, doc in op.triples((uri_a, SCHEMA["owns"], None))
               if any(True for _ in op.triples((doc, RDF.type, SCHEMA["DigitalDocument"])))]
    if docs_a:
        doc_a = rng.choice(docs_a)
        coauth_a = _D(f"{a_id}_coauthor_{b_id}")
        op.add((doc_a, PRIVPKG["coAuthor"], coauth_a))
        op.add((coauth_a, RDF.type, FOAF.Person))
        op.add((coauth_a, FOAF.name, Literal(b_name, lang="en")))
        op.add((coauth_a, PRIVPKG["crossPersonaLink"],
                Literal(True, datatype=XSD.boolean)))

    docs_b = [doc for _, _, doc in op.triples((uri_b, SCHEMA["owns"], None))
               if any(True for _ in op.triples((doc, RDF.type, SCHEMA["DigitalDocument"])))]
    if docs_b:
        doc_b = rng.choice(docs_b)
        coauth_b = _D(f"{b_id}_coauthor_{a_id}")
        op.add((doc_b, PRIVPKG["coAuthor"], coauth_b))
        op.add((coauth_b, RDF.type, FOAF.Person))
        op.add((coauth_b, FOAF.name, Literal(a_name, lang="en")))
        op.add((coauth_b, PRIVPKG["crossPersonaLink"],
                Literal(True, datatype=XSD.boolean)))

    ba.add((uri_a, PRIVPKG["coAuthorOf"], uri_b))
    ba.add((uri_b, PRIVPKG["coAuthorOf"], uri_a))


def _find_conference_destination(op: Graph, persona_uri: URIRef) -> Optional[str]:
    """Return the city string of the first conference trip, or None."""
    for _, _, trip in op.triples((persona_uri, PRIVPKG["hasTrip"], None)):
        for _, _, purpose in op.triples((trip, PRIVPKG["travelPurpose"], None)):
            if str(purpose) == "conference":
                for _, _, dest in op.triples((trip, PRIVPKG["destination"], None)):
                    city = str(dest).split(",")[0].strip()
                    return city
    return None


def _link_shared_contacts(op: Graph, ba: Graph,
                           a_id: str, b_id: str) -> None:
    """Find contacts with the same foaf:name in both personas and add owl:sameAs."""
    a_uri = _D(a_id)
    b_uri = _D(b_id)

    a_contacts: dict[str, URIRef] = {}
    for _, _, contact in op.triples((a_uri, SCHEMA["knows"], None)):
        for _, _, name in op.triples((contact, FOAF.name, None)):
            a_contacts[str(name)] = URIRef(str(contact))

    for _, _, contact_b in op.triples((b_uri, SCHEMA["knows"], None)):
        for _, _, name_b in op.triples((contact_b, FOAF.name, None)):
            name_str = str(name_b)
            if name_str in a_contacts:
                contact_a = a_contacts[name_str]
                ba.add((contact_a, OWL.sameAs, URIRef(str(contact_b))))
                ba.add((URIRef(str(contact_b)), OWL.sameAs, contact_a))


def _fake_last_name(rng: random.Random) -> str:
    """Return a deterministic last name from the rng state."""
    _surnames = ["Chen", "Müller", "Singh", "Nakamura", "Osei",
                 "Ferreira", "Kowalski", "Andersson", "Tremblay", "Al-Hassan"]
    return rng.choice(_surnames)
