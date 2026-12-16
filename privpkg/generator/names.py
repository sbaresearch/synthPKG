"""Honorific and academic titles on person names (one list, used for personas and contacts)."""
from __future__ import annotations

import re

#: Courtesy titles that Faker's gendered generators prepend (never part of the name).
COURTESY_PREFIXES = ("Herr ", "Frau ", "Hr. ", "Fr. ",
                     "Mr ", "Mrs ", "Ms ", "Miss ", "Mr. ", "Mrs. ", "Ms. ")
#: Academic and professional prefixes; only academic and medical people keep them.
ACADEMIC_PREFIXES = ("Univ.Prof.", "Univ.-Prof.", "Prof.", "Prof ", "Dr.", "Dr ", "Dipl.-Ing.", "Dipl.Ing.",
                     "Ing.", "Mag.", "DI ", "Dipl.")
#: Post-nominal letters ("Prof. Klaus Holt MBA.", "Ing. Goran Bender B.A.").
_POST_NOMINALS = re.compile(r"(?:,\s*|\s+)(?:MBA|MSc|BSc|M\.?A\.?|B\.?A\.?|PhD|Ph\.D\.|MD|LL\.M\.|BEng|MEng)\.?$")
#: A contact in one of these roles keeps the title (the title is part of who they are professionally).
TITLED_ROLES = ("doctor", "physician", "practitioner", "gp", "surgeon", "dentist", "professor", "supervisor")


def strip_titles(name: str) -> str:
    """``name`` without leading courtesy/academic titles and trailing post-nominals."""
    out = name.strip()
    while True:
        for prefix in COURTESY_PREFIXES + ACADEMIC_PREFIXES:
            if out.startswith(prefix):
                out = out[len(prefix):].lstrip()
                break
        else:
            match = _POST_NOMINALS.search(out)
            if match is None:
                return out
            out = out[:match.start()].rstrip()


def has_title(name: str) -> bool:
    return strip_titles(name) != name.strip()


def contact_name(name: str, role: str) -> str:
    """The name a contact carries: titles are kept only for professional roles (doctor, professor, ...)."""
    if any(word in (role or "").lower() for word in TITLED_ROLES):
        return name
    return strip_titles(name)
