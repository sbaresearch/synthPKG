"""Offline request contracts: SDK clients are replaced at the network boundary."""
import json
import sys
from dataclasses import FrozenInstanceError
from types import SimpleNamespace as NS

import pytest

from privpkg import llm

ENDPOINT = 'https://example.services.ai.azure.com'


def spec(api='responses', model='gpt-6.1-sol', **kw):
    return llm.model_spec(dict(provider='azure', model=model, api=api,
                               endpoint=ENDPOINT, deployment='arbitrary-alias', **kw))


def sdk_timeout(read, connect):
    return ('timeout', read, connect)


def fake_sdk(monkeypatch, response, kind='openai'):
    captured = {}
    def create(**kw):
        captured['request'] = kw
        return response
    def client(**kw):
        captured['client'] = kw
        captured['closed'] = False
        def close():
            captured['closed'] = True
        return NS(responses=NS(create=create), chat=NS(completions=NS(create=create)),
                  messages=NS(create=create), close=close)
    monkeypatch.setitem(sys.modules, kind, NS(OpenAI=client, AnthropicFoundry=client, Anthropic=client,
                                           Timeout=lambda read, connect: sdk_timeout(read, connect)))
    return captured


def response(**kw):
    return NS(status='completed', error=None, incomplete_details=None, output=[],
              output_text='{"ok": true}', model='returned-version',
              usage=NS(input_tokens=11, output_tokens=7, total_tokens=18,
                       output_tokens_details=NS(reasoning_tokens=5)), **kw)


def test_responses_routes_alias_and_explicit_reasoning_without_temperature(monkeypatch):
    call = fake_sdk(monkeypatch, response())
    result = llm.complete(spec(reasoning_effort='low'), 'Return JSON', 6000,
                          json_object=True, api_key='test-secret')
    assert call['client'] == dict(api_key='test-secret', base_url=ENDPOINT+'/openai/v1/',
                                  timeout=sdk_timeout(600.0, 10.0), max_retries=3)
    assert call['request'] == dict(model='arbitrary-alias', input='Return JSON',
        max_output_tokens=6000, reasoning={'effort':'low'}, text={'format':{'type':'json_object'}})
    assert (result.text, result.input_tokens, result.output_tokens, result.model, result.finish_reason) == (
        '{"ok": true}', 11, 7, 'returned-version', 'completed')
    assert result.usage['output_tokens_details']['reasoning_tokens'] == 5


def test_messages_foundry_ignores_thinking_blocks_and_counts_cached_input(monkeypatch):
    r = NS(content=[NS(type='thinking', thinking='secret reasoning'),
                    NS(type='text', text='{"ok":'), NS(type='text', text='true}')],
           stop_reason='end_turn', model='claude-returned',
           usage=NS(input_tokens=3, cache_creation_input_tokens=4, cache_read_input_tokens=5, output_tokens=9))
    call = fake_sdk(monkeypatch, r, 'anthropic')
    result = llm.complete(spec('anthropic_messages', 'claude-opus-5-5'), 'JSON please', 4096,
                          json_object=True, api_key='test')
    assert call['client']['base_url'] == ENDPOINT+'/anthropic'
    assert call['request'] == dict(model='arbitrary-alias', max_tokens=4096,
                                  messages=[{'role':'user','content':'JSON please'}])
    assert (result.text, result.input_tokens, result.output_tokens) == ('{"ok":true}', 12, 9)


def test_chat_deepseek_uses_max_tokens_and_answer_content_only(monkeypatch):
    r = NS(choices=[NS(finish_reason='stop', message=NS(content='<think>{"wrong":1}</think>\n{"ok":1}',
                   reasoning_content='not the answer', refusal=None))],
           model='deepseek-returned', usage=NS(prompt_tokens=4, completion_tokens=15, total_tokens=19))
    call = fake_sdk(monkeypatch, r)
    result = llm.complete(spec('chat_completions', 'DeepSeek-V4-Pro', json_mode=False,
                              max_tokens_parameter='max_tokens'), 'JSON please', 4096,
                          json_object=True, api_key='test')
    assert call['request'] == dict(model='arbitrary-alias', max_tokens=4096,
                                  messages=[{'role':'user','content':'JSON please'}])
    assert (result.text, result.input_tokens, result.output_tokens) == ('{"ok":1}',4,15)


