import pytest
from fastapi.testclient import TestClient

from main import app

@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c

def test_startup_seeds_billing(client):
    res_invoices = client.get("/invoices")
    assert res_invoices.status_code == 200
    invoices = res_invoices.json()
    assert len(invoices) >= 2

    res_payments = client.get("/payments")
    assert res_payments.status_code == 200
    payments = res_payments.json()
    assert len(payments) >= 1
    assert payments[0]["payment_method"] == "bank_transfer"

def test_invoice_crud(client):
    new_invoice = {
        "member_id": 2,
        "amount": 750000.0,
        "amount_paid": 0.0,
        "status": "pending"
    }
    # Create
    create_res = client.post("/invoices", json=new_invoice)
    assert create_res.status_code == 201
    invoice_id = create_res.json()["id"]

    # Read
    get_res = client.get(f"/invoices/{invoice_id}")
    assert get_res.status_code == 200
    assert get_res.json()["amount"] == 750000.0

    # Update
    update_res = client.put(f"/invoices/{invoice_id}", json={
        "member_id": 2,
        "amount": 750000.0,
        "amount_paid": 750000.0,
        "status": "paid"
    })
    assert update_res.status_code == 200
    assert update_res.json()["status"] == "paid"
    assert update_res.json()["amount_paid"] == 750000.0

    # Delete
    del_res = client.delete(f"/invoices/{invoice_id}")
    assert del_res.status_code == 200
    assert client.get(f"/invoices/{invoice_id}").status_code == 404

def test_payment_crud(client):
    new_payment = {
        "invoice_id": 2,
        "amount": 250000.0,
        "payment_method": "credit_card",
        "notes": "Thanh toan qua POS"
    }
    # Create
    create_res = client.post("/payments", json=new_payment)
    assert create_res.status_code == 201
    payment_id = create_res.json()["id"]

    # Read
    get_res = client.get(f"/payments/{payment_id}")
    assert get_res.status_code == 200
    assert get_res.json()["payment_method"] == "credit_card"

    # Update
    update_res = client.put(f"/payments/{payment_id}", json={
        "invoice_id": 2,
        "amount": 250000.0,
        "payment_method": "cash",
        "notes": "Doi sang tien mat"
    })
    assert update_res.status_code == 200
    assert update_res.json()["payment_method"] == "cash"

    # Delete
    del_res = client.delete(f"/payments/{payment_id}")
    assert del_res.status_code == 200
    assert client.get(f"/payments/{payment_id}").status_code == 404


def test_payment_atomic_transaction_updates_invoice(client):
    # 1. Non-existent invoice_id returns 404
    res_missing = client.post("/payments", json={
        "invoice_id": 999999,
        "amount": 100000.0,
        "payment_method": "cash",
        "notes": "Should fail",
    })
    assert res_missing.status_code == 404

    # 2. Create pending invoice (1,000,000 VND)
    inv_res = client.post("/invoices", json={
        "member_id": 88,
        "amount": 1000000.0,
        "amount_paid": 0.0,
        "status": "pending",
    })
    assert inv_res.status_code == 201
    invoice_id = inv_res.json()["id"]

    pay1_id = None
    pay2_id = None
    try:
        # 3. Record partial payment 400,000 -> Invoice becomes partially_paid
        p1_res = client.post("/payments", json={
            "invoice_id": invoice_id,
            "amount": 400000.0,
            "payment_method": "cash",
            "notes": "Dot 1",
        })
        assert p1_res.status_code == 201
        pay1_id = p1_res.json()["id"]

        inv1 = client.get(f"/invoices/{invoice_id}").json()
        assert inv1["amount_paid"] == 400000.0
        assert inv1["status"] == "partially_paid"

        # 4. Record remaining payment 600,000 -> Invoice becomes paid
        p2_res = client.post("/payments", json={
            "invoice_id": invoice_id,
            "amount": 600000.0,
            "payment_method": "bank_transfer",
            "notes": "Dot 2",
        })
        assert p2_res.status_code == 201
        pay2_id = p2_res.json()["id"]

        inv2 = client.get(f"/invoices/{invoice_id}").json()
        assert inv2["amount_paid"] == 1000000.0
        assert inv2["status"] == "paid"

        # 5. Delete payment 2 -> Invoice atomically rolls back to 400,000 partially_paid
        assert client.delete(f"/payments/{pay2_id}").status_code == 200
        pay2_id = None
        inv3 = client.get(f"/invoices/{invoice_id}").json()
        assert inv3["amount_paid"] == 400000.0
        assert inv3["status"] == "partially_paid"

        # 6. Delete payment 1 -> Invoice atomically reverts to 0.0 pending
        assert client.delete(f"/payments/{pay1_id}").status_code == 200
        pay1_id = None
        inv4 = client.get(f"/invoices/{invoice_id}").json()
        assert inv4["amount_paid"] == 0.0
        assert inv4["status"] == "pending"
    finally:
        if pay2_id:
            client.delete(f"/payments/{pay2_id}")
        if pay1_id:
            client.delete(f"/payments/{pay1_id}")
        client.delete(f"/invoices/{invoice_id}")


