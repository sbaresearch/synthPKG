"""Shared, nonsecret model configuration and synchronous SDK transports.

SDKs are imported lazily. Configuration never reads credentials; only ``complete``
resolves the named environment variable. The SDKs retry transient transport errors with
exponential backoff, re-sending the identical request; the adapter never retries with changed settings.
"""
from __future__ import annotations

from contextlib import closing
from dataclasses import asdict, dataclass
import math
import os
import re
from typing import Any
from urllib.parse import urlsplit


_KEYS = {'openai': 'OPENAI_API_KEY', 'anthropic': 'ANTHROPIC_API_KEY',
         'google': 'GOOGLE_API_KEY', 'azure': 'AZURE_API_KEY'}
_APIS = {'responses', 'anthropic_messages', 'chat_completions'}
_DEFAULT_API = {'openai': 'responses', 'anthropic': 'anthropic_messages', 'google': None}


@dataclass(frozen=True)
class ModelSpec:
    provider: str
    model: str
    api: str | None = None
    endpoint: str | None = None
    deployment: str | None = None
    api_key_env: str | None = None
    reasoning_effort: str | None = None
    temperature: float | None = None
    json_mode: bool | None = None
    max_tokens_parameter: str | None = None

    def __post_init__(self) -> None:
        if self.provider not in _KEYS:
            raise ValueError('unsupported model provider')
        for name in ('model', 'endpoint', 'deployment', 'api_key_env', 'api', 'reasoning_effort', 'max_tokens_parameter'):
            value = getattr(self, name)
            if value is not None and (not isinstance(value, str) or not value.strip() or value != value.strip()):
                raise ValueError(f'{name} must be a nonempty string without surrounding whitespace')
        if not isinstance(self.model, str) or not self.model:
            raise ValueError('model is required')
        if self.api is not None and self.api not in _APIS:
            raise ValueError('unsupported API family')
        if self.provider == 'azure' and not all((self.api, self.endpoint, self.deployment)):
            raise ValueError('azure requires api, endpoint and deployment')
        if self.provider != 'azure':
            allowed = {'openai': {'responses', 'chat_completions'},
                       'anthropic': {'anthropic_messages'}, 'google': set()}[self.provider]
            if self.api is not None and self.api not in allowed:
                raise ValueError('API family incompatible with provider')
            if self.deployment is not None:
                raise ValueError('deployment is only supported for azure')
        if self.endpoint is not None:
            try:
                url = urlsplit(self.endpoint)
                valid = (url.scheme == 'https' and url.hostname and url.username is None
                         and url.password is None and not url.query and not url.fragment
                         and '?' not in self.endpoint and '#' not in self.endpoint
                         and not re.search(r'\s|[\\]', self.endpoint))
                _ = url.port
            except ValueError:
                valid = False
            if not valid:
                raise ValueError('endpoint must be HTTPS without credentials, query or fragment')
            if self.provider == 'azure':
                suffix = '/anthropic' if self.api == 'anthropic_messages' else '/openai/v1'
                if url.path.rstrip('/') not in {'', suffix}:
                    raise ValueError('Azure endpoint path incompatible with API family')
        if self.api_key_env is not None and not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', self.api_key_env):
            raise ValueError('api_key_env must name an environment variable')
        if self.temperature is not None and (isinstance(self.temperature, bool)
                or not isinstance(self.temperature, (int, float)) or not math.isfinite(self.temperature)
                or not 0 <= self.temperature <= 2):
            raise ValueError('temperature must be finite and between 0 and 2')
        if self.json_mode is not None and not isinstance(self.json_mode, bool):
            raise ValueError('json_mode must be boolean')
        api = self.effective_api()
        if self.reasoning_effort is not None:
            if self.reasoning_effort not in {'none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'}:
                raise ValueError('unsupported reasoning_effort')
            if api is None:
                raise ValueError('reasoning_effort unsupported by this API')
            if self.model == 'gpt-6.1-sol' and self.reasoning_effort in {'none', 'minimal'}:
                raise ValueError('gpt-6.1-sol requires low, medium, high, xhigh or max effort')
            if api == 'anthropic_messages' and self.reasoning_effort in {'none', 'minimal'}:
                raise ValueError('Messages effort cannot disable adaptive thinking')
        if api == 'anthropic_messages' and self.json_mode:
            raise ValueError('Messages JSON-object mode is unsupported; validate JSON locally')
        if api is None and any(x is not None for x in (self.endpoint, self.json_mode, self.max_tokens_parameter)):
            raise ValueError('unsupported Google API controls')
        allowed_caps = {'responses': {'max_output_tokens'}, 'anthropic_messages': {'max_tokens'},
                        'chat_completions': {'max_tokens', 'max_completion_tokens'}}
        if self.max_tokens_parameter is not None and self.max_tokens_parameter not in allowed_caps.get(api, set()):
            raise ValueError('max_tokens_parameter incompatible with API')
        if self.model == 'DeepSeek-V4-Pro' and (self.temperature is not None or self.reasoning_effort is not None):
            raise ValueError('Azure DeepSeek-V4-Pro sampling/reasoning controls are not supported')
        if self.model == 'DeepSeek-V4-Pro' and self.max_tokens_parameter not in {None, 'max_tokens'}:
            raise ValueError('DeepSeek-V4-Pro requires max_tokens')

    def effective_api(self) -> str | None:
        return self.api or _DEFAULT_API.get(self.provider)

    def key_env(self) -> str:
        return self.api_key_env or _KEYS[self.provider]

    def safe_dict(self) -> dict:
        """Declared configuration only; omitted controls stay omitted/provider default."""
        return {k: v for k, v in asdict(self).items() if v is not None}

    def identity(self) -> dict:
        """Deterministic routing/settings identity, independent of credential values.

        Omission is retained: old provider/model configs remain identifiable and
        distinct from explicit API configurations, which have different defaults.
        """
        return self.safe_dict()


