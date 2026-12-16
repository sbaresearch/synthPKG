"""Independent gold verification for the QA benchmark.

A question is kept in the benchmark only if its stored ``gold_query`` and the independently written
``alt_query`` (blind, ``privpkg/generator/qa_alt_queries_blind.py``) return the same answer on the persona's full
dataset. Rows are compared as an unordered, de-duplicated set; numbers compare with a tolerance and
a result may carry extra columns (the comparison machinery is ``experiments.eswc.gold_check``,
shared with the one-off audit).

The builder applies the gate to every group it builds (``gate_group``, CLI ``--gate-group DIR``): unverified
questions never reach the released data.

CLI (report per domain, no LLM):
  python -m experiments.eswc.qa_gold_check --personas <persona dir|persona.nq|dataset.nq>... [--regold] [--out report.json]
``--regold`` replaces each stored gold query by the current template's, to verify a template fix on
data generated before it.
"""
from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from rdflib import RDF, Dataset, Graph, URIRef

from experiments.eswc.gold_check import (_alarm, _jsonable, normalise, result_kind,
                                         results_equal_any_columns)
from experiments.eswc.lib.layout import load_persona_dataset
from experiments.lib.qa import extract_qa
from experiments.lib.text2sparql import bind_person
from privpkg.generator.qa_alt_queries_blind import ALT_BY_ID
from privpkg.generator.qa_benchmark import (DROPPED_TEMPLATES, MAY_BE_EMPTY, PARAM_OF, REQUIRES_BACKGROUND,
                                            template_id)
from privpkg.namespaces import NAMED_GRAPHS, namespace_of

PERSONA_CLASS = URIRef("https://w3id.org/llm-persona#LLMPersona")
GATE_TIMEOUT_S = 300   # per query; the slowest cross-domain regex joins take about a minute on a large persona


def _run(ds, sparql: str, iri: str, timeout_s: float | None = None):
    """(normalised result, None) or (None, "<ExcType>: msg"); a timeout reads "TimeoutError: ..."."""
    try:
        with _alarm(timeout_s or GATE_TIMEOUT_S):
            return normalise(ds.query(bind_person(sparql, iri))), None
    except Exception as exc:  # noqa: BLE001 - recorded per query
        return None, f"{type(exc).__name__}: {exc}"[:300]


@dataclass(frozen=True)
class GoldCheck:
    agree: bool
    gold_rows: object
    alt_rows: object
    reason: str
    result_kind: str = ""        # boolean | single_row | multi_row (agreed answers) | both_empty | error
    timed_out: bool = False      # a query hit the timeout: reported, never silently dropped


def _symmetric_equal(a, b) -> bool:
    """Same answer, columns matched either way (a result may carry extra columns than the other)."""
    return results_equal_any_columns(a, b) or results_equal_any_columns(b, a)


def check_gold(question: dict, graphs: Dataset) -> GoldCheck:
    """Run ``gold_query`` and ``alt_query`` of ``question`` on ``graphs``; they must agree.

    The alt query may use ``<PERSON>``, bound to ``question['persona_iri']``. Verified means: the two
    answers agree AND are not both empty. Empty agreement proves nothing (two wrong queries return
    nothing alike), so it counts only when the question carries a ``may_be_empty`` justification.
    A missing alt query, or a query that fails or times out, is a disagreement (fail fast: nothing
    unverified is kept); timeouts are flagged in ``timed_out``.
    """
    if question.get("template_id") in DROPPED_TEMPLATES:
        return GoldCheck(False, None, None,
                         f"template dropped: {DROPPED_TEMPLATES[question['template_id']]}", "dropped")
    alt_q = question.get("alt_query")
    if not alt_q:
        return GoldCheck(False, None, None, "no alt_query: question cannot be verified independently",
                         "error")
    iri = question.get("persona_iri", "")
    gold, gerr = _run(graphs, question["gold_query"], iri)
    alt, aerr = _run(graphs, alt_q, iri)
    for which, err in (("gold_query", gerr), ("alt_query", aerr)):
        if err:
            slow = err.startswith("TimeoutError")
            return GoldCheck(False, gold, alt, f"{which} {'timeout' if slow else 'error'}: {err}",
                             "error", slow)
    if not _symmetric_equal(gold, alt):
        return GoldCheck(False, gold, alt, "gold and alt answers differ", result_kind(gold, alt))
    kind = result_kind(gold, alt)
    if kind == "both_empty" and not question.get("may_be_empty"):
        return GoldCheck(False, gold, alt, "both_empty: agreement on an empty answer verifies nothing", kind)
    return GoldCheck(True, gold, alt, "agree", kind)


