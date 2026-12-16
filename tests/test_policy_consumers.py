"""Policy consumers: shared time envelope and fixtures."""
from __future__ import annotations

import random
from datetime import date

import pytest

from privpkg.generator.temporal import pick_datetime, place_events_bursty


def test_envelope_none_is_identical():
    a, b = random.Random(5), random.Random(5)
    d0, d1 = date(2024, 1, 1), date(2024, 3, 1)
    assert pick_datetime(a, d0, d1, "personal") == pick_datetime(
        b, d0, d1, "personal", hour_envelope=None)


def test_envelope_shifts_hours():
    env = tuple([1.0] * 24 for _ in range(2))
    env[0][19] = env[1][19] = 50.0
    rng = random.Random(9)
    hours = [pick_datetime(rng, date(2024, 1, 1), date(2024, 6, 1), "personal",
                           hour_envelope=env).hour for _ in range(200)]
    assert hours.count(19) > 100


def test_bursty_forwards_envelope_in_high_frequency_branch():
    env = tuple([0.0] * 24 for _ in range(2))
    env[0][20] = env[1][20] = 1.0
    out = place_events_bursty(random.Random(3), 40, date(2024, 1, 1), date(2024, 2, 1),
                              "personal", allow_multiple_per_day=True, hour_envelope=env)
    assert out and {d.hour for d in out} == {20}


def test_bursty_forwards_envelope_to_pick_datetime():
    env = tuple([0.0] * 24 for _ in range(2))
    env[0][21] = env[1][21] = 1.0
    out = place_events_bursty(random.Random(3), 10, date(2024, 1, 1), date(2024, 12, 1),
                              "personal", hour_envelope=env)
    assert out and {d.hour for d in out} == {21}


def test_policy_fixtures_are_cached_and_differ_in_flag(on_r42, off_r42, on_p42, off_p42):
    assert on_r42[0].backbone.policy.enabled
    assert not off_r42[0].backbone.policy.enabled
    assert on_p42[0].backbone.policy.enabled
    assert not off_p42[0].backbone.policy.enabled


# --- C1: commute visits ------------------------------------------------------

from collections import Counter
from dataclasses import replace

from rdflib import Graph

from privpkg.generator import lifestyle
from privpkg.generator.main import _build_narrative
from privpkg.generator.policy import neutral_policy
from privpkg.namespaces import DATA, DATA_ROOT, NAMED_GRAPHS, PRIVPKG, ns_for, persona_scope
from tests.grounding_helpers import CONTACT_SEED, REF_SEED, retiree_with


def _visits_by_purpose(run):
    obs = run[1].get_context(NAMED_GRAPHS["observed_pkg"])
    return Counter(str(o) for o in obs.objects(None, PRIVPKG["visitPurpose"]))


def _routine_visits(run):
    """Visits that are not shop visits of a card payment (those follow the payment mix)."""
    obs = run[1].get_context(NAMED_GRAPHS["observed_pkg"])
    return sum(1 for v in obs.subjects(PRIVPKG["visitPurpose"], None) if "_visit_pay_" not in str(v))


def test_visit_total_unchanged(on_r42, off_r42):
    assert _routine_visits(on_r42) == _routine_visits(off_r42)


def test_walk_intent_visits_are_motivated(on_r42):
    priv = on_r42[1].get_context(NAMED_GRAPHS["private_truth"])
    obs = on_r42[1].get_context(NAMED_GRAPHS["observed_pkg"])
    walks = [a for a, s in priv.subject_objects(PRIVPKG["motivatedBy"])
             if str(obs.value(a, PRIVPKG["visitPurpose"])) == "park"]
    assert walks
    assert {s for a, s in priv.subject_objects(PRIVPKG["motivatedBy"]) if a in walks} == {
        ns_for(retiree_with(42))[f"{retiree_with(42).id}_constraint_should_not_do_0"]}   # re-faceted "skip daily walks"


def test_disliked_place_gets_fewer_visits(on_p42, off_p42):                # gardening dislikes -> park
    assert _visits_by_purpose(on_p42)["park"] < _visits_by_purpose(off_p42)["park"]


def test_visit_hours_follow_the_envelope_with_equal_counts(monkeypatch):
    persona = retiree_with(42)
    nar = _build_narrative(persona, None, None)
    seen: list[tuple[bool, int]] = []
    real = lifestyle.place_events_bursty

    def spy(*a, **kw):
        out = real(*a, **kw)
        seen.extend((kw.get("hour_envelope") is None, d.hour) for d in out)
        return out
    monkeypatch.setattr(lifestyle, "place_events_bursty", spy)

    def run(policy):
        seen.clear()
        g = Graph()
        lifestyle.add_location_visits(g, persona, nar, policy=policy)
        n = len(list(g.subjects(PRIVPKG["visitPurpose"], None)))
        hours = [h for plain, h in seen if plain == (policy is None)]   # skip the reference run
        return n, sum(h < 12 for h in hours) / len(hours)

    morning = tuple([30.0 if 8 <= h < 12 else 1.0 for h in range(24)] for _ in range(2))
    pol = replace(neutral_policy(), enabled=True, hour_envelope=morning)
    n_neutral, share_neutral = run(None)
    n_env, share_env = run(pol)
    assert n_env == n_neutral
    assert share_env > share_neutral + 0.2


