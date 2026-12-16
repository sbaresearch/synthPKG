import hashlib
import json
from dataclasses import replace
from pathlib import Path

import pytest
from privpkg.generator import narrative as n
from privpkg.llm import Completion, CompletionError, ModelSpec
from tests.test_realism import valid_behaviour_block

OK = json.dumps({'behaviour': valid_behaviour_block()})  # a valid writer answer
DIMS = ['social_coherence', 'health_plausibility', 'professional_coherence', 'financial_realism', 'narrative_consistency']
VERDICT = json.dumps({'overall': 3.0, 'overall_critique': 'ok', **{d: 3 for d in DIMS}, **{f'{d}_critique': f'fix {d}' for d in DIMS}})


def reply_for(s):
    """A valid answer for the role of spec ``s``: a verdict for the critic, a writer answer otherwise."""
    return VERDICT if s.deployment == 'critic' else OK


@pytest.fixture(autouse=True)
def offline_boundaries(monkeypatch):
    from privpkg import offline
    from privpkg.generator import personas
    monkeypatch.setattr(personas, '_osm_grounded_locations', lambda *a, **kw: (None, None, {}))
    monkeypatch.setenv(offline.ENV_FLAG, '1')
    with offline.strict_offline():
        yield


def spec(api='responses', deployment='writer'):
    return ModelSpec('azure', 'gpt-6.1-sol' if api == 'responses' else 'claude-opus-5-5',
                     api=api, endpoint='https://example.test', deployment=deployment,
                     api_key_env='CUSTOM_AZURE_KEY', reasoning_effort='low' if api == 'responses' else None)


def bridge():
    return {'writer_refiner': spec().safe_dict(),
            'critic': spec('anthropic_messages', 'critic').safe_dict(),
            'max_tokens': {'story': 77, 'biography': 88, 'refinement': 99, 'critic': 4096}}


def base():
    return n.build_fallback_narrative('remote_employee', 'healthy', 'Name', 'Example', None, seed=1)


def test_all_stages_use_role_and_exact_budget(tmp_path, monkeypatch):
    calls = []
    def complete(s, prompt, budget, **kw):
        calls.append((s, budget, prompt))
        return Completion(reply_for(s), 5, 7, 'returned-model', 'completed', {})
    monkeypatch.setattr(n, 'complete', complete)
    a, b = spec(), spec('anthropic_messages', 'critic')
    narrator = n.NarrativeGenerator(tmp_path, model_spec=a, max_tokens=77)
    narrator.generate('remote_employee', 'Name', 'Example', 'Vienna', 'AT', 'healthy', 'Engineer', 1)
    n.refine_loop(base(), {}, max_rounds=1, writer_spec=a, critic_spec=b,
                  max_tokens=bridge()['max_tokens'], cache_dir=tmp_path)
    assert [(s.deployment, budget) for s, budget, _ in calls] == [('writer', 77), ('writer', 88), ('writer', 99), ('critic', 4096)]
    assert all(s.reasoning_effort == 'low' for s, _, _ in calls[:3])
    entries = [json.loads(p.read_text()) for p in tmp_path.glob('*.json')]
    assert all(e['model_spec'] == a.safe_dict() and e['model_id'] == 'returned-model' for e in entries)




def test_explicit_story_cache_isolated(tmp_path, monkeypatch):
    a = n.NarrativeGenerator(tmp_path, model_spec=spec(), max_tokens=77)
    b = n.NarrativeGenerator(tmp_path, model_spec=replace(spec(), deployment='other'), max_tokens=77)
    c = n.NarrativeGenerator(tmp_path, model_spec=spec(), max_tokens=78)
    args = ('remote_employee', 'Example', 'Vienna', 'healthy', 1)
    assert len({x._cache_key(*args) for x in (a,b,c)}) == 3
    assert len(a._cache_keys(*args)) == 1


def test_story_cache_key_ignores_endpoint(tmp_path):
    a = n.NarrativeGenerator(tmp_path, model_spec=spec(), max_tokens=77)
    b = n.NarrativeGenerator(tmp_path, model_spec=replace(spec(), endpoint='https://<your-resource>.services.ai.azure.com/openai/v1'), max_tokens=77)
    args = ('remote_employee', 'Example', 'Vienna', 'healthy', 1)
    assert a._cache_key(*args) == b._cache_key(*args)


