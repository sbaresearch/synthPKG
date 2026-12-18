"""Lab-observation IRIs are neutral: they carry a counter, never a condition slug."""
import json
import re
from pathlib import Path

import pytest
from rdflib import RDF

from tests.snapshot_helpers import lab_observation_nodes, lab_observations, observed_graph

BASELINE = json.loads((Path(__file__).parent / "fixtures" / "release_fix_baseline_seed7.json").read_text())


@pytest.fixture(scope="module")
def run():
    return observed_graph(7)


def test_lab_iris_are_neutral(run):
    p, g = run
    iris = lab_observation_nodes(g)
    assert iris and len(set(iris)) == len(iris)
    assert all(re.search(r"_labobs_\d{5}$", i) for i in iris)
    assert sorted(i.rsplit("_", 1)[1] for i in iris) == [f"{n:05d}" for n in range(1, len(iris) + 1)]
    for slug in p.health_profiles:
        assert not any(slug in i.rsplit("/", 1)[1] for i in iris), slug
    # measurements unchanged versus the generator before the change
    assert [list(t) for t in lab_observations(g)] == BASELINE["labs"]
