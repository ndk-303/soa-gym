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


def get_auth_headers(role="admin"):
    payload = {"sub": "1", "email": "admin@gym.com", "role": role}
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
