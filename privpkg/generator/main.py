"""Orchestrate multi-domain PKG generation."""
from __future__ import annotations

import dataclasses
import json
import logging
import random
import multiprocessing
import warnings
from pathlib import Path

import datetime as _dt

from rdflib import ConjunctiveGraph, Graph, Literal, RDF, XSD
from rdflib.namespace import FOAF

from privpkg.turtle import serialize_turtle as _serialize_turtle

from privpkg.card import write_card
from privpkg.generator.policy import policy_report
from privpkg.policy_vocab import load_vocabulary
from privpkg.provenance import SIDECAR_NAME, record
from privpkg.namespaces import DATA, NAMED_GRAPHS, SCHEMA, PRIVPKG, DPV, persona_scope
from privpkg.generator.personas import Persona, ALL_PERSONAS, PersonaFactory
from privpkg.generator.persona_facts import persona_facts
from privpkg.generator.narrative import (
    NarrativeGenerator, PersonaNarrative, PersonaStory,
    build_fallback_narrative, build_fallback_story, plan_life_events,
    default_llm_model, get_llm_api_key, resolve_llm_provider,
    refine_loop, RoundResult, StoryCacheMiss,
)
from privpkg.offline import OfflineViolation
from privpkg.generator.behaviour import BehaviourValidationError, apply_written_behaviour
from privpkg.generator.health import add_private_truth, add_observed_signals
from privpkg.generator.calendar import add_work_calendar
from privpkg.generator.contacts import add_contacts
from privpkg.generator.locations import add_locations
from privpkg.generator.work import add_work, add_skills
from privpkg.generator.qa_benchmark import add_behaviour_questions, add_param_questions, add_qa_benchmark
from privpkg.generator.travel import add_travel, get_travel_date_ranges
from privpkg.generator.finance import (
    add_transactions, add_salary_income, add_medication_refills,
    add_travel_bookings, add_weekend_transactions, add_financial_liabilities,
)
from privpkg.generator.sensors import add_sensor_observations, compute_flare_dates
from privpkg.config.locale_config import get_locale
from privpkg.generator.phases import (
    build_multi_phase_timeline, emit_life_timeline,
    build_life_plan, emit_multi_track_temporal,
)
from privpkg.generator.background import add_background_knowledge
from privpkg.generator.communication import add_email_threads, add_call_log
from privpkg.generator.lifestyle import (
    add_location_visits, add_online_orders, add_utility_bills,
    add_entertainment_preferences, add_birthdays,
    add_affiliation_private_truth, add_affiliation_signals,
    add_commute_pattern, add_identity_documents,
)


# The projection layer owns the per-domain emitters and the frozen generator
# state; these names are re-exported for backward compatibility (corpus.py and
# tests import them from here).
from privpkg.projections.state import (  # noqa: E402
    _ABLATION_OFFSETS, _independent_narrative, rng_state_guard,
)
from privpkg.projections.state import (  # noqa: E402
    extract_sick_leave_periods as _extract_sick_leave_periods,
)


class _KeepBNodeLabels(dict):
    """rdflib's N-Quads parser relabels every blank node with a fresh random id; this mapping keeps the file's own
    label instead, so the merged dataset.nq stays byte-reproducible. Labels are unique across personas because the
    deterministic ones derive from the persona's node IRIs (privpkg.fhir_coding) and the rest are random."""

    def get(self, label, default=None):
        return label


def generate_persona(persona: Persona, cg: ConjunctiveGraph, *args, **kwargs):
    """Build all named graphs for one persona (IRIs in the persona's namespace, see ``persona_scope``);
    the keyword arguments are those of ``_generate_persona_graphs``."""
    with persona_scope(persona):
        return _generate_persona_graphs(persona, cg, *args, **kwargs)


