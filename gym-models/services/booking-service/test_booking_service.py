import pytest
from fastapi.testclient import TestClient
from unittest.mock import patch
import httpx

from main import app

@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c

def test_startup_seeds_booking(client):
    res = client.get("/bookings")
    assert res.status_code == 200
    bookings = res.json()
    assert len(bookings) >= 1
    assert bookings[0]["member_id"] == 1
    assert bookings[0]["status"] == "confirmed"

def test_booking_crud(client):
    new_booking = {
        "member_id": 2,
        "slot_id": 1,
        "status": "waitlisted",
        "waitlist_position": 1
    }
    # Create
    create_res = client.post("/bookings", json=new_booking)
    assert create_res.status_code == 201
    booking_id = create_res.json()["id"]

    # Read
    get_res = client.get(f"/bookings/{booking_id}")
    assert get_res.status_code == 200
    assert get_res.json()["status"] == "waitlisted"

    # Update
    with patch("main.sync_increment_slot", return_value="confirmed"):
        update_res = client.put(f"/bookings/{booking_id}", json={
            "member_id": 2,
            "slot_id": 1,
            "status": "confirmed",
            "waitlist_position": None
        })
    assert update_res.status_code == 200
    assert update_res.json()["status"] == "confirmed"
    assert update_res.json()["waitlist_position"] is None

    # Delete
    with patch("main.sync_decrement_slot"):
        del_res = client.delete(f"/bookings/{booking_id}")
    assert del_res.status_code == 200
    assert client.get(f"/bookings/{booking_id}").status_code == 404


def test_duplicate_booking_409_and_waitlist_fifo_promotion(client):
    from unittest.mock import patch
    from sqlalchemy.exc import SQLAlchemyError

    created_ids = []
    try:
        # 1. Create first confirmed booking on slot 999
        with patch("main.sync_increment_slot", return_value="confirmed"):
            r1 = client.post("/bookings", json={"member_id": 901, "slot_id": 999, "status": "confirmed"})
            assert r1.status_code == 201
            b1_id = r1.json()["id"]
            created_ids.append(b1_id)
            assert r1.json()["status"] == "confirmed"

            # 2. Duplicate booking for same member + slot -> 409 Conflict
            r_dup = client.post("/bookings", json={"member_id": 901, "slot_id": 999, "status": "confirmed"})
            assert r_dup.status_code == 409

        # 3. Slot is full -> next confirmed bookings automatically become waitlisted FIFO (pos 1, pos 2)
        with patch("main.sync_increment_slot", return_value="waitlisted"):
            r2 = client.post("/bookings", json={"member_id": 902, "slot_id": 999, "status": "confirmed"})
            assert r2.status_code == 201
            b2_id = r2.json()["id"]
            created_ids.append(b2_id)
            assert r2.json()["status"] == "waitlisted"
            assert r2.json()["waitlist_position"] == 1

            r3 = client.post("/bookings", json={"member_id": 903, "slot_id": 999, "status": "confirmed"})
            assert r3.status_code == 201
            b3_id = r3.json()["id"]
            created_ids.append(b3_id)
            assert r3.json()["status"] == "waitlisted"
            assert r3.json()["waitlist_position"] == 2

        # 4. Delete b1 (confirmed) -> decrements slot and promotes b2 (FIFO #1) to confirmed
        with patch("main.sync_decrement_slot") as mock_dec, patch("main.sync_increment_slot", return_value="confirmed") as mock_inc:
            del_r1 = client.delete(f"/bookings/{b1_id}")
            assert del_r1.status_code == 200
            created_ids.remove(b1_id)
            mock_dec.assert_called_once_with(999)
            mock_inc.assert_called_once_with(999)

        b2_after = client.get(f"/bookings/{b2_id}").json()
        assert b2_after["status"] == "confirmed"
        assert b2_after["waitlist_position"] is None

        b3_after = client.get(f"/bookings/{b3_id}").json()
        assert b3_after["status"] == "waitlisted"

        # 5. Saga compensating transaction: if DB commit fails after slot increment, sync_decrement_slot runs
        with patch("main.sync_increment_slot", return_value="confirmed"), \
             patch("main.sync_decrement_slot") as mock_comp_dec, \
             patch("sqlalchemy.orm.Session.commit", side_effect=SQLAlchemyError("simulated commit failure")):
            r_fail = client.post("/bookings", json={"member_id": 904, "slot_id": 999, "status": "confirmed"})
            assert r_fail.status_code == 500
            mock_comp_dec.assert_called_once_with(999)
    finally:
        with patch("main.sync_decrement_slot"), patch("main.sync_increment_slot", return_value="waitlisted"):
            for bid in list(created_ids):
                client.delete(f"/bookings/{bid}")


