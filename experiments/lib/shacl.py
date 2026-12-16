"""Compatibility shim — the SHACL helper moved into the installable package."""
from privpkg.eval.shacl import shacl_violations

__all__ = ["shacl_violations"]
