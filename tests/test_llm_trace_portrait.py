import json

from privpkg import llm_trace


def test_portrait_prompt_is_traced(tmp_path):
    from tests.test_portrait_photo import _backend, _persona
    from privpkg import portrait as P
    backend, _ = _backend()
    p = _persona()
    cache = tmp_path / 'cache'
    for trace_dir, expect_cached in ((tmp_path / 't1', False), (tmp_path / 't2', True)):
        with llm_trace.trace_scope(trace_dir):
            P.write_portrait(tmp_path, p, 'photo', backend, cache)
        rec = json.loads((trace_dir / '01_portrait.json').read_text())
        assert rec['prompt'] == P.portrait_prompt(p) and rec['cached'] is expect_cached
        assert rec['model_id'] == 'img-model' and rec['size'] == '512x512'
