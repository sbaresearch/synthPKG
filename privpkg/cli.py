"""Command-line interface for SynthPKG."""
from __future__ import annotations

import argparse
import os
import secrets
import sys
from pathlib import Path

from privpkg.env import load_env
from privpkg.portrait import PORTRAIT_MODES


def _gen_config_with_years(base_cfg, years: float | None):
    """Return a GenerationConfig with the timeline window scaled to `years`.

    Clones the timeline dict so the cached DEFAULT_GEN_CONFIG stays intact for
    other callers (tests, library users). When `years` is None this is a
    no-op and the base config is returned as-is.
    """
    if years is None:
        return base_cfg
    import dataclasses
    new_timeline = dict(base_cfg.timeline)
    new_timeline["window_days"] = int(years * 365)
    return dataclasses.replace(base_cfg, timeline=new_timeline)


def _resolve_seed(args: argparse.Namespace) -> None:
    """Draw a random seed when --seed is absent and print it so the run can be reproduced."""
    if args.seed is None:
        args.seed = secrets.randbelow(2**31)
        print(f"seed {args.seed} (random; pass --seed {args.seed} to reproduce)")


def cmd_generate(args: argparse.Namespace) -> None:
    import time
    _resolve_seed(args)
    from privpkg import progress
    t0 = time.monotonic()
    progress.enable(not getattr(args, "quiet", False))
    who = ", ".join(x for x in (args.archetype, args.locale, f"seed {args.seed}") if x)
    progress.say(f"Generating {args.count if args.count else 'the fixed'} persona(s) ({who}) -> {args.output}")
    progress.say("First run can take a few minutes while Python and library caches are built; later runs are faster.")
    progress.stage(1, "Sampling persona(s)...")
    from privpkg.generator.main import generate
    from privpkg.generator.personas import ALL_PERSONAS, PersonaFactory, ARCHETYPES
    from privpkg.generator.narrative import (
        default_llm_model,
        get_llm_api_key,
        llm_api_key_env,
        resolve_llm_provider,
    )

    output = Path(args.output)
    if args.archetype:  # tags the usage-ledger rows of this process with its comparison group, e.g. AT_retiree
        os.environ["SYNTHPKG_USAGE_GROUP"] = f"{args.locale}_{args.archetype}"

    # Validate archetype if given
    if args.archetype and args.archetype not in ARCHETYPES:
        print(f"Error: unknown archetype '{args.archetype}'. Available: {', '.join(ARCHETYPES)}")
        sys.exit(1)

    from privpkg.generator.narrative import load_llm_config
    from privpkg.llm import model_spec
    llm_config = load_llm_config(args.llm_config) if getattr(args, "llm_config", None) else None
    writer = model_spec(llm_config["writer_refiner"]) if llm_config else None

    use_llm = not args.no_llm
    if not llm_config and (getattr(args, "llm_provider", "auto") == "azure"
                           or getattr(args, "judge_provider", "openai") == "azure"):
        raise ValueError("Azure roles require --llm-config with explicit routing")
    if writer:
        _provider, _model = writer.provider, writer.model
    else:
        _provider = resolve_llm_provider(
            getattr(args, "llm_provider", "auto"),
            getattr(args, "llm_model", None),
        )
        _model = default_llm_model(_provider, getattr(args, "llm_model", None))
    _key_env = writer.key_env() if writer else llm_api_key_env(_provider)
    _has_key = bool(os.environ.get(_key_env)) if writer else bool(get_llm_api_key(_provider))
    strict_offline = getattr(args, "strict_offline", False)
    if strict_offline:  # before persona sampling: OSM grounding there would otherwise reach the network
        from privpkg import offline
        offline.activate()
    if llm_config and not strict_offline:  # an offline replay reads caches only: no credential needed
        required = [writer] if use_llm or getattr(args, "llm_realism", False) or args.refine_iters > 0 else []
        if args.refine_iters > 0:
            required.append(model_spec(llm_config["critic"]))
        for role in required:
            if not os.environ.get(role.key_env(), "").strip():
                raise ValueError(f"missing credential: {role.key_env()}")

    if use_llm and not _has_key and not strict_offline:
        print(f"Note: {_key_env} not set — using rule-based narrative (--no-llm mode).")
        use_llm = False

    use_llm_realism = getattr(args, 'llm_realism', False)
    if use_llm_realism and not _has_key:
        print(f"Note: --llm-realism set but {_key_env} not set — using rule-based PersonaStory fallback.")
    if use_llm_realism:
        use_llm = True

    # --- Timeline length --------------------------------------------------
    # --years overrides generation.yaml's default window. When --years is set
    # we also default sensor_days to the full window so the wearable record
    # spans the same period as the rest of the data (explicit --sensor-days
    # still wins).
    from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
    _gen_cfg = _gen_config_with_years(DEFAULT_GEN_CONFIG,
                                       years=getattr(args, "years", None))

    if args.count:
        from privpkg.config.locale_config import get_locale
        _locale_cc = getattr(args, "locale", "AT") or "AT"
        try:
            _locale_cfg = get_locale(_locale_cc.upper())
        except Exception as exc:
            print(f"Error: unknown locale '{_locale_cc}'. Available: {', '.join(locale_catalog())} ({exc})")
            sys.exit(1)
        factory  = PersonaFactory(seed=args.seed, locale_config=_locale_cfg,
                                  generation_config=_gen_cfg)
        personas = factory.generate_batch(args.count, archetype=args.archetype or None)
    else:
        personas = ALL_PERSONAS

    default_sensor_days = (_gen_cfg.timeline_window
                           if getattr(args, "years", None)
                           else _gen_cfg.timeline.get("sensor_days", 7))
    _sensor_days = args.sensor_days or default_sensor_days
    print(f"SynthPKG — generating {len(personas)} persona(s) → {output}")
    if use_llm_realism and not _has_key:
        _narrative_label = "rule-based PersonaStory fallback"
    elif use_llm_realism:
        _narrative_label = f"LLM ({_provider}/{_model}) + realism"
    elif use_llm:
        _narrative_label = f"LLM ({_provider}/{_model})"
    else:
        _narrative_label = "rule-based fallback"
    print(f"  Narrative: {_narrative_label}")
    print(f"  Sensor days: {_sensor_days}")
    print()
    for p in personas:
        print(f"  {p.id:<15} {p.name:<22} [{p.archetype}, {p.health_profile}]")
    print()

    cg = generate(
        output_dir=output,
        personas=personas,
        use_llm_narrative=use_llm,
        sensor_days=_sensor_days,
        workers=args.workers,
        per_persona_dirs=args.per_persona_dirs,
        use_llm_realism=use_llm_realism,
        llm_model=_model,
        llm_provider=_provider,
        refine_iters=args.refine_iters,
        refine_model=args.refine_model or args.llm_model,
        refine_target=args.refine_target,
        judge_provider=args.judge_provider,
        judge_model=args.judge_model,
        biography_boost=not getattr(args, "no_biography_boost", False),
        coherence=not getattr(args, "no_coherence", False),
        skeleton=not getattr(args, "no_skeleton", False),
        identity=not getattr(args, "no_identity", False),
        strict_offline=getattr(args, "strict_offline", False),
        preference_policy=False if getattr(args, "no_preference_policy", False) else None,
        portrait=args.portrait,
        llm_trace=not getattr(args, "no_llm_trace", False),
        **({"llm_config": llm_config} if llm_config else {}),
    )

    from privpkg.namespaces import NAMED_GRAPHS
    op = cg.get_context(NAMED_GRAPHS["observed_pkg"])
    pt = cg.get_context(NAMED_GRAPHS["private_truth"])
    bg = cg.get_context(NAMED_GRAPHS["background_kg"])
    print(f"Done.")
    print(f"  private_truth : {len(pt):5d} triples → {output}/private_truth.ttl")
    print(f"  observed_pkg  : {len(op):5d} triples → {output}/observed_pkg.ttl")
    print(f"  background_kg : {len(bg):5d} triples → {output}/background_kg.ttl")
    print(f"  full dataset  :         N-Quads → {output}/dataset.nq")
    progress.say(f"Finished: {output} ({len(op)} observed triples) in {time.monotonic() - t0:.1f} s")