def verify_questions(questions: list[dict], graphs: Dataset) -> list[dict]:
    """Every question with the gate outcome: ``verified``, ``result_kind``, ``reason``, ``timed_out``
    and both result sets (JSON-able), in the order given."""
    out = []
    for q in questions:
        res = check_gold(q, graphs)
        out.append({**q, "verified": res.agree, "result_kind": res.result_kind, "reason": res.reason,
                    "timed_out": res.timed_out, "gold_rows": _jsonable_or_none(res.gold_rows),
                    "alt_rows": _jsonable_or_none(res.alt_rows)})
    return out


def filter_agreeing(questions: list[dict], graphs: Dataset) -> tuple[list[dict], list[dict]]:
    """(kept, dropped); a dropped entry is the question plus the ``reason`` and both result sets."""
    verified = verify_questions(questions, graphs)
    return ([q for q, v in zip(questions, verified) if v["verified"]],
            [v for v in verified if not v["verified"]])


def _jsonable_or_none(rows):
    return None if rows is None else _jsonable(rows)


def persona_iri(ds: Dataset) -> str:
    return str(next(iter(ds.subjects(RDF.type, PERSONA_CLASS))))


QUESTION_CLASS = URIRef("https://w3id.org/synthpkg/BenchmarkQuestion")


def question_namespace(ds: Dataset):
    """The instance namespace of a persona's questions (= the persona's namespace): read off a question IRI,
    so it does not depend on which other graphs are loaded."""
    q = next(iter(ds.graph(NAMED_GRAPHS["benchmark_annotations"]).subjects(RDF.type, QUESTION_CLASS)), None)
    return namespace_of(q if q is not None else persona_iri(ds))


def question_dicts(ds: Dataset, regold: bool = False) -> list[dict]:
    """Questions of a persona dataset as dicts with ``gold_query`` and ``alt_query``.

    ``alt_query`` is None when the wording matches no known template. ``regold`` re-derives wording
    and gold query from the current generator templates (template ``n`` of ``..._qa_<n>``), so
    data generated before a template fix can be used to verify the fix."""
    qas = sorted(extract_qa(ds.graph(NAMED_GRAPHS["benchmark_annotations"])), key=lambda q: q["qid"])
    name = _person_name(qas) if regold else ""
    ns = question_namespace(ds)
    out = []
    for q in qas:
        pid = q["qid"].split("_qa_")[0]
        d = {"qid": q["qid"], "nl": q["nl"], "domain": q["domain"], "answer_type": q["answer_type"],
             "persona_iri": str(ns[pid]), "gold_query": q["sparql"], "name": name}
        if regold:
            d = _regold(d, q["nl"].split(" ")[0] == "Why")
        d["template_id"] = _template_id(d)
        d["may_be_empty"] = MAY_BE_EMPTY.get(d["template_id"])
        d["requires_background"] = d["template_id"] in REQUIRES_BACKGROUND
        d["alt_query"] = alt_query_for(d["template_id"], d["nl"])
        out.append(d)
    return out


ALT_PREFIXES = """\
PREFIX synthpkg: <https://w3id.org/synthpkg/>
PREFIX llmp: <https://w3id.org/llm-persona#>
PREFIX fhir: <http://hl7.org/fhir/>
PREFIX schema: <https://schema.org/>
PREFIX dpv: <https://w3id.org/dpv#>
PREFIX foaf: <http://xmlns.com/foaf/0.1/>
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
PREFIX rel: <http://purl.org/vocab/relationship/>
"""

# Parameter of the behaviour questions, read off the question text.
_BEHAVIOUR_ARG = {
    "behaviour_why": re.compile(r"^Why does .+? go to (?P<arg>.+?)\? \(.*\)$", re.S),
    "behaviour_which": re.compile(r'^Which activities of .+? are explained by "(?P<arg>.+)"\?$', re.S),
}
# A parameterised yes/no question shows its parameter as the first double-quoted span of the question.
_QUOTED_ARG = re.compile(r'"(?P<arg>[^"]*)"')
_ARG = {**_BEHAVIOUR_ARG, **{tid: _QUOTED_ARG for tid in PARAM_OF}}


