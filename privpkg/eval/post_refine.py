"""Post-refinement validation stage.

Refinement adds assertions. Requiring constraints are preserved under addition
(paper Proposition 2), forbidding constraints are not — so SC3, SC4, and SC5
are recomputed here *after* refinement even when no backbone date moves,
together with SHACL conformance and the privacy invariants. The stage runs for
all three narrative modes (``rule``, ``oneshot``, ``scgr``) so the refinement
cost table has three comparable rows.

Policy (author decision recorded in the work order): a forbidding-constraint
violation found here is RECORDED AND REPORTED, never rejected or retried.

Privacy invariants checked on the observed graph:
  1. no direct home street address (the persona's llmp:hasHomeLocation node
     must not carry schema:streetAddress);
  2. sensitivity annotations present where required (every pharmacy
     transaction carries dpv:hasSensitivityLevel);
  3. no private-truth-only predicate appears in the observed graph.
"""
from __future__ import annotations

import dataclasses
import json
from pathlib import Path

from rdflib import ConjunctiveGraph, Graph

from privpkg.generator.main import generate_persona
from privpkg.generator.narrative import (
    NarrativeGenerator,
    build_fallback_narrative,
    refine_loop,
)
from privpkg.metrics import MetricResult, forbidding
from privpkg.metrics.structural import compute_structural
from privpkg.namespaces import NAMED_GRAPHS

from privpkg.privacy import PRIVATE_ONLY_PREDICATES  # noqa: F401

from .shacl import shacl_violations

MODES = ("rule", "oneshot", "scgr")

# Re-exported for backward compatibility; the definition lives in privpkg.privacy.

_Q_HOME_STREET = """
PREFIX schema: <https://schema.org/>
PREFIX llmp: <https://w3id.org/llm-persona#>
SELECT ?h WHERE { ?p llmp:hasHomeLocation ?h . ?h schema:streetAddress ?a . }
"""

_Q_UNMARKED_PHARMACY = """
PREFIX schema: <https://schema.org/>
PREFIX synthpkg: <https://w3id.org/synthpkg/>
PREFIX dpv: <https://w3id.org/dpv#>
SELECT ?t WHERE {
  ?t synthpkg:transactionCategory ?cat .
  FILTER(STR(?cat) = "pharmacy")
  FILTER NOT EXISTS { ?t dpv:hasSensitivityLevel ?lvl }
}
"""


def privacy_violation_counts(observed: Graph) -> dict[str, int]:
    """The three privacy-invariant violation counts for one observed graph."""
    out = {
        "home_street_address": len(list(observed.query(_Q_HOME_STREET))),
        "unmarked_sensitive": len(list(observed.query(_Q_UNMARKED_PHARMACY))),
    }
    out["private_predicate_in_observed"] = sum(
        1 for pred in PRIVATE_ONLY_PREDICATES
        for _ in observed.triples((None, pred, None)))
    return out


@dataclasses.dataclass(frozen=True)
class ModeValidation:
    mode: str
    n_personas: int
    shacl_violations: int           # summed over personas; -1 = pyshacl missing
    privacy_violations: int         # summed over personas and invariants
    privacy_detail: dict            # {invariant: count}
    forbidding: dict                # {"SC3": MetricResult, ...} pooled over personas
    notes: tuple = ()               # attribution / fallback remarks

    def as_manifest_entry(self) -> dict:
        entry = {
            "n_personas": self.n_personas,
            "shacl_violations": self.shacl_violations,
            "privacy_violations": self.privacy_violations,
            "privacy_detail": dict(self.privacy_detail),
        }
        for mid, r in self.forbidding.items():
            entry[mid.lower()] = {
                "score": r.score, "applicable_n": r.applicable_n,
                "satisfied_n": r.satisfied_n,
            }
        if self.notes:
            entry["notes"] = list(self.notes)
        return entry


