import pytest
from django.contrib.auth.models import User
from rest_framework.test import APIClient

from apps.leaves.models import LeaveBalance

pytestmark = pytest.mark.django_db


@pytest.fixture
def people():
    staff = User.objects.create_user("kim", is_staff=True)
    worker = User.objects.create_user("lee")
    LeaveBalance.objects.create(user=worker, year=2030, granted=15, used=0)
    return staff, worker


def client_for(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


def test_apply_counts_weekdays(people):
    staff, worker = people
    response = client_for(worker).post(
        "/api/leaves/",
        {"start_date": "2030-03-01", "end_date": "2030-03-05", "reason": "가족 행사",
         "approver": staff.id},
        format="json",
    )
    assert response.status_code == 201
    assert response.json()["days"] == 3  # 금, 월, 화
    assert response.json()["status"] == "PENDING"


def test_approver_approves(people):
    staff, worker = people
    created = client_for(worker).post(
        "/api/leaves/",
        {"start_date": "2030-03-04", "end_date": "2030-03-04", "reason": "병원",
         "approver": staff.id},
        format="json",
    ).json()
    response = client_for(staff).post(f"/api/leaves/{created['id']}/approve/")
    assert response.status_code == 200
    assert response.json()["status"] == "APPROVED"
    assert LeaveBalance.objects.get(user=worker, year=2030).used == 1