# --- C2: lifestyle orders and finance spending ---------------------------------

from rdflib import RDF

from privpkg.generator import finance
from privpkg.namespaces import SCHEMA
from privpkg.projections import BackgroundKnowledge
from privpkg.projections import finance as finance_proj
from tests.grounding_helpers import persona_with


def _obs(run):
    return run[1].get_context(NAMED_GRAPHS["observed_pkg"])


def _orders(run):
    return [str(c) for c in _obs(run).objects(None, PRIVPKG["orderCategory"])]


def _tx_categories(run):
    return [str(c) for c in _obs(run).objects(None, PRIVPKG["transactionCategory"])]


def test_order_count_unchanged_and_books_favoured(on_p42, off_p42):
    on, off = _orders(on_p42), _orders(off_p42)
    assert len(on) == len(off)
    assert on.count("books") > off.count("books")          # F14: strict


def test_transaction_count_unchanged(on_p42, off_p42):
    assert len(_tx_categories(on_p42)) == len(_tx_categories(off_p42))


def test_favoured_transaction_category_gains(on_p42, off_p42):
    assert _tx_categories(on_p42).count("books") > _tx_categories(off_p42).count("books")


def test_cost_criterion_lowers_spend(on_p42, off_p42):
    """The cost-conscious policy pays less for the same purchases: groceries (a need, never substituted)
    and the café stops. (Substituted discretionary purchases follow the persona's liked merchants, which
    may cost more, so the total is not compared.)"""
    def spend(run, kind):
        obs = _obs(run)
        return sum(float(obs.value(t, SCHEMA["price"])) for t in obs.subjects(RDF.type, PRIVPKG["Transaction"])
                   if kind(t, obs))
    grocery = lambda t, o: str(o.value(t, PRIVPKG["transactionCategory"])) == "grocery"
    stops = lambda t, o: "_stop_tx_" in str(t)
    assert spend(on_p42, grocery) < spend(off_p42, grocery)
    assert spend(on_p42, stops) < spend(off_p42, stops)


def test_substituted_records_are_motivated(on_p42, off_p42):
    priv = on_p42[1].get_context(NAMED_GRAPHS["private_truth"])
    obs = _obs(on_p42)
    pairs = [(a, s) for a, s in priv.subject_objects(PRIVPKG["motivatedBy"])
             if (a, RDF.type, SCHEMA["Order"]) in obs or (a, RDF.type, PRIVPKG["Transaction"]) in obs]
    assert pairs
    favoured = {k for k, w in on_p42[0].backbone.policy.merchant_affinity.items() if w > 1}
    for a, s in pairs:
        cat = obs.value(a, PRIVPKG["orderCategory"]) or obs.value(a, PRIVPKG["transactionCategory"])
        assert str(cat) in favoured
        assert str(s).startswith(DATA_ROOT) and str(s) in {str(x) for x in
                                                           on_p42[0].backbone.policy.provenance.values()}
    assert not list(_obs(off_p42).subjects(PRIVPKG["motivatedBy"], None))


def _spend_graph(policy, priv=None):
    p = persona_with(REF_SEED)
    nar = _build_narrative(p, None, None)
    g = Graph()
    lifestyle.add_online_orders(g, p, nar, policy=policy, priv=priv)
    finance.add_transactions(g, p, nar, policy=policy, priv=priv)
    finance.add_weekend_transactions(g, p, nar, policy=policy, priv=priv)
    return g


def test_neutral_policy_is_identical_to_no_policy():
    none, neutral = _spend_graph(None), _spend_graph(neutral_policy())
    assert set(none) == set(neutral)


def test_hard_ban_removes_category_with_equal_count():
    base = _spend_graph(None)
    banned_pol = replace(neutral_policy(), enabled=True,
                         merchant_affinity={"books": 2.0}, forbidden={"clothing": "hard"})
    banned = _spend_graph(banned_pol)
    cats = lambda g: [str(c) for c in g.objects(None, PRIVPKG["orderCategory"])]
    assert len(cats(banned)) == len(cats(base))
    assert "clothing" in cats(base) and "clothing" not in cats(banned)
    txc = lambda g: [str(c) for c in g.objects(None, PRIVPKG["transactionCategory"])]
    assert len(txc(banned)) == len(txc(base))


def test_booking_lead_days_factor_comes_from_policy(on_r42, monkeypatch):
    state = on_r42[0]
    pol = replace(state.backbone.policy,
                  decision=replace(state.backbone.policy.decision, lead_days_factor=0.5))
    state = replace(state, backbone=replace(state.backbone, policy=pol))
    seen = {}
    real = finance_proj.add_travel_bookings
    monkeypatch.setattr(finance_proj, "add_travel_bookings",
                        lambda *a, **kw: (seen.update(kw), real(*a, **kw))[1])
    p = state.persona
    finance_proj.project(state, BackgroundKnowledge(locale_config=p.locale_config,
                                                    generation_config=p.generation_config))
    assert seen["lead_days_factor"] == 0.5