# --- catalog for `synthpkg list` -------------------------------------------

# Domains written by `generate`. The second field names the generation.yaml
# section that holds the domain's parameters.
_DOMAINS = (
    ("health", "health", "conditions, medications, appointments, biometrics (private truth)"),
    ("sensors", "sensors", "daily wearable readings: steps, sleep, heart rate, weight"),
    ("calendar", "calendar", "work meetings, recurring events, holidays, leave"),
    ("contacts", "affiliations", "people, organisations, relationships"),
    ("communication", "communication", "email threads and call logs"),
    ("finance", "finance", "transactions, salary, recurring payments"),
    ("travel", "life_events", "trips and life events such as a job change"),
    ("locations", "visits", "home, workplace and visited places"),
    ("lifestyle", "shopping", "shopping, documents and projects"),
    ("behaviour", "behaviour", "preferences and behaviour policy"),
    ("background", None, "background knowledge graph (public context)"),
)


def locale_catalog() -> dict[str, dict]:
    """Locale code -> {country, cities, currency}, read from privpkg/config/locales/*.yaml."""
    import yaml
    from privpkg.config import locale_config

    out = {}
    for path in sorted(locale_config._LOCALES_DIR.glob("*.yaml")):
        d = yaml.safe_load(path.read_text(encoding="utf-8"))
        out[d["country_code"]] = {
            "country": d.get("country_name", ""),
            "cities": list(d["cities"]),
            "currency": d["currency"],
        }
    return out


