import pytest
from django.contrib.auth.models import User
from rest_framework.test import APIClient

from apps.leaves.models import LeaveBalance

YEAR = 2030


def client_for(user):
    client = APIClient()
    if user is not None:
        client.force_authenticate(user)
    return client


@pytest.fixture
def boss(db):
    return User.objects.create_user("boss", is_staff=True)


@pytest.fixture
def other_boss(db):
    return User.objects.create_user("boss2", is_staff=True)


@pytest.fixture
def worker(db):
    user = User.objects.create_user("worker")
    LeaveBalance.objects.create(user=user, year=YEAR, granted=5, used=0)
    return user


@pytest.fixture
def stranger(db):
    return User.objects.create_user("stranger")


@pytest.fixture
def apply(worker, boss):
    def _apply(start, end, reason="개인 사유", approver=None, user=None):
        payload = {"start_date": start, "end_date": end, "reason": reason,
                   "approver": (approver or boss).id}  # fmt: skip
        return client_for(user or worker).post("/api/leaves/", payload, format="json")

    return _apply