@pytest.mark.parametrize('raw', [
    {}, {'provider':'unknown','model':'x'}, {'provider':'azure','model':'x'},
    {'provider':'openai','model':'x','unexpected':1},
    {'provider':'openai','model':'x','api_key':'never-allowed'},
])
def test_invalid_basic_configuration_fails_early(raw):
    with pytest.raises(ValueError):
        llm.model_spec(raw, 'writer')


@pytest.mark.parametrize('field,value', [
    ('api','unknown'), ('api',None), ('deployment',''), ('endpoint','http://resource'),
    ('endpoint','https://user:password@resource'), ('endpoint',ENDPOINT+'?api-key=secret'),
    ('endpoint',ENDPOINT+'#secret'), ('api_key_env','not an env variable'),
    ('temperature',True), ('temperature',float('nan')), ('temperature',float('inf')),
    ('json_mode',1), ('reasoning_effort','invalid'), ('reasoning_effort','none'),
    ('max_tokens_parameter','max_tokens'),
])
def test_invalid_explicit_configuration_fails_early(field,value):
    raw = dict(provider='azure', model='gpt-6.1-sol', api='responses',
               endpoint=ENDPOINT,deployment='alias')
    raw[field] = value
    with pytest.raises(ValueError):
        llm.model_spec(raw)


@pytest.mark.parametrize('api,model,kw', [
    ('anthropic_messages','claude-opus-5-5',{'json_mode':True}),
    ('anthropic_messages','claude-opus-5-5',{'max_tokens_parameter':'max_output_tokens'}),
    ('chat_completions','DeepSeek-V4-Pro',{'reasoning_effort':'low'}),
    ('chat_completions','DeepSeek-V4-Pro',{'temperature':0}),
    ('chat_completions','DeepSeek-V4-Pro',{'max_tokens_parameter':'max_output_tokens'}),
])
def test_unsupported_controls_are_rejected_instead_of_dropped(api,model,kw):
    with pytest.raises(ValueError):
        spec(api,model,**kw)


def test_safe_immutable_identity_never_resolves_credentials(monkeypatch):
    monkeypatch.setenv('AZURE_API_KEY','secret-one')
    a = spec(reasoning_effort='low')
    before = a.identity()
    monkeypatch.setenv('AZURE_API_KEY','secret-two')
    assert a.identity() == before
    assert 'secret' not in json.dumps(a.safe_dict())
    assert a.safe_dict()['reasoning_effort'] == 'low'
    assert 'temperature' not in a.safe_dict()
    assert a.key_env() == 'AZURE_API_KEY'
    with pytest.raises(FrozenInstanceError):
        a.model = 'changed'
    for change in ({'deployment':'elsewhere'},{'endpoint':'https://different.example'},
                   {'reasoning_effort':'high'},{'json_mode':False}, {'api_key_env':'OTHER_KEY'}):
        raw = a.safe_dict() | change
        assert llm.model_spec(raw).identity() != before
    assert llm.model_spec({'provider':'openai','model':'gpt-5-mini'}).safe_dict() == {
        'provider':'openai','model':'gpt-5-mini'}


def test_missing_key_fails_before_client_construction(monkeypatch):
    monkeypatch.delenv('AZURE_API_KEY',raising=False)
    call = fake_sdk(monkeypatch,response())
    with pytest.raises(ValueError,match='AZURE_API_KEY'):
        llm.complete(spec(),'prompt',10)
    assert call == {}