def archetype_catalog() -> list[dict]:
    """Archetype id and a one-line description built from generation.yaml."""
    from privpkg.config.generation_config import DEFAULT_GEN_CONFIG as cfg

    out = []
    for aid, a in cfg.archetypes.items():
        emp = a.get("employer_type")
        emp = ", ".join(emp) if isinstance(emp, list) else emp
        lo, hi = cfg.age_ranges.get(aid, (None, None))
        parts = [f"age {lo}-{hi}", f"{a.get('work_mode')} work",
                 f"{a.get('travel_frequency')} travel", f"employer: {emp}",
                 f"privacy: {a.get('privacy_profile')}"]
        out.append({"id": aid, "description": ", ".join(parts)})
    return out


def domain_catalog() -> list[dict]:
    return [{"id": d, "config_section": s, "description": text} for d, s, text in _DOMAINS]


def _type_label(action: argparse.Action) -> str:
    if action.nargs == 0:
        return "flag"
    t = getattr(action.type, "__name__", None)
    return t or "str"


def params_catalog(parser: argparse.ArgumentParser | None = None) -> list[dict]:
    """Every option of `generate`: group, flags, default, allowed values, meaning."""
    gen = _subparser(parser or build_parser(), "generate")
    dynamic = {"archetype": [a["id"] for a in archetype_catalog()],
               "locale": list(locale_catalog())}
    out = []
    for grp in gen._action_groups:
        for act in grp._group_actions:
            if not act.option_strings or isinstance(act, argparse._HelpAction):
                continue
            dest = act.dest
            if act.choices:
                allowed = [str(c) for c in act.choices]
            elif dest in dynamic:
                allowed = dynamic[dest]
            elif act.nargs == 0:
                allowed = ["flag"]
            else:
                allowed = _type_label(act)
            default = act.default
            out.append({
                "group": grp.title, "option": ", ".join(act.option_strings),
                "dest": dest, "default": None if default is False else default,
                "allowed": allowed, "help": act.help or "",
            })
    return out


def _subparser(parser: argparse.ArgumentParser, name: str) -> argparse.ArgumentParser:
    for act in parser._actions:
        if isinstance(act, argparse._SubParsersAction):
            return act.choices[name]
    raise KeyError(name)


def _catalog_data(what: str) -> dict:
    builders = {"archetypes": archetype_catalog, "locales": locale_catalog,
                "domains": domain_catalog, "params": params_catalog}
    names = list(builders) if what == "all" else [what]
    return {n: builders[n]() for n in names}


