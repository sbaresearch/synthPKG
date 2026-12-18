import json
import subprocess
from pathlib import Path

import pytest

from experiments.eswc import build_collections as bc


def _flag(cmd, name):
    return cmd[cmd.index(name) + 1]


def test_old_collection_names_removed(tmp_path):
    assert set(bc._spec()["collections"]) == {"synthpkg-60", "synthpkg-60-alias", "synthpkg-2"}
    for old in ("C0", "C1", "C1-noid", "C2", "C3", "C4"):
        with pytest.raises(KeyError):
            bc.plan_commands(old, tmp_path)


def test_core_plan_is_60_groups_of_one(tmp_path):
    cmds = bc.plan_commands("synthpkg-60", tmp_path)
    assert len(cmds) == 60
    groups = {Path(_flag(c, "-o")).name for c in cmds}
    assert len(groups) == 60 and "AT_retiree" in groups
    for c in cmds:
        assert _flag(c, "-n") == "1" and _flag(c, "-s") == "2026"
        assert _flag(c, "--years") == "1" and _flag(c, "--sensor-days") == "365"
        assert _flag(c, "--refine-iters") == "0" and _flag(c, "--portrait") == "none"
        assert "--llm-realism" in c and "--llm-config" in c
        assert "--no-identity" not in c and "--strict-offline" not in c
        assert Path(_flag(c, "-o")).parent == tmp_path / "synthpkg-60"  # DIR/<collection>/<LOCALE>_<archetype>


def test_core_alias_is_core_without_identity_and_offline(tmp_path):
    core = bc.plan_commands("synthpkg-60", tmp_path)
    alias = bc.plan_commands("synthpkg-60-alias", tmp_path)
    assert len(alias) == 60
    assert all("--no-identity" in c and "--strict-offline" in c for c in alias)
    assert [Path(_flag(c, "-o")).name for c in alias] == [Path(_flag(c, "-o")).name for c in core]
    assert all(Path(_flag(c, "-o")).parent == tmp_path / "synthpkg-60-alias" for c in alias)


def test_mini_is_two_at_groups_offline(tmp_path):
    cmds = bc.plan_commands("synthpkg-2", tmp_path)
    assert len(cmds) == 2
    assert all(_flag(c, "-l") == "AT" and "--strict-offline" in c for c in cmds)
    assert all(_flag(c, "--portrait") == "photo" for c in cmds)
    assert all(_flag(c, "--portrait") == "none" for c in bc.plan_commands("synthpkg-2", tmp_path, portrait="none"))


def test_mini_seeds_match_core(tmp_path):
    from privpkg.config.locale_config import get_locale
    from privpkg.generator.personas import PersonaFactory

    def personas(cid):
        out = set()
        for c in bc.plan_commands(cid, tmp_path):
            f = PersonaFactory(seed=int(_flag(c, "-s")), locale_config=get_locale(_flag(c, "-l")))
            p = f.generate_batch(int(_flag(c, "-n")), archetype=_flag(c, "-a"))[0]
            out.add((_flag(c, "-l"), _flag(c, "-a"), p.seed))
        return out
    try:
        mini, core = personas("synthpkg-2"), personas("synthpkg-60")
    except RuntimeError as exc:
        from tests.conftest import osm_geodata_missing
        if not osm_geodata_missing(str(exc)):
            raise
        pytest.skip(f"needs OSM geodata for the Core cities (no .osm_cache, no network): {exc}")
    assert mini <= core


def test_mini_groups_have_trips_and_health_condition():
    from privpkg.config.locale_config import get_locale
    from privpkg.generator.personas import PersonaFactory
    groups = bc._spec()["collections"]["synthpkg-2"]["groups"]
    assert len(groups) == 2 and {g[0] for g in groups} == {"AT"}
    seen = []
    for loc, arch, n in groups:
        p = PersonaFactory(seed=2026, locale_config=get_locale(loc)).generate_batch(n, archetype=arch)[0]
        seen.append((p.travel_frequency, bool(p.health_profiles)))
    assert ("high", True) in seen and len({a for _, a, _ in groups}) == 2