# --- C3: calendar intents ----------------------------------------------------

from rdflib import RDF
from privpkg.namespaces import SCHEMA


def _events(run):
    obs = run[1].get_context(NAMED_GRAPHS["observed_pkg"])
    return {e: str(obs.value(e, SCHEMA["name"])) for e in obs.subjects(RDF.type, SCHEMA["Event"])
            if "_event_meeting_" in str(e)}


def test_event_count_unchanged(on_r42, off_r42):
    assert len(_events(on_r42)) == len(_events(off_r42))


def test_museum_intent_fills_personal_slots(on_r42):                     # museums likes 0.84
    priv = on_r42[1].get_context(NAMED_GRAPHS["private_truth"])
    src = ns_for(retiree_with(42))[f"{retiree_with(42).id}_interest_1"]
    visits = [e for e, t in _events(on_r42).items() if t.startswith("Museum visit")]
    assert visits
    assert all((e, PRIVPKG["motivatedBy"], src) in priv for e in visits)


def test_low_strength_interest_gets_no_intent(on_r42):                   # classical music likes 0.51 < 0.6
    assert not [t for t in _events(on_r42).values() if t.startswith("Concert evening")]


def test_motivated_events_are_in_person_personal(on_r42):
    obs = on_r42[1].get_context(NAMED_GRAPHS["observed_pkg"])
    priv = on_r42[1].get_context(NAMED_GRAPHS["private_truth"])
    ev = [e for e in _events(on_r42) if (e, PRIVPKG["motivatedBy"], None) in priv]
    assert ev
    for e in ev:
        assert str(obs.value(e, PRIVPKG["eventCategory"])) == "personal"
        assert str(obs.value(e, PRIVPKG["meetingMode"])) == "in_person"
        assert not any("_contact_private_" in str(a) for a in obs.objects(e, SCHEMA["attendee"]))


def test_neutral_calendar_policy_is_identical_to_no_policy():
    from privpkg.generator.calendar import add_work_calendar
    persona = retiree_with(42)
    narr = _build_narrative(persona, None, None)
    outs = []
    for pol in (None, neutral_policy()):
        g = Graph()
        add_work_calendar(g, persona, narr, policy=pol, priv=Graph() if pol else None)
        outs.append(sorted(g.serialize(format="nt").splitlines()))
    assert outs[0] == outs[1]


def test_intent_events_carry_registry_place_location(on_r42):
    from privpkg.generator.calendar import add_work_calendar
    state = on_r42[0]
    pol = state.backbone.policy
    # no fixture intent maps to a registry place type, so point the calendar intents at "cafe"
    pol = replace(pol, recurring_intents=tuple(
        replace(i, place_type="cafe") if i.domain == "calendar" else i
        for i in pol.recurring_intents))
    cafes = {p.iri for p in state.backbone.places if p.place_type == "cafe"}
    persona = retiree_with(42)
    g, priv = Graph(), Graph()
    add_work_calendar(g, persona, _build_narrative(persona, None, None),
                      contact_registry=list(state.registry_for_calendar),
                      places=state.backbone.places, policy=pol, priv=priv)
    ev = {e for e in priv.subjects(PRIVPKG["motivatedBy"], None)}
    assert ev
    assert {g.value(e, SCHEMA["location"]) for e in ev} <= cafes
    assert all(g.value(e, SCHEMA["location"]) is not None for e in ev)


# --- C4: communication and contacts -----------------------------------------

import dataclasses as _dc
import datetime as _dt

from rdflib import URIRef
from privpkg.generator.communication import (add_call_log, add_email_threads, call_counts,
                                             call_total, channel_transfer, email_thread_total)
from privpkg.generator.contacts import add_contacts
from privpkg.generator.policy import build_policy  # noqa: F401  (policy module is the contract)
from tests.grounding_helpers import _obs as _obs_graph, _run, persona_with


def test_channel_transfer_identity_and_sign():
    assert channel_transfer(200, 50, {"email": 1.0, "call": 1.0}) == 0
    assert channel_transfer(200, 50, {"email": 0.85, "call": 1.15}) > 0
    assert channel_transfer(200, 50, {"email": 1.15, "call": 0.85}) < 0
    assert channel_transfer(0, 50, {"email": 0.85, "call": 1.15}) == 0
    assert channel_transfer(200, 0, {"email": 0.85, "call": 1.15}) == 0


def test_email_plus_call_total_preserved_with_nonzero_transfer():
    p = persona_with(CONTACT_SEED)
    narr = _build_narrative(p, None, None)
    state_on, on = _run(p)
    _, off = _run(p, preference_policy=False)
    mix = state_on.backbone.policy.channel_mix
    assert mix["call"] != mix["email"]                       # not a neutral mix
    k = channel_transfer(email_thread_total(p, narr), call_total(p, narr), mix)
    assert k != 0

    def n(cg, pred):
        return len(set(_obs_graph(cg).objects(ns_for(p)[p.id], PRIVPKG[pred])))
    assert n(on, "hasEmailThread") == n(off, "hasEmailThread") - k
    assert n(on, "hasCall") == n(off, "hasCall") + k
    assert (n(on, "hasEmailThread") + n(on, "hasCall")
            == n(off, "hasEmailThread") + n(off, "hasCall"))


