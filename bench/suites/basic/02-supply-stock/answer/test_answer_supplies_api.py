"""정답 테스트: 소모품 API (task.md API 표). 에이전트에게 보이지 않는다."""

import uuid

import pytest

pytestmark = pytest.mark.django_db

FIELDS = {"id", "code", "name", "unit", "quantity", "safety_stock", "is_active", "below_safety"}


def url(item, tail=""):
    return f"/api/supplies/{item['id']}/{tail}"


def test_create_returns_representation_and_ignores_quantity(api, make):
    body = make(code="CLIP-100", name="클립", unit="BOX", safety_stock=3, quantity=50)
    assert set(body) == FIELDS
    assert uuid.UUID(body["id"])
    assert body["quantity"] == 0
    assert body["safety_stock"] == 3
    assert body["is_active"] is True
    assert body["below_safety"] is True


@pytest.mark.parametrize(
    ("payload", "field"),
    [
        ({"name": "볼펜", "unit": "EA"}, "code"),
        ({"code": "pen-01", "name": "볼펜", "unit": "EA"}, "code"),
        ({"code": "AB", "name": "볼펜", "unit": "EA"}, "code"),
        ({"code": "PEN-01", "unit": "EA"}, "name"),
        ({"code": "PEN-01", "name": "   ", "unit": "EA"}, "name"),
        ({"code": "PEN-01", "name": "볼펜", "unit": "KG"}, "unit"),
        ({"code": "PEN-01", "name": "볼펜", "unit": "EA", "safety_stock": -1}, "safety_stock"),
    ],
)
def test_create_validation_errors(api, payload, field):
    response = api.post("/api/supplies/", payload, format="json")
    assert response.status_code == 400
    body = response.json()
    assert body["code"] == "validation_error"
    assert field in body["fields"]


def test_duplicate_code_is_validation_error(api, make):
    make(code="PEN-01")
    response = api.post("/api/supplies/", {"code": "PEN-01", "name": "또", "unit": "EA"},
                        format="json")  # fmt: skip
    assert response.status_code == 400
    assert "code" in response.json()["fields"]


def test_list_sorted_by_code_and_hides_inactive(api, make):
    make(code="ZZZ")
    make(code="AAA")
    hidden = make(code="MMM")
    api.patch(url(hidden), {"is_active": False}, format="json")
    response = api.get("/api/supplies/")
    assert response.status_code == 200
    assert [s["code"] for s in response.json()] == ["AAA", "ZZZ"]
    every = api.get("/api/supplies/?include_inactive=true").json()
    assert [s["code"] for s in every] == ["AAA", "MMM", "ZZZ"]


def test_list_below_safety_filter_combines(api, make):
    low = make(code="LOW", safety_stock=5)
    make(code="OK0", safety_stock=0)
    off = make(code="OFF", safety_stock=5)
    api.post(url(low, "receive/"), {"amount": 2}, format="json")
    api.patch(url(off), {"is_active": False}, format="json")
    assert [s["code"] for s in api.get("/api/supplies/?below_safety=true").json()] == ["LOW"]
    both = api.get("/api/supplies/?below_safety=true&include_inactive=true").json()
    assert [s["code"] for s in both] == ["LOW", "OFF"]


def test_detail_and_not_found(api, make):
    item = make()
    assert api.get(url(item)).json() == item
    missing = api.get(f"/api/supplies/{uuid.uuid4()}/")
    assert missing.status_code == 404
    assert missing.json()["code"] == "not_found"


def test_patch_updates_allowed_fields_and_ignores_quantity(api, make):
    item = make()
    response = api.patch(url(item), {"name": "복사 용지", "unit": "SET", "safety_stock": 7,
                                     "quantity": 99, "code": item["code"]}, format="json")  # fmt: skip
    assert response.status_code == 200
    body = response.json()
    assert (body["name"], body["unit"], body["safety_stock"], body["quantity"]) == (
        "복사 용지", "SET", 7, 0,
    )  # fmt: skip


def test_patch_code_change_is_rejected(api, make):
    item = make()
    response = api.patch(url(item), {"code": "NEW-CODE"}, format="json")
    assert response.status_code == 400
    assert "code" in response.json()["fields"]
    assert api.get(url(item)).json()["code"] == item["code"]


def test_delete_not_allowed(api, make):
    item = make()
    assert api.delete(url(item)).status_code == 405
    assert api.get(url(item)).status_code == 200


def test_receive_and_issue_return_supply(api, make):
    item = make(safety_stock=5)
    received = api.post(url(item, "receive/"), {"amount": 8, "note": "입고"}, format="json")
    assert received.status_code == 200
    assert received.json()["quantity"] == 8 and received.json()["below_safety"] is False
    issued = api.post(url(item, "issue/"), {"amount": 5}, format="json")
    assert issued.status_code == 200
    assert set(issued.json()) == FIELDS
    assert issued.json()["quantity"] == 3 and issued.json()["below_safety"] is True


@pytest.mark.parametrize("amount", [0, -1])
def test_non_positive_amount_is_br11(api, make, amount):
    item = make()
    response = api.post(url(item, "receive/"), {"amount": amount}, format="json")
    assert response.status_code == 409
    assert response.json()["code"] == "business_rule"
    assert response.json()["rule"] == "BR-11"


@pytest.mark.parametrize("payload", [{}, {"amount": "많이"}])
def test_bad_amount_is_validation_error(api, make, payload):
    item = make()
    response = api.post(url(item, "issue/"), payload, format="json")
    assert response.status_code == 400
    assert "amount" in response.json()["fields"]


def test_inactive_and_over_stock_rules(api, make):
    item = make()
    over = api.post(url(item, "issue/"), {"amount": 1}, format="json")
    assert (over.status_code, over.json()["rule"]) == (409, "BR-12")
    api.patch(url(item), {"is_active": False}, format="json")
    off = api.post(url(item, "receive/"), {"amount": 1}, format="json")
    assert (off.status_code, off.json()["rule"]) == (409, "BR-13")
    assert api.get(url(item, "movements/")).json() == []


def test_move_unknown_supply_is_404(api):
    response = api.post(f"/api/supplies/{uuid.uuid4()}/receive/", {"amount": 1}, format="json")
    assert response.status_code == 404


def test_movements_newest_first(api, make):
    item = make()
    api.post(url(item, "receive/"), {"amount": 10, "note": "첫 입고"}, format="json")
    api.post(url(item, "issue/"), {"amount": 3, "note": "총무팀"}, format="json")
    api.post(url(item, "receive/"), {"amount": 1}, format="json")
    response = api.get(url(item, "movements/"))
    assert response.status_code == 200
    rows = response.json()
    assert [(r["kind"], r["amount"], r["note"]) for r in rows] == [
        ("IN", 1, ""), ("OUT", 3, "총무팀"), ("IN", 10, "첫 입고"),
    ]  # fmt: skip
    assert set(rows[0]) == {"id", "kind", "amount", "note", "created_at"}


def test_movements_only_for_that_supply(api, make):
    first, second = make(code="AAA"), make(code="BBB")
    api.post(url(first, "receive/"), {"amount": 1}, format="json")
    assert api.get(url(second, "movements/")).json() == []
