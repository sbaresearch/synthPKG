"""Preference faithfulness metric on tiny synthetic graphs (no generation)."""
import json

import pytest
from rdflib import Graph, Literal, RDF

from privpkg.eval.preference_faithfulness import evidence_count, score
from privpkg.namespaces import DATA, PRIVPKG, SCHEMA
from privpkg.policy_vocab import Evidence, load_vocabulary

PID = "persona_001"


def _item(facet, keys, polarity="likes", n=0):
    return {"facet": facet, "source": str(DATA[f"{PID}_{facet}_{n}"]), "text": "t",
            "keys": keys, "polarity": polarity}


def _write(d, concerts=0, report=None, orders=(), pid=PID, extra=None):
    d.mkdir(parents=True, exist_ok=True)
    g, me = Graph(), DATA[pid]
    for i in range(concerts):
        e = DATA[f"{pid}_event_meeting_{i}"]
        g.add((e, RDF.type, SCHEMA["Event"])); g.add((e, SCHEMA["attendee"], me))
        g.add((e, SCHEMA["name"], Literal("Concert evening", lang="en")))
    for i, cat in enumerate(orders):
        o = DATA[f"{pid}_order_{i}"]
        g.add((me, SCHEMA["orderedItem"], o)); g.add((o, RDF.type, SCHEMA["Order"]))
        g.add((o, PRIVPKG["orderCategory"], Literal(cat)))
    g.serialize(d / "observed_pkg.ttl", format="turtle")
    rep = report if report is not None else {"mapped": [], "forbidden": {}}
    (d / "policy_report.json").write_text(json.dumps({pid: rep}))


def _report(*mapped, forbidden=None):
    return {"mapped": list(mapped), "forbidden": forbidden or {}}


def test_lift_from_two_dirs(tmp_path):
    rep = _report(_item("interest", ["concert"]))
    _write(tmp_path / "pol", 3, rep); _write(tmp_path / "neu", 0, rep)
    res = score(tmp_path / "pol", tmp_path / "neu", load_vocabulary())
    item = res["personas"][PID]["items"][0]
    assert (item["policy"], item["neutral"], item["lift"]) == (3, 0, 4.0)
    assert res["personas"][PID]["violations"] == 0
    assert res["personas"][PID]["by_facet"] == {"interest": 4.0}
    assert res["overall"] == 4.0


def test_dislike_reported_inverted(tmp_path):
    rep = _report(_item("dislike", ["concert"], "dislikes"))
    _write(tmp_path / "pol", 0, rep); _write(tmp_path / "neu", 3, rep)
    item = score(tmp_path / "pol", tmp_path / "neu", load_vocabulary())["personas"][PID]["items"][0]
    assert item["lift"] == 4.0


def test_no_evidence_skipped_and_listed(tmp_path):
    rep = _report(_item("interest", ["podcasts_nonexistent"]))
    rep["mapped"][0]["keys"] = ["steps_goal_missing"]
    _write(tmp_path / "pol", 1, rep); _write(tmp_path / "neu", 1, rep)
    res = score(tmp_path / "pol", tmp_path / "neu", load_vocabulary())
    assert res["personas"][PID]["items"] == []
    assert res["personas"][PID]["no_evidence"]


def test_shared_evidence_flagged_and_excluded_from_means(tmp_path):
    vocab = load_vocabulary()
    shared = next(k for k, v in vocab.shared_evidence.items() if v)
    rep = _report(_item("interest", [shared]))
    _write(tmp_path / "pol", 0, rep); _write(tmp_path / "neu", 0, rep)
    p = score(tmp_path / "pol", tmp_path / "neu", vocab)["personas"][PID]
    assert p["items"]
    assert p["items"][0]["shared_evidence"] == sorted(set(vocab.shared_evidence[shared]) - {shared})
    assert p["by_facet"] == {"interest": None}


def test_hard_forbidden_violations(tmp_path):
    rep = _report(forbidden={"concert": "hard", "cinema": "soft"})
    _write(tmp_path / "pol", 2, rep); _write(tmp_path / "neu", 0, rep)
    assert score(tmp_path / "pol", tmp_path / "neu", load_vocabulary())["personas"][PID]["violations"] == 2


def test_mismatched_personas_fail_fast(tmp_path):
    _write(tmp_path / "pol"); _write(tmp_path / "neu", pid="persona_002")
    with pytest.raises(ValueError, match="persona_00[12]"):
        score(tmp_path / "pol", tmp_path / "neu", load_vocabulary())


def test_missing_directory_fails_fast(tmp_path):
    _write(tmp_path / "pol")
    with pytest.raises(ValueError, match="neu"):
        score(tmp_path / "pol", tmp_path / "neu", load_vocabulary())


def test_evidence_count_requires_link_to_persona():
    g = Graph(); other = DATA["x_event"]
    g.add((other, RDF.type, SCHEMA["Event"])); g.add((other, SCHEMA["name"], Literal("Concert evening")))
    ev = Evidence("schema:Event", "schema:name", "^Concert evening")
    assert evidence_count(g, DATA[PID], ev) == 0


def test_cli_prints_and_writes_json(tmp_path):
    import subprocess, sys
    rep = _report(_item("interest", ["concert"]))
    _write(tmp_path / "pol", 3, rep); _write(tmp_path / "neu", 0, rep)
    out = tmp_path / "res.json"
    r = subprocess.run([sys.executable, "-m", "privpkg.cli", "faithfulness",
                        str(tmp_path / "pol"), str(tmp_path / "neu"), "--out", str(out)],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == json.loads(out.read_text())


def test_zero_evidence_items_flagged_and_excluded_from_means(tmp_path):
    rep = _report(_item("interest", ["concert"]), _item("hobby", ["cinema"]))
    _write(tmp_path / "pol", 3, rep); _write(tmp_path / "neu", 0, rep)
    p = score(tmp_path / "pol", tmp_path / "neu", load_vocabulary())["personas"][PID]
    flagged = [i for i in p["items"] if i.get("no_evidence")]
    assert [i["keys"] for i in flagged] == [["cinema"]]
    assert p["by_facet"] == {"hobby": None, "interest": 4.0}
    assert p["overall"] == 4.0


def test_all_zero_evidence_gives_null_means(tmp_path):
    rep = _report(_item("interest", ["concert"]))
    _write(tmp_path / "pol", 0, rep); _write(tmp_path / "neu", 0, rep)
    res = score(tmp_path / "pol", tmp_path / "neu", load_vocabulary())
    p = res["personas"][PID]
    assert len(p["items"]) == 1 and p["items"][0]["no_evidence"] is True
    assert p["by_facet"] == {"interest": None}
    assert p["overall"] is None and res["overall"] is None
