# Vendored: LLM Persona Ontology (LLMP)

- Upstream repository: https://github.com/D2KLab/llm_persona_ontology
- Upstream commit: 2fa1631d8c77b149e4101ad0e04900620aacb82c (branch master)
- Fetched: 2026-11-02
- Version: 0.1.1
- Licence: CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/)
- Authors: Sillano, Lisena, Troncy, De Russis (EURECOM / D2KLab)
- Files: `src/llmp-ontology.ttl`, `llmp-identity-skos.ttl`, `llmp-behavior-skos.ttl`,
  `llmp-cognitive-skos.ttl`, `llmp-common-skos.ttl`, `llmp-communication-skos.ttl`
  (all six present upstream; copied unmodified).

Attribution: "LLM Persona Ontology" by Sillano, Lisena, Troncy and De Russis
(EURECOM, D2KLab), licensed under CC BY 4.0. Vendored unmodified.

Namespace note: the ontology terms use a hash namespace
(`llmp:` = `https://w3id.org/llm-persona#`), while the SKOS vocabulary concepts use a
slash namespace (`llmpv:` = `https://w3id.org/llm-persona/vocab/`).
The four `*-skos.ttl` files bind `@prefix schema: <http://schema.org/>` (http, unlike the https form used by every SynthPKG module), but the prefix is declared and never used, so no triple is affected. They are vendored unmodified; `tests/test_ontology_quality.py::test_no_http_schema_org_in_own_modules` guards our own modules.
Do not edit these files; local declarations live in `../bio-rel-terms.ttl`.

## SHA-256 of the vendored files

| File | SHA-256 |
|---|---|
| `llmp-ontology.ttl` | `4141e28a1559a7cb99be7ee5f688f7c85e5bcbcb20c24df8eb8ddc6faced64eb` |
| `llmp-identity-skos.ttl` | `3051353e305df9625b321436adb4e61ce76677b1369bcacfbf1118541233b6a4` |
| `llmp-behavior-skos.ttl` | `5d0a48c88c1fc6758add75c760586ccafe637048d8a70bef06394a6c745bc025` |
| `llmp-cognitive-skos.ttl` | `205f22fdb448e4bfac8e2ff8fdba13b0754d99f2afc1cbe2cf9c1f67511eb137` |
| `llmp-common-skos.ttl` | `85f6ab76968d35b295c8a42b6bbe6a92d2565d29fd2fa6bb38ab3dd5e03848f4` |
| `llmp-communication-skos.ttl` | `29de78f748422830610de734d889a31388911e0aeeb8f5187a3e780c0351b0a5` |