def model_spec(raw: dict, where: str = 'model') -> ModelSpec:
    if not isinstance(raw, dict):
        raise ValueError(f'{where}: model configuration must be a mapping')
    unknown = set(raw) - set(ModelSpec.__dataclass_fields__)
    if unknown:
        raise ValueError(f'{where}: unknown model configuration fields')
    try:
        return ModelSpec(**raw)
    except (TypeError, ValueError) as exc:
        # Do not echo arbitrary YAML values, which may contain credentials.
        raise ValueError(f'{where}: invalid model configuration ({exc})') from None


@dataclass(frozen=True)
class Completion:
    text: str
    input_tokens: int | None
    output_tokens: int | None
    model: str
    finish_reason: str | None
    usage: dict


class CompletionError(RuntimeError):
    """An unusable answer; completion retains billed usage and returned model ID."""

    def __init__(self, reason: str, completion: Completion):
        super().__init__(f'invalid completion: {reason}')
        self.completion = completion


def _get(value: Any, key: str, default: Any = None) -> Any:
    return value.get(key, default) if isinstance(value, dict) else getattr(value, key, default)


def _usage(value: Any) -> dict:
    """Retain numeric token metadata only, never arbitrary provider strings."""
    if hasattr(value, 'model_dump'):
        value = value.model_dump()
    elif hasattr(value, '__dict__'):
        value = vars(value)
    if not isinstance(value, dict):
        return {}
    result = {}
    for key, item in value.items():
        if isinstance(item, (int, float)) and not isinstance(item, bool) and math.isfinite(item):
            result[key] = item
        elif isinstance(item, dict) or hasattr(item, '__dict__'):
            result[key] = _usage(item)
        elif item is None:
            result[key] = None
    return result


def _count(usage: dict, name: str) -> int | None:
    value = usage.get(name)
    return value if type(value) is int and value >= 0 else None


def reject_placeholder_endpoint(endpoint: str) -> None:
    """Fail fast on an unedited '<your-resource>' endpoint; call only on live-call paths so offline replay still works."""
    if '<' in endpoint:
        raise ValueError('Replace <your-resource> in the Azure endpoint with your own resource name (see .env.example / README)')


