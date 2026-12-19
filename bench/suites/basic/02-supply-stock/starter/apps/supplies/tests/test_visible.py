import pytest
from rest_framework.test import APIClient


@pytest.fixture
def client():
    return APIClient()


@pytest.mark.django_db
def test_create_supply_starts_at_zero(client):
    response = client.post(
        "/api/supplies/", {"code": "A4-PAPER", "name": "A4 용지", "unit": "BOX"}, format="json"
    )
    assert response.status_code == 201
    assert response.json()["quantity"] == 0


@pytest.mark.django_db
def test_receive_then_issue(client):
    created = client.post(
        "/api/supplies/", {"code": "PEN-01", "name": "볼펜", "unit": "EA"}, format="json"
    ).json()
    url = f"/api/supplies/{created['id']}/"
    assert client.post(url + "receive/", {"amount": 10}, format="json").json()["quantity"] == 10
    assert client.post(url + "issue/", {"amount": 4}, format="json").json()["quantity"] == 6


@pytest.mark.django_db
def test_issue_more_than_stock_is_br12(client):
    created = client.post(
        "/api/supplies/", {"code": "TONER", "name": "토너", "unit": "EA"}, format="json"
    ).json()
    response = client.post(f"/api/supplies/{created['id']}/issue/", {"amount": 1}, format="json")
    assert response.status_code == 409
    assert response.json()["rule"] == "BR-12"
