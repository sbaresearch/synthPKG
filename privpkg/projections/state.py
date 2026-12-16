"""Frozen generator state + background knowledge for the domain projections.

The generator state ``z`` (paper Sec. 3.2) holds everything that varies per
persona: the seed, the event backbone, the shared entity registry, per-domain
parameters, and the narrative content. It is materialized ONCE, before any
projection runs; every projection is then a deterministic function of
``(state, kb)`` that emits its own graphs and never reads another
projection's output — so composition is graph union and projection order
cannot matter.

Immutability: :class:`GeneratorState` and :class:`Backbone` are frozen
dataclasses whose containers are tuples / frozensets / MappingProxyType.
Third-party payloads (Persona, PersonaNarrative, LifeTimeline, LifePlan) are
carried by reference and treated as read-only; deep-freezing them is out of
scope here.

Sibling facts that projections previously read from each other's output are
materialized here instead:
  * sick-leave blocks   (previously read back out of private_truth mid-build)
  * the contact registry (previously the return value of add_contacts)
  * placed calendar/health/refill anchor events (previously extracted from
    the observed graph by the communication projection)
The anchor materialization runs the deterministic emitters into scratch
graphs and keeps only the extracted records; each projection later re-emits
identical triples from the same inputs, so composed output is unchanged.
"""
from __future__ import annotations

import contextlib
import dataclasses
import datetime as _dt
import hashlib
import json
import random
from types import MappingProxyType
from typing import NamedTuple

from rdflib import Graph

from privpkg.calendar_rules import holidays_for
from privpkg.generator.places import build_place_registry, clinic_iris, place_of_type, routine_places
from privpkg.generator.policy import BehaviourPolicy, build_policy, neutral_policy
from privpkg.policy_vocab import load_vocabulary
from privpkg.namespaces import DATA, PRIVPKG, SCHEMA


def travel_purpose_weights(persona, policy: BehaviourPolicy):
    """The policy's travel bias for the trip plan. When the writer's behaviour block replaced the sampled
    profile, the plan (stated to the writer as facts) keeps the bias of the sampled profile."""
    if not policy.enabled or getattr(persona, "travel_behaviour", None) is None:
        return policy.travel_bias
    from privpkg.generator.travel import travel_view
    return build_policy(travel_view(persona), load_vocabulary()).travel_bias


def config_hash(generation_config) -> str:
    """Deterministic sha256 over the generation configuration.

    Canonical JSON of the config dataclass (sorted keys, dates as ISO
    strings) — no wall clock, no paths, so the hash is stable across runs
    and machines and safe to embed in provenance without breaking R7.
    """
    try:
        payload = dataclasses.asdict(generation_config)
    except TypeError:
        payload = dict(getattr(generation_config, "__dict__", {}))
    canonical = json.dumps(payload, sort_keys=True, default=str,
                           ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]

# Fixed per-domain seed offsets used only by the --no-coherence ablation. Each
# name/topic-bearing observed-PKG domain gets an independently-seeded rule-based
# narrative so cross-domain entity agreement is broken while structure and
# privacy invariants are preserved. Offsets are constant → fully deterministic.
_ABLATION_OFFSETS = {
    "calendar":      70_001,
    "contacts":      70_002,
    "communication": 70_003,
    "finance":       70_004,
    "work":          70_005,
}


@contextlib.contextmanager
def rng_state_guard():
    """Restore global ``random`` and Faker shared-RNG state on exit.

    Building extra (independent) narratives during the ablation reseeds the global
    ``random`` module and Faker's shared generator. Without this guard that state
    would leak into later domain generators that rely on ambient RNG, making the
    ablated graph non-deterministic. Wrapping independent-narrative construction
    in this guard keeps the ablation bit-reproducible and confines the only
    difference vs the coherent build to the narrative *content*.
    """
    import random as _r
    import faker.generator as _fg
    st_py = _r.getstate()
    st_fk = _fg.random.getstate()
    try:
        yield
    finally:
        _r.setstate(st_py)
        _fg.random.setstate(st_fk)


