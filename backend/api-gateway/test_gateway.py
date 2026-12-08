import os
import sys
import pytest
from fastapi.testclient import TestClient
import httpx
from unittest.mock import AsyncMock, patch
import jwt

current_dir = os.path.dirname(os.path.abspath(__file__))
if current_dir not in sys.path:
    sys.path.insert(0, current_dir)

from main import app, match_service_url
from config import settings

client = TestClient(app)


def test_gateway_exposes_http_metrics():
    assert client.get("/").status_code == 200
    first_scrape = client.get("/metrics")
    assert first_scrape.status_code == 200
    assert 'http_requests_total{handler="/",method="GET",status="2xx"}' in first_scrape.text
    assert "http_request_duration_seconds_bucket" in first_scrape.text

    unavailable = AsyncMock(side_effect=httpx.ConnectError("offline"))
    with patch("httpx.AsyncClient.get", new=unavailable):
        assert client.get("/health").status_code == 200

    second_scrape = client.get("/metrics")
    assert second_scrape.status_code == 200
    assert [
        line for line in second_scrape.text.splitlines() if line.startswith("http_requests_total{")
    ] == [
        line for line in first_scrape.text.splitlines() if line.startswith("http_requests_total{")
    ]


def test_gateway_counts_first_server_error():
    def server_errors():
        response = client.get("/metrics")
        assert response.status_code == 200
        sample = next(
            line for line in response.text.splitlines()
            if line.startswith("gym_http_server_errors_total ")
        )
        return float(sample.split()[1])

    before = server_errors()
    unavailable = AsyncMock(side_effect=httpx.ConnectError("offline"))
    with patch("httpx.AsyncClient.request", new=unavailable):
        response = client.get("/api/gym-classes", headers=get_auth_headers())
    assert response.status_code == 503
    assert server_errors() == before + 1


def get_auth_headers(role="admin", sub="1"):
    payload = {"sub": str(sub), "email": f"{role}@gym.com", "role": role}
    token = jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)
    return {"Authorization": f"Bearer {token}"}

def test_route_matching():
    # Verify standard routes match correctly
    assert match_service_url("/api/users") == ("http://127.0.0.1:8001", "/users")
    assert match_service_url("/users") == ("http://127.0.0.1:8001", "/users")
    assert match_service_url("/users/1") == ("http://127.0.0.1:8001", "/users/1")
    assert match_service_url("/users/") == ("http://127.0.0.1:8001", "/users")
    assert match_service_url("/api/users/login") == ("http://127.0.0.1:8001", "/users/login")
    assert match_service_url("/api/auth/login") == ("http://127.0.0.1:8001", "/users/login")

    # Membership routes
    assert match_service_url("/api/membership-plans") == ("http://127.0.0.1:8002", "/membership-plans")
    assert match_service_url("/membership-plans") == ("http://127.0.0.1:8002", "/membership-plans")
    assert match_service_url("/api/members") == ("http://127.0.0.1:8002", "/members")
    assert match_service_url("/members") == ("http://127.0.0.1:8002", "/members")

    # Class routes
    assert match_service_url("/api/gym-classes") == ("http://127.0.0.1:8003", "/gym-classes")
    assert match_service_url("/gym-classes") == ("http://127.0.0.1:8003", "/gym-classes")
    assert match_service_url("/api/class-slots") == ("http://127.0.0.1:8003", "/class-slots")
    assert match_service_url("/class-slots") == ("http://127.0.0.1:8003", "/class-slots")

    # Booking routes
    assert match_service_url("/api/bookings") == ("http://127.0.0.1:8004", "/bookings")
    assert match_service_url("/bookings") == ("http://127.0.0.1:8004", "/bookings")

    # Billing routes
    assert match_service_url("/api/invoices") == ("http://127.0.0.1:8005", "/invoices")
    assert match_service_url("/invoices") == ("http://127.0.0.1:8005", "/invoices")
    assert match_service_url("/api/payments") == ("http://127.0.0.1:8005", "/payments")
    assert match_service_url("/payments") == ("http://127.0.0.1:8005", "/payments")

    # Attendance routes
    assert match_service_url("/api/attendances") == ("http://127.0.0.1:8006", "/attendance")
    assert match_service_url("/attendance") == ("http://127.0.0.1:8006", "/attendance")
    assert match_service_url("/attendance/1") == ("http://127.0.0.1:8006", "/attendance/1")