def _generate_persona_graphs(persona: Persona, cg: ConjunctiveGraph,
                     narrative: PersonaNarrative,
                     sensor_days: int | None = None,
                     coherence: bool = True,
                     skeleton: bool = True,
                     identity: bool = True,
                     domain_narratives: dict | None = None,
                     narrative_mode: str | None = None,
                     provenance: Graph | None = None,
                     portrait: str = "none",
                     portrait_model: str = "",
                     preference_policy: bool = True,
                     question_stats: dict | None = None):
    """Build all named graphs for one persona and return its GeneratorState.

    Three orthogonal coherence knobs:

    coherence (lexical): True (default) = every domain reads the same shared
        narrative, so named entities/topics agree across domains. False = each
        name/topic-bearing domain gets its own independent narrative (contacts in
        a meeting title no longer match the contacts list), emulating
        independent-domain generation at the *content* level.

    skeleton (structural): True (default) = the shared causal date-skeleton (flare
        days, public holidays, travel-blocked ranges, sick-leave) is injected into
        the observed domains, so sensors deviate on flare days, recurring meetings
        skip holidays/travel, refills shift before trips, etc. False = the skeleton
        is withheld from the observed domains (flare_dates=None, holidays/blocked
        ranges empty), so the observed graph no longer respects those cross-domain
        date invariants — the structural-incoherence ablation. Private-truth still
        records the underlying conditions/sick-leave/life-events, so a verifier can
        recompute the applicable cases and detect the missing effects.

    identity (referential): True (default) = calendar and communication link
        contacts by their canonical IRIs. False = the identifier-splitting
        operator nu_I: those domains keep every name, date, and record but
        link per-domain alias IRIs (__cal / __comm) with typed foaf:Person
        stubs, so cross-domain IRI joins collapse while lexical content is
        bit-identical. Frozen edge list: results/paper/nu_i_edge_list.md.

    The knobs are independent: coherence governs lexical (entity/topic) sharing,
    skeleton governs structural (date) sharing, identity governs referential
    (IRI) sharing.

    domain_narratives: optional ablation override. When coherence=False and this
        dict is given (keys: calendar, contacts, communication, finance, work),
        those narratives are used for the respective domains instead of the
        rule-based defaults. Lets the LLM-realism ablation inject independent
        *LLM* narratives per domain so the only varying factor is coherence.

    Implementation: the frozen generator state (event backbone, entity
    registry, parameters, narrative) is materialized once, then every domain
    projection runs as a deterministic function of (state, kb) and the named
    graphs are composed by union — no projection reads another projection's
    output, so projection order cannot matter.
    """
    from privpkg.projections import (
        BackgroundKnowledge, build_generator_state, run_projections)

    from privpkg import progress
    progress.stage(3, "Building shared state and domain projections...")
    apply_written_behaviour(persona, narrative)
    state = build_generator_state(
        persona, narrative,
        sensor_days=sensor_days,
        coherence=coherence,
        skeleton=skeleton,
        identity=identity,
        domain_narratives=domain_narratives,
        narrative_mode=narrative_mode,
        portrait=portrait,
        portrait_model=portrait_model,
        preference_policy=preference_policy,
    )
    try:
        locale_cfg = persona.locale_config or get_locale(persona.country_code)
    except Exception:
        locale_cfg = persona.locale_config
    kb = BackgroundKnowledge(locale_config=locale_cfg,
                             generation_config=persona.generation_config)
    run_projections(state, kb, cg, provenance=provenance)
    progress.stage(4, "Applying disclosure policy (private truth vs observed graph)...")
    progress.stage(5, "Building QA tasks...")
    # Built here, not in a projection: a projection cannot see motivation edges.
    add_behaviour_questions(
        cg.get_context(NAMED_GRAPHS["benchmark_annotations"]),
        cg.get_context(NAMED_GRAPHS["observed_pkg"]),
        cg.get_context(NAMED_GRAPHS["private_truth"]),
        persona, state.backbone.policy, stats=question_stats)
    # Also here: the yes and no instances of a parameterised question are chosen by checking their ASK on the composed graphs.
    add_param_questions(
        cg.get_context(NAMED_GRAPHS["benchmark_annotations"]),
        cg.get_context(NAMED_GRAPHS["observed_pkg"]),
        cg.get_context(NAMED_GRAPHS["private_truth"]),
        persona)
    return state


# ---------------------------------------------------------------------------
# Per-persona worker (used by parallel generation)
# ---------------------------------------------------------------------------