def test_invalid_completion_billing_survives_fallback(tmp_path, monkeypatch):
    monkeypatch.setenv('SYNTHPKG_USAGE_LOG', str(tmp_path / 'usage.jsonl'))
    def fail(*args, **kwargs):
        raise CompletionError('truncated', Completion('', 13, 17, 'snapshot', 'length', {}))
    monkeypatch.setattr(n, 'complete', fail)
    result = n.judge_narrative(base(), {}, model_spec=spec(), max_tokens=4096)
    assert not result.parse_ok and result.model_id == 'snapshot' and result.completion_tokens == 17
    rows = [json.loads(line) for line in (tmp_path / 'usage.jsonl').read_text().splitlines()]
    assert len(rows) == result.attempts == 5   # every retry is billed and logged
    row = rows[0]
    assert row['tokens_in'] == 13 and row['tokens_out'] == 17
    assert row['model_spec'] == spec().safe_dict() and row['error']


@pytest.mark.parametrize('bad', [{'max_tokens': {'story': True}}, {'secret': 'value'}])
def test_bridge_rejects_invalid_config(bad):
    value = bridge() | bad
    with pytest.raises(ValueError):
        n.validate_llm_config(value)


def test_story_budget_metadata_matches_scaled_request(tmp_path, monkeypatch):
    calls = []
    def fake(s, prompt, budget, **kw):
        calls.append(budget)
        return Completion(OK, 1, 2, 'snapshot', 'completed', {})
    monkeypatch.setattr(n, 'complete', fake)
    g = n.NarrativeGenerator(tmp_path, model_spec=spec())
    g.generate('remote_employee', 'N', 'E', 'Vienna', 'AT', 'healthy', 'Engineer', 1,
               realism=True, years_factor=3)
    entry = json.loads(next(tmp_path.glob('*.json')).read_text())
    assert entry['max_tokens'] == calls[0]


def test_explicit_omitted_critic_budget_preserves_default(tmp_path, monkeypatch):
    calls = []
    def fake(s, prompt, budget, **kw):
        calls.append(budget)
        return Completion(VERDICT, 1, 2, 'snapshot', 'completed', {})
    monkeypatch.setattr(n, 'complete', fake)
    n.judge_narrative(base(), {}, model_spec=spec())
    assert calls == [1600]


def test_real_generate_bridge_activates_azure_story_and_refinement(tmp_path, monkeypatch):
    from privpkg.generator.main import generate
    calls = []
    for key in ('OPENAI_API_KEY', 'ANTHROPIC_API_KEY', 'AZURE_API_KEY'):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv('CUSTOM_AZURE_KEY', 'fake')
    def fake(s, prompt, budget, **kw):
        calls.append((s.deployment, budget))
        return Completion(reply_for(s), 1, 2, 'snapshot', 'completed', {})
    monkeypatch.setattr(n, 'complete', fake)
    generate(tmp_path / 'out', count=1, sensor_days=1, refine_iters=1,
             llm_config=bridge())
    assert calls == [('writer',77), ('writer',88), ('writer',99), ('critic',4096)]


def test_cli_passes_azure_config_without_direct_key(tmp_path, monkeypatch):
    import sys
    import privpkg.cli
    import privpkg.generator.main as main
    from rdflib import ConjunctiveGraph
    monkeypatch.setenv('CUSTOM_AZURE_KEY', 'fake')
    for key in ('OPENAI_API_KEY', 'ANTHROPIC_API_KEY', 'AZURE_API_KEY'):
        monkeypatch.delenv(key, raising=False)
    p = tmp_path / 'bridge.json'
    p.write_text(json.dumps(bridge()))
    seen = []
    def fake(**kw):
        seen.append(kw)
        return ConjunctiveGraph()
    monkeypatch.setattr(main, 'generate', fake)
    monkeypatch.setattr(sys, 'argv', ['synthpkg', 'generate', '--count', '1', '--llm-config', str(p), '--refine-iters', '1'])
    privpkg.cli.main()
    assert seen[0]['llm_config'] == bridge()
    assert seen[0]['use_llm_narrative']