_FORBIDDING = [m for m in forbidding()]        # SC3, SC4, SC5


def _forbidding_results(observed, private, persona) -> dict[str, MetricResult]:
    res = compute_structural(observed, private, persona)
    return {m.id: res[m.key] for m in _FORBIDDING}


def _persona_meta(persona) -> dict:
    return {
        "name": persona.name,
        "archetype": persona.archetype,
        "city": persona.city,
        "country": persona.country_code,
        "employer": persona.employer or "",
        "health_profiles": persona.health_profiles,
        "job_title": persona.job_title,
        "confidential_project": persona.confidential_project or "",
        "income_tier": persona.income_tier,
        "years_factor": round(
            persona.generation_config.timeline_window / 365.0, 1),
        "nearby_pois": persona.nearby_pois,
        "_generation_config": persona.generation_config,
    }


def _rule_narrative(persona):
    return build_fallback_narrative(
        archetype=persona.archetype,
        health_profiles=persona.health_profiles,
        coauthor_name=persona.coauthor_name,
        coauthor_org=persona.coauthor_org,
        confidential_project=persona.confidential_project,
        locale_config=persona.locale_config,
        generation_config=persona.generation_config,
        seed=persona.seed,
    )


def _oneshot_narrative(persona, llm_cache_dir: Path | None):
    """Cached one-shot LLM story; falls back to the rule story offline.

    A cache miss without an API key raises inside the narrator - that is the
    offline regime, so the deterministic fallback story is used (mirrors
    main._build_narrative).
    """
    from privpkg.generator.narrative import build_fallback_story

    narrator = NarrativeGenerator(
        cache_dir=llm_cache_dir, realism=True, provider="anthropic")
    try:
        return narrator.generate(
            archetype=persona.archetype,
            name=persona.name,
            employer=persona.employer or "",
            city=persona.city,
            country=persona.country_code,
            health_profile=persona.health_profile,
            job_title=persona.job_title,
            seed=persona.seed,
            has_confidential_project=bool(persona.confidential_project),
            realism=True,
            years_factor=persona.generation_config.timeline_window / 365.0,
        )
    except Exception:
        return build_fallback_story(
            archetype=persona.archetype,
            health_profiles=persona.health_profiles,
            coauthor_name=persona.coauthor_name,
            coauthor_org=persona.coauthor_org,
            confidential_project=persona.confidential_project,
            locale_config=persona.locale_config,
            generation_config=persona.generation_config,
            seed=persona.seed,
        )


def _graphs(persona, narrative, sensor_days: int):
    cg = ConjunctiveGraph()
    generate_persona(persona, cg, narrative, sensor_days=sensor_days)
    return (cg.get_context(NAMED_GRAPHS["observed_pkg"]),
            cg.get_context(NAMED_GRAPHS["private_truth"]))