def test_dry_run_manifest(tmp_path):
    path = bc.build("synthpkg-2", tmp_path, dry_run=True)
    m = json.loads(path.read_text())
    assert path == tmp_path / "synthpkg-2" / "manifest.json"
    assert m["seed"] == 2026 and m["model_id"] == "gpt-6.1-sol" and m["collection"] == "synthpkg-2"
    assert m["planned"] == 2 and m["succeeded"] == 0 and m["failed"] == 0
    assert m["usage_log"].endswith("usage.jsonl") and m["version"]


@pytest.fixture(autouse=True)
def _no_coherence_gate(request, monkeypatch):
    """The fake builds write empty persona.nq files; the gate itself is tested below."""
    if "coherence_gate" not in request.node.name:
        monkeypatch.setattr(bc, "coherence_gate", lambda root: 0)
    # the QA gate needs real persona data (tested in test_qa_gold_check / the reproduction test)
    monkeypatch.setattr(bc, "qa_gate", lambda out: subprocess.CompletedProcess(["gate"], 0, "", ""))


def test_coherence_gate_recorded_in_manifest(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(bc, "_groups", lambda v, s: [("AT", "retiree", 1)])
    monkeypatch.setattr(bc.subprocess, "run", _fake_factory([], subprocess.run, lambda c: 1, fail=()))
    import experiments.eswc.coherence_audit as ca
    monkeypatch.setattr(ca, "audit", lambda root: seen.append(root) or {"violations": [{"check": "x"}] * 3})
    monkeypatch.setattr(ca, "write", lambda r, out: None)
    m = json.loads(bc.build("synthpkg-2", tmp_path).read_text())
    assert m["coherence_violations"] == 3 and seen == [tmp_path / "synthpkg-2"]


def _fake_factory(calls, real_run, built_for, fail=("retiree",)):
    def fake(cmd, **kw):
        if cmd[0] == "git":
            return real_run(cmd, **kw)
        calls.append(cmd)
        out = Path(cmd[cmd.index("-o") + 1])
        rc = 1 if any(a in cmd for a in fail) else 0
        for i in range(built_for(cmd)):
            (out / f"persona_{i + 1:03d}").mkdir(parents=True, exist_ok=True)
            (out / f"persona_{i + 1:03d}" / "persona.nq").write_text("")
        return subprocess.CompletedProcess(cmd, rc, "", "boom\nlast" if rc else "")
    return fake


def test_build_records_failure_and_resumes(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(bc, "_groups", lambda v, s: [("AT", "frequent_traveler", 1), ("AT", "retiree", 1)])
    monkeypatch.setattr(bc.subprocess, "run", _fake_factory(calls, subprocess.run,
                                                            lambda c: 0 if "retiree" in c else 1))
    m = json.loads(bc.build("synthpkg-2", tmp_path, portrait="none").read_text())
    assert (m["planned"], m["succeeded"], m["failed"]) == (2, 1, 1)
    g = m["groups"]["AT_retiree"]
    assert g["status"] == "failed" and g["built"] == 0 and g["stderr_tail"].endswith("last")
    n = len(calls)
    bc.build("synthpkg-2", tmp_path, portrait="none")
    assert len(calls) == n + 1  # only the failed one is retried
    assert (tmp_path / "synthpkg-2" / "void.ttl").is_file()


def test_partial_group_recorded_as_partial(tmp_path, monkeypatch):
    monkeypatch.setattr(bc, "_groups", lambda v, s: [("AT", "retiree", 3)])
    monkeypatch.setattr(bc.subprocess, "run", _fake_factory([], subprocess.run, lambda c: 1))
    m = json.loads(bc.build("synthpkg-2", tmp_path).read_text())
    g = m["groups"]["AT_retiree"]
    assert (g["planned"], g["built"], g["status"]) == (3, 1, "partial")
    assert (m["planned"], m["succeeded"], m["failed"]) == (3, 0, 3)


def test_resume_reruns_partial_group(tmp_path, monkeypatch):
    monkeypatch.setattr(bc, "_groups", lambda v, s: [("AT", "retiree", 3)])
    calls = []
    built = {"n": 1}
    monkeypatch.setattr(bc.subprocess, "run", _fake_factory(calls, subprocess.run, lambda c: built["n"]))
    bc.build("synthpkg-2", tmp_path)
    assert len(calls) == 1
    built["n"] = 3
    m = json.loads(bc.build("synthpkg-2", tmp_path).read_text())
    assert len(calls) == 2 and m["groups"]["AT_retiree"]["built"] == 3
    bc.build("synthpkg-2", tmp_path)
    assert len(calls) == 2  # fully built: skipped


def test_rebuild_preserves_narrative_cache(tmp_path, monkeypatch):
    group = tmp_path / "synthpkg-60" / "AT_retiree"
    (group / ".narrative_cache").mkdir(parents=True)
    (group / ".narrative_cache" / "x.json").write_text("{}")
    (group / "persona_001").mkdir()  # incomplete leftovers (no persona.nq) are cleared
    (group / "persona_001" / "junk.txt").write_text("")
    monkeypatch.setattr(bc, "_groups", lambda v, s: [("AT", "retiree", 1)])
    monkeypatch.setattr(bc.subprocess, "run", _fake_factory([], subprocess.run, lambda c: 0, fail=()))
    bc.build("synthpkg-60", tmp_path)
    assert (group / ".narrative_cache" / "x.json").read_text() == "{}"
    assert not (group / "persona_001" / "junk.txt").exists()


def test_cache_from_copies_narrative_cache(tmp_path, monkeypatch):
    src = tmp_path / "synthpkg-60" / "AT_retiree" / ".narrative_cache"
    src.mkdir(parents=True)
    (src / "story_azure_abc.json").write_text('{"a": 1}')
    monkeypatch.setattr(bc, "_groups", lambda v, s: [("AT", "retiree", 1), ("DE", "student", 1)])
    monkeypatch.setattr(bc.subprocess, "run", _fake_factory([], subprocess.run, lambda c: 0, fail=()))
    bc.build("synthpkg-60-alias", tmp_path, cache_from=tmp_path / "synthpkg-60")
    dst = tmp_path / "synthpkg-60-alias" / "AT_retiree" / ".narrative_cache" / "story_azure_abc.json"
    assert dst.read_text() == '{"a": 1}'
    assert not (tmp_path / "synthpkg-60-alias" / "DE_student" / ".narrative_cache").exists() or \
        not list((tmp_path / "synthpkg-60-alias" / "DE_student" / ".narrative_cache").iterdir())


def test_cache_from_defaults_to_core_sibling(tmp_path, monkeypatch):
    src = tmp_path / "synthpkg-60" / "AT_retiree" / ".narrative_cache"
    src.mkdir(parents=True)
    (src / "s.json").write_text("{}")
    monkeypatch.setattr(bc, "_groups", lambda v, s: [("AT", "retiree", 1)])
    monkeypatch.setattr(bc.subprocess, "run", _fake_factory([], subprocess.run, lambda c: 0, fail=()))
    bc.build("synthpkg-2", tmp_path)
    assert (tmp_path / "synthpkg-2" / "AT_retiree" / ".narrative_cache" / "s.json").is_file()


def test_strict_offline_flag_forced_and_optional(tmp_path):
    assert all("--strict-offline" not in c for c in bc.plan_commands("synthpkg-60", tmp_path))
    assert all("--strict-offline" in c for c in bc.plan_commands("synthpkg-60", tmp_path, strict_offline=True))


def test_jobs_run_groups_concurrently_with_same_manifest(tmp_path, monkeypatch):
    import threading
    monkeypatch.setattr(bc, "_groups", lambda v, s: [("AT", a, 1) for a in ("retiree", "student", "expat", "freelancer")])
    barrier = threading.Barrier(2, timeout=5)
    real = _fake_factory([], subprocess.run, lambda c: 1, fail=())

    def fake(cmd, **kw):
        if cmd[0] != "git":
            barrier.wait()  # deadlocks (BrokenBarrierError) unless two groups run at once
        return real(cmd, **kw)
    monkeypatch.setattr(bc.subprocess, "run", fake)
    m = json.loads(bc.build("synthpkg-60", tmp_path, jobs=2).read_text())
    assert list(m["groups"]) == ["AT_retiree", "AT_student", "AT_expat", "AT_freelancer"]
    assert m["succeeded"] == 4


def test_cli_accepts_collection_flags():
    ap = bc.make_parser()
    a = ap.parse_args(["--collection", "synthpkg-60-alias", "--out", "x", "--jobs", "4", "--strict-offline",
                       "--cache-from", "c"])
    assert (a.collection, a.jobs, a.strict_offline, a.cache_from) == ("synthpkg-60-alias", 4, True, Path("c"))
    with pytest.raises(SystemExit):
        ap.parse_args(["--collection", "C1", "--out", "x"])


def test_strict_offline_missing_cache_fails_naming_persona(tmp_path):
    """A cache miss under --strict-offline must stop the run, name the persona and never fall back."""
    import os
    import sys
    from privpkg.config.locale_config import get_locale
    from privpkg.generator.personas import PersonaFactory
    persona = PersonaFactory(seed=2026, locale_config=get_locale("AT")).generate_batch(1, archetype="student")[0]
    cfg = tmp_path / "llm.json"
    cfg.write_text(json.dumps(bc._spec()["llm"]["config"]))
    env = {k: v for k, v in bc._subprocess_env().items() if not k.endswith("_API_KEY")}
    res = subprocess.run(
        [*bc._executable(), "generate", "-a", "student", "-n", "1", "-l", "AT", "-s", "2026", "--years", "0.05",
         "--sensor-days", "7", "--per-persona-dirs", "-w", "1", "-o", str(tmp_path / "g"), "--llm-realism",
         "--refine-iters", "0", "--llm-provider", "azure", "--llm-model", "gpt-6.1-sol", "--portrait", "none",
         "--llm-config", str(cfg), "--strict-offline"],
        capture_output=True, text=True, env=env, timeout=300)
    assert res.returncode != 0
    assert persona.name in res.stderr + res.stdout
    assert not list((tmp_path / "g").glob("persona_*/persona.nq"))


@pytest.mark.slow
def test_smoke_all_domains_nonempty(tmp_path):
    import sys
    from privpkg.provenance import DOMAINS
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
    from count_domain_triples import count_domains
    exe = str(Path(sys.executable).parent / "synthpkg")
    from tests.conftest import osm_geodata_missing
    try:
        subprocess.run([exe, "generate", "--no-llm", "--years", "0.5", "--sensor-days", "182", "-n", "1",
                        "-a", "academic_researcher", "-l", "AT", "-s", "2026", "--per-persona-dirs",
                        "-w", "1", "-o", str(tmp_path)], check=True, capture_output=True, text=True)
    except subprocess.CalledProcessError as exc:
        if not osm_geodata_missing(exc.stderr or ""):
            raise
        pytest.skip("needs OSM geodata for a city missing from .osm_cache")
    ttl = next(tmp_path.rglob("observed_pkg.ttl"))
    counts = count_domains(ttl)
    print(counts)
    assert [d for d in DOMAINS if d != "network" and counts.get(d, 0) < 1] == []


def _persona(root, name, trace_rows):
    d = root / name
    d.mkdir(parents=True)
    (d / "persona.nq").write_text("")
    if trace_rows is not None:
        (d / "llm_trace").mkdir()
        (d / "llm_trace" / "index.jsonl").write_text("".join(json.dumps(r) + "\n" for r in trace_rows))
    return d


def test_fallback_persona_flagged(tmp_path):
    ok = {"seq": 1, "role": "story", "error": None, "cached": False}
    bad = {"seq": 1, "role": "story", "error": "content_filter refusal", "cached": False}
    _persona(tmp_path, "persona_001", [ok, {"seq": 2, "role": "biography", "error": None}])
    _persona(tmp_path, "persona_002", [bad])
    _persona(tmp_path, "persona_003", None)
    r = bc.persona_llm_status(tmp_path)
    assert r["persona_001"] == {"llm_story": True}
    assert r["persona_002"] == {"llm_story": False, "reason": "content_filter refusal"}
    assert r["persona_003"]["llm_story"] is False and "no story trace" in r["persona_003"]["reason"]


def test_manifest_counts_llm_fallback(tmp_path, monkeypatch):
    monkeypatch.setattr(bc.subprocess, "run", _fake_factory([], subprocess.run, lambda c: 1, fail=()))
    m = json.loads(bc.build("synthpkg-2", tmp_path).read_text())
    g = m["groups"]["AT_frequent_traveler"]
    assert g["llm_fallback"] == 1 and g["personas"]["persona_001"]["llm_story"] is False
    assert m["llm_fallback"] == 2  # both mini groups lack traces


def test_llm_config_passes_generator_validation():
    from privpkg.generator.narrative import validate_llm_config
    validate_llm_config(bc._spec()["llm"]["config"])


def test_strict_offline_replays_cache_without_credentials_and_never_calls_llm(tmp_path, monkeypatch):
    """Populate a cache with a fake writer, then replay it offline with no API key."""
    from privpkg.generator import narrative as n
    from privpkg.generator.main import generate
    from privpkg.llm import Completion
    from tests.test_azure_narrative import OK, bridge

    calls = []
    monkeypatch.setenv("CUSTOM_AZURE_KEY", "fake")
    monkeypatch.setattr(n, "complete", lambda *a, **kw: calls.append(a) or Completion(OK, 1, 2, "s", "completed", {}))
    generate(tmp_path / "a", count=1, sensor_days=1, llm_config=bridge(), use_llm_narrative=True,
             use_llm_realism=True, per_persona_dirs=True, workers=1)
    assert len(calls) == 1
    monkeypatch.delenv("CUSTOM_AZURE_KEY")
    monkeypatch.setattr(n, "complete", lambda *a, **kw: pytest.fail("provider called offline"))
    from privpkg import offline
    try:
        generate(tmp_path / "b", count=1, sensor_days=1, llm_config=bridge(), use_llm_narrative=True,
                 use_llm_realism=True, per_persona_dirs=True, workers=1, strict_offline=True,
                 cache_dir=tmp_path / "a" / ".narrative_cache")
    finally:
        offline.deactivate()
        monkeypatch.delenv(n.REQUIRE_STORY_CACHE_ENV, raising=False)
    assert list((tmp_path / "b").glob("persona_*/persona.nq"))


def test_mini_llm_config_has_valid_image_block_without_secrets():
    from privpkg.portrait import image_config_from_llm_config
    cfg = bc._spec()["llm"]["config"]
    img = image_config_from_llm_config(cfg)
    assert img["model"].startswith("gpt-image")
    assert img["api_key_env"] == "OPENAI_API_KEY"
    assert "api_key" not in json.dumps(cfg).replace("api_key_env", "")


def _offline_build(monkeypatch, commit, tmp_path, rebuild=False, groups=(("AT", "retiree", 1),)):
    monkeypatch.setattr(bc, "_groups", lambda v, s: list(groups))
    monkeypatch.setattr(bc, "_git_commit", lambda: commit)
    calls = []
    monkeypatch.setattr(bc.subprocess, "run", _fake_factory(calls, subprocess.run, lambda c: 1, fail=()))
    m = json.loads(bc.build("synthpkg-60", tmp_path, strict_offline=True, rebuild=rebuild).read_text())
    return m, calls


def test_rebuild_regenerates_and_keeps_cache(tmp_path, monkeypatch):
    m, calls = _offline_build(monkeypatch, "aaa", tmp_path)
    group = tmp_path / "synthpkg-60" / "AT_retiree"
    (group / ".narrative_cache").mkdir()
    (group / ".narrative_cache" / "x.json").write_text("{}")
    (group / "persona_001" / "stale.txt").write_text("old")
    _offline_build(monkeypatch, "bbb", tmp_path)
    assert len(calls) == 1 and (group / "persona_001" / "stale.txt").exists()  # resume skips
    m, calls2 = _offline_build(monkeypatch, "bbb", tmp_path, rebuild=True)
    assert len(calls2) == 1 and "--strict-offline" in calls2[0]
    assert not (group / "persona_001" / "stale.txt").exists()  # regenerated
    assert (group / ".narrative_cache" / "x.json").read_text() == "{}"
    assert m["git_commit"] == "bbb" and m["groups"]["AT_retiree"]["action"] == "built"


def test_resume_does_not_relabel_commit(tmp_path, monkeypatch):
    _offline_build(monkeypatch, "aaa", tmp_path)
    m, calls = _offline_build(monkeypatch, "bbb", tmp_path)
    assert calls == []
    assert m["git_commit"] == "aaa" and m["manifest_written_at_commit"] == "bbb"
    g = m["groups"]["AT_retiree"]
    assert g["action"] == "skipped" and g["git_commit"] == "aaa"
    assert json.loads((tmp_path / "synthpkg-60" / "AT_retiree" / "build_info.json").read_text())["git_commit"] == "aaa"


def test_mixed_commits_reported_as_mixed(tmp_path, monkeypatch):
    two = (("AT", "retiree", 1), ("AT", "student", 1))
    _offline_build(monkeypatch, "aaa", tmp_path, groups=two[:1])
    m, _ = _offline_build(monkeypatch, "bbb", tmp_path, groups=two)
    assert m["git_commit"] == "mixed"
    assert m["group_commits"] == {"AT_retiree": "aaa", "AT_student": "bbb"}


def test_legacy_group_without_build_info_is_unknown(tmp_path, monkeypatch):
    _offline_build(monkeypatch, "aaa", tmp_path)
    (tmp_path / "synthpkg-60" / "AT_retiree" / "build_info.json").unlink()
    m, _ = _offline_build(monkeypatch, "bbb", tmp_path)
    assert m["git_commit"] == "unknown"


def test_cli_has_rebuild_flag():
    assert bc.make_parser().parse_args(["--collection", "synthpkg-60", "--out", "x", "--rebuild"]).rebuild is True


def test_crash_after_persona_written_counts_as_failed(tmp_path, monkeypatch):
    """Every persona.nq exists but the generator exited non-zero: the group is not ok and the run fails."""
    monkeypatch.setattr(bc, "_groups", lambda v, s: [("AT", "retiree", 1)])
    monkeypatch.setattr(bc.subprocess, "run", _fake_factory([], subprocess.run, lambda c: 1))
    m = json.loads(bc.build("synthpkg-2", tmp_path).read_text())
    g = m["groups"]["AT_retiree"]
    assert g["built"] == 1 and g["status"] == "partial" and "stderr_tail" in g
    assert (m["succeeded"], m["failed"]) == (0, 1)


def test_generator_subprocess_uses_this_checkout(tmp_path):
    """Regression: the build ran the venv's `synthpkg` console script, i.e. another checkout's generator."""
    for cmd in bc.plan_commands("synthpkg-2", tmp_path):
        assert cmd[1:3] == ["-m", "privpkg.cli"] and "synthpkg" not in Path(cmd[0]).name
    out = subprocess.check_output([*bc._executable()[:1], "-c", "import privpkg; print(privpkg.__file__)"],
                                  env=bc._subprocess_env(), cwd=tmp_path, text=True).strip()
    assert Path(out).resolve().is_relative_to(bc.REPO.resolve())
