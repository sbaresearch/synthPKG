"""The CLI-provider writer budget equals the release config's, with the behaviour block allowance."""
import glob
import json

from privpkg.generator import narrative as n


def test_default_story_budget_matches_release_config():
    for path in glob.glob("examples/llm-config*.json"):
        assert json.load(open(path))["max_tokens"]["story"] == n.STORY_TOKENS
    assert n._default_story_budget(False) == n.STORY_TOKENS + n._BEHAVIOUR_TOKENS == 6800
    assert n._default_story_budget(True) == 6800  # realism: same value, behaviour added once
    assert n._realism_budget(1.0) == 6800
