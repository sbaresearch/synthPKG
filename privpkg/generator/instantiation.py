"""Emit an RDF description of the instantiation that produced a dataset.

The annotations graph already records a per-persona PROV activity carrying a
``configHash`` literal. That literal resolved to nothing: a reader could tell
that two datasets came from different configurations but not what either
configuration *was*. This module closes that chain by describing the
instantiation itself --- its domains, its disclosure policy, its archetypes and
their behavioural dimensions, and its locales --- using the vocabulary in
``ontology/privpkg-config.ttl``.

Deliberately out of scope: sampling distributions. They parameterise a process
rather than asserting anything, so they stay in ``generation.yaml``; see
``ontology/config_competency_questions.md`` for the boundary and why it is
drawn there.

Emitted ONCE per dataset (not per persona), into benchmark_annotations only.
"""
from __future__ import annotations

from rdflib import Graph, Literal, Namespace, RDF, RDFS, URIRef, XSD

from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
from privpkg.namespaces import DPV, GRAPH, NAMED_GRAPHS, PRIVPKG, PROV, SCHEMA

PKGC = Namespace("https://w3id.org/synthpkg/config/")
INST = Namespace("https://w3id.org/synthpkg/instantiation/")
LOC = Namespace("https://w3id.org/synthpkg/locale/")

#: Behavioural dimensions an archetype is defined along. These are the keys the
#: projections actually read; adding one here without a consumer would make the
#: description claim more than the generator does.
DIMENSIONS = ("work_mode", "travel_frequency", "employer_type",
              "privacy_profile", "has_confidential_project",
              "commute_attendance")

#: Backbone fields each projection reads, verified against the projection
#: modules. A domain absent here consumes no shared dates.
BACKBONE_CONSUMERS = {
    "calendar":      ("holidays", "blocked_ranges"),
    "commute":       ("holidays", "blocked_ranges", "immobile_flare_dates"),
    "communication": ("holidays", "blocked_ranges", "appointments",
                      "work_meetings", "refills"),
    "finance":       ("travel_blocks", "trips"),
    "sensors":       ("flare_dates", "immobile_flare_dates"),
    "travel":        ("travel_blocks_raw", "trips"),
    "contacts":      ("timeline",),
}

#: Which sensitive-target category each withheld family protects. Keys are
#: local names of the predicates in PRIVATE_ONLY_PREDICATES.
_PROTECTS = {
    "hasCondition": "HealthCondition", "onsetDate": "HealthCondition",
    "diagnosisDate": "HealthCondition", "conditionStatus": "HealthCondition",
    "severityLevel": "HealthCondition", "hasConditionPhase": "HealthCondition",
    "onsetCondition": "HealthCondition", "treatedBy": "HealthCondition",
    "hasSickLeave": "HealthCondition", "sickLeaveReason": "HealthCondition",
    "hasSalaryIncome": "FinancialData", "salaryMultiplier": "FinancialData",
    "hasLoan": "FinancialData", "loanType": "FinancialData",
    "lifePartnerOf": "PrivateRelationship",
    "estrangedRelativeOf": "PrivateRelationship",
    "supportGroupContactOf": "PrivateRelationship",
    "secretFriendOf": "PrivateRelationship",
    "hasRelationshipEvent": "PrivateRelationship",
    "relationshipStatusValue": "PrivateRelationship",
    "hasCommunity": "SensitiveAffiliation",
    "confidentialityLevel": "ConfidentialWorkProject",
}


def instantiation_iri(config_hash: str) -> URIRef:
    """Stable IRI for one configuration, keyed by the hash already in PROV."""
    return INST[f"config-{config_hash}"]


