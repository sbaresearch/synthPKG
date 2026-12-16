"""GenerationConfig — simulation calibration constants loaded from generation.yaml."""
from __future__ import annotations

import datetime
import pathlib
from dataclasses import dataclass, field
from typing import Any

import yaml

_YAML_PATH = pathlib.Path(__file__).parent / "generation.yaml"


#: Fields resolved from the background knowledge graph rather than stated in
#: generation.yaml. They assert things about the world -- a SNOMED code, the
#: medication that indicates a condition, the treating specialty -- so the RDF
#: file is their single source. The YAML references a condition by its SNOMED
#: code and supplies only sampling parameters (appointment intervals, counts,
#: appointment name pools).
_RESOLVED_CONDITION_FIELDS = ("label", "rx_code", "rx_label", "specialty")


def _merge_condition_facts(d: dict) -> None:
    """Fill each condition profile from ontology/background_kg.ttl.

    Raises if a configured condition is not in the graph: a silent gap here
    would produce personas with an empty medication label and a competency
    question (CQ6) that cannot resolve.
    """
    conditions = (d.get("health") or {}).get("conditions") or {}
    if not conditions:
        return
    from privpkg.config.background_facts import condition_facts

    facts = condition_facts()
    missing = []
    for name, profile in conditions.items():
        snomed = str(profile.get("snomed", ""))
        if snomed not in facts:
            missing.append(f"{name} (snomed {snomed or 'absent'})")
            continue
        drugs = facts[snomed]["drugs"]
        if profile.get("rx_code"):
            # the drug the generator prescribes for a condition several medications indicate
            if profile["rx_code"] not in drugs:
                raise ValueError(f"{name}: {profile['rx_code']} does not indicate snomed {snomed} "
                                 "in the background knowledge graph")
            profile.setdefault("rx_label", drugs[profile["rx_code"]])
        elif len(drugs) > 1:
            raise ValueError(f"{name}: several medications indicate snomed {snomed} ({', '.join(sorted(drugs))}); "
                             "generation.yaml must name the prescribed one (rx_code)")
        for field in _RESOLVED_CONDITION_FIELDS:
            profile.setdefault(field, facts[snomed][field])
    if missing:
        raise ValueError(
            "conditions in generation.yaml with no entry in the background "
            "knowledge graph: " + ", ".join(missing))


@dataclass
class GenerationConfig:
    archetypes:          dict[str, dict]
    age_ranges:          dict[str, list]
    health:              dict[str, Any]
    biometrics:          dict[str, Any]
    calendar:            dict[str, Any]
    sensors:             dict[str, Any]
    visits:              dict[str, Any]
    shopping:            dict[str, Any]
    affiliations:        dict[str, Any]
    projects:            dict[str, Any]
    timeline:            dict[str, Any]
    finance:             dict[str, Any]
    communication:       dict[str, Any]
    flares:              dict
    life_events:         dict  # life event probabilities and offset ranges
    fallback_narrative:  dict  # meetings/documents/health_docs for rule-based fallback
    behaviour:           dict  # LLMP behaviour-profile catalogues and weights
    sampling:            dict[str, Any]   # log-normal sigma, Weibull shape, etc.
    llm_generation:      dict[str, Any]   # biography and refinement LLM targets
    realism:             dict[str, Any] = field(default_factory=dict)  # realism rules (travel, budget, templates)

    @classmethod
    def from_yaml(cls, path: pathlib.Path | str = _YAML_PATH) -> "GenerationConfig":
        with open(path, encoding="utf-8") as f:
            d = yaml.safe_load(f)
        _merge_condition_facts(d)
        return cls(
            archetypes    = d["archetypes"],
            age_ranges    = d["age_ranges"],
            health        = d["health"],
            biometrics    = d["biometrics"],
            calendar      = d["calendar"],
            sensors       = d["sensors"],
            visits        = d["visits"],
            shopping      = d["shopping"],
            affiliations  = d["affiliations"],
            projects      = d["projects"],
            timeline      = d["timeline"],
            finance       = d["finance"],
            communication = d["communication"],
            flares              = d.get("flares", {}),
            life_events         = d.get("life_events", {}),
            fallback_narrative  = d.get("fallback_narrative", {}),
            behaviour           = d["behaviour"],
            sampling            = d.get("sampling", {}),
            llm_generation      = d.get("llm_generation", {}),
            realism             = d.get("realism", {}),
        )

    # ── Timeline helpers ──────────────────────────────────────────────────────

    @property
    def timeline_anchor(self) -> datetime.date:
        """Start date of the observation window (from anchor_date string)."""
        return datetime.date.fromisoformat(
            self.timeline.get("anchor_date", "2024-01-01")
        )

    @property
    def timeline_window(self) -> int:
        """Total observation window in days (all domains use this)."""
        return self.timeline.get("window_days", 365)

    # ── Health helpers ────────────────────────────────────────────────────────

    @property
    def comorbidity_or(self) -> dict[tuple[str, str], float]:
        """Comorbidity odds ratios with tuple keys for lookup."""
        return {
            tuple(k.split("+")): float(v)
            for k, v in self.health.get("comorbidity_or", {}).items()
        }


DEFAULT_GEN_CONFIG: GenerationConfig = GenerationConfig.from_yaml()