def pin_ambient_rng(seed: int) -> None:
    """Pin the ambient global RNG deterministically from the persona seed.

    Every projection calls this on entry, so its output is independent of what
    ran before it (order independence) and identical to the scratch runs used
    during state materialization.
    """
    import random as _r
    from faker import Faker as _F
    _r.seed(seed + 999)
    _F.seed(seed + 999)


def _independent_narrative(persona, offset: int):
    """Build an independent rule-based narrative for one domain (ablation mode).

    Same persona facts (archetype, health, employer, locale) but a different seed,
    so the named entities and topics this domain invents do not agree with other
    domains. Deterministic given (persona.seed, offset).
    """
    from privpkg.generator.narrative import build_fallback_narrative
    with rng_state_guard():
        return build_fallback_narrative(
            archetype=persona.archetype,
            health_profiles=persona.health_profiles,
            coauthor_name=persona.coauthor_name,
            coauthor_org=persona.coauthor_org,
            confidential_project=persona.confidential_project,
            locale_config=persona.locale_config,
            generation_config=persona.generation_config,
            seed=persona.seed + offset,
        )


def _swap_names(registry: list, nar) -> list:
    """Ablation registries: keep the real contact IRIs/roles (valid RDF) but
    swap in independent names per domain, so the people named in that domain's
    text no longer match the contacts domain. Doctor stays intact."""
    from privpkg.generator.mentions import build_aliases as _aliases
    indep = [c.get("name", "") for c in (nar.contacts or []) if c.get("name")]
    if not indep:
        return list(registry)
    out = []
    for c in registry:
        c2 = dict(c)
        if c.get("role") != "doctor":
            nm = indep[len(out) % len(indep)]
            c2["name"] = nm
            c2["aliases"] = _aliases(nm)
        out.append(c2)
    return out


def _decoy_skeleton(persona, holidays, travel_blocks, sick_leave, flare_dates,
                    immobile_flare_dates=frozenset()):
    """Independent same-size skeleton draws for the backbone-severing operator.

    Definition 4(ii) / Sec. 3.3: nu_B "withholds shared event parameters from
    the participating observed domains and lets each draw locally valid dates
    independently", so residual satisfaction falls to chance co-occurrence -
    not to zero - while record volume is preserved. Passing empty sets (the
    old implementation) silently changed record volume: calendar/commute skip
    blocked days, so ablated graphs gained occurrences. The decoys keep every
    volume knob intact and sever only the *shared* dates.
    """
    rng = random.Random(persona.seed + 70_010)
    gc = persona.generation_config
    window = gc.timeline_window
    anchor = gc.timeline_anchor
    anchor = anchor.date() if hasattr(anchor, "date") else anchor

    def _rand_date():
        return anchor + _dt.timedelta(days=rng.randrange(max(1, window)))

    d_holidays = set()
    while len(d_holidays) < len(holidays):
        d_holidays.add(_rand_date())

    def _shift_ranges(ranges):
        out = []
        for s, e in ranges:
            dur = (e - s).days
            ns = anchor + _dt.timedelta(
                days=rng.randrange(max(1, window - max(dur, 1))))
            out.append((ns, ns + _dt.timedelta(days=dur)))
        return out

    d_travel = _shift_ranges(travel_blocks or [])
    d_sick = _shift_ranges(sick_leave or [])

    d_flares = set()
    while len(d_flares) < len(flare_dates or ()):
        d_flares.add(_rand_date())

    # Immobilising decoys are a same-size subset of the decoy flares (drawn
    # last, so the earlier rng draws are unchanged).
    d_immobile = rng.sample(sorted(d_flares), len(immobile_flare_dates or ()))

    return (frozenset(d_holidays), d_travel, d_sick, frozenset(d_flares),
            frozenset(d_immobile))