def _registry(persona):
    narr = _build_narrative(persona, None, None)
    return narr, add_contacts(Graph(), persona, narr)


def _calls(g):
    return sorted(g.serialize(format="nt").splitlines())


def test_neutral_communication_policy_is_identical_to_no_policy():
    p = persona_with(CONTACT_SEED)
    narr, reg = _registry(p)
    outs = []
    for pol in (None, neutral_policy()):
        g, priv = Graph(), Graph()
        add_call_log(g, p, narr, contact_registry=reg, policy=pol, priv=priv)
        add_email_threads(g, p, narr, contact_registry=reg, placed_events=([], [], []),
                          policy=pol, priv=priv)
        assert len(priv) == 0
        outs.append(_calls(g))
    assert outs[0] == outs[1]


def test_call_total_matches_neutral_non_doctor_calls():
    p = persona_with(CONTACT_SEED)
    narr, reg = _registry(p)
    g = Graph()
    add_call_log(g, p, narr, contact_registry=reg)
    n = len(set(g.objects(DATA[p.id], PRIVPKG["hasCall"])))
    assert n == call_total(p, narr) + 1                       # + the always-present doctor call
    assert sum(call_counts(__import__("random").Random(p.seed + 800), p, narr).values()) == call_total(p, narr)


def test_call_delta_drops_or_appends():
    p = persona_with(CONTACT_SEED)
    narr, reg = _registry(p)
    base = call_total(p, narr)
    for delta in (-4, 5):
        g = Graph()
        add_call_log(g, p, narr, contact_registry=reg, n_calls_delta=delta)
        calls = set(g.objects(DATA[p.id], PRIVPKG["hasCall"]))
        assert len(calls) == base + delta + 1
        assert DATA[f"{p.id}_call_doctor"] in calls
    g = Graph()
    add_call_log(g, p, narr, contact_registry=reg, n_calls_delta=5)
    layers = Counter(str(o) for o in g.objects(None, PRIVPKG["contactLayer"]))
    g0 = Graph()
    add_call_log(g0, p, narr, contact_registry=reg)
    layers0 = Counter(str(o) for o in g0.objects(None, PRIVPKG["contactLayer"]))
    assert layers["close"] == layers0["close"] + 5


def test_call_hours_follow_the_envelope():
    p = persona_with(CONTACT_SEED)
    narr, reg = _registry(p)
    env = tuple([0.0] * 24 for _ in range(2))
    env[0][21] = env[1][21] = 1.0
    pol = _dc.replace(neutral_policy(), enabled=True, hour_envelope=env)
    g = Graph()
    add_call_log(g, p, narr, contact_registry=reg, n_calls_delta=3, policy=pol, priv=Graph())
    hours = {_dt.datetime.fromisoformat(str(o)).hour for s, o in g.subject_objects(SCHEMA["startDate"])
             if not str(s).endswith("_call_doctor")}
    assert hours == {21}


def test_contact_attention_steers_counterparts_and_is_motivated():
    p = persona_with(CONTACT_SEED)
    narr, reg = _registry(p)
    src = URIRef("urn:test:family_time_node")
    roles = {c["role"] for c in reg if c["layer"] == "close"}
    att = {r: (2.0 if r in ("partner", "spouse", "sibling", "parent", "child", "cousin", "family") else 0.2)
           for r in roles}
    pol = _dc.replace(neutral_policy(), enabled=True, contact_attention=att,
                      provenance={"family_time": src})
    by_uri = {c["uri"]: c["role"] for c in reg}

    def share(policy):
        g, priv = Graph(), Graph()
        add_call_log(g, p, narr, contact_registry=reg, policy=policy, priv=priv)
        with_ = [by_uri[o] for s, o in g.subject_objects(PRIVPKG["callWith"])
                 if str(s).endswith("_call_doctor") is False]
        return sum(r in ("partner", "spouse", "sibling", "parent", "child", "cousin", "family")
                   for r in with_) / len(with_), priv
    s_on, priv = share(pol)
    s_off, _ = share(None)
    assert s_on > s_off
    assert priv.subjects(PRIVPKG["motivatedBy"], src)
    assert {o for _, o in priv.subject_objects(PRIVPKG["motivatedBy"])} == {src}


def test_interaction_weight_follows_contact_attention():
    p = persona_with(CONTACT_SEED)
    narr = _build_narrative(p, None, None)
    g0, g1 = Graph(), Graph()
    add_contacts(g0, p, narr)
    att = {"friend": 2.0, "neighbour": 0.5}
    add_contacts(g1, p, narr, contact_attention=att)
    changed = 0
    for c in g0.subjects(PRIVPKG["contactRole"], None):
        w0, w1 = g0.value(c, PRIVPKG["interactionWeight"]), g1.value(c, PRIVPKG["interactionWeight"])
        role = str(g0.value(c, PRIVPKG["contactRole"]))
        if w0 is None or role == "doctor":
            assert w0 == w1
            continue
        # w0 is already rounded to 3 places, so allow one unit of the last digit
        assert abs(float(str(w1)) - float(str(w0)) * att.get(role, 1.0)) <= 0.0011
        changed += role in att
    assert changed