def test_vnpay_create_and_return_flow(client):
    from urllib.parse import parse_qs, urlparse
    from config import settings
    from main import _vnpay_signature

    # Ensure .env TMN_CODE and HASH_SECRET are loaded (test isolation fallback if CI lacks .env)
    assert settings.VNPAY_TMN_CODE, "VNPAY_TMN_CODE should be configured in .env"
    assert settings.VNPAY_HASH_SECRET, "VNPAY_HASH_SECRET should be configured in .env"

    inv_res = client.post("/invoices", json={
        "member_id": 77,
        "amount": 500000.0,
        "amount_paid": 0.0,
        "status": "pending",
    })
    assert inv_res.status_code == 201
    invoice_id = inv_res.json()["id"]
    created_payment_id = None

    try:
        # 1. Create VNPay payment URL
        create_res = client.post("/payments/vnpay/create", json={"invoice_id": invoice_id})
        assert create_res.status_code == 200
        data = create_res.json()
        txn_ref = data["transaction_ref"]
        assert txn_ref.startswith(f"GYM{invoice_id}T")

        parsed = urlparse(data["payment_url"])
        qs = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        assert qs["vnp_TmnCode"] == settings.VNPAY_TMN_CODE
        assert qs["vnp_Amount"] == "50000000"
        assert qs["vnp_TxnRef"] == txn_ref
        assert qs["vnp_ReturnUrl"] == settings.VNPAY_RETURN_URL
        assert qs["vnp_IpAddr"] == "127.0.0.1"
        assert "vnp_SecureHash" in qs

        # 2. Invalid signature -> redirects with invalid_signature, no payment created
        bad_params = {
            "vnp_TmnCode": settings.VNPAY_TMN_CODE,
            "vnp_Amount": "50000000",
            "vnp_TxnRef": txn_ref,
            "vnp_ResponseCode": "00",
            "vnp_TransactionStatus": "00",
            "vnp_SecureHash": "tampered_hash",
        }
        res_bad_sig = client.get("/payments/vnpay/return", params=bad_params, follow_redirects=False)
        assert res_bad_sig.status_code == 302
        assert "vnpay_status=invalid_signature" in res_bad_sig.headers["location"]
        assert client.get(f"/invoices/{invoice_id}").json()["status"] == "pending"

        # 3. Cancelled by user (code=24) with valid signature -> redirects failed, no payment created
        cancel_params = {
            "vnp_TmnCode": settings.VNPAY_TMN_CODE,
            "vnp_Amount": "50000000",
            "vnp_TxnRef": txn_ref,
            "vnp_ResponseCode": "24",
            "vnp_TransactionStatus": "02",
        }
        cancel_params["vnp_SecureHash"] = _vnpay_signature(cancel_params)
        res_cancel = client.get("/payments/vnpay/return", params=cancel_params, follow_redirects=False)
        assert res_cancel.status_code == 302
        assert "vnpay_status=failed" in res_cancel.headers["location"]
        assert "code=24" in res_cancel.headers["location"]
        assert client.get(f"/invoices/{invoice_id}").json()["status"] == "pending"

        # 4. Successful return (code=00) with valid signature -> records Payment + marks Invoice paid
        ok_params = {
            "vnp_TmnCode": settings.VNPAY_TMN_CODE,
            "vnp_Amount": "50000000",
            "vnp_TxnRef": txn_ref,
            "vnp_ResponseCode": "00",
            "vnp_TransactionStatus": "00",
            "vnp_BankCode": "NCB",
            "vnp_TransactionNo": "14000001",
        }
        ok_params["vnp_SecureHash"] = _vnpay_signature(ok_params)
        res_ok = client.get("/payments/vnpay/return", params=ok_params, follow_redirects=False)
        assert res_ok.status_code == 302
        assert "vnpay_status=success" in res_ok.headers["location"]
        assert f"invoice_id={invoice_id}" in res_ok.headers["location"]

        inv_after = client.get(f"/invoices/{invoice_id}").json()
        assert inv_after["amount_paid"] == 500000.0
        assert inv_after["status"] == "paid"

        matching = [p for p in client.get("/payments").json() if p.get("transaction_ref") == txn_ref]
        assert len(matching) == 1
        created_payment_id = matching[0]["id"]
        assert matching[0]["payment_method"] == "vnpay"

        # 5. Idempotency: duplicate return call does not create duplicate payment or error
        res_dup = client.get("/payments/vnpay/return", params=ok_params, follow_redirects=False)
        assert res_dup.status_code == 302
        assert "vnpay_status=success" in res_dup.headers["location"]
        matching_after = [p for p in client.get("/payments").json() if p.get("transaction_ref") == txn_ref]
        assert len(matching_after) == 1

        # 6. Already paid invoice cannot create new VNPay URL
        res_paid = client.post("/payments/vnpay/create", json={"invoice_id": invoice_id})
        assert res_paid.status_code == 400
    finally:
        if created_payment_id:
            client.delete(f"/payments/{created_payment_id}")
        client.delete(f"/invoices/{invoice_id}")