def test_legacy_gpt5_narrator_keeps_provider_effort_default(tmp_path, monkeypatch):
    import io
    calls=[]
    class Response(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self,*a): pass
    def fake(request, **kw):
        calls.append(json.loads(request.data))
        return Response(b'{"output_text":"{}"}')
    monkeypatch.setattr(n.urllib.request, 'urlopen', fake)
    narrator = n.NarrativeGenerator(tmp_path, provider='openai', model='gpt-5-mini', api_key='fake')
    narrator._call_llm('remote_employee','N','E','Vienna','AT','healthy','Engineer',False)
    assert 'reasoning' not in calls[0] and 'temperature' not in calls[0]


@pytest.mark.no_osm  # de_AT/Graz has no cached OSM data; the test is about key resolution
def test_worker_gate_resolves_configured_key_independently(tmp_path, monkeypatch):
    import privpkg.generator.main as main
    from privpkg.generator.personas import PersonaFactory
    monkeypatch.setenv('CUSTOM_AZURE_KEY', 'fake')
    monkeypatch.setattr(main, 'generate_persona', lambda *a, **kw: None)
    calls = []
    def fake(s, prompt, budget, **kw):
        calls.append(s)
        return Completion(OK, 1, 2, 'snapshot', 'completed', {})
    monkeypatch.setattr(n, 'complete', fake)
    p = PersonaFactory(seed=1).generate_batch(1)[0]
    args = (p, str(tmp_path/'out'), True, None, str(tmp_path/'cache'), 1,
            False, 'anthropic', None, 0, 'anthropic', None, str(tmp_path/'cache'),
            4.5, 'openai', None, True, None, True, True, True, bridge())
    main._generate_one(args)
    assert len(calls) == 1 and calls[0].key_env() == 'CUSTOM_AZURE_KEY'


def test_worker_history_retains_critic_failure_diagnostics(tmp_path, monkeypatch):
    import privpkg.generator.main as main
    monkeypatch.setenv('CUSTOM_AZURE_KEY', 'fake')
    monkeypatch.setattr(main, 'generate_persona', lambda *a, **kw: None)
    def fake(s, prompt, budget, **kw):
        if s.deployment == 'critic':
            raise CompletionError('truncated', Completion('',13,17,'critic-snapshot','length',{}))
        return Completion(OK,1,2,'writer-snapshot','completed',{})
    monkeypatch.setattr(n, 'complete', fake)
    main.generate(tmp_path/'out', count=1, sensor_days=1, refine_iters=1, llm_config=bridge(), per_persona_dirs=True)
    row = json.loads(next((tmp_path/'out').glob('*/refine_history.json')).read_text())[0]
    assert row['model_id'] == 'critic-snapshot' and row['completion_tokens'] == 17
    assert row['error'] and row['stop_reason'] == 'length' and not row['parse_ok']


def test_mixed_environment_never_passes_direct_key_to_azure(tmp_path, monkeypatch):
    import privpkg.generator.main as main
    monkeypatch.setenv('CUSTOM_AZURE_KEY', 'azure-fake')
    monkeypatch.setenv('OPENAI_API_KEY', 'direct-fake')
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'other-direct-fake')
    monkeypatch.setattr(main, 'generate_persona', lambda *a, **kw: None)
    seen = []
    def fake(s, prompt, budget, **kw):
        seen.append((s.provider, s.key_env(), kw.get('api_key')))
        return Completion(reply_for(s),1,2,'snapshot','completed',{})
    monkeypatch.setattr(n, 'complete', fake)
    main.generate(tmp_path/'out', count=1, sensor_days=1, refine_iters=1, llm_config=bridge())
    assert len(seen) == 4
    assert all(provider == 'azure' and env == 'CUSTOM_AZURE_KEY' and key in (None, 'azure-fake')
               for provider, env, key in seen)


