"""Strict-offline guard: make any outbound network attempt raise.

Reproducibility claim R7 says a fixed configuration, seed, and model/geodata
cache yield semantically identical RDF *without* network access. This module
enforces the "without network access" half: once activated, any TCP connect
or DNS resolution raises :class:`OfflineViolation` instead of silently going
out. AF_UNIX sockets stay allowed (multiprocessing uses them locally).

Activate via ``synthpkg generate --strict-offline``, the
``SYNTHPKG_STRICT_OFFLINE=1`` environment variable (honored by
``privpkg.generator.main.generate``), or programmatically::

    from privpkg.offline import strict_offline
    with strict_offline():
        ...

The environment variable is also how the guard propagates into worker
processes spawned by multiprocessing.
"""
from __future__ import annotations

import contextlib
import os
import socket

ENV_FLAG = "SYNTHPKG_STRICT_OFFLINE"


class OfflineViolation(RuntimeError):
    """An outbound network attempt happened in strict-offline mode."""


_original_connect = socket.socket.connect
_original_getaddrinfo = socket.getaddrinfo
_active = False


def _blocked_connect(self, address):
    if self.family == socket.AF_UNIX:
        return _original_connect(self, address)
    raise OfflineViolation(
        f"strict-offline mode: attempted socket connect to {address!r}")


def _blocked_getaddrinfo(host, *args, **kwargs):
    if host in (None, "", "localhost", "127.0.0.1", "::1"):
        return _original_getaddrinfo(host, *args, **kwargs)
    raise OfflineViolation(
        f"strict-offline mode: attempted DNS resolution of {host!r}")


def activate() -> None:
    """Install the guard process-wide (idempotent)."""
    global _active
    socket.socket.connect = _blocked_connect
    socket.getaddrinfo = _blocked_getaddrinfo
    os.environ[ENV_FLAG] = "1"
    _active = True


def deactivate() -> None:
    global _active
    socket.socket.connect = _original_connect
    socket.getaddrinfo = _original_getaddrinfo
    os.environ.pop(ENV_FLAG, None)
    _active = False


def is_active() -> bool:
    return _active or os.environ.get(ENV_FLAG) == "1"


@contextlib.contextmanager
def strict_offline():
    """Context manager form (used by tests)."""
    was_active = _active
    activate()
    try:
        yield
    finally:
        if not was_active:
            deactivate()
