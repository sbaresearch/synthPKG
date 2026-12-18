# PKG viewer

Explores one synthetic persona at a time, for two readers: a story reader (who is this person, where do
they go, who do they talk to, what is sensitive) and an auditor (is the generated data coherent).

- **Persona tab (card).** Opens first when a persona is loaded. The card comes from `persona_card.ttl`
  (identity, descriptions, goals, needs, interests and preferences, Big Five traits, decision style, levels,
  constraints). The "Private knowledge" section comes from the private graph (conditions, body metrics,
  salary, religion, relationship status, confidential documents, home coordinates). A private home address
  is flagged, never shown.
- **Graph tab, focus mode.** One hub circle per domain, sized by triple count (`network` and `cross_domain`
  are hubs when non-empty). Click a hub or a circle to focus it: its direct relations load 50 at a time
  (the orange "+k" badge loads the next page). The trail (`Eda › work › …`) and the Back button return to
  earlier focuses. The blue pin on a focused circle keeps its neighbourhood when the focus moves on;
  "Clear unpinned" removes everything else. Colour = domain, pink fill = private truth, dashed line =
  private only, grey line = background knowledge, map pin = coordinates (click to open OpenStreetMap).
- **Timeline tab.** Every dated item of the persona, one lane per domain; bars for intervals, ticks for
  instants, count bubbles where ticks crowd. Wheel to zoom (whole span to one day), drag to pan, click an
  item to focus it in the Graph tab.

## Online copy

A read-only static copy of SynthPKG-2 (both personas, no Load or Run controls) is published at
<https://sbaresearch.github.io/synthPKG/viewer/>. It is generated from this viewer by `python -m viewer.export`; the full viewer runs locally.

## Run locally

    pip install -e ".[viewer]"   # includes pyshacl
    python -m viewer             # starts empty
    python -m viewer collections/synthpkg-2    # the bundled two-persona collection; press Load
    # open http://localhost:8000

## Start-up flow

The viewer starts empty. The first time you open the viewer, click **Load** and enter/choose the folder (a generated
persona folder such as `out/demo`, a run, or a collection like `collections/synthpkg-2`). To explore it:

1. Type the folder into the path box, or press Browse to choose it in the operating system's folder
   dialog (macOS: `osascript`; Linux: zenity, with a tkinter fallback; Windows: tkinter; the server runs on your
   machine and opens it). Without a display (for example in Docker) Browse is hidden: type the path. Then press Load.
2. A single generated persona folder opens directly. For a run or collection, the run panel shows the LLM config (`llm-config.json`) and one chip per persona folder.
3. Pick a chip to load that persona. The Persona tab opens first; Graph, Timeline, Map and Analysis
   follow as before.

The last loaded path is remembered in the browser's localStorage, so reopening the viewer offers it again.
"Reload data" re-reads the current run and persona.

## Run layout

A run folder holds one `out/` folder with a directory per persona:

    <run>/
      llm-config.json               # models used (writer/refiner, critic, image); optional
      out/
        background_kg.ttl           # shared background graph; optional
        persona_001/
          persona_card.ttl          # LLMP persona card → Persona tab
          persona_portrait.png      # portrait; optional (svg also accepted)
          persona_portrait.json     # portrait metadata; optional
          observed_pkg.ttl          # required
          private_truth.ttl         # required; feeds the "Private knowledge" section
          source_projection.ttl     # provenance sidecar; optional (domain hubs hidden without it)
          persona.nq                # N-Quads with the benchmark annotations; optional (Exposure view)
        persona_002/ …

## Environment variables

- `SYNTHPKG_OUT_DIR`: pre-fills the path box. If it points at a flat folder containing `observed_pkg.ttl`,
  the viewer preloads it ("flat mode", used by docker compose and legacy outputs).
- `VIEWER_HOST`: bind address (default `127.0.0.1`).
- `VIEWER_PORT`: port (default `8000`).

## Run with Docker

    mkdir -p out cache .osm_cache   # create them yourself: compose would create them root-owned
    cp -n .env.example .env     # optional, fill in keys (-n keeps an existing .env)
    docker compose up -d viewer # http://localhost:8000 (stop with: docker compose down)
    docker compose run --rm --user "$(id -u):$(id -g)" generator generate --count 1 --no-llm --strict-offline -a retiree -l AT --seed 18 --output /data/out/demo
    # then serve that folder with a run-time override (no edit of compose.yml needed):
    docker compose run --rm --service-ports -e SYNTHPKG_OUT_DIR=/data/out/demo viewer