def validate_mode(personas: list, mode: str, *,
                  sensor_days: int = 14,
                  do_shacl: bool = True,
                  llm_cache_dir: Path | None = None,
                  refine_cache_dir: Path | None = None,
                  refine_rounds: int = 2,
                  log=None) -> ModeValidation:
    """pyshacl + privacy invariants + every forbidding constraint, one mode.

    ``rule`` uses the deterministic fallback narrative, ``oneshot`` the cached
    one-shot LLM story, ``scgr`` the refine loop on top of it (cache-only when
    offline; the fallback is recorded in ``notes``, never an exception).
    """
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}, got {mode!r}")
    log = log or (lambda *_: None)

    shacl_total = 0
    privacy_detail: dict[str, int] = {}
    pooled: dict[str, list[int]] = {m.id: [0, 0] for m in _FORBIDDING}
    notes: list[str] = []

    for i, p in enumerate(personas, 1):
        if mode == "rule":
            narrative = _rule_narrative(p)
        elif mode == "oneshot":
            narrative = _oneshot_narrative(p, llm_cache_dir)
        else:  # scgr
            base = _oneshot_narrative(p, llm_cache_dir)
            pre = _forbidding_results(*_graphs(p, base, sensor_days), p)
            narrative, history = refine_loop(
                base, _persona_meta(p),
                max_rounds=refine_rounds,
                cache_dir=refine_cache_dir or llm_cache_dir,
                # same roles as the live SCGR study (refiner: anthropic,
                # critic: openai/gpt-4o), so validate reproduces the SAME
                # refined personas from the shared cache
                refine_provider="anthropic", judge_provider="openai",
            )
            if not any(r.categories for r in history):
                notes.append(f"{p.id}: no patches applied "
                             "(offline fallback or empty refinement)")

        observed, private = _graphs(p, narrative, sensor_days)

        if mode == "scgr":
            post = _forbidding_results(observed, private, p)
            for mid in pooled:
                pre_viol = pre[mid].applicable_n - pre[mid].satisfied_n
                post_viol = post[mid].applicable_n - post[mid].satisfied_n
                if post_viol > pre_viol:
                    cats = sorted({c for r in history for c in r.categories})
                    notes.append(
                        f"{p.id}: {mid} violations {pre_viol}->{post_viol} "
                        f"introduced by refinement; active patch categories: "
                        f"{', '.join(cats) or 'none recorded'}")
            fb = post
        else:
            fb = _forbidding_results(observed, private, p)

        for mid, r in fb.items():
            pooled[mid][0] += r.applicable_n
            pooled[mid][1] += r.satisfied_n

        if do_shacl:
            v = shacl_violations(observed)
            shacl_total = v if v < 0 else shacl_total + v
        else:
            shacl_total = -2

        for k, v in privacy_violation_counts(observed).items():
            privacy_detail[k] = privacy_detail.get(k, 0) + v
        log(f"  [{mode}] {i}/{len(personas)} {p.id}")

    return ModeValidation(
        mode=mode,
        n_personas=len(personas),
        shacl_violations=shacl_total,
        privacy_violations=sum(privacy_detail.values()),
        privacy_detail=privacy_detail,
        forbidding={mid: MetricResult.from_counts(mid, app, sat)
                    for mid, (app, sat) in pooled.items()},
        notes=tuple(notes),
    )


# --- persistence -------------------------------------------------------------

def update_validation_manifest(v: ModeValidation, manifest_path: Path) -> dict:
    """Merge one mode's validation block into the experiment manifest."""
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    data = {}
    if manifest_path.exists():
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    data.setdefault("validation", {})[v.mode] = v.as_manifest_entry()
    manifest_path.write_text(json.dumps(data, indent=2, ensure_ascii=False),
                             encoding="utf-8")
    return data


def write_costs_csv(manifest: dict, csv_path: Path) -> None:
    """results/paper/validation_costs.csv — one row per validated mode."""
    import csv as _csv
    from privpkg.metrics import score_cell

    csv_path.parent.mkdir(parents=True, exist_ok=True)
    fields = ["mode", "n_personas", "shacl_violations", "privacy_violations"]
    for mid in ("sc3", "sc4", "sc5"):
        fields += [mid, f"{mid}_applicable_n", f"{mid}_satisfied_n"]
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        w = _csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for mode in MODES:
            entry = manifest.get("validation", {}).get(mode)
            if not entry:
                continue
            row = {"mode": mode,
                   "n_personas": entry["n_personas"],
                   "shacl_violations": entry["shacl_violations"],
                   "privacy_violations": entry["privacy_violations"]}
            for mid in ("sc3", "sc4", "sc5"):
                sc = entry.get(mid, {})
                app, sat = sc.get("applicable_n", 0), sc.get("satisfied_n", 0)
                row[mid] = score_cell(sc.get("score"))
                row[f"{mid}_applicable_n"] = app
                row[f"{mid}_satisfied_n"] = sat
            w.writerow(row)
