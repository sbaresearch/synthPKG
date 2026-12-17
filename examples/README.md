# Example dataset

A small, ready-to-inspect SynthPKG sample: **2 personas** over one year (observed records dated 2024),
generated rule-based (no LLM) for portability. It exists to show the output shape — not as a
research-scale dataset.

| File | Contents |
|---|---|
| `private_truth.ttl` | Hidden ground truth (home address, FHIR conditions, life events, LLMP relationships, behaviour pillar) |
| `observed_pkg.ttl` | Observable signals (medications, appointments, calendar, sensors, transactions, commute) |
| `background_kg.ttl` | Public inference knowledge (medication→condition, specialty→condition) |
| `source_projection.ttl` | Which projection emitted each entity and predicate (not for observable-only releases) |
| `dataset.nq` | All named graphs together, as N-Quads |

The files above are a tracked sample; generating never writes into this folder. To produce a fresh persona
of the same shape, write to `out/` (offline, bundled data only, same output on every machine):

```bash
synthpkg generate -n 1 -a retiree -l AT --seed 18 --no-llm --strict-offline -o out/demo
```

Without `--strict-offline`, generation downloads OpenStreetMap city data on first use, so it needs network
access. For example, a larger batch (network needed, still written under `out/`):

```bash
synthpkg generate --count 50 --no-llm --workers 4 --output out/my_dataset
```

The LLM-enriched datasets SynthPKG-60 (release asset, Zenodo) and SynthPKG-2 (`collections/synthpkg-2/`) are
described in the top-level `README.md`. Each persona has its own IRI namespace, `https://w3id.org/synthpkg/data/<CC>_<archetype>/`.
