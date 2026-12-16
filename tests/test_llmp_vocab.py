import pytest
from rdflib import URIRef

from privpkg.llmp_vocab import concept, labels
from privpkg.namespaces import BIO, LLMP, LLMPV, REL


def test_known_concepts_resolve():
    assert isinstance(concept("AgentTypeScheme", "NaturalPerson"), URIRef)
    assert concept("AgentTypeScheme", "NaturalPerson") == LLMPV["naturalPerson"]
    assert concept("BigFiveTraitScheme", "openness") == LLMPV["openness"]
    assert len(labels("PreferencePolarityScheme")) == 4


def test_label_variants_resolve_to_same_concept():
    expected = concept("GenderScheme", "nonBinary")
    for variant in ("non-binary", "Non Binary", "NON_BINARY", "NonBinary"):
        assert concept("GenderScheme", variant) == expected


def test_unknown_label_raises():
    with pytest.raises(KeyError, match="GenderScheme") as exc:
        concept("GenderScheme", "unicorn")
    assert "unicorn" in str(exc.value)


def test_unknown_scheme_raises():
    with pytest.raises(KeyError, match="NoSuchScheme"):
        concept("NoSuchScheme", "x")
    with pytest.raises(KeyError, match="NoSuchScheme"):
        labels("NoSuchScheme")


def test_namespaces_present():
    assert str(LLMP) == "https://w3id.org/llm-persona#"
    assert str(LLMPV) == "https://w3id.org/llm-persona/vocab/"
    assert str(BIO) == "http://purl.org/vocab/bio/0.1/"
    assert str(REL) == "http://purl.org/vocab/relationship/"
