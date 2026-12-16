"""Shared by qa_one.py: the qids a persona is restricted to by the QA_SAMPLE file (None = no restriction)."""
import json


def sampled_qids(path: str | None, key: str) -> set[str] | None:
    if not path:
        return None
    return set(json.load(open(path))["by_persona"].get(key, []))


def present_keys(out: dict, keys) -> list[str]:
    """The keys of ``keys`` that ``out`` has (a rate that was not run has no entry)."""
    return [k for k in keys if k in out]
