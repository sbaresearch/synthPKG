"""Consistency checks of one persona's graph across domains (part of the coherence audit gate).

The rules live in ``generation.yaml`` (``realism``); the generator applies them and these checks verify
the result:

  email.subject_body   the body names the subject's own specialty, medication, merchant and order
                       number, and is about the same thing (a pharmacy subject has no appointment body)
  email.repetition     the same subject more often per year than its cap (an anniversary once, and
                       only with a partner); the same amount or order number in many bodies
  email.sender_role    work mail from a family or personal contact, personal mail from a work contact,
                       health subjects in work mail, the general practitioner as sender of specialist or
                       pharmacy mail
  email.work_body      work bodies repeat (distinct bodies below a share of the threads) or are missing
  email.work_subject_body  a work body that is not about its subject
  email.work_calendar  a work body that cites an event absent from the calendar
  email.work_sender    a notice sent by a person; generic work mail from a customer, candidate or investor
  email.volume         threads per year outside the archetype's band (scaled to the occupation's work mail cap)
  email.work_volume    work threads per year above the occupation's cap (``realism.work_mail_per_year``)
  contacts.layer       a relative outside the close layer, a relative or personal contact with an
                       affiliation, a placeholder organisation, an unspecified "family" role, more
                       contacts with a role than its cap
  refs.dangling        an object IRI of the observed graph that is described nowhere
  finance.income_band  an employee's gross pay outside the band of the occupation, locale and age
  finance.extra_salary a locale extra salary (13th/14th salary, Christmas pay) missing in its month
  finance.reimbursement an employee's business trip without the employer's expense payment
  finance.rent_payee   rent paid to a landlord or property manager outside the rent bills
  finance.household    groceries per household member and month below the minimum; children in the
                       household without child costs
  calendar.meetings    meeting titles the archetype never has; in-person series held online; work
                       meetings on public holidays
  calendar.clones      one ad-hoc meeting title more often than its yearly cap (an interview with a
                       named candidate twice, an annual review once; the persona's own health never)
  finance.car          fuel, car washes or a driven trip for a transit, bicycle or walking commuter or a
                       gig worker whose job is not driving
  commute.mode         a driver who does not commute by car; a commute without a fixed workplace
  religion.worship     places of worship or services that do not fit the private religion; worship
                       visits off the worship day
  narrative.conditions a diagnosed condition the texts never mention (LLM-written texts)
  narrative.wording    field values ("hybrid", "listed") or negative facts ("has no children") in the text
  finance.payment_visit an in-person card payment without a visit to the shop that day, or a visit to a
                       purchase-only place (supermarket, café, ...) without a payment there that day
  health.score_phase   a PHQ-9 or GAD-7 score outside the band of the condition phase on the test day
  health.clinic        an appointment at a facility of another specialty, one facility for several
                       specialties, or no visit to the clinic on the appointment day
  documents.duplicate  two documents on one topic (``pension_statement.pdf`` and ``pension_statement_2024.pdf``)
  documents.date       a document modified before the month its file name states
  contacts.partner_present  a partnered persona without the partner among the close contacts
  contacts.named_relation   a partner or relative the texts name who is no contact, or a contact of
                       another relation
  employer.known_city  a well-known employer outside the persona's home metro (UCSF in San Jose)
  labels.title         a job title or employer with an unresolved gender form ("Électricien/ne",
                       "Infirmier(ière)", "a|b")
  labels.gender        a woman with the masculine form of a title that has a feminine one ("Directeur
                       de recherche" instead of "Directrice de recherche")
  labels.employer      a self-employed persona whose employer is a status label ("Self-employed",
                       "Indépendant") or the job title instead of the persona's own business
  narrative.length     an LLM backstory under four sentences or a description under three
  narrative.diagnosis_lead  an LLM text that opens with a diagnosis
  narrative.numbers    daily steps, sleep hours and weekly exercise counts in the text vs the data
                       (LLM-written texts)
  occupation.sector    a job title its employer's sector does not have (a nurse at a consultancy, a
                       teacher at a bank, a general practitioner at a hospital; ``realism.title_sectors``)
  commute.duration     a walk above the walking distance, or a commute speed outside its mode's band
                       (``realism.commute``: a 6 km walk in 10 minutes)
  names.origin         an expat's name outside the origin's name pool, a local's first name outside the
                       locale's names, a title on the persona's own name
  health.drug_class    two medications of one therapeutic class at once (two SSRIs)
  email.work_grounding colleague replies that name none of the persona's records (a calendar meeting,
                       a document, the project) above ``1 - realism.work_body_grounded_share``
"""
from __future__ import annotations

import datetime
import re
from collections import Counter, defaultdict

from rdflib import RDF, RDFS, URIRef
from rdflib.namespace import FOAF

from privpkg.calendar_rules import holidays_for
from privpkg.config.generation_config import DEFAULT_GEN_CONFIG
from privpkg.config.locale_config import get_locale
from privpkg.generator.contacts import relation_role, role_kind, stated_partner, stated_relations
from privpkg.generator.communication import email_band
from privpkg.generator.finance import BUSINESS_PURPOSES, is_direct_debit, payment_place_type
from privpkg.generator.health import SCORE_BANDS
from privpkg.generator.persona_facts import CONDITION_TEXT, DIAGNOSIS_WORDS, NARRATIVE_MIN, sentences
from privpkg.generator.realism import (_topic_phrase, commute_problem, drug_class, name_origin_problem, title_fits,
                                      is_car_expense, meeting_cap, work_notice, metro_cities, doc_duplicates, doc_named_date, doc_topic, extra_salary_payments, health_text, payments_per_year, occupation_tier, seniority_factor, subject_cap,
                                      subject_key, text_topics, worship_rule, masculine_title_for_woman, work_mail_cap)
from privpkg.namespaces import LLMP, NAMED_GRAPHS, PRIVPKG, SCHEMA, namespace_of

SIOC_THREAD = URIRef("http://rdfs.org/sioc/ns#Thread")
SOSA = "http://www.w3.org/ns/sosa/"
NUMBER = re.compile(r"#\s?(\d{3,})")
AMOUNT = re.compile(r"(\d+(?:[.,]\d{1,2})?)\s?(EUR|GBP|USD|€|£|\$)")
GP_SUBJECT = re.compile(r"(?i)\bGP\b|general practice|wellness|check-up|your doctor|medical history|"
                        r"renewal reminder|sick note|patient portal|referral")
WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "once": 1, "twice": 2}
ACTIVITY_PLACES = (
    (re.compile(r"(?i)swim|pool"), ("pool", "swimming_pool")),
    (re.compile(r"(?i)gym|strength|weights|workout|fitness|pilates|yoga|spin"), ("gym",)),
    (re.compile(r"(?i)walk|park|jog|run"), ("park",)),
    (re.compile(r"(?i)\bmass\b|church|mosque|prayer|synagogue|worship"),
     ("church", "mosque", "synagogue", "temple", "gurdwara")),
)
WORSHIP_TYPES = {"church", "mosque", "synagogue", "temple", "gurdwara"}
PARTNERED = {"married", "partnered", "civil_partnership"}


def _d(v):
    try:
        return datetime.date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def _f(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def extract_consistency(ds, me) -> dict:
    """Facts the consistency checks read, from the persona's dataset (union of its graphs)."""
    obs = ds.graph(NAMED_GRAPHS["observed_pkg"])
    priv = ds.graph(NAMED_GRAPHS["private_truth"])
    doctor = URIRef(str(me) + "_contact_doctor")
    contacts = []
    for c in set(obs.objects(me, SCHEMA.knows)):
        org = obs.value(c, SCHEMA.affiliation)
        contacts.append({"iri": str(c), "name": str(obs.value(c, FOAF.name) or ""),
                         "role": str(obs.value(c, PRIVPKG.contactRole) or ""),
                         "layer": str(obs.value(c, PRIVPKG.contactLayer) or ""),
                         "org": (str(obs.value(org, SCHEMA.name) or "") if org is not None else None),
                         "org_iri": str(org) if org is not None else None})
    by_iri = {c["iri"]: c for c in contacts}
    emails = []
    for t in obs.subjects(RDF.type, SIOC_THREAD):
        sender = obs.value(t, SCHEMA.sender)
        c = by_iri.get(str(sender)) if sender is not None else None
        emails.append({"subject": str(obs.value(t, SCHEMA.name) or ""), "body": str(obs.value(t, PRIVPKG.emailBody) or ""),
                       "sender_name": c["name"] if c else None, "sender_org": c["org"] if c else None,
                       "category": str(obs.value(t, PRIVPKG.emailCategory) or ""),
                       "sender_role": c["role"] if c else None, "sender_is_doctor": sender == doctor,
                       "date": str(obs.value(t, SCHEMA.dateCreated) or "")})
    described = set(ds.subjects())
    dangling = sorted({str(o) for s, p, o in obs if isinstance(o, URIRef) and str(o).startswith(str(namespace_of(me)))
                       and o not in described and p != RDF.type})
    tx = []
    for n in obs.subjects(RDF.type, PRIVPKG.Transaction):
        tx.append({"iri": str(n), "name": str(obs.value(n, SCHEMA.name) or ""), "cat": str(obs.value(n, PRIVPKG.transactionCategory) or ""),
                   "price": _f(obs.value(n, SCHEMA.price)), "date": str(obs.value(n, SCHEMA.orderDate) or ""),
                   "income": obs.value(n, PRIVPKG.incomeTransaction) is not None})
    rent_bills = [str(obs.value(b, SCHEMA.name)) for b in obs.subjects(RDF.type, PRIVPKG.UtilityBill)
                  if str(obs.value(b, PRIVPKG.utilityCategory)) == "rent"]
    bill_payees = sorted({str(obs.value(b, SCHEMA.name)) for b in obs.subjects(RDF.type, PRIVPKG.UtilityBill)})
    sellers = sorted({str(s) for s in obs.objects(None, SCHEMA.seller)})
    salary = next((_f(priv.value(s, SCHEMA.price)) for s in priv.objects(me, PRIVPKG.hasSalaryIncome)), None)
    status = next((str(priv.value(r, PRIVPKG.relationshipStatusValue))
                   for r in priv.objects(me, LLMP.hasRelationshipEvent)), None)
    children = []
    for ps in priv.objects(me, PRIVPKG.hasParentalStatus):
        y = priv.value(ps, PRIVPKG.childBirthYear)
        if y is not None:
            children.append({"birth_year": int(str(y)[:4]), "in_household": priv.value(ps, SCHEMA.endDate) is None})
    religion = next((str(priv.value(r, SCHEMA.name)) for r in priv.objects(me, LLMP.hasCommunity)
                     if (r, RDF.type, PRIVPKG.ReligiousAffiliation) in priv), None)
    events = []
    motivated = set(priv.subjects(PRIVPKG.motivatedBy, None))
    for e in obs.objects(me, PRIVPKG.hasEvent):
        events.append({"name": str(obs.value(e, SCHEMA.name) or ""), "cat": str(obs.value(e, PRIVPKG.eventCategory) or ""),
                       "start": str(obs.value(e, SCHEMA.startDate) or ""),
                       "recurring": str(obs.value(e, PRIVPKG.isRecurring)).lower() == "true",
                       "mode": str(obs.value(e, PRIVPKG.meetingMode) or ""),
                       "adhoc": "_event_meeting_" in str(e), "intent": e in motivated})
    trip_modes = sorted({str(m) for m in obs.objects(None, PRIVPKG.transportMode)})
    visits = []
    for v in obs.objects(me, PRIVPKG.hasLocationVisit):
        place = obs.value(v, PRIVPKG.visitedPlace)
        visits.append({"type": str(obs.value(place, PRIVPKG.placeType) or "") if place is not None else "",
                       "name": str(obs.value(place, SCHEMA.name) or "") if place is not None else "",
                       "purpose": str(obs.value(v, PRIVPKG.visitPurpose) or ""),
                       "geo": place is not None and obs.value(place, SCHEMA.geo) is not None,
                       "start": str(obs.value(v, SCHEMA.startDate) or "")})
    appointments = []
    for a in obs.objects(me, PRIVPKG.hasEvent):
        if (a, RDF.type, SCHEMA.Event) not in obs or (a, SCHEMA.medicalSpecialty, None) not in obs:
            continue
        loc = obs.value(a, SCHEMA.location)
        appointments.append({"specialty": str(obs.value(a, SCHEMA.medicalSpecialty) or "").rsplit("/", 1)[-1],
                             "date": str(obs.value(a, SCHEMA.startDate) or "")[:10],
                             "place": str(loc) if loc is not None else "",
                             "place_name": str(obs.value(loc, SCHEMA.name) or "") if loc is not None else "",
                             "place_specialty": str(obs.value(loc, SCHEMA.medicalSpecialty) or "").rsplit("/", 1)[-1]
                             if loc is not None else ""})
    visit_days = {(str(obs.value(v, PRIVPKG.visitedPlace)), str(obs.value(v, SCHEMA.startDate))[:10])
                  for v in obs.objects(me, PRIVPKG.hasLocationVisit)}
    scores = []
    for o in obs.subjects(URIRef(SOSA + "hasFeatureOfInterest"), me):
        name = str(obs.value(o, SCHEMA.name) or "")
        if name in SCORE_BANDS:
            scores.append({"name": name, "date": str(obs.value(o, PRIVPKG.resultDate) or "")[:10],
                           "value": _f(obs.value(o, URIRef(SOSA + "hasSimpleResult")))})
    phases = defaultdict(list)
    for cond in priv.objects(me, PRIVPKG.hasCondition):
        label = str(priv.value(cond, RDFS.label) or "")
        for cp in priv.objects(cond, PRIVPKG.hasConditionPhase):
            phases[label].append((str(priv.value(cp, SCHEMA.startDate)), str(priv.value(cp, SCHEMA.endDate)),
                                  str(priv.value(cp, PRIVPKG.conditionStatus))))
    documents = [{"name": str(obs.value(d, SCHEMA.name) or ""), "date": str(obs.value(d, SCHEMA.dateModified) or "")}
                 for d in obs.subjects(RDF.type, SCHEMA.DigitalDocument)]
    series = defaultdict(list)
    for o in obs.subjects(URIRef(SOSA + "hasFeatureOfInterest"), me):
        prop = str(obs.value(o, URIRef(SOSA + "observedProperty")) or "").rsplit("/", 1)[-1]
        if prop in ("steps", "sleep"):
            series[prop].append(_f(obs.value(o, URIRef(SOSA + "hasSimpleResult"))))
    return {
        "contacts": contacts, "emails": emails, "dangling": dangling, "tx": tx, "rent_bills": rent_bills,
        "bill_payees": bill_payees, "sellers": sellers,
        "salary_gross": salary, "relationship_status": status, "children": children, "religion": religion,
        "events": events, "trip_modes": trip_modes, "visits": visits, "documents": documents, "appointments": appointments,
        "visit_days": visit_days, "scores": scores, "phases": dict(phases),
        "commute_mode": str(obs.value(me, PRIVPKG.commuteMode)) if obs.value(me, PRIVPKG.commuteMode) else None,
        "commute_m": _f(obs.value(me, PRIVPKG.commuteDistanceM)),
        "commute_s": _f(obs.value(me, PRIVPKG.commuteDurationS)),
        "projects": sorted({str(obs.value(x, SCHEMA.name)) for x in obs.subjects(RDF.type, SCHEMA.Project)
                            if obs.value(x, SCHEMA.name) is not None}),
        "steps_mean": sum(series["steps"]) / len(series["steps"]) if series["steps"] else None,
        "sleep_mean": sum(series["sleep"]) / len(series["sleep"]) if series["sleep"] else None,
        "employer_type": None,
    }


def _entities(text: str, vocab: dict[str, set[str]]) -> dict[str, set[str]]:
    low = text.lower()
    out = {k: {v for v in vals if v and re.search(rf"(?<!\w){re.escape(v.lower())}(?!\w)", low)}
           for k, vals in vocab.items()}
    out["number"] = set(NUMBER.findall(text))
    return out


def _topics(text: str) -> set[str]:
    return text_topics(text)


def email_vocab(p: dict) -> dict[str, set[str]]:
    """Names the subject/body check compares: specialties, medications and merchants."""
    h = DEFAULT_GEN_CONFIG.health
    specialties = set(h.get("specialty_labels", {}).values())
    meds = {c["rx_label"] for c in h["conditions"].values()} | {c.get("rx_label", "").split()[0]
                                                                for c in h["conditions"].values()}
    merchants = {t["name"] for t in p["consistency"]["tx"] if not t["income"] and len(t["name"]) > 2}
    merchants |= set(p["consistency"].get("bill_payees", [])) | set(p["consistency"].get("sellers", []))
    from privpkg.generator.realism import chain_names
    merchants |= chain_names(p["locale"])
    return {"specialty": specialties, "medication": meds, "merchant": merchants}


def check_email(p: dict, add, cfg: dict) -> None:
    c = p["consistency"]
    vocab = email_vocab(p)
    years = max(1, DEFAULT_GEN_CONFIG.timeline_window) / 365.0
    for e in c["emails"]:
        if not e["body"]:
            continue
        se, be = _entities(e["subject"], vocab), _entities(e["body"], vocab)
        for kind in ("specialty", "medication", "merchant", "number"):
            if se[kind] and be[kind] and not se[kind] & be[kind]:
                add("email.subject_body", f"'{e['subject'][:70]}' body names {sorted(be[kind])[:2]}")
                break
        else:
            st, bt = _topics(e["subject"]), _topics(e["body"])
            if st and bt and not st & bt:
                add("email.subject_body", f"'{e['subject'][:70]}' ({sorted(st)}) body is about {sorted(bt)}")
    partnered = c["relationship_status"] in PARTNERED
    counts = Counter(subject_key(e["subject"]) for e in c["emails"])
    category = {subject_key(e["subject"]): e["category"] for e in c["emails"]}
    for s, n in sorted(counts.items()):
        cap = subject_cap(s, partnered, cfg, category[s])
        if n > cap * years + (0 if cap == 0 else 0.5):
            add("email.repetition", f"'{s[:70]}' x{n}, cap {cap}/year")
    shares = cfg.get("email_max_repeat_share", {})
    # the same amount from the same merchant (a monthly bill) counts once: (value, merchant) pairs
    money = [e["body"] for e in c["emails"] if e["category"] in ("financial", "shopping") and e["body"]]
    for kind, rx in (("amount", AMOUNT), ("number", NUMBER)):
        pairs = set()
        for b in money:
            m = rx.search(b)
            if m:
                pairs.add((m.group(1), tuple(sorted(_entities(b, vocab)["merchant"])) or b))
        found = [v for v, _ in sorted(pairs, key=str)]
        if len(found) >= 8:
            value, top = Counter(found).most_common(1)[0]
            if top >= 2 and top / len(found) > shares.get(kind, 0.25):
                add("email.repetition", f"{kind} {value} in {top} of {len(found)} bodies")
    for e in c["emails"]:
        kind = role_kind(e["sender_role"]) if e["sender_role"] is not None else None
        text = f"{e['subject']} {e['body']}"
        if e["category"] == "work" and kind in ("family", "personal"):
            add("email.sender_role", f"work mail '{e['subject'][:60]}' from a {e['sender_role']}")
        elif e["category"] == "personal" and kind == "work":
            add("email.sender_role", f"personal mail '{e['subject'][:60]}' from a {e['sender_role']}")
        elif e["category"] == "work" and p["archetype"] != "healthcare_worker" and health_text(text, cfg):
            add("email.sender_role", f"health subject in work mail '{e['subject'][:60]}'")
        elif e["category"] == "health" and e["sender_is_doctor"] and not GP_SUBJECT.search(e["subject"]):
            add("email.sender_role", f"general practitioner sends '{e['subject'][:60]}'")
        elif e["category"] == "health" and kind in ("family", "personal", "work"):
            add("email.sender_role", f"health mail '{e['subject'][:60]}' from a {e['sender_role']}")
    if p["archetype"] in DEFAULT_GEN_CONFIG.communication.get("email_threads_per_90days", {}):
        rng_cfg = [round(x) for x in email_band(p["archetype"], p.get("occupation"), DEFAULT_GEN_CONFIG)]
        lo, hi = cfg.get("email_volume_band", [0.4, 1.6])
        n = len(c["emails"]) / years
        if not rng_cfg[0] * 365 / 90 * lo <= n <= rng_cfg[1] * 365 / 90 * hi:
            add("email.volume", f"{n:.0f} threads per year, {p['archetype']} range {rng_cfg}")


_NOTES_FROM = re.compile(r"Notes from (.+?) on (\d{4}-\d{2}-\d{2})")
_EVENT_WORDS = re.compile(r"\b(?:[Tt]oday's|[Yy]esterday's) ([A-Z][\w-]*(?: [A-Z][\w-]*){0,3})\b")


MIN_DISTINCT_WORK_BODY_RATIO = 0.5
_LOWER_SENTENCE = re.compile(r"(\S+)[.!?] [a-z]")
_ABBREVIATION = re.compile(r"^(?:[A-Z][a-z]*\.)*[A-Z][a-z]*$")        # "B.Sc", "B.Eng", "Dr"


def lower_case_sentence(text: str) -> bool:
    """A sentence that starts in lower case (not after an abbreviation or post-nominal: "B.Sc. on")."""
    return any(not _ABBREVIATION.match(m.group(1)) for m in _LOWER_SENTENCE.finditer(text or ""))


def check_work_mail(p: dict, add, cfg: dict) -> None:
    """Work mail: bodies vary (distinct bodies at least ``min_distinct_work_body_ratio`` of the threads), every
    thread has a body about its subject, an event a body cites is in the calendar on that day, notices come
    from no person, and no customer, candidate or investor sends generic work mail."""
    c = p["consistency"]
    work = [e for e in c["emails"] if e["category"] == "work"]
    if not work:
        return
    events = {(e["name"].split(" (")[0], e["start"][:10]) for e in c["events"]}
    names = {n for n, _ in events}
    excl = re.compile(DEFAULT_GEN_CONFIG.communication.get("work_mail_sender_exclude", "(?!x)x"))
    bodies = Counter(e["body"] for e in work if e["body"])
    stock_events = {ev for evs in DEFAULT_GEN_CONFIG.communication.get("archetype_work_events", {}).values()
                    for ev in evs}
    if len(work) >= 20 and len(bodies) / len(work) < MIN_DISTINCT_WORK_BODY_RATIO:
        add("email.work_body", f"{len(bodies)} distinct bodies for {len(work)} work threads")
    no_body = sum(1 for e in work if not e["body"])
    if no_body:
        add("email.work_body", f"{no_body} work threads without a body")
    lower = sum(1 for e in work if e["body"] and lower_case_sentence(e["body"]))
    if lower:
        add("email.work_body", f"{lower} work bodies with a sentence that starts in lower case")
    for e in work:
        if not e["body"]:
            continue
        m = _NOTES_FROM.search(e["body"])
        if m and (m.group(1), m.group(2)) not in events:
            add("email.work_calendar", f"'{e['body'][:70]}' cites an event that is not in the calendar")
        elif not m:
            topic = _topic_phrase(e["subject"]).lower()
            words = {w for w in re.findall(r"[a-zà-ÿ]{4,}", topic)}
            if topic not in e["body"].lower() and not words & set(re.findall(r"[a-zà-ÿ]{4,}", e["body"].lower())):
                add("email.work_subject_body", f"'{e['subject'][:60]}' -> '{e['body'][:60]}'")
        for ev in stock_events:
            if ev in e["subject"] and not any(ev in n for n in names):
                add("email.work_calendar", f"'{e['subject'][:60]}' names '{ev}', which is not in the calendar")
        for ev in _EVENT_WORDS.findall(e["body"]):
            if ev not in names and ev.lower() not in e["subject"].lower():
                add("email.work_calendar", f"'{e['body'][:70]}' names '{ev}', which is not in the calendar")
        if e.get("sender_name") and work_notice(e["subject"]) and not m:
            add("email.work_sender", f"notice {e['subject'][:60]!r} sent by {e.get('sender_name')} ({e['sender_role']})")
        named = e.get("sender_name") and e["sender_name"].split()[0] in e["subject"]   # a thread about them
        if e["sender_role"] and excl.search(e["sender_role"]) and not m and not named:
            add("email.work_sender", f"'{e['subject'][:60]}' sent by a {e['sender_role']}")


def check_contacts(p: dict, add, cfg: dict) -> None:
    c = p["consistency"]
    placeholder = re.compile(cfg["placeholder_org_pattern"])
    caps = {k.lower(): v for k, v in (cfg.get("contact_role_caps", {}).get(p["archetype"]) or {}).items()}
    roles = Counter(x["role"].lower() for x in c["contacts"])
    for x in c["contacts"]:
        kind = role_kind(x["role"])
        if x["role"].strip().lower() == "family":
            add("contacts.layer", f"{x['name']}: unspecified family role")
        if kind == "family" and x["layer"] != "close":
            add("contacts.layer", f"{x['name']} ({x['role']}) in the {x['layer']} layer")
        if x["org_iri"] is not None and (placeholder.match(x["org"] or "") or x["org_iri"].endswith(("org_none", "org_independent"))):
            add("contacts.layer", f"{x['name']} ({x['role']}): placeholder organisation '{x['org']}'")
        elif x["org_iri"] is not None and kind in ("family", "personal"):
            add("contacts.layer", f"{x['name']} ({x['role']}) has the affiliation '{x['org']}'")
    for role, cap in sorted(caps.items()):
        if roles.get(role, 0) > cap:
            add("contacts.layer", f"{roles[role]} contacts with role {role}, cap {cap}")
    for iri in c["dangling"][:20]:
        add("refs.dangling", f"{iri.rsplit('/', 1)[-1]} is referenced but not described")


def household_size(c: dict) -> tuple[float, int]:
    """(household members, children in it): the persona, a partner, children weighted."""
    kids = sum(1 for k in c["children"] if k["in_household"])
    w = DEFAULT_GEN_CONFIG.realism.get("household_child_weight", 0.6)
    return 1 + (1 if c["relationship_status"] in PARTNERED else 0) + w * kids, kids


def check_finance(p: dict, add, cfg: dict) -> None:
    c = p["consistency"]
    cc, arch = p["locale"], p["archetype"]
    lc = get_locale(cc)
    years = max(1, DEFAULT_GEN_CONFIG.timeline_window) / 365.0
    if arch in cfg["employee_archetypes"] and p["occupation"] and c["salary_gross"]:
        tier = occupation_tier(p["occupation"], cc, cfg)
        if tier is None:
            add("finance.income_band", f"occupation '{p['occupation']}' has no pay band")
        else:
            table = (lc.salary_config or {}).get("monthly_gross_by_income_tier", {})
            factors = [r["factor"] for r in cfg["seniority_factor"]]
            lo, hi = table[tier] * min(factors) * 0.97, table[tier] * max(factors) * 1.03
            monthly = c["salary_gross"] / payments_per_year(lc.salary_config, "salary", arch)
            if not lo <= monthly <= hi:
                add("finance.income_band", f"{p['occupation']}: gross {monthly:.0f}/month, band {lo:.0f}-{hi:.0f} ({tier})")
            want = table[tier] * seniority_factor(p["age"], cfg)
            if abs(monthly - want) > 0.03 * want:
                add("finance.income_band", f"{p['occupation']} aged {p['age']}: gross {monthly:.0f}/month, expected {want:.0f}")
    check_extra_salaries(p, add)
    check_reimbursement(p, add)
    rent = re.compile(cfg["rent_payee_pattern"])
    payees = Counter(t["name"] for t in c["tx"] if not t["income"] and rent.search(t["name"]))
    for name, n in sorted(payees.items()):
        add("finance.rent_payee", f"{n} payments to '{name}' outside the rent bills ({c['rent_bills'][:1]})")
    members, _ = household_size(c)
    year = DEFAULT_GEN_CONFIG.timeline_anchor.year
    kids = sum(1 for k in c["children"] if k["in_household"] and year - k["birth_year"] < 18)
    grocery = sum(t["price"] for t in c["tx"] if t["cat"] == "grocery" and not t["income"])
    per_capita = grocery / members / (12 * years)
    floor = cfg["household_grocery_min_per_capita_month"].get(cc, 70)
    ceiling = 2.0 * cfg.get("grocery_per_capita_month", {}).get(cc, 200)
    if per_capita < floor or per_capita > ceiling:
        add("finance.household", f"groceries {per_capita:.0f}/member/month for {members:g} members, "
                                 f"band {floor}-{ceiling:.0f}")
    if kids:
        child = sum(t["price"] for t in c["tx"] if t["cat"] in cfg["child_cost_categories"] and not t["income"])
        floor = cfg["child_cost_min_per_child_year"].get(cc, 500)
        if child / kids / years < floor:
            add("finance.household", f"child costs {child / years:.0f}/year for {kids} children, minimum {floor} each")


def check_reimbursement(p: dict, add) -> None:
    """An employee's business trip is reimbursed by the employer within five weeks of its end."""
    arch = DEFAULT_GEN_CONFIG.archetypes.get(p.get("archetype"), {})
    if not p.get("employer") or arch.get("employer_type") in ("self_employed", "none", "platform"):
        return
    c = p["consistency"]
    last = max((t["date"] for t in c["tx"]), default="")
    paid = sorted(t["date"][:10] for t in c["tx"] if t["income"] and t["cat"] == "reimbursement")
    for t in (p.get("realism") or {}).get("trips", []):
        if t["purpose"] not in BUSINESS_PURPOSES or not t["end"]:
            continue
        end = datetime.date.fromisoformat(t["end"][:10])
        due = (end + datetime.timedelta(days=35)).isoformat()
        if due <= last and not any(end.isoformat() <= d <= due for d in paid):
            add("finance.reimbursement", f"{t['purpose']} trip to {t['dest']} ending {end} is not reimbursed")


def check_extra_salaries(p: dict, add) -> None:
    """Locale extra salaries (Austria: holiday pay in June, Christmas pay in November; 14 pensions) are paid
    in their month whenever a regular salary or pension payment falls in it."""
    c, arch = p["consistency"], p["archetype"]
    kind = "pension" if arch == "retiree" else "salary"
    extras = extra_salary_payments(get_locale(p["locale"]).salary_config, kind, arch)
    regular = {t["date"][:7] for t in c["tx"] if t["income"] and t["cat"] == kind}
    for e in extras:
        for month in sorted(m for m in regular if int(m[5:7]) == e["month"]):
            if not any(t["income"] and t["name"] == e["name"] and t["date"][:7] == month for t in c["tx"]):
                add("finance.extra_salary", f"no '{e['name']}' in {month}")


def check_payment_visits(p: dict, add, cfg: dict) -> None:
    """Every in-person card payment has a visit to the shop that day; the purchase-only places
    (supermarket, café, restaurant, bakery, pharmacy) are visited only on days with a payment there.
    Online merchants, direct debits, transfers and trip purchases have no visit."""
    c = p["consistency"]
    visits = {(v["name"], v["start"][:10]) for v in c["visits"]}
    paid = set()
    missing = Counter()
    for t in c["tx"]:
        if t["income"] or is_direct_debit(t.get("iri", "")):
            continue
        paid.add((t["name"], t["date"][:10]))
        if payment_place_type(t["cat"], t["name"], cfg) and (t["name"], t["date"][:10]) not in visits:
            missing[(t["cat"], t["name"])] += 1
    for (cat, name), n in sorted(missing.items()):
        add("finance.payment_visit", f"{n} {cat} payments at '{name}' without a visit that day")
    purchase = set(cfg.get("payment_visits", {}).get("purchase_places", []))
    unpaid = Counter(v["name"] for v in c["visits"] if v["type"] in purchase
                     and (v["name"], v["start"][:10]) not in paid)
    for name, n in sorted(unpaid.items()):
        add("finance.payment_visit", f"{n} visits to '{name}' without a payment that day")


SCORE_CONDITION = {"PHQ-9 Score": r"(?i)depress", "GAD-7 Score": r"(?i)anxiety"}


def check_scores(p: dict, add) -> None:
    """PHQ-9 and GAD-7 scores lie in the band of the condition phase on the test day (remission below the
    mild cut-off, an active episode at least moderate)."""
    c = p["consistency"]
    for sc in c.get("scores", []):
        label = next((l for l in c.get("phases", {}) if re.search(SCORE_CONDITION[sc["name"]], l)), None)
        if label is None:
            continue
        status = next((st for a, b, st in c["phases"][label] if a <= sc["date"] <= b), None)
        band = SCORE_BANDS[sc["name"]].get(status)
        if band and not band[0] <= sc["value"] <= band[1]:
            add("health.score_phase", f"{sc['name']} {sc['value']:g} on {sc['date']} in {status} "
                                      f"(band {band[0]:g}-{band[1]:g})")


def check_clinics(p: dict, add) -> None:
    """Each specialty is seen at its own facility, which has that specialty; the GP practice only hosts
    general practice; every appointment has a visit to its clinic that day."""
    c = p["consistency"]
    by_place = defaultdict(set)
    for a in c.get("appointments", []):
        if not a["place"]:
            add("health.clinic", f"{a['specialty']} appointment {a['date']} has no location")
            continue
        by_place[a["place_name"]].add(a["specialty"])
        if a["place_specialty"] != a["specialty"]:
            add("health.clinic", f"{a['specialty']} appointment at '{a['place_name']}' ({a['place_specialty']})")
        if (a["place"], a["date"]) not in c.get("visit_days", set()):
            add("health.clinic", f"no visit to '{a['place_name']}' on the appointment day {a['date']}")
    for name, specs in sorted(by_place.items()):
        if len(specs) > 1:
            add("health.clinic", f"'{name}' hosts {sorted(specs)}")


def check_documents(p: dict, add) -> None:
    """One document per topic; a document is not modified before the month its name states."""
    c = p["consistency"]
    docs = sorted(c.get("documents", []), key=lambda d: d["name"])
    window_end = max((t["date"] for t in c["tx"]), default="")
    seen: list[tuple[str, frozenset]] = []
    for d in docs:
        topic = doc_topic(d["name"])
        if doc_duplicates(topic, [t for _, t in seen]):
            other = next(n for n, t in seen if doc_duplicates(topic, [t]))
            add("documents.duplicate", f"'{d['name']}' duplicates '{other}'")
        seen.append((d["name"], topic))
        named = doc_named_date(d["name"])
        if named and d["date"] and d["date"][:10] < named.isoformat() and named.isoformat() <= window_end:
            add("documents.date", f"'{d['name']}' modified {d['date'][:10]}, before {named:%Y-%m}")


def check_calendar(p: dict, add, cfg: dict) -> None:
    c = p["consistency"]
    arch, cc = p["archetype"], p["locale"]
    deny = [x.lower() for x in cfg.get("meeting_denylist", {}).get(arch, [])]
    in_person = re.compile(cfg["in_person_meeting_pattern"])
    seen = set()
    for e in c["events"]:
        low = e["name"].lower()
        if e["name"] in seen:
            continue
        seen.add(e["name"])
        if any(d in low for d in deny):
            add("calendar.meetings", f"{arch} has '{e['name']}'")
        if e["mode"] == "virtual" and in_person.search(e["name"]):
            add("calendar.meetings", f"in-person meeting held online: '{e['name']}'")
        if e["cat"] == "work" and re.search(cfg.get("personal_event_pattern", "(?!x)x"), e["name"]):
            add("calendar.meetings", f"family event filed as work: '{e['name']}'")
    days = [d for e in c["events"] if e["cat"] == "work" and (d := _d(e["start"]))]
    if days and arch not in ("healthcare_worker", "gig_worker", "tradesperson"):
        hol = holidays_for(cc, min(days), max(days))
        on = sorted({d for d in days if d in hol})
        if on:
            add("calendar.meetings", f"{len(on)} work days with meetings on public holidays ({on[0]})")
    # commute
    commute = [v for v in c["visits"] if v["purpose"] == "commute_arrive"]
    if arch in cfg["driver_archetypes"] and c["commute_mode"] and c["commute_mode"] != "car":
        add("commute.mode", f"{arch} commutes by {c['commute_mode']}")
    if (arch in cfg["no_commute_archetypes"] or p.get("employer_type") in cfg["no_commute_employer_types"]) \
            and (commute or c["commute_mode"]):
        add("commute.mode", f"{arch} without a fixed workplace has {len(commute)} commutes ({c['commute_mode']})")
    if commute and not all(v["geo"] for v in commute):
        add("commute.mode", f"commute to '{commute[0]['name']}' without coordinates")
    # religion
    worship = [v for v in c["visits"] if v["type"] in WORSHIP_TYPES]
    rule = worship_rule(c["religion"], cfg) if c["religion"] else None
    if worship and rule is None:
        add("religion.worship", f"{len(worship)} visits to a place of worship without a religion")
    elif rule is not None:
        wrong = {v["type"] for v in worship} - {rule["place_type"]}
        if wrong:
            add("religion.worship", f"{c['religion']}: visits to a {sorted(wrong)}")
        dates = [d for v in worship if (d := _d(v["start"]))]
        on_day = sum(1 for d in dates if d.weekday() == rule["weekday"])
        if len(dates) >= 4 and on_day / len(dates) < cfg["worship_day_min_share"]:
            add("religion.worship", f"{c['religion']}: {on_day} of {len(dates)} worship visits on the worship day")
        for e in c["events"]:
            if e["cat"] == "religious" and e["name"] != rule["service"]:
                add("religion.worship", f"{c['religion']}: religious event '{e['name']}'")


PLATFORM_SUFFIX = re.compile(r" \((?:Zoom|MS Teams|Google Meet|Webex|Skype|Teams)\)$")


def check_meeting_clones(p: dict, add, cfg: dict) -> None:
    """An ad-hoc meeting title (not a policy-driven event) at most its yearly cap (``realism.meeting_caps``)."""
    adhoc = [e for e in p["consistency"]["events"] if e.get("adhoc") and not e.get("intent") and not e["recurring"]]
    days = sorted(d for e in adhoc if (d := _d(e["start"])))
    years = max(1.0, (days[-1] - days[0]).days / 365.0) if days else 1.0
    for title, n in Counter(PLATFORM_SUFFIX.sub("", e["name"]) for e in adhoc).items():
        cap = meeting_cap(title, cfg)
        if cap is not None and n > cap * years:
            add("calendar.clones", f"'{title}' {n} times (cap {cap} a year)")


def check_car(p: dict, add, cfg: dict) -> None:
    """Fuel, car washes and driven trips only for a person with a car: none for a transit, bicycle or
    walking commuter, nor for a gig worker whose job is not driving."""
    c = p["consistency"]
    car_free = c.get("commute_mode") in ("public_transit", "bicycle", "walking") or (
        p.get("archetype") in cfg.get("no_commute_archetypes", [])
        and not re.search(cfg["driving_title_pattern"], p.get("occupation") or ""))
    if not car_free:
        return
    car = [t for t in c["tx"] if not t["income"] and is_car_expense(t["cat"], t["name"], cfg)]
    if car:
        add("finance.car", f"{len(car)} car expenses ('{car[0]['name']}') without a car ({c.get('commute_mode')})")
    if "car" in c.get("trip_modes", []):
        add("finance.car", f"a trip by car without a car ({c.get('commute_mode')})")


def _claims(text: str):
    """(kind, value, sentence) numeric claims: daily steps, sleep hours, weekly activity counts."""
    for s in re.split(r"(?<=[.!?;])\s+", text):
        for m in re.finditer(r"(\d{1,2}[,.]?\d{3}|\d{3,5})\s+(?:daily\s+|average\s+)?steps", s, re.I):
            yield "steps", float(m.group(1).replace(",", "").replace(".", "")), s
        for m in re.finditer(r"(\d{1,2}(?:\.\d)?)\s+hours?(?: of)? sleep|sleeps?\s+(?:about |around |roughly )?(\d{1,2}(?:\.\d)?)\s+hours?", s, re.I):
            yield "sleep", float(m.group(1) or m.group(2)), s
        for m in re.finditer(r"\b(one|two|three|four|five|six|seven|once|twice|\d)\b(?:\s+\w+){0,3}?\s+(?:a|per|each|every)\s+week", s, re.I):
            yield "weekly", float(WORDS.get(m.group(1).lower(), m.group(1)) if not m.group(1).isdigit() else m.group(1)), s


def check_narrative_numbers(p: dict, add) -> None:
    if p.get("llm_story") is None:
        return
    c = p["consistency"]
    weeks = max(1, DEFAULT_GEN_CONFIG.timeline_window) / 7.0
    texts = [t for t in p["texts"].values() if t] + p["list_texts"]
    visits = Counter(v["type"] for v in c["visits"])
    for text in texts:
        for kind, value, s in _claims(text):
            if kind == "steps" and c["steps_mean"] and abs(value - c["steps_mean"]) > 0.2 * c["steps_mean"]:
                add("narrative.numbers", f"states {value:.0f} steps, wearable mean {c['steps_mean']:.0f}: '{s[:100]}'")
            elif kind == "sleep" and c["sleep_mean"] and abs(value - c["sleep_mean"]) > 0.75:
                add("narrative.numbers", f"states {value:g} h sleep, mean {c['sleep_mean']:.1f}: '{s[:100]}'")
            elif kind == "weekly":
                types = next((t for rx, t in ACTIVITY_PLACES if rx.search(s)), None)
                if types is None:
                    continue
                per_week = sum(visits[t] for t in types) / weeks
                if per_week < 0.5 * value or per_week > 2 * value + 1:
                    add("narrative.numbers", f"states {value:g} a week, {per_week:.1f} visits/week ({'/'.join(types)}): '{s[:100]}'")


CONDITION_WORDS = CONDITION_TEXT
# "onsite" as a work mode, not a trade's "onsite jobs" or "on-site repairs"
FIELD_WORDS = re.compile(r"(?i)\b(?:listed|hybrid|(?:onsite|on-site)(?! (?:jobs?|visits?|repairs?|installations?|"
                         r"inspections?|work at|appointments?|calls?)\b))\b")
NEGATIVE_FACT = re.compile(r"(?i)\b(?:has|have) no (?:children|kids|partner|employer|spouse)\b|"
                           r"\b(?:is not|isn't) employed\b")


def _sentences(text: str) -> list[str]:
    return sentences(text)


def check_narrative_shape(p: dict, add) -> None:
    """LLM texts: the backstory is a life story of at least four sentences and the descriptions have at
    least three each (``NARRATIVE_MIN``: sentences, words); neither opens with a diagnosis."""
    if p.get("llm_story") is None:
        return
    for key, (n_sent, n_words) in NARRATIVE_MIN.items():
        text = p["texts"].get(key) or ""
        sents = _sentences(text)
        if len(sents) < n_sent or len(text.split()) < n_words:
            add("narrative.length", f"{key}: {len(sents)} sentences, {len(text.split())} words "
                                    f"(minimum {n_sent}, {n_words})")
        if sents and DIAGNOSIS_WORDS.search(sents[0]):
            add("narrative.diagnosis_lead", f"{key} opens with health: '{sents[0][:90]}'")


def check_narrative_wording(p: dict, add) -> None:
    """LLM texts: every diagnosed condition is mentioned; no field values or negative-fact echoes."""
    if p.get("llm_story") is None:
        return
    text = " ".join([t for t in p["texts"].values() if t] + p["list_texts"])
    for c in (p.get("realism") or {}).get("conditions", []):
        rx = CONDITION_WORDS.get(c["key"])
        if rx and not re.search(rx, text, re.I):
            add("narrative.conditions", f"{c['label']} is not mentioned in the texts")
    for m in sorted({m.group(0).lower() for m in FIELD_WORDS.finditer(text)}):
        add("narrative.wording", f"field value '{m}' in the text")
    for m in sorted({m.group(0).lower() for m in NEGATIVE_FACT.finditer(text)}):
        add("narrative.wording", f"negative fact '{m}'")


UNRESOLVED_GENDER = re.compile(r"\w/\w|\((?:e|ne|ière|trice|rice)\)|\|")
STATUS_EMPLOYERS = re.compile(r"(?i)^(?:self[- ]employed|indépendante?|selbstständig|selbständig|freelance)$")


def check_employer_city(p: dict, add, cfg: dict) -> None:
    """A well-known employer (``realism.employer_known_city``) is in the persona's home metro."""
    known = cfg.get("employer_known_city", {}).get(p.get("employer") or "")
    if known and known not in metro_cities(get_locale(p["locale"]), p.get("home_city") or ""):
        add("employer.known_city", f"{p['employer']} is in {known}, home {p.get('home_city')}")


FULL_NAME = re.compile(r"\b[A-ZÀ-Ý][\w'’-]+(?: [A-ZÀ-Ý][\w'’-]+)+")
FAMILY_RELATIONS = {"partner", "spouse", "parent", "child", "sibling", "cousin"}


def check_partner_and_relatives(p: dict, add) -> None:
    """A partnered persona has the partner as a close contact; a relative or partner the texts name exists
    as a contact with that relation."""
    c = p["consistency"]
    rel_of = {}
    for x in c["contacts"]:
        rel_of.setdefault(x["name"], set()).add(relation_role(x["role"]) or x["role"])
    if c["relationship_status"] in PARTNERED and not any(
            (relation_role(x["role"]) in ("partner", "spouse")) and x["layer"] == "close" for x in c["contacts"]):
        add("contacts.partner_present", f"status {c['relationship_status']} without a close partner contact")
    if p.get("llm_story") is None:
        return
    text = " ".join(t for t in p["texts"].values() if t)
    said = stated_relations(text, sorted(set(FULL_NAME.findall(text))))
    partner = stated_partner(text)
    if partner:
        said.setdefault(partner, "partner")
    for name, rel in sorted(said.items()):
        if rel not in FAMILY_RELATIONS:
            continue
        have = rel_of.get(name)
        if have is None:
            add("contacts.named_relation", f"the texts name {name} ({rel}), who is not a contact")
        elif not have & ({rel} | ({"partner", "spouse"} if rel in ("partner", "spouse") else set())):
            add("contacts.named_relation", f"the texts call {name} {rel}, the contact is {sorted(have)}")


def check_labels(p: dict, add) -> None:
    """Job titles and employers are resolved for the persona's sex; the self-employed work for their own
    business."""
    for field in ("occupation", "employer"):
        if p.get(field) and UNRESOLVED_GENDER.search(p[field]):
            add("labels.title", f"{field} '{p[field]}' has an unresolved gender form")
    pool = get_locale(p["locale"]).archetype_job_titles.get(p.get("archetype"), []) if p.get("locale") else []
    if p.get("occupation") and masculine_title_for_woman(p["occupation"], p.get("sex"), pool):
        add("labels.gender", f"occupation '{p['occupation']}' is the masculine form for a woman")
    arch = DEFAULT_GEN_CONFIG.archetypes.get(p.get("archetype"), {})
    if arch.get("employer_type") == "self_employed":
        emp = p.get("employer") or ""
        if not emp or STATUS_EMPLOYERS.match(emp) or emp == p.get("occupation"):
            add("labels.employer", f"self-employed employer '{emp}' is not the persona's own business")


def _employer_types(cc: str, employer: str) -> set[str]:
    return {t for t, pool in get_locale(cc).employer_pools.items() if employer in pool}


def check_occupation_sector(p: dict, add, cfg: dict) -> None:
    """The job title is one the employer's sector has (``realism.title_sectors``)."""
    if not p.get("employer") or not p.get("occupation"):
        return
    types = _employer_types(p["locale"], p["employer"])
    if types and not any(title_fits(p["occupation"], t, cfg) for t in types):
        add("occupation.sector", f"{p['occupation']} at {p['employer']} ({'/'.join(sorted(types))})")


def check_commute_duration(p: dict, add, cfg: dict) -> None:
    """A walk is at most the walking distance; the commute speed lies in its mode's band."""
    c = p["consistency"]
    if c.get("commute_mode") and c.get("commute_m"):
        why = commute_problem(c["commute_mode"], c["commute_m"], c.get("commute_s") or 0.0, cfg)
        if why:
            add("commute.duration", why)


def check_name_origin(p: dict, add) -> None:
    """An expat is named from the origin's pool, a local from the locale's names; no title on the name."""
    if not p.get("name"):
        return
    lc = get_locale(p["locale"])
    why = name_origin_problem(p["name"], p.get("nationality"), lc.country_code, lc.faker_locale, p.get("sex"))
    if why:
        add("names.origin", why)


def check_drug_class(p: dict, add, cfg: dict) -> None:
    """No two medications of one therapeutic class at once."""
    by_class = defaultdict(list)
    for m in p.get("medications", []):
        by_class[drug_class(m, cfg)].append(m)
    for cls, meds in sorted(by_class.items()):
        if len(meds) > 1:
            add("health.drug_class", f"{len(meds)} drugs of class {cls}: {meds}")


def check_work_grounding(p: dict, add, cfg: dict) -> None:
    """Most colleague replies name one of the persona's records: a calendar meeting, a document or the
    project (``realism.work_body_grounded_share``)."""
    c = p["consistency"]
    replies = [e for e in c["emails"] if e["category"] == "work" and e["body"] and e.get("sender_name")
               and not work_notice(e["subject"]) and not _NOTES_FROM.search(e["body"])]
    if len(replies) < 10:
        return
    records = ({e["name"].split(" (")[0] for e in c["events"] if e["cat"] == "work"}
               | {d["name"] for d in c.get("documents", [])} | set(c.get("projects", [])))
    records = {r for r in records if len(r) > 3}
    grounded = sum(1 for e in replies if any(r in e["body"] for r in records))
    share = cfg.get("work_body_grounded_share", 0.6)
    if grounded < share * len(replies) - 0.5:
        add("email.work_grounding", f"{grounded} of {len(replies)} colleague replies name a record (minimum {share:.0%})")


def check_work_volume(p: dict, add, cfg: dict) -> None:
    """Work mail threads per year at most the occupation's cap (``realism.work_mail_per_year``)."""
    years = max(1, DEFAULT_GEN_CONFIG.timeline_window) / 365.0
    n = sum(1 for e in p["consistency"]["emails"] if e["category"] == "work") / years
    cap = work_mail_cap(p.get("occupation"), p.get("archetype"), cfg)
    if n > cap + 0.5:
        add("email.work_volume", f"{n:.0f} work threads per year, cap {cap} for {p.get('occupation')}")


def check_consistency(p: dict, add) -> None:
    """Add the consistency violations of persona ``p`` (the coherence audit's extract) through ``add``."""
    if not p.get("consistency"):
        return
    cfg = DEFAULT_GEN_CONFIG.realism
    check_email(p, add, cfg)
    check_work_mail(p, add, cfg)
    check_contacts(p, add, cfg)
    check_finance(p, add, cfg)
    check_calendar(p, add, cfg)
    check_meeting_clones(p, add, cfg)
    check_car(p, add, cfg)
    check_narrative_numbers(p, add)
    check_narrative_wording(p, add)
    check_narrative_shape(p, add)
    check_labels(p, add)
    check_partner_and_relatives(p, add)
    check_employer_city(p, add, cfg)
    check_documents(p, add)
    check_clinics(p, add)
    check_scores(p, add)
    check_payment_visits(p, add, cfg)
    check_occupation_sector(p, add, cfg)
    check_commute_duration(p, add, cfg)
    check_name_origin(p, add)
    check_drug_class(p, add, cfg)
    check_work_grounding(p, add, cfg)
    check_work_volume(p, add, cfg)
