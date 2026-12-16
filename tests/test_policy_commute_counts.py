"""The policy never changes how many commute visits are emitted (hours may shift)."""
from __future__ import annotations

import pytest
from rdflib import Literal

from privpkg.namespaces import NAMED_GRAPHS, PRIVPKG

from .grounding_helpers import _run, persona_with


def _commute(cg) -> int:
    obs = cg.get_context(NAMED_GRAPHS["observed_pkg"])
    return sum(1 for lit in obs.objects(None, PRIVPKG["visitPurpose"])
               if str(lit).startswith("commute"))


@pytest.mark.parametrize("seed", [18, 3, 7, 11, 21])
def test_commute_visit_count_equal_policy_on_vs_neutral(seed):
    p = persona_with(seed)
    _, on = _run(p, preference_policy=True)
    _, off = _run(p, preference_policy=False)
    assert _commute(on) == _commute(off)
