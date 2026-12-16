import json, sys
from pathlib import Path
REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from rdflib import Graph
import experiments.eswc.lib.layout as lay, experiments.eswc.qa_gold_check as qg
import experiments.eswc.release as rel
import os; from pathlib import Path; EV = Path(os.environ.get("EVAL_DIR", Path(__file__).resolve().parents[2] / "out" / "eval"))  # scratch/output root
S = Path(str(EV / "gate")); cur = {}
orig = lay.load_persona_dataset
def lpd(pdir, background=True):
    cur["key"] = f"{Path(pdir).parent.name}__{Path(pdir).name}"
    return orig(pdir, background)
def ep(ds):
    f = S / cur["key"]; d = json.load(open(str(f) + ".json"))
    return d["kept"], Graph().parse(str(f) + ".ttl", format="turtle"), d["summary"]
rel.load_persona_dataset = lpd; qg.export_persona = ep
out = Path(str(EV / "release-v1")); sc = Path(str(EV / "paper-scratch"))
for cid in ("synthpkg-60", "synthpkg-60-alias"):
    # note: variants wrote <out>/core/benchmark; use a different root for the release package
    s = rel.release(cid, release_root=Path(str(EV / "release-pkg")), paper=sc, archive_version="v1.0")
    print(cid, s["personas"], s["observed_triples_total"], s["llm_fallback"], flush=True)
    print(rel.make_package(cid, "v1.0", Path(str(EV / "release-pkg"))))
