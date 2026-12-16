"""Offline tests for scripts/fetch_rxnorm_codes.py (HTTP layer mocked)."""
import pytest

from scripts import fetch_rxnorm_codes as f


def make_get(ids, props):
    def get(path, **params):
        if path.endswith("rxcui.json"):
            return {"idGroup": {"rxnormId": ids} if ids else {}}
        rxcui = path.split("/")[-2]
        return {"properties": props[rxcui]}
    return get


def test_zero_results_fails():
    with pytest.raises(f.ResolveError):
        f.resolve("rx_x", "x", make_get([], {}))


def test_one_result():
    get = make_get(["17767"], {"17767": {"tty": "IN", "name": "amlodipine"}})
    assert f.resolve("rx_amlodipine", "amlodipine", get) == ("17767", "amlodipine", "IN")


def test_two_results_fail():
    props = {"1": {"tty": "IN", "name": "a"}, "2": {"tty": "MIN", "name": "b"}}
    with pytest.raises(f.ResolveError):
        f.resolve("rx_x", "x", make_get(["1", "2"], props))


def test_two_results_filtered_by_tty_to_one_ok():
    props = {"1": {"tty": "IN", "name": "a"}, "2": {"tty": "SCD", "name": "b"}}
    assert f.resolve("rx_x", "x", make_get(["1", "2"], props))[0] == "1"


def test_wrong_tty_fails():
    with pytest.raises(f.ResolveError):
        f.resolve("rx_x", "x", make_get(["9"], {"9": {"tty": "SCD", "name": "z"}}))
