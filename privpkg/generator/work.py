"""Generate work-domain triples from persona + narrative."""
from __future__ import annotations

import datetime
import random
import re
from rdflib import Graph, Literal, RDF, XSD

from privpkg.namespaces import DATA, SCHEMA, PRIVPKG, PROV
from privpkg.generator.personas import Persona
from privpkg.generator.narrative import PersonaNarrative
from privpkg.generator.mentions import emit_mention
from privpkg.generator.realism import doc_duplicates, doc_named_date, doc_topic

_ARCHETYPE_SKILLS: dict[str, list[str]] = {
    "academic_researcher":  ["research", "academic_writing", "statistical_analysis", "peer_review"],
    "healthcare_worker":    ["clinical_assessment", "patient_care", "medical_documentation"],
    "remote_employee":      ["project_management", "remote_collaboration", "agile"],
    "student":              ["research", "academic_writing", "critical_thinking"],
    "freelancer":           ["client_management", "invoicing", "self_organisation"],
    "frequent_traveler":    ["cross_cultural_communication", "logistics_planning"],
    "retiree":              ["mentoring", "advisory"],
    "gig_worker":           ["navigation", "time_management", "customer_service"],
    "parent_caregiver":     ["multitasking", "project_management", "time_management"],
    "tradesperson":         ["technical_installation", "problem_solving", "client_communication"],
    "entrepreneur":         ["leadership", "fundraising", "strategic_planning", "product_development"],
    "expat":                ["cross_cultural_communication", "adaptability", "language_skills"],
}

