"""Mask spot-check: the real prompt of a masked persona holds [NAME] and no gold name token in neighbour labels."""
from __future__ import annotations

from experiments.eswc.er_benchmark import mask_instance
from scripts.er_mask_spotcheck import captured_prompt, gold_token_leaks
from tests.eswc.test_er_mask import _inst


def test_masked_instance_has_no_leaks_and_prompt_has_mask():
    inst = mask_instance(_inst())
    assert gold_token_leaks(inst) == []
    assert "[NAME]" in captured_prompt(inst, True)


def test_unmasked_instance_leaks_detected():
    leaks = gold_token_leaks(_inst())
    assert leaks and all(len(x) == 3 for x in leaks)