@pytest.mark.parametrize('api,r', [
    ('responses',NS(status='incomplete', incomplete_details=NS(reason='max_output_tokens'),
                    error=None,output_text='partial',output=[],model='actual',usage=NS(input_tokens=3,output_tokens=4))),
    ('responses',NS(status='completed',error=None,output_text='',output=[NS(type='message',content=[NS(type='refusal',refusal='no')])],
                    model='actual',usage=NS(input_tokens=3,output_tokens=4))),
    ('chat_completions',NS(choices=[NS(finish_reason='length',message=NS(content='partial',refusal=None))],
                          model='actual',usage=NS(prompt_tokens=3,completion_tokens=4))),
    ('chat_completions',NS(choices=[NS(finish_reason='stop',message=NS(content=None,reasoning_content='{"wrong":1}',refusal=None))],
                          model='actual',usage=NS(prompt_tokens=3,completion_tokens=4))),
    ('chat_completions',NS(choices=[NS(finish_reason='stop',message=NS(content='<think>unfinished {"wrong":1}',refusal=None))],
                          model='actual',usage=NS(prompt_tokens=3,completion_tokens=4))),
    ('anthropic_messages',NS(content=[NS(type='text',text='partial')],stop_reason='max_tokens',model='actual',usage=NS(input_tokens=3,output_tokens=4))),
    ('anthropic_messages',NS(content=[],stop_reason='refusal',model='actual',usage=NS(input_tokens=3,output_tokens=4))),
])
def test_invalid_outputs_preserve_usage_without_exposing_prompt(monkeypatch,api,r):
    fake_sdk(monkeypatch,r,'anthropic' if api=='anthropic_messages' else 'openai')
    with pytest.raises(llm.CompletionError) as error:
        llm.complete(spec(api,'arbitrary-scientific-model'),'sensitive-prompt',10,api_key='sensitive-key')
    assert error.value.completion.input_tokens == 3
    assert error.value.completion.output_tokens == 4
    assert error.value.completion.model == 'actual'
    assert 'sensitive' not in str(error.value)


@pytest.mark.parametrize('api,path', [('responses','/anthropic'),('anthropic_messages','/openai/v1'),
                                      ('chat_completions','/unknown')])
def test_azure_endpoint_api_path_mismatch_is_rejected(api,path):
    with pytest.raises(ValueError):
        llm.model_spec(dict(provider='azure',model='arbitrary',api=api,
                            endpoint=ENDPOINT+path,deployment='alias'))


@pytest.mark.parametrize('provider,api', [('google','responses'),('anthropic','responses'),('openai','anthropic_messages')])
def test_direct_provider_api_mismatch_is_rejected(provider,api):
    with pytest.raises(ValueError):
        llm.model_spec(dict(provider=provider,model='arbitrary',api=api))


def test_responses_json_flag_and_explicit_temperature_are_respected(monkeypatch):
    call = fake_sdk(monkeypatch,response())
    llm.complete(spec(json_mode=False,temperature=0.5),'plain text',19,json_object=True,api_key='test')
    assert 'text' not in call['request']
    assert call['request']['temperature'] == 0.5
    assert 'reasoning' not in call['request']


def test_chat_explicit_json_and_alternate_token_cap(monkeypatch):
    call = fake_sdk(monkeypatch,NS(choices=[NS(finish_reason='stop',message=NS(content='{}'))],usage=None,model='r'))
    result = llm.complete(spec('chat_completions','other',json_mode=True,
                              max_tokens_parameter='max_completion_tokens'), 'JSON',33,json_object=True,api_key='test')
    assert call['request']['max_completion_tokens'] == 33
    assert call['request']['response_format'] == {'type':'json_object'}
    assert 'max_tokens' not in call['request']
    assert result.input_tokens is None and result.output_tokens is None


def test_messages_effort_uses_output_config_without_disabling_thinking(monkeypatch):
    call = fake_sdk(monkeypatch,NS(content=[NS(type='text',text='ok')], stop_reason='end_turn',usage=None,model='r'),'anthropic')
    llm.complete(spec('anthropic_messages','claude-opus-5-5',reasoning_effort='high'),'prompt',5,api_key='test')
    assert call['request']['output_config'] == {'effort':'high'}
    assert 'thinking' not in call['request']


@pytest.mark.parametrize('model,want', [('gpt-5-mini',{'reasoning':{'effort':'low'}}),('other',{'temperature':0})])
def test_legacy_direct_openai_preserves_request_defaults(monkeypatch,model,want):
    call = fake_sdk(monkeypatch,response())
    llm.complete(llm.ModelSpec('openai',model),'prompt',20,api_key='test')
    assert call['request'] == dict(model=model,input='prompt',max_output_tokens=20,**want)
    assert 'base_url' not in call['client']


