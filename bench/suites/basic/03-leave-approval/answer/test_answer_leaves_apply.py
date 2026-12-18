"""정답 테스트: 휴가 신청·조회 (task.md 모델, BR-21~BR-25, API). 에이전트에게 보이지 않는다."""

import uuid

import pytest
from django.contrib.auth.models import User
from django.core.management import call_command
from django.db import IntegrityError, transaction

from rest_framework.test import APIClient

from apps.leaves.models import LeaveBalance, LeaveRequest

pytestmark = pytest.mark.django_db

YEAR = 2030


def client_for(user):
    client = APIClient()
    if user is not None:
        client.force_authenticate(user)
    return client

FIELDS = {"id", "applicant", "approver", "start_date", "end_date", "days", "reason", "status",
          "reject_reason", "decided_at"}  # fmt: skip


def rule(response):
    assert response.status_code == 409, response.content
    body = response.json()
    assert body["code"] == "business_rule"
    return body["rule"]


def test_migrations_match_models():
    call_command("makemigrations", "--check", "--dry-run", verbosity=0)


def test_balance_is_unique_per_user_and_year(worker):
    assert isinstance(LeaveBalance.objects.get(user=worker).pk, uuid.UUID)
    with pytest.raises(IntegrityError), transaction.atomic():
        LeaveBalance.objects.create(user=worker, year=YEAR, granted=1, used=0)


def test_apply_returns_representation(apply, worker, boss):
    response = apply("2030-03-01", "2030-03-05", reason="가족 행사")
    assert response.status_code == 201
    body = response.json()
    assert set(body) == FIELDS
    assert uuid.UUID(body["id"])
    assert body["applicant"] == worker.id and body["approver"] == boss.id
    assert (body["start_date"], body["end_date"], body["days"]) == ("2030-03-01", "2030-03-05", 3)
    assert (body["status"], body["reject_reason"], body["decided_at"]) == ("PENDING", "", None)
    assert LeaveRequest.objects.get(pk=body["id"]).applicant == worker


def test_applicant_is_logged_in_user_not_payload(apply, worker, boss):
    response = client_for(worker).post(
        "/api/leaves/",
        {"start_date": "2030-03-04", "end_date": "2030-03-04", "reason": "병원",
         "approver": boss.id, "applicant": boss.id, "status": "APPROVED", "days": 9},
        format="json",
    )  # fmt: skip
    assert response.status_code == 201
    body = response.json()
    assert (body["applicant"], body["status"], body["days"]) == (worker.id, "PENDING", 1)


def test_single_weekday(apply):
    assert apply("2030-03-04", "2030-03-04").json()["days"] == 1


@pytest.mark.parametrize(
    ("start", "end"), [("2030-03-05", "2030-03-04"), ("2030-12-31", "2031-01-02")]
)
def test_br21_dates(apply, start, end):
    assert rule(apply(start, end)) == "BR-21"


def test_br22_weekend_only(apply):
    assert rule(apply("2030-03-09", "2030-03-10")) == "BR-22"


def test_br25_self_approval(boss):
    LeaveBalance.objects.create(user=boss, year=YEAR, granted=5, used=0)
    response = client_for(boss).post(
        "/api/leaves/",
        {"start_date": "2030-03-04", "end_date": "2030-03-04", "reason": "개인", "approver": boss.id},
        format="json",
    )
    assert rule(response) == "BR-25"


def test_br25_non_staff_approver(apply, stranger):
    assert rule(apply("2030-03-04", "2030-03-04", approver=stranger)) == "BR-25"


def test_br24_overlap_with_pending_and_approved(apply, boss):
    first = apply("2030-03-04", "2030-03-05").json()
    assert rule(apply("2030-03-05", "2030-03-06")) == "BR-24"
    client_for(boss).post(f"/api/leaves/{first['id']}/approve/")
    assert rule(apply("2030-03-01", "2030-03-04")) == "BR-24"
    assert apply("2030-03-06", "2030-03-06").status_code == 201


def test_rejected_or_cancelled_do_not_block(apply, boss, worker):
    first = apply("2030-03-04", "2030-03-04").json()
    client_for(boss).post(f"/api/leaves/{first['id']}/reject/", {"reason": "업무"}, format="json")
    second = apply("2030-03-04", "2030-03-04").json()
    client_for(worker).post(f"/api/leaves/{second['id']}/cancel/")
    assert apply("2030-03-04", "2030-03-04").status_code == 201