def test_unreachable_service_returns_503():
    # If a service is offline, proxy should return 503
    with patch("httpx.AsyncClient.request", side_effect=httpx.ConnectError("Connection refused")):
        response = client.get("/api/users", headers=get_auth_headers())
        assert response.status_code == 503
        assert response.json()["detail"] == "Dịch vụ tạm thời không khả dụng. Vui lòng thử lại sau."


def test_composite_bookings_endpoint():
    mock_bookings = [{"id": 1, "member_id": 10, "slot_id": 20, "status": "confirmed"}]
    mock_members = [{"id": 10, "full_name": "Tran Van B", "email": "b@gym.com"}]
    mock_slots = [{"id": 20, "class_id": 30, "start_time": "2026-10-20 08:00:00", "max_capacity": 20, "current_bookings": 1}]
    mock_classes = [{"id": 30, "name": "Pilates Core", "category": "Pilates"}]

    async def mock_fetch_json(client, url):
        if "bookings" in url:
            return mock_bookings
        elif "members" in url:
            return mock_members
        elif "class-slots" in url:
            return mock_slots
        elif "gym-classes" in url:
            return mock_classes
        return None

    with patch("main.fetch_json", side_effect=mock_fetch_json):
        res = client.get("/api/composite/bookings", headers=get_auth_headers())
        assert res.status_code == 200
        data = res.json()
        assert len(data) == 1
        assert data[0]["id"] == 1
        assert data[0]["member"]["full_name"] == "Tran Van B"
        assert data[0]["slot"]["start_time"] == "2026-10-20 08:00:00"
        assert data[0]["slot"]["class"]["name"] == "Pilates Core"


def test_composite_invoices_endpoint():
    mock_invoices = [{"id": 1, "member_id": 10, "amount": 500000.0, "amount_paid": 500000.0, "status": "paid"}]
    mock_members = [{"id": 10, "full_name": "Tran Van B", "email": "b@gym.com"}]

    async def mock_fetch_json(client, url):
        if "invoices" in url:
            return mock_invoices
        elif "members" in url:
            return mock_members
        return None

    with patch("main.fetch_json", side_effect=mock_fetch_json):
        res = client.get("/api/composite/invoices", headers=get_auth_headers())
        assert res.status_code == 200
        data = res.json()
        assert len(data) == 1
        assert data[0]["id"] == 1
        assert data[0]["member"]["full_name"] == "Tran Van B"


def test_composite_payments_endpoint():
    mock_payments = [{"id": 1, "invoice_id": 5, "amount": 500000.0, "payment_method": "cash"}]
    mock_invoices = [{"id": 5, "member_id": 10, "amount": 500000.0}]
    mock_members = [{"id": 10, "full_name": "Tran Van B", "email": "b@gym.com"}]

    async def mock_fetch_json(client, url):
        if "payments" in url:
            return mock_payments
        elif "invoices" in url:
            return mock_invoices
        elif "members" in url:
            return mock_members
        return None

    with patch("main.fetch_json", side_effect=mock_fetch_json):
        res = client.get("/api/composite/payments", headers=get_auth_headers())
        assert res.status_code == 200
        data = res.json()
        assert len(data) == 1
        assert data[0]["id"] == 1
        assert data[0]["invoice"]["id"] == 5
        assert data[0]["member"]["full_name"] == "Tran Van B"


def test_composite_attendance_endpoint():
    mock_attendance = [{"id": 1, "member_id": 10, "status": "checked_in", "check_in_time": "2026-10-19 09:00:00"}]
    mock_members = [{"id": 10, "full_name": "Tran Van B", "email": "b@gym.com"}]

    async def mock_fetch_json(client, url):
        if "attendance" in url:
            return mock_attendance
        elif "members" in url:
            return mock_members
        return None

    with patch("main.fetch_json", side_effect=mock_fetch_json):
        res = client.get("/api/composite/attendance", headers=get_auth_headers())
        assert res.status_code == 200
        data = res.json()
        assert len(data) == 1
        assert data[0]["id"] == 1
        assert data[0]["member"]["full_name"] == "Tran Van B"