@pytest.mark.parametrize("failure", [
    httpx.ConnectError("offline"),
    httpx.ReadTimeout("timed out"),
])
def test_booking_does_not_confirm_when_class_service_unavailable(client, failure):
    payload = {"member_id": 9101, "slot_id": 9911, "status": "confirmed"}
    with patch("main.httpx.patch", side_effect=failure):
        response = client.post("/bookings", json=payload)
    assert response.status_code == 503
    assert not any(b["member_id"] == 9101 and b["slot_id"] == 9911 for b in client.get("/bookings").json())
    if isinstance(failure, httpx.ReadTimeout):
        assert "chưa xác định" in response.json()["detail"].lower()


def test_cancellation_failure_keeps_confirmed_booking(client):
    with patch("main.sync_increment_slot", return_value="confirmed"):
        booking = client.post("/bookings", json={"member_id": 9102, "slot_id": 9912, "status": "confirmed"}).json()
    try:
        with patch("main.httpx.patch", return_value=httpx.Response(500)):
            response = client.delete(f"/bookings/{booking['id']}")
        assert response.status_code == 502
        assert client.get(f"/bookings/{booking['id']}").json()["status"] == "confirmed"
    finally:
        with patch("main.sync_decrement_slot"):
            client.delete(f"/bookings/{booking['id']}")


def test_cancel_commit_failure_restores_capacity_and_booking(client):
    from sqlalchemy.exc import SQLAlchemyError

    with patch("main.sync_increment_slot", return_value="confirmed"):
        booking = client.post("/bookings", json={"member_id": 9103, "slot_id": 9913, "status": "confirmed"}).json()
    try:
        with patch("main.sync_decrement_slot") as decrement, \
             patch("main.sync_increment_slot", return_value="confirmed") as restore, \
             patch("sqlalchemy.orm.Session.commit", side_effect=SQLAlchemyError("commit failed")):
            response = client.delete(f"/bookings/{booking['id']}")
        assert response.status_code == 500
        decrement.assert_called_once_with(9913)
        restore.assert_called_once_with(9913)
        assert client.get(f"/bookings/{booking['id']}").json()["status"] == "confirmed"
    finally:
        with patch("main.sync_decrement_slot"):
            client.delete(f"/bookings/{booking['id']}")


def test_cancel_reports_committed_cancellation_if_promotion_fails(client):
    with patch("main.sync_increment_slot", return_value="confirmed"):
        booked = client.post("/bookings", json={"member_id": 9104, "slot_id": 9914, "status": "confirmed"}).json()
    waiting = client.post("/bookings", json={"member_id": 9105, "slot_id": 9914, "status": "waitlisted"}).json()
    try:
        with patch("main.sync_decrement_slot"), \
             patch("main.httpx.patch", side_effect=httpx.ReadTimeout("timed out")):
            response = client.delete(f"/bookings/{booked['id']}")
        assert response.status_code == 502
        assert "Đã hủy đặt chỗ" in response.json()["detail"]
        assert client.get(f"/bookings/{booked['id']}").status_code == 404
        assert client.get(f"/bookings/{waiting['id']}").json()["status"] == "waitlisted"
    finally:
        client.delete(f"/bookings/{waiting['id']}")