def _render_text(data: dict) -> str:
    lines: list[str] = []
    if "archetypes" in data:
        lines += ["Archetypes (--archetype)", ""]
        w = max(len(a["id"]) for a in data["archetypes"])
        lines += [f"  {a['id']:<{w}}  {a['description']}" for a in data["archetypes"]] + [""]
    if "locales" in data:
        lines += ["Locales (--locale)", ""]
        w = max(len(v["country"]) for v in data["locales"].values())
        for code, v in data["locales"].items():
            cities = ", ".join(v["cities"][:4]) + (", ..." if len(v["cities"]) > 4 else "")
            lines.append(f"  {code}  {v['country']:<{w}}  {v['currency']}  {cities}")
        lines.append("")
    if "domains" in data:
        lines += ["Domains", ""]
        w = max(len(d["id"]) for d in data["domains"])
        lines += [f"  {d['id']:<{w}}  {d['description']}" for d in data["domains"]] + [""]
    if "params" in data:
        lines += ["Parameters of 'synthpkg generate'", ""]
        group = None
        for p in data["params"]:
            if p["group"] != group:
                group = p["group"]
                lines += [f"  [{group}]"]
            allowed = p["allowed"] if isinstance(p["allowed"], str) else "|".join(p["allowed"])
            default = "off" if p["allowed"] == ["flag"] else "-" if p["default"] is None else p["default"]
            lines += [f"    {p['option']}", f"        values: {allowed}   default: {default}",
                      f"        {p['help']}"]
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _list_catalog(what: str, fmt: str) -> None:
    import json

    data = _catalog_data(what)
    if fmt == "json":
        print(json.dumps(data if what == "all" else data[what], indent=2, ensure_ascii=False))
    else:
        print(_render_text(data), end="")


def cmd_list(args: argparse.Namespace) -> None:
    what = getattr(args, "what", "personas")
    if what != "personas":
        _list_catalog(what, args.format)
        return
    from privpkg.generator.personas import ALL_PERSONAS, ARCHETYPES
    print("Fixed personas:")
    print(f"  {'#':<4} {'ID':<15} {'Name':<22} {'Archetype':<22} {'Health':<15} {'City'}")
    print("  " + "-" * 85)
    for i, p in enumerate(ALL_PERSONAS, 1):
        print(f"  {i:<4} {p.id:<15} {p.name:<22} {p.archetype:<22} {p.health_profile:<15} {p.city}")

    print(f"\nAvailable archetypes for --archetype:")
    for a in ARCHETYPES:
        print(f"  {a}")