def test_legacy_anthropic_preserves_default_temperature(monkeypatch):
    call = fake_sdk(monkeypatch,NS(content=[NS(type='text',text='ok')],stop_reason='end_turn',usage=None,model='r'),'anthropic')
    llm.complete(llm.ModelSpec('anthropic','claude-model'),'prompt',20,api_key='test')
    assert call['request']['temperature'] == 0


@pytest.mark.parametrize('max_tokens', [True,0,-1,1.5])
def test_bad_budget_fails_before_transport(monkeypatch,max_tokens):
    call = fake_sdk(monkeypatch,response())
    with pytest.raises(ValueError):
        llm.complete(spec(),'prompt',max_tokens,api_key='test')
    assert call == {}


def test_configured_key_and_endpoint_suffix_are_used_exactly(monkeypatch):
    monkeypatch.setenv('ROLE_KEY','test-secret')
    s = llm.model_spec(dict(provider='azure',model='gpt-6.1-sol',deployment='alias',
                           endpoint=ENDPOINT+'/openai/v1/',api='responses',api_key_env='ROLE_KEY'))
    call = fake_sdk(monkeypatch,response())
    llm.complete(s,'prompt',2)
    assert call['client']['api_key'] == 'test-secret'
    assert call['client']['base_url'] == ENDPOINT+'/openai/v1/'


def test_google_legacy_transport_is_bounded_and_extracts_usage(monkeypatch):
    captured = {}
    def create(**kw):
        captured['request'] = kw
        return NS(text='ok',model_version='gemini-returned',
                  candidates=[NS(finish_reason=NS(value='STOP'))],
                  usage_metadata=NS(prompt_token_count=4,candidates_token_count=6))
    def client(**kw):
        captured['client'] = kw
        return NS(models=NS(generate_content=create))
    types = NS(HttpOptions=lambda **kw: kw,GenerateContentConfig=lambda **kw: kw)
    genai = NS(Client=client,types=types)
    monkeypatch.setitem(sys.modules,'google',NS(genai=genai))
    monkeypatch.setitem(sys.modules,'google.genai',genai)
    result = llm.complete(llm.ModelSpec('google','gemini-model'),'prompt',20,api_key='test')
    assert captured['client'] == {'api_key':'test','http_options':{'timeout':600000}}
    assert captured['request']['config'] == {'temperature':0,'max_output_tokens':20}
    assert (result.input_tokens,result.output_tokens,result.model) == (4,6,'gemini-returned')


def test_endpoint_rejects_empty_userinfo():
    with pytest.raises(ValueError):
        llm.model_spec(dict(provider='azure',model='x',api='responses',
                            endpoint='https://@resource.example',deployment='alias'))


def test_transport_defaults(monkeypatch):
    monkeypatch.delenv("PRIVPKG_LLM_TIMEOUT_S", raising=False)
    monkeypatch.delenv("PRIVPKG_LLM_MAX_RETRIES", raising=False)
    monkeypatch.delenv("PRIVPKG_LLM_CONNECT_TIMEOUT_S", raising=False)
    assert llm.transport_settings() == (600.0, 10.0, 3)


def test_transport_env_override(monkeypatch):
    monkeypatch.setenv("PRIVPKG_LLM_TIMEOUT_S", "90")
    monkeypatch.setenv("PRIVPKG_LLM_MAX_RETRIES", "0")
    monkeypatch.setenv("PRIVPKG_LLM_CONNECT_TIMEOUT_S", "3")
    assert llm.transport_settings() == (90.0, 3.0, 0)


def test_transport_bad_timeout_fails_fast(monkeypatch):
    monkeypatch.setenv("PRIVPKG_LLM_TIMEOUT_S", "abc")
    with pytest.raises(ValueError, match="PRIVPKG_LLM_TIMEOUT_S"):
        llm.transport_settings()


def test_transport_connect_timeout_is_capped_by_read_timeout(monkeypatch):
    monkeypatch.setenv("PRIVPKG_LLM_TIMEOUT_S", "5")
    monkeypatch.delenv("PRIVPKG_LLM_CONNECT_TIMEOUT_S", raising=False)
    assert llm.transport_settings() == (5.0, 5.0, 3)


