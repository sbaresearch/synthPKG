# QA benchmark audit (GPT auditor)

**Summary.** An independent GPT auditor, shown the question, the gold answer and the relevant persona-graph triples but not the gold query, agreed on 108 of 141 sampled items (47 templates x 3), flagged 0 as wrong after re-checking with complete evidence, and could not judge 33 (23%, mostly aggregate templates) because the evidence exceeded its context cap; first-pass results were 69 agree, 15 disagree, 57 unanswerable, and a seeded sample of 20 first-pass agrees re-checked with complete evidence gave 3 flips (95% CI [0.032, 0.379]).

## Scope and limits

- Scope: consistency between the question wording, the gold answer and the persona graph. The auditor never sees the gold SPARQL in any round, so query semantics are not audited (the gold queries are checked separately by `qa_gold_check`).
- One auditor only: provider `azure`, model `gpt-6.1-sol`, deployment `gpt-6.1-sol`, reasoning effort `low`, max_tokens 1500, one sample per item. Templates were written and checked with Claude, so this is a cross-family check, not ground truth; there is no inter-run agreement figure beyond the stability sample below.
- Sample: 141 items = 47 templates x up to 3 gated questions of SynthPKG-60 (seed 0).
- Round 1: query-driven excerpt capped at 200 Turtle lines. Round 2: the 72 items that were `unanswerable` or `disagree` in round 1 were re-audited with complete evidence (every triple of the query's predicates plus type/label/date triples of the entities involved; cap 2000 lines). The final verdict is the round 2 verdict where it exists, else round 1.
- Round 2 was asymmetric (only non-agree items got complete evidence), so it can remove disagrees but not add them. The stability sample below measures that.

## Totals

| verdict | round 1 | final |
|---|---|---|
| agree | 69 | 108 |
| disagree | 15 | 0 |
| unanswerable | 57 | 33 |
| parse_error | 0 | 0 |

Of the 15 round-1 disagrees, round 2 turned 5 into agree and 10 into unanswerable (evidence truncated); none was confirmed.

Disagree rate over judgeable items only: 0/108 = 0.000, Clopper-Pearson 95% CI [0.000, 0.034]. This does not cover the 33 unjudgeable items.

**33 of 141 items (23%) could not be judged and are effectively unaudited.** In every case the cause is truncation: the complete evidence exceeded the 2000-line cap (aggregate, count and ASK templates over hundreds of triples), not question ambiguity. Templates affected: behaviour_which, behaviour_why, t05, t11, t13, t24, t28, t30, t31, t39, t44, t51, t52, t56, t60, t61.

## Agree stability sample

20 round-1 agree items (seed 0, spread over templates) were re-audited with complete evidence: 17 stayed agree, 0 flipped to disagree, 3 to unanswerable. Flip rate 3/20 = 0.150, Clopper-Pearson 95% CI [0.032, 0.379].
- flipped: t51 `persona_001_qa_51_0` (DE_remote_employee/persona_001) to unanswerable, truncated=True: The excerpt shows recurring events with Mathias as an attendee, but provides no meeting titles. It therefore cannot establish whether any recurring meeting is titled "Daily Standup (Webex)".
- flipped: t03 `persona_001_qa_3` (US_student/persona_001) to unanswerable, truncated=False: The graph records five psychiatric appointments, but does not link any appointments to the named clinics, so it cannot establish which clinic Matthew visits most. Psychiatric is the most frequent appointment specialty, which is not necessarily the specialty of the most-visited clinic.
- flipped: t23 `persona_001_qa_23` (US_student/persona_001) to unanswerable, truncated=False: The excerpt contains no commute information, but it may be truncated. Absence of a commute pattern in this excerpt does not establish that Matthew Wright has no recorded commute pattern.

## Per template (final verdicts)

| template | agree | disagree | unanswerable | parse_error |
|---|---|---|---|---|
| behaviour_which | 0 | 0 | 3 | 0 |
| behaviour_why | 0 | 0 | 3 | 0 |
| t00 | 3 | 0 | 0 | 0 |
| t01 | 3 | 0 | 0 | 0 |
| t02 | 3 | 0 | 0 | 0 |
| t03 | 3 | 0 | 0 | 0 |
| t05 | 2 | 0 | 1 | 0 |
| t06 | 3 | 0 | 0 | 0 |
| t07 | 3 | 0 | 0 | 0 |
| t09 | 3 | 0 | 0 | 0 |
| t10 | 3 | 0 | 0 | 0 |
| t11 | 0 | 0 | 3 | 0 |
| t13 | 0 | 0 | 3 | 0 |
| t15 | 3 | 0 | 0 | 0 |
| t16 | 3 | 0 | 0 | 0 |
| t18 | 3 | 0 | 0 | 0 |
| t19 | 3 | 0 | 0 | 0 |
| t20 | 3 | 0 | 0 | 0 |
| t21 | 3 | 0 | 0 | 0 |
| t22 | 3 | 0 | 0 | 0 |
| t23 | 3 | 0 | 0 | 0 |
| t24 | 0 | 0 | 3 | 0 |
| t25 | 3 | 0 | 0 | 0 |
| t26 | 3 | 0 | 0 | 0 |
| t28 | 1 | 0 | 2 | 0 |
| t30 | 1 | 0 | 2 | 0 |
| t31 | 2 | 0 | 1 | 0 |
| t35 | 3 | 0 | 0 | 0 |
| t39 | 2 | 0 | 1 | 0 |
| t44 | 1 | 0 | 2 | 0 |
| t45 | 3 | 0 | 0 | 0 |
| t46 | 3 | 0 | 0 | 0 |
| t47 | 3 | 0 | 0 | 0 |
| t48 | 3 | 0 | 0 | 0 |
| t49 | 3 | 0 | 0 | 0 |
| t50 | 3 | 0 | 0 | 0 |
| t51 | 2 | 0 | 1 | 0 |
| t52 | 2 | 0 | 1 | 0 |
| t53 | 3 | 0 | 0 | 0 |
| t54 | 3 | 0 | 0 | 0 |
| t55 | 3 | 0 | 0 | 0 |
| t56 | 1 | 0 | 2 | 0 |
| t57 | 3 | 0 | 0 | 0 |
| t58 | 3 | 0 | 0 | 0 |
| t59 | 3 | 0 | 0 | 0 |
| t60 | 1 | 0 | 2 | 0 |
| t61 | 0 | 0 | 3 | 0 |


## Templates with a final disagree (0)

## Still unanswerable (33)

- behaviour_which `persona_001_qa_behaviour_0` (truncated, 1963 lines): The excerpt does not identify any node as "technology news" or link it to Gloria Paier's activities. The order_6 motivatedBy entertainment_0 triple lacks labels establishing either the motivation or an Apple Store AT activity.
- behaviour_which `persona_001_qa_behaviour_0` (truncated, 1960 lines): The excerpt links three orders to a dietary node, but does not identify that node as “low-sodium” or provide details identifying the orders. It therefore does not establish which activities are explained by “low-sodium” or support Amazon.fr as the answer.
- behaviour_which `persona_001_qa_behaviour_1` (truncated, 1957 lines): The excerpt links the workshops and an Amazon.com order to persona_001_goal_0, but does not give that goal's description. Thus it cannot establish that these activities are explained by the quoted watercolor goal.
- behaviour_why `persona_001_qa_behaviour_0` (truncated, 1960 lines): The excerpt records visited places but provides no motivating habit, preference, or rule for visiting Andritzer Obst- und Naschgarten. It therefore does not support the benchmark answer about managing running sessions around conference commitments.
- behaviour_why `persona_001_qa_behaviour_0` (truncated, 1960 lines): The excerpt records visits but provides no motivating habit, preference, or rule, and does not identify which place is Kraft Arena Bremen. Thus the benchmark answer cannot be verified from the graph shown.
- behaviour_why `persona_001_qa_behaviour_0` (truncated, 1981 lines): The excerpt links some park visits to persona_001_constraint_may_do_1, but does not record that rule's content or identify which park is Crease Park. Thus the proposed motivating rule cannot be verified from the excerpt.
- t05 `persona_001_qa_5` (truncated, 1992 lines): The linked salary fact has schema:price 73696.0, but the graph does not specify whether this amount is annual or covers another period. Thus the annual salary cannot be established from the excerpt alone.
- t11 `persona_001_qa_11` (truncated, 1966 lines): The excerpt identifies work events attended by persona_001 but provides no names for those events or a name linking persona_001 to Lissi Reichmann. Email subjects mention some meeting topics, but they do not establish the complete meeting list or the platform-specific variants in the benchmark answer.
- t11 `persona_001_qa_11` (truncated, 1962 lines): The excerpt identifies work events and their attendees but provides no names for those events or a name identifying persona_001 as Joanna Davies. Email subjects mention some meeting titles, but they do not establish the complete meeting list or the platform-specific variants in the benchmark answer.
- t11 `persona_001_qa_11` (truncated, 1966 lines): The excerpt identifies work-category events and their attendees but provides no meeting names or conferencing platforms for those events. Email subjects mention some meeting titles, but they do not establish the complete list or the platform-specific variants in the benchmark answer.
- t13 `persona_001_qa_13` (truncated, 1929 lines): The excerpt provides no stored start date-time values for the calendar events, so their latest start cannot be determined. It therefore does not establish that “Weekly Client Call (Webex)” is the correct title.
- t13 `persona_001_qa_13` (truncated, 1981 lines): The excerpt lists event titles and attendees but contains no stored start date-time values. Therefore, it cannot establish which event has the latest start or verify “Supplier Order Review”.
- t13 `persona_001_qa_13` (truncated, 1893 lines): The excerpt contains no stored event start date-time values, so the latest start and any title tie-break cannot be determined. The benchmark answer therefore cannot be verified from this graph excerpt.
- t24 `persona_001_qa_24` (truncated, 1657 lines): The excerpt explicitly records commute_arrive, commute_depart, and commute_return, but is truncated before the visitPurpose values for other visits. The remaining benchmark purposes and the completeness of its list cannot be verified from visit identifiers alone.
- t24 `persona_001_qa_24` (truncated, 1891 lines): The excerpt explicitly records commute_arrive, commute_depart, and commute_return as visit purposes, but it is truncated before the purpose statements for other visits. The remaining benchmark values and the completeness of its list cannot be verified from visit identifiers alone.
- t24 `persona_001_qa_24` (truncated, 1858 lines): The excerpt explicitly records commute_arrive, commute_depart, and commute_return, but is truncated before the visitPurpose values for the other visits. Therefore, the remaining purposes in the benchmark answer and its completeness cannot be verified from the graph shown.
- t28 `persona_001_qa_28` (truncated, 1941 lines): The excerpt lists email-thread senders but does not establish that Lissi Reichmann is the recipient of those emails. It also omits sender information for many linked threads, so the highest sender count cannot be determined reliably.
- t28 `persona_001_qa_28` (truncated, 1932 lines): The excerpt is truncated and omits sender information for many listed email threads, so it cannot establish the highest email count or resolve ties. It also does not explicitly identify George Johnson as the recipient of these emails.
- t30 `persona_001_qa_30` (truncated, 1884 lines): The excerpt is truncated and omits most email subjects, so the benchmark's full contact list cannot be verified for correctness or completeness. Several listed contacts are visibly named in subjects, but others could only be confirmed from the omitted portion.
- t30 `persona_001_qa_30` (truncated, 1872 lines): The excerpt is truncated and omits most email subjects, so the full set of matching contacts cannot be determined. Several benchmark entries, including Dr. Agnes Jäntsch and Dan Bolzmann, have no matching first-name occurrence in the subjects shown, but could match omitted subjects.
- t31 `persona_001_qa_31` (truncated, 1814 lines): The excerpt provides work-event categories and attendees but no titles for those work calendar events, so first-name occurrences in their titles cannot be checked. Names appearing in email subjects do not establish the titles of the calendar events.
- t39 `persona_001_qa_39` (truncated, 1974 lines): The excerpt shows recurring events attended by persona_001, but does not establish that they are work meetings. It also provides no transaction category 'salary', so the conjunction required for 'yes' cannot be verified.
- t44 `persona_001_qa_44` (truncated, 1951 lines): The excerpt omits the titles of the work calendar events, so their first-name matches cannot be checked. Email subjects alone do not establish the complete union of contacts needed to verify the answer 39.
- t44 `persona_001_qa_44` (truncated, 1798 lines): The excerpt omits the titles of the work events and appears to include only part of the email subjects, so the complete number of matching contacts cannot be determined. Attendee links do not establish that a contact's first name occurs in an event title.
- t51 `persona_001_qa_51_1` (truncated, 1995 lines): The graph lists an appointment titled "Psychiatry – Therapy Session" with Leah as an attendee, but gives no recurrence status for it. Some recurring events also lack titles, so the excerpt does not establish that no recurring meeting has this title.
- t52 `persona_001_qa_52_0` (truncated, 1852 lines): The excerpt omits creation dates for many linked email threads and provides no health-related classifications or content. Thus it cannot establish whether any health-related emails were created in April 2025.
- t56 `persona_001_qa_56_0` (truncated, 1995 lines): The dated medical appointments shown are outside January, but the primary-care wellness appointment has no date. The excerpt also provides no dates or pharmacy classifications for the transactions, so it cannot establish whether both occurred in January 2024.
- t56 `persona_001_qa_56_0` (truncated, 1845 lines): The graph confirms a psychiatric appointment on 2024-09-16 at 13:00. However, the September pharmacy-named nodes have only visit start dates; no triples establish a pharmacy transaction and its date, so the conjunction cannot be confirmed from the excerpt.
- t60 `persona_001_qa_60_1` (truncated, 1778 lines): The excerpt shows events with persona_001 as an attendee and many linked location visits, but it gives no visit a recorded purpose of "language_school". Therefore the required combination cannot be confirmed from the excerpt.
- t60 `persona_001_qa_60_1` (truncated, 1697 lines): The excerpt records calendar-event attendance but does not provide visitPurpose values for many of the linked location visits. Because those visits could have the purpose "toy_shop", the excerpt does not establish the benchmark's negative answer.
- t61 `persona_001_qa_61_0` (truncated, 1928 lines): The excerpt shows email-thread links but omits titles for some linked threads, and it provides no calendar-event titles or categories establishing whether a 'Family dinner' work event exists. Thus the benchmark's negative answer cannot be verified from this truncated graph.
- t61 `persona_001_qa_61_1` (truncated, 1803 lines): The excerpt shows email threads about Project Lantern architecture review, but no calendar event with the specified title and category 'work'. Because the excerpt may be truncated and lacks event titles and categories, the benchmark's affirmative answer cannot be verified.
- t61 `persona_001_qa_61_1` (truncated, 1957 lines): The excerpt shows events with the exact requested title and a related email thread, but it does not specify that either event has category 'work'. Thus the required conjunction cannot be confirmed from the excerpt.