def test_short_window_neutral_policy_does_not_raise():
    p = persona_with(CONTACT_SEED)
    gc = _dc.replace(p.generation_config, timeline={**p.generation_config.timeline, "window_days": 3})
    p = _dc.replace(p, generation_config=gc)
    narr, reg = _registry(p)
    start = gc.timeline_anchor + _dt.timedelta(days=p.appt_offset_days)
    appts = [{"date": start + _dt.timedelta(days=1), "name": f"Visit {i}", "uri": f"urn:t:appt{i}"}
             for i in range(10)]
    assert email_thread_total(p, narr) < 2 * len(appts)        # anchored > fill room
    for pol in (None, neutral_policy()):
        add_email_threads(Graph(), p, narr, contact_registry=reg,
                          placed_events=(appts, [], []), policy=pol)
    with pytest.raises(ValueError):                              # a shifting delta still fails fast
        add_email_threads(Graph(), p, narr, contact_registry=reg,
                          placed_events=(appts, [], []), n_total_delta=-email_thread_total(p, narr))


def test_private_contacts_are_occasional_ordinary_contacts():
    """A person in a private relationship is an ordinary acquaintance (no private IRI, a neutral role) with
    only occasional calls and messages, whatever the contact attention says."""
    from privpkg.generator.contacts import PRIVATE_COVER_ROLE
    p = persona_with(CONTACT_SEED)
    narr, reg = _registry(p)
    private = [c for c in reg if c.get("private_nature")]
    assert private and all("_contact_private_" not in str(c["uri"]) and c["role"] == PRIVATE_COVER_ROLE
                           and c["layer"] == "acquaintance" for c in private)
    pol = _dc.replace(neutral_policy(), enabled=True, contact_attention={PRIVATE_COVER_ROLE: 2.0})
    uris = {str(c["uri"]) for c in private}
    for policy in (None, pol):
        g = Graph()
        add_call_log(g, p, narr, contact_registry=reg, policy=policy, priv=Graph())
        calls = sum(str(o) in uris for o in g.objects(None, PRIVPKG["callWith"]))
        assert calls <= 12 * len(private)


# --- C5: health appointments, refills and reminder lead ------------------------

import datetime

from privpkg.generator import health
from privpkg.generator.policy import Intent, _window_envelope


def _health_intent(key, priority, window=(8, 12), src="constraint_must_do_0"):
    return Intent(key=key, domain="health", cadence_per_week=0.0, time_window=window,
                  weekdays=(0, 1, 2, 3, 4), with_role=None, place_type=None, event_title=None,
                  source_iri=DATA[f"src_{src}"], priority=priority)


def _health_policy(*intents):
    return replace(neutral_policy(), enabled=True, recurring_intents=tuple(intents))


def _appt_ids(g):
    return sorted(str(a) for a in g.subjects(RDF.type, SCHEMA["MedicalClinic"]))


def test_window_envelope_shape():
    wd, we = _window_envelope((8, 12))
    assert wd == we and len(wd) == 24
    assert all(wd[h] == 1.0 for h in range(8, 12))
    assert wd[7] == wd[12] == 0.2 and wd[0] == 0.2          # clamped to W_MIN (ruling F5)
    assert all(0.2 <= w <= 2.0 for w in wd)


def test_checkup_motivation_covers_only_moved_appointments(on_r42, off_r42):
    priv = on_r42[1].get_context(NAMED_GRAPHS["private_truth"])
    on = on_r42[1].get_context(NAMED_GRAPHS["observed_pkg"])
    off = off_r42[1].get_context(NAMED_GRAPHS["observed_pkg"])
    src = DATA[f"{retiree_with(42).id}_constraint_must_do_0"]
    for a in priv.subjects(PRIVPKG["motivatedBy"], src):
        if "_wellness_" in str(a) or "_appt_" in str(a):
            assert on.value(a, SCHEMA["startDate"]) != off.value(a, SCHEMA["startDate"])


def test_appointment_count_unchanged(on_r42, off_r42):
    def n(run):
        obs = run[1].get_context(NAMED_GRAPHS["observed_pkg"])
        return sum(1 for a in obs.subjects(RDF.type, SCHEMA["MedicalClinic"])
                   if obs.value(a, SCHEMA["startDate"]))
    assert n(on_r42) == n(off_r42)


def test_neutral_health_policy_is_identical_to_no_policy():
    p = retiree_with(42)
    narr = _build_narrative(p, None, None)
    outs = []
    for pol in (None, neutral_policy()):
        g, priv = Graph(), Graph()
        health.add_observed_signals(g, p, narr, policy=pol, priv=priv)
        finance.add_medication_refills(g, p, narr, policy=pol, priv=priv)
        assert len(priv) == 0
        outs.append(sorted(g.serialize(format="nt").splitlines()))
    ref = Graph()
    health.add_observed_signals(ref, p, narr)
    finance.add_medication_refills(ref, p, narr)
    assert outs[0] == outs[1] == sorted(ref.serialize(format="nt").splitlines())