class LLMGenerationError(RuntimeError):
    """The configured LLM could not produce a persona's narrative (API, credential or model error)."""


def _build_narrative(persona: Persona, narrator: NarrativeGenerator | None,
                     cache_dir: Path,
                     use_llm_realism: bool = False,
                     preference_policy: bool | None = None) -> "PersonaNarrative | PersonaStory":
    """Build narrative for one persona — LLM if narrator provided, else fallback.

    A private relationship whose person is also public (the card's partner, a named contact) is dropped.
    """
    from privpkg.generator.contacts import without_public_private_relations
    return without_public_private_relations(
        persona, _draft_narrative(persona, narrator, cache_dir, use_llm_realism, preference_policy))


def _draft_narrative(persona: Persona, narrator: NarrativeGenerator | None,
                     cache_dir: Path,
                     use_llm_realism: bool = False,
                     preference_policy: bool | None = None) -> "PersonaNarrative | PersonaStory":
    if narrator:
        years_factor = persona.generation_config.timeline_window / 365.0
        try:
            story = narrator.generate(
                archetype=persona.archetype,
                name=persona.name,
                employer=persona.employer,
                city=persona.city,
                country=persona.locale_config.country_code,
                health_profile=persona.health_profile,
                job_title=persona.job_title,
                seed=persona.seed,
                has_confidential_project=bool(persona.confidential_project),
                realism=use_llm_realism,
                years_factor=years_factor,
                facts=persona_facts(persona, preference_policy),
            )
            # Events change salary, employer and health records, so only the seeded plan may set them.
            return dataclasses.replace(story, life_events=plan_life_events(persona))
        except (BehaviourValidationError, StoryCacheMiss, OfflineViolation):
            raise
        except Exception as exc:
            # An LLM was configured: a rule-based story would silently replace the requested writer.
            raise LLMGenerationError(
                f"LLM narrative generation failed for {persona.id}: {exc}. "
                "Fix the model, endpoint or credentials, or run with --no-llm.") from exc
    from privpkg.generator.contacts import household_roles
    household = household_roles(persona)
    if use_llm_realism:
        return build_fallback_story(
            archetype=persona.archetype,
            health_profiles=persona.health_profiles,
            coauthor_name=persona.coauthor_name,
            coauthor_org=persona.coauthor_org,
            confidential_project=persona.confidential_project,
            locale_config=persona.locale_config,
            seed=persona.seed,
            household=household,
        )
    return build_fallback_narrative(
        archetype=persona.archetype,
        health_profiles=persona.health_profiles,
        coauthor_name=persona.coauthor_name,
        coauthor_org=persona.coauthor_org,
        confidential_project=persona.confidential_project,
        locale_config=persona.locale_config,
        seed=persona.seed,
        household=household,
    )


def _generate_one(args: tuple) -> Path:
    """
    Worker function: generate one persona and write to its own subdirectory.
    Returns the subdirectory path. Designed to be pickle-safe for multiprocessing.

    Every LLM call made while generating the persona is traced under ``<persona>/llm_trace/``
    unless the trailing ``llm_trace`` argument is False.
    """
    from privpkg.llm_trace import trace_scope
    configuration = args[21:]
    enabled = configuration[4] if len(configuration) > 4 else True
    with persona_scope(args[0]), trace_scope(Path(args[1]) / args[0].id / "llm_trace", enabled=enabled):
        return _generate_persona(args)