def _base_url(spec: ModelSpec, api: str) -> str | None:
    if spec.endpoint is None:
        return None
    reject_placeholder_endpoint(spec.endpoint)
    base = spec.endpoint.rstrip('/')
    if spec.provider != 'azure':
        return base + '/'
    suffix = '/anthropic' if api == 'anthropic_messages' else '/openai/v1'
    return base + ('/' if suffix == '/openai/v1' else '') if base.endswith(suffix) else base + suffix + ('/' if suffix == '/openai/v1' else '')


def _positive_seconds(name: str, default: str) -> float:
    raw = os.environ.get(name, default)
    try:
        value = float(raw)
    except ValueError:
        raise ValueError(f"{name} must be a number, got {raw!r}") from None
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be a positive number, got {raw!r}")
    return value


def transport_settings() -> tuple[float, float, int]:
    """Read (timeout, connect timeout, SDK max retries) from the environment; fail fast on bad input.

    The read/write/pool timeout is PRIVPKG_LLM_TIMEOUT_S; connect is capped by PRIVPKG_LLM_CONNECT_TIMEOUT_S
    (a bare float would also apply the long timeout to connect, hiding unreachable hosts for minutes)."""
    timeout = _positive_seconds('PRIVPKG_LLM_TIMEOUT_S', '600')
    connect = min(_positive_seconds('PRIVPKG_LLM_CONNECT_TIMEOUT_S', '10'), timeout)
    raw_r = os.environ.get('PRIVPKG_LLM_MAX_RETRIES', '3')
    try:
        retries = int(raw_r)
    except ValueError:
        raise ValueError(f"PRIVPKG_LLM_MAX_RETRIES must be an integer, got {raw_r!r}") from None
    if retries < 0:
        raise ValueError(f"PRIVPKG_LLM_MAX_RETRIES must be >= 0, got {raw_r!r}")
    return timeout, connect, retries


