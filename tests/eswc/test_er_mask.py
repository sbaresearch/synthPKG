"""ER masked-label setting: neighbour labels do not reveal the gold person's name tokens."""
from __future__ import annotations

import hashlib
import re

from experiments.eswc import er_resolvers as R
from experiments.eswc.er_benchmark import MASK, mask_instance
from tests.eswc.test_er_benchmark import toy_instance, u


def _inst():
    inst = toy_instance()
    a1, a3 = u("p_contact_1__cal"), u("p_contact_2__comm")
    inst.context[a1] = [("attendee", "Lunch with Miriam Hofer", "Event"), ("callWith", "Hofer, Miriam", "Call"),
                        ("organizer", "Nadia Windisch", "Person")]
    inst.context[a3] = [("callWith", "Call with Windisch", "CallEvent")]
    return inst


def _prompt(inst, ctx):
    captured = []
    llm = R.LLMResolver()
    real = R.complete
    R.complete = lambda spec, prompt, max_tokens, **kw: captured.append(prompt) or R.Completion('{"clusters": []}', 1, 1, "m", None, {})
    try:
        llm(inst, ctx)
    finally:
        R.complete = real
    return hashlib.sha256(captured[0].encode()).hexdigest()


def test_no_gold_name_token_in_context():
    inst = mask_instance(_inst())
    for a in inst.aliases:
        toks = {t for lab in inst.labels.get(inst.gold[a], []) + inst.labels.get(a, []) for t in re.findall(r"\w+", lab) if len(t) > 1}
        for _, label, _ in inst.context[a]:
            assert not any(re.search(rf"\b{re.escape(t)}\b", label, re.I) for t in toks), (a, label)
    assert inst.context[u("p_contact_1__cal")][0][1] == f"Lunch with {MASK} {MASK}"
    # another person's name in the neighbourhood is not the gold person's: kept
    assert inst.context[u("p_contact_1__cal")][2][1] == "Nadia Windisch"


def test_mask_changes_only_context_lines():
    plain, masked = _inst(), mask_instance(_inst())
    assert masked.labels == plain.labels and masked.gold == plain.gold and masked.aliases == plain.aliases
    assert masked.context != plain.context
    assert _prompt(masked, False) == _prompt(plain, False)       # context-off prompt hash unchanged
    assert _prompt(masked, True) != _prompt(plain, True)