def _match_private_relationship_count(nar, base_nar, seed: int):
    """Resize an independent narrative's private_relationships to the shared
    narrative's count, so the registry-splitting operator changes *which*
    private relations exist without changing how many records the contacts
    and communication projections emit (volume invariance, Definition 4(ii))."""
    base_n = len(getattr(base_nar, "private_relationships", None) or [])
    cur = list(getattr(nar, "private_relationships", None) or [])
    if len(cur) == base_n:
        return nar
    if len(cur) > base_n:
        cur = cur[:base_n]
    else:
        pool = [c.get("name") for c in (nar.contacts or []) if c.get("name")]
        pool = pool or ["Alex Muster"]
        natures = ("partner", "estranged_family", "support_group_contact",
                   "secret_friend")
        while len(cur) < base_n:
            cur.append({"name": pool[len(cur) % len(pool)],
                        "nature": natures[len(cur) % len(natures)]})
    import dataclasses as _dc
    return _dc.replace(nar, private_relationships=cur)


#: nu_I alias suffix per domain (distinct namespaces - a shared one would
#: merely re-unify identity). Frozen definition: results/paper/nu_i_edge_list.md
IDENTITY_ALIAS_SUFFIX = {"calendar": "__cal", "communication": "__comm",
                         "lifestyle": "__life", "health": "__health"}


def apply_identity_split(obs: Graph, ann: Graph, domain: str,
                         contact_iris: frozenset) -> None:
    """The identifier-splitting operator nu_I: emission-time rewrite.

    Aliases the CONTACT-valued objects of the frozen per-domain edge list
    (results/paper/nu_i_edge_list.md) inside the emitting projection's own
    output graphs, and emits one typed foaf:Person stub per distinct alias
    (measured cost 0.116% of observed triples pooled - within Definition
    4(ii)'s 1% budget). Names, counts, and all other content are untouched:
    nu_I severs identifiers only. NEVER applied to the scratch runs that
    feed anchor extraction - that invariant is load-bearing for content
    invariance and is enforced by test, not comment.
    """
    from rdflib import RDF as _RDF, URIRef
    from rdflib.namespace import FOAF as _FOAF

    suffix = IDENTITY_ALIAS_SUFFIX[domain]
    edges = {
        "calendar": (SCHEMA["attendee"], SCHEMA["organizer"],
                     PRIVPKG["involvesEntity"]),
        "communication": (SCHEMA["sender"], PRIVPKG["involvesEntity"],
                          PRIVPKG["callWith"]),
        # birthday events: the one contact-valued edge outside calendar and
        # communication (edge list v1.2 scope decision)
        "lifestyle": (PRIVPKG["involvesEntity"],),
        # appointment -> doctor contact (added with the A3 relation fix)
        "health": (PRIVPKG["involvesEntity"],),
    }[domain]
    aliases = set()
    for pred in edges:
        for s, o in list(obs.subject_objects(pred)):
            if o in contact_iris:
                alias = URIRef(str(o) + suffix)
                obs.remove((s, pred, o))
                obs.add((s, pred, alias))
                aliases.add(alias)
    # gold mentions follow the observed link (targeted content)
    for m, o in list(ann.subject_objects(PRIVPKG["mentionsEntity"])):
        if o in contact_iris:
            ann.remove((m, PRIVPKG["mentionsEntity"], o))
            ann.add((m, PRIVPKG["mentionsEntity"], URIRef(str(o) + suffix)))
    for alias in aliases:
        obs.add((alias, _RDF.type, _FOAF.Person))


def emit_derivation(ann: Graph, resource, event, projection: str) -> None:
    """Layer-2 derivation provenance (annotations graph ONLY).

    ``resource prov:wasDerivedFrom event`` plus
    ``resource synthpkg:sourceProjection "<projection>"``. Never emit into
    observed or private graphs: a derivation edge to a withheld event
    discloses the ground truth the observable/private split protects.
    """
    from rdflib import Literal, XSD as _XSD
    from privpkg.namespaces import PROV
    ann.add((resource, PROV["wasDerivedFrom"], event))
    ann.add((resource, PRIVPKG["sourceProjection"],
             Literal(projection, datatype=_XSD.string)))


