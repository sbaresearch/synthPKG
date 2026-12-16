"""Deterministic matched-pair corpus builder for the coherence experiments.

Builds matched persona pairs — identical persona, identical seed, differing only
in cross-domain coherence (on vs off) — in either rule-based or LLM-realism
narrative mode. Reused by RQ1 (ablation) and RQ2 (downstream utility).

Determinism:
  * personas come from a seeded PersonaFactory per locale, with stable ids;
  * rule mode is bit-reproducible from the seed alone;
  * llm mode is reproducible given the on-disk narrative cache (the cache key
    includes the seed, so each per-domain narrative is distinct and stable).
"""
from __future__ import annotations

import dataclasses
from pathlib import Path

from rdflib import ConjunctiveGraph

from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
from privpkg.config.locale_config import get_locale
from privpkg.generator.main import (
    _ABLATION_OFFSETS,
    generate_persona,
)
from privpkg.generator.narrative import (
    NarrativeGenerator,
    build_fallback_narrative,
)
from privpkg.generator.personas import PersonaFactory
from privpkg.namespaces import NAMED_GRAPHS


@dataclasses.dataclass(frozen=True)
class CorpusSpec:
    """Frozen configuration for an experiment corpus (recorded in the manifest)."""
    seed: int = 42
    locales: tuple = ("AT", "US")
    n_per_locale: int = 25
    window_days: int = 365
    sensor_days: int = 14          # short: RQ1 metrics/SHACL don't need long sensor series
    mode: str = "rule"             # "rule" | "llm"
    llm_provider: str = "anthropic"
    llm_model: str | None = None

    @property
    def n_personas(self) -> int:
        return self.n_per_locale * len(self.locales)


def build_personas(spec: CorpusSpec) -> list:
    """Deterministically build the persona set (mixed locales, stable ids)."""
    personas = []
    for cc in spec.locales:
        lc = get_locale(cc)
        gc = dataclasses.replace(
            DEFAULT_GEN_CONFIG,
            timeline=dict(DEFAULT_GEN_CONFIG.timeline, window_days=spec.window_days),
        )
        fac = PersonaFactory(seed=spec.seed, locale_config=lc, generation_config=gc)
        for i, p in enumerate(fac.generate_batch(spec.n_per_locale), 1):
            p.id = f"{cc.lower()}_{i:03d}"      # stable, collision-free across locales
            personas.append(p)
    return personas


def make_narrator(spec: CorpusSpec) -> NarrativeGenerator | None:
    """Construct an LLM narrator for llm mode (None for rule mode)."""
    if spec.mode != "llm":
        return None
    cache_dir = Path(__file__).resolve().parents[1] / "corpus" / ".narrative_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    return NarrativeGenerator(
        cache_dir=cache_dir,
        model=spec.llm_model,
        realism=True,
        provider=spec.llm_provider,
    )


def _llm_narrative(persona, narrator: NarrativeGenerator, seed: int):
    return narrator.generate(
        archetype=persona.archetype,
        name=persona.name,
        employer=persona.employer or "",
        city=persona.city,
        country=persona.country_code,
        health_profile=persona.health_profile,
        job_title=persona.job_title,
        seed=seed,
        has_confidential_project=bool(persona.confidential_project),
        realism=True,
        years_factor=persona.generation_config.timeline_window / 365.0,
    )


def _rule_narrative(persona, seed: int):
    return build_fallback_narrative(
        archetype=persona.archetype,
        health_profiles=persona.health_profiles,
        coauthor_name=persona.coauthor_name,
        coauthor_org=persona.coauthor_org,
        confidential_project=persona.confidential_project,
        locale_config=persona.locale_config,
        generation_config=persona.generation_config,
        seed=seed,
    )


def base_narrative(persona, spec: CorpusSpec, narrator: NarrativeGenerator | None):
    """The shared narrative used by the coherent condition (and non-name domains)."""
    if spec.mode == "llm":
        return _llm_narrative(persona, narrator, persona.seed)
    return _rule_narrative(persona, persona.seed)