def _generate_persona(args: tuple) -> Path:
    (
        persona, output_dir, use_llm, api_key, cache_dir, sensor_days,
        use_llm_realism, llm_provider, llm_model,
        refine_iters, refine_provider, refine_model, refine_cache_dir,
        refine_target, judge_provider, judge_model, biography_boost,
        narrative_api_key, coherence, skeleton, identity,
        *configuration,
    ) = args
    llm_config, portrait, portrait_cache_dir, preference_policy = (
        list(configuration) + [None, "none", None, None])[:4]
    backend = None
    if portrait == "illustrated":
        from privpkg.portrait import IllustratedBackend
        backend = IllustratedBackend()
    elif portrait == "photo":
        from privpkg.portrait import PhotoBackend, image_config_from_llm_config
        backend = PhotoBackend(image_config_from_llm_config(llm_config))
    from privpkg.llm import model_spec
    writer = model_spec(llm_config["writer_refiner"]) if llm_config else None
    critic = model_spec(llm_config["critic"]) if llm_config else None
    budgets = llm_config["max_tokens"] if llm_config else {}

    # narrative_api_key separates the key used for cache-based narrative lookup
    # from the key used for GAN refinement (which needs the real key).
    nar_key = narrative_api_key if narrative_api_key is not None else api_key
    import os
    if writer and narrative_api_key is None:
        nar_key = os.environ.get(writer.key_env())
    from privpkg.generator.narrative import REQUIRE_STORY_CACHE_ENV
    if os.environ.get(REQUIRE_STORY_CACHE_ENV) == "1" and not nar_key:
        # Replay mode (--strict-offline): the narrator must exist so cache hits are used and a miss fails loudly
        # (a missing narrator would silently fall back to the curated pools).
        nar_key = "offline-replay"
    narrator = NarrativeGenerator(
        cache_dir=cache_dir,
        api_key=nar_key,
        realism=use_llm_realism,
        provider=llm_provider,
        model=llm_model,
        **({"model_spec": writer, "max_tokens": budgets.get("story")} if writer else {}),
    ) if (use_llm and nar_key) else None

    # Pin ambient global RNG from the persona seed BEFORE building the narrative.
    # The rule-based fallback narrative draws names from the global Faker/random,
    # whose state otherwise depends on what the worker process generated earlier —
    # so under multiprocessing (workers>1) two runs could assign different contact
    # names to the same persona. Pinning here makes the *whole* per-persona build
    # (narrative + graph) deterministic from persona.seed regardless of worker
    # history, so generation is byte-reproducible at any --workers level.
    import random as _r
    from faker import Faker as _F
    _r.seed(persona.seed + 999)
    _F.seed(persona.seed + 999)

    from privpkg import progress
    progress.stage(2, "Writing narrative (LLM)..." if narrator else "Writing narrative (rule-based)...")
    narrative = _build_narrative(persona, narrator, cache_dir,
                                 use_llm_realism=use_llm_realism,
                                 preference_policy=preference_policy)

    # ── GAN-like refinement loop with judge feedback ──────────────────────────
    if refine_iters > 0:
        persona_meta = {
            "name": persona.name,
            "archetype": persona.archetype,
            "city": persona.city,
            "country": persona.country_code,
            "employer": persona.employer or "",
            "health_profiles": persona.health_profiles,
            "job_title": persona.job_title,
            "confidential_project": persona.confidential_project or "",
            "income_tier": persona.income_tier,
            "years_factor": round(persona.generation_config.timeline_window / 365.0, 1),
            "nearby_pois": persona.nearby_pois,
            "facts": persona_facts(persona, preference_policy),
            "_generation_config": persona.generation_config,
        }
        _ref_cache = Path(refine_cache_dir) if refine_cache_dir else Path(cache_dir)
        narrative, _history = refine_loop(
            narrative, persona_meta,
            target_score=refine_target,
            max_rounds=refine_iters,
            biography_boost=biography_boost,
            refine_provider=refine_provider,
            refine_model=refine_model,
            refine_api_key=None,
            judge_provider=judge_provider,
            judge_model=judge_model,
            judge_api_key=None,
            cache_dir=_ref_cache,
            **({"writer_spec": writer, "critic_spec": critic, "max_tokens": budgets} if writer else {}),
        )

    behaviour_source = apply_written_behaviour(persona, narrative)
    logging.getLogger(__name__).info(
        "persona %s behaviour=%s", persona.id, behaviour_source)

    cg = ConjunctiveGraph()
    prov = Graph()
    # Provenance narrative-mode label: "scgr" only the orchestrator knows;
    # rule-vs-oneshot is derived from the produced narrative object (honest
    # under silent fallbacks).
    q_stats: dict = {}
    state = generate_persona(persona, cg, narrative, sensor_days=sensor_days,
                     question_stats=q_stats,
                     coherence=coherence, skeleton=skeleton, identity=identity,
                     narrative_mode="scgr" if refine_iters > 0 else None,
                     provenance=prov, portrait=portrait,
                     portrait_model=backend.model if backend else "",
                     preference_policy=(load_vocabulary().enabled if preference_policy is None
                                        else preference_policy))

    # Serialize to per-persona subdirectory
    progress.stage(6, "Serialising persona files...")
    import json as _json
    p_dir = Path(output_dir) / persona.id
    p_dir.mkdir(parents=True, exist_ok=True)

    pt = cg.get_context(NAMED_GRAPHS["private_truth"])
    op = cg.get_context(NAMED_GRAPHS["observed_pkg"])
    _serialize_turtle(pt, p_dir / "private_truth.ttl")
    _serialize_turtle(op, p_dir / "observed_pkg.ttl")
    _write_sorted_nquads(cg, p_dir / "persona.nq")
    _serialize_turtle(prov, p_dir / SIDECAR_NAME)
    write_card(p_dir, pt, DATA[persona.id], observed=op)
    if state is not None:
        (p_dir / "policy_report.json").write_text(
            _json.dumps(policy_report(state.backbone.policy, pt, persona.id,
                                      behaviour_questions=q_stats,
                                      dropped_activity_tags=getattr(
                                          persona.behaviour, "dropped_activity_tags", ())),
                        sort_keys=True, indent=2), encoding="utf-8")
    if backend is not None:
        from privpkg.portrait import write_portrait
        write_portrait(p_dir, persona, portrait, backend, portrait_cache_dir)

    # Persist round history for downstream analysis when GAN loop ran
    if refine_iters > 0 and _history:
        history_data = [
            {
                "round": r.round,
                "overall": r.judge.overall,
                "overall_critique": r.judge.overall_critique,
                "social_coherence": r.judge.social_coherence,
                "social_coherence_critique": r.judge.social_coherence_critique,
                "health_plausibility": r.judge.health_plausibility,
                "health_plausibility_critique": r.judge.health_plausibility_critique,
                "professional_coherence": r.judge.professional_coherence,
                "professional_coherence_critique": r.judge.professional_coherence_critique,
                "financial_realism": r.judge.financial_realism,
                "financial_realism_critique": r.judge.financial_realism_critique,
                "narrative_consistency": r.judge.narrative_consistency,
                "narrative_consistency_critique": r.judge.narrative_consistency_critique,
                "converged": r.converged,
                "parse_ok": r.judge.parse_ok,
                "error": r.judge.error,
                "model_id": r.judge.model_id,
                "stop_reason": r.judge.stop_reason,
                "completion_tokens": r.judge.completion_tokens,
                "raw_reply_sha": r.judge.raw_reply_sha,
                "attempts": r.judge.attempts,
                "critique_applied": r.critique_applied,
                "refinement_notes": r.refinement_notes,
            }
            for r in _history
        ]
        (p_dir / "refine_history.json").write_text(
            _json.dumps(history_data, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    return p_dir


def _write_sorted_nquads(dataset, path) -> None:
    """Serialise N-Quads in sorted order.

    rdflib emits quads in store-iteration order, which differs between runs of
    the same seed. The graphs are identical, so R7 (reproducibility up to
    canonical equivalence) held -- but every regeneration rewrote every line of
    dataset.nq, which makes a diff useless for seeing what actually changed and
    makes byte-level comparison of two releases impossible. Sorting the lines
    is canonical for N-Quads: each line is one self-contained quad.
    """
    lines = dataset.serialize(format="nquads").splitlines()
    text = "\n".join(sorted(line for line in lines if line.strip()))
    Path(path).write_text(text + "\n", encoding="utf-8")


def generate(
    output_dir: Path,
    personas: list[Persona] | None = None,
    count: int | None = None,
    archetype: str | None = None,
    seed: int = 42,
    use_llm_narrative: bool = True,
    cache_dir: Path | None = None,
    sensor_days: int | None = None,
    workers: int = 1,
    per_persona_dirs: bool = False,
    use_llm_realism: bool = False,
    llm_model: str | None = None,
    llm_provider: str = "auto",
    refine_iters: int = 0,
    refine_provider: str | None = None,
    refine_model: str | None = None,
    refine_cache_dir: Path | None = None,
    refine_target: float = 4.5,
    judge_provider: str = "openai",
    judge_model: str | None = None,
    biography_boost: bool = True,
    narrative_api_key: str | None = None,
    coherence: bool = True,
    skeleton: bool = True,
    identity: bool = True,
    strict_offline: bool = False,
    llm_config: dict | None = None,
    portrait: str = "none",
    preference_policy: bool | None = None,
    llm_trace: bool = True,
) -> ConjunctiveGraph:
    """
    Generate synthetic PKG instances.

    Args:
        output_dir:        where to write Turtle / N-Quads files
        personas:          explicit list of Persona objects (overrides count/archetype)
        count:             number of personas to generate via PersonaFactory
        archetype:         constrain factory to one archetype (None = random mix)
        seed:              random seed for PersonaFactory
        use_llm_narrative: call an LLM for narrative; falls back to rules if no API key
        cache_dir:         directory for LLM response cache
        sensor_days:       days of wearable data (None = use generation.yaml timeline.sensor_days)
        workers:           parallel worker processes (1 = serial, >1 = multiprocessing)
        per_persona_dirs:  also write individual <output_dir>/<persona_id>/ subdirectories
        use_llm_realism:   generate rich behavioral PersonaStory (falls back to rule-based if no API key)
        llm_model:         provider model for LLM narrative generation
        llm_provider:      "auto", "anthropic", or "openai"
        refine_iters:      max rounds in the GAN-like judge→refine loop (0 = disabled)
        refine_provider:   LLM provider for refinement ("anthropic" or "openai"; None = same as llm_provider)
        refine_model:      model override for refinement (None = provider default)
        refine_cache_dir:  separate cache directory for refinement responses
        refine_target:     stop early when judge overall score >= this (default 4.5)
        judge_provider:    LLM provider for judging ("anthropic" or "openai")
        judge_model:       model override for judging (None = provider default)
        biography_boost:   replace all human-meaningful content with one large LLM call (default True)
        narrative_api_key: override API key used ONLY for narrative cache lookup (not refinement).
        coherence:         True = shared-narrative cross-domain coherence (default);
                           False = --no-coherence ablation (independent per-domain
                           narratives, emulating independent-domain generation).
        skeleton:          True = inject the shared causal date-skeleton (flare days,
                           holidays, travel/sick-leave blocks) into observed domains
                           (default); False = --no-skeleton ablation (structural
                           incoherence: observed graph ignores those shared dates).
        llm_trace:         write every LLM prompt/response to <persona>/llm_trace/ (default True;
                           SYNTHPKG_LLM_TRACE=0 also disables it)
        identity:          True = canonical contact IRIs everywhere (default);
                           False = --no-identity ablation (nu_I identifier
                           splitting: per-domain alias IRIs in calendar and
                           communication, content untouched).
                           Pass a sentinel like "mock-key" to activate the pre-populated cache
                           without touching the real key used by the GAN refiner.
    """
    from privpkg.portrait import PORTRAIT_MODES
    if portrait not in PORTRAIT_MODES:
        raise ValueError(f"portrait must be one of {list(PORTRAIT_MODES)}, got {portrait!r}")
    _portrait_cache = None
    if portrait == "illustrated":
        from privpkg.portrait import ensure_illustrated_available
        ensure_illustrated_available()  # fail fast, before any persona
    if portrait == "photo":
        import os as _os
        from privpkg.portrait import (PortraitConfigError, image_config_from_llm_config,
                                      portrait_cache_dir)
        _image_cfg = image_config_from_llm_config(llm_config)  # fail fast, before any persona
        # an offline replay reads the portrait cache only (a miss then fails: no credential, no network)
        if not strict_offline and not _os.environ.get(_image_cfg["api_key_env"], "").strip():
            raise PortraitConfigError(
                f"--portrait photo needs the credential env var {_image_cfg['api_key_env']} to be set")
        _portrait_cache = str(portrait_cache_dir(output_dir))
    if llm_config is None and (llm_provider == "azure" or judge_provider == "azure"):
        raise ValueError("Azure roles require llm_config with explicit routing")
    if llm_config is not None:
        from privpkg.generator.narrative import validate_llm_config
        from privpkg.llm import model_spec
        import os
        llm_config = validate_llm_config(llm_config)
        required = [model_spec(llm_config["writer_refiner"])] if use_llm_narrative or refine_iters > 0 else []
        if refine_iters > 0:
            required.append(model_spec(llm_config["critic"]))
        for spec in ([] if strict_offline else required):  # offline replay needs no credential
            if not os.environ.get(spec.key_env(), "").strip():
                raise ValueError(f"missing credential: {spec.key_env()}")

    # Strict-offline: any outbound connect/DNS raises instead of going out.
    # The env flag propagates the guard into multiprocessing workers.
    from privpkg import offline as _offline
    if strict_offline or _offline.is_active():
        _offline.activate()
    if strict_offline:
        # A replay must come from the cache: a miss raises StoryCacheMiss naming the persona instead of
        # failing on the blocked network and silently falling back to the curated pools.
        import os
        from privpkg.generator.narrative import REQUIRE_STORY_CACHE_ENV
        os.environ[REQUIRE_STORY_CACHE_ENV] = "1"

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    _cache_dir = cache_dir or output_dir / ".narrative_cache"
    _cache_dir.mkdir(parents=True, exist_ok=True)

    # Resolve persona list
    if personas is None:
        factory  = PersonaFactory(seed=seed)
        n        = count or len(ALL_PERSONAS)
        personas = factory.generate_batch(n, archetype=archetype)

    if llm_config:
        writer = model_spec(llm_config["writer_refiner"])
        _llm_provider, _llm_model = writer.provider, writer.model
        api_key = os.environ.get(writer.key_env())
    else:
        _llm_provider = resolve_llm_provider(llm_provider, llm_model)
        _llm_model = default_llm_model(_llm_provider, llm_model)
        api_key = get_llm_api_key(_llm_provider)

    _refine_iters = max(0, int(refine_iters))
    # Unset refine provider/model inherit the writer's, so biography + refinement use the requested LLM.
    _refine_provider = refine_provider or _llm_provider
    _refine_model    = refine_model or (_llm_model if refine_provider is None else None)
    _refine_cache    = str(refine_cache_dir) if refine_cache_dir else str(_cache_dir)
    _refine_target   = float(refine_target)
    _judge_provider  = judge_provider or "openai"
    _judge_model     = judge_model
    _biography_boost = bool(biography_boost)
    _narrative_api_key = narrative_api_key  # None means "use api_key"

    # ── Parallel generation ────────────────────────────────────────────────
    _workers = max(1, workers)
    if _workers > 1 and len(personas) > 1:
        _workers = min(_workers, len(personas), multiprocessing.cpu_count())
        args = [
            (p, str(output_dir), use_llm_narrative, api_key,
             str(_cache_dir), sensor_days, use_llm_realism,
             _llm_provider, _llm_model,
             _refine_iters, _refine_provider, _refine_model, _refine_cache,
             _refine_target, _judge_provider, _judge_model, _biography_boost,
             _narrative_api_key, coherence, skeleton, identity, llm_config,
             portrait, _portrait_cache, preference_policy, llm_trace)
            for p in personas
        ]
        with multiprocessing.Pool(processes=_workers) as pool:
            persona_dirs = pool.map(_generate_one, args)
    else:
        # Serial — write per-persona dirs, then merge
        persona_dirs = []
        for persona in personas:
            p_dir = _generate_one(
                (persona, str(output_dir), use_llm_narrative, api_key,
                 str(_cache_dir), sensor_days, use_llm_realism,
                 _llm_provider, _llm_model,
                 _refine_iters, _refine_provider, _refine_model, _refine_cache,
                 _refine_target, _judge_provider, _judge_model, _biography_boost,
                 _narrative_api_key, coherence, skeleton, identity, llm_config,
             portrait, _portrait_cache, preference_policy, llm_trace)
            )
            persona_dirs.append(p_dir)

    # ── Merge all personas into combined dataset ───────────────────────────
    combined = ConjunctiveGraph()

    bg = combined.get_context(NAMED_GRAPHS["background_kg"])
    add_background_knowledge(bg)

    # Describe the instantiation itself, once per dataset, so the configHash
    # already recorded on every persona activity resolves to something. Goes
    # into annotations only: it is a statement about the benchmark, not about
    # any persona.
    try:
        from privpkg.generator.instantiation import add_instantiation_description
        from privpkg.projections.state import config_hash as _cfg_hash
        _ann = combined.get_context(NAMED_GRAPHS["benchmark_annotations"])
        _cfg = getattr(personas[0], "generation_config", None) if personas else None
        _locs = sorted({getattr(p, "country_code", "AT") for p in personas}) or ["AT"]
        add_instantiation_description(_ann, _cfg_hash(_cfg) if _cfg else "unknown",
                                      locales=_locs, gen_cfg=_cfg)
    except Exception as exc:                      # never fail a run over metadata
        warnings.warn(f"instantiation description skipped: {exc}", RuntimeWarning)

    prov_all = Graph()
    reports: dict = {}
    for p_dir in persona_dirs:
        p_dir = Path(p_dir)
        if (p_dir / SIDECAR_NAME).is_file():
            prov_all.parse(str(p_dir / SIDECAR_NAME), format="turtle")
        nq_path = p_dir / "persona.nq"
        if nq_path.exists():
            combined.parse(str(nq_path), format="nquads", bnode_context=_KeepBNodeLabels())

        rep_path = p_dir / "policy_report.json"
        if rep_path.is_file():
            reports[p_dir.name] = json.loads(rep_path.read_text(encoding="utf-8"))

        # Remove per-persona dirs unless explicitly requested
        if not per_persona_dirs:
            import shutil
            if (p_dir / "llm_trace").is_dir():   # keep the trace: <out>/llm_trace/<persona_id>/
                dest = Path(output_dir) / "llm_trace" / p_dir.name
                try:
                    if dest.exists():
                        shutil.rmtree(dest)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(p_dir / "llm_trace"), str(dest))
                except OSError as exc:   # a trace problem never fails generation
                    logging.getLogger(__name__).warning(
                        "could not keep llm_trace for %s: %s", p_dir.name, exc)
            # Keep what the viewer reads from <out>/<persona_id>/: the card and the portrait.
            from privpkg.card import CARD_NAME
            from privpkg.portrait import PORTRAIT_FILES, PORTRAIT_SIDECAR
            keep = [f for f in (CARD_NAME, PORTRAIT_SIDECAR, *PORTRAIT_FILES.values()) if (p_dir / f).is_file()]
            kept = {f: (p_dir / f).read_bytes() for f in keep}
            shutil.rmtree(p_dir, ignore_errors=True)
            if kept:
                p_dir.mkdir(parents=True, exist_ok=True)
                for f, data in kept.items():
                    (p_dir / f).write_bytes(data)

    # ── Cross-persona social graph (N>1 only) ─────────────────────────────
    if len(personas) > 1:
        from privpkg.generator.social_graph import wire_social_graph
        _op = combined.get_context(NAMED_GRAPHS["observed_pkg"])
        _pt = combined.get_context(NAMED_GRAPHS["private_truth"])
        _before = (set(_op), set(_pt))
        wire_social_graph(combined, personas)
        _added = Graph()
        for _t in (set(_op) - _before[0]) | (set(_pt) - _before[1]):
            _added.add(_t)
        record(prov_all, "network", _added)

    # ── Write combined output ──────────────────────────────────────────────
    pt_combined = combined.get_context(NAMED_GRAPHS["private_truth"])
    op_combined = combined.get_context(NAMED_GRAPHS["observed_pkg"])
    _serialize_turtle(pt_combined, output_dir / "private_truth.ttl")
    _serialize_turtle(op_combined, output_dir / "observed_pkg.ttl")
    _serialize_turtle(bg, output_dir / "background_kg.ttl")
    _write_sorted_nquads(combined, output_dir / "dataset.nq")
    _serialize_turtle(prov_all, output_dir / SIDECAR_NAME)
    (output_dir / "policy_report.json").write_text(
        json.dumps(reports, sort_keys=True, indent=2), encoding="utf-8")

    return combined
