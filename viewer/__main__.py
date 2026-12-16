"""Run the viewer: ``python -m viewer``. Starts empty; SYNTHPKG_OUT_DIR is a flat folder to preload or a path suggestion."""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import uvicorn

from privpkg.env import load_env
from viewer.app import create_app
from viewer.run import is_flat_folder


def _parse(argv: list[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        prog="python -m viewer",
        description="Browse generated personas at http://127.0.0.1:8000 (VIEWER_HOST / VIEWER_PORT override).",
        epilog="Collections: python -m viewer collections/synthpkg-60   (or collections/synthpkg-2, collections/synthpkg-60-alias).\n"
               "The folder is prefilled in the path box: press Load, then pick a persona chip. "
               "Also accepted: a run folder (<run>/out/persona_NNN) and an exported release folder.",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("path", nargs="?", help="collection or run folder to suggest in the path box "
                    "(default: $SYNTHPKG_OUT_DIR, else start empty)")
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    load_env()
    arg = _parse(argv).path
    env_dir = arg or os.environ.get("SYNTHPKG_OUT_DIR")
    flat = Path(env_dir) if is_flat_folder(env_dir) else None
    try:
        app = create_app(flat, suggested_path=env_dir or None)
    except (FileNotFoundError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
    uvicorn.run(app, host=os.environ.get("VIEWER_HOST", "127.0.0.1"),
                port=int(os.environ.get("VIEWER_PORT", "8000")))


if __name__ == "__main__":
    main()