@pytest.mark.parametrize('stage', ['story','biography','refinement'])
def test_billed_invalid_writer_output_survives_fallback(tmp_path, monkeypatch, stage):
    monkeypatch.setenv('SYNTHPKG_USAGE_LOG', str(tmp_path/'usage.jsonl'))
    def fail(*a, **kw):
        raise CompletionError('truncated', Completion('',13,17,'writer-snapshot','length',{}))
    monkeypatch.setattr(n, 'complete', fail)
    if stage == 'story':
        g = n.NarrativeGenerator(tmp_path/'cache', model_spec=spec(), max_tokens=77)
        with pytest.raises(CompletionError):
            g.generate('remote_employee','N','E','Vienna','AT','healthy','Engineer',1)
    else:
        with pytest.warns(RuntimeWarning, match='invalid completion'):
            if stage == 'biography':
                original = base()
                assert n.generate_biography(original,{},model_spec=spec(),cache_dir=tmp_path/'cache') is original
            else:
                r = n.generate_refinement(base(),{},model_spec=spec(),cache_dir=tmp_path/'cache')
                assert 'invalid completion' in r.refinement_notes
    row = json.loads((tmp_path/'usage.jsonl').read_text())
    assert (row['tokens_in'],row['tokens_out'],row['model_id'],row['role']) == (13,17,'writer-snapshot',stage)
    assert not list((tmp_path/'cache').glob('*.json'))






def test_critic_invalid_json_retains_returned_diagnostics(monkeypatch):
    monkeypatch.setattr(n,'complete',lambda *a, **kw: Completion('bad-json',3,4,'snapshot','completed',{}))
    result=n.judge_narrative(base(),{},model_spec=spec())
    assert not result.parse_ok and result.error
    assert result.model_id == 'snapshot' and result.completion_tokens == 4
    assert result.stop_reason == 'completed'
    assert result.attempts == n.JUDGE_MAX_ATTEMPTS == 5
    assert result.raw_reply_sha == hashlib.sha256(b'bad-json').hexdigest()


def judge_replies(monkeypatch, replies):
    """Make the critic answer ``replies`` in turn (the last one repeats); returns the prompts it received."""
    prompts = []
    def fake(s, prompt, budget, **kw):
        prompts.append(prompt)
        reply = replies[min(len(prompts), len(replies)) - 1]
        if isinstance(reply, Exception):
            raise reply
        return Completion(reply, 3, 4, 'snapshot', 'completed', {})
    monkeypatch.setattr(n, 'complete', fake)
    return prompts


def test_judge_reads_a_fenced_verdict(monkeypatch):
    prompts = judge_replies(monkeypatch, ['```json\n' + VERDICT + '\n```'])
    result = n.judge_narrative(base(), {}, model_spec=spec())
    assert result.parse_ok and result.overall == 3.0 and result.attempts == 1 and len(prompts) == 1
    assert result.social_coherence_critique == 'fix social_coherence'


def test_judge_retries_a_malformed_reply_with_a_defect_line(monkeypatch):
    stray_brace = VERDICT[:-1] + '},}'   # the v2 failure: a stray brace after a value ("Extra data")
    prompts = judge_replies(monkeypatch, [stray_brace, stray_brace, VERDICT])
    result = n.judge_narrative(base(), {}, model_spec=spec())
    assert result.parse_ok and result.attempts == 3 and result.error == ''
    assert result.raw_reply_sha == hashlib.sha256(VERDICT.encode()).hexdigest()
    assert 'Previous reply was invalid' not in prompts[0]
    assert prompts[1].count('Previous reply was invalid') == 1 and prompts[2].count('Previous reply was invalid') == 2
    assert len(set(prompts)) == 3   # each retry is a new prompt, so never a cache hit


def test_judge_retries_a_reply_truncated_at_the_token_cap(monkeypatch):
    cut = CompletionError('Messages output not completed', Completion('{"overall": 3', 5, 4096, 'snapshot', 'max_tokens', {}))
    prompts = judge_replies(monkeypatch, [cut, VERDICT])
    result = n.judge_narrative(base(), {}, model_spec=spec(), max_tokens=4096)
    assert result.parse_ok and result.attempts == 2 and len(prompts) == 2


@pytest.mark.parametrize('reply', ['[]', json.dumps({'overall': 3}), json.dumps({'overall': True})])
def test_judge_rejects_a_reply_without_scores(monkeypatch, reply):
    prompts = judge_replies(monkeypatch, [reply])
    result = n.judge_narrative(base(), {}, model_spec=spec())
    assert not result.parse_ok and result.error and len(prompts) == 5


