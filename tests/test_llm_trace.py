import json
import warnings

import pytest

from privpkg import llm_trace
from privpkg.generator import narrative as n
from privpkg.generator.main import generate
from privpkg.llm import Completion
from tests.test_azure_narrative import OK, bridge, offline_boundaries, reply_for  # noqa: F401

SECRET = 'sk-top-secret-value-1234'


@pytest.fixture
def fake_llm(monkeypatch):
    for key in ('OPENAI_API_KEY', 'ANTHROPIC_API_KEY', 'AZURE_API_KEY', llm_trace.ENV_FLAG):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv('CUSTOM_AZURE_KEY', SECRET)
    calls = []

    def fake(s, prompt, budget, **kw):
        calls.append(prompt)
        return Completion(reply_for(s), 3, 4, 'snapshot', 'completed', {})
    monkeypatch.setattr(n, 'complete', fake)
    return calls


def run(out, **kw):
    generate(out, count=1, sensor_days=1, refine_iters=2, llm_config=bridge(),
             per_persona_dirs=True, **kw)
    return next(out.glob('*/llm_trace'), None)


def test_trace_files_cover_every_call(tmp_path, fake_llm):
    trace = run(tmp_path / 'out')
    names = sorted(p.name for p in trace.glob('*.json'))
    assert names == ['01_story.json', '02_biography.json', '03_refinement_round1.json',
                     '04_judge_round1.json', '05_refinement_round2.json', '06_judge_round2.json']
    for name in names:
        rec = json.loads((trace / name).read_text())
        assert rec['system'] and rec['prompt'] and rec['response'] and rec['cached'] is False
        assert rec['tokens_in'] == 3 and rec['model_id'] == 'snapshot'
    index = [json.loads(line) for line in (trace / 'index.jsonl').read_text().splitlines()]
    assert [i['file'] for i in index] == names
    assert [i['seq'] for i in index] == [1, 2, 3, 4, 5, 6]
    assert [i['round'] for i in index] == [None, None, 1, 1, 2, 2]
    assert len(fake_llm) == 6


def test_trace_has_no_secrets(tmp_path, fake_llm):
    trace = run(tmp_path / 'out')
    text = ''.join(p.read_text() for p in trace.iterdir())
    assert SECRET not in text and 'Authorization' not in text


def test_trace_disabled_by_flag_and_env(tmp_path, fake_llm, monkeypatch):
    assert run(tmp_path / 'a', llm_trace=False) is None
    monkeypatch.setenv(llm_trace.ENV_FLAG, '0')
    assert run(tmp_path / 'b') is None


def test_cache_hit_still_traced(tmp_path, fake_llm):
    out = tmp_path / 'out'
    first = run(out)
    prompts = {p.name: json.loads(p.read_text())['prompt'] for p in first.glob('*.json')}
    n_calls = len(fake_llm)
    second = run(out)
    index = [json.loads(line) for line in (second / 'index.jsonl').read_text().splitlines()]
    cached = {i['role']: i['cached'] for i in index}
    assert cached['story'] and cached['biography'] and cached['refinement']
    assert not cached['narrative_judge']          # the judge is never cached
    assert len(fake_llm) == n_calls + 2           # only the two judge calls reach the model
    for name in ('01_story.json', '02_biography.json', '03_refinement_round1.json'):
        rec = json.loads((second / name).read_text())
        assert rec['cached'] and rec['response'] and rec['prompt'] == prompts[name]
    assert len(index) == 6                        # re-run replaces the old trace


def test_recorder_is_noop_outside_scope(tmp_path):
    assert llm_trace.record('story', 's', 'p', 'r') is None



@pytest.mark.parametrize('extra, expected', [([], True), (['--no-llm-trace'], False)])
def test_cli_flag_reaches_generate(tmp_path, monkeypatch, extra, expected):
    import sys
    import privpkg.cli
    import privpkg.generator.main as main
    from rdflib import ConjunctiveGraph
    seen = []
    monkeypatch.setattr(main, 'generate', lambda **kw: seen.append(kw) or ConjunctiveGraph())
    monkeypatch.setattr(sys, 'argv', ['synthpkg', 'generate', '--count', '1', '--no-llm', '--seed', '42',
                                      '--output', str(tmp_path), *extra])
    privpkg.cli.main()
    assert seen[0]['llm_trace'] is expected


