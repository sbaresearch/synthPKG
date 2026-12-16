"""Generate the ontology figure (Graphviz DOT + TikZ + PDF) from ontology/synthpkg.ttl.

Selection (design call): one central class per domain, the reused-vocabulary parents
that illustrate the alignment pattern, and the key object properties between them.
Every drawn edge is verified against the TTL (``verify``); the script fails fast if not.
Named-graph membership (the fill colour) is derived from Core instance data, not set by hand.

Usage: python scripts/gen_ontology_diagram.py [--out docs/diagrams] [--pdf PATH]
The PDF is built from the TikZ source with tectonic or pdflatex when available.
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

import json

from rdflib import BNode, Dataset, Graph, Namespace, RDF, RDFS, OWL, URIRef
from rdflib.collection import Collection

ROOT = Path(__file__).resolve().parents[1]
TTL = ROOT / "ontology" / "synthpkg.ttl"
LLMP_TTL = ROOT / "ontology" / "external" / "llmp" / "llmp-ontology.ttl"

# id -> (label, x, y) in grid units. Colour (named-graph membership) is NOT set here:
# it is derived from the data (see membership()).
NODES = {
    "schema:Trip": ("schema:Trip", 1.2, 0),
    "schema:Order": ("schema:Order", 0, 0),
    "foaf:Person": ("foaf:Person", 2.4, 0),
    "bio:Event": ("bio:Event", 3.6, 0),
    "synthpkg:Transaction": ("Transaction", 0, 1.1),
    "synthpkg:Trip": ("Trip", 1.2, 1.1),
    "synthpkg:HousingPhase": ("HousingPhase", 3.6, 1.1),
    "fhir:Medication": ("fhir:Medication", 0, 2.2),
    "fhir:MedicationKnowledge": ("fhir:MedicationKnowledge", 0, 3.3),
    "schema:LodgingReservation": ("schema:LodgingReservation", 1.2, 2.2),
    "inst:persona": ("persona (instance)", 2.4, 2.2),
    "llmp:LLMPersona": ("llmp:LLMPersona", 2.4, 3.3),
    "llmp:PreferenceStatement": ("llmp:PreferenceStatement", 4.9, 2.2),
    "fhir:Condition": ("fhir:Condition", 1.3, 3.3),
    "skos:Concept": ("skos:Concept (condition)", 0, 4.4),
    "synthpkg:BenchmarkQuestion": ("BenchmarkQuestion", 3.6, 3.3),
    "prov:Entity": ("prov:Entity", 4.75, 3.38),
}
# class whose rdf:type is probed in the data (Persona instances are emitted as foaf:Person)
PROBE = {"inst:persona": "foaf:Person"}
GRAPH_ORDER = ["observed_pkg", "private_truth", "background_kg", "benchmark_annotations"]
CORE = ROOT / "collections" / "synthpkg-60"
BACKGROUND = ROOT / "ontology" / "background_kg.ttl"
SNAPSHOT = ROOT / "docs" / "diagrams" / "graph_membership.json"
N_PERSONAS = 4  # persona_001 of every k-th Core group


def _has_instances(g, cls_uri) -> bool:
    return (None, RDF.type, cls_uri) in g


def membership(core_dir: Path = CORE, background: Path = BACKGROUND, n: int = N_PERSONAS) -> dict:
    """node -> sorted list of named graphs whose data has rdf:type instances of the class.

    Reads persona.nq (all graphs) of a few SynthPKG-60 personas plus the shared background_kg.ttl.
    """
    files = sorted(core_dir.glob("*/persona_001/persona.nq"))
    if not files:
        raise FileNotFoundError(f"no persona.nq under {core_dir}")
    step = max(1, len(files) // n)
    files = files[::step][:n]
    onto = Graph(); onto.parse(TTL)
    probes = {cid: expand(onto, PROBE.get(cid, cid)) for cid in NODES
              if cid.startswith(("synthpkg:", "fhir:", "inst:", "skos:"))}
    out = {cid: set() for cid in probes}
    for f in files:
        ds = Dataset(); ds.parse(f, format="nquads")
        for ctx in ds.graphs():
            gname = str(ctx.identifier).rsplit("/", 1)[-1]
            for cid, u in probes.items():
                if _has_instances(ctx, u):
                    out[cid].add(gname)
    bg = Graph(); bg.parse(background)
    for cid, u in probes.items():
        if _has_instances(bg, u):
            out[cid].add("background_kg")
    return {k: sorted(v, key=GRAPH_ORDER.index) for k, v in out.items()}


def load_membership() -> dict:
    """Data-derived membership; refresh the snapshot when Core is present, else use it."""
    if any(CORE.glob("*/persona_001/persona.nq")):
        m = membership()
        SNAPSHOT.write_text(json.dumps(m, indent=1, sort_keys=True) + "\n")
        return m
    m = json.loads(SNAPSHOT.read_text())
    if "synthpkg:Persona" in m:  # snapshot written before the persona node became an instance
        m["inst:persona"] = m.pop("synthpkg:Persona")
    return m


# (child, parent): rdfs:subClassOf
SUBCLASS = [
    ("synthpkg:Trip", "schema:Trip"), ("synthpkg:Transaction", "schema:Order"),
    ("synthpkg:HousingPhase", "bio:Event"),
    ("synthpkg:BenchmarkQuestion", "prov:Entity"),
]
# rdf:type edges from the persona instance (verified against Mini data)
TYPES = [("inst:persona", "foaf:Person"), ("inst:persona", "llmp:LLMPersona")]
# (src, property, dst); LLMP properties are reused directly, not through a synthpkg twin
PROPS = [
    ("inst:persona", "synthpkg:hasTransaction", "synthpkg:Transaction"),
    ("inst:persona", "synthpkg:hasTrip", "synthpkg:Trip"),
    ("synthpkg:Trip", "synthpkg:hasBooking", "schema:LodgingReservation"),
    ("inst:persona", "llmp:hasResidenceEvent", "synthpkg:HousingPhase"),
    ("inst:persona", "llmp:hasInterest", "llmp:PreferenceStatement"),
    ("inst:persona", "synthpkg:hasCondition", "fhir:Condition"),
    ("fhir:Medication", "synthpkg:medicationConcept", "fhir:MedicationKnowledge"),
    ("fhir:MedicationKnowledge", "synthpkg:indicatesCondition", "skos:Concept"),
    ("synthpkg:Transaction", "synthpkg:refillsFor", "fhir:Medication"),
    ("synthpkg:BenchmarkQuestion", "synthpkg:forPersona", "inst:persona"),
]
COLORS = {  # graph -> (fill hex, label)
    "observed_pkg": ("CFE3F5", "observed\\_pkg"),
    "private_truth": ("F6D2CF", "private\\_truth"),
    "background_kg": ("D3EBCF", "background\\_kg"),
    "benchmark_annotations": ("F8EBB8", "benchmark\\_annotations"),
}
# extra placement of an edge label whose edge is shorter than the label: above the boxes it joins
LABEL_PLACE = {"synthpkg:indicatesCondition": ",above=3.4mm"}


def load_graph() -> Graph:
    """The ontology plus the LLMP ontology, so reused LLMP properties can be checked too."""
    g = Graph()
    g.parse(TTL)
    g.parse(LLMP_TTL)
    return g


def prefixes(g: Graph):
    g.bind("synthpkg", "https://w3id.org/synthpkg/")
    return {p: str(n) for p, n in g.namespaces()}


def expand(g: Graph, curie: str) -> URIRef:
    pre, local = curie.split(":", 1)
    ns = dict(g.namespaces())
    if pre not in ns:
        sys.exit(f"prefix {pre!r} not declared in the TTL (for {curie})")
    return URIRef(str(ns[pre]) + local)


def _supers(g, c):
    seen, todo = {c}, [c]
    while todo:
        for p in g.objects(todo.pop(), RDFS.subClassOf):
            if isinstance(p, URIRef) and p not in seen:
                seen.add(p); todo.append(p)
    return seen


def _members(g, node):
    """URIRefs named by a class expression (a class or owl:unionOf)."""
    if isinstance(node, BNode):
        u = g.value(node, OWL.unionOf)
        return set(Collection(g, u)) if u else set()
    return {node}


INST_TYPES = {"inst:persona": ["foaf:Person", "llmp:LLMPersona"]}


def _declared(g, prop: URIRef, link) -> set:
    """Domain or range classes of ``prop`` and of its super-properties."""
    return set().union(*[_members(g, x) for sp in g.transitive_objects(prop, RDFS.subPropertyOf)
                         for x in g.objects(sp, link)] or [set()])


def _sup_any(g, cid):
    if cid in INST_TYPES:
        out = set()
        for t in INST_TYPES[cid]:
            out |= _supers(g, expand(g, t))
        return out
    return _supers(g, expand(g, cid))


def verify(g: Graph) -> list[str]:
    """Return a list of errors: drawn edges that are not asserted in the TTL."""
    errs = []
    for cid in NODES:
        if cid.startswith("synthpkg:") and (expand(g, cid), RDF.type, OWL.Class) not in g:
            errs.append(f"class {cid} not declared owl:Class")
    for c, p in SUBCLASS:
        if (expand(g, c), RDFS.subClassOf, expand(g, p)) not in g:
            errs.append(f"missing subClassOf: {c} -> {p}")
    for s, prop, d in PROPS:
        pu = expand(g, prop)
        if (pu, RDF.type, OWL.ObjectProperty) not in g:
            errs.append(f"{prop} is not an owl:ObjectProperty")
        doms, rngs = _declared(g, pu, RDFS.domain), _declared(g, pu, RDFS.range)
        if not doms & _sup_any(g, s):
            errs.append(f"{prop}: domain {sorted(doms)} does not cover {s}")
        if not rngs & _sup_any(g, d):
            errs.append(f"{prop}: range {sorted(rngs)} does not cover {d}")
    return errs


def short(curie):  # label for a property
    return curie.split(":", 1)[1] if curie.startswith("synthpkg:") else curie


def to_dot(mem: dict) -> str:
    L = ["digraph privpkg {", "  rankdir=TB; node [shape=box,style=\"rounded,filled\",fontsize=10];"]
    for cid, (lab, *_) in NODES.items():
        gs = mem.get(cid, [])
        fill = "#" + COLORS[gs[0]][0] if len(gs) == 1 else ("lightgrey" if gs else "white")
        L.append(f'  "{cid}" [label="{lab}", fillcolor="{fill}", tooltip="{",".join(gs)}"];')
    for c, p in SUBCLASS:
        L.append(f'  "{c}" -> "{p}" [label="subClassOf"];')
    for s, prop, d in PROPS:
        L.append(f'  "{s}" -> "{d}" [label="{short(prop)}"];')
    L.append("}")
    return "\n".join(L) + "\n"


def tex(s):
    return s.replace("_", "\\_")


def _rgb(hexc):
    """Name of the colour defined in the preamble for this hex value."""
    return "c" + hexc


def _style(gs):
    """TikZ style for a node given its named-graph membership (stripes when several)."""
    if not gs:
        return "ext"
    if len(gs) == 1:
        return f"cls,fill={_rgb(COLORS[gs[0]][0])}"
    k = len(gs)
    strips = "".join(
        f"\\fill[{_rgb(COLORS[g][0])}] ($(path picture bounding box.south west)!{i / k:.3f}!(path picture bounding box.south east)$) "
        f"rectangle ($(path picture bounding box.north west)!{(i + 1) / k:.3f}!(path picture bounding box.north east)$);"
        for i, g in enumerate(gs))
    return f"cls,path picture={{{strips}}}"


def to_tikz(mem: dict) -> str:
    X, Y = 2.3, 1.3  # cm per grid unit
    n = lambda c: c.replace(":", "_")
    o = [r"\documentclass[tikz,border=2pt]{standalone}", r"\usepackage[T1]{fontenc}",
         r"\usepackage{newtxtext}", r"\usetikzlibrary{arrows.meta,positioning,calc}",
         *[f"\\definecolor{{{_rgb(h)}}}{{HTML}}{{{h}}}" for h, _ in COLORS.values()],
         r"\begin{document}", r"\begin{tikzpicture}[font=\footnotesize,",
         r"  cls/.style={draw,rounded corners=2pt,align=center,inner sep=2pt,minimum height=6mm,minimum width=17mm},",
         r"  ext/.style={cls,dashed,draw=black!55,fill=white},",
         r"  pill/.style={font=\fontsize{7.5}{8.5}\selectfont\itshape,inner sep=1pt,fill=white},",
                r"  sub/.style={-{Triangle[open,length=2mm,width=1.8mm]},thick},",
         r"  prop/.style={-{Latex[length=1.6mm]},thick,draw=black!75},",
                r"  typ/.style={-{Latex[length=1.6mm]},thick,dotted,draw=black!75}]"]
    for cid, (lab, x, y) in NODES.items():
        text = r"\textbf{" + tex(lab) + "}" if cid.startswith("synthpkg:") else (r"\textit{" + tex(lab) + "}" if cid.startswith("inst:") else tex(lab))
        st = _style(mem.get(cid, [])) + (",rounded corners=0pt" if cid.startswith("inst:") else "")
        o.append(f"\\node[{st}] ({n(cid)}) at ({x*X:.2f},{-y*Y:.2f}) {{{text}}};")
    for c, p in SUBCLASS:
        o.append(f"\\draw[sub] ({n(c)}) -- ({n(p)});")
    for c, p in TYPES:
        o.append(f"\\draw[typ] ({n(c)}) -- node[pill,pos=0.5]{{rdf:type}} ({n(p)});")
    pos = {"synthpkg:hasCondition": 0.62, "synthpkg:hasTransaction": 0.88, "synthpkg:hasBooking": 0.68, "synthpkg:hasTrip": 0.3, "synthpkg:refillsFor": 0.5, "synthpkg:forPersona": 0.5}
    for s, prop, d in PROPS:
        extra = LABEL_PLACE.get(prop, "")
        o.append(f"\\draw[prop] ({n(s)}) -- node[pill,pos={pos.get(prop, 0.5)}{extra}]{{{tex(short(prop))}}} ({n(d)});")
    # legend: two rows under the figure
    ly = -3.3 * Y - 0.95
    ents = [(g, COLORS[g][1]) for g in GRAPH_ORDER if any(g in v for v in mem.values())]
    o.append(f"\\node[anchor=west,font=\\fontsize{{7.5}}{{8.5}}\\selectfont\\bfseries] at (-0.9,{ly:.2f}) {{Fill = named graph:}};")
    x = 2.1
    for g, lab in ents:
        o.append(f"\\node[draw,minimum width=4mm,minimum height=3mm,fill={_rgb(COLORS[g][0])}] at ({x:.2f},{ly:.2f}) {{}};")
        o.append(f"\\node[anchor=west,font=\\fontsize{{7.5}}{{8.5}}\\selectfont] at ({x+0.25:.2f},{ly:.2f}) {{{lab}}};")
        x += 0.45 + 0.17 * len(lab.replace("\\", ""))
    o.append(f"\\node[draw,minimum width=4mm,minimum height=3mm,path picture={{\\fill[{_rgb(COLORS['observed_pkg'][0])}] (path picture bounding box.south west) rectangle (path picture bounding box.center |- path picture bounding box.north); \\fill[{_rgb(COLORS['private_truth'][0])}] (path picture bounding box.center |- path picture bounding box.south) rectangle (path picture bounding box.north east);}}] at ({x:.2f},{ly:.2f}) {{}};")
    o.append(f"\\node[anchor=west,font=\\fontsize{{7.5}}{{8.5}}\\selectfont] at ({x+0.25:.2f},{ly:.2f}) {{several graphs}};")
    ly2 = ly - 0.5
    x = -0.9
    items = [("sub", "rdfs:subClassOf"), ("prop", "object property"), ("typ", "rdf:type")]
    for st, lab in items:
        o.append(f"\\draw[{st}] ({x:.2f},{ly2:.2f}) -- ({x+0.6:.2f},{ly2:.2f}); \\node[anchor=west,font=\\fontsize{{7.5}}{{8.5}}\\selectfont] at ({x+0.7:.2f},{ly2:.2f}) {{{lab}}};")
        x += 2.75
    o.append(f"\\node[ext,minimum width=4mm,minimum height=3mm] at ({x+0.2:.2f},{ly2:.2f}) {{}};")
    o.append(f"\\node[anchor=west,font=\\fontsize{{7.5}}{{8.5}}\\selectfont] at ({x+0.5:.2f},{ly2:.2f}) {{reused term}};")
    o += [r"\end{tikzpicture}", r"\end{document}"]
    return "\n".join(o) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "docs" / "diagrams"))
    ap.add_argument("--pdf", help="also copy the PDF here (e.g. paper figures/fig_ontology.pdf)")
    a = ap.parse_args()
    g = load_graph()
    errs = verify(g)
    if errs:
        sys.exit("edges not asserted in the ontology:\n  " + "\n  ".join(errs))
    mem = load_membership()
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    (out / "ontology.dot").write_text(to_dot(mem))
    (out / "ontology.tex").write_text(to_tikz(mem))
    for tool, cmd in (("tectonic", ["tectonic", "ontology.tex"]), ("pdflatex", ["pdflatex", "-interaction=batchmode", "ontology.tex"])):
        if shutil.which(tool):
            subprocess.run(cmd, cwd=out, check=True, timeout=300, capture_output=True)
            break
    else:
        sys.exit("no LaTeX engine found; ontology.tex written but no PDF")
    for ext in ("aux", "log"):
        (out / f"ontology.{ext}").unlink(missing_ok=True)
    if a.pdf:
        shutil.copy(out / "ontology.pdf", a.pdf)
    print("ok:", len(NODES), "nodes,", len(SUBCLASS) + len(PROPS), "edges;", mem)


if __name__ == "__main__":
    main()