def test_judge_does_not_retry_when_no_reply_came_back(monkeypatch):
    prompts = judge_replies(monkeypatch, [OSError('connection reset')])
    result = n.judge_narrative(base(), {}, model_spec=spec())
    assert not result.parse_ok and result.raw_reply_sha == '' and len(prompts) == 1


def run_loop(monkeypatch, tmp_path, verdicts, rounds=2):
    """refine_loop with a scripted critic; returns (history, refinement prompts)."""
    refinements = []
    verdicts = iter(verdicts)
    def fake(s, prompt, budget, **kw):
        if s.deployment == 'critic':
            return Completion(next(verdicts), 1, 2, 'snapshot', 'completed', {})
        if 'Address each weak dimension' in prompt or 'critique' in prompt.lower():
            refinements.append(prompt)
        return Completion('{}', 1, 2, 'snapshot', 'completed', {})
    monkeypatch.setattr(n, 'complete', fake)
    _, history = n.refine_loop(base(), {}, max_rounds=rounds, biography_boost=False,
                               writer_spec=spec(), critic_spec=spec('anthropic_messages', 'critic'),
                               max_tokens=bridge()['max_tokens'], cache_dir=tmp_path)
    return history, refinements


def test_refine_loop_marks_a_critique_that_reached_the_next_refinement(monkeypatch, tmp_path):
    history, _ = run_loop(monkeypatch, tmp_path, [VERDICT, VERDICT])
    assert [r.judge.parse_ok for r in history] == [True, True]
    assert [r.critique_applied for r in history] == [True, False]   # round 2's verdict feeds nothing


def test_refine_loop_recovers_a_fenced_round_one_verdict_and_applies_it(monkeypatch, tmp_path):
    history, refinements = run_loop(monkeypatch, tmp_path, ['```json\n' + VERDICT + '\n```', VERDICT])
    assert history[0].judge.parse_ok and history[0].critique_applied
    assert 'fix social_coherence' in refinements[-1]   # the next refinement prompt carries the critique


def test_refine_loop_without_a_parsed_verdict_runs_the_next_round_uncritiqued(monkeypatch, tmp_path):
    history, _ = run_loop(monkeypatch, tmp_path, ['not json'] * 5 + [VERDICT])
    assert [r.judge.parse_ok for r in history] == [False, True]
    assert history[0].judge.attempts == 5 and history[0].judge.raw_reply_sha and history[0].judge.error
    assert [r.critique_applied for r in history] == [False, False]


def test_refine_history_file_records_error_sha_and_critique_applied(monkeypatch, tmp_path):
    from privpkg.generator.main import generate
    monkeypatch.setenv('CUSTOM_AZURE_KEY', 'fake')
    def fake(s, prompt, budget, **kw):
        return Completion('not json' if s.deployment == 'critic' else OK, 1, 2, 'snapshot', 'completed', {})
    monkeypatch.setattr(n, 'complete', fake)
    out = generate(tmp_path / 'out', count=1, sensor_days=1, refine_iters=1, llm_config=bridge(), per_persona_dirs=True)
    history = json.loads(next((tmp_path / 'out').rglob('refine_history.json')).read_text())
    assert history[0]['parse_ok'] is False and history[0]['error']
    assert history[0]['raw_reply_sha'] == hashlib.sha256(b'not json').hexdigest()
    assert history[0]['attempts'] == 5 and history[0]['critique_applied'] is False