# The cross-domain *entity* channels the seven coherence metrics measure. These
# get independent narratives under ablation. finance (merchant specificity) and
# work (doc topics) are not cross-domain-entity metrics, so they keep the base
# narrative — this also halves LLM calls and keeps rule/llm on one code path.
_ABLATED_DOMAINS = ("calendar", "contacts", "communication")


def _independent(persona, spec, narrator, offset):
    from privpkg.generator.main import rng_state_guard
    with rng_state_guard():
        if spec.mode == "llm":
            return _llm_narrative(persona, narrator, persona.seed + offset)
        return _rule_narrative(persona, persona.seed + offset)


def build_pair(persona, spec: CorpusSpec, narrator: NarrativeGenerator | None):
    """Return (coherent_cg, ablated_cg) ConjunctiveGraphs for one persona.

    Both conditions share the same base narrative for non-name domains; they
    differ only in whether the three cross-domain entity channels (calendar,
    contacts, communication) see that shared narrative (coherent) or independent
    per-domain narratives (ablated). finance/work stay on the base narrative in
    both conditions.
    """
    base = base_narrative(persona, spec, narrator)

    cg_c = ConjunctiveGraph()
    generate_persona(persona, cg_c, base, sensor_days=spec.sensor_days, coherence=True)

    domain_narratives = {
        domain: (_independent(persona, spec, narrator, off)
                 if domain in _ABLATED_DOMAINS else base)
        for domain, off in _ABLATION_OFFSETS.items()
    }
    cg_a = ConjunctiveGraph()
    generate_persona(persona, cg_a, base, sensor_days=spec.sensor_days,
                     coherence=False, domain_narratives=domain_narratives)
    return cg_c, cg_a


def build_identity_ablated(persona, spec: CorpusSpec,
                           narrator: NarrativeGenerator | None):
    """Return the nu_I (identifier-splitting) ConjunctiveGraph for one persona.

    Same shared base narrative as the coherent condition (no lexical change,
    no structural change); calendar/communication/birthday contact links use
    per-domain alias IRIs with typed stubs instead of the canonical registry
    IRIs (edge list: results/paper/nu_i_edge_list.md). Isolates the
    *referential* coherence source.
    """
    base = base_narrative(persona, spec, narrator)
    cg_i = ConjunctiveGraph()
    generate_persona(persona, cg_i, base, sensor_days=spec.sensor_days,
                     identity=False)
    return cg_i


def build_skeleton_pair(persona, spec: CorpusSpec, narrator: NarrativeGenerator | None):
    """Return (coherent_cg, skeleton_ablated_cg) for one persona.

    Both conditions use the SAME shared narrative (no lexical change); they differ
    only in whether the causal date-skeleton (flare/holiday/travel/sick-leave) is
    injected into the observed domains. Isolates the *structural* coherence source.
    """
    base = base_narrative(persona, spec, narrator)
    cg_c = ConjunctiveGraph()
    generate_persona(persona, cg_c, base, sensor_days=spec.sensor_days,
                     coherence=True, skeleton=True)
    cg_a = ConjunctiveGraph()
    generate_persona(persona, cg_a, base, sensor_days=spec.sensor_days,
                     coherence=True, skeleton=False)
    return cg_c, cg_a


def observed(cg: ConjunctiveGraph):
    return cg.get_context(NAMED_GRAPHS["observed_pkg"])


def private_truth(cg: ConjunctiveGraph):
    return cg.get_context(NAMED_GRAPHS["private_truth"])


def write_condition(cg: ConjunctiveGraph, out_dir: Path, persona_id: str) -> Path:
    """Serialize all three graphs of one condition to out_dir/persona_id/."""
    p_dir = out_dir / persona_id
    p_dir.mkdir(parents=True, exist_ok=True)
    cg.get_context(NAMED_GRAPHS["observed_pkg"]).serialize(
        p_dir / "observed_pkg.ttl", format="turtle")
    cg.get_context(NAMED_GRAPHS["private_truth"]).serialize(
        p_dir / "private_truth.ttl", format="turtle")
    cg.get_context(NAMED_GRAPHS["benchmark_annotations"]).serialize(
        p_dir / "benchmark_annotations.ttl", format="turtle")
    return p_dir
