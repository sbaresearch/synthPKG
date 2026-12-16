"""Node harness for the viewer's ES modules: import each module by file URL, print JSON, parse it."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[1] / "viewer" / "static"


def run_js(body: str, **modules: str):
    """Evaluate ``body`` as an ES module after ``const <alias> = await import(<module>)`` per keyword.

    ``body`` reports with ``out(value)``; the last printed JSON line is returned.
    Example: ``run_js("out(G.localName('a/b'))", G="graph.js")``.
    viewer/static/package.json marks the folder as ESM so Node 18 accepts ``export``.
    """
    if shutil.which("node") is None:
        pytest.skip("node not installed")
    head = "".join(f"const {alias} = await import({json.dumps((STATIC / name).as_uri())});\n"
                   for alias, name in modules.items())
    script = head + "const out = (v) => console.log(JSON.stringify(v));\n" + body
    res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True)
    if res.returncode != 0:
        raise AssertionError(f"node failed:\n{res.stderr}")
    return json.loads(res.stdout.strip().splitlines()[-1])