def test_story_cache_miss_aborts_when_the_cache_is_required(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(n, 'complete', lambda *a, **kw: calls.append(a) or Completion(OK, 1, 2, 'snapshot', 'completed', {}))
    monkeypatch.setenv(n.REQUIRE_STORY_CACHE_ENV, '1')
    narrator = n.NarrativeGenerator(tmp_path, model_spec=spec(), max_tokens=77)
    with pytest.raises(n.StoryCacheMiss, match='story cache miss'):
        narrator.generate('remote_employee', 'Name', 'Example', 'Vienna', 'AT', 'healthy', 'Engineer', 1, realism=True)
    assert calls == []   # no provider call was attempted
    monkeypatch.delenv(n.REQUIRE_STORY_CACHE_ENV)
    narrator.generate('remote_employee', 'Name', 'Example', 'Vienna', 'AT', 'healthy', 'Engineer', 1, realism=True)
    monkeypatch.setenv(n.REQUIRE_STORY_CACHE_ENV, '1')   # now cached: a replay is allowed
    narrator.generate('remote_employee', 'Name', 'Example', 'Vienna', 'AT', 'healthy', 'Engineer', 1, realism=True)
    assert len(calls) == 1


def test_story_cache_miss_is_not_swallowed_by_the_rule_based_fallback(tmp_path, monkeypatch):
    from privpkg.generator.main import generate
    monkeypatch.setenv('CUSTOM_AZURE_KEY', 'fake')
    monkeypatch.setenv(n.REQUIRE_STORY_CACHE_ENV, '1')
    monkeypatch.setattr(n, 'complete', lambda *a, **kw: pytest.fail('a provider was called'))
    with pytest.raises(n.StoryCacheMiss):
        generate(tmp_path / 'out', count=1, sensor_days=1, refine_iters=1, llm_config=bridge(), use_llm_narrative=True)


def test_refinement_cache_includes_actual_critic_feedback(tmp_path, monkeypatch):
    calls=[]
    def fake(*a, **kw):
        calls.append(a)
        return Completion(OK,1,2,'snapshot','completed',{})
    monkeypatch.setattr(n,'complete',fake)
    for feedback in ['name specific contacts','fix financial amounts']:
        n.generate_refinement(base(),{},judge_critique={'iteration':1,'overall_reason':feedback},
                              model_spec=spec(),cache_dir=tmp_path)
    assert len(calls) == 2


def test_parallel_worker_tuples_keep_safe_roles_and_budgets(tmp_path, monkeypatch):
    import privpkg.generator.main as main
    monkeypatch.setenv('CUSTOM_AZURE_KEY','fake')
    monkeypatch.setattr(main,'generate_persona',lambda *a, **kw: None)
    tuples=[]
    calls=[]
    class Pool:
        def __init__(self, processes): assert processes == 2
        def __enter__(self): return self
        def __exit__(self,*a): pass
        def map(self, fn, args):
            tuples.extend(args)
            return [fn(arg) for arg in args]
    def fake(s,prompt,budget,**kw):
        calls.append((s.deployment,budget))
        return Completion(reply_for(s),1,2,'snapshot','completed',{})
    monkeypatch.setattr(main.multiprocessing,'Pool',Pool)
    monkeypatch.setattr(main.multiprocessing,'cpu_count',lambda:2)
    monkeypatch.setattr(n,'complete',fake)
    main.generate(tmp_path/'out',count=2,workers=2,sensor_days=1,refine_iters=1,llm_config=bridge())
    assert len(tuples) == 2 and all(args[21] == bridge() for args in tuples)
    assert calls == [('writer',77),('writer',88),('writer',99),('critic',4096)] * 2


@pytest.mark.parametrize('credential', ['', '   '])
def test_missing_critic_key_fails_before_persona_or_story(tmp_path, monkeypatch, credential):
    import privpkg.generator.main as main
    from privpkg.generator.personas import PersonaFactory
    config = bridge()
    config['critic']['api_key_env'] = 'CRITIC_ONLY_KEY'
    monkeypatch.setenv('CUSTOM_AZURE_KEY','fake')
    monkeypatch.setenv('CRITIC_ONLY_KEY',credential)
    def expensive(*a, **kw):
        raise AssertionError('persona generation must not start')
    monkeypatch.setattr(PersonaFactory,'generate_batch',expensive)
    with pytest.raises(ValueError, match='CRITIC_ONLY_KEY'):
        main.generate(tmp_path/'out',count=1,refine_iters=1,llm_config=config)






@pytest.mark.parametrize('flag',['--llm-provider','--judge-provider'])
def test_cli_azure_without_bridge_fails_before_generation(monkeypatch,flag):
    import sys
    import privpkg.cli
    from privpkg.generator.personas import PersonaFactory
    monkeypatch.setattr(PersonaFactory,'generate_batch',lambda *a, **kw: pytest.fail('ambiguous Azure route generated a persona'))
    monkeypatch.setattr(sys,'argv',['synthpkg','generate','--count','1',flag,'azure'])
    with pytest.raises(ValueError,match='Azure roles require --llm-config'):
        privpkg.cli.main()