The viewer service mounts `./out` read-only at `/data/out` and sets `SYNTHPKG_OUT_DIR=/data/out`, which opens in
flat mode only when `./out` itself holds `observed_pkg.ttl`. A generated persona folder is flat: start the viewer
on it (`python -m viewer out/demo`). The Load box opens a collection or a run (`out/persona_*`), not a flat folder. The container has no display, so Browse is hidden there; type a path under `/data`.

## Views

- Persona, Graph and Timeline: the persona's card and private knowledge, its neighbourhood and its dated events.
- Map: visited places, the visit path and commute routes on OpenStreetMap tiles, with a time replay. A Visits list under the legend groups the visits by place (collapsed, most visited first; date, time when the data has one, purpose) and follows the replay day; "Show visits" in a marker popup narrows it to that place, "All places" goes back.
- Analysis, with a selector for five views: Sensors (before/during/after activity means and synced charts), Rhythm (weekday x hour heatmaps), Finance (spending per category and month, income, merchants, salary strip), Social (contact table with domain bridges) and Exposure (benchmark questions on observed vs observed + private, with the derived-from map).

## Endpoints

- `GET /session` (current run, persona, flat flag, suggested path and whether Browse can open a dialog)
- `POST /pick` with `{"start": "…"|null}` (opens the OS folder dialog on the server's desktop; `{"path": null}` when cancelled; 409 while one is open; 503 without a display or dialog program)
- `POST /run` with `{"path": "…"}` (loads a run folder; 422 "no out/persona_* found here")
- `POST /run/persona/{id}` (loads one persona of the run; 404 unknown, 409 no run loaded, 422 bad persona)
- `GET /persona/{id}/card` (card JSON plus `private` groups; `available: false` when `persona_card.ttl` is missing)
- `GET /personas`, `GET /status`, `POST /reload` (re-reads the current run and persona and clears the per-persona caches; 409 when nothing is loaded)
- `GET /profile?persona=persona_001&sources=observed,private` (private values appear on the profile card when the private source is on)
- `GET /focus?node=<iri>&domain=work&sources=observed,private,background&offset=0&limit=50` (limit capped at 200)
- `GET /timeline?persona=persona_001&from=2024-01-01&to=2024-06-30`
- `GET /map?persona=persona_001&sources=observed,private,background` (places with coordinates, visits, commute routes, places without coordinates; the private home only with `private`)
- `GET /sensors?persona=…&sources=…` (daily series, activity intervals, before/during/after means over 7 days)
- `GET /rhythm?persona=…&sources=…` (weekday x hour grids for calls and events, weekday counts for messages, visits, transactions)
- `GET /finance?persona=…&sources=…` (spending per category and month, income, top 20 merchants, salary deposits, job changes)
- `GET /social?persona=…&sources=…` (contacts with call, thread, event and relationship counts and the domains that mention them)
- `GET /exposure?persona=…` (each benchmark question run on observed vs observed + private: exposed, partial, hidden, empty, error; plus `prov:wasDerivedFrom`). Reads the `benchmark_annotations` graph of `persona.nq` (`dataset.nq` in flat mode) when the file is present; the first request per persona takes about 30 s (cached afterwards).
- `GET /stats?personas=persona_001&depth=1`
- `GET /docs` (OpenAPI)

Persona-scoped endpoints return 409 when no persona is loaded, or when asked for a different persona than the loaded one.

The six analysis endpoints (`/map` to `/exposure`) are cached per persona (and sources) until `POST /reload`.
The graph groups a node's relations by type and the persona's hub circles link to its domain branches.

A persona's subgraph is its node plus every subject whose IRI starts with `<persona IRI>_`.

## Domain mapping

Domains come from the `source_projection.ttl` sidecar written by `synthpkg generate`, through
`privpkg.provenance.Provenance`. An `unknown` label means the generator recorded no projection for that
predicate or subject; a missing sidecar shows a banner.

## Client code

`viewer/static/` holds ES modules served as they are (no bundler): `api.js`, `state.js` (pure state),
`graph.js` (canvas map), `panel.js`, `timeline.js`, `map.js` (Leaflet map and replay),
`card.js` (Persona tab), `loader.js` (run folder, Browse and persona chips),
`analysis.js` (the Analysis selector, which imports `sensors.js`, `rhythm.js`, `finance.js`, `social.js` or
`exposure.js` on first use), `main.js`. Vendored: force-graph, Leaflet 1.9.4, uPlot 1.6.31 (versions and
checksums in `static/vendor/VERSIONS.txt`). Map tiles come from tile.openstreetmap.org when the Map tab is open;
offline, a notice says so and the places and paths draw on a blank background. Pure functions are tested under
Node through `tests/jsharness.py`.