@pytest.fixture
def registration_services(monkeypatch):
    import httpx
    import main

    monkeypatch.setattr(main.settings, "VNPAY_TMN_CODE", "TEST")
    monkeypatch.setattr(main.settings, "VNPAY_HASH_SECRET", "secret")
    state = {
        "member": {"user_id": 42, "full_name": "Test Member", "email": "member@example.com",
                   "status": "inactive", "membership_plan_id": 1},
        "plan": {"id": 2, "price": 750000, "is_active": True},
        "updates": [],
        "invoice_ids": [],
        "fail_update": False,
    }

    def get(url, **kwargs):
        if url.endswith("/members/99"):
            body = state["member"]
        elif url.endswith("/membership-plans/2"):
            body = state["plan"]
        else:
            return httpx.Response(404, request=httpx.Request("GET", url))
        return httpx.Response(200, json=body, request=httpx.Request("GET", url))

    def put(url, json, **kwargs):
        if state["fail_update"]:
            raise httpx.ConnectError("unavailable")
        state["updates"].append(json.copy())
        state["member"].update(json)
        return httpx.Response(200, json=state["member"], request=httpx.Request("PUT", url))

    monkeypatch.setattr(main.httpx, "get", get)
    monkeypatch.setattr(main.httpx, "put", put)
    yield state

    # Registration invoices cannot be changed through the public CRUD endpoints.
    from database import SessionLocal
    from models import Invoice, Payment
    with SessionLocal() as db:
        db.query(Payment).filter(Payment.invoice_id.in_(state["invoice_ids"])).delete(synchronize_session=False)
        db.query(Invoice).filter(Invoice.id.in_(state["invoice_ids"])).delete(synchronize_session=False)
        db.commit()


