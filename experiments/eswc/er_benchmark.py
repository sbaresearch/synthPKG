"""E-ER: cross-domain entity resolution on identifier-split (``--no-identity``) personas.

Instance: every foaf:Person of the observed graph (registry contacts plus the per-domain alias stubs
``<contact>__cal|__comm|__life|__health``); ``--hard`` adds the name hard cases of ``er_hard_cases`` (variants, homonyms). Gold identity: alias IRI with the suffix stripped. Information
loss: the nested record-removal variants of ``variants.py``. Resolvers: see ``er_resolvers``.

    python -m experiments.eswc.er_benchmark --personas all --out PAPER/data/er_hard_results.json \
        --table PAPER/tables/er.tex
"""
from __future__ import annotations

import argparse
import json
import os
import re
import statistics
from collections import Counter
from pathlib import Path

from rdflib import RDF, Graph, URIRef
from rdflib.namespace import RDFS

from experiments.eswc import er_resolvers as R
from experiments.eswc.er_resolvers import ERInstance
from experiments.eswc.lib.layout import load_persona_dataset
from experiments.eswc.release import COLLECTIONS
from experiments.eswc.variants import (ANNOT_GRAPH, LLMP_PERSONA, PERSONA_SETS, RATES, SEED, _stable_hash,
                                       persona_key, remove_observations, select_persona_dirs)
from experiments.eswc.variants import persona_seed as _persona_seed
from privpkg.projections.state import IDENTITY_ALIAS_SUFFIX

FOAF = "http://xmlns.com/foaf/0.1/"
SCHEMA = "https://schema.org/"
PRIV = "https://w3id.org/synthpkg/"
SUFFIXES = tuple(IDENTITY_ALIAS_SUFFIX.values())
NAME_PREDS = [URIRef(FOAF + "name"), URIRef(SCHEMA + "name"), RDFS.label]
MENTION_NAME_PREDS = [URIRef(PRIV + "contactName"), URIRef(PRIV + "senderName")]
NEIGHBOUR_LABEL_PREDS = NAME_PREDS + [URIRef(SCHEMA + "title")] + MENTION_NAME_PREDS
ER_COLLECTION = "synthpkg-60-alias"
PILOT_FILE = Path(__file__).with_name("er_pilot_personas.json")


def _local(iri) -> str:
    return str(iri).rsplit("#", 1)[-1].rsplit("/", 1)[-1]


def strip_alias(iri: URIRef) -> URIRef:
    s = str(iri)
    for suf in SUFFIXES:
        if s.endswith(suf):
            return URIRef(s[:-len(suf)])
    return iri


def _first_label(g: Graph, node, preds) -> str | None:
    for p in preds:
        for o in sorted(g.objects(node, p)):
            return str(o)
    return None


def _type_name(g: Graph, node) -> str:
    return ",".join(sorted(_local(t) for t in g.objects(node, RDF.type))) or "-"


def build_instance(g: Graph) -> ERInstance:
    persons = sorted(s for s in set(g.subjects(RDF.type, URIRef(FOAF + "Person")))
                     if isinstance(s, URIRef) and (s, RDF.type, LLMP_PERSONA) not in g)
    pset = set(persons)
    labels: dict = {}
    context: dict = {}
    for a in persons:
        names = {str(o) for p in NAME_PREDS for o in g.objects(a, p)}
        ctx = []
        for s, p in sorted(set(g.subject_predicates(a))):
            if not isinstance(s, URIRef) or s in pset or (s, RDF.type, LLMP_PERSONA) in g:
                continue
            ctx.append((_local(p), _first_label(g, s, NEIGHBOUR_LABEL_PREDS) or "", _type_name(g, s)))
            # a mention name counts for the alias only when the mention links exactly one person
            linked = {o for _, o in g.predicate_objects(s) if o in pset}
            if len(linked) == 1:
                names |= {str(o) for p2 in MENTION_NAME_PREDS for o in g.objects(s, p2)}
        for p, o in sorted(g.predicate_objects(a)):
            if isinstance(o, URIRef) and o not in pset and p != RDF.type:
                ctx.append((_local(p), _first_label(g, o, NEIGHBOUR_LABEL_PREDS) or "", _type_name(g, o)))
        labels[a] = sorted(names)
        context[a] = sorted(set(ctx))
    return ERInstance(aliases=persons, labels=labels, context=context,
                      gold={a: strip_alias(a) for a in persons}, types={a: "Person" for a in persons})


MASK = "[NAME]"


