"""Portrait graph link: foaf:img in both graphs, activity private-only, card carries the image node."""
from __future__ import annotations

import pytest
from rdflib import RDF, XSD, ConjunctiveGraph, Graph, Literal
from rdflib.namespace import FOAF

from privpkg.card import check_card, write_card
from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
from privpkg.config.locale_config import get_locale
from privpkg.generator.main import _build_narrative, generate_persona
from privpkg.generator.personas import PersonaFactory
from privpkg.namespaces import DATA, DATA_ROOT, NAMED_GRAPHS, PRIVPKG, PROV, SCHEMA, ns_for
from privpkg.projections import PROJECTIONS, BackgroundKnowledge, build_generator_state


def _run(**kw):
    fac = PersonaFactory(seed=42, locale_config=get_locale("AT"),
                         generation_config=DEFAULT_GEN_CONFIG)
    p = fac.generate_batch(1)[0]
    nar = _build_narrative(p, None, None)
    state = build_generator_state(p, nar, sensor_days=7, **kw)
    kb = BackgroundKnowledge(locale_config=p.locale_config,
                             generation_config=p.generation_config)
    return p, PROJECTIONS["core"](state, kb)


def _nt(g):
    return sorted(g.serialize(format="nt").splitlines())


def test_none_mode_adds_nothing():
    p, res = _run(portrait="none", portrait_model="")
    _, base = _run()
    for g in (res.observed, res.private):
        assert (None, FOAF.img, None) not in g
    assert _nt(res.observed) == _nt(base.observed)
    assert _nt(res.private) == _nt(base.private)


def test_illustrated_links_in_both_graphs():
    p, res = _run(portrait="illustrated", portrait_model="python_avatars")
    me, img = DATA[p.id], DATA[f"{p.id}_portrait"]
    for g in (res.observed, res.private):
        assert (me, FOAF.img, img) in g
        assert (img, RDF.type, FOAF.Image) in g
        assert (img, SCHEMA.contentUrl,
                Literal("persona_portrait.svg", datatype=XSD.string)) in g
        assert (img, SCHEMA.encodingFormat,
                Literal("image/svg+xml", datatype=XSD.string)) in g
    act = DATA[f"{p.id}_portrait_activity"]
    assert (act, PRIVPKG.portraitBackend, Literal("illustrated", datatype=XSD.string)) in res.private
    assert (act, PRIVPKG.portraitModel, Literal("python_avatars", datatype=XSD.string)) in res.private


def test_photo_links_png():
    p, res = _run(portrait="photo", portrait_model="gpt-image-x")
    img = DATA[f"{p.id}_portrait"]
    act = DATA[f"{p.id}_portrait_activity"]
    assert (img, SCHEMA.contentUrl, Literal("persona_portrait.png", datatype=XSD.string)) in res.private
    assert (img, SCHEMA.encodingFormat, Literal("image/png", datatype=XSD.string)) in res.private
    assert (act, PRIVPKG.portraitModel, Literal("gpt-image-x", datatype=XSD.string)) in res.private


def test_activity_private_only():
    p, res = _run(portrait="illustrated", portrait_model="python_avatars")
    act = DATA[f"{p.id}_portrait_activity"]
    img = DATA[f"{p.id}_portrait"]
    assert (act, RDF.type, PROV.Activity) in res.private
    assert (act, PROV.generated, img) in res.private
    assert (act, None, None) not in res.observed
    assert (None, None, act) not in res.observed


@pytest.mark.filterwarnings("ignore:ConjunctiveGraph is deprecated:DeprecationWarning")
def test_card_carries_image_node(tmp_path):
    fac = PersonaFactory(seed=42, locale_config=get_locale("AT"),
                         generation_config=DEFAULT_GEN_CONFIG)
    p = fac.generate_batch(1)[0]
    cg = ConjunctiveGraph()
    generate_persona(p, cg, _build_narrative(p, None, None), sensor_days=7,
                     portrait="illustrated", portrait_model="python_avatars")
    priv = cg.get_context(NAMED_GRAPHS["private_truth"])
    obs = cg.get_context(NAMED_GRAPHS["observed_pkg"])
    me, img = ns_for(p)[p.id], ns_for(p)[f"{p.id}_portrait"]
    path = write_card(tmp_path, priv, me, observed=obs)
    card = Graph()
    card.parse(str(path), format="turtle")
    assert (me, FOAF.img, img) in card
    assert (img, RDF.type, FOAF.Image) in card
    assert (img, SCHEMA.contentUrl, None) in card
    assert (None, RDF.type, PROV.Activity) not in card
    assert not any(str(t).startswith(str(PRIVPKG)) and not str(t).startswith(DATA_ROOT)
                   for tr in card for t in tr)
    assert check_card(path).conforms


def test_invalid_mode_rejected():
    with pytest.raises(ValueError, match="sepia"):
        _run(portrait="sepia")


def test_portrait_persona_conforms_to_shapes_over_every_graph():
    """Regression: the portrait activity (private graph) once lacked the GenerationActivityShape keys."""
    pytest.importorskip("pyshacl")
    from privpkg.eval.shacl import shacl_violations
    for portrait, model in (("photo", "gpt-image-x"), ("illustrated", "python_avatars")):
        _, res = _run(portrait=portrait, portrait_model=model)
        everything = res.observed + res.private + res.annotations
        assert shacl_violations(everything) == 0
        # the private graph alone is what exposed the defect; observed-only validation cannot see it
        assert shacl_violations(res.private + res.annotations) == 0


def test_portrait_activity_carries_generation_metadata():
    _, res = _run(portrait="photo", portrait_model="gpt-image-x")
    act = next(res.private.subjects(RDF.type, PROV.Activity))
    for pred in ("generatorVersion", "generationSeed", "configHash", "narrativeMode", "ablationFlag"):
        assert (act, PRIVPKG[pred], None) in res.private