def complete(spec: ModelSpec, prompt: str, max_tokens: int, *,
             json_object: bool = False, api_key: str | None = None) -> Completion:
    """Run one bounded request. Invalid answers raise with safe usage diagnostics."""
    if type(max_tokens) is not int or max_tokens <= 0:
        raise ValueError('max_tokens must be a positive integer')
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError('prompt must be a nonempty string')
    key = api_key if api_key is not None else os.environ.get(spec.key_env())
    if not key or not key.strip():
        raise ValueError(f'missing credential: {spec.key_env()}')
    api = spec.effective_api()
    timeout, connect, retries = transport_settings()
    client_kw = dict(api_key=key, max_retries=retries)
    base = _base_url(spec, api)
    if base:
        client_kw['base_url'] = base
    request = dict(model=spec.deployment or spec.model)
    explicit = spec.api is not None or spec.provider == 'azure'
    temperature = spec.temperature
    effort = spec.reasoning_effort
    if not explicit and temperature is None and effort is None:
        if spec.provider == 'openai' and spec.model.startswith('gpt-5'):
            effort = 'low'
        else:
            temperature = 0
    if temperature is not None:
        request['temperature'] = temperature
    json_mode = spec.json_mode if spec.json_mode is not None else api == 'responses'
    problem = None
    if api == 'responses':
        import openai
        request.update(input=prompt, max_output_tokens=max_tokens)
        if effort is not None:
            request['reasoning'] = {'effort': effort}
        if json_object and json_mode:
            request['text'] = {'format': {'type': 'json_object'}}
        with closing(openai.OpenAI(timeout=openai.Timeout(timeout, connect=connect), **client_kw)) as client:
            r = client.responses.create(**request)
        text = _get(r, 'output_text', '') or ''
        finish = _get(r, 'status')
        if finish != 'completed' or _get(r, 'error') or _get(r, 'incomplete_details'):
            details = _get(r, 'incomplete_details')
            reason = _get(details, 'reason') if details is not None else None
            error = _get(r, 'error')
            if reason is None and error is not None:
                reason = _get(error, 'code') or _get(error, 'message')
            problem = f'response not completed (status={finish}' + (f', reason={reason})' if reason else ')')
        for output in _get(r, 'output', []) or []:
            for block in _get(output, 'content', []) or []:
                if _get(block, 'type') == 'refusal':
                    problem = 'refused'
        usage = _usage(_get(r, 'usage'))
        tokens_in, tokens_out = _count(usage, 'input_tokens'), _count(usage, 'output_tokens')
    elif api == 'anthropic_messages':
        import anthropic
        request.update(messages=[{'role': 'user', 'content': prompt}], max_tokens=max_tokens)
        if effort is not None:
            request['output_config'] = {'effort': effort}
        constructor = anthropic.AnthropicFoundry if spec.provider == 'azure' else anthropic.Anthropic
        with closing(constructor(timeout=anthropic.Timeout(timeout, connect=connect), **client_kw)) as client:
            r = client.messages.create(**request)
        text = ''.join(_get(b, 'text', '') for b in _get(r, 'content', []) if _get(b, 'type') == 'text')
        finish = _get(r, 'stop_reason')
        if finish not in {'end_turn', 'stop_sequence'}:
            problem = f'Messages output not completed (stop_reason={finish})'
        usage = _usage(_get(r, 'usage'))
        tokens_in, tokens_out = _count(usage, 'input_tokens'), _count(usage, 'output_tokens')
        if tokens_in is not None:
            tokens_in += sum(_count(usage, name) or 0 for name in ('cache_creation_input_tokens', 'cache_read_input_tokens'))
    elif api == 'chat_completions':
        import openai
        request.update(messages=[{'role': 'user', 'content': prompt}])
        request[spec.max_tokens_parameter or 'max_tokens'] = max_tokens
        if effort is not None:
            request['reasoning_effort'] = effort
        if json_object and json_mode:
            request['response_format'] = {'type': 'json_object'}
        with closing(openai.OpenAI(timeout=openai.Timeout(timeout, connect=connect), **client_kw)) as client:
            r = client.chat.completions.create(**request)
        choices = _get(r, 'choices', []) or []
        choice = choices[0] if choices else None
        message = _get(choice, 'message')
        text = _get(message, 'content', '') or ''
        finish = _get(choice, 'finish_reason')
        if finish != 'stop' or _get(message, 'refusal'):
            problem = f'Chat output truncated, refused or incomplete (finish_reason={finish})'
        if text.lstrip().startswith('<think>'):
            stripped = text.lstrip()
            end = stripped.find('</think>')
            if end < 0:
                problem = 'unclosed leading reasoning block'
                text = ''
            else:
                text = stripped[end + len('</think>'):].lstrip()
        usage = _usage(_get(r, 'usage'))
        tokens_in, tokens_out = _count(usage, 'prompt_tokens'), _count(usage, 'completion_tokens')
    else:
        from google import genai
        from google.genai import types
        config = dict(max_output_tokens=max_tokens)
        if temperature is not None:
            config['temperature'] = temperature
        r = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=int(timeout * 1000))).models.generate_content(
            model=spec.model, contents=prompt, config=types.GenerateContentConfig(**config))
        text = _get(r, 'text', '') or ''
        candidates = _get(r, 'candidates', []) or []
        finish = _get(candidates[0], 'finish_reason') if candidates else None
        finish = _get(finish, 'value', finish)
        if finish != 'STOP':
            problem = f'Google output not completed (finish_reason={finish})'
        usage = _usage(_get(r, 'usage_metadata'))
        tokens_in, tokens_out = _count(usage, 'prompt_token_count'), _count(usage, 'candidates_token_count')
    completion = Completion(text, tokens_in, tokens_out, _get(r, 'model') or _get(r, 'model_version') or spec.model,
                            finish, usage)
    if problem or not isinstance(text, str) or not text.strip():
        raise CompletionError(problem or 'empty answer', completion)
    return completion
