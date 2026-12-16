import pytest
from rdflib import Graph

from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
from privpkg.config.locale_config import get_locale
from privpkg.generator import places
from privpkg.generator.iri import iri_slug
from privpkg.generator.lifestyle import add_location_visits
from privpkg.generator.main import _build_narrative
from privpkg.generator.personas import PersonaFactory


@pytest.mark.parametrize("raw,expected", [
    ("sports centre", "sports_centre"),
    ("walking destination", "walking_destination"),
    ("gym", "gym"), ("Type_2", "Type_2"), ("Café", "Café"), ("co-working", "co-working"),
    ("a/b&c", "a_b_c"), ("  ", "other"), ("", "other"), ("...", "other"),
])
def test_iri_slug(raw, expected):
    assert iri_slug(raw) == expected


def test_iri_slug_truncates():
    assert len(iri_slug("x" * 100)) == 40


def test_lifestyle_place_with_space_serialises(monkeypatch):
    p = PersonaFactory(seed=42, locale_config=get_locale("AT"),
                       generation_config=DEFAULT_GEN_CONFIG).generate_batch(1)[0]
    nar = _build_narrative(p, None, None)
    monkeypatch.setattr(
        places, "_routine_locations_from_persona",
        lambda persona, narrative: [{"name": "City Sports", "type": "sports centre",
                                     "street": "Hauptstrasse",
                                     "visit_frequency": "weekly"}])
    g = Graph()
    add_location_visits(g, p, nar)
    ttl = g.serialize(format="turtle")
    assert any("_geo_sports_centre_" in str(s) for s in g.subjects())
    assert "_addr_sports_centre_" in ttl