# Additional archetype-specific work product documents generated beyond narrative docs.
# Each entry: filename, about (keyword-rich for skill extraction), confidential flag.
_WORK_PRODUCT_LIBRARY: dict[str, list[dict]] = {
    "academic_researcher": [
        {"filename": "lecture_slides.pptx",       "about": "teaching lecture course material seminar", "confidential": False},
        {"filename": "referee_report.txt",         "about": "journal peer review referee report feedback", "confidential": False},
        {"filename": "meeting_minutes.docx",       "about": "group meeting minutes notes action items", "confidential": False},
        {"filename": "lab_protocol.md",            "about": "experiment laboratory protocol procedure methodology", "confidential": False},
        {"filename": "travel_grant_app.pdf",       "about": "conference travel grant application funding", "confidential": False},
        {"filename": "budget_forecast.xlsx",       "about": "project budget forecast financial planning resources", "confidential": True},
        {"filename": "collab_agreement.pdf",       "about": "collaboration research agreement contract partner", "confidential": True},
        {"filename": "thesis_feedback.pdf",        "about": "PhD student thesis chapter feedback supervision", "confidential": True},
        {"filename": "ethics_submission.pdf",      "about": "ethics committee submission protocol approval", "confidential": False},
        {"filename": "code_review_notes.txt",      "about": "code review comments software analysis quality", "confidential": False},
    ],
    "remote_employee": [
        {"filename": "architecture_notes.md",      "about": "system architecture design notes technical", "confidential": True},
        {"filename": "sprint_retro.md",            "about": "sprint retrospective notes agile improvement", "confidential": False},
        {"filename": "incident_report.pdf",        "about": "incident post-mortem root cause analysis", "confidential": True},
        {"filename": "tech_debt_backlog.xlsx",     "about": "technical debt backlog prioritisation tracking", "confidential": False},
        {"filename": "onboarding_guide.pdf",       "about": "team onboarding documentation knowledge transfer", "confidential": False},
        {"filename": "pr_review_notes.txt",        "about": "pull request review code feedback development", "confidential": False},
        {"filename": "quarterly_okrs.docx",        "about": "quarterly OKR objectives key results planning", "confidential": True},
        {"filename": "vendor_comparison.xlsx",     "about": "vendor evaluation comparison procurement decision", "confidential": True},
    ],
    "frequent_traveler": [
        {"filename": "expense_report.xlsx",        "about": "travel expense report reimbursement finance", "confidential": False},
        {"filename": "client_brief.pdf",           "about": "client brief requirements engagement proposal", "confidential": True},
        {"filename": "territory_plan.pptx",        "about": "sales territory plan targets pipeline revenue", "confidential": True},
        {"filename": "deal_notes.docx",            "about": "deal negotiation notes client relationship CRM", "confidential": True},
        {"filename": "itinerary.pdf",              "about": "business travel itinerary schedule logistics", "confidential": False},
        {"filename": "meeting_prep.docx",          "about": "client meeting preparation agenda talking points", "confidential": False},
        {"filename": "qbr_slides.pptx",            "about": "quarterly business review presentation results", "confidential": True},
    ],
    "student": [
        {"filename": "essay_draft.docx",           "about": "academic essay draft writing coursework assignment", "confidential": False},
        {"filename": "study_notes.pdf",            "about": "lecture study notes revision exam preparation", "confidential": False},
        {"filename": "lab_report.pdf",             "about": "laboratory report experiment results analysis", "confidential": False},
        {"filename": "dissertation_outline.docx",  "about": "dissertation thesis outline structure proposal", "confidential": False},
        {"filename": "reading_list.txt",           "about": "course reading list bibliography references", "confidential": False},
        {"filename": "group_project_notes.docx",   "about": "group project collaboration notes assignment", "confidential": False},
    ],
    "healthcare_worker": [
        {"filename": "shift_handover_notes.pdf",   "about": "clinical shift handover patient notes care", "confidential": True},
        {"filename": "cpd_certificate.pdf",        "about": "continuing professional development CPD certificate training", "confidential": False},
        {"filename": "protocol_update.pdf",        "about": "clinical protocol update procedure guideline", "confidential": False},
        {"filename": "incident_form.pdf",          "about": "clinical incident reporting form safety quality", "confidential": True},
        {"filename": "ward_rota.xlsx",             "about": "ward shift rota scheduling staffing plan", "confidential": False},
        {"filename": "audit_report.pdf",           "about": "clinical audit quality improvement report", "confidential": False},
        {"filename": "training_record.pdf",        "about": "mandatory training record compliance certificate", "confidential": False},
    ],
    "retiree": [
        {"filename": "pension_statement.pdf",      "about": "pension annual statement retirement income", "confidential": True},
        {"filename": "volunteer_schedule.docx",    "about": "volunteer schedule community activity planning", "confidential": False},
        {"filename": "club_membership.pdf",        "about": "club membership association social activity", "confidential": False},
        {"filename": "travel_itinerary.pdf",       "about": "leisure travel itinerary holiday planning", "confidential": False},
        {"filename": "family_archive.pdf",         "about": "family history archive memories photos", "confidential": False},
    ],
    "freelancer": [
        {"filename": "invoice_template.xlsx",      "about": "client invoice billing payment freelance", "confidential": False},
        {"filename": "contract_template.docx",     "about": "freelance contract agreement terms client", "confidential": True},
        {"filename": "portfolio.pdf",              "about": "work portfolio showcase projects clients", "confidential": False},
        {"filename": "tax_records.xlsx",           "about": "tax self-assessment records income expenses", "confidential": True},
        {"filename": "client_brief.docx",          "about": "client brief requirements specification project", "confidential": True},
        {"filename": "project_proposal.pdf",       "about": "project proposal scope deliverables timeline", "confidential": False},
        {"filename": "time_tracker.xlsx",          "about": "time tracking billable hours project management", "confidential": False},
    ],
    "gig_worker": [
        {"filename": "earnings_summary.pdf",       "about": "platform earnings summary income tax declaration", "confidential": True},
        {"filename": "vehicle_checklist.pdf",      "about": "vehicle maintenance checklist safety inspection", "confidential": False},
        {"filename": "route_plan.pdf",             "about": "delivery route plan logistics schedule", "confidential": False},
        {"filename": "insurance_cert.pdf",         "about": "vehicle insurance certificate commercial policy", "confidential": True},
    ],
    "parent_caregiver": [
        {"filename": "school_contacts.pdf",        "about": "school contact list teacher administrator parent", "confidential": False},
        {"filename": "childcare_schedule.xlsx",    "about": "childcare schedule pickup drop-off after school", "confidential": False},
        {"filename": "medical_consent.pdf",        "about": "child medical consent form emergency healthcare", "confidential": True},
        {"filename": "budget_household.xlsx",      "about": "household family budget expenses income planning", "confidential": True},
        {"filename": "extracurricular_plan.pdf",   "about": "child extracurricular activities schedule sports", "confidential": False},
    ],
    "tradesperson": [
        {"filename": "job_quote.pdf",              "about": "client job quote estimate materials labour cost", "confidential": False},
        {"filename": "invoice.pdf",               "about": "client invoice billing payment completed work", "confidential": False},
        {"filename": "materials_order.xlsx",       "about": "materials order list supplier procurement", "confidential": False},
        {"filename": "certification.pdf",          "about": "trade certification qualification licence safety", "confidential": False},
        {"filename": "site_risk_assessment.pdf",   "about": "construction site risk assessment health safety", "confidential": False},
        {"filename": "warranty_record.pdf",        "about": "work warranty guarantee record client", "confidential": False},
    ],
    "entrepreneur": [
        {"filename": "cap_table.xlsx",             "about": "company cap table equity ownership shareholders", "confidential": True},
        {"filename": "investor_update.pdf",        "about": "monthly investor update metrics traction growth", "confidential": True},
        {"filename": "product_roadmap.pptx",       "about": "product roadmap features timeline development milestones", "confidential": True},
        {"filename": "hiring_pipeline.xlsx",       "about": "recruitment hiring pipeline candidates interview", "confidential": True},
        {"filename": "competitive_analysis.pdf",   "about": "market competitive analysis landscape positioning", "confidential": True},
        {"filename": "pitch_deck.pptx",            "about": "investor pitch slides product traction market strategy", "confidential": True},
        {"filename": "legal_compliance.pdf",       "about": "legal compliance checklist regulatory requirements", "confidential": True},
        {"filename": "ops_playbook.docx",          "about": "operations playbook process documentation SOPs", "confidential": False},
    ],
    "expat": [
        {"filename": "visa_renewal.pdf",           "about": "visa renewal application immigration documentation", "confidential": True},
        {"filename": "tax_residency.pdf",          "about": "tax residency certificate dual taxation treaty", "confidential": True},
        {"filename": "relocation_checklist.docx",  "about": "relocation checklist moving logistics administration", "confidential": False},
        {"filename": "remittance_record.xlsx",     "about": "international money transfer remittance record family", "confidential": True},
        {"filename": "expat_benefits.pdf",         "about": "expatriate benefits package contract housing allowance", "confidential": True},
        {"filename": "language_progress.pdf",      "about": "language learning progress certificate achievement", "confidential": False},
    ],
}

