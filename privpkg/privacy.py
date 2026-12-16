"""Disclosure policy: predicates that belong to the withheld layer."""
from __future__ import annotations

from privpkg.namespaces import DPV, LLMP, PRIVPKG, REL, SCHEMA

#: The disclosure policy, as an enforceable list: predicates that belong to the
#: withheld layer and must never reach ``observed_pkg``.
#:
#: This is the *declaration* of what the projections decide implicitly today
#: (via ``include_private_home=False``, via which graph an emitter is handed,
#: via split emitters). Measured against a generated dataset on 2026-09-16:
#: the first 25 of these predicates occurred in private_truth and in no observed graph; the LLMP persona and
#: behaviour predicates were added in 0.5.0 (see ``len(PRIVATE_ONLY_PREDICATES)`` for the current count).
#: LLMP properties that also serve public data (``llmp:hasLifeEvent``, ``llmp:hasPreference``)
#: are not listed; their private uses go through the ``synthpkg:`` subproperties
#: ``hasPrivateLifeEvent`` and ``hasDietaryPreference``. ``llmp:hasRelationshipEvent`` carries
#: only the private relationship status.
#: Adding one here is a policy decision, not a guess — if a future domain needs
#: to surface one observably, remove it here deliberately and say why.
PRIVATE_ONLY_PREDICATES = (
    # health — the withheld condition and everything that names it directly
    PRIVPKG["hasCondition"], PRIVPKG["onsetDate"],
    PRIVPKG["diagnosisDate"], PRIVPKG["conditionStatus"],
    PRIVPKG["severityLevel"], PRIVPKG["hasConditionPhase"],
    PRIVPKG["onsetCondition"], PRIVPKG["treatedBy"],
    PRIVPKG["hasSickLeave"], PRIVPKG["sickLeaveReason"],
    # life course and finances
    PRIVPKG["hasPrivateLifeEvent"], PRIVPKG["lifeEventType"], PRIVPKG["lifeEventDate"],
    PRIVPKG["hasSalaryIncome"], PRIVPKG["salaryMultiplier"],
    PRIVPKG["hasLoan"], PRIVPKG["loanType"],
    # relationships
    REL["lifePartnerOf"], PRIVPKG["estrangedRelativeOf"],
    PRIVPKG["supportGroupContactOf"], PRIVPKG["secretFriendOf"],
    LLMP["hasRelationshipEvent"], PRIVPKG["relationshipStatusValue"],
    # identity, affiliation, confidentiality (GDPR Art. 9 territory)
    SCHEMA["nationality"], LLMP["hasCommunity"],
    PRIVPKG["hasDietaryPreference"], LLMP["hasNationality"], LLMP["hasApparentAge"],
    LLMP["hasBirthDate"], LLMP["hasBirthEvent"],
    # behaviour pillar (add_behaviour): private only, spec section 2
    LLMP["hasGoal"], LLMP["hasNeed"], LLMP["hasTraitAssessment"],
    LLMP["hasRiskAttitude"], LLMP["hasDecisionSpeed"],
    LLMP["hasCollaborationPreference"], LLMP["usesDecisionCriterion"],
    LLMP["hasAutonomyLevel"], LLMP["hasConfidenceLevel"],
    LLMP["hasInformationSeekingLevel"], LLMP["hasPersistenceLevel"],
    LLMP["mustDo"], LLMP["mustNotDo"], LLMP["shouldDo"], LLMP["shouldNotDo"],
    LLMP["mayDo"], LLMP["hasBackstory"], LLMP["hasPersonalDescription"],
    LLMP["hasSocialDescription"], LLMP["hasBehaviorDescription"],
    PRIVPKG["confidentialityLevel"], DPV["hasPersonalDataCategory"],
)
