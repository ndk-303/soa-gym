import os
import tempfile
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event

_tmp_db = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
_tmp_db.close()
with patch.dict(os.environ, {"MONOLITH_DATABASE_URL": f"sqlite:///{_tmp_db.name}", "ENVIRONMENT": "development", "SEED_DEMO_DATA": "true"}):
    from config import settings
    from database import engine
    from main import app
    from routers.billing import _vnpay_signature
    from seed import DEMO_ADMIN_EMAIL, DEMO_MEMBER_EMAIL, DEMO_PASSWORD, DEMO_TRAINER_EMAIL


@pytest.fixture(scope="module")
def client():
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c
    engine.dispose()
    if os.path.exists(_tmp_db.name):
        os.remove(_tmp_db.name)


@pytest.fixture(scope="module")
def auth_headers(client):
    res = client.post("/api/users/login", json={"email": DEMO_ADMIN_EMAIL, "password": DEMO_PASSWORD})
    assert res.status_code == 200
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def test_health_and_auth_guard(client, auth_headers):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "UP"
    assert r.json()["mode"] == "monolith"

    for path in ("/users", "/members", "/bookings", "/api/composite/bookings", "/api/auth/me"):
        assert client.get(path).status_code == 401

    me = client.get("/api/auth/me", headers=auth_headers)
    assert me.status_code == 200
    assert me.json()["email"] == DEMO_ADMIN_EMAIL


def test_booking_capacity_waitlist_and_promotion(client, auth_headers):
    slot = client.post(
        "/class-slots",
        headers=auth_headers,
        json={"class_id": 1, "start_time": "2026-12-01 09:00:00", "max_capacity": 1, "current_bookings": 0},
    )
    assert slot.status_code == 201
    slot_id = slot.json()["id"]

    # Create a second member so two members can book the 1-capacity slot
    u2 = client.post(
        "/users",
        headers=auth_headers,
        json={"email": "m2@gym.com", "full_name": "Member Two", "role": "member", "password": DEMO_PASSWORD},
    )
    assert u2.status_code == 201
    m2 = client.post(
        "/members",
        headers=auth_headers,
        json={"user_id": u2.json()["id"], "full_name": "Member Two", "email": "m2@gym.com", "status": "active", "membership_plan_id": 1},
    )
    assert m2.status_code == 201
    m2_id = m2.json()["id"]

    b1 = client.post("/bookings", headers=auth_headers, json={"member_id": 1, "slot_id": slot_id, "status": "confirmed"})
    assert b1.status_code == 201
    assert b1.json()["status"] == "confirmed"

    b2 = client.post("/bookings", headers=auth_headers, json={"member_id": m2_id, "slot_id": slot_id, "status": "confirmed"})
    assert b2.status_code == 201
    assert b2.json()["status"] == "waitlisted"
    assert b2.json()["waitlist_position"] == 1

    # Delete b1 -> slot decrements then promotes b2 to confirmed
    del_res = client.delete(f"/bookings/{b1.json()['id']}", headers=auth_headers)
    assert del_res.status_code == 200

    b2_after = client.get(f"/bookings/{b2.json()['id']}", headers=auth_headers)
    assert b2_after.status_code == 200
    assert b2_after.json()["status"] == "confirmed"
    assert b2_after.json()["waitlist_position"] is None


def test_attendance_and_billing_and_composite(client, auth_headers):
    # Member 1 is already checked_in from seed -> duplicate check-in returns 409
    dup = client.post(
        "/attendance",
        headers=auth_headers,
        json={"member_id": 1, "status": "checked_in", "check_in_time": "2026-12-01 10:00:00"},
    )
    assert dup.status_code == 409

    # Billing recalculation
    inv = client.post("/invoices", headers=auth_headers, json={"member_id": 1, "amount": 1000.0, "amount_paid": 0.0})
    assert inv.status_code == 201
    inv_id = inv.json()["id"]

    p1 = client.post("/payments", headers=auth_headers, json={"invoice_id": inv_id, "amount": 400.0, "payment_method": "cash"})
    assert p1.status_code == 201
    assert client.get(f"/invoices/{inv_id}", headers=auth_headers).json()["status"] == "partially_paid"

    p2 = client.post("/payments", headers=auth_headers, json={"invoice_id": inv_id, "amount": 600.0, "payment_method": "cash"})
    assert p2.status_code == 201
    assert client.get(f"/invoices/{inv_id}", headers=auth_headers).json()["status"] == "paid"

    # Composite endpoints
    for ep in ("bookings", "invoices", "payments", "attendance", "classes", "members", "slots"):
        res = client.get(f"/api/composite/{ep}", headers=auth_headers)
        assert res.status_code == 200
        assert isinstance(res.json(), list)


def _login(client, email, password=DEMO_PASSWORD):
    response = client.post("/api/users/login", json={"email": email, "password": password})
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _new_account(client, admin, email, role="user"):
    response = client.post("/api/users", headers=admin, json={
        "email": email, "full_name": "Test Account", "password": DEMO_PASSWORD, "role": role,
    })
    assert response.status_code == 201, response.text
    assert "password" not in response.json()
    return response.json()