def test_composite_classes_endpoint():
    mock_classes = [{"id": 1, "name": "Yoga Sang", "trainer_id": 2}]
    mock_users = [{"id": 2, "email": "trainer.nam@gym.com", "role": "trainer"}]

    async def mock_fetch_json(client, url):
        if "gym-classes" in url:
            return mock_classes
        elif "users" in url:
            return mock_users
        return None

    with patch("main.fetch_json", side_effect=mock_fetch_json):
        res = client.get("/api/composite/classes", headers=get_auth_headers())
        assert res.status_code == 200
        data = res.json()
        assert len(data) == 1
        assert data[0]["name"] == "Yoga Sang"
        assert data[0]["trainer"]["email"] == "trainer.nam@gym.com"


def test_composite_members_endpoint():
    mock_members = [{"id": 1, "user_id": 3, "full_name": "Nguyen Van An", "membership_plan_id": 1}]
    mock_users = [{"id": 3, "email": "member.an@gym.com", "role": "member"}]
    mock_plans = [{"id": 1, "name": "Goi 1 Thang Co Ban", "price": 500000.0}]

    async def mock_fetch_json(client, url):
        if "membership-plans" in url:
            return mock_plans
        elif "members" in url:
            return mock_members
        elif "users" in url:
            return mock_users
        return None

    with patch("main.fetch_json", side_effect=mock_fetch_json):
        res = client.get("/api/composite/members", headers=get_auth_headers())
        assert res.status_code == 200
        data = res.json()
        assert len(data) == 1
        assert data[0]["user"]["email"] == "member.an@gym.com"
        assert data[0]["membership_plan"]["name"] == "Goi 1 Thang Co Ban"


def test_composite_slots_endpoint():
    mock_slots = [{"id": 1, "class_id": 2, "start_time": "2026-10-19 06:00:00"}]
    mock_classes = [{"id": 2, "name": "Boxing Doi Khang", "category": "Boxing"}]

    async def mock_fetch_json(client, url):
        if "class-slots" in url:
            return mock_slots
        elif "gym-classes" in url:
            return mock_classes
        return None

    with patch("main.fetch_json", side_effect=mock_fetch_json):
        res = client.get("/api/composite/slots", headers=get_auth_headers())
        assert res.status_code == 200
        data = res.json()
        assert len(data) == 1
        assert data[0]["class"]["name"] == "Boxing Doi Khang"


def test_vnpay_gateway_routing_and_auth():
    from main import is_public_path

    assert is_public_path("GET", "/payments/vnpay/return", "api/payments/vnpay/return") is True
    assert is_public_path("POST", "/payments/vnpay/create", "api/payments/vnpay/create") is False
    assert match_service_url("/api/payments/vnpay/create") == ("http://127.0.0.1:8005", "/payments/vnpay/create")
    assert match_service_url("/api/payments/vnpay/return") == ("http://127.0.0.1:8005", "/payments/vnpay/return")

    # /api/payments/vnpay/create requires auth
    unauth = client.post("/api/payments/vnpay/create", json={"invoice_id": 1})
    assert unauth.status_code == 401

    # /api/payments/vnpay/return is public and forwards 302 redirect cleanly
    mock_resp = httpx.Response(
        status_code=302,
        headers={"location": "http://localhost:5173/?tab=payments&vnpay_status=success&invoice_id=1"},
        content=b"",
    )
    with patch("httpx.AsyncClient.request", new=AsyncMock(return_value=mock_resp)):
        res = client.get("/api/payments/vnpay/return?vnp_ResponseCode=00", follow_redirects=False)
        assert res.status_code == 302
        assert "vnpay_status=success" in res.headers["location"]


