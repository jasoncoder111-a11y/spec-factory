import pytest
from rest_framework.test import APIClient


@pytest.fixture
def api():
    return APIClient()


@pytest.fixture
def make(api):
    def _make(code="A4-PAPER", name="A4 용지", unit="BOX", **extra):
        response = api.post("/api/supplies/", {"code": code, "name": name, "unit": unit, **extra},
                            format="json")  # fmt: skip
        assert response.status_code == 201, response.content
        return response.json()

    return _make