# A student outside the laboratory fields writes a case study instead of a lab report.
_CASE_STUDY = {"filename": "case_study.docx", "about": "seminar case study analysis coursework",
               "confidential": False}

_MEETING_SKILLS: dict[str, str] = {
    "work":      "project_management",
    "technical": "technical_analysis",
    "review":    "peer_review",
    "planning":  "strategic_planning",
}

_STOP_WORDS = frozenset({"the", "a", "an", "and", "or", "of", "in", "for",
                          "on", "with", "to", "is", "this", "that", "it"})


def document_date(filename: str, start: datetime.date, end: datetime.date,
                  rng: random.Random) -> datetime.date:
    """A modification date in the window, not before the month the file name states (when that month
    lies in the window)."""
    lo = start
    named = doc_named_date(filename)
    if named is not None and start <= named <= end:
        lo = named
    return lo + datetime.timedelta(days=rng.randint(0, max(0, min((end - lo).days, 60 if named else 10**6))))


def _lab_ok(persona: Persona) -> bool:
    """Lab reports only for students of a laboratory field (every other archetype keeps them)."""
    if persona.archetype != "student":
        return True
    from privpkg.generator.phases import _infer_field
    return _infer_field(persona) in persona.generation_config.realism.get("lab_fields", [])


def narrative_documents(persona: Persona, narrative: PersonaNarrative) -> tuple[list[tuple[int, dict]], list[frozenset]]:
    """The writer's documents the work domain records, as (index, document): the first of each topic
    (the health document's topic is taken), a lab report only in a laboratory field; and the topics
    taken, so the template library skips the topics a writer document covers."""
    lab_ok = _lab_ok(persona)
    health_name = (getattr(narrative, "health_doc", None) or {}).get("filename")
    topics: list[frozenset] = [doc_topic(health_name)] if health_name else []
    kept: list[tuple[int, dict]] = []
    for i, doc in enumerate(narrative.documents):
        if "filename" not in doc:
            continue
        if not lab_ok and re.search(r"(?i)lab(oratory)?[ _]report", doc["filename"]):
            doc = _CASE_STUDY      # no lab reports outside the laboratory fields
        topic = doc_topic(doc["filename"])
        if doc_duplicates(topic, topics):
            continue
        topics.append(topic)
        kept.append((i, doc))
    return kept, topics