def _registration_callback(client, ref, **overrides):
    from main import _vnpay_signature
    params = {
        "vnp_TmnCode": "TEST", "vnp_Amount": "75000000", "vnp_TxnRef": ref,
        "vnp_ResponseCode": "00", "vnp_TransactionStatus": "00",
    }
    params.update(overrides)
    params["vnp_SecureHash"] = _vnpay_signature(params)
    return client.get("/payments/vnpay/return", params=params, follow_redirects=False)


def test_vnpay_registration_success_and_rejected_callbacks(client, registration_services, monkeypatch):
    from urllib.parse import parse_qs, urlparse
    state = registration_services
    headers = {"x-user-id": "42", "x-user-role": "member"}
    res = client.post("/payments/vnpay/register", headers=headers,
                      json={"member_id": 99, "plan_id": 2, "amount": 1})
    assert res.status_code == 200
    data = res.json()
    invoice_id, ref = data["invoice_id"], data["transaction_ref"]
    state["invoice_ids"].append(invoice_id)
    assert parse_qs(urlparse(data["payment_url"]).query)["vnp_Amount"] == ["75000000"]
    invoice = client.get(f"/invoices/{invoice_id}").json()
    assert invoice["plan_id"] == 2 and invoice["amount"] == 750000
    assert invoice["status"] == "pending" and state["updates"] == []
    assert client.put(f"/invoices/{invoice_id}", json={
        "member_id": 99, "amount": 1, "amount_paid": 1, "status": "paid",
    }).status_code == 400
    assert client.delete(f"/invoices/{invoice_id}").status_code == 400
    assert client.post("/payments", json={"invoice_id": invoice_id, "amount": 750000,
                                         "payment_method": "cash"}).status_code == 400
    monkeypatch.setattr("main._query_vnpay_attempt", lambda request, ref: {
        "vnp_ResponseCode": "00", "vnp_TransactionStatus": "01", "_expired": False,
    })
    assert client.post("/payments/vnpay/create", headers=headers,
                       json={"invoice_id": invoice_id}).status_code == 409

    bad_signature = client.get("/payments/vnpay/return", params={
        "vnp_TxnRef": ref, "vnp_SecureHash": "invalid",
    }, follow_redirects=False)
    assert "invalid_signature" in bad_signature.headers["location"]
    for overrides in (
        {"vnp_ResponseCode": "24", "vnp_TransactionStatus": "02"},
        {"vnp_Amount": "100"},
        {"vnp_TxnRef": ref + "OTHER"},
        {"vnp_TmnCode": "OTHER"},
        {"vnp_TransactionStatus": ""},
    ):
        result = _registration_callback(client, ref, **overrides)
        assert "vnpay_status=failed" in result.headers["location"]
    assert client.get(f"/invoices/{invoice_id}").json()["status"] == "pending"
    assert state["updates"] == []
    # A signed cancellation leaves the invoice pending and allows a fresh,
    # full-price attempt from history, not a partial or another member's attempt.
    assert client.post("/payments/vnpay/create", headers={"x-user-id": "43"},
                       json={"invoice_id": invoice_id}).status_code == 403
    assert client.post("/payments/vnpay/create", headers=headers,
                       json={"invoice_id": invoice_id, "amount": 1}).status_code == 400
    retry = client.post("/payments/vnpay/create", headers=headers, json={"invoice_id": invoice_id})
    assert retry.status_code == 200
    old_ref = ref
    ref = retry.json()["transaction_ref"]
    assert ref != old_ref
    assert "vnpay_status=failed" in _registration_callback(client, old_ref).headers["location"]

    result = _registration_callback(client, ref)
    assert "vnpay_status=success" in result.headers["location"]
    assert client.get(f"/invoices/{invoice_id}").json()["status"] == "paid"
    assert state["updates"] == [{
        "user_id": 42, "full_name": "Test Member", "email": "member@example.com",
        "status": "active", "membership_plan_id": 2,
    }]
    assert "vnpay_status=success" in _registration_callback(client, ref).headers["location"]
    assert len(state["updates"]) == 1
    payments = [p for p in client.get("/payments").json() if p.get("transaction_ref") == ref]
    assert len(payments) == 1
    payment_id = payments[0]["id"]
    assert client.delete(f"/payments/{payment_id}").status_code == 400
    assert client.put(f"/payments/{payment_id}", json={
        "invoice_id": invoice_id, "amount": 1, "payment_method": "cash",
    }).status_code == 400


