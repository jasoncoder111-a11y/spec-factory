"""정답 테스트: 휴가 결재·취소·잔여 (task.md BR-26~BR-28, 상태 변경 표). 에이전트에게 보이지 않는다."""

from datetime import timedelta

import pytest
from django.utils import timezone

from rest_framework.test import APIClient

from apps.leaves.models import LeaveBalance, LeaveRequest

pytestmark = pytest.mark.django_db

YEAR = 2030


def client_for(user):
    client = APIClient()
    if user is not None:
        client.force_authenticate(user)
    return client


def post(user, leave, verb, body=None):
    return client_for(user).post(f"/api/leaves/{leave['id']}/{verb}/", body or {}, format="json")


def used(user, year=YEAR):
    return LeaveBalance.objects.get(user=user, year=year).used


def rule(response):
    assert response.status_code == 409, response.content
    return response.json()["rule"]


@pytest.fixture
def leave(apply):
    return apply("2030-03-04", "2030-03-05").json()  # 2일


def test_approve(leave, boss, worker):
    response = post(boss, leave, "approve")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "APPROVED"
    assert body["decided_at"] is not None
    assert used(worker) == 2
    assert LeaveRequest.objects.get(pk=leave["id"]).decided_at is not None


def test_approve_permissions(leave, worker, other_boss, stranger):
    denied = post(worker, leave, "approve")
    assert denied.status_code == 403
    assert denied.json()["code"] == "permission_denied"
    assert post(worker, leave, "reject", {"reason": "x"}).status_code == 403
    assert post(other_boss, leave, "approve").status_code == 404
    assert post(stranger, leave, "approve").status_code == 404
    assert LeaveRequest.objects.get(pk=leave["id"]).status == "PENDING"
    assert used(worker) == 0


def test_br28_invalid_transitions(leave, boss, worker):
    post(boss, leave, "approve")
    assert rule(post(boss, leave, "approve")) == "BR-28"
    assert rule(post(boss, leave, "reject", {"reason": "늦음"})) == "BR-28"
    assert used(worker) == 2


def test_permission_checked_before_state(leave, boss, worker):
    post(worker, leave, "cancel")
    assert post(worker, leave, "approve").status_code == 403
    assert post(boss, leave, "cancel").status_code == 403
    assert rule(post(boss, leave, "approve")) == "BR-28"
    assert rule(post(worker, leave, "cancel")) == "BR-28"


def test_reject(leave, boss, worker):
    response = post(boss, leave, "reject", {"reason": "업무 일정"})
    assert response.status_code == 200
    body = response.json()
    assert (body["status"], body["reject_reason"]) == ("REJECTED", "업무 일정")
    assert body["decided_at"] is not None
    assert used(worker) == 0
    assert rule(post(worker, leave, "cancel")) == "BR-28"


def test_br26_reject_needs_reason(leave, boss):
    assert rule(post(boss, leave, "reject", {"reason": "   "})) == "BR-26"
    saved = LeaveRequest.objects.get(pk=leave["id"])
    assert (saved.status, saved.decided_at) == ("PENDING", None)


def test_cancel_pending(leave, worker, boss):
    assert post(boss, leave, "cancel").status_code == 403
    response = post(worker, leave, "cancel")
    assert response.status_code == 200
    assert response.json()["status"] == "CANCELLED"
    assert response.json()["decided_at"] is None


def test_cancel_approved_future_returns_days(leave, worker, boss):
    post(boss, leave, "approve")
    assert used(worker) == 2
    response = post(worker, leave, "cancel")
    assert response.status_code == 200
    assert response.json()["status"] == "CANCELLED"
    assert used(worker) == 0


@pytest.mark.parametrize("offset", [0, -3])
def test_br27_started_leave_cannot_be_cancelled(worker, boss, offset):
    start = timezone.localdate() + timedelta(days=offset)
    LeaveBalance.objects.create(user=worker, year=start.year, granted=10, used=1)
    approved = LeaveRequest.objects.create(
        applicant=worker, approver=boss, start_date=start, end_date=start, days=1,
        reason="이미 승인", status="APPROVED", decided_at=timezone.now(),
    )  # fmt: skip
    response = post(worker, {"id": approved.pk}, "cancel")
    assert rule(response) == "BR-27"
    approved.refresh_from_db()
    assert approved.status == "APPROVED"
    assert used(worker, start.year) == 1


def test_balance_endpoint(apply, worker, boss):
    first = apply("2030-03-04", "2030-03-05").json()
    apply("2030-03-06", "2030-03-06")
    post(boss, first, "approve")
    response = client_for(worker).get(f"/api/balance/?year={YEAR}")
    assert response.status_code == 200
    assert response.json() == {"year": YEAR, "granted": 5, "used": 2, "pending": 1, "remaining": 2}


def test_balance_default_year_and_missing_row(worker, stranger):
    this_year = timezone.localdate().year
    body = client_for(stranger).get("/api/balance/").json()
    assert body == {"year": this_year, "granted": 0, "used": 0, "pending": 0, "remaining": 0}


def test_balance_bad_year(worker):
    response = client_for(worker).get("/api/balance/?year=올해")
    assert response.status_code == 400
    assert "year" in response.json()["fields"]


def test_balance_is_per_user(apply, boss):
    apply("2030-03-04", "2030-03-04")
    body = client_for(boss).get(f"/api/balance/?year={YEAR}").json()
    assert body["pending"] == 0 and body["granted"] == 0