def _literal(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def alt_query_for(template_id: str, nl: str) -> str | None:
    """The blind alt query of a template (prefixes prepended, person as ``<PERSON>``, the ``{arg}`` of a
    behaviour or parameterised yes/no template bound from the question text); None for a template without one
    (``behaviour_never``) or a wording that does not parse."""
    body = ALT_BY_ID.get(template_id)
    if body is None:
        return None
    pat = _ARG.get(template_id)
    if pat is not None:
        m = pat.search(nl) if template_id in PARAM_OF else pat.match(nl)
        if m is None:
            return None
        body = body.replace("{arg}", _literal(m.group("arg")))
    return ALT_PREFIXES + body


def _template_id(d: dict) -> str:
    return template_id(d["qid"], d["domain"], d["nl"])


def _person_name(qas: list[dict]) -> str:
    """The person's name, read off a question whose wording never changed ("How many contacts ...")."""
    pat = re.compile(r"^How many contacts does (?P<name>.+?) have\?$")
    for q in qas:
        m = pat.match(q["nl"])
        if m:
            return m.group("name")
    raise ValueError("no anchor question to read the person name from")


def _regold(d: dict, is_why: bool) -> dict:
    """Current-template wording and gold for a base question (by template index); the behaviour
    "why" wording gains the current clarifying note. Other behaviour questions are unchanged."""
    from privpkg.generator import qa_benchmark as qb
    if template_id(d["qid"], d["domain"], d["nl"]) in PARAM_OF:
        return d                     # the stored question carries its value; nothing to re-derive
    if d["domain"] == "behaviour":
        return {**d, "nl": d["nl"] + qb.WHY_NOTE} if is_why and not d["nl"].endswith(")") else d
    tpls = qb.all_templates()
    n = int(d["qid"].rsplit("_qa_", 1)[1])
    _, nl_tmpl, sparql_tmpl, _ = tpls[n]
    old_name = d["name"]
    return {**d, "nl": nl_tmpl.format(name=old_name, pid=d["persona_iri"]),
            "gold_query": qb._SPARQL_PREFIXES + sparql_tmpl.format(pid=d["persona_iri"], name=old_name)}


def verified_questions(ds: Dataset, regold: bool = False) -> tuple[list[dict], list[dict]]:
    """(kept, dropped) questions of one persona dataset after the independent check."""
    return filter_agreeing(question_dicts(ds, regold), ds)


# ---- release export -----------------------------------------------------------------------------

EXPORT_FIELDS = ("qid", "template_id", "nl", "domain", "answer_type", "gold_query", "alt_query",
                 "verified", "result_kind", "requires_background")


def export_record(v: dict) -> dict:
    """The released record of a verified question: EXPORT_FIELDS plus ``gold_answer``, the gold query's
    result on the persona's full dataset with the background graph (a boolean for ASK, else a sorted,
    de-duplicated list of rows; numbers as floats, other values as strings)."""
    return {**{k: v[k] for k in EXPORT_FIELDS}, "gold_answer": v["gold_rows"]}


def export_persona(ds: Dataset) -> tuple[list[dict], Graph, dict]:
    """What the benchmark release carries for one persona: only VERIFIED questions.

    Returns (records, annotation graph, summary). ``records`` are the verified questions with
    ``gold_query``, ``alt_query``, ``verified`` (always true here) and ``result_kind``, sorted by qid.
    The annotation graph is the persona's ``benchmark_annotations`` minus the nodes of every dropped
    question. ``summary`` lists each dropped question with its reason, and the timeouts."""
    ns = question_namespace(ds)
    verified = sorted(verify_questions(question_dicts(ds), ds), key=lambda v: v["qid"])
    kept = [export_record(v) for v in verified if v["verified"]]
    ann = Graph()
    drop = {ns[v["qid"]] for v in verified if not v["verified"]}
    for t in ds.graph(NAMED_GRAPHS["benchmark_annotations"]):
        if t[0] not in drop:
            ann.add(t)
    dropped = [{k: v[k] for k in ("qid", "template_id", "domain", "reason", "result_kind", "timed_out")}
               for v in verified if not v["verified"]]
    return kept, ann, {"asked": len(verified), "kept": len(kept), "dropped": dropped,
                       "timeouts": [d["qid"] for d in dropped if d["timed_out"]]}


# ---- builder gate -------------------------------------------------------------------------------

GATE_REPORT = "qa_gate.json"


def _drop_quads(path: Path, subjects: set[str]) -> None:
    """Remove from an N-Quads file the benchmark-annotation quads whose subject is in ``subjects``
    (line filter: the file stays sorted and otherwise byte-identical)."""
    graph = f"<{NAMED_GRAPHS['benchmark_annotations']}> ."
    keep = [ln for ln in path.read_text(encoding="utf-8").splitlines()
            if not (ln.endswith(graph) and ln.split(" ", 1)[0][1:-1] in subjects)]
    path.write_text("\n".join(keep) + "\n", encoding="utf-8")


def gate_group(group_dir: Path) -> dict:
    """Apply the gate to every persona of a freshly built group: unverified questions are removed from
    ``persona.nq`` and the group's ``dataset.nq``, so the builder output (and everything derived from it)
    carries only verified questions. Each persona gets ``qa_gate.json`` (asked, kept, dropped with reasons,
    timeouts). Returns {persona dir name: summary}."""
    group_dir = Path(group_dir)
    out = {}
    for pdir in sorted(group_dir.glob("persona_*")):
        if not (pdir / "persona.nq").is_file():
            continue
        _records, _ann, summary = export_persona(load_persona_dataset(pdir))
        ns = question_namespace(load_persona_dataset(pdir, background=False))
        drop = {str(ns[d["qid"]]) for d in summary["dropped"]}
        for f in (pdir / "persona.nq", group_dir / "dataset.nq"):
            if drop and f.is_file():
                _drop_quads(f, drop)
        (pdir / GATE_REPORT).write_text(json.dumps(summary, indent=1, sort_keys=True))
        out[pdir.name] = summary
    return out


# ---- batch report -------------------------------------------------------------------------------

def report(persona_files: list[Path], regold: bool = False, only: set[str] | None = None) -> dict:
    per_domain: dict[str, dict] = defaultdict(lambda: {"asked": 0, "kept": 0, "both_empty": 0})
    per_template: dict[str, dict] = defaultdict(lambda: {"asked": 0, "kept": 0})
    dropped_all, timeouts, kinds = [], [], defaultdict(int)
    for f in persona_files:
        ds = load_persona_dataset(Path(f))  # with the group background graph, as in the release gate
        qs = [q for q in question_dicts(ds, regold) if only is None or q["template_id"] in only]
        for v in verify_questions(qs, ds):
            dom, tpl = v["domain"], v["template_id"]
            for d, key in ((per_domain, dom), (per_template, tpl)):
                d[key]["asked"] += 1
                d[key]["kept"] += v["verified"]
            if v["verified"]:
                kinds[v["result_kind"]] += 1
                continue
            per_domain[dom]["both_empty"] += v["result_kind"] == "both_empty"
            rec = {"persona": str(f), "qid": v["qid"], "template_id": tpl, "nl": v["nl"], "domain": dom,
                   "reason": v["reason"], "gold_rows": v["gold_rows"], "alt_rows": v["alt_rows"]}
            dropped_all.append(rec)
            if v["timed_out"]:
                timeouts.append({"persona": str(f), "qid": v["qid"], "reason": v["reason"]})
    asked = sum(v["asked"] for v in per_domain.values())
    kept = sum(v["kept"] for v in per_domain.values())
    return {"n_asked": asked, "n_kept": kept, "agreement": kept / asked if asked else None,
            "n_timeouts": len(timeouts), "timeouts": timeouts,
            "n_both_empty_dropped": sum(v["both_empty"] for v in per_domain.values()),
            "agreed_by_kind": dict(kinds),
            "per_domain": dict(per_domain), "per_template": dict(per_template), "dropped": dropped_all}


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--gate-group", type=Path, help="apply the gate to a built group dir in place and exit")
    ap.add_argument("--personas", nargs="+", type=Path)
    ap.add_argument("--regold", action="store_true")
    ap.add_argument("--only", help="comma-separated template ids to check, e.g. t30,t31")
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    if a.gate_group:
        res = gate_group(a.gate_group)
        print(" ".join(f"{k}: kept {v['kept']}/{v['asked']}" for k, v in res.items()))
        return
    if not a.personas:
        ap.error("--personas is required")
    res = report(a.personas, a.regold, set(a.only.split(",")) if a.only else None)
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(json.dumps(res, indent=1))
    print(f"verified {res['n_kept']}/{res['n_asked']}; timeouts {res['n_timeouts']}; "
          f"both-empty dropped {res['n_both_empty_dropped']}")
    for d, v in sorted(res["per_domain"].items()):
        print(f"  {d:14s} {v['kept']}/{v['asked']}  both_empty dropped {v['both_empty']}")
    for t in res["timeouts"]:
        print(f"  TIMEOUT {t['persona']} {t['qid']}")


if __name__ == "__main__":
    main()