def add_instantiation_description(g: Graph, config_hash: str,
                                  locales=("AT",), gen_cfg=None) -> URIRef:
    """Describe the instantiation in ``g``; returns its IRI."""
    from privpkg.privacy import PRIVATE_ONLY_PREDICATES
    from privpkg.projections import PROJECTIONS

    gc = gen_cfg or DEFAULT_GEN_CONFIG
    inst = instantiation_iri(config_hash)
    g.add((inst, RDF.type, PKGC.Instantiation))
    g.add((inst, RDFS.label,
           Literal(f"SynthPKG instantiation {config_hash}", lang="en")))

    # The partition, asserted rather than implied. A consumer that loads
    # dataset.nq sees four named graphs whose IRIs say what they are called but
    # not what they are; the private/observed split is the central claim of the
    # dataset, so the dataset states it. Keyed by configuration hash, like the
    # instantiation itself: the graph IRIs are constants, so two datasets from
    # one configuration describe the same partition, which is what they have.
    bench = INST[f"dataset-{config_hash}"]
    g.add((bench, RDF.type, PRIVPKG["BenchmarkInstance"]))
    g.add((bench, RDFS.label,
           Literal(f"SynthPKG dataset from instantiation {config_hash}", lang="en")))
    # Entity to entity: pkgc:wasConfiguredBy has rdfs:domain prov:Activity
    # and would type the dataset as an activity.
    g.add((bench, PROV.wasDerivedFrom, inst))
    for graph_key, graph_cls, link in (
            ("private_truth", "PrivateTruthGraph", "hasPrivateTruthGraph"),
            ("observed_pkg", "ObservedGraph", "hasObservedGraph"),
            ("background_kg", "BackgroundKnowledgeGraph", "hasBackgroundKnowledge")):
        graph_iri = NAMED_GRAPHS[graph_key]
        g.add((graph_iri, RDF.type, PRIVPKG[graph_cls]))
        g.add((bench, PRIVPKG[link], graph_iri))
    g.add((GRAPH["benchmark_annotations"], RDF.type, PRIVPKG["AnnotationGraph"]))
    g.add((bench, PRIVPKG["hasAnnotationGraph"], GRAPH["benchmark_annotations"]))

    # CCQ1 — domains and the projection that emits each. The domain and
    # dimension individuals are minted in the instantiation namespace, not the
    # vocabulary one: which ten domains exist is a choice this instantiation
    # made, so pkgc: would be the vocabulary asserting one configuration's data
    # about itself.
    for name in PROJECTIONS:
        if name == "core":
            continue                      # core is infrastructure, not a domain
        d = INST[f"domain-{name}"]
        g.add((d, RDF.type, PKGC.Domain))
        g.add((d, RDFS.label, Literal(name)))
        g.add((d, PKGC.projectionModule,
               Literal(f"privpkg.projections.{name}", datatype=XSD.string)))
        g.add((inst, PKGC.declaresDomain, d))

    # CCQ8 — the cross-domain dependency structure, from the backbone fields
    # each projection actually reads (privpkg/projections/*.py).
    for _domain, _fields in BACKBONE_CONSUMERS.items():
        for _f in _fields:
            g.add((INST[f"domain-{_domain}"], PKGC.consumesBackboneField,
                   Literal(_f, datatype=XSD.string)))

    # CCQ2 — what the disclosure policy withholds, and what it protects
    policy = INST[f"policy-{config_hash}"]
    g.add((policy, RDF.type, PKGC.DisclosurePolicy))
    g.add((policy, RDFS.label, Literal("default disclosure policy", lang="en")))
    g.add((inst, PKGC.governedBy, policy))
    for pred in PRIVATE_ONLY_PREDICATES:
        g.add((policy, PKGC.withholdsPredicate, pred))
        local = str(pred).rsplit("/", 1)[-1].rsplit("#", 1)[-1]
        if local in _PROTECTS:
            g.add((policy, PKGC.protects, PRIVPKG[_PROTECTS[local]]))

    # CCQ3 — exposed, but generalised: the home address
    rule = INST[f"generalisation-home-{config_hash}"]
    g.add((rule, RDF.type, PKGC.GeneralisationRule))
    g.add((rule, RDFS.label,
           Literal("home location exposed at city granularity", lang="en")))
    g.add((rule, PKGC.generalisedPredicate, SCHEMA["streetAddress"]))
    g.add((rule, PKGC.exposedAs, SCHEMA["addressLocality"]))
    g.add((rule, PKGC.sensitivityLevel, DPV["SensitivePersonalData"]))
    g.add((policy, PKGC.generalises, rule))
    # The category this rule protects. Stated on the policy because pkgc:protects
    # has rdfs:domain pkgc:DisclosurePolicy; the rule says *how* (generalisation
    # rather than withholding), the policy says *what*.
    g.add((policy, PKGC.protects, PRIVPKG["ExactHomeLocation"]))

    # CCQ4 — archetypes and the dimensions they vary along
    for dim in DIMENSIONS:
        dd = INST[f"dimension-{dim}"]
        g.add((dd, RDF.type, PKGC.BehaviouralDimension))
        g.add((dd, RDFS.label, Literal(dim)))
    for name, cfg in gc.archetypes.items():
        a = INST[f"archetype-{name}"]
        g.add((a, RDF.type, PKGC.Archetype))
        g.add((a, RDFS.label, Literal(name)))
        g.add((inst, PKGC.declaresArchetype, a))
        for dim in DIMENSIONS:
            if dim in cfg:
                g.add((a, PKGC.variesAlong, INST[f"dimension-{dim}"]))
                g.add((a, PKGC.dimensionValue,
                       Literal(f"{dim}={cfg[dim]}", datatype=XSD.string)))

    # CCQ9 — where the numbers came from. One triple, pointing at the register
    # rather than copying it: the register describes the configuration, which
    # is the same for every dataset this instantiation produces.
    g.add((inst, PKGC.calibrationRegister,
           URIRef("https://w3id.org/synthpkg/calibration.ttl")))

    # CCQ5 — locales, pointing at the published world facts
    for cc in locales:
        l = LOC[cc.upper()]
        g.add((l, RDF.type, PKGC.Locale))
        g.add((l, PKGC.countryCode, Literal(cc.upper(), datatype=XSD.string)))
        g.add((l, PKGC.suppliesFacts,
               URIRef(f"https://w3id.org/synthpkg/locale/{cc.lower()}.ttl")))
        g.add((inst, PKGC.declaresLocale, l))
    return inst