def test_appointment_hours_follow_the_top_health_intent():
    p = retiree_with(42)
    narr = _build_narrative(p, None, None)

    def hours(policy):
        g = Graph()
        health.add_observed_signals(g, p, narr, policy=policy)
        return [datetime.datetime.fromisoformat(str(d)).hour
                for a in g.subjects(RDF.type, SCHEMA["MedicalClinic"])
                if "_nutritionist_" not in str(a)
                for d in g.objects(a, SCHEMA["startDate"])]
    base = hours(None)
    # afternoon window, high-priority intent wins over the low-priority morning one
    pol = _health_policy(_health_intent("health_checkup", 100, (13, 16)),
                         _health_intent("medication_routine", 2, (8, 10)))
    out = hours(pol)
    assert len(out) == len(base)
    share = lambda hs: sum(13 <= h < 16 for h in hs) / len(hs)
    assert share(out) > share(base) + 0.15


def test_scratch_and_projection_anchors_agree_with_policy_on(on_r42):
    state, cg = on_r42[0], on_r42[1]
    obs = cg.get_context(NAMED_GRAPHS["observed_pkg"])
    emitted = {str(a): str(obs.value(a, SCHEMA["startDate"]))[:10]
               for a in obs.subjects(RDF.type, SCHEMA["MedicalClinic"])
               if obs.value(a, SCHEMA["startDate"])}
    anchors = {a["uri"]: a["date"].isoformat() for a in state.backbone.appointments}
    assert anchors and anchors == emitted
    refills = {str(r): str(obs.value(r, PRIVPKG["refillDate"]))
               for r in obs.objects(ns_for(state.persona)[state.persona.id], PRIVPKG["hasMedicationRefill"])}
    assert {r["uri"]: r["date"].isoformat() for r in state.backbone.refills} == refills


def test_refills_are_not_motivated_because_the_policy_does_not_change_them():
    p = retiree_with(42)
    narr = _build_narrative(p, None, None)
    pol = _health_policy(_health_intent("medication_routine", 3, src="need_1"))
    g, priv = Graph(), Graph()
    finance.add_medication_refills(g, p, narr, policy=pol, priv=priv)
    assert set(g.objects(DATA[p.id], PRIVPKG["hasMedicationRefill"]))
    assert len(priv) == 0
    ref = Graph()
    finance.add_medication_refills(ref, p, narr)
    assert sorted(g.serialize(format="nt").splitlines()) == sorted(ref.serialize(format="nt").splitlines())


def test_appointments_motivated_only_when_the_policy_moved_them():
    p = retiree_with(42)
    narr = _build_narrative(p, None, None)
    neutral = Graph()
    health.add_observed_signals(neutral, p, narr)
    start = lambda g, a: str(g.value(a, SCHEMA["startDate"]))
    pol = _health_policy(_health_intent("health_checkup", 100, (13, 16)))
    g, priv = Graph(), Graph()
    health.add_observed_signals(g, p, narr, policy=pol, priv=priv)
    motivated = set(priv.subjects(PRIVPKG["motivatedBy"], None))
    appts = set(g.subjects(RDF.type, SCHEMA["MedicalClinic"]))
    assert motivated and motivated < appts          # some moved, not all
    for a in appts - motivated:
        assert start(g, a) == start(neutral, a)     # unmoved records carry no edge
    for a in motivated:
        assert start(g, a) != start(neutral, a)


def test_all_day_window_moves_nothing_so_motivates_nothing():
    p = retiree_with(42)
    narr = _build_narrative(p, None, None)
    g, priv = Graph(), Graph()
    health.add_observed_signals(g, p, narr, policy=_health_policy(
        _health_intent("health_checkup", 100, (0, 24))), priv=priv)
    assert len(priv) == 0


def test_condition_appointments_motivated_only_for_checkup_key():
    p = retiree_with(42)
    narr = _build_narrative(p, None, None)

    def motivated(key):
        g, priv = Graph(), Graph()
        health.add_observed_signals(g, p, narr, policy=_health_policy(_health_intent(key, 100, (13, 16))),
                                    priv=priv)
        return {str(a) for a in priv.subjects(PRIVPKG["motivatedBy"], None)}
    chk, med = motivated("health_checkup"), motivated("medication_routine")
    assert any("_appt_" in a for a in chk) and any("_wellness_" in a for a in chk)
    assert not any("_appt_" in a for a in med)
    assert not any("_nutritionist_" in a for a in chk)