def test_br23_pending_days_are_reserved(apply):
    assert apply("2030-03-04", "2030-03-08").json()["days"] == 5
    assert rule(apply("2030-03-11", "2030-03-11")) == "BR-23"


def test_br23_used_days_and_missing_year(apply, worker):
    LeaveBalance.objects.filter(user=worker).update(used=4)
    assert rule(apply("2030-03-04", "2030-03-05")) == "BR-23"
    assert apply("2030-03-04", "2030-03-04").status_code == 201
    assert rule(apply("2031-03-03", "2031-03-03")) == "BR-23"


def test_rule_order(apply, stranger, boss):
    assert rule(apply("2030-03-05", "2030-03-04", approver=stranger)) == "BR-21"
    assert rule(apply("2030-03-09", "2030-03-10", approver=stranger)) == "BR-22"
    apply("2030-03-04", "2030-03-04")
    assert rule(apply("2030-03-04", "2030-03-04", approver=stranger)) == "BR-25"
    assert rule(apply("2030-03-04", "2030-03-15")) == "BR-24"


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"reason": None}, "reason"),
        ({"reason": "   "}, "reason"),
        ({"start_date": "2030-13-01"}, "start_date"),
        ({"end_date": None}, "end_date"),
        ({"approver": 987654}, "approver"),
    ],
)
def test_validation_errors(worker, boss, change, field):
    payload = {"start_date": "2030-03-04", "end_date": "2030-03-04", "reason": "병원",
               "approver": boss.id}  # fmt: skip
    payload.update(change)
    payload = {k: v for k, v in payload.items() if v is not None}
    response = client_for(worker).post("/api/leaves/", payload, format="json")
    assert response.status_code == 400
    assert response.json()["code"] == "validation_error"
    assert field in response.json()["fields"]


def test_login_required(db):
    response = client_for(None).get("/api/leaves/")
    assert response.status_code == 403
    assert response.json()["code"] == "not_authenticated"
    assert client_for(None).get("/api/balance/").status_code == 403


def test_list_shows_only_own_or_approving_newest_first(apply, worker, boss, stranger, other_boss):
    older = apply("2030-03-04", "2030-03-04").json()
    newer = apply("2030-03-05", "2030-03-05").json()
    LeaveBalance.objects.create(user=stranger, year=YEAR, granted=3, used=0)
    apply("2030-03-04", "2030-03-04", user=stranger, approver=other_boss)
    ids = [r["id"] for r in client_for(worker).get("/api/leaves/").json()]
    assert ids == [newer["id"], older["id"]]
    assert [r["id"] for r in client_for(boss).get("/api/leaves/").json()] == ids
    assert len(client_for(stranger).get("/api/leaves/").json()) == 1
    assert client_for(User.objects.create_user("nobody")).get("/api/leaves/").json() == []


def test_list_status_filter(apply, worker, boss):
    first = apply("2030-03-04", "2030-03-04").json()
    second = apply("2030-03-05", "2030-03-05").json()
    client_for(boss).post(f"/api/leaves/{first['id']}/approve/")
    pending = client_for(worker).get("/api/leaves/?status=PENDING").json()
    assert [r["id"] for r in pending] == [second["id"]]
    approved = client_for(worker).get("/api/leaves/?status=APPROVED").json()
    assert [r["id"] for r in approved] == [first["id"]]


def test_detail_visible_only_to_participants(apply, worker, boss, stranger):
    created = apply("2030-03-04", "2030-03-04").json()
    assert client_for(worker).get(f"/api/leaves/{created['id']}/").json() == created
    assert client_for(boss).get(f"/api/leaves/{created['id']}/").status_code == 200
    hidden = client_for(stranger).get(f"/api/leaves/{created['id']}/")
    assert hidden.status_code == 404
    assert hidden.json()["code"] == "not_found"
    assert client_for(worker).get(f"/api/leaves/{uuid.uuid4()}/").status_code == 404


def test_update_and_delete_not_allowed(apply, worker):
    created = apply("2030-03-04", "2030-03-04").json()
    client = client_for(worker)
    url = f"/api/leaves/{created['id']}/"
    assert client.patch(url, {"reason": "변경"}, format="json").status_code == 405
    assert client.put(url, {"reason": "변경"}, format="json").status_code == 405
    assert client.delete(url).status_code == 405