def test_flat_run_keeps_trace_under_output_root(tmp_path, fake_llm):
    out = tmp_path / 'out'
    generate(out, count=1, sensor_days=1, refine_iters=2, llm_config=bridge())
    dirs = list((out / 'llm_trace').iterdir())
    assert len(dirs) == 1 and (dirs[0] / '06_judge_round2.json').is_file()
    assert not any(p.is_dir() and p.name != 'llm_trace' and (p / 'llm_trace').exists() for p in out.iterdir())


def test_per_persona_run_keeps_trace_in_persona_dir(tmp_path, fake_llm):
    out = tmp_path / 'out'
    run(out)
    assert not (out / 'llm_trace').exists()


def test_record_failures_never_break_generation(tmp_path, caplog):
    blocker = tmp_path / 'file'
    blocker.write_text('x')
    with llm_trace.trace_scope(blocker / 'trace'):          # unwritable: parent is a file
        assert llm_trace.record('story', 's', 'p', 'r') is None
        assert 'could not record story' in caplog.text
    with llm_trace.trace_scope(tmp_path / 't'):
        assert llm_trace.record('story', 's', 'p', 'r', model_spec={'x': object()}) is None


def test_failed_trace_does_not_mask_completion_error(tmp_path, monkeypatch):
    from privpkg.llm import CompletionError
    from tests.test_azure_narrative import spec
    def fail(*a, **kw):
        raise CompletionError('truncated', Completion('', 1, 2, 'snap', 'length', {}))
    monkeypatch.setattr(n, 'complete', fail)
    blocker = tmp_path / 'file'
    blocker.write_text('x')
    with llm_trace.trace_scope(blocker / 'trace'), warnings.catch_warnings():
        warnings.simplefilter('error')   # warnings-as-errors must not mask the original error
        with pytest.raises(CompletionError):
            n._configured_call(spec(), 's', 'p', 10, 'story')


def test_story_retry_records_both_attempts(tmp_path, monkeypatch):
    from tests.test_azure_narrative import spec
    answers = iter([json.dumps({'behaviour': {}}), OK])
    monkeypatch.setattr(n, 'complete', lambda *a, **kw: Completion(next(answers), 1, 2, 'snap', 'completed', {}))
    g = n.NarrativeGenerator(tmp_path / 'cache', model_spec=spec(), realism=True)
    with llm_trace.trace_scope(tmp_path / 't'):
        g.generate('remote_employee', 'N', 'E', 'Vienna', 'AT', 'healthy', 'Engineer', 1, realism=True)
    first, second = (json.loads((tmp_path / 't' / f'0{i}_story.json').read_text()) for i in (1, 2))
    assert 'previous answer was rejected' not in first['prompt']
    assert second['prompt'].startswith(first['prompt'])
    assert 'previous answer was rejected' in second['prompt']


def test_failing_trace_move_does_not_fail_flat_run(tmp_path, fake_llm, monkeypatch, caplog):
    import shutil
    def boom(*a, **kw):
        raise OSError('disk gone')
    monkeypatch.setattr(shutil, 'move', boom)
    out = tmp_path / 'out'
    generate(out, count=1, sensor_days=1, refine_iters=1, llm_config=bridge())
    assert (out / 'dataset.nq').exists() and not list((out / 'llm_trace').glob('*/*'))
    assert 'could not keep llm_trace' in caplog.text


def test_stale_flat_trace_is_replaced_not_nested(tmp_path, fake_llm):
    out = tmp_path / 'out'
    generate(out, count=1, sensor_days=1, refine_iters=1, llm_config=bridge())
    dest = next((out / 'llm_trace').iterdir())
    (dest / 'stale.txt').write_text('x')
    generate(out, count=1, sensor_days=1, refine_iters=1, llm_config=bridge())
    assert not (dest / 'stale.txt').exists() and not (dest / 'llm_trace').exists()