def test_aggregated_openapi_and_docs():
    mock_user_openapi = {
        "paths": {
            "/health": {"get": {"summary": "Health"}},
            "/users": {
                "get": {
                    "summary": "List users",
                    "responses": {
                        "200": {
                            "description": "OK",
                            "content": {
                                "application/json": {
                                    "schema": {"$ref": "#/components/schemas/UserOut"}
                                }
                            },
                        }
                    },
                }
            },
            "/users/login": {"post": {"summary": "Login"}},
        },
        "components": {
            "schemas": {
                "UserOut": {"type": "object", "properties": {"id": {"type": "integer"}}}
            }
        },
    }

    async def mock_fetch_json(client, url, *, required=True):
        if "8001/openapi.json" in url:
            return mock_user_openapi
        return None

    with patch("main.fetch_json", side_effect=mock_fetch_json):
        res = client.get("/openapi.json")
        assert res.status_code == 200
        schema = res.json()

        assert "/{full_path}" not in schema["paths"]
        assert "/api/users" in schema["paths"]
        assert "/api/users/login" in schema["paths"]
        assert schema["paths"]["/api/users"]["get"]["tags"] == ["User Service"]
        assert schema["paths"]["/api/users"]["get"]["security"] == [{"HTTPBearer": []}]
        assert "security" not in schema["paths"]["/api/users/login"]["post"]
        assert "user_service_UserOut" in schema["components"]["schemas"]
        ref = schema["paths"]["/api/users"]["get"]["responses"]["200"]["content"]["application/json"]["schema"]["$ref"]
        assert ref == "#/components/schemas/user_service_UserOut"

    docs_res = client.get("/docs")
    assert docs_res.status_code == 200
    assert "/openapi.json" in docs_res.text


@pytest.mark.parametrize("endpoint,failed_path", [
    ("bookings", "/bookings"), ("bookings", "/members"),
    ("bookings", "/class-slots"), ("bookings", "/gym-classes"),
    ("invoices", "/invoices"), ("invoices", "/members"),
    ("payments", "/payments"), ("payments", "/invoices"), ("payments", "/members"),
    ("attendance", "/attendance"), ("attendance", "/members"),
    ("classes", "/gym-classes"), ("classes", "/users"),
    ("members", "/members"), ("members", "/users"), ("members", "/membership-plans"),
    ("slots", "/class-slots"), ("slots", "/gym-classes"), ("slots", "/bookings"),
])
@pytest.mark.parametrize("failure", ["offline", "status", "invalid"])
def test_composite_requires_all_sources(endpoint, failed_path, failure):
    async def mock_get(self, url, **kwargs):
        request = httpx.Request("GET", url)
        if request.url.path == failed_path:
            if failure == "offline":
                raise httpx.ConnectError("secret connection details", request=request)
            if failure == "status":
                return httpx.Response(500, text="secret database details", request=request)
            return httpx.Response(200, json={"unexpected": "secret"}, request=request)
        return httpx.Response(200, json=[], request=request)

    with patch("httpx.AsyncClient.get", new=mock_get):
        response = client.get(f"/api/composite/{endpoint}", headers=get_auth_headers())
    assert response.status_code == 503
    assert response.json()["detail"] == "Dịch vụ cần thiết tạm thời không khả dụng. Vui lòng thử lại sau."
    assert "secret" not in response.text


def test_proxy_hides_upstream_server_error():
    response = httpx.Response(500, json={"detail": "secret database error"})
    with patch("httpx.AsyncClient.request", new=AsyncMock(return_value=response)):
        result = client.get("/api/users", headers=get_auth_headers())
    assert result.status_code == 500
    assert result.json()["detail"] == "Dịch vụ đang gặp sự cố. Vui lòng thử lại sau."
    assert "secret" not in result.text


# ==================== RBAC & Ownership Scope Tests ====================

@pytest.mark.parametrize("endpoint", [
    "bookings", "invoices", "payments", "attendance", "classes", "members", "slots",
])
@pytest.mark.parametrize("role", ["member", "user"])
def test_composite_denies_member_and_user_roles(endpoint, role):
    res = client.get(f"/api/composite/{endpoint}", headers=get_auth_headers(role=role, sub="3"))
    assert res.status_code == 403


@pytest.mark.parametrize("endpoint", ["members", "invoices", "payments"])
def test_composite_denies_trainer_on_admin_only_endpoints(endpoint):
    res = client.get(f"/api/composite/{endpoint}", headers=get_auth_headers(role="trainer", sub="2"))
    assert res.status_code == 403