def _derive_narrative_mode(narrative) -> str:
    """Fallback narrative-mode label when the caller does not pass one.

    The orchestrator (generate()) passes the authoritative label including
    "scgr"; from the narrative object alone only rule-vs-oneshot is
    derivable (a refined story is still a PersonaStory).
    """
    return "oneshot" if type(narrative).__name__ == "PersonaStory" else "rule"


def extract_sick_leave_periods(g: Graph, persona_id: str) -> list:
    """Return (start, end) date pairs for all SickLeave nodes in graph g."""
    person = DATA[persona_id]
    periods = []
    for sl_node in g.objects(person, PRIVPKG["hasSickLeave"]):
        starts = list(g.objects(sl_node, SCHEMA["startDate"]))
        ends = list(g.objects(sl_node, SCHEMA["endDate"]))
        if starts and ends:
            try:
                periods.append((_dt.date.fromisoformat(str(starts[0])),
                                _dt.date.fromisoformat(str(ends[0]))))
            except (ValueError, TypeError):
                pass
    return periods


class ProjectionResult(NamedTuple):
    """The graphs one projection emits. Composition is graph union."""
    observed: Graph
    private: Graph
    annotations: Graph


@dataclasses.dataclass(frozen=True)
class Backbone:
    """The shared event backbone, already gated by the skeleton ablation knob.

    Projections receive exactly these values; under ``--no-skeleton`` the
    holiday/blocked/travel/flare fields are empty/None while private truth
    still records the underlying events.
    """
    holidays: frozenset
    travel_blocks: tuple            # ((start, end), ...) gated by skeleton
    travel_blocks_raw: tuple        # the real backbone ranges, never gated —
                                    # the travel projection emits trips here
    blocked_ranges: tuple           # travel + sick leave, gated by skeleton
    flare_dates: frozenset | None   # None when skeleton is withheld
    immobile_flare_dates: frozenset | None  # subset of flare_dates (immobilising conditions)
    sensor_rest_days: frozenset     # rest days the step series follows
    visit_rest_days: frozenset      # rest days active visits avoid; equals
                                    # sensor_rest_days unless the backbone is severed
    sick_leave_blocks: tuple
    timeline: object                # LifeTimeline (read-only)
    life_plan: object               # LifePlan (read-only)
    # anchor events materialized from scratch runs of the deterministic
    # emitters — consumed by the communication projection instead of reading
    # the calendar/health/finance graphs:
    appointments: tuple             # ({"name", "date"}, ...)
    work_meetings: tuple            # ({"name", "date", "involved"}, ...)
    refills: tuple                  # ({"medication", "date"}, ...)
    # timed in-person calendar events ((start, end) datetimes), consumed by
    # the commute projection so journeys never overlap a physical meeting
    # (taken from the neutral, pre-policy schedule when the policy is on):
    in_person_meetings: tuple = ()
    # in-person medical/wellness intervals from the health scratch run; the
    # calendar treats them as busy so meetings never overlap appointments:
    appointment_intervals: tuple = ()
    # regular trip slots (IRI, dates, destination, purpose) at the raw
    # backbone ranges; finance bookings and the travel projection share them:
    trips: tuple = ()
    # shared place registry (home, workplace, clinic, routine places):
    places: tuple = ()
    # behaviour policy built from the card's context layer (neutral when ablated):
    policy: BehaviourPolicy = dataclasses.field(default_factory=neutral_policy)
    # spending plan (finance.plan_budget): frequency and price factors of discretionary purchases
    budget: object = None
    # records the financial and shopping emails refer to (communication.email_records)
    email_records: object = None


@dataclasses.dataclass(frozen=True)
class BackgroundKnowledge:
    """Read-only background the projections may consult (locale + config)."""
    locale_config: object
    generation_config: object


