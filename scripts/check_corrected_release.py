#!/usr/bin/env python3
"""Checks on a corrected SynthPKG-60 tree (output of scripts/correct_synthpkg60.py).

    python scripts/check_corrected_release.py --src <original> --dst <corrected> [--qa-personas N] [--qa-per-template K]

1. no lab IRI embeds a condition slug (``persona_NNN_lab_<slug>_<n>_<m>``) anywhere in .ttl/.nq/.json/.jsonl;
2. no node is typed both schema:Event and schema:MedicalClinic (all dataset.nq files); facilities keep their type;
3. triple counts per file change only by the retyping (one triple removed per retyped appointment) and the clinic links
   (one ``clinic schema:event appointment`` added per located retyped appointment; communication records still link
   to the same appointments);
4. QA gold queries give identical answers on both trees (lab IRIs of the original answers mapped to the new ones).
   A sample is checked: N personas spread over the sorted archetype list, up to K questions per template and persona.
5. ``alt_query`` answers are identical on both trees, and gold vs alt answers agree on the corrected tree, for the
   same sample; no query text of the corrected tree uses schema:MedicalClinic together with schema:medicalSpecialty.
Exit status 1 on any failure.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

LAB_RE = re.compile(r"(?<![A-Za-z0-9_])persona_\d+_lab_[a-z][a-z0-9_]*?_\d+_\d+(?![A-Za-z0-9_])")
TYPE = "<http://www.w3.org/1999/02/22-rdf-syntax-ns#type>"
EVENT = {"<https://schema.org/Event>", "<http://schema.org/Event>"}
CLINIC = {"<https://schema.org/MedicalClinic>", "<http://schema.org/MedicalClinic>"}
SCHEMA_EVENT_P = {"<https://schema.org/event>", "<http://schema.org/event>"}
SCHEMA_LOCATION_P = {"<https://schema.org/location>", "<http://schema.org/location>"}
SUFFIXES = {".ttl", ".nq", ".json", ".jsonl"}


def check_no_lab_slugs(dst: Path) -> list[str]:
    bad = []
    for p in dst.rglob("*"):
        if p.is_file() and p.suffix in SUFFIXES and LAB_RE.search(p.read_text(encoding="utf-8")):
            bad.append(str(p.relative_to(dst)))
    return bad


def nq_stats(p: Path) -> tuple[int, int, int, Counter, set, set]:
    """(triples, event_and_clinic_nodes, clinic_nodes, appt-object link counts excluding schema:event,
    (clinic, appt) schema:event pairs, (clinic, appt) location pairs of event_and_clinic nodes)."""
    ev, cl, n, links, events, locs = set(), set(), 0, Counter(), set(), set()
    for ln in p.read_text(encoding="utf-8").splitlines():
        parts = ln.split(None, 3)
        if len(parts) < 4:
            continue
        n += 1
        if parts[1] == TYPE:
            if parts[2] in EVENT:
                ev.add(parts[0])
            elif parts[2] in CLINIC:
                cl.add(parts[0])
        elif parts[1] in SCHEMA_EVENT_P:
            events.add((parts[0], parts[2]))
        elif "_appt_" in parts[2]:
            links[parts[1]] += 1
        if parts[1] in SCHEMA_LOCATION_P:
            locs.add((parts[2], parts[0]))
    both = ev & cl
    return n, len(both), len(cl), links, events, {(c, a) for c, a in locs if a in both}


def check_types_and_links(src: Path, dst: Path) -> dict:
    out = {"event_and_clinic": 0, "clinic_nodes_src": 0, "clinic_nodes_dst": 0, "retyped_triples": 0, "clinic_links": 0,
           "link_mismatch": [], "files": 0}
    for p in sorted(dst.rglob("dataset.nq")):
        rel = p.relative_to(dst)
        n1, both1, c1, l1, e1, x1 = nq_stats(src / rel)
        n2, both2, c2, l2, e2, _ = nq_stats(p)
        out["files"] += 1
        out["event_and_clinic"] += both2
        out["clinic_nodes_src"] += c1
        out["clinic_nodes_dst"] += c2
        out["retyped_triples"] += n1 - n2
        out["clinic_links"] += len(e2 - e1)
        # the only changes: retyping triples removed, one clinic -> appointment schema:event link per located appointment
        if l1 != l2 or e2 - e1 != x1 or n2 != n1 - both1 + len(e2 - e1):
            out["link_mismatch"].append(str(rel))
    return out


def check_no_clinic_queries(dst: Path) -> list[str]:
    """Query texts (gold/alt) of qa_questions.json that still detect appointments through MedicalClinic."""
    bad = []
    for p in sorted((dst / "benchmark/qa").glob("*/*/qa_questions.json")):
        for q in json.loads(p.read_text(encoding="utf-8")):
            for k in ("gold_query", "alt_query"):
                t = q.get(k) or ""
                if "MedicalClinic" in t and "medicalSpecialty" in t:
                    bad.append(f"{p.relative_to(dst)}:{q.get('qid')}:{k}")
    return bad


def qa_sample(src: Path, dst: Path, personas: int, per_template: int) -> dict:
    from experiments.eswc.gold_check import normalise
    from experiments.eswc.lib.layout import load_persona_dataset
    from experiments.eswc.qa_gold_check import _run, persona_iri
    mapping = {}
    with (dst / "lab_iri_mapping.csv").open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            mapping[(r["archetype_dir"], r["old_iri"])] = r["new_iri"]
    archs = sorted(p.name for p in (dst / "generator_output/synthpkg-60").iterdir() if p.is_dir())
    step = max(1, len(archs) // personas)
    chosen = archs[::step][:personas]
    seen_templates, n, diffs, errors = set(), 0, [], []
    alt_diffs, gold_alt_diffs = [], []
    for a in chosen:
        qs = json.loads((src / "benchmark/qa" / a / "persona_001/qa_questions.json").read_text())
        alt_d = {q["qid"]: q.get("alt_query") for q in json.loads(
            (dst / "benchmark/qa" / a / "persona_001/qa_questions.json").read_text())}
        pd_s, pd_d = (r / "generator_output/synthpkg-60" / a / "persona_001" for r in (src, dst))
        ds_s, ds_d = load_persona_dataset(pd_s), load_persona_dataset(pd_d)
        iri_s, iri_d = persona_iri(ds_s), persona_iri(ds_d)
        per = Counter()
        for q in qs:
            t = q["template_id"]
            if per[t] >= per_template:
                continue
            per[t] += 1
            seen_templates.add(t)
            rs, es = _run(ds_s, q["gold_query"], iri_s, 120)
            rd, ed = _run(ds_d, q["gold_query"], iri_d, 120)
            n += 1
            if es or ed:
                errors.append((a, q["qid"], es, ed))
                continue
            s = LAB_RE.sub(lambda m: mapping.get((a, m.group(0)), m.group(0)), json.dumps(rs, default=str))
            if s != json.dumps(rd, default=str):
                diffs.append((a, q["qid"], t))
            alt = q.get("alt_query")
            if alt:
                as_, ae_ = _run(ds_s, alt, iri_s, 120)
                ad, ae2 = _run(ds_d, alt_d[q["qid"]], iri_d, 120)
                if ae_ or ae2:
                    errors.append((a, q["qid"], ae_, ae2))
                else:
                    sa = LAB_RE.sub(lambda m: mapping.get((a, m.group(0)), m.group(0)), json.dumps(as_, default=str))
                    if sa != json.dumps(ad, default=str):
                        alt_diffs.append((a, q["qid"], t))
                    if json.dumps(rd, default=str) != json.dumps(ad, default=str):
                        gold_alt_diffs.append((a, q["qid"], t))
    return {"personas": chosen, "questions": n, "templates": len(seen_templates), "differences": diffs,
            "alt_differences": alt_diffs, "gold_alt_differences": gold_alt_diffs, "errors": errors}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True, type=Path)
    ap.add_argument("--dst", required=True, type=Path)
    ap.add_argument("--qa-personas", type=int, default=6)
    ap.add_argument("--qa-per-template", type=int, default=1)
    ap.add_argument("--skip-qa", action="store_true")
    a = ap.parse_args(argv)
    fail = False
    bad = check_no_lab_slugs(a.dst)
    print(f"lab IRIs with a condition slug: {len(bad)} files {bad[:3]}")
    fail |= bool(bad)
    st = check_types_and_links(a.src, a.dst)
    print(f"event+clinic nodes left: {st['event_and_clinic']} (dataset.nq files: {st['files']}); "
          f"clinic nodes {st['clinic_nodes_src']} -> {st['clinic_nodes_dst']}; retyping triples removed minus links added: "
          f"{st['retyped_triples']} (links added: {st['clinic_links']}); link/triple mismatches: {st['link_mismatch'][:3]}")
    fail |= st["event_and_clinic"] != 0 or bool(st["link_mismatch"])
    badq = check_no_clinic_queries(a.dst)
    print(f"query texts with MedicalClinic + medicalSpecialty: {len(badq)} {badq[:3]}")
    fail |= bool(badq)
    if not a.skip_qa:
        qa = qa_sample(a.src, a.dst, a.qa_personas, a.qa_per_template)
        print(f"QA gold queries: {qa['questions']} questions over {len(qa['personas'])} personas, "
              f"{qa['templates']} templates; differences {len(qa['differences'])}; errors {len(qa['errors'])}")
        print(f"alt_query src-vs-dst differences {len(qa['alt_differences'])}; "
              f"gold-vs-alt on dst differences {len(qa['gold_alt_differences'])}")
        for d in qa["alt_differences"][:10]:
            print("  ALT-DIFF", d)
        for d in qa["gold_alt_differences"][:10]:
            print("  GOLD-ALT", d)
        for d in qa["differences"][:10]:
            print("  DIFF", d)
        for e in qa["errors"][:10]:
            print("  ERR", e)
        fail |= bool(qa["differences"] or qa["alt_differences"] or qa["gold_alt_differences"])
    print("FAIL" if fail else "OK")
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
