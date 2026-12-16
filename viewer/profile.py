"""Profile card and domain hubs of one persona (GET /profile)."""
from __future__ import annotations

import re
from pathlib import Path

from rdflib import FOAF, RDF, Graph, Literal, Namespace

from privpkg.namespaces import LLMP
from privpkg.portrait import MIME, PORTRAIT_FILES
from privpkg.provenance import DOMAINS
from viewer.graph import GraphStore, _local

SCHEMA = Namespace("https://schema.org/")
PRIVPKG = Namespace("https://w3id.org/synthpkg/")
HUB_LABELS: tuple[str, ...] = DOMAINS + ("cross_domain",)


def _str(g: Graph, s, p) -> str | None:
    v = g.value(s, p)
    return None if v is None else str(v)


def _gender(iri: str | None) -> str | None:
    """LLMP gender concept IRI -> lower-cased local name (man / woman)."""
    return None if iri is None else _local(iri).lower()


PERSONA_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")   # run ids persona_NNN and collection ids <LOC>_<archetype>


def portrait_path(out_dir: Path | None, pid: str, base_dir: Path | None = None) -> Path | None:
    """The persona's portrait file (svg first, then png), confined to its own directory; None if absent/invalid.
    ``base_dir`` is the persona's folder when it is not ``out_dir/pid`` (collection layout)."""
    if (out_dir is None and base_dir is None) or not PERSONA_ID.fullmatch(pid):
        return None
    base = (base_dir if base_dir is not None else out_dir / pid).resolve()
    for name in PORTRAIT_FILES.values():
        path = (base / name).resolve()
        if path.parent == base and path.is_file():
            return path
    return None


def profile(store: GraphStore, pid: str, sources: list[str] | None = None) -> dict:
    iri = store._iri(pid)
    obs, priv = store.graphs["observed"], store.graphs["private"]

    def fact(p):
        return _str(obs, iri, p) or _str(priv, iri, p)

    city = obs.value(iri, LLMP.hasHomeLocation)
    private_home = priv.value(iri, LLMP.hasHomeLocation)
    home = None
    if city is not None or private_home is not None:
        src, node = (obs, city) if city is not None else (priv, private_home)
        home = {"city": _str(src, node, SCHEMA.addressLocality), "country": _str(src, node, SCHEMA.addressCountry),
                "private_address": private_home is not None
                and priv.value(private_home, SCHEMA.streetAddress) is not None}
    has_img = (iri, FOAF.img, None) in obs or (iri, FOAF.img, None) in priv
    portrait = f"/portrait/{pid}" if has_img and portrait_path(store.out_dir, pid, store.paths.portrait_dir) is not None else None
    seen = set(obs.predicates(iri))
    private_fields = sorted({_local(str(p)) for p in priv.predicates(iri) if p != RDF.type and p not in seen})
    counts = store.persona_domain_counts(pid)
    out = {
        "id": pid, "iri": str(iri), "name": store._label(iri) or pid,
        "sex": _gender(fact(LLMP.hasGender)), "archetype": fact(PRIVPKG.archetype), "birth": fact(SCHEMA.birthDate),
        "home": home, "portrait": portrait, "private_fields": private_fields,
        "hubs": [{"domain": d, "triples": counts[d]} for d in HUB_LABELS if counts.get(d)],
    }
    if sources is None or "private" in sources:
        if home is not None and private_home is not None and priv.value(private_home, SCHEMA.streetAddress) is not None:
            home["address"] = {"street": _str(priv, private_home, SCHEMA.streetAddress),
                               "postal_code": _str(priv, private_home, SCHEMA.postalCode),
                               "locality": _str(priv, private_home, SCHEMA.addressLocality)}
        out["private_values"] = _private_values(store, priv, iri, private_fields)
    return out


def _private_values(store: GraphStore, priv: Graph, iri, private_fields: list[str]) -> list[dict]:
    """One row per object of each private-only predicate, ordered by predicate then label."""
    rows = []
    for p in set(priv.predicates(iri)):
        if _local(str(p)) not in private_fields:
            continue
        for o in priv.objects(iri, p):
            if isinstance(o, Literal):
                rows.append({"predicate": _local(str(p)), "label": str(o), "id": None})
            else:
                rows.append({"predicate": _local(str(p)), "label": store._label(o) or _local(str(o)), "id": str(o)})
    return sorted(rows, key=lambda r: (r["predicate"], r["label"]))
