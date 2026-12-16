#!/usr/bin/env python3
"""Download SynthPKG-60 from its Zenodo record, verify its SHA-256 and extract it.

    python scripts/download_core.py [--out data] [--sha256 HEX] [--url URL]

One tarball: the full dataset (all graphs and generator outputs per persona, plus the synthpkg-60-alias
view), the benchmark metadata (QA, ER gold, splits, incomplete variants, domain subsets) and the LLM
narrative cache. private_truth/benchmark_annotations are the withheld answers: a system under test must
only be given observed_pkg + background_kg. SynthPKG-2 is fetched the same way with
--url <record-files-url>/synthpkg-2-v1.0.tar.gz?download=1 (its digest is pinned too).

The expected digest comes from --sha256, else from the digest pinned in this script for the v1.0
archive, else from the `<url>.sha256` file published next to the tarball. The tarball is never extracted when the digest does not match. `--url` also accepts a
local path or `file://` URL (used by the offline test). Zenodo record: 25186126 (DOI 10.5281/zenodo.25186126).
"""
from __future__ import annotations

import argparse
import hashlib
import sys
import tarfile
import urllib.request
from pathlib import Path

ZENODO_RECORD = "25186126"  # numeric Zenodo record id
DEFAULT_URL = f"https://zenodo.org/records/{ZENODO_RECORD}/files/synthpkg-60-v1.0.tar.gz?download=1"


def _name(url: str) -> str:
    """File name of a path or URL, without any ?query."""
    return Path(url.split("?", 1)[0]).name


def _open(url: str):
    if "://" not in url:
        url = Path(url).resolve().as_uri()
    return urllib.request.urlopen(url)  # noqa: S310 (https / file only, chosen by the caller)


def fetch(url: str, dest: Path) -> str:
    """Stream url to dest; return the sha256 of the bytes written."""
    h = hashlib.sha256()
    dest.parent.mkdir(parents=True, exist_ok=True)
    with _open(url) as r, open(dest, "wb") as f:
        for chunk in iter(lambda: r.read(1 << 20), b""):
            h.update(chunk)
            f.write(chunk)
    return h.hexdigest()


# SHA-256 of the released archives, pinned here so a tampered asset AND .sha256 pair is refused.
PINNED_SHA256 = {
    "synthpkg-60-v1.0.tar.gz": "6897c8a807a1bcf77663fbf2cf735474d5804b9fe0e3a21312d395238bb5fdb7",
    "synthpkg-2-v1.0.tar.gz": "067a5b6a205e8043a069c67e064427391a6ad435ffb8c6bcd3eb59aa7a2264fa",
}
# Digest of the first build of the SynthPKG-60 archive (no NOTICE, old LICENSE-DATA). Its data files are byte-identical
# to those in the released complete archive, which adds N-Quads, LLM traces, policy/QA-gate reports, build info and the
# alias view. The evaluation result files are stamped with it; scripts/check_eval_provenance.py accepts it next to the
# pinned one.
PRE_REPACK_SHA256 = "7363bbd8704376cad6d1d71f2a8be284f03af96b3a0951caac7d2df19c0680c3"


def expected_sha256(url: str, explicit: str | None) -> str:
    """--sha256, else (for a download) the digest pinned for this archive name, else the published <url>.sha256."""
    if explicit:
        return explicit.strip().lower()
    if url.startswith("https://") and _name(url) in PINNED_SHA256:
        return PINNED_SHA256[_name(url)]
    with _open(url.split("?", 1)[0] + ".sha256") as r:
        return r.read().decode().split()[0].lower()


def extract(tar_path: Path, out: Path) -> None:
    with tarfile.open(tar_path) as tf:
        if hasattr(tarfile, "data_filter"):  # Python >= 3.10.12 / 3.11.4 / 3.12
            tf.extractall(out, filter="data")  # rejects absolute paths, '..', links outside
        else:  # older patch releases have no extraction filters: apply the same checks by hand
            root = Path(out).resolve()
            for m in tf.getmembers():
                if not (m.isfile() or m.isdir()) or not (root / m.name).resolve().is_relative_to(root):
                    raise ValueError(f"unsafe member in archive: {m.name!r}")
            tf.extractall(out)


def download_core(url: str = DEFAULT_URL, out: Path = Path("data"), sha256: str | None = None) -> Path:
    out = Path(out)
    want = expected_sha256(url, sha256)
    tar_path = out / _name(url)
    got = fetch(url, tar_path)
    if got != want:
        tar_path.unlink(missing_ok=True)
        raise SystemExit(f"sha256 mismatch for {url}: expected {want}, got {got}; nothing extracted")
    extract(tar_path, out)
    return out / tar_path.name.removesuffix(".tar.gz")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default=DEFAULT_URL, help="release URL (path, file:// or https://)")
    ap.add_argument("--out", type=Path, default=Path("data"))
    ap.add_argument("--sha256", help="expected digest (default: the pinned v1.0 digest, else <url>.sha256)")
    a = ap.parse_args(argv)
    root = download_core(a.url, a.out, a.sha256)
    print(f"verified and extracted to {root}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
