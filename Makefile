.PHONY: reproduce
reproduce:  ## regenerate SynthPKG-2 offline and compare hashes + metrics (no API key)
	python scripts/reproduce.py

.PHONY: ontology-checks
ontology-checks:  ## ROBOT + HermiT consistency and OWL 2 DL profile check (Docker), report in out/ontology-checks/
	bash scripts/run_ontology_checks_docker.sh
