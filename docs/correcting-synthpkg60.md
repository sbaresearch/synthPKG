## Correcting the archived SynthPKG-60 dataset

The archived SynthPKG-60 v1.0 release (Zenodo DOI unchanged) has two modelling defects that are fixed in the generator
and, for the already published data, by a correction script:

- **Lab observation IDs revealed conditions.** 660 lab-observation IRIs (54 of the 60 personas) embedded the condition
  name, for example `persona_001_lab_anxiety_0_0`, so the identifier alone disclosed a withheld diagnosis.
- **Appointments were typed as clinics.** 460 individuals were typed both `schema:Event` and `schema:MedicalClinic`
  (653 `MedicalClinic` nodes in total: 460 appointments and 193 facilities; only 383 of the appointments follow the
  `_appt_N_M` pattern). The script drops `schema:MedicalClinic` from every node that is also a `schema:Event`; facilities
  keep their type and all location links stay.

### Command

```bash
python scripts/correct_synthpkg60.py --src data/synthpkg-60-v1.0 --dst data/synthpkg-60-v1.0-corrected
```

The script needs only the Python standard library, so it works on a plain Zenodo download. It first checks
`SHA256SUMS` and `EVALUATED-SHA256SUMS` of the source (aborts on any mismatch; `--no-verify` skips this), never writes in
place, and refuses a non-empty `--dst`. Lab IRIs become `persona_NNN_labobs_<k:05d>`, counted per persona in each archetype
directory over the sorted old IRIs. Only the exact lab-IRI pattern is renamed; unrelated strings containing `_lab_` are left
alone.

### Outputs

- the corrected tree, same layout as the original (all `.ttl`, `.nq`, `.json` files touched are listed in the counts below;
  every other file is copied byte for byte);
- `lab_iri_mapping.csv` (`archetype_dir, old_iri, new_iri`) in the output root;
- regenerated `SHA256SUMS` over the same path lists; the input `EVALUATED-SHA256SUMS` is copied unchanged as
  `EVALUATED-SHA256SUMS.original` (it no longer verifies the modified evaluated files);
- `alt_query` texts of `qa_questions.json` for t02, t03, t47 and t48 are rewritten from `schema:MedicalClinic` to the
  `schema:Event ; schema:medicalSpecialty` pattern (gold queries and gold answers are unchanged);
- counts on stdout: `{"lab_iris_renamed": 660, "appointments_retyped": 460, "files_rewritten": 1695}`.

`bash scripts/verify_release.sh --src data/synthpkg-60-v1.0` runs the whole verification. On the real data: 0 lab IRIs with a
condition slug, 0 nodes typed both Event and MedicalClinic, triple counts and appointment links unchanged, medication
inference unchanged (precision 0.698 = 134/192, recall 1.000), QA gold queries identical (sample, see the report).

The Zenodo DOI and the archived record are not changed; the corrected copy is a derived artefact, and the mapping file makes
old results traceable to the new identifiers.

Notes. The `void:triples` counts in `void.ttl` refer to the original files and are not updated (the retyping removes 460
triples). A script-corrected copy and a freshly regenerated dataset may number lab observations in a different order (only
the neutral counter differs).
