"""experiments.eswc.lib: prices, cached LLM client, TimelineQA questions, answering and scoring."""
import json
from pathlib import Path

import pytest
from rdflib import Graph

from experiments.eswc.lib import tqa_answer as T
from experiments.eswc.lib.llm import LLMClient, LLMError
from experiments.eswc.lib.prices import Price, load_prices, usd
from experiments.eswc.lib.timeline import format_lines, render_timeline
from experiments.eswc.lib.tqa_questions import CATEGORIES, TqaPersona, generate_questions
from privpkg.llm import Completion, CompletionError, model_spec

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
CFG = {"per_category": 2, "abstention": 1, "max_lines": 50, "max_tokens_answer": 64}
SPEC = model_spec({"provider": "openai", "model": "gpt-5-mini"})


def comp(text, tin=3, tout=2):
    return Completion(text, tin, tout, "gpt-5-mini", "stop", {})


@pytest.fixture(scope="module")
def graphs():
    obs = Graph().parse(str(EXAMPLES / "observed_pkg.ttl"), format="turtle")
    truth = Graph().parse(str(EXAMPLES / "private_truth.ttl"), format="turtle")
    return obs, truth


def test_usd_needs_a_verified_price():
    prices = {"m": Price(1.0, 2.0, True), "u": Price(1.0, 2.0, False)}
    assert usd(1_000_000, 500_000, "m", prices) == pytest.approx(2.0)
    assert usd(10, 10, "u", prices) is None and usd(10, 10, "absent", prices) is None


def test_shipped_prices_load():
    assert all(isinstance(p, Price) for p in load_prices().values())


def test_llm_client_caches_and_retries_empty(tmp_path):
    calls = []

    def transport(spec, prompt, max_tokens):
        calls.append(prompt)
        return comp("" if len(calls) == 1 else "[\"x\"]")
    llm = LLMClient(SPEC, tmp_path, transport=transport)
    first = llm.complete("answerer", "p", max_tokens=8)
    again = llm.complete("answerer", "p", max_tokens=8)
    assert first.text == again.text == '["x"]' and not first.cached and again.cached
    assert len(calls) == 2  # one empty reply retried, then served from the cache


def test_llm_client_error_keeps_billed_usage(tmp_path):
    def transport(spec, prompt, max_tokens):
        raise CompletionError("truncated", comp("cut", 7, 9))
    with pytest.raises(LLMError) as err:
        LLMClient(SPEC, tmp_path, transport=transport).complete("answerer", "p")
    assert (err.value.response.tokens_in, err.value.response.tokens_out) == (7, 9)


def test_parse_answer_and_scores():
    assert T.parse_answer('```json\n["B", "a", "a"]\n```') == sorted({T.normalise_answer("B"), T.normalise_answer("a")})
    assert T.parse_answer("not json") is None and T.parse_answer('[["x"]]') is None
    assert T.f1(frozenset("ab"), frozenset("a")) == pytest.approx(2 / 3)
    answers = {"q1": {"category": "atomic", "abstention": False, "gold": ["a"], "pred": ["a"], "parse_ok": True},
               "q2": {"category": "atomic", "abstention": False, "gold": ["a"], "pred": [], "parse_ok": False},
               "q3": {"category": "atomic", "abstention": True, "gold": [], "pred": [], "parse_ok": True}}
    assert T.mean_f1(answers) == pytest.approx((1 + 0 + 1) / 3)
    assert T.abstention_accuracy(answers) == 1.0 and T.parse_failures(answers) == 1.0


def test_timeline_renders_observed_graph(graphs):
    lines = render_timeline(graphs[0], max_lines=20)
    assert lines and format_lines(lines).count("\n") >= 0


def test_questions_have_gold_and_are_seeded(graphs, tmp_path):
    obs, truth = graphs
    o = TqaPersona("p", tmp_path, obs, truth)
    qs = generate_questions(o, CFG, seed=1)
    assert qs and {q.category for q in qs if not q.abstention} <= set(CATEGORIES)
    assert [q.qid for q in qs] == [q.qid for q in generate_questions(o, CFG, seed=1)]


def test_answer_persona_scores_with_fake_llm(graphs, tmp_path):
    obs, truth = graphs
    o = TqaPersona("p", tmp_path, obs, truth)
    qs = generate_questions(o, CFG, seed=1)
    replies = iter(["[]"] * len(qs))
    llm = LLMClient(SPEC, tmp_path / "c", transport=lambda s, p, m: comp(next(replies)))
    out = T.answer_persona(o, qs, llm, CFG, answerer_model=SPEC)
    assert set(out) == {q.qid for q in qs} and all(a["parse_ok"] for a in out.values())
    stored = json.loads((tmp_path / T.FILE_TQA).read_text())
    assert stored["answerer_model"] == "gpt-5-mini" and set(stored["answers"]) == set(out)