def test_composite_trainer_scoped_and_strips_passwords():
    mock_classes = [
        {"id": 1, "name": "Yoga", "trainer_id": 2},
        {"id": 2, "name": "Boxing", "trainer_id": 99},
    ]
    mock_users = [
        {"id": 2, "email": "trainer2@gym.com", "role": "trainer", "password": "secret-hash"},
        {"id": 99, "email": "trainer99@gym.com", "role": "trainer", "password": "secret-hash"},
        {"id": 50, "email": "u50@gym.com", "role": "member", "password": "secret-hash"},
    ]
    mock_slots = [
        {"id": 10, "class_id": 1, "start_time": "2026-10-20 06:00:00"},
        {"id": 20, "class_id": 2, "start_time": "2026-10-20 07:00:00"},
    ]
    mock_bookings = [
        {"id": 100, "member_id": 5, "slot_id": 10, "status": "confirmed"},
        {"id": 101, "member_id": 6, "slot_id": 20, "status": "confirmed"},
    ]
    mock_members = [
        {"id": 5, "user_id": 50, "full_name": "Hoc vien A"},
        {"id": 6, "user_id": 60, "full_name": "Hoc vien B"},
    ]
    mock_attendance = [
        {"id": 1, "member_id": 5, "status": "checked_in"},
        {"id": 2, "member_id": 6, "status": "checked_in"},
    ]

    async def mock_fetch_json(client_arg, url, *, required=True):
        if url.endswith("/gym-classes"):
            return mock_classes
        if url.endswith("/users"):
            return mock_users
        if url.endswith("/class-slots"):
            return mock_slots
        if url.endswith("/bookings"):
            return mock_bookings
        if url.endswith("/members"):
            return mock_members
        if url.endswith("/attendance"):
            return mock_attendance
        return []

    trainer_headers = get_auth_headers(role="trainer", sub="2")
    with patch("main.fetch_json", side_effect=mock_fetch_json):
        cls_res = client.get("/api/composite/classes", headers=trainer_headers)
        assert cls_res.status_code == 200
        assert [c["id"] for c in cls_res.json()] == [1]
        assert "password" not in cls_res.json()[0]["trainer"]

        slot_res = client.get("/api/composite/slots", headers=trainer_headers)
        assert slot_res.status_code == 200
        assert [s["id"] for s in slot_res.json()] == [10]

        book_res = client.get("/api/composite/bookings", headers=trainer_headers)
        assert book_res.status_code == 200
        assert [b["id"] for b in book_res.json()] == [100]

        att_res = client.get("/api/composite/attendance", headers=trainer_headers)
        assert att_res.status_code == 200
        assert [a["id"] for a in att_res.json()] == [1]

        admin_members = client.get("/api/composite/members", headers=get_auth_headers(role="admin", sub="1"))
        assert admin_members.status_code == 200
        assert "password" not in admin_members.json()[0]["user"]


def test_gateway_blocks_internal_slot_capacity_endpoints():
    for role in ("admin", "trainer", "member"):
        res = client.patch("/api/class-slots/1/increment-bookings", headers=get_auth_headers(role=role, sub="1"))
        assert res.status_code == 403
        res_dec = client.post("/api/class-slots/1/decrement-bookings", headers=get_auth_headers(role=role, sub="1"))
        assert res_dec.status_code == 403


def test_users_rbac_and_self_member_upgrade():
    member_headers = get_auth_headers(role="user", sub="3")
    trainer_headers = get_auth_headers(role="trainer", sub="2")

    assert client.get("/api/users", headers=member_headers).status_code == 403
    assert client.get("/api/users", headers=trainer_headers).status_code == 403
    assert client.post("/api/users", headers=member_headers, json={"email": "x@gym.com"}).status_code == 403
    assert client.delete("/api/users/3", headers=member_headers).status_code == 403
    assert client.patch("/api/users/3/role", headers=member_headers, json={"role": "admin"}).status_code == 403
    assert client.patch("/api/users/4/role", headers=member_headers, json={"role": "member"}).status_code == 403
    assert client.patch("/api/users/2/role", headers=trainer_headers, json={"role": "member"}).status_code == 403

    ok_resp = httpx.Response(200, json={"user": {"id": 3, "role": "member"}})
    with patch("httpx.AsyncClient.request", new=AsyncMock(return_value=ok_resp)):
        res = client.patch("/api/users/3/role", headers=member_headers, json={"role": "member"})
    assert res.status_code == 200


def test_catalog_write_endpoints_require_admin():
    for role in ("trainer", "member", "user"):
        headers = get_auth_headers(role=role, sub="2")
        assert client.post("/api/membership-plans", headers=headers, json={}).status_code == 403
        assert client.put("/api/gym-classes/1", headers=headers, json={}).status_code == 403
        assert client.delete("/api/class-slots/1", headers=headers).status_code == 403