def mask_instance(inst: ERInstance) -> ERInstance:
    """Masked-label setting: in every context line of an item, the name tokens of its gold person (labels of the gold
    contact and of the item itself, honorifics and initials excluded, also in transliterated spelling) become
    ``[NAME]``. Labels (the items' own names) are untouched, so a context-off prompt is identical."""
    from experiments.eswc.er_hard_cases import _transliterate

    def tokens(a) -> list[str]:
        toks = set()
        for lab in inst.labels.get(inst.gold[a], []) + inst.labels.get(a, []):
            for t in re.findall(r"\w+", " ".join(w for w in lab.split() if not w.endswith("."))):
                if len(t) > 1:
                    toks |= {t, _transliterate(t)}
        return sorted(toks, key=len, reverse=True)

    context = {}
    for a, lines in inst.context.items():
        toks = tokens(a) if a in inst.gold else []
        pat = re.compile(r"(?<!\w)(?:" + "|".join(re.escape(t) for t in toks) + r")(?!\w)", re.I) if toks else None
        context[a] = [(p, pat.sub(MASK, lab) if pat else lab, t) for p, lab, t in lines]
    return ERInstance(aliases=inst.aliases, labels=inst.labels, context=context, gold=inst.gold, types=inst.types)


def load_er_instance(persona_dir: Path, rate: float, seed: int | None = None, require_built: bool = False,
                     hard: bool = False, mask: bool = False) -> ERInstance:
    """Instance of one persona at removal `rate`: a prebuilt C4 file ``observed_pkg.rNNN.ttl`` when present, else
    observed_pkg.ttl with ``remove_observations(observed, rate, seed)``. ``hard``: the hard-case view (name variants
    and homonyms of ``er_hard_cases``, seeded by the persona key): prebuilt ``observed_pkg.hard.rNNN.ttl``, else the
    transform is applied before the removal."""
    persona_dir = Path(persona_dir)
    tag = f"{'hard.' if hard else ''}r{round(rate * 100):03d}"
    g = Graph()
    built = persona_dir / f"observed_pkg.{tag}.ttl"
    if built.is_file():
        g.parse(str(built), format="turtle")
    else:
        if rate > 0 and require_built:
            raise FileNotFoundError(f"missing prebuilt removal variant {built}")
        base = persona_dir / "observed_pkg.ttl"
        g.parse(str(base if base.is_file() or not hard else persona_dir / "observed_pkg.r000.ttl"), format="turtle")
        if hard:
            from experiments.eswc.er_hard_cases import apply_hard_cases
            apply_hard_cases(g, _persona_seed(persona_key(persona_dir)))
        if rate > 0:
            g = remove_observations(g, rate, SEED if seed is None else seed)
    inst = build_instance(g)
    return mask_instance(inst) if mask else inst


def persona_seed(persona_dir: Path) -> int:
    return _persona_seed(persona_key(Path(persona_dir)))


def _mentions(persona_dir: Path) -> dict:
    ann = load_persona_dataset(persona_dir, background=False).graph(ANNOT_GRAPH)
    return {s: o for s, o in ann.subject_objects(URIRef(PRIV + "mentionsEntity"))}


def verify_gold(noid_dir: Path, c1_dir: Path) -> dict:
    """Gold-identity check: for every ``synthpkg:mentionsEntity`` of the no-identity persona, the stripped
    alias IRI equals the object in the identity-bearing (core) twin."""
    noid, c1 = _mentions(noid_dir), _mentions(c1_dir)
    return {"mentions": len(noid), "agree": sum(1 for m, o in noid.items() if c1.get(m) == strip_alias(o))}


# ---------- metrics ----------
def _f1(p: float, r: float) -> float:
    return 2 * p * r / (p + r) if p + r else 0.0


def _pairs(clusters: dict, items: list) -> set:
    by: dict = {}
    for i in items:
        by.setdefault(clusters[i], []).append(i)
    return {frozenset((a, b)) for m in by.values() for k, a in enumerate(m) for b in m[k + 1:]}


def pairwise_prf(pred: dict, gold: dict, anchor: set | None = None) -> tuple[float, float, float]:
    """Pairs of items in the same cluster; with `anchor`, only pairs with at least one anchor item count.
    0/0 precision (no predicted pair) is 0 unless gold has no pairs."""
    items = sorted(set(pred) & set(gold), key=str)
    pp, gp = _pairs(pred, items), _pairs(gold, items)
    if anchor is not None:
        pp, gp = {q for q in pp if q & anchor}, {q for q in gp if q & anchor}
    if not pp and not gp:
        return 1.0, 1.0, 1.0
    tp = len(pp & gp)
    p, r = (tp / len(pp) if pp else 0.0), (tp / len(gp) if gp else 0.0)
    return p, r, _f1(p, r)