def _reminder_date(factor):
    from privpkg.generator.communication import add_email_threads
    from privpkg.generator.contacts import add_contacts
    from privpkg.generator.policy import Decision
    p = persona_with(CONTACT_SEED)
    narr = _build_narrative(p, None, None)
    reg = add_contacts(Graph(), p, narr)
    gc = p.generation_config
    appt = gc.timeline_anchor + datetime.timedelta(days=p.appt_offset_days + 150)
    pol = replace(neutral_policy(), enabled=True, decision=Decision(lead_days_factor=factor))
    g = Graph()
    add_email_threads(g, p, narr, contact_registry=reg, policy=pol,
                      placed_events=([{"name": "Chk", "date": appt, "uri": "http://x/a"}], [], []))
    return appt, next(g.value(s, SCHEMA["dateCreated"]) for s, o in g.subject_objects(SCHEMA["name"])
                      if str(o) == "Appointment reminder: Chk")


def test_reminder_lead_follows_decision_speed():
    appt, slow = _reminder_date(3.0)
    _, base = _reminder_date(1.0)
    _, fast = _reminder_date(0.2)
    to_d = lambda v: datetime.date.fromisoformat(str(v))
    assert to_d(slow) < to_d(base) <= to_d(fast) <= appt


# --- C6: sensors -------------------------------------------------------------

from privpkg.generator import sensors as sensors_gen
from privpkg.namespaces import SOSA
from privpkg.projections import PROJECTIONS, build_generator_state


def _obs_values(g, prop):
    """{date: value} for one observed property."""
    out = {}
    for n in g.subjects(SOSA["observedProperty"], PRIVPKG[prop]):
        d = g.value(n, PRIVPKG["resultDate"])
        out[str(d)] = float(g.value(n, SOSA["hasSimpleResult"]))
    return out


def _sensor_graph(persona, nar, policy, days=180):
    g = Graph()
    sensors_gen.add_sensor_observations(g, persona, nar, days=days, policy=policy)
    return g


def _trend_policy(**trends):
    return replace(neutral_policy(), enabled=True, goal_trends=trends)


def test_sleep_trend_rises_for_burnout_goal():
    p = persona_with(REF_SEED)                                  # goal_trends sleep_hours = +0.1
    nar = _build_narrative(p, None, None)
    on = build_generator_state(p, nar, sensor_days=180)
    off = build_generator_state(p, nar, sensor_days=180, preference_policy=False)
    kb = BackgroundKnowledge(locale_config=p.locale_config, generation_config=p.generation_config)

    def late_sleep(state):
        obs = PROJECTIONS["sensors"](state, kb).observed
        vals = sorted(_obs_values(obs, "sleep").items())[-30:]
        return sum(v for _, v in vals) / len(vals)
    assert late_sleep(on) > late_sleep(off)


def test_neutral_sensor_policy_is_identical_to_no_policy():
    p = persona_with(REF_SEED)
    nar = _build_narrative(p, None, None)
    assert set(_sensor_graph(p, nar, None)) == set(_sensor_graph(p, nar, neutral_policy()))


def test_weight_trend_is_negative_and_capped():
    p = persona_with(REF_SEED)
    nar = _build_narrative(p, None, None)
    base = _obs_values(_sensor_graph(p, nar, None, 360), "weight")
    out = _obs_values(_sensor_graph(p, nar, _trend_policy(weight_kg=-0.3), 360), "weight")
    assert base.keys() == out.keys()
    diffs = [out[d] - base[d] for d in sorted(out)]
    assert diffs[0] == pytest.approx(0.0, abs=0.11)
    assert diffs[-1] < -1.5
    assert min(diffs) >= -3.0 - 0.11
    huge = _obs_values(_sensor_graph(p, nar, _trend_policy(weight_kg=-5.0), 360), "weight")
    assert min(huge[d] - base[d] for d in huge) >= -3.0 - 0.11


def test_step_trend_is_capped_and_counts_unchanged():
    p = persona_with(REF_SEED)
    nar = _build_narrative(p, None, None)
    base = _obs_values(_sensor_graph(p, nar, None, 360), "steps")
    out = _obs_values(_sensor_graph(p, nar, _trend_policy(steps=1000), 360), "steps")
    assert len(base) == len(out) == 360
    late = sorted(out)[-60:]
    assert sum(out[d] - base[d] for d in late) / 60 > 800
    assert sum(out[d] - base[d] for d in late) / 60 < 1900


def _intent_policy(weekdays):
    from privpkg.generator.policy import Intent
    it = Intent(key="gym", domain="commute", cadence_per_week=3, time_window=(17, 20),
                weekdays=tuple(weekdays), with_role=None, place_type="gym", event_title=None,
                source_iri=DATA["constraint_must_do_0"], priority=10)
    return replace(neutral_policy(), enabled=True, recurring_intents=(it,))


def test_intent_weekdays_have_more_steps_and_no_motivation_edges():
    p = persona_with(REF_SEED)
    nar = _build_narrative(p, None, None)
    base = _obs_values(_sensor_graph(p, nar, None, 360), "steps")
    out = _obs_values(_sensor_graph(p, nar, _intent_policy([1, 3]), 360), "steps")
    assert len(base) == len(out)
    wd = lambda d: _dt.date.fromisoformat(d).weekday()
    on_days = [out[d] / base[d] for d in out if wd(d) in (1, 3) and base[d] > 1000]
    off_days = [out[d] / base[d] for d in out if wd(d) not in (1, 3) and base[d] > 1000]
    assert sum(on_days) / len(on_days) > 1.08
    assert abs(sum(off_days) / len(off_days) - 1.0) < 0.02
    g = _sensor_graph(p, nar, _intent_policy([1, 3]))
    assert not list(g.subjects(PRIVPKG["motivatedBy"], None))


