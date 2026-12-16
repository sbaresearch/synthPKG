"""Map helpers (viewer/static/graph.js) under Node: forces, captions, badges, position carry-over."""
from tests.jsharness import run_js




def test_display_label_falls_back_to_type():
    got = run_js("""out([
  G.displayLabel({ id: 'https://w3id.org/pkg/persona_001/persona_001_obs_17', label: 'persona_001_obs_17', type: 'Observation' }),
  G.displayLabel({ id: 'https://w3id.org/pkg/persona_001#persona_001_tx_3/', label: 'persona_001_tx_3', type: 'Transaction' }),
  G.displayLabel({ id: 'https://w3id.org/pkg/persona_001', label: 'Nicolas Leopold', type: 'Persona' }),
  G.displayLabel({ id: 'https://x/y/untyped_9', label: 'untyped_9' }),
  G.displayLabel({ id: 'https://x/y/z', label: '', type: 'Place' })]);""", G="graph.js")
    assert got == ["Observation", "Transaction", "Nicolas Leopold", "untyped_9", "Place"]


def test_show_text_level_of_detail():
    got = run_js("""
const st = { hover: 'h', matches: new Set(['m']), highlight: new Set(), big: true };
out([G.showText({ id: 'a' }, 1.0, st), G.showText({ id: 'a' }, 1.6, st), G.showText({ id: 'a', type: 'Persona' }, 0.2, st),
     G.showText({ id: 'h' }, 0.2, st), G.showText({ id: 'm' }, 0.2, st), G.showText({ id: 'a' }, 1.0, { ...st, big: false }),
     G.showText({ id: 'a' }, 0.5, { ...st, big: false }), G.showText({ id: 'o', owner: true }, 0.1, st)]);
""", G="graph.js")
    assert got == [False, True, True, True, True, True, False, True]




def test_mark_fans_hides_repeated_predicates():
    got = run_js("""
const links = Array.from({length: 7}, (_, i) => ({source: 'P', target: 'x' + i, predicate: 'p'}));
links.push({source: 'P', target: 'y', predicate: 'q'});
G.markFans(links);
out([links[0].hideLabel, links[6].hideLabel, links[7].hideLabel]);
""", G="graph.js")
    assert got == [True, True, False]


def test_more_badge():
    got = run_js("""
const owner = {x: 0, y: 0, owner: true, more: 3}, plain = {x: 0, y: 0, degree: 4};
out([G.moreBadge(owner, 20, 1), G.moreBadge(plain, 20, 1), G.moreBadge({...owner, more: 0}, 20, 1),
     G.hitBadge(G.moreBadge(owner, 20, 1), 16, 16), G.hitBadge(G.moreBadge(owner, 20, 1), -15, -15), G.hitBadge(null, 0, 0)]);
""", G="graph.js")
    assert got == [{"x": 16, "y": 16, "br": 8}, None, None, True, False, False]




def test_hub_radius_and_caption():
    got = run_js("""out([G.radiusOf({kind: 'hub', triples: 0}), G.radiusOf({kind: 'hub', triples: 25}), G.radiusOf({kind: 'hub', triples: 1e6}),
     G.radiusOf({type: 'Persona'}), G.radiusOf({}), G.caption({kind: 'hub', label: 'work', triples: 47}),
     G.caption({kind: 'hub', label: 'calendar', triples: 4114, relations: 12}), G.caption({kind: 'hub', label: 'network', triples: 9, relations: 0})])""", G="graph.js")
    assert got[:5] == [18, 18, 18, 22, 15], "hubs are ordinary branches, not scaled by triples"
    assert got[5:] == ["work", "calendar", "network"], "the circle shows only the domain"
    full = run_js("out([G.hubCaption({label: 'calendar', triples: 4114, relations: 12}), G.hubCaption({label: 'work', triples: 47})])", G="graph.js")
    assert full == ["calendar · 12 relations · 4114 triples", "work · 47 triples"]


def test_link_style_tree_vs_non_tree():
    got = run_js("out([G.linkStyle({tree:true}, false), G.linkStyle({tree:true}, true), G.linkStyle({tree:false}, false)])", G="graph.js")
    assert got == [{"width": 1.2, "alpha": 1}, {"width": 0.5, "alpha": 0.35}, {"width": 0.4, "alpha": 0.25}]


def test_layout_helpers_gone():
    got = run_js("out(['collideForce','carryPositions','chargeStrength','linkDistance','linkStrength','keepBadge'].filter(k => k in G))", G="graph.js")
    assert got == []
