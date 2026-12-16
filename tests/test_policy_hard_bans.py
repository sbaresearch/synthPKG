"""Hard bans (must_not_do) resolve through the vocabulary and bind every consumer."""
from __future__ import annotations

import dataclasses

from rdflib import Graph, URIRef

from privpkg.generator.policy import allowed, merchant_weight, place_weight
from privpkg.namespaces import NAMED_GRAPHS, PRIVPKG
from privpkg.policy_vocab import load_vocabulary

from .grounding_helpers import _run, retiree_with


def _banning(*texts):
    p = retiree_with(42)
    return dataclasses.replace(
        p, behaviour=dataclasses.replace(p.behaviour, must_not_do=tuple(texts)))


def test_banned_museum_and_walking_never_become_intents_or_events():
    p = _banning("museums", "walking")
    state, cg = _run(p)
    pol = state.backbone.policy
    assert pol.forbidden.get("museum") == "hard" and pol.forbidden.get("walking") == "hard"
    assert not [i for i in pol.recurring_intents if i.key in ("museum", "walking")]
    obs = cg.get_context(NAMED_GRAPHS["observed_pkg"])
    priv = cg.get_context(NAMED_GRAPHS["private_truth"])
    # schema.org is https in this vocabulary; an http IRI matches nothing and made this check vacuous
    titles = [str(o) for o in obs.objects(None, URIRef("https://schema.org/name"))]
    assert titles, "no schema:name in observed_pkg: the title filter below would pass vacuously"
    assert not [t for t in titles if t.startswith("Museum visit")]
    # nothing is motivated by a key the persona hard-banned
    banned_srcs = {t.source_iri for t in pol.mapped
                   if t.facet == "must_not_do"}
    assert banned_srcs
    for _, src in priv.subject_objects(PRIVPKG["motivatedBy"]):
        assert src not in banned_srcs
    # vocabulary resolution: walking maps to park; park survives only if another key keeps it
    vocab = load_vocabulary()
    for pt in vocab.activities["walking"].place_types:
        if pt in pol.banned_places:
            assert place_weight(pol, pt) == 0.0
    assert not allowed("walking", pol) and not allowed("museum", pol)


def test_hard_ban_target_zero_unless_kept_by_a_liked_key():
    p = _banning("walking")
    state, _ = _run(p)
    pol = state.backbone.policy
    kept = {x for t in pol.mapped if t.facet not in ("must_not_do", "should_not_do")
            and t.polarity not in ("dislikes", "avoids")
            for k in t.keys if k != "walking"
            for x in load_vocabulary().activities[k].place_types}
    for pt in load_vocabulary().activities["walking"].place_types:
        assert (place_weight(pol, pt) == 0.0) == (pt not in kept)


def test_merchant_weight_zero_for_banned_category_through_vocab():
    p = _banning("gardening")
    state, _ = _run(p)
    pol = state.backbone.policy
    for cat in load_vocabulary().activities["gardening"].merchant_categories:
        assert merchant_weight(pol, cat) == 0.0 or cat not in pol.banned_merchants
        assert cat in pol.banned_merchants or any(
            cat in load_vocabulary().activities[k].merchant_categories
            for t in pol.mapped if t.facet not in ("must_not_do", "should_not_do")
            for k in t.keys)


def test_museum_filter_prefix_is_the_configured_event_title():
    """The ban test filters on the prefix 'Museum visit'; it must be the title the policy config gives museum events."""
    from pathlib import Path
    import re
    yaml_text = (Path(__file__).resolve().parents[1] / "privpkg" / "config" / "preference_policy.yaml").read_text()
    assert re.search(r'event_title:\s*"Museum visit"', yaml_text)