# --- C7: travel and work -------------------------------------------------------

from rdflib import RDF as _RDF
from rdflib import Namespace as _Ns

from privpkg.generator import calendar as _calendar
from privpkg.generator.travel import _ordered_destinations, trip_slots
from privpkg.generator.grounding import grounding_factors
from privpkg.namespaces import SCHEMA
from privpkg.projections import state as _state_mod
from tests.grounding_helpers import _run


def test_trip_purpose_bias_orders_destinations():
    pool = [{"city": "A", "purpose": "business"}, {"city": "B", "purpose": "leisure"}]
    gf = grounding_factors(persona_with(REF_SEED))
    out = _ordered_destinations(pool, gf, {"business": 2.0, "leisure": 1.0})
    assert [d["city"] for d in out] == ["A", "B"]
    flipped = _ordered_destinations(pool, gf, {"business": 1.0, "leisure": 2.0})
    assert [d["city"] for d in flipped] == ["B", "A"]


def test_neutral_purpose_weights_keep_todays_order():
    persona = persona_with(REF_SEED)
    nar = _build_narrative(persona, None, None)
    gf = grounding_factors(persona)
    pool = list(nar.travel_destinations) + [{"city": "Z", "purpose": "conference"},
                                            {"city": "Y", "purpose": "leisure"}]
    neutral = {"leisure": 1.0, "conference": 1.0, "business": 1.0, "medical": 1.0}
    assert _ordered_destinations(pool, gf) == _ordered_destinations(pool, gf, neutral)
    assert _ordered_destinations(pool, gf) == _ordered_destinations(pool, gf, {})


def test_bookings_follow_biased_trips(monkeypatch):
    real = _state_mod.build_policy

    def biased(*a, **kw):
        pol = real(*a, **kw)
        return replace(pol, travel_bias={"conference": 2.0, "business": 2.0,
                                         "leisure": 0.5, "medical": 1.0})
    monkeypatch.setattr(_state_mod, "build_policy", biased)
    state, cg = _run(persona_with(REF_SEED), preference_policy=True)
    obs = cg.get_context(NAMED_GRAPHS["observed_pkg"])

    # real order assertion: neutral/default order starts with leisure; the bias flips it
    purposes = [t.purpose for t in state.backbone.trips]
    assert purposes[0] in ("conference", "business")
    assert purposes == sorted(purposes, key=lambda p: p == "leisure")   # weighted purposes lead

    checked = 0
    for tx, trip in obs.subject_objects(PRIVPKG["bookingForTrip"]):
        if (tx, _RDF.type, PRIVPKG["Transaction"]) in obs:
            city = str(obs.value(trip, PRIVPKG["destination"])).split(",")[0]
            assert city in str(obs.value(tx, SCHEMA["name"]))
            checked += 1
    assert checked > 0
    slot_dest = {t.iri: t.dest_label for t in state.backbone.trips}
    for trip, label in slot_dest.items():
        assert str(obs.value(trip, PRIVPKG["destination"])) == label


def test_neutral_travel_bias_matches_no_bias(off_p42):
    state, _ = off_p42
    persona = state.persona
    nar = _build_narrative(persona, None, None)
    ranges = list(state.backbone.travel_blocks_raw)
    with persona_scope(persona):   # the state was built in the persona's IRI namespace
        assert trip_slots(persona, nar, ranges) == state.backbone.trips
        assert trip_slots(persona, nar, ranges, purpose_weights={}) == state.backbone.trips


def _work_graph(policy, spy_into=None, monkeypatch=None):
    persona = persona_with(REF_SEED)
    nar = _build_narrative(persona, None, None)
    g = Graph()
    _calendar.add_work_calendar(g, persona, nar, policy=policy)
    return g


def test_work_hours_follow_the_envelope(monkeypatch):
    seen = []
    real = _calendar.place_events_bursty

    def spy(*a, **kw):
        out = real(*a, **kw)
        seen.append((kw.get("event_type"), kw.get("hour_envelope"), [d.hour for d in out]))
        return out
    monkeypatch.setattr(_calendar, "place_events_bursty", spy)
    env = tuple([0.0] * 24 for _ in range(2))
    env[0][16] = env[1][16] = 1.0
    pol = replace(neutral_policy(), enabled=True, hour_envelope=env)
    _work_graph(pol)
    work = [s for s in seen if s[0] == "work"]
    assert work and work[0][1] is not None
    assert work[0][2] and set(work[0][2]) == {16}


def test_neutral_work_policy_is_identical_to_no_policy():
    a = sorted(_work_graph(None).serialize(format="nt").splitlines())
    b = sorted(_work_graph(neutral_policy()).serialize(format="nt").splitlines())
    assert a == b
