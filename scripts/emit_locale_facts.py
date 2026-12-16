"""Publish each locale's *world facts* as RDF.

The locale YAMLs mix two kinds of content. Statutory holidays, cities,
employers, political parties and utility providers are assertions about a
country; probabilities, salary bands, name pools and per-archetype weights are
sampling parameters. Only the first kind is published here --- the same test
that moved medication/condition knowledge into background_kg.ttl.

Party vote shares are deliberately NOT emitted: in the YAML they are sampling
weights, and publishing them as RDF would assert an election result the
generator never claims to model.

    python scripts/emit_locale_facts.py            # all configured locales
    python scripts/emit_locale_facts.py --check    # verify files match the YAML
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import yaml
from rdflib import Graph, Literal, Namespace, RDF, RDFS, URIRef, XSD

REPO = Path(__file__).resolve().parent.parent
LOCALE_DIR = REPO / "privpkg" / "config" / "locales"
OUT_DIR = REPO / "ontology" / "locales"

PKGC = Namespace("https://w3id.org/synthpkg/config/")
SCHEMA = Namespace("https://schema.org/")
LOC = Namespace("https://w3id.org/synthpkg/locale/")


def _iri(*parts: str) -> URIRef:
    slug = "_".join("".join(c if c.isalnum() else "-" for c in p) for p in parts)
    return LOC[slug]


def build(cc: str, data: dict) -> Graph:
    g = Graph()
    for pfx, ns in (("pkgc", PKGC), ("schema", SCHEMA), ("loc", LOC)):
        g.bind(pfx, ns)

    locale = _iri(cc)
    g.add((locale, RDF.type, PKGC.Locale))
    g.add((locale, PKGC.countryCode, Literal(cc, datatype=XSD.string)))
    g.add((locale, RDFS.label, Literal(f"SynthPKG locale {cc}", lang="en")))
    if data.get("currency"):
        g.add((locale, SCHEMA.currency, Literal(data["currency"], datatype=XSD.string)))

    for city in data.get("cities", []):
        c = _iri(cc, "city", city)
        g.add((c, RDF.type, SCHEMA.City))
        g.add((c, SCHEMA.name, Literal(city)))
        g.add((c, SCHEMA.addressCountry, Literal(cc, datatype=XSD.string)))
        g.add((locale, SCHEMA.containsPlace, c))

    for parent, towns in (data.get("satellite_towns") or {}).items():
        for town in towns:
            t = _iri(cc, "town", town)
            g.add((t, RDF.type, SCHEMA.City))
            g.add((t, SCHEMA.name, Literal(town)))
            g.add((t, SCHEMA.containedInPlace, _iri(cc, "city", parent)))

    for kind, names in (data.get("employers") or {}).items():
        for name in names:
            o = _iri(cc, "org", name)
            g.add((o, RDF.type, SCHEMA.Organization))
            g.add((o, SCHEMA.name, Literal(name)))
            g.add((o, PKGC.employerType, Literal(kind, datatype=XSD.string)))

    for name in data.get("coauthor_orgs", []):
        o = _iri(cc, "org", name)
        g.add((o, RDF.type, SCHEMA.Organization))
        g.add((o, SCHEMA.name, Literal(name)))

    for party in (data.get("political_parties") or {}):
        # Name only. The YAML value is a sampling weight, not an election result.
        p = _iri(cc, "party", party)
        g.add((p, RDF.type, SCHEMA.PoliticalParty))
        g.add((p, SCHEMA.name, Literal(party)))
        g.add((p, SCHEMA.addressCountry, Literal(cc, datatype=XSD.string)))

    for service, provider in (data.get("utility_providers") or {}).items():
        o = _iri(cc, "org", provider)
        g.add((o, RDF.type, SCHEMA.Organization))
        g.add((o, SCHEMA.name, Literal(provider)))
        g.add((o, PKGC.utilityService, Literal(service, datatype=XSD.string)))

    ph = data.get("public_holidays") or {}
    for h in ph.get("fixed", []):
        e = _iri(cc, "holiday", h["name"])
        g.add((e, RDF.type, PKGC.PublicHoliday))
        g.add((e, SCHEMA.name, Literal(h["name"])))
        g.add((e, SCHEMA.addressCountry, Literal(cc, datatype=XSD.string)))
        g.add((e, PKGC.recursOnMonth, Literal(h["month"], datatype=XSD.integer)))
        g.add((e, PKGC.recursOnDay, Literal(h["day"], datatype=XSD.integer)))
    for h in ph.get("easter_relative", []):
        e = _iri(cc, "holiday", h["name"])
        g.add((e, RDF.type, PKGC.PublicHoliday))
        g.add((e, SCHEMA.name, Literal(h["name"])))
        g.add((e, SCHEMA.addressCountry, Literal(cc, datatype=XSD.string)))
        g.add((e, PKGC.easterOffsetDays,
               Literal(h.get("offset", h.get("days", 0)), datatype=XSD.integer)))
    for h in ph.get("nth_weekday", []):
        e = _iri(cc, "holiday", h["name"])
        g.add((e, RDF.type, PKGC.PublicHoliday))
        g.add((e, SCHEMA.name, Literal(h["name"])))
        g.add((e, SCHEMA.addressCountry, Literal(cc, datatype=XSD.string)))
    return g


HEADER = """# World facts for SynthPKG locale {cc}.
#
# Generated from privpkg/config/locales/{lc}.yaml by
# scripts/emit_locale_facts.py -- regenerate rather than editing by hand.
# Only assertions about the world appear here; sampling parameters
# (probabilities, salary bands, name pools) remain in the YAML.

"""


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true",
                    help="exit non-zero if any emitted file is stale")
    args = ap.parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stale = []
    for path in sorted(LOCALE_DIR.glob("*.yaml")):
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        cc = (data.get("country_code") or path.stem).upper()
        g = build(cc, data)
        body = HEADER.format(cc=cc, lc=path.stem) + g.serialize(format="turtle")
        out = OUT_DIR / f"{path.stem}.ttl"
        if args.check:
            if not out.exists() or out.read_text(encoding="utf-8") != body:
                stale.append(out.name)
        else:
            out.write_text(body, encoding="utf-8")
            print(f"  {out.relative_to(REPO)}  {len(g)} triples")
    if args.check:
        if stale:
            print("stale locale files:", ", ".join(stale), file=sys.stderr)
            return 1
        print("all locale fact files current")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
