"""The calibration register must describe the configuration that exists.

A register of sources is only worth having if it cannot quietly drift from the
parameters it claims to describe. These tests bind the two together: every
top-level block of `generation.yaml` must be covered, every `parameterPath`
must resolve in the YAML, and a group that claims to be `calibrated` must name
a source that carries a citation.

They do not check that a citation is *true* — no test can. What they prevent is
the failure mode this register was written to end: a number with no recorded
provenance passing as a calibrated one.
"""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from rdflib import Graph, Namespace, RDF
from rdflib.namespace import DCTERMS, RDFS

REPO = Path(__file__).resolve().parent.parent
PKGC = Namespace("https://w3id.org/synthpkg/config/")

VALID_STATUS = {"calibrated", "derived", "design-choice", "unverified"}


@pytest.fixture(scope="module")
def register() -> Graph:
    g = Graph()
    g.parse(str(REPO / "ontology" / "calibration.ttl"), format="turtle")
    return g


@pytest.fixture(scope="module")
def config() -> dict:
    with open(REPO / "privpkg" / "config" / "generation.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def _groups(g: Graph):
    return list(g.subjects(RDF.type, PKGC.ParameterGroup))


def test_every_top_level_config_block_is_covered(register, config):
    """No block of generation.yaml may be silent about where it came from."""
    covered = {str(p).split(".")[0]
               for group in _groups(register)
               for p in register.objects(group, PKGC.parameterPath)}
    missing = sorted(set(config) - covered)
    assert missing == [], f"config blocks with no calibration entry: {missing}"


def test_every_parameter_path_resolves(register, config):
    """A path that no longer exists means the config moved and the register did not."""
    broken = []
    for group in _groups(register):
        for path in register.objects(group, PKGC.parameterPath):
            node = config
            for part in str(path).split("."):
                if not isinstance(node, dict) or part not in node:
                    broken.append(str(path))
                    break
                node = node[part]
    assert broken == [], f"parameterPath values that do not resolve: {sorted(set(broken))}"


def test_status_is_one_of_the_four(register):
    bad = [(str(g), str(s)) for g in _groups(register)
           for s in register.objects(g, PKGC.calibrationStatus)
           if str(s) not in VALID_STATUS]
    assert bad == [], f"unknown calibration status: {bad}"


def test_every_group_has_exactly_one_status(register):
    for group in _groups(register):
        statuses = list(register.objects(group, PKGC.calibrationStatus))
        assert len(statuses) == 1, f"{group} has {len(statuses)} statuses"


def test_calibrated_groups_name_a_cited_source(register):
    """`calibrated` is the strongest claim the register makes; it has to be backed."""
    unbacked = []
    for group in _groups(register):
        if str(next(register.objects(group, PKGC.calibrationStatus))) != "calibrated":
            continue
        sources = list(register.objects(group, PKGC.calibratedBy))
        if not sources:
            unbacked.append(f"{group} claims calibrated with no source")
            continue
        for src in sources:
            if not list(register.objects(src, DCTERMS.bibliographicCitation)):
                unbacked.append(f"{src} has no bibliographicCitation")
    assert unbacked == [], "\n".join(unbacked)


def test_every_source_is_declared_and_labelled(register):
    """A source referenced by a group must be a described source, not a bare IRI."""
    declared = set(register.subjects(RDF.type, PKGC.CalibrationSource))
    referenced = {o for g in _groups(register)
                  for o in register.objects(g, PKGC.calibratedBy)}
    assert referenced <= declared, (
        f"undeclared sources: {sorted(str(s) for s in referenced - declared)}")
    unlabelled = [str(s) for s in declared if not list(register.objects(s, RDFS.label))]
    assert unlabelled == [], f"sources with no label: {unlabelled}"


def test_unsourced_groups_say_why(register):
    """design-choice and unverified must explain themselves in a comment.

    Without this the two statuses become a way to silence the check rather
    than a way to record a decision.
    """
    silent = []
    for group in _groups(register):
        status = str(next(register.objects(group, PKGC.calibrationStatus)))
        if status not in {"design-choice", "unverified"}:
            continue
        comments = [str(c) for c in register.objects(group, RDFS.comment)]
        if not comments or len(comments[0]) < 60:
            silent.append(str(group))
    assert silent == [], f"unsourced groups with no explanation: {silent}"


def test_the_instantiation_points_at_the_register():
    """A dataset must carry a resolvable pointer to its own calibration."""
    from privpkg.generator.instantiation import (PKGC as GEN_PKGC,
                                                 add_instantiation_description,
                                                 instantiation_iri)

    g = Graph()
    add_instantiation_description(g, "testhash", locales=("AT",))
    pointer = list(g.objects(instantiation_iri("testhash"),
                             GEN_PKGC.calibrationRegister))
    assert len(pointer) == 1, "instantiation does not name its calibration register"


def test_register_conforms_to_its_shapes(register):
    """SHACL is the machine-readable form of the rules above, and ships with
    the ontology so a third party can check a register they wrote themselves."""
    pyshacl = pytest.importorskip("pyshacl")
    shapes = Graph()
    shapes.parse(str(REPO / "ontology" / "shapes-config.ttl"), format="turtle")
    conforms, _graph, text = pyshacl.validate(register, shacl_graph=shapes,
                                              advanced=True)
    assert conforms, text
