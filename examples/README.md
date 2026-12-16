# Example dataset

A small, ready-to-inspect SynthPKG sample: **2 personas** over a short (~36-day) window,
generated rule-based (no LLM) for portability. It exists to show the output shape — not as a
research-scale dataset.

| File | Contents |
|---|---|
| `private_truth.ttl` | Hidden ground truth (home address, FHIR conditions, life events, LLMP relationships, behaviour pillar) |
| `observed_pkg.ttl` | Observable signals (medications, appointments, calendar, sensors, transactions, commute) |
| `background_kg.ttl` | Public inference knowledge (medication→condition, specialty→condition) |
| `source_projection.ttl` | Which projection emitted each entity and predicate (not for observable-only releases) |
| `persona_card.ttl` | Standalone LLMP persona card (per persona dir); validate with `synthpkg card-check` |
| `dataset.nq` | All named graphs together, as N-Quads |

Regenerate or scale up with the CLI:

```bash
synthpkg generate --count 2 --seed 1 --no-llm --years 0.1 --output ./examples   # this sample
synthpkg generate --count 50 --years 3 --workers 4 --output ./my_dataset          # research-scale
```

The LLM-enriched datasets SynthPKG-60 (release asset, Zenodo) and SynthPKG-2 (`collections/synthpkg-2/`) are
described in the top-level `README.md`. Each persona has its own IRI namespace, `https://w3id.org/synthpkg/data/<CC>_<archetype>/`.