def test_members_ownership_enforcement():
    member_headers = get_auth_headers(role="member", sub="3")
    trainer_headers = get_auth_headers(role="trainer", sub="2")

    assert client.get("/api/members", headers=trainer_headers).status_code == 403
    assert client.delete("/api/members/10", headers=member_headers).status_code == 403

    # GET /members filters list to current user_id=3 only
    members_list = [
        {"id": 10, "user_id": 3, "full_name": "Self", "status": "active", "membership_plan_id": 1},
        {"id": 11, "user_id": 4, "full_name": "Other", "status": "active", "membership_plan_id": 2},
    ]
    with patch("httpx.AsyncClient.request", new=AsyncMock(return_value=httpx.Response(200, json=members_list))):
        res = client.get("/api/members", headers=member_headers)
    assert res.status_code == 200
    assert [m["id"] for m in res.json()] == [10]

    # GET /members/{other} -> 403
    with patch("httpx.AsyncClient.request", new=AsyncMock(return_value=httpx.Response(200, json=members_list[1]))):
        assert client.get("/api/members/11", headers=member_headers).status_code == 403

    # POST /members cannot target another user or self-assign a paid plan
    assert client.post("/api/members", headers=member_headers, json={"user_id": 4, "membership_plan_id": None}).status_code == 403
    assert client.post("/api/members", headers=member_headers, json={"user_id": 3, "membership_plan_id": 2}).status_code == 403

    with patch("httpx.AsyncClient.request", new=AsyncMock(return_value=httpx.Response(201, json={"id": 10, "user_id": 3}))):
        ok_create = client.post(
            "/api/members",
            headers=member_headers,
            json={"user_id": 3, "full_name": "Self", "email": "s@gym.com", "status": "active", "membership_plan_id": None},
        )
    assert ok_create.status_code == 201

    # PUT /members/{id} blocks editing other member or escalating plan/status
    async def mock_get(self, url, **kwargs):
        req = httpx.Request("GET", url)
        if url.endswith("/members/10"):
            return httpx.Response(200, json=members_list[0], request=req)
        if url.endswith("/members/11"):
            return httpx.Response(200, json=members_list[1], request=req)
        return httpx.Response(404, request=req)

    with patch("httpx.AsyncClient.get", new=mock_get):
        assert client.put("/api/members/11", headers=member_headers, json={"user_id": 3}).status_code == 403
        assert client.put(
            "/api/members/10",
            headers=member_headers,
            json={"user_id": 3, "full_name": "Self", "status": "active", "membership_plan_id": 99},
        ).status_code == 403
        with patch("httpx.AsyncClient.request", new=AsyncMock(return_value=httpx.Response(200, json=members_list[0]))):
            ok_put = client.put(
                "/api/members/10",
                headers=member_headers,
                json={"user_id": 3, "full_name": "Updated Name", "status": "active", "membership_plan_id": 1},
            )
        assert ok_put.status_code == 200


