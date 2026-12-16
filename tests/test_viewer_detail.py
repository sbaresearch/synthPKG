# tests/test_viewer_detail.py
"""DetailView.focus: relations, props, sources and domain filter of one node (no grouping)."""
import shutil
from pathlib import Path

import pytest

import viewer.detail as detail_module
from viewer.detail import DetailView
from viewer.graph import GraphStore

FIXTURES = Path(__file__).parent / "fixtures" / "viewer"
DATA = "https://w3id.org/synthpkg/data/AT_student/"
P1 = DATA + "persona_001"
OBS = ["observed"]


@pytest.fixture(scope="module")
def view():
    return DetailView(GraphStore(FIXTURES))


def _ids(part):
    return {n["id"].rsplit("/", 1)[-1] for n in part["nodes"]}


def test_bucket_logic_is_gone():
    for name in ("group_id", "parse_group_id", "GROUP_PREFIX", "DEFAULT_LIMIT", "DEFAULT_INLINE_MAX"):
        assert not hasattr(detail_module, name)
    for name in ("expand", "initial", "expand_all"):
        assert not hasattr(DetailView, name)


def test_persona_head_and_relations(view):
    part = view.focus(P1, OBS, None)
    assert part["node"]["degree"] == 9 and part["node"]["props"]["hasFullName"] == "Alice Fixture"
    assert {"persona_001_tx_0", "contact_shared", "persona_001_gadget"} <= _ids(part)


def test_sources_and_private_only_link(view):
    part = view.focus(P1, ["observed", "private"], None)
    assert next(l for l in part["links"] if l["predicate"] == "hasCondition")["source_graph"] == ["private"]
    assert sorted(next(l for l in part["links"] if l["predicate"] == "hasTransaction")["source_graph"]) == ["observed", "private"]
    assert sorted(part["node"]["source"]) == ["observed", "private"]


def test_background_context(view):
    part = view.focus(DATA + "contact_shared", ["observed", "background"], None)
    assert any(l["predicate"] == "worksFor" and l["source_graph"] == ["background"] for l in part["links"])


def test_domain_filter_excluding_all(view):
    part = view.focus(DATA + "persona_001_tx_0", OBS, "health")
    assert part["nodes"] == [] and part["total"] == 0 and part["node"]["degree"] == 0


def test_dpv_object_is_prop(view):
    part = view.focus(P1, ["private"], None)
    assert not [n for n in part["nodes"] if "dpv#" in n["id"]]
    cond = next(n for n in part["nodes"] if n["id"].endswith("persona_001_condition_0"))
    assert cond["props"]["hasSensitivityLevel"] == "SensitivePersonalData"


def test_geo_coordinates_are_inlined_as_place_props(tmp_path):
    d = tmp_path / "viewer"; shutil.copytree(FIXTURES, d)
    with open(d / "observed_pkg.ttl", "a") as f:
        f.write('\ndata:persona_001 synthpkg:visits data:place_x .\n'
                'data:place_x a schema:Place ; schema:name "Cafe" ; schema:geo data:geo_x .\n'
                'data:geo_x a schema:GeoCoordinates ; schema:latitude 47.5 ; schema:longitude 13.25 .\n')
    part = DetailView(GraphStore(d)).focus(P1, OBS, None)
    place = next(n for n in part["nodes"] if n["id"].endswith("place_x"))
    assert place["props"]["latitude"] == "47.5" and place["props"]["longitude"] == "13.25"
    assert not [l for l in part["links"] if l["predicate"] == "geo"]
