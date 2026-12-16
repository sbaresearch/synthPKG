"""Hard cases of the E-ER alias view: name variants of one person and homonyms of different people.

The identifier-split (``--no-identity``) graph keeps every contact name verbatim, so exact label matching is
almost perfect there. This module rewrites the *names* of the alias view, deterministically per persona, so that
exact matching both misses (same person, different surface form) and merges wrongly (different people, same or
nearly the same name). It never touches IRIs, so the ER gold (alias IRI with its domain suffix stripped, i.e. the
identity registry) stays correct by construction.

1. Homonyms (applied first). Contact Y is renamed everywhere in the view (its ``foaf:name``, the mention names of
   the records linking one of its aliases, and its full name in every literal):
   ``HOMONYM_PAIRS_PER_KIND`` disjoint pairs (X, Y) of each kind:
   * ``same_name``: Y takes the full name of contact X (father and son, two namesakes);
   * ``similar_name``: Y takes X's first name and X's surname with one vowel changed ("Anna Maier" / "Anna Meier").
   Within the records linking Y, Y's first name alone ("lunch with Georg") is replaced as well.
2. Name variants. For about ``VARIANT_SHARE`` of the aliases that carry a name (the mention names
   ``synthpkg:contactName`` / ``synthpkg:senderName`` of records linking exactly that alias), every such name is
   replaced by one variant of the contact's (possibly renamed) name: nickname, initial, surname first,
   transliteration, typo, or a changed (married or maiden) surname taken from another contact of the persona. Event titles keep
   the registry form, as a calendar entry typed by the persona would.

``apply_hard_cases(g, seed)`` edits ``g`` in place and returns a JSON-able report (written as ``hard_cases.json``
next to the ER gold). Same graph and seed, same output.
"""
from __future__ import annotations

import random
import re
import unicodedata

from rdflib import RDF, Graph, Literal, URIRef

from privpkg.projections.state import IDENTITY_ALIAS_SUFFIX

FOAF_PERSON = URIRef("http://xmlns.com/foaf/0.1/Person")
FOAF_NAME = URIRef("http://xmlns.com/foaf/0.1/name")
LLMP_PERSONA = URIRef("https://w3id.org/llm-persona#LLMPersona")
MENTION_NAME_PREDS = (URIRef("https://w3id.org/synthpkg/contactName"),
                      URIRef("https://w3id.org/synthpkg/senderName"))
SUFFIXES = tuple(IDENTITY_ALIAS_SUFFIX.values())
VARIANT_SHARE = 0.5
HOMONYM_KINDS = ("same_name", "similar_name")
HOMONYM_PAIRS_PER_KIND = 2
NICKNAMES = {
    "alexander": "Alex", "alexandra": "Alex", "andreas": "Andi", "anna": "Anni", "benjamin": "Ben",
    "christian": "Chris", "christina": "Tina", "christopher": "Chris", "daniel": "Dani", "daniela": "Dani",
    "elisabeth": "Lisa", "elizabeth": "Liz", "florian": "Flo", "franziska": "Franzi", "gabriele": "Gabi",
    "johannes": "Hannes", "johanna": "Hanna", "jonathan": "Jon", "josephine": "Josie", "katharina": "Kathi",
    "katherine": "Kate", "konstantin": "Konni", "leonard": "Leo", "leonhard": "Leo", "lukas": "Luki",
    "magdalena": "Leni", "margaret": "Maggie", "matthew": "Matt", "matthias": "Matze", "maximilian": "Max",
    "michael": "Mike", "nicholas": "Nick", "nikolaus": "Niki", "patrick": "Paddy", "rebecca": "Becky",
    "robert": "Bob", "samuel": "Sam", "sebastian": "Basti", "stefanie": "Steffi", "stephanie": "Steph",
    "thomas": "Tom", "theresa": "Resi", "valentina": "Vali", "veronika": "Vroni", "victoria": "Vicky",
    "viktoria": "Viki", "william": "Bill", "wolfgang": "Wolfi", "jennifer": "Jenny", "jessica": "Jess",
    "isabelle": "Isa", "isabella": "Bella", "charlotte": "Lotte", "frederick": "Fred", "friedrich": "Fritz",
    "joseph": "Joe", "josef": "Sepp", "james": "Jim", "richard": "Rick", "susanne": "Susi", "barbara": "Babsi",
    "emilia": "Emmi", "emily": "Em", "olivia": "Liv", "jacqueline": "Jacky", "dominik": "Dom",
    "nicolas": "Nico", "nicole": "Nici", "philipp": "Phil", "philippe": "Phil", "raphael": "Raffi",
    "jean": "Jeannot", "guillaume": "Guillou", "francois": "Fanfan", "marguerite": "Margot",
}
_TRANSLIT = {"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue", "ß": "ss"}
_VOWEL_SWAP = {"a": "e", "e": "a", "i": "y", "y": "i", "o": "u", "u": "o"}


