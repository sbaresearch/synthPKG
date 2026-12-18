"""Shared by qa_one.py: the qids a persona is restricted to by the QA_SAMPLE file (None = no restriction)."""
import json


def sampled_qids(path: str | None, key: str) -> set[str] | None:
    if not path:
        return None
    return set(json.load(open(path))["by_persona"].get(key, []))