def test_vnpay_registration_retries_activation(client, registration_services):
    state = registration_services
    res = client.post("/payments/vnpay/register", headers={"x-user-id": "42", "x-user-role": "member"},
                      json={"member_id": 99, "plan_id": 2})
    assert res.status_code == 200
    invoice_id, ref = res.json()["invoice_id"], res.json()["transaction_ref"]
    state["invoice_ids"].append(invoice_id)
    headers = {"x-user-id": "42", "x-user-role": "member"}
    retry_url = f"/payments/vnpay/activate/{invoice_id}"
    assert client.post(retry_url).status_code == 401
    assert client.post(retry_url, headers={"x-user-id": "43"}).status_code == 403
    assert client.post(retry_url, headers=headers).status_code == 400
    state["fail_update"] = True
    assert "activation_pending" in _registration_callback(client, ref).headers["location"]
    invoice = client.get(f"/invoices/{invoice_id}").json()
    assert invoice["status"] == "paid" and invoice["membership_activated"] is False
    assert "activation_pending" in _registration_callback(
        client, ref, vnp_ResponseCode="24", vnp_TransactionStatus="02",
    ).headers["location"]
    assert state["updates"] == []
    assert client.post(retry_url, headers=headers).status_code == 503
    state["fail_update"] = False
    assert client.post(retry_url, headers=headers).json() == {
        "invoice_id": invoice_id, "membership_activated": True,
    }
    assert client.post(retry_url, headers=headers).status_code == 200
    assert "vnpay_status=success" in _registration_callback(client, ref).headers["location"]
    assert len(state["updates"]) == 1
    assert len([p for p in client.get("/payments").json() if p.get("transaction_ref") == ref]) == 1


def test_vnpay_registration_validates_identity_member_and_plan(client, registration_services):
    state = registration_services
    body = {"member_id": 99, "plan_id": 2}
    assert client.post("/payments/vnpay/register", json=body).status_code == 401
    assert client.post("/payments/vnpay/register", json=body, headers={"x-user-id": "43"}).status_code == 403
    headers = {"x-user-id": "42", "x-user-role": "member"}
    assert client.post("/payments/vnpay/register", headers=headers,
                       json={"member_id": 100, "plan_id": 2}).status_code == 404
    assert client.post("/payments/vnpay/register", headers=headers,
                       json={"member_id": 99, "plan_id": 3}).status_code == 404
    state["plan"]["is_active"] = False
    assert client.post("/payments/vnpay/register", headers=headers, json=body).status_code == 400
    assert state["updates"] == []


def test_manual_payments_cannot_exceed_balance_on_create_update_or_move(client):
    invoices = []
    payments = []
    try:
        for amount in (100, 50):
            response = client.post("/invoices", json={
                "member_id": 88, "amount": amount, "amount_paid": 0, "status": "pending",
            })
            invoices.append(response.json()["id"])
        def body(invoice_id, amount):
            return {"invoice_id": invoice_id, "amount": amount, "payment_method": "cash"}
        first = client.post("/payments", json=body(invoices[0], 70))
        payments.append(first.json()["id"])
        second = client.post("/payments", json=body(invoices[1], 30))
        payments.append(second.json()["id"])
        assert client.post("/payments", json=body(invoices[0], 31)).status_code == 400
        assert client.put(f"/payments/{payments[0]}", json=body(invoices[0], 101)).status_code == 400
        assert client.put(f"/payments/{payments[0]}", json=body(invoices[1], 21)).status_code == 400
        assert client.put(f"/payments/{payments[0]}", json=body(invoices[0], 100)).status_code == 200
        assert client.get(f"/invoices/{invoices[0]}").json()["amount_paid"] == 100
        assert client.get(f"/invoices/{invoices[1]}").json()["amount_paid"] == 30
    finally:
        for payment in payments:
            client.delete(f"/payments/{payment}")
        for invoice in invoices:
            client.delete(f"/invoices/{invoice}")