def cmd_validate(args: argparse.Namespace) -> None:
    """Post-refinement validation: SHACL + privacy + forbidding constraints."""
    import dataclasses
    from pathlib import Path

    from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
    from privpkg.config.locale_config import get_locale
    from privpkg.eval.post_refine import (
        update_validation_manifest, validate_mode, write_costs_csv)
    from privpkg.generator.personas import PersonaFactory
    from privpkg.metrics import score_cell

    locales = args.locales
    n_per_locale = max(1, args.personas // len(locales))
    personas = []
    for cc in locales:
        gc = dataclasses.replace(
            DEFAULT_GEN_CONFIG,
            timeline=dict(DEFAULT_GEN_CONFIG.timeline, window_days=365))
        fac = PersonaFactory(seed=args.seed, locale_config=get_locale(cc),
                             generation_config=gc)
        for i, p in enumerate(fac.generate_batch(n_per_locale), 1):
            p.id = f"{cc.lower()}_{i:03d}"
            personas.append(p)

    llm_cache = Path(args.llm_cache) if args.llm_cache else None
    print(f"Validating mode={args.mode} on {len(personas)} personas "
          f"({', '.join(locales)}; SHACL={'on' if not args.no_shacl else 'off'})")
    v = validate_mode(
        personas, args.mode,
        sensor_days=args.sensor_days,
        do_shacl=not args.no_shacl,
        llm_cache_dir=llm_cache,
        refine_rounds=args.refine_rounds,
        log=print,
    )

    out_dir = Path(args.out)
    manifest = update_validation_manifest(v, out_dir / "validation_manifest.json")
    write_costs_csv(manifest, out_dir / "validation_costs.csv")

    print(f"\nmode={v.mode}  SHACL violations={v.shacl_violations}  "
          f"privacy violations={v.privacy_violations}")
    for mid, r in sorted(v.forbidding.items()):
        print(f"  {mid}: score={score_cell(r.score)} "
              f"({r.satisfied_n}/{r.applicable_n})")
    for note in v.notes:
        print(f"  note: {note}")
    print(f"\nWrote {out_dir / 'validation_costs.csv'} and validation_manifest.json")


def cmd_cq_check(args: argparse.Namespace) -> None:
    """Competency-query coverage: execute the CQ suite, write cq_coverage.csv."""
    from pathlib import Path

    from privpkg.eval.cq_check import run_cq_check

    run_cq_check(
        dataset=Path(args.dataset),
        queries_dir=Path(args.queries),
        out_dir=Path(args.out),
    )


def cmd_card_check(args: argparse.Namespace) -> int:
    """Validate persona cards against the LLMP card shapes; 1 if any fails."""
    from privpkg.card import check_card

    failed = False
    for path in args.paths:
        report = check_card(Path(path))
        if report.conforms:
            print(f"OK {path}")
        else:
            failed = True
            print(f"FAIL {path}")
            print(report.text)
    return 1 if failed else 0


def cmd_faithfulness(args: argparse.Namespace) -> int:
    """Score preference faithfulness of a policy-on run against its neutral ablation."""
    import json

    from privpkg.eval.preference_faithfulness import score
    from privpkg.policy_vocab import load_vocabulary

    try:
        result = score(Path(args.policy_dir), Path(args.neutral_dir), load_vocabulary())
    except ValueError as exc:
        print(f"synthpkg faithfulness: {exc}", file=sys.stderr)
        return 1
    text = json.dumps(result, indent=2, sort_keys=True)
    print(text)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    return 0


_GENERATE_EXAMPLES = """\
examples:
  Generate 1 persona without an LLM (rule-based narrative, no API key needed):
    synthpkg generate -n 1 --no-llm -o ./out

  Generate 5 retirees with Austrian locale and the LLM narrative (key in env or .env):
    synthpkg generate -n 5 -a retiree -l AT --seed 7 -o ./out

  Replay a finished run from caches only; any network call fails:
    synthpkg generate -n 1 -a retiree -l AT --seed 18 --strict-offline -o ./out

Run "synthpkg list all" to see the archetypes, locales, domains and parameters.
"""

_TOP_EXAMPLES = """\
examples:
  synthpkg generate -n 1 --no-llm -o ./out    generate one persona offline
  synthpkg list all                           archetypes, locales, domains, parameters
  synthpkg generate --help                    every generation option

Use "synthpkg COMMAND --help" for the options of one command.
"""


class _Formatter(argparse.RawDescriptionHelpFormatter):
    """Keep description and epilog line breaks; append defaults that carry information."""

    def _get_help_string(self, action):
        text = action.help or ""
        d = action.default
        if "%(default)" in text or d in (None, False, argparse.SUPPRESS) or not action.option_strings:
            return text
        return f"{text} (default: %(default)s)"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="synthpkg",
        description="SynthPKG generates synthetic personal knowledge graphs (personas with "
                    "health, calendar, finance, communication and other records) as RDF files.",
        epilog=_TOP_EXAMPLES,
        formatter_class=_Formatter,
    )
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    # --- generate ---
    gen = sub.add_parser(
        "generate", help="generate synthetic PKG instances",
        description="Generate synthetic personas and write them as RDF (Turtle and N-Quads) "
                    "to the output directory.",
        epilog=_GENERATE_EXAMPLES, formatter_class=_Formatter)

    g = gen.add_argument_group("persona selection")
    g.add_argument("--count", "-n", type=int, default=None, metavar="N",
                   help="number of personas to generate; without it the 3 fixed personas are written")
    g.add_argument("--archetype", "-a", default=None, metavar="ID",
                   help="use one archetype for all personas; without it archetypes are mixed "
                        "(see 'synthpkg list archetypes')")
    g.add_argument("--locale", "-l", default="AT", metavar="CC",
                   help="country code that sets cities, employers, currency and holidays "
                        "(see 'synthpkg list locales')")
    g.add_argument("--seed", "-s", type=int, default=None,
                   help="random seed; the same seed and options give the same personas "
                        "(default: a random seed, printed so you can reproduce the run)")

    gen.add_argument("--quiet", "-q", action="store_true",
                     help="do not print progress messages (they go to stderr)")

    g = gen.add_argument_group("time span")
    g.add_argument("--years", type=float, default=None, metavar="YEARS",
                   help="observation window in years, fractions allowed (0.5, 3); "
                        "sets --sensor-days to the same length unless given")
    g.add_argument("--sensor-days", type=int, default=None, metavar="DAYS",
                   help="days of wearable sensor data per persona; without it the value from generation.yaml is used")

    g = gen.add_argument_group("LLM and narrative")
    g.add_argument("--no-llm", action="store_true",
                   help="write the narrative with rules instead of an LLM (no API key needed)")
    g.add_argument("--llm-realism", action="store_true",
                   help="add a behavioural personality per persona; uses rules if no API key is set")
    g.add_argument("--llm-provider", default="auto",
                   choices=["auto", "anthropic", "openai", "azure"],
                   help="LLM provider for the narrative; azure requires --llm-config")
    g.add_argument("--llm-model", default=None, metavar="MODEL",
                   help="provider model; without it claude-haiku-4-5 (anthropic) or gpt-6-luna (openai)")
    g.add_argument("--llm-config", metavar="FILE",
                   help="JSON file with the non-secret writer/refiner and critic settings")
    g.add_argument("--refine-iters", type=int, default=0, metavar="N",
                   help="maximum judge and refine rounds; 0 turns refinement off")
    g.add_argument("--refine-model", type=str, default=None, metavar="MODEL",
                   help="model for refinement; without it --llm-model or the provider default")
    g.add_argument("--refine-target", type=float, default=4.5, metavar="SCORE",
                   help="stop refining when the judge score (out of 5) reaches SCORE")
    g.add_argument("--judge-provider", default="openai",
                   choices=["anthropic", "openai", "azure"],
                   help="LLM provider for the judge; azure requires --llm-config")
    g.add_argument("--judge-model", type=str, default=None, metavar="MODEL",
                   help="judge model; without it gpt-4o (openai) or claude-haiku-4-5-20251001 (anthropic)")
    g.add_argument("--no-biography-boost", action="store_true",
                   help="do not replace the biography with LLM content (the boost is on when --refine-iters > 0)")

    g = gen.add_argument_group("output")
    g.add_argument("--output", "-o", default="./synthpkg_output", metavar="DIR",
                   help="output directory")
    g.add_argument("--per-persona-dirs", action="store_true",
                   help="also write one <output>/<persona_id>/ directory per persona")
    g.add_argument("--workers", "-w", type=int, default=1, metavar="N",
                   help="parallel worker processes; 4 to 8 suit large batches")
    g.add_argument("--no-llm-trace", action="store_true",
                   help="do not write the per-persona llm_trace/ record of LLM prompts and "
                        "responses (also SYNTHPKG_LLM_TRACE=0)")

    g = gen.add_argument_group("reproducibility and offline use")
    g.add_argument("--strict-offline", action="store_true",
                   help="fail on any network call; generation must complete from caches")

    g = gen.add_argument_group("ablations (switch off one generation mechanism)")
    g.add_argument("--no-coherence", action="store_true",
                   help="each domain draws its own narrative, so names and topics differ across domains")
    g.add_argument("--no-skeleton", action="store_true",
                   help="do not share flare days, holidays and travel or sick-leave blocks across domains")
    g.add_argument("--no-identity", action="store_true",
                   help="calendar and communication use separate contact IRIs instead of the shared ones")
    g.add_argument("--no-preference-policy", action="store_true",
                   help="preferences do not steer activities; relation fixes stay on")

    g = gen.add_argument_group("portraits")
    g.add_argument("--portrait", default="none", choices=list(PORTRAIT_MODES),
                   help="per-persona portrait: illustrated is a deterministic SVG; "
                        "photo calls an image API and needs an 'image' block in --llm-config")

    # --- list ---
    lst = sub.add_parser(
        "list", help="list personas, archetypes, locales, domains and generation parameters",
        description="Print the values that 'generate' accepts. Output is read from the "
                    "configuration files, so it matches the installed version.",
        epilog="examples:\n  synthpkg list archetypes\n  synthpkg list locales --format json\n"
               "  synthpkg list all\n",
        formatter_class=_Formatter)
    lst.add_argument("what", nargs="?", default="personas",
                     choices=["personas", "archetypes", "locales", "domains", "params", "all"],
                     help="what to list; personas is the 3 fixed personas")
    lst.add_argument("--format", choices=["text", "json"], default="text",
                     help="output format")

    # --- validate ---
    val = sub.add_parser(
        "validate",
        help="post-refinement validation: SHACL + privacy invariants + "
             "forbidding constraints (SC3-SC5), per narrative mode")
    val.add_argument("--mode", required=True, choices=["rule", "oneshot", "scgr"],
                     help="narrative mode to validate")
    val.add_argument("--personas", type=int, default=20,
                     help="total personas, split across --locales (default: 20)")
    val.add_argument("--locales", nargs="+", default=["AT", "US"],
                     help="locales (default: AT US)")
    val.add_argument("--seed", type=int, default=42)
    val.add_argument("--sensor-days", type=int, default=14)
    val.add_argument("--refine-rounds", type=int, default=2,
                     help="scgr mode: refinement rounds (default: 2)")
    val.add_argument("--llm-cache", default="experiments/corpus/.narrative_cache",
                     help="cache dir for oneshot/scgr story + refinement lookups")
    val.add_argument("--no-shacl", action="store_true")
    val.add_argument("--out", default="out",
                     help="output directory (default: out)")

    # --- cq-check ---
    cq = sub.add_parser(
        "cq-check",
        help="execute the competency-query suite (queries/competency/*.rq) "
             "against a sample dataset and write cq_coverage.csv")
    cq.add_argument("--dataset", default="examples/dataset.nq",
                    help="N-Quads dataset to query (default: examples/dataset.nq)")
    cq.add_argument("--queries", default="queries/competency",
                    help="directory of .rq files; legacy_14/ is skipped "
                         "(default: queries/competency)")
    cq.add_argument("--out", default="out",
                    help="output directory for cq_coverage.csv (default: out)")

    cc = sub.add_parser(
        "card-check", help="validate persona_card.ttl files against the LLMP card shapes")
    cc.add_argument("paths", nargs="+", help="persona card Turtle file(s)")

    ff = sub.add_parser(
        "faithfulness",
        help="preference faithfulness: evidence lift of a policy run over its neutral ablation")
    ff.add_argument("policy_dir", help="output directory of the policy-on run")
    ff.add_argument("neutral_dir", help="output directory of the --no-preference-policy run")
    ff.add_argument("--out", default=None, help="also write the JSON to this file")
    return parser


def main() -> None:
    env_file = load_env()
    if env_file is not None:
        print(f"synthpkg: loaded environment from {env_file}", file=sys.stderr)
    parser = build_parser()

    args = parser.parse_args()

    if args.command == "generate":
        from privpkg.generator.main import LLMGenerationError
        try:
            cmd_generate(args)
        except LLMGenerationError as exc:
            print(f"synthpkg generate: {exc}", file=sys.stderr)
            sys.exit(1)
    elif args.command == "list":
        cmd_list(args)
    elif args.command == "validate":
        cmd_validate(args)
    elif args.command == "cq-check":
        cmd_cq_check(args)
    elif args.command == "faithfulness":
        sys.exit(cmd_faithfulness(args))
    elif args.command == "card-check":
        sys.exit(cmd_card_check(args))
    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()
