"""Non-working archetypes (retiree) never get LLM-proposed 'work' calendar events."""
import copy
import dataclasses

from rdflib import RDF, Graph

from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
from privpkg.config.locale_config import get_locale
from privpkg.generator.calendar import add_work_calendar
from privpkg.generator.main import _build_narrative
from privpkg.generator.personas import PersonaFactory
from privpkg.namespaces import PRIVPKG, SCHEMA


def _categories(archetype: str) -> list[str]:
    p = PersonaFactory(seed=42, locale_config=get_locale("AT"),
                       generation_config=DEFAULT_GEN_CONFIG).generate_batch(1)[0]
    gc = copy.deepcopy(DEFAULT_GEN_CONFIG)
    gc.timeline.update({"anchor_date": "2024-06-01", "window_days": 365})
    p = dataclasses.replace(p, archetype=archetype, country_code="AT",
                            generation_config=gc, appt_offset_days=0)
    nar = _build_narrative(p, None, None)
    # Stub LLM output: every proposed meeting is labelled "work".
    nar.meetings = [{"title": "Project sync", "category": "work"},
                    {"title": "Planning call", "category": "work"}]
    g = Graph()
    add_work_calendar(g, p, nar)
    return [str(g.value(e, PRIVPKG["eventCategory"]))
            for e in g.subjects(RDF.type, SCHEMA["Event"])]


def test_retiree_llm_work_events_become_personal():
    cats = _categories("retiree")
    assert cats
    assert "work" not in cats
    assert set(cats) == {"personal"}


def test_working_archetype_keeps_llm_work_events():
    cats = _categories("academic_researcher")
    assert cats.count("work") > 0