def test_vnpay_callback_does_not_pay_cancelled_invoice(client, registration_services):
    invoice = client.post("/invoices", json={
        "member_id": 88, "amount": 750000, "amount_paid": 0, "status": "pending",
    }).json()
    invoice_id = invoice["id"]
    try:
        attempt = client.post("/payments/vnpay/create", json={"invoice_id": invoice_id}).json()
        assert client.put(f"/invoices/{invoice_id}", json={
            "member_id": 88, "amount": 750000, "amount_paid": 0, "status": "cancelled",
        }).status_code == 200
        callback = _registration_callback(client, attempt["transaction_ref"])
        assert "code=invoice_cancelled" in callback.headers["location"]
        current = client.get(f"/invoices/{invoice_id}").json()
        assert current["status"] == "cancelled" and current["amount_paid"] == 0
        assert not any(p.get("transaction_ref") == attempt["transaction_ref"]
                       for p in client.get("/payments").json())
    finally:
        client.delete(f"/invoices/{invoice_id}")


def test_registration_recovers_unreturned_success_and_prevents_repayment(client, registration_services, monkeypatch):
    state = registration_services
    headers = {"x-user-id": "42", "x-user-role": "member"}
    registration = client.post("/payments/vnpay/register", headers=headers,
                               json={"member_id": 99, "plan_id": 2}).json()
    invoice_id, ref = registration["invoice_id"], registration["transaction_ref"]
    state["invoice_ids"].append(invoice_id)
    monkeypatch.setattr("main._query_vnpay_attempt", lambda request, transaction_ref: {
        "vnp_ResponseCode": "00", "vnp_TransactionStatus": "00",
        "vnp_Amount": "75000000", "_expired": False,
    })
    state["fail_update"] = True
    response = client.post("/payments/vnpay/create", headers=headers, json={"invoice_id": invoice_id})
    assert response.json() == {"invoice_id": invoice_id, "payment_recorded": True,
                               "membership_activated": False}
    assert client.post("/payments/vnpay/register", headers=headers,
                       json={"member_id": 99, "plan_id": 2}).status_code == 409
    assert client.get(f"/invoices/{invoice_id}").json()["status"] == "paid"
    assert len([p for p in client.get("/payments").json() if p.get("transaction_ref") == ref]) == 1
    state["fail_update"] = False
    assert client.post(f"/payments/vnpay/activate/{invoice_id}", headers=headers).status_code == 200


def test_registration_retry_requires_definitive_failure(client, registration_services, monkeypatch):
    state = registration_services
    headers = {"x-user-id": "42", "x-user-role": "member"}
    registration = client.post("/payments/vnpay/register", headers=headers,
                               json={"member_id": 99, "plan_id": 2}).json()
    invoice_id, ref = registration["invoice_id"], registration["transaction_ref"]
    state["invoice_ids"].append(invoice_id)
    result = {"vnp_ResponseCode": "91", "vnp_TransactionStatus": "", "_expired": False}
    monkeypatch.setattr("main._query_vnpay_attempt", lambda request, transaction_ref, second_offset=0: result)
    assert client.post("/payments/vnpay/create", headers=headers, json={"invoice_id": invoice_id}).status_code == 409
    result["_expired"] = True
    assert client.post("/payments/vnpay/create", headers=headers, json={"invoice_id": invoice_id}).status_code == 409
    assert client.get(f"/invoices/{invoice_id}").json()["vnpay_transaction_ref"] == ref
    result.update(vnp_ResponseCode="00", vnp_TransactionStatus="02")
    retry = client.post("/payments/vnpay/create", headers=headers, json={"invoice_id": invoice_id})
    assert retry.status_code == 200
    assert retry.json()["transaction_ref"] != ref
    assert client.get(f"/invoices/{invoice_id}").json()["vnpay_transaction_ref"] == retry.json()["transaction_ref"]