def test_bookings_invoices_payments_attendance_scoping():
    member_headers = get_auth_headers(role="member", sub="3")
    trainer_headers = get_auth_headers(role="trainer", sub="2")

    members_list = [{"id": 10, "user_id": 3}, {"id": 11, "user_id": 4}]
    classes_list = [{"id": 1, "trainer_id": 2}, {"id": 2, "trainer_id": 99}]
    slots_list = [{"id": 100, "class_id": 1}, {"id": 200, "class_id": 2}]
    bookings_list = [
        {"id": 1, "member_id": 10, "slot_id": 100, "status": "confirmed"},
        {"id": 2, "member_id": 11, "slot_id": 200, "status": "confirmed"},
    ]
    invoices_list = [
        {"id": 50, "member_id": 10, "amount": 500000.0},
        {"id": 51, "member_id": 11, "amount": 500000.0},
    ]
    attendance_list = [
        {"id": 70, "member_id": 10, "status": "checked_in"},
        {"id": 71, "member_id": 11, "status": "checked_in"},
    ]

    async def mock_get(self, url, **kwargs):
        req = httpx.Request("GET", url)
        if url.endswith("/members"):
            return httpx.Response(200, json=members_list, request=req)
        if url.endswith("/gym-classes"):
            return httpx.Response(200, json=classes_list, request=req)
        if url.endswith("/class-slots"):
            return httpx.Response(200, json=slots_list, request=req)
        if url.endswith("/bookings"):
            return httpx.Response(200, json=bookings_list, request=req)
        if url.endswith("/bookings/2"):
            return httpx.Response(200, json=bookings_list[1], request=req)
        if url.endswith("/bookings/1"):
            return httpx.Response(200, json=bookings_list[0], request=req)
        if url.endswith("/invoices/51"):
            return httpx.Response(200, json=invoices_list[1], request=req)
        if url.endswith("/invoices/50"):
            return httpx.Response(200, json=invoices_list[0], request=req)
        if url.endswith("/attendance/71"):
            return httpx.Response(200, json=attendance_list[1], request=req)
        if url.endswith("/attendance/70"):
            return httpx.Response(200, json=attendance_list[0], request=req)
        return httpx.Response(404, request=req)

    with patch("httpx.AsyncClient.get", new=mock_get):
        # Bookings: member sees own only, cannot book/delete for member 11
        with patch("httpx.AsyncClient.request", new=AsyncMock(return_value=httpx.Response(200, json=bookings_list))):
            res = client.get("/api/bookings", headers=member_headers)
        assert res.status_code == 200
        assert [b["id"] for b in res.json()] == [1]
        assert client.post("/api/bookings", headers=member_headers, json={"member_id": 11, "slot_id": 100}).status_code == 403
        assert client.delete("/api/bookings/2", headers=member_headers).status_code == 403
        assert client.put("/api/bookings/1", headers=member_headers, json={"member_id": 10, "slot_id": 100}).status_code == 403
        with patch("httpx.AsyncClient.request", new=AsyncMock(return_value=httpx.Response(200, json={"message": "ok"}))):
            assert client.delete("/api/bookings/1", headers=member_headers).status_code == 200

        # Trainer cannot create/delete bookings, sees only own slot bookings
        assert client.post("/api/bookings", headers=trainer_headers, json={"member_id": 10, "slot_id": 100}).status_code == 403
        with patch("httpx.AsyncClient.request", new=AsyncMock(return_value=httpx.Response(200, json=bookings_list))):
            tr_bookings = client.get("/api/bookings", headers=trainer_headers)
        assert tr_bookings.status_code == 200
        assert [b["id"] for b in tr_bookings.json()] == [1]

        # Invoices & payments
        assert client.get("/api/invoices", headers=trainer_headers).status_code == 403
        assert client.post("/api/invoices", headers=member_headers, json={"member_id": 10, "amount": 1000}).status_code == 403
        assert client.get("/api/payments", headers=member_headers).status_code == 403
        assert client.post("/api/payments", headers=member_headers, json={"invoice_id": 50, "amount": 1000}).status_code == 403
        with patch("httpx.AsyncClient.request", new=AsyncMock(return_value=httpx.Response(200, json=invoices_list))):
            mem_inv = client.get("/api/invoices", headers=member_headers)
        assert mem_inv.status_code == 200
        assert [i["id"] for i in mem_inv.json()] == [50]

        assert client.post("/api/payments/vnpay/register", headers=member_headers, json={"member_id": 11, "plan_id": 1}).status_code == 403
        assert client.post("/api/payments/vnpay/create", headers=member_headers, json={"invoice_id": 51}).status_code == 403
        assert client.post("/api/payments/vnpay/activate/51", headers=member_headers).status_code == 403
        with patch("httpx.AsyncClient.request", new=AsyncMock(return_value=httpx.Response(200, json={"payment_url": "https://sandbox"}))):
            assert client.post("/api/payments/vnpay/create", headers=member_headers, json={"invoice_id": 50}).status_code == 200

        # Attendance: member & trainer scoped to allowed member_ids, neither can delete
        assert client.delete("/api/attendance/70", headers=member_headers).status_code == 403
        assert client.delete("/api/attendance/70", headers=trainer_headers).status_code == 403
        assert client.post("/api/attendance", headers=member_headers, json={"member_id": 11, "status": "checked_in"}).status_code == 403
        assert client.post("/api/attendance", headers=trainer_headers, json={"member_id": 11, "status": "checked_in"}).status_code == 403
        assert client.put("/api/attendance/71", headers=trainer_headers, json={"member_id": 11, "status": "checked_out"}).status_code == 403
        with patch("httpx.AsyncClient.request", new=AsyncMock(return_value=httpx.Response(200, json=attendance_list))):
            tr_att = client.get("/api/attendance", headers=trainer_headers)
        assert tr_att.status_code == 200
        assert [a["id"] for a in tr_att.json()] == [70]
        with patch("httpx.AsyncClient.request", new=AsyncMock(return_value=httpx.Response(200, json={"id": 70, "status": "checked_out"}))):
            assert client.put("/api/attendance/70", headers=trainer_headers, json={"member_id": 10, "status": "checked_out"}).status_code == 200


