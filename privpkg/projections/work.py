"""Work projection: documents, skills, employer, projects, affiliations."""
from __future__ import annotations

from rdflib import Graph

from privpkg.generator.lifestyle import (
    add_affiliation_private_truth, add_affiliation_signals)
from privpkg.generator.work import add_skills, add_work

from .state import BackgroundKnowledge, GeneratorState, ProjectionResult, pin_ambient_rng


def project(state: GeneratorState, kb: BackgroundKnowledge) -> ProjectionResult:
    pin_ambient_rng(state.seed)
    p = state.persona
    obs, priv, ann = Graph(), Graph(), Graph()
    add_work(priv, p, state.narrative, include_confidential=True,
             project_uri=state.params["project_uri"],
             project_name=state.params["project_name"])
    add_work(obs, p, state.narrative_for("work"), include_confidential=False,
             ann_graph=ann,
             project_uri=state.params["project_uri"],
             project_name=state.params["project_name"])
    add_skills(obs, p, state.narrative)
    add_affiliation_private_truth(priv, p)
    add_affiliation_signals(obs, p, state.narrative,
                            blocked_ranges=list(state.backbone.blocked_ranges))
    return ProjectionResult(obs, priv, ann)