def test_query_vnpay_rejects_unverified_or_unavailable_responses(client, registration_services, monkeypatch):
    import httpx
    import main

    state = registration_services
    headers = {"x-user-id": "42", "x-user-role": "member"}
    registration = client.post("/payments/vnpay/register", headers=headers,
                               json={"member_id": 99, "plan_id": 2}).json()
    invoice_id = registration["invoice_id"]
    state["invoice_ids"].append(invoice_id)
    def invalid_response(url, **kwargs):
        return httpx.Response(200, json={"vnp_SecureHash": "invalid"}, request=httpx.Request("POST", url))
    monkeypatch.setattr(main.httpx, "post", invalid_response)
    assert client.post("/payments/vnpay/create", headers=headers, json={"invoice_id": invoice_id}).status_code == 503
    def unavailable(url, **kwargs):
        raise httpx.ConnectError("unavailable")
    monkeypatch.setattr(main.httpx, "post", unavailable)
    assert client.post("/payments/vnpay/create", headers=headers, json={"invoice_id": invoice_id}).status_code == 503
    assert client.get(f"/invoices/{invoice_id}").json()["vnpay_transaction_ref"] == registration["transaction_ref"]


def test_vnpay_query_signed_success_reconciles_without_callback(client, registration_services, monkeypatch):
    import hashlib
    import hmac
    import httpx
    import main

    state = registration_services
    headers = {"x-user-id": "42", "x-user-role": "member"}
    registration = client.post("/payments/vnpay/register", headers=headers,
                               json={"member_id": 99, "plan_id": 2}).json()
    invoice_id, ref = registration["invoice_id"], registration["transaction_ref"]
    state["invoice_ids"].append(invoice_id)
    response_fields = ("vnp_ResponseId", "vnp_Command", "vnp_ResponseCode", "vnp_Message",
                       "vnp_TmnCode", "vnp_TxnRef", "vnp_Amount", "vnp_BankCode",
                       "vnp_PayDate", "vnp_TransactionNo", "vnp_TransactionType",
                       "vnp_TransactionStatus", "vnp_OrderInfo", "vnp_PromotionCode",
                       "vnp_PromotionAmount")
    def query(url, json, **kwargs):
        assert json["vnp_Command"] == "querydr" and json["vnp_TxnRef"] == ref
        assert len(json["vnp_TransactionDate"]) == 14 and json["vnp_SecureHash"]
        result = {
            "vnp_ResponseId": "1", "vnp_Command": "querydr", "vnp_ResponseCode": "00",
            "vnp_Message": "success", "vnp_TmnCode": "TEST", "vnp_TxnRef": ref,
            "vnp_Amount": "75000000", "vnp_BankCode": "NCB", "vnp_PayDate": "20261207120000",
            "vnp_TransactionNo": "123", "vnp_TransactionType": "01", "vnp_TransactionStatus": "00",
            "vnp_OrderInfo": "payment", "vnp_PromotionCode": "", "vnp_PromotionAmount": "",
        }
        signed = "|".join(str(result.get(key) or "") for key in response_fields)
        result["vnp_SecureHash"] = hmac.new(b"secret", signed.encode(), hashlib.sha512).hexdigest()
        return httpx.Response(200, json=result, request=httpx.Request("POST", url))
    monkeypatch.setattr(main.httpx, "post", query)
    response = client.post("/payments/vnpay/create", headers=headers, json={"invoice_id": invoice_id})
    assert response.json() == {"invoice_id": invoice_id, "payment_recorded": True,
                               "membership_activated": True}
    assert client.get(f"/invoices/{invoice_id}").json()["membership_activated"] is True
    assert len([p for p in client.get("/payments").json() if p.get("transaction_ref") == ref]) == 1