def _library(persona: Persona) -> list[dict]:
    """The archetype's work product library (a case study for a lab report outside the lab fields)."""
    lib = _WORK_PRODUCT_LIBRARY.get(persona.archetype, [])
    if not _lab_ok(persona):
        lib = [_CASE_STUDY if t["filename"] == "lab_report.pdf" else t for t in lib]
    return lib


def work_documents(persona: Persona, narrative: PersonaNarrative) -> list[str]:
    """File names of the work documents the work domain records (the writer's, without personal or
    health documents, then the library's not covered by them): what a colleague's mail can cite."""
    from privpkg.generator.realism import health_text
    cfg = persona.generation_config.realism
    personal = re.compile(cfg.get("personal_doc_pattern", "(?!x)x"))
    kept, topics = narrative_documents(persona, narrative)
    names = [d["filename"] for _, d in kept
             if not personal.search(d["filename"]) and not health_text(d["filename"].replace("_", " "), cfg)]
    for tmpl in _library(persona):
        topic = doc_topic(tmpl["filename"])
        if not doc_duplicates(topic, topics):
            topics.append(topic)
            if not personal.search(tmpl["filename"]):
                names.append(tmpl["filename"])
    return names


def add_work(g: Graph, persona: Persona, narrative: PersonaNarrative,
             include_confidential: bool = False,
             ann_graph: Graph | None = None,
             project_uri=None,
             project_name: str | None = None) -> None:
    """Work-domain triples.

    Projects: the confidential project (personas flagged with
    persona.confidential_project) stays private-truth-only, as before. A
    non-confidential narrative project is promoted to an OBSERVED
    schema:Project entity (project_uri/project_name, minted by the caller) so
    documents, emails, and meetings can link to it via synthpkg:involvesEntity.
    """
    gc     = persona.generation_config
    person = DATA[persona.id]
    base   = gc.timeline_anchor + datetime.timedelta(days=persona.appt_offset_days)
    rng    = random.Random(persona.seed + 999)

    if include_confidential and persona.confidential_project:
        proj_name = narrative.project_name or persona.confidential_project
        project   = DATA[f"{persona.id}_project_confidential"]
        g.add((person, SCHEMA["memberOf"], project))
        g.add((project, RDF.type, SCHEMA["Project"]))
        g.add((project, SCHEMA["name"], Literal(proj_name, lang="en")))
        g.add((project, PRIVPKG["confidentialityLevel"],
               Literal("high", datatype=XSD.string)))
        g.add((project, PRIVPKG["isConfidential"],
               Literal(True, datatype=XSD.boolean)))

    if project_uri is not None and project_name:
        g.add((person, SCHEMA["memberOf"], project_uri))
        g.add((project_uri, RDF.type, SCHEMA["Project"]))
        g.add((project_uri, SCHEMA["name"], Literal(project_name, lang="en")))

    _proj_cfg = getattr(gc, "projects", {}) or {}
    doc_link_frac = _proj_cfg.get("doc_involves_fraction", 0.30)

    health_re = re.compile(r"(?i)health|medic|diagnos|migraine|anxiety|diabet|hypertens|depress|insomnia|"
                           r"therap|symptom|prescription|clinic")

    def _write_doc(doc_node, filename, about, mod_date_str, confidential=False):
        g.add((person, PRIVPKG["hasDocument"], doc_node))
        g.add((doc_node, RDF.type, SCHEMA["DigitalDocument"]))
        g.add((doc_node, SCHEMA["name"],
               Literal(filename, lang="en")))
        g.add((doc_node, SCHEMA["about"],
               Literal(about, lang="en")))
        g.add((doc_node, SCHEMA["dateModified"],
               Literal(mod_date_str, datatype=XSD.date)))
        sensitivity = "confidential" if confidential else "normal"
        g.add((doc_node, PRIVPKG["documentSensitivity"],
               Literal(sensitivity, datatype=XSD.string)))
        if confidential:
            g.add((doc_node, PRIVPKG["isConfidential"],
                   Literal(True, datatype=XSD.boolean)))
        # Cross-domain project link. A Mention is emitted only when the
        # generator actually interpolated the project name into the text —
        # most library docs carry no name, and correctly get no Mention.
        if project_uri is not None and project_name and not health_re.search(f"{filename} {about}"):
            # a health document is never linked to a (shared) project
            named_field = None
            if project_name in filename:
                named_field = SCHEMA["name"]
            elif project_name in about:
                named_field = SCHEMA["about"]
            if named_field is not None:
                g.add((doc_node, PRIVPKG["involvesEntity"], project_uri))
                # referential link: the document is about the project ENTITY,
                # alongside the literal topic bag (used by the lexical metrics)
                g.add((doc_node, SCHEMA["about"], project_uri))
                if ann_graph is not None:
                    emit_mention(ann_graph, doc_node, named_field, project_uri,
                                 project_name, "deterministic", 0)
            elif rng.random() < doc_link_frac:
                g.add((doc_node, PRIVPKG["involvesEntity"], project_uri))
                g.add((doc_node, SCHEMA["about"], project_uri))


    # Observable documents from narrative: one per topic, dated across the window (on or after the
    # month the file name states).
    date_rng = random.Random(f"documents:{persona.seed}")
    end = base + datetime.timedelta(days=gc.timeline_window)
    kept, topics = narrative_documents(persona, narrative)
    for i, doc in kept:
        doc_node = DATA[f"{persona.id}_doc_{i}"]
        mod_date = document_date(doc["filename"], base, end, date_rng).isoformat()
        _write_doc(doc_node, doc["filename"], doc.get("about", ""),
                   mod_date, confidential=(doc.get("sensitivity") == "confidential"))

    # Archetype-specific work product library (beyond narrative docs)
    for j, tmpl in enumerate(_library(persona)):
        doc_node = DATA[f"{persona.id}_work_doc_{j}"]
        day_offset = rng.randint(0, gc.timeline_window - 1)
        mod_date = (base + datetime.timedelta(days=day_offset)).isoformat()[:10]
        topic = doc_topic(tmpl["filename"])
        if doc_duplicates(topic, topics):
            continue        # a writer document already covers this topic
        topics.append(topic)
        _write_doc(doc_node, tmpl["filename"], tmpl["about"],
                   mod_date, confidential=tmpl["confidential"])


def add_skills(g: Graph, persona: Persona, narrative: PersonaNarrative) -> None:
    """Write schema:knowsAbout skill triples to observed_pkg."""
    person = DATA[persona.id]

    skills: set[str] = set(_ARCHETYPE_SKILLS.get(persona.archetype, []))

    # Document-derived: extract keywords from about text
    for doc in narrative.documents:
        about = doc.get("about", "")
        for word in re.split(r"[\s,/;]+", about.lower()):
            word = word.strip("()[].")
            if len(word) > 4 and word not in _STOP_WORDS:
                skills.add(word)

    # Meeting-derived: map meeting category to skill tag
    for mtg in narrative.meetings:
        cat = mtg.get("category", "")
        skill = _MEETING_SKILLS.get(cat)
        if skill:
            skills.add(skill)

    for skill in sorted(skills):
        g.add((person, SCHEMA["knowsAbout"], Literal(skill, datatype=XSD.string)))