def bcubed(pred: dict, gold: dict, eval_items: set | None = None) -> tuple[float, float, float]:
    """B-cubed; with `eval_items`, only those items are averaged (their clusters span all items)."""
    items = sorted(set(pred) & set(gold))
    pc: dict = {}
    gc: dict = {}
    for i in items:
        pc.setdefault(pred[i], set()).add(i)
        gc.setdefault(gold[i], set()).add(i)
    ps, rs = [], []
    for i in (items if eval_items is None else [i for i in items if i in eval_items]):
        a, b = pc[pred[i]], gc[gold[i]]
        ps.append(len(a & b) / len(a))
        rs.append(len(a & b) / len(b))
    p, r = statistics.fmean(ps), statistics.fmean(rs)
    return p, r, _f1(p, r)


# ---------- run ----------
def _csv(text: str, cast=str) -> list:
    return [cast(x) for x in text.split(",") if x]


def _llm_usd(tokens_in: int, tokens_out: int) -> float | None:
    from experiments.eswc.lib.prices import load_prices, usd
    return usd(tokens_in, tokens_out, R.LLM_SPEC["model"], load_prices())


def is_alias(inst: ERInstance, a) -> bool:
    return inst.gold[a] != a


def _views(pred: dict, inst: ERInstance) -> dict:
    """`all`: every foaf:Person (registry contacts included). `alias_only`: items restricted to alias IRIs,
    each scored against its gold identity (singleton registry contacts cannot inflate precision)."""
    sub = [a for a in inst.aliases if is_alias(inst, a)]
    ap, ag = {a: pred[a] for a in sub}, {a: inst.gold[a] for a in sub}
    return {"all": {"pairwise": pairwise_prf(pred, inst.gold), "bcubed": bcubed(pred, inst.gold)},
            "alias_anchored": {"pairwise": pairwise_prf(pred, inst.gold, set(sub)),
                               "bcubed": bcubed(pred, inst.gold, set(sub))},
            "alias_only": {"pairwise": pairwise_prf(ap, ag), "bcubed": bcubed(ap, ag)},
            "n_singleton_gold": sum(1 for c in Counter(ag.values()).values() if c == 1)}


def run(persona_dirs: list[Path], seeds: dict, resolvers: dict, rates: list[float], contexts=(False, True),
        require_built: bool = False, hard: bool = False, mask: bool = False) -> dict:
    rows, per_persona = [], []
    llm = resolvers.get("llm")
    cache: dict = {}                      # (persona, rate) -> instance; parsing dominates the cost

    def instance(pd, rate):
        if (pd, rate) not in cache:
            cache[(pd, rate)] = load_er_instance(pd, rate, seeds.get(pd), require_built, hard, mask)
        return cache[(pd, rate)]
    for name, fn in resolvers.items():
        for ctx in contexts:
            for rate in rates:
                scores = []
                for pd in persona_dirs:
                    inst = instance(pd, rate)
                    before = (llm.tokens_in, llm.tokens_out, llm.parse_failures, llm.llm_errors) if name == "llm" else None
                    pred = fn(inst, ctx)
                    v = _views(pred, inst)
                    al = [a for a in inst.aliases if is_alias(inst, a)]
                    rec = {"resolver": name, "context": "on" if ctx else "off", "rate": rate, "persona": str(pd),
                           "n_aliases": len(al), "n_contacts": len(inst.aliases) - len(al),
                           "n_singleton_gold": v["n_singleton_gold"],
                           "n_labelled_aliases": sum(bool(inst.labels[a]) for a in al),
                           "n_alias_context_lines": sum(len(inst.context[a]) for a in al),
                           "n_gold_clusters": len(set(inst.gold.values())),
                           "n_pred_clusters": len(set(pred.values())),
                           "all": v["all"], "alias_only": v["alias_only"], "alias_anchored": v["alias_anchored"]}
                    if before:
                        rec["llm_tokens_in"] = llm.tokens_in - before[0]
                        rec["llm_tokens_out"] = llm.tokens_out - before[1]
                        rec["llm_parse_failures"] = llm.parse_failures - before[2]
                        rec["llm_errors"] = llm.llm_errors - before[3]
                    per_persona.append(rec)
                    scores.append(rec)
                row = {"resolver": name, "context": "on" if ctx else "off", "rate": rate, "n_personas": len(scores),
                       "n_aliases": statistics.fmean(s["n_aliases"] for s in scores),
                       "n_contacts": statistics.fmean(s["n_contacts"] for s in scores),
                       "n_singleton_gold": statistics.fmean(s["n_singleton_gold"] for s in scores)}
                for view, pre in (("all", ""), ("alias_only", "ao_"), ("alias_anchored", "aa_")):
                    for metric, mk in (("pairwise", "pw"), ("bcubed", "bc")):
                        for i, m in enumerate("prf"):
                            row[f"{pre}{mk}_{m}"] = statistics.fmean(s[view][metric][i] for s in scores)
                rows.append(row)
    return {"rows": rows, "per_persona": per_persona}