def _new_slot(client, admin, date):
    response = client.post("/api/class-slots", headers=admin, json={
        "class_id": 1, "start_time": f"{date} 09:00:00", "max_capacity": 1,
    })
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_role_scope_and_password_serialization(client, auth_headers):
    member = _login(client, DEMO_MEMBER_EMAIL)
    stranger = _new_account(client, auth_headers, "trainer.other@gym.com", "trainer")
    unrelated_trainer = _login(client, stranger["email"])
    trainer = _login(client, DEMO_TRAINER_EMAIL)

    assert client.get("/api/users", headers=member).status_code == 403
    assert client.patch("/api/users/3/role", headers=member, json={"role": "admin"}).status_code == 403
    assert client.get("/api/composite/bookings", headers=unrelated_trainer).json() == []
    assert client.get("/api/composite/bookings", headers=trainer).json()
    assert client.get("/api/composite/attendance", headers=unrelated_trainer).json() == []
    assert all(row["member_id"] == 1 for row in client.get("/api/bookings", headers=member).json())
    assert client.post("/api/invoices", headers=member, json={"member_id": 1, "amount": 100}).status_code == 403
    for path in ("/api/users", "/api/composite/members", "/api/composite/classes"):
        response = client.get(path, headers=auth_headers)
        assert response.status_code == 200 and '"password"' not in response.text

    response = client.put(f"/api/users/{stranger['id']}", headers=auth_headers, json={**stranger, "is_active": False})
    assert response.status_code == 200
    assert client.get("/api/auth/me", headers=unrelated_trainer).status_code == 401


def test_booking_failure_rolls_back_and_simultaneous_bookings_respect_capacity(client, auth_headers):
    slot = _new_slot(client, auth_headers, "2026-12-02")

    def fail_insert(_conn, _cursor, statement, _params, _ctx, _many):
        if statement.startswith("INSERT INTO bookings"):
            raise RuntimeError("Simulated booking write failure")

    event.listen(engine, "before_cursor_execute", fail_insert)
    try:
        response = client.post("/api/bookings", headers=auth_headers, json={"member_id": 1, "slot_id": slot})
        assert response.status_code == 500
    finally:
        event.remove(engine, "before_cursor_execute", fail_insert)
    assert client.get(f"/api/class-slots/{slot}", headers=auth_headers).json()["current_bookings"] == 0

    account = _new_account(client, auth_headers, "waitlist@gym.com")
    other = _login(client, account["email"])
    profile = client.put("/api/members/me", headers=other).json()

    def book(member):
        response = client.post("/api/bookings", headers=auth_headers, json={"member_id": member, "slot_id": slot})
        assert response.status_code == 201, response.text
        return response.json()["status"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(book, [1, profile["id"]])) == ["confirmed", "waitlisted"]
    summary = client.get("/api/composite/slots", headers=other).json()
    assert next(row for row in summary if row["id"] == slot)["current_bookings"] == 1


def test_enrollment_activates_once_after_vnpay_ipn(client, auth_headers, monkeypatch):
    monkeypatch.setattr(settings, "VNPAY_TMN_CODE", "LOCALTEST")
    monkeypatch.setattr(settings, "VNPAY_HASH_SECRET", "checkout-integration-test-key")
    monkeypatch.setattr(settings, "VNPAY_RESULT_URL", "")
    account = _new_account(client, auth_headers, "enrollment@gym.com")
    member = _login(client, account["email"])
    profile = client.put("/api/members/me", headers=member).json()
    response = client.post("/api/members/me/enrollments", headers=member, json={"plan_id": 2})
    assert response.status_code == 201, response.text
    invoice = response.json()
    assert invoice["status"] == "pending"
    assert client.post("/api/members/me/enrollments", headers=member, json={"plan_id": 2}).json()["id"] == invoice["id"]
    assert client.get(f"/api/members/{profile['id']}", headers=member).json()["membership_plan_id"] is None

    checkout = client.post(
        "/api/payments/vnpay/create",
        headers={**member, "X-Forwarded-For": "::1"},
        json={"invoice_id": invoice["id"]},
    )
    assert checkout.status_code == 200, checkout.text
    reference = checkout.json()["transaction_ref"]
    assert reference.startswith("GYMM")
    assert "vnp_IpAddr=127.0.0.1" in checkout.json()["payment_url"]
    retry = client.post("/api/payments/vnpay/create", headers=member, json={"invoice_id": invoice["id"]})
    assert retry.json()["transaction_ref"] == reference
    params = {
        "vnp_TmnCode": settings.VNPAY_TMN_CODE,
        "vnp_TxnRef": reference,
        "vnp_Amount": str(int(invoice["amount"] * 100)),
        "vnp_ResponseCode": "00",
        "vnp_TransactionStatus": "00",
    }
    params["vnp_SecureHash"] = _vnpay_signature(params)
    assert client.get("/api/payments/vnpay/ipn", params=params).json()["RspCode"] == "00"
    assert client.get("/api/payments/vnpay/ipn", params=params).json()["RspCode"] == "02"
    assert client.get("/api/payments/vnpay/return", params=params).json()["status"] == "paid"
    assert client.get(f"/api/members/{profile['id']}", headers=member).json()["membership_plan_id"] == 2
    assert client.get("/api/auth/me", headers=member).json()["role"] == "member"
    payments = client.get("/api/payments", headers=member).json()
    assert len(payments) == 1 and payments[0]["invoice_id"] == invoice["id"]


