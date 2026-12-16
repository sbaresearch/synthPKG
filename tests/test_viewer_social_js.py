"""Social helpers (viewer/static/social.js) under Node: sorting and table HTML."""
from tests.jsharness import run_js

def test_social_sort_ties_and_zero_activity():
    got = run_js("""
const c = (id, name, calls, threads, events, layer, bridge) => ({id, name, layer, role: null, calls, threads, events, relationships: 0, domains: [], cross_persona: id === 'b', bridge});
const list = [c('a', 'Zoe', 0, 0, 0, null, 0), c('b', 'Ben <K>', 1, 1, 1, 'acquaintance', 3), c('c', 'Anna', 2, 0, 1, 'close', 4), c('d', 'Abe', 0, 0, 0, 'close', 1)];
out([S.sortContacts(list).map(x => x.id), S.sortContacts(list, 'name').map(x => x.id), S.sortContacts(list, 'layer').map(x => x.id),
     S.sortContacts(list, 'bridge').map(x => x.id), S.socialHtml(list, 'activity'), S.socialHtml([], 'activity')]);
""", S="social.js")
    assert got[0] == ["c", "b", "d", "a"], "activity desc (c and b tie at 3), ties by name"
    assert got[1] == ["d", "c", "b", "a"]
    assert got[2] == ["a", "b", "d", "c"], "missing layer sorts first as empty text, ties by name"
    assert got[3] == ["c", "b", "d", "a"]
    assert "Ben &lt;K&gt;" in got[4] and "cross-persona" in got[4] and 'class="cross"' in got[4] and "Activity ▼" in got[4]
    assert "No contacts" in got[5]
