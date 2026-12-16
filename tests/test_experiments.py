"""Tests for the experiment harness helpers (deterministic, non-LLM logic)."""
from __future__ import annotations

from experiments.lib.qa import answer_f1, classify, domains_touched
from experiments.lib import biometric_refs as ref


# --- QA domain classifier ---------------------------------------------------

def test_classify_single_domain():
    q = "SELECT ?c WHERE { <p> synthpkg:hasCondition ?c }"
    assert classify(q) == "single_domain"
    assert domains_touched(q) == {"health"}


def test_classify_cross_domain_join():
    q = ("SELECT ?n WHERE { <p> schema:knows ?c . ?c foaf:name ?n . "
         "<p> synthpkg:hasEmailThread ?t . ?t schema:name ?s }")
    assert classify(q) == "cross_domain_join"
    assert {"contacts", "communication"} <= domains_touched(q)


def test_classify_ignores_shared_predicates():
    # schema:name / startDate alone are not domain anchors
    q = "SELECT ?n WHERE { ?e schema:attendee <p> . ?e schema:name ?n . ?e schema:startDate ?d }"
    assert classify(q) == "single_domain"
    assert domains_touched(q) == {"calendar"}


# --- answer F1 (partial credit) ---------------------------------------------

def test_f1_exact_set_match():
    a = frozenset({("x",), ("y",)})
    assert answer_f1(a, a) == 1.0


def test_f1_partial_overlap():
    gen = frozenset({("x",), ("z",)})
    canon = frozenset({("x",), ("y",)})
    # tp=1, prec=1/2, rec=1/2 -> F1=0.5
    assert abs(answer_f1(gen, canon) - 0.5) < 1e-9


def test_f1_booleans_and_empty():
    assert answer_f1(True, True) == 1.0
    assert answer_f1(True, False) == 0.0
    assert answer_f1(frozenset(), frozenset()) == 1.0   # both correctly empty
    assert answer_f1(None, frozenset({("x",)})) == 0.0  # failed exec


# --- biometric references mirror the model -----------------------------------

def test_bmi_target_uses_condition_and_age():
    healthy_young, _ = ref.bmi_target(25, ["_healthy"])
    diabetic, _ = ref.bmi_target(25, ["diabetes"])
    assert diabetic > healthy_young            # diabetes raises BMI target
    older, _ = ref.bmi_target(65, ["_healthy"])
    assert older > healthy_young               # age gradient


def test_systolic_bp_hypertension_raises_target():
    normo, _ = ref.systolic_bp_target(50, 25.0, has_hypertension=False)
    hyper, _ = ref.systolic_bp_target(50, 25.0, has_hypertension=True)
    assert hyper > normo


def test_steps_target_applies_condition_multiplier():
    base = ref.steps_target_mean(40, [])
    depressed = ref.steps_target_mean(40, ["depression"])
    assert depressed < base                    # depression multiplier 0.75
