"""GET /social: contacts with call, thread, event and relationship counts and the domains that mention them."""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from viewer.app import create_app

FIXTURES = Path(__file__).parent / "fixtures" / "viewer"
DATA = "https://w3id.org/synthpkg/data/AT_student/"


@pytest.fixture(scope="module")
def client():
    return TestClient(create_app(FIXTURES))


def test_contacts_of_persona_005(client):
    assert client.get("/social", params={"persona": "persona_005"}).json() == {"contacts": [
        {"id": DATA + "persona_005_contact_anna", "name": "Anna Berg", "layer": "close", "role": "colleague",
         "calls": 2, "threads": 0, "events": 1, "relationships": 1,
         "domains": ["calendar", "communication", "contacts", "network"], "cross_persona": False, "bridge": 4},
        {"id": DATA + "persona_005_contact_ben", "name": "Ben Kurz", "layer": "acquaintance", "role": "neighbor",
         "calls": 1, "threads": 1, "events": 1, "relationships": 0,
         "domains": ["calendar", "communication", "contacts"], "cross_persona": True, "bridge": 3},
    ]}, "the persona itself is not a contact; domains come from Provenance.attribute"


def test_social_empty_persona_and_errors(client):
    assert client.get("/social", params={"persona": "persona_003"}).json() == {"contacts": []}
    assert client.get("/social", params={"persona": "persona_999"}).status_code == 404