@pytest.mark.parametrize("raw", ["abc", "0", "-1", "nan", "inf"])
def test_transport_bad_connect_timeout_fails_fast(monkeypatch, raw):
    monkeypatch.setenv("PRIVPKG_LLM_CONNECT_TIMEOUT_S", raw)
    with pytest.raises(ValueError, match="PRIVPKG_LLM_CONNECT_TIMEOUT_S"):
        llm.transport_settings()


@pytest.mark.parametrize('api,model,kind,r', [
    ('responses', 'gpt-6.1-sol', 'openai', response()),
    ('anthropic_messages', 'claude-opus-5-5', 'anthropic',
     NS(content=[NS(type='text', text='ok')], stop_reason='end_turn', usage=None, model='r')),
    ('chat_completions', 'DeepSeek-V4-Pro', 'openai',
     NS(choices=[NS(finish_reason='stop', message=NS(content='ok', refusal=None))], usage=None, model='r')),
])
def test_client_is_closed_after_call(monkeypatch, api, model, kind, r):
    call = fake_sdk(monkeypatch, r, kind)
    llm.complete(spec(api, model), 'prompt', 10, api_key='test')
    assert call['closed'] is True


def test_client_is_closed_when_request_fails(monkeypatch):
    call = fake_sdk(monkeypatch, response())
    def boom(**kw):
        raise RuntimeError('network')
    monkeypatch.setitem(sys.modules, 'openai', NS(OpenAI=lambda **kw: NS(
        responses=NS(create=boom), close=lambda: call.__setitem__('closed', True)),
        Timeout=sdk_timeout))
    with pytest.raises(RuntimeError):
        llm.complete(spec(), 'prompt', 10, api_key='test')
    assert call['closed'] is True


class _Stop(Exception):
    pass


@pytest.mark.parametrize('api,model,provider', [
    ('responses', 'gpt-6.1-sol', 'openai'),
    ('chat_completions', 'gpt-6.1-sol', 'openai'),
    ('anthropic_messages', 'claude-opus-5-5', 'anthropic'),
])
def test_complete_builds_real_sdk_clients(monkeypatch, api, model, provider):
    """Real SDK construction through complete(); the request is stopped before any network call."""
    sdk = pytest.importorskip(provider)
    def stop(*a, **k):
        raise _Stop
    if api == 'responses':
        monkeypatch.setattr('openai.resources.responses.Responses.create', stop)
    elif api == 'chat_completions':
        monkeypatch.setattr('openai.resources.chat.completions.Completions.create', stop)
    else:
        monkeypatch.setattr('anthropic.resources.messages.Messages.create', stop)
    with pytest.raises(_Stop):
        llm.complete(spec(api=api, model=model), 'hi', 10, api_key='dummy')


@pytest.mark.parametrize('r,want',[
    (NS(status='incomplete',incomplete_details=NS(reason='content_filter'),error=None,output_text='',output=[],model='m',usage=None),
     'response not completed (status=incomplete, reason=content_filter)'),
    (NS(status='incomplete',incomplete_details={'reason':'max_output_tokens'},error=None,output_text='',output=[],model='m',usage=None),
     'reason=max_output_tokens'),
    (NS(status='failed',incomplete_details=None,error=NS(code='server_error'),output_text='',output=[],model='m',usage=None),
     'response not completed (status=failed, reason=server_error)'),
    (NS(status='failed',incomplete_details=None,error=None,output_text='',output=[],model='m',usage=None),
     'response not completed (status=failed)'),
])
def test_incomplete_response_message_names_status_and_reason(monkeypatch,r,want):
    fake_sdk(monkeypatch,r,'openai')
    with pytest.raises(llm.CompletionError) as error:
        llm.complete(spec('responses','arbitrary-scientific-model'),'p',10,api_key='k')
    assert want in str(error.value)


def test_placeholder_endpoint_fails_fast(monkeypatch):
    fake_sdk(monkeypatch, NS())
    placeholder = llm.model_spec(dict(provider='azure', model='gpt-6.1-sol', api='responses',
                                      endpoint='https://<your-resource>.services.ai.azure.com/openai/v1',
                                      deployment='alias'))
    with pytest.raises(ValueError, match='Replace <your-resource>'):
        llm._base_url(placeholder, 'responses')
