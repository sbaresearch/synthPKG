# SynthPKG-2

Two-persona tutorial dataset (AT frequent traveller, AT student; seed 2026, 1 simulated year), the same two
personas as in SynthPKG-60, built by `experiments/eswc/build_collections.py --collection synthpkg-2`.

- **Access boundary.** A system under test may only see `observed_pkg.ttl` and the group's `background_kg.ttl`.
  Everything else is the answer key: `private_truth.ttl`, the persona card, `source_projection.ttl` (it names
  private-only entities), the benchmark annotations (in `persona.nq` / `dataset.nq`), the QA gate report
  `qa_gate.json`, the portrait, and the LLM trace. These files are here for the tutorial and the viewer.
- **Formats.** Builder layout: per persona, `persona.nq` holds all named graphs as N-Quads, and the observed,
  private and source-projection graphs and the persona card are also Turtle files. The group-level
  `dataset.nq`, `observed_pkg.ttl`, `private_truth.ttl` and `source_projection.ttl` beside `persona_001/` are the
  same graphs (the group has one persona), kept because `scripts/reproduce.py` hashes them.
- **QA questions.** The annotation graph holds only questions that passed the QA gate (gold query and blind
  second query agree on a non-empty answer), as in SynthPKG-60; `persona_001/qa_gate.json` lists the dropped ones.
- **IRIs.** Each persona has its own namespace, `https://w3id.org/synthpkg/data/AT_<archetype>/`, identical to the
  same persona's IRIs in SynthPKG-60.
- Narratives come from the frozen SynthPKG-60 cache (no LLM calls when rebuilding).
- **Portraits**: `persona_001/persona_portrait.png` generated with OpenAI `gpt-image-2` (1024x1024; prompt, cache
  key and request id in `persona_portrait.json`). Rebuilds replay them from `.portrait_cache`; the images are
  excluded from the reproduction hashes. The observed graph links the portrait file name (`foaf:img`); the image
  itself is part of the answer key.

## Open in the viewer

    python -m viewer collections/synthpkg-2     # http://127.0.0.1:8000, press Load

## Reproduce (no API key)

    make reproduce        # or: python scripts/reproduce.py

Rebuilds SynthPKG-2 offline from the caches and compares every hash and metric; exit 0 means identical.

## Files per persona

Files in each generated persona folder (default `synthpkg generate` output):

| File | What it is |
|---|---|
| `observed_pkg.ttl` | observed graph |
| `private_truth.ttl` | private graph |
| `background_kg.ttl` | background graph |
| `dataset.nq` | all four named graphs, including the QA questions |
| `persona_card.ttl` | persona card |
| `.narrative_cache/` (LLM runs only, hidden folder) | saved LLM answers; copy it to replay the run offline with `--strict-offline` |

SPARQL competency queries: [`queries/competency-v2/`](../../queries/competency-v2/) (CQ1-CQ8).