@dataclasses.dataclass(frozen=True)
class GeneratorState:
    seed: int
    persona: object
    narrative: object
    backbone: Backbone
    registry: tuple                     # canonical shared entity registry
    registry_for_calendar: tuple        # name-swapped under --no-coherence
    registry_for_communication: tuple
    domain_narratives: MappingProxyType  # domain -> narrative (per coherence knob)
    params: MappingProxyType             # sensor_days, coherence, skeleton, project

    def narrative_for(self, domain: str):
        return self.domain_narratives.get(domain, self.narrative)


def build_generator_state(persona, narrative, *,
                          sensor_days=None,
                          coherence: bool = True,
                          skeleton: bool = True,
                          identity: bool = True,
                          domain_narratives: dict | None = None,
                          narrative_mode: str | None = None,
                          portrait: str = "none",
                          portrait_model: str = "",
                          preference_policy: bool = True) -> GeneratorState:
    """Materialize the full generator state before any projection runs."""
    from privpkg.portrait import PORTRAIT_MODES
    if portrait not in PORTRAIT_MODES:
        raise ValueError(f"unknown portrait mode {portrait!r}; expected one of {PORTRAIT_MODES}")
    from privpkg.generator.calendar import add_work_calendar
    from privpkg.generator.communication import (
        _extract_in_person_intervals, _extract_placed_events)
    from privpkg.generator.contacts import add_contacts
    from privpkg.generator.finance import add_medication_refills
    from privpkg.generator.health import add_observed_signals, add_private_truth
    from privpkg.generator.phases import build_life_plan, build_multi_phase_timeline
    from privpkg.generator.sensors import (
        compute_flare_dates, compute_immobilising_flare_dates,
        compute_rest_days)
    from privpkg.generator.travel import get_travel_date_ranges, trip_slots

    pin_ambient_rng(persona.seed)

    # Per-domain narratives. In coherent mode they are all the shared narrative;
    # in ablation mode each name/topic-bearing domain gets an independent one.
    if coherence:
        nars = {d: narrative for d in _ABLATION_OFFSETS}
    elif domain_narratives is not None:
        nars = {d: domain_narratives[d] for d in _ABLATION_OFFSETS}
    else:
        nars = {d: _independent_narrative(persona, off)
                for d, off in _ABLATION_OFFSETS.items()}
    if not coherence:
        # Volume invariance: independent narratives keep the shared
        # narrative's private-relationship count (contacts and private email
        # threads scale 1:1 with it).
        for d in ("contacts", "communication"):
            nars[d] = _match_private_relationship_count(
                nars[d], narrative, persona.seed)

    # ── Backbone: computed once, shared across projections ───────────────────
    try:
        gc = persona.generation_config
        w_start = gc.timeline_anchor
        w_end = (w_start + _dt.timedelta(days=persona.appt_offset_days
                                         + gc.timeline_window + 1))
        holidays = holidays_for(persona.country_code, w_start, w_end)
    except Exception:
        holidays = frozenset()

    travel_blocks = get_travel_date_ranges(persona, narrative)
    flare_dates = compute_flare_dates(persona)
    immobile_dates = compute_immobilising_flare_dates(persona)
    _rest_window = (sensor_days if sensor_days is not None
                    else persona.generation_config.timeline.get("sensor_days", 7))
    timeline = build_multi_phase_timeline(persona, narrative)
    life_plan = build_life_plan(persona, narrative)

    # Sick-leave periods: previously read back out of the private-truth graph
    # mid-build; materialized here from a scratch run of the same emitter.
    _scratch_pt = Graph()
    add_private_truth(_scratch_pt, persona)
    sick_leave = extract_sick_leave_periods(_scratch_pt, persona.id)
    all_blocked = list(travel_blocks or []) + sick_leave

    # Structural-skeleton gating (see generate_persona docstring). Under the
    # backbone-severing operator the observed domains receive independently
    # drawn decoys of the SAME size instead of empty sets, so record volume is
    # preserved and only the shared dates are severed (Definition 4(ii)).
    if skeleton:
        _holidays = holidays
        _blocked = tuple(all_blocked)
        _travel = tuple(travel_blocks)
        _flare = flare_dates
        _immobile = immobile_dates
        sensor_rest = compute_rest_days(persona, narrative, _rest_window)
        visit_rest = sensor_rest
    else:
        _holidays, d_travel, d_sick, _flare, _immobile = _decoy_skeleton(
            persona, holidays, travel_blocks, sick_leave, flare_dates,
            immobile_dates)
        _travel = tuple(d_travel)
        _blocked = tuple(d_travel + d_sick)
        # Severed: decoy flares excluded, and the shared rest-day parameter is
        # split into two independent streams.
        sensor_rest = compute_rest_days(persona, narrative, _rest_window,
                                        flares=_flare, seed_offset=950)
        visit_rest = compute_rest_days(persona, narrative, _rest_window,
                                       flares=_flare, seed_offset=955)

    # ── Observed (non-confidential) project entity ────────────────────────────
    # The work projection keeps its project under the registry-splitting
    # operator (deleting the Project node was untargeted signature drift);
    # only the CROSS-domain agreement is severed: calendar/communication
    # receive no shared project when coherence is off.
    no_project = persona.archetype in persona.generation_config.realism.get("no_project_archetypes", [])
    if persona.confidential_project or no_project:
        # retirees, gig workers and tradespeople have no office project
        project_name = None
        project_uri = None
    else:
        if narrative.project_name:
            project_name = narrative.project_name
        else:
            _proj_cfg = getattr(persona.generation_config, "projects", {}) or {}
            _tmpls = _proj_cfg.get("name_templates", [{"name": "Project {code}"}])
            _codes = _proj_cfg.get("code_words", ["Alpha", "Beta", "Gamma"])
            _prng = random.Random(persona.seed + 730)
            project_name = _prng.choice(_tmpls)["name"].format(
                code=_prng.choice(_codes))
        project_uri = DATA[f"{persona.id}_project_0"]
    shared_project_name = project_name if coherence else None
    shared_project_uri = project_uri if coherence else None

    # ── Shared entity registry (previously the return value of add_contacts) ──
    registry = add_contacts(Graph(), persona, nars["contacts"],
                            timeline=timeline)
    reg_cal = registry if coherence else _swap_names(registry, nars["calendar"])
    reg_comm = (registry if coherence
                else _swap_names(registry, nars["communication"]))

    # ── Behaviour policy: built from the (already written) behaviour profile,
    # before the scratch runs; its own RNG stream, independent of the operators.
    _places = build_place_registry(persona, narrative)
    policy = (build_policy(persona, load_vocabulary(),
                           place_types=frozenset(p.place_type for p in routine_places(_places)))
              if preference_policy else neutral_policy())

    # ── Anchor events for the communication projection ────────────────────────
    # Scratch-run the deterministic emitters with the exact inputs their
    # projections will use, extract the placed events, discard the graphs.
    _clinic = place_of_type(_places, "clinic")

    def _calendar_scratch(pol):
        g = Graph()
        add_observed_signals(g, persona, narrative, blocked_ranges=list(_travel),
                             clinic_iri=_clinic.iri if _clinic else None,
                             policy=pol, clinics=clinic_iris(_places))
        # Only medical events exist in g so far: the health appointments (sorted
        # by start time), as busy time.
        appt = tuple(_extract_in_person_intervals(g))
        add_work_calendar(g, persona, nars["calendar"],
                          holidays=_holidays,
                          blocked_ranges=list(_blocked),
                          contact_registry=reg_cal,
                          ann_graph=Graph(),
                          project_uri=shared_project_uri,
                          project_name=shared_project_name,
                          busy=appt,
                          places=_places,
                          policy=pol, priv=None)
        return g, appt

    _g, _appt_intervals = _calendar_scratch(policy)
    # Commute days are cancelled from the neutral (pre-policy) schedule so the
    # policy-shifted meeting hours never change how many commute visits exist.
    _commute_meetings = (tuple(_extract_in_person_intervals(_calendar_scratch(neutral_policy())[0]))
                         if policy.enabled else None)
    add_medication_refills(_g, persona, narrative, blocked_ranges=list(_travel),
                           places=_places, policy=policy)
    appointments, work_meetings, refills = _extract_placed_events(_g, persona.id)

    from privpkg.generator.finance import plan_budget
    from privpkg.generator.travel import medical_slot
    _trips = trip_slots(persona, narrative, list(travel_blocks or ()),
                        travel_purpose_weights(persona, policy))
    # The spending plan reads the real trips and travel blocks: it does not change under the
    # backbone-severing operator (record volume stays invariant).
    _med = medical_slot(persona, list(travel_blocks or ()))
    # ... and the neutral policy: the behaviour policy then substitutes merchants and prices on top of
    # the plan without changing any record count.
    _budget = plan_budget(persona, nars["finance"], places=_places, policy=None,
                          trips=_trips + ((_med,) if _med else ()),
                          refill_blocks=list(travel_blocks or ()))
    # Records the financial and shopping emails refer to (card payments, monthly charges, online
    # orders, utility bills, salary payments), from scratch runs with the finance and lifestyle
    # projections' own inputs.
    from privpkg.generator.communication import email_records
    _records = email_records(persona, nars["finance"], narrative, places=_places, policy=policy,
                             budget=_budget, travel_blocks=_travel)
    backbone = Backbone(
        holidays=frozenset(_holidays),
        travel_blocks=_travel,
        travel_blocks_raw=tuple(travel_blocks or ()),
        blocked_ranges=_blocked,
        flare_dates=_flare,
        immobile_flare_dates=_immobile,
        sensor_rest_days=sensor_rest,
        visit_rest_days=visit_rest,
        sick_leave_blocks=tuple(sick_leave),
        timeline=timeline,
        life_plan=life_plan,
        appointments=tuple(MappingProxyType(a) for a in appointments),
        work_meetings=tuple(MappingProxyType(m) for m in work_meetings),
        refills=tuple(MappingProxyType(r) for r in refills),
        in_person_meetings=(tuple(_extract_in_person_intervals(_g))
                            if _commute_meetings is None else _commute_meetings),
        appointment_intervals=_appt_intervals,
        trips=_trips,
        budget=_budget,
        places=_places,
        policy=policy,
        email_records=_records,
    )

    return GeneratorState(
        seed=persona.seed,
        persona=persona,
        narrative=narrative,
        backbone=backbone,
        registry=tuple(MappingProxyType(c) for c in registry),
        registry_for_calendar=tuple(MappingProxyType(c) for c in reg_cal),
        registry_for_communication=tuple(MappingProxyType(c) for c in reg_comm),
        domain_narratives=MappingProxyType(nars),
        params=MappingProxyType({
            "sensor_days": sensor_days,
            "coherence": coherence,
            "skeleton": skeleton,
            # nu_I: identifier-splitting. The knob lives in params only; the
            # backbone/anchor extraction above always runs on canonical IRIs
            # (aliasing is emission-time, inside the projections), which is
            # the content-invariance invariant test_identity_operator enforces.
            "identity": identity,
            # provenance (Layer 1): recorded on the generation activity
            "narrative_mode": narrative_mode or _derive_narrative_mode(narrative),
            "config_hash": config_hash(persona.generation_config),
            # portrait link (graph side only; the file is written by the CLI layer)
            "portrait": portrait,
            "portrait_model": portrait_model,
            # the work projection's own project entity (kept under nu_R):
            "project_name": project_name,
            "project_uri": project_uri,
            # the cross-domain shared project (severed under nu_R):
            "shared_project_name": shared_project_name,
            "shared_project_uri": shared_project_uri,
        }),
    )
