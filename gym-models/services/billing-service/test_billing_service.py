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
        "invoice_id": 1,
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
        "invoice_id": 1,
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
