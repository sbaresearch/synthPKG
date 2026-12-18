"""Sidebar persona tree (viewer/static/personas.js): grouping, filter, HTML."""
from tests.jsharness import run_js

INFO = """const info = [
  {id: 'p1', country: 'DE', archetype: 'student', name: 'Zed'},
  {id: 'p2', country: 'AT', archetype: 'frequent traveler', name: 'Bob'},
  {id: 'p3', country: 'AT', archetype: 'student', name: 'Ann'},
  {id: 'p4', country: null, archetype: null, name: 'Nemo'},
];\n"""


def test_group_order():
    got = run_js(INFO + "out(P.groupPersonas(info, '').map((g) => [g.country, g.archetypes.map((a) => a.archetype)]))", P="personas.js")
    assert got == [["AT", ["frequent traveler", "student"]], ["DE", ["student"]], ["Other", ["Other"]]]


def test_group_filter_by_archetype():
    got = run_js(INFO + "out(P.groupPersonas(info, 'student').flatMap((g) => g.archetypes.flatMap((a) => a.personas.map((p) => p.id))))", P="personas.js")
    assert sorted(got) == ["p1", "p3"]


def test_group_filter_case_insensitive():
    got = run_js(INFO + "out(P.groupPersonas(info, 'AT').map((g) => g.country))", P="personas.js")
    assert "AT" in got
    got = run_js(INFO + "out(P.groupPersonas(info, 'at').map((g) => g.country))", P="personas.js")
    assert "AT" in got


def test_group_other_for_unparsed():
    got = run_js(INFO + "out(P.groupPersonas(info, '').at(-1))", P="personas.js")
    assert got["country"] == "Other" and got["archetypes"][0]["personas"] == [{"id": "p4", "name": "Nemo"}]


def test_html_selected_and_empty():
    out = run_js(INFO + "out(P.personasHtml(P.groupPersonas(info, ''), 'p3'))", P="personas.js")
    assert out.count("<details open>") >= 3
    assert 'data-pid="p3"' in out and out.count("chip on") == 1
    assert "No personas match." in run_js("out(P.personasHtml([], null))", P="personas.js")


def test_order_keeps_given_order_and_default_still_sorts():
    got = run_js(INFO + "out(P.groupPersonas(info, '', ['p3', 'p2', 'p4', 'p1']).map((g) => [g.country, g.archetypes.map((a) => a.archetype)]))", P="personas.js")
    assert got == [["AT", ["student", "frequent traveler"]], ["Other", ["Other"]], ["DE", ["student"]]]
    assert run_js(INFO + "out(P.groupPersonas(info, '', null).map((g) => g.country))", P="personas.js") == ["AT", "DE", "Other"]
