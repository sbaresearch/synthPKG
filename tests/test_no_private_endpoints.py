"""Regression guard: no private Azure resource name or host may be shipped in any file."""
import gzip
import io
import re
import tarfile
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SKIP_DIRS = {".git", ".venv", ".pytest_cache", "__pycache__", "node_modules"}
ALLOWED_HOSTS = {b"<your-resource>", b"example", b"your-resource"}
HOST_RE = re.compile(rb"([A-Za-z0-9<>_.-]+?)\.(?:services\.ai|openai)\.azure\.com")
FORBIDDEN = (b"literature-review" + b"-helper", b"literature_review" + b"_helper", b"/subscri" + b"ptions/", b"Ocp-" + b"Apim")


def _files():
    for p in REPO.rglob("*"):
        if p.is_file() and not (SKIP_DIRS & set(p.relative_to(REPO).parts)) \
                and not p.relative_to(REPO).parts[0].endswith(".egg-info"):
            yield p


def _contents(p: Path):
    """Yield (label, bytes) for a file and, recursively, for gzip/zip/tar members."""
    data = p.read_bytes()
    yield str(p.relative_to(REPO)), data
    yield from _members(str(p.relative_to(REPO)), data)


def _members(label, data):
    try:
        if data[:2] == b"\x1f\x8b":
            inner = gzip.decompress(data)
            yield label + "!gz", inner
            yield from _members(label + "!gz", inner)
        elif data[:4] == b"PK\x03\x04":
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                for n in z.namelist():
                    inner = z.read(n)
                    yield f"{label}!{n}", inner
                    yield from _members(f"{label}!{n}", inner)
        elif data[257:262] == b"ustar":
            with tarfile.open(fileobj=io.BytesIO(data)) as t:
                for m in t:
                    if m.isfile():
                        inner = t.extractfile(m).read()
                        yield f"{label}!{m.name}", inner
                        yield from _members(f"{label}!{m.name}", inner)
    except (OSError, EOFError, zipfile.BadZipFile, tarfile.TarError):
        return


def test_no_private_azure_endpoint():
    bad = []
    for p in _files():
        for label, data in _contents(p):
            for needle in FORBIDDEN:
                if needle in data:
                    bad.append(f"{label}: contains {needle.decode()}")
            for m in HOST_RE.finditer(data):
                if m.group(1) not in ALLOWED_HOSTS:
                    bad.append(f"{label}: host {m.group(1).decode()}")
    assert not bad, "private Azure identifiers found:\n" + "\n".join(sorted(set(bad)))