def test_public_register_route_and_auth_me_dict_response():
    from main import is_public_path

    assert is_public_path("POST", "/users/register", "api/auth/register") is True
    assert is_public_path("POST", "/payments/vnpay/register", "api/payments/vnpay/register") is False
    assert match_service_url("/api/auth/register") == ("http://127.0.0.1:8001", "/users/register")

    reg_resp = httpx.Response(
        201,
        json={"access_token": "tok", "token_type": "bearer", "user": {"id": 9, "role": "user"}},
    )
    with patch("httpx.AsyncClient.request", new=AsyncMock(return_value=reg_resp)):
        res = client.post("/api/auth/register", json={"email": "new@gym.com", "full_name": "New", "password": "password123"})
    assert res.status_code == 201

    user_req = httpx.Request("GET", "http://127.0.0.1:8001/users/9")
    with patch(
        "httpx.AsyncClient.get",
        new=AsyncMock(return_value=httpx.Response(200, json={"id": 9, "email": "new@gym.com", "full_name": "New", "role": "user", "is_active": True}, request=user_req)),
    ):
        me_res = client.get("/api/auth/me", headers=get_auth_headers(role="user", sub="9"))
    assert me_res.status_code == 200
    assert me_res.json()["id"] == 9


def test_composite_create_member_with_account_and_rollback():
    admin_headers = get_auth_headers(role="admin", sub="1")
    member_headers = get_auth_headers(role="member", sub="3")

    payload = {
        "email": "combo@gym.com",
        "full_name": "Combo Member",
        "password": "password123",
        "status": "active",
        "membership_plan_id": 1,
    }
    assert client.post("/api/composite/members", headers=member_headers, json=payload).status_code == 403

    # Success case
    async def mock_post_ok(self, url, **kwargs):
        req = httpx.Request("POST", url)
        if url.endswith("/users"):
            return httpx.Response(201, json={"id": 44, "email": "combo@gym.com", "full_name": "Combo Member", "role": "member", "password": "hash"}, request=req)
        if url.endswith("/members"):
            return httpx.Response(201, json={"id": 88, "user_id": 44, "email": "combo@gym.com", "full_name": "Combo Member", "status": "active", "membership_plan_id": 1}, request=req)
        return httpx.Response(404, request=req)

    async def mock_get_plan(self, url, **kwargs):
        return httpx.Response(200, json={"id": 1, "name": "Basic"}, request=httpx.Request("GET", url))

    with patch("httpx.AsyncClient.post", new=mock_post_ok), patch("httpx.AsyncClient.get", new=mock_get_plan):
        res_ok = client.post("/api/composite/members", headers=admin_headers, json=payload)
    assert res_ok.status_code == 201
    assert res_ok.json()["user"]["id"] == 44
    assert "password" not in res_ok.json()["user"]
    assert res_ok.json()["membership_plan"]["id"] == 1

    # Failure in membership-service triggers compensating DELETE on user-service
    deleted_urls = []

    async def mock_post_fail_member(self, url, **kwargs):
        req = httpx.Request("POST", url)
        if url.endswith("/users"):
            return httpx.Response(201, json={"id": 45, "email": "combo@gym.com"}, request=req)
        return httpx.Response(409, json={"detail": "Email đã tồn tại."}, request=req)

    async def mock_delete(self, url, **kwargs):
        deleted_urls.append(url)
        return httpx.Response(200, json={"message": "deleted"}, request=httpx.Request("DELETE", url))

    with patch("httpx.AsyncClient.post", new=mock_post_fail_member), patch("httpx.AsyncClient.delete", new=mock_delete):
        res_fail = client.post("/api/composite/members", headers=admin_headers, json=payload)
    assert res_fail.status_code == 409
    assert len(deleted_urls) == 1 and deleted_urls[0].endswith("/users/45")