def test_vnpay_return_settles_on_localhost_and_redirects_status(client, auth_headers, monkeypatch):
    monkeypatch.setattr(settings, "VNPAY_TMN_CODE", "LOCALTEST")
    monkeypatch.setattr(settings, "VNPAY_HASH_SECRET", "checkout-integration-test-key")
    monkeypatch.setattr(settings, "VNPAY_RESULT_URL", "")

    # 1) Localhost return URL settles payment even without prior IPN, and handles uppercase hash
    account = _new_account(client, auth_headers, "localhost-return@gym.com")
    member = _login(client, account["email"])
    profile = client.put("/api/members/me", headers=member).json()
    invoice = client.post("/api/members/me/enrollments", headers=member, json={"plan_id": 2}).json()
    reference = client.post("/api/payments/vnpay/create", headers=member, json={"invoice_id": invoice["id"]}).json()["transaction_ref"]

    params = {
        "vnp_TmnCode": settings.VNPAY_TMN_CODE,
        "vnp_TxnRef": reference,
        "vnp_Amount": str(int(invoice["amount"] * 100)),
        "vnp_ResponseCode": "00",
        "vnp_TransactionStatus": "00",
    }
    params["vnp_SecureHash"] = _vnpay_signature(params).upper()
    ret = client.get("/api/payments/vnpay/return", params=params)
    assert ret.status_code == 200
    assert ret.json()["status"] == "paid"
    assert client.get("/api/payments/vnpay/ipn", params=params).json()["RspCode"] == "02"
    assert client.get(f"/api/members/{profile['id']}", headers=member).json()["membership_plan_id"] == 2
    assert len(client.get("/api/payments", headers=member).json()) == 1

    # 2) Cancelled checkout redirects with vnpay_status=cancelled and keeps invoice pending
    monkeypatch.setattr(settings, "VNPAY_RESULT_URL", "http://localhost:5173/?tab=history")
    cancel_acc = _new_account(client, auth_headers, "cancel-return@gym.com")
    cancel_member = _login(client, cancel_acc["email"])
    client.put("/api/members/me", headers=cancel_member)
    cancel_inv = client.post("/api/members/me/enrollments", headers=cancel_member, json={"plan_id": 1}).json()
    cancel_ref = client.post("/api/payments/vnpay/create", headers=cancel_member, json={"invoice_id": cancel_inv["id"]}).json()["transaction_ref"]
    cancel_params = {
        "vnp_TmnCode": settings.VNPAY_TMN_CODE,
        "vnp_TxnRef": cancel_ref,
        "vnp_Amount": str(int(cancel_inv["amount"] * 100)),
        "vnp_ResponseCode": "24",
        "vnp_TransactionStatus": "02",
    }
    cancel_params["vnp_SecureHash"] = _vnpay_signature(cancel_params)
    redir = client.get("/api/payments/vnpay/return", params=cancel_params, follow_redirects=False)
    assert redir.status_code == 303
    location = redir.headers["location"]
    assert "vnpay_status=cancelled" in location
    assert f"invoice_id={cancel_inv['id']}" in location
    assert client.get(f"/api/invoices/{cancel_inv['id']}", headers=cancel_member).json()["status"] == "pending"


def test_attendance_delete_requires_administrator(client, auth_headers):
    response = client.post("/api/attendance", headers=auth_headers, json={
        "member_id": 1, "status": "checked_out", "check_in_time": "2026-12-02 09:00:00",
        "check_out_time": "2026-12-02 10:00:00",
    })
    assert response.status_code == 201
    path = f"/api/attendance/{response.json()['id']}"
    assert client.delete(path, headers=_login(client, DEMO_MEMBER_EMAIL)).status_code == 403
    assert client.delete(path, headers=auth_headers).status_code == 200
    assert client.get(path, headers=auth_headers).status_code == 404


def test_membership_activation_after_full_counter_payment(client, auth_headers):
    account = _new_account(client, auth_headers, "counter@gym.com")
    member = _login(client, account["email"])
    assert client.put("/api/members/me", headers=member).status_code == 200
    enrollment = client.post("/api/members/me/enrollments", headers=member, json={"plan_id": 1})
    assert enrollment.status_code == 201
    invoice = enrollment.json()
    for amount, expected_status in ((1000, "partially_paid"), (invoice["amount"] - 1000, "paid")):
        payment = client.post("/api/payments", headers=auth_headers, json={
            "invoice_id": invoice["id"], "amount": amount, "payment_method": "cash",
        })
        assert payment.status_code == 201, payment.text
        assert client.get(f"/api/invoices/{invoice['id']}", headers=member).json()["status"] == expected_status
        profile = client.get("/api/members", headers=member).json()[0]
        assert profile["membership_plan_id"] == (1 if expected_status == "paid" else None)
