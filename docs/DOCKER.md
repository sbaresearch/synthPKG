# Running SynthPKG with Docker

Docker is optional; everything also runs locally (see the [README](../README.md#quickstart)). Build the image once:

```bash
docker build -t synthpkg .
```

Docker runs as root by default, so the generation commands below pass `--user "$(id -u):$(id -g)"` to keep `./out` owned by you. The viewer is for local use only; do not expose it on a network.

## Viewer on SynthPKG-2

```bash
docker run --rm -p 127.0.0.1:8000:8000 -v "$PWD/collections:/data/out:ro" -e SYNTHPKG_OUT_DIR=/data/out/synthpkg-2 synthpkg
# open http://127.0.0.1:8000
```

## Generate without an LLM

Files land in `./out`. Create the folder yourself so it is not root-owned.

```bash
mkdir -p out
# Fully offline example
docker run --rm --user "$(id -u):$(id -g)" -v "$PWD/out:/data/out" --entrypoint synthpkg synthpkg generate -n 1 -a retiree -l AT --seed 18 --no-llm --strict-offline -o /data/out/demo
# Any archetype/locale (needs network)
docker run --rm --user "$(id -u):$(id -g)" -v "$PWD/out:/data/out" --entrypoint synthpkg synthpkg generate -n 1 --no-llm -o /data/out/demo
```

## Generate with an LLM narrative

Put your provider's key in `.env` first (see [GENERATING.md](GENERATING.md#with-an-llm-narrative)).

```bash
mkdir -p out
# OpenAI
docker run --rm --user "$(id -u):$(id -g)" --env-file .env -v "$PWD/out:/data/out" --entrypoint synthpkg synthpkg \
  generate -n 1 --llm-provider openai --llm-model gpt-6-luna -o /data/out/llm-demo
# Anthropic
docker run --rm --user "$(id -u):$(id -g)" --env-file .env -v "$PWD/out:/data/out" --entrypoint synthpkg synthpkg \
  generate -n 1 --llm-provider anthropic --llm-model claude-haiku-4-5 -o /data/out/llm-demo
# Azure
docker run --rm --user "$(id -u):$(id -g)" --env-file .env -v "$PWD/out:/data/out" -v "$PWD/examples:/data/examples:ro" --entrypoint synthpkg synthpkg \
  generate -n 1 --llm-provider azure --llm-config /data/examples/llm-config.example.json -o /data/out/llm-demo
```

With `--portrait photo` (also calls an image API; its key must be in `.env`):

```bash
mkdir -p out
# OpenAI for narrative and image
docker run --rm --user "$(id -u):$(id -g)" --env-file .env -v "$PWD/out:/data/out" -v "$PWD/examples:/data/examples:ro" --entrypoint synthpkg synthpkg \
  generate -n 1 --portrait photo --llm-config /data/examples/llm-config.openai.example.json -o /data/out/demo
# Azure for narrative and image
docker run --rm --user "$(id -u):$(id -g)" --env-file .env -v "$PWD/out:/data/out" -v "$PWD/examples:/data/examples:ro" --entrypoint synthpkg synthpkg \
  generate -n 1 --llm-provider azure --portrait photo --llm-config /data/examples/llm-config.example.json -o /data/out/demo
# Azure narrative + OpenAI image
docker run --rm --user "$(id -u):$(id -g)" --env-file .env -v "$PWD/out:/data/out" -v "$PWD/examples:/data/examples:ro" --entrypoint synthpkg synthpkg \
  generate -n 1 --llm-provider azure --portrait photo --llm-config /data/examples/llm-config.azure-openai.example.json -o /data/out/demo
```

## View your generated personas

```bash
docker run --rm -p 127.0.0.1:8000:8000 -v "$PWD/out:/data/out:ro" -e SYNTHPKG_OUT_DIR=/data/out/demo synthpkg
# open http://127.0.0.1:8000
```
