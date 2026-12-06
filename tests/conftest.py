import pytest
from fastapi.testclient import TestClient

from loom_gateway.app import create_app

BASE = "/api/v1/racks/rack_01"


@pytest.fixture
def client():
    with TestClient(create_app()) as client:
        yield client