def _strip(iri) -> URIRef:
    s = str(iri)
    for suf in SUFFIXES:
        if s.endswith(suf):
            return URIRef(s[:-len(suf)])
    return URIRef(s)


def _tokens(name: str) -> list[str]:
    return name.split()


def _split_title(name: str) -> tuple[str, list[str]]:
    """("Dr. ", ["Milan", "Varga"]): leading honorifics (tokens ending in a dot) and the name tokens."""
    t = _tokens(name)
    k = 0
    while k < len(t) - 2 and t[k].endswith("."):
        k += 1
    return "".join(x + " " for x in t[:k]), t[k:]


# ---------- name variants ----------
def _transliterate(name: str) -> str:
    out = "".join(_TRANSLIT.get(c, c) for c in name)
    return "".join(c for c in unicodedata.normalize("NFKD", out) if not unicodedata.combining(c))


def _typo(word: str) -> str:
    """Swap the first pair of different adjacent letters from the middle of the word on ("Rosner" -> "Rosenr")."""
    for i in range(max(1, len(word) // 2), len(word) - 1):
        if word[i] != word[i + 1]:
            return word[:i] + word[i + 1] + word[i] + word[i + 2:]
    return word


def _vowel_change(word: str) -> str:
    for i in range(1, len(word)):
        if word[i] in _VOWEL_SWAP:
            return word[:i] + _VOWEL_SWAP[word[i]] + word[i + 1:]
    return word + "e"


def variant_ops(name: str, other_surnames: list[str]) -> dict[str, str]:
    """{operation: variant} of the applicable operations for a full name (at least two tokens)."""
    title, t = _split_title(name)
    first, last, given = t[0], t[-1], " ".join(t[:-1])
    ops = {"initial": f"{title}{first[0]}. {last}", "surname_first": f"{last}, {given}"}
    nick = NICKNAMES.get(_transliterate(first).casefold())
    if nick:
        ops["nickname"] = f"{nick} {last}"
    if _transliterate(name) != name:
        ops["transliteration"] = _transliterate(name)
    if len(last) >= 4 and _typo(last) != last:
        ops["typo"] = f"{title}{given} {_typo(last)}"
    others = [s for s in other_surnames if s.casefold() != last.casefold()]
    if others:
        ops["surname_change"] = f"{title}{given} {others[0]}"        # married or maiden name
    return ops


# ---------- graph helpers ----------
def _persons(g: Graph) -> list[URIRef]:
    return sorted(s for s in set(g.subjects(RDF.type, FOAF_PERSON))
                  if isinstance(s, URIRef) and (s, RDF.type, LLMP_PERSONA) not in g)


def _replace_literal(g: Graph, s, p, o: Literal, new_text: str) -> None:
    if new_text != str(o):
        g.remove((s, p, o))
        g.add((s, p, Literal(new_text, lang=o.language, datatype=o.datatype)))


def _sub_word(text: str, old: str, new: str) -> str:
    return re.sub(rf"(?<!\w){re.escape(old)}(?!\w)", new, text)


def _records_of(g: Graph, nodes: set, pset: set) -> list:
    """Subjects (not persons) that link one of ``nodes``; with how many distinct persons each links."""
    out = []
    for s in sorted({s for n in nodes for s in g.subjects(None, n)}, key=str):
        if isinstance(s, URIRef) and s not in pset:
            out.append((s, len({o for o in g.objects(s, None) if o in pset})))
    return out


def _rename(g: Graph, contact: URIRef, aliases: set, old: str, new: str, pset: set) -> None:
    """Rename one contact everywhere in the view: its foaf:name, its full name in every literal, and its first name
    alone in the literals of the records that link it."""
    for o in list(g.objects(contact, FOAF_NAME)):
        _replace_literal(g, contact, FOAF_NAME, o, new)
    for s, p, o in list(g.triples((None, None, None))):
        if isinstance(o, Literal) and old in str(o):
            _replace_literal(g, s, p, o, _sub_word(str(o), old, new))
    old_first, new_first = _tokens(old)[0], _tokens(new)[0]
    if old_first == new_first:
        return
    for s, _ in _records_of(g, aliases | {contact}, pset):
        for p, o in list(g.predicate_objects(s)):
            if isinstance(o, Literal) and isinstance(o.value, str):
                _replace_literal(g, s, p, o, _sub_word(str(o), old_first, new_first))


def apply_hard_cases(g: Graph, seed: int) -> dict:
    """Add homonyms and name variants to the alias view ``g`` (in place); returns the report."""
    rng = random.Random(seed)
    persons = _persons(g)
    pset = set(persons)
    names = {}
    for c in persons:
        labels = sorted(str(o) for o in g.objects(c, FOAF_NAME))
        if _strip(c) == c and labels and len(_tokens(labels[0])) >= 2:
            names[c] = labels[0]
    aliases = {c: {a for a in persons if a != c and _strip(a) == c} for c in names}
    aliased = sorted((c for c in names if aliases[c]), key=str)
    report = {"seed": seed, "homonyms": [], "variants": []}

    # 1. homonyms: disjoint (X, Y) pairs of aliased contacts
    order = list(aliased)
    rng.shuffle(order)
    for kind in [k for k in HOMONYM_KINDS for _ in range(HOMONYM_PAIRS_PER_KIND)]:
        if len(order) < 2:
            break
        x, y = order.pop(), order.pop()
        title, fx = _split_title(names[x])
        new = names[x] if kind == "same_name" else title + " ".join(fx[:-1] + [_vowel_change(fx[-1])])
        _rename(g, y, aliases[y], names[y], new, pset)
        report["homonyms"].append({"kind": kind, "contact": str(y), "renamed_from": names[y], "renamed_to": new,
                                   "shares_with": str(x), "shares_with_name": names[x]})
        names[y] = new

    # 2. variants: aliases whose name comes from mention records linking only them
    surnames = sorted({_tokens(n)[-1] for n in names.values()})
    for c in aliased:
        for a in sorted(aliases[c], key=str):
            recs = [s for s, k in _records_of(g, {a}, pset) if k == 1
                    and any(True for p in MENTION_NAME_PREDS for _ in g.objects(s, p))]
            if not recs or rng.random() >= VARIANT_SHARE:
                continue
            others = list(surnames)
            rng.shuffle(others)
            ops = variant_ops(names[c], others)
            op = rng.choice(sorted(ops))
            n_lit = 0
            for s in recs:
                for p in MENTION_NAME_PREDS:
                    for o in list(g.objects(s, p)):
                        if names[c] in str(o):
                            _replace_literal(g, s, p, o, str(o).replace(names[c], ops[op]))
                            n_lit += 1
            if n_lit:
                report["variants"].append({"alias": str(a), "contact": str(c), "op": op, "from": names[c],
                                           "to": ops[op], "literals": n_lit})
    report["n_homonym_pairs"] = len(report["homonyms"])
    report["n_variant_aliases"] = len(report["variants"])
    return report