def latex_table(rows: list[dict]) -> str:
    """Headline: alias-anchored pairwise P/R/F1 and B-cubed F1 (JSON also holds alias_only and all views)."""
    head = ("Resolver & Context & Rate & P$_{pw}$ & R$_{pw}$ & F1$_{pw}$ & F1$_{B^3}$ \\\\")
    lines = ["\\begin{tabular}{llrrrrr}", "\\hline", head, "\\hline"]
    for r in rows:
        vals = " & ".join(f"{r[k]:.3f}" for k in ("aa_pw_p", "aa_pw_r", "aa_pw_f", "aa_bc_f"))
        lines.append(f"{r['resolver'].replace('_', chr(92) + '_')} & {r['context']} & {r['rate']:.2f} & {vals} \\\\")
    return "\n".join(lines + ["\\hline", "\\end{tabular}", ""])


def persona_key_of(d: Path) -> str:
    return persona_key(Path(d))


def load_excluded(arg: str | None) -> list[str]:
    """`--exclude`: comma-separated persona keys (``<group>/<persona>``); default none (every persona is
    evaluated); ``pilot`` for the committed pilot personas."""
    if arg is None or arg.strip().lower() in ("", "none"):
        return []
    if arg.strip().lower() == "pilot":
        return json.loads(PILOT_FILE.read_text())["personas"]
    return _csv(arg)


def select_personas(a, excluded: list[str]) -> tuple[list[Path], dict]:
    """Personas to evaluate. `--persona-dirs`: explicit dirs (an excluded one is an error). Otherwise the
    `--personas` set (all|test|dev) of the `--collections` ER collection, minus the excluded ones."""
    if a.persona_dirs:
        dirs = [Path(p) for p in a.persona_dirs]
        clash = sorted(persona_key_of(d) for d in dirs if persona_key_of(d) in excluded)
        if clash:
            raise SystemExit(f"excluded personas in the evaluated set: {clash}; pass --exclude none to override")
    else:
        dirs = [d for d in select_persona_dirs(a.collections, ER_COLLECTION, a.personas) if persona_key_of(d) not in excluded]
    return dirs, {d: persona_seed(d) for d in dirs}


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser()
    ap.add_argument("--personas", choices=PERSONA_SETS, default="all",
                    help="persona set of the collection (resolvers are not trained, so default: all)")
    ap.add_argument("--collections", type=Path, default=COLLECTIONS, help="root holding the synthpkg-60-alias collection")
    ap.add_argument("--persona-dirs", nargs="+", help="explicit persona dirs (observed_pkg.ttl) instead of --personas")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--table", type=Path)
    ap.add_argument("--resolvers", default="exact_label,fuzzy_label,tfidf,llm")
    ap.add_argument("--rates", default=",".join(str(r) for r in RATES))
    ap.add_argument("--exclude", help="comma-separated persona keys <group>/<persona> to keep out (default none; 'pilot' = er_pilot_personas.json)")
    ap.add_argument("--usage-log", type=Path, help="default: <out>.usage.jsonl")
    ap.add_argument("--hard", action="store_true", help="the hard-case view (name variants, homonyms; er_hard_cases)")
    return ap


def main(argv=None) -> dict:
    a = build_parser().parse_args(argv)
    os.environ.setdefault("SYNTHPKG_USAGE_LOG", str(a.usage_log or a.out.with_suffix(".usage.jsonl")))
    excluded = load_excluded(a.exclude)
    dirs, seeds = select_personas(a, excluded)
    llm = R.LLMResolver()
    avail = R.make_resolvers(llm)
    chosen = {n: avail[n] for n in _csv(a.resolvers)}
    res = run(dirs, seeds, chosen, _csv(a.rates, float), hard=a.hard)
    res["meta"] = {"personas": [str(d) for d in dirs], "excluded_personas": excluded, "persona_set": "explicit" if a.persona_dirs else a.personas, "hard_cases": a.hard,
                   "removal": "on the fly: remove_observations with the per-persona seed (same as the benchmark release)",
                   "fuzzy_threshold": R.FUZZY_THRESHOLD, "tfidf_method": R.TFIDF_METHOD,
                   "tfidf_threshold": R.TFIDF_THRESHOLD, "llm_model": R.LLM_SPEC["model"],
                   "llm": {"calls": llm.calls, "parse_failures": llm.parse_failures, "llm_errors": llm.llm_errors, "retries": llm.retries, "tokens_in": llm.tokens_in,
                           "tokens_out": llm.tokens_out,
                           "usd": _llm_usd(llm.tokens_in, llm.tokens_out) if llm.calls else 0.0}}
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(res, indent=1))
    if a.table:
        a.table.parent.mkdir(parents=True, exist_ok=True)
        a.table.write_text(latex_table(res["rows"]))
    return res


if __name__ == "__main__":
    main()
