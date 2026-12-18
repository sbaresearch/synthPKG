# Generating personas

The generator is the `synthpkg` command (package [`privpkg/`](../privpkg/)). Rules build the structure of each persona; an optional LLM only writes narrative text (emails, notes), which is cached so a run can be replayed offline. Options: `synthpkg list all`, `synthpkg generate --help`. Docker variants of every command: [DOCKER.md](DOCKER.md). To extend the generator: [EXTENDING.md](EXTENDING.md).

## Without an LLM

No key needed. `--strict-offline` uses only bundled data and never touches the network. Without `--seed`, a random seed is drawn and printed, so pass `--seed` to repeat a run.

```bash
# Fully offline example (same output on every machine)
synthpkg generate -n 1 -a retiree -l AT --seed 18 --no-llm --strict-offline -o out/demo
```

`-a` is the archetype (kind of person, e.g. `retiree`) and `-l` the locale (country: AT, DE, FR, GB, US).

## With an LLM narrative

Put your provider's API key in `.env` (`AZURE_API_KEY`, `OPENAI_API_KEY` or `ANTHROPIC_API_KEY`); for Azure, edit `<your-resource>` in [`examples/llm-config.example.json`](../examples/llm-config.example.json). This calls a paid API; for SynthPKG-60 the narrative text cost about $0.04 per persona.

```bash
cp -n .env.example .env   # -n keeps an existing .env
synthpkg generate -n 1 --llm-provider openai --llm-model gpt-6-luna -o out/llm-demo
```

`--portrait photo` additionally calls an image API, so its key must also be in `.env`.

## Output

Each persona folder holds the graphs as Turtle and N-Quads; see [`collections/synthpkg-2/README.md`](../collections/synthpkg-2/README.md#files-per-persona). Replay an LLM run offline by copying its `.narrative_cache/` and passing `--strict-offline`.

## View your personas

```bash
python -m viewer out/demo     # then open http://127.0.0.1:8000
```
