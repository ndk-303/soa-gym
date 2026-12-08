import sys
import os
import json
import asyncio
import httpx
from typing import Optional, Tuple, Any, Callable, List, Dict, Sequence, Set
from contextlib import asynccontextmanager
import jwt
from fastapi import FastAPI, Request, Response, HTTPException, status, Depends, Security
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from prometheus_client import Counter
from prometheus_fastapi_instrumentator import Instrumentator, metrics
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials

current_dir = os.path.dirname(os.path.abspath(__file__))
if current_dir not in sys.path:
    sys.path.insert(0, current_dir)

from config import (
    settings,
    SERVICE_MAP,
    USER_SERVICE_URL,
    MEMBERSHIP_SERVICE_URL,
    CLASS_SERVICE_URL,
    BOOKING_SERVICE_URL,
    BILLING_SERVICE_URL,
    ATTENDANCE_SERVICE_URL,
)

# Shared persistent HTTP client pool
http_client: Optional[httpx.AsyncClient] = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global http_client
    http_client = httpx.AsyncClient(timeout=settings.GATEWAY_HTTP_TIMEOUT)
    yield
    if http_client:
        await http_client.aclose()


security_scheme = HTTPBearer(auto_error=False)

app = FastAPI(
    title="Gym Management API Gateway (SOA)",
    description="Unified Entry Point for Gym Management Microservices with Centralized JWT Authentication",
    version="1.0.0",
    lifespan=lifespan,
    openapi_url=None,
    docs_url=None,
    redoc_url=None,
)

server_errors = Counter("gym_http_server_errors_total", "Number of HTTP 5xx responses.")


def record_server_error(info: metrics.Info):
    if info.modified_status == "5xx":
        server_errors.inc()


instrumentator = Instrumentator(excluded_handlers=["^/health$", "^/metrics$"])
instrumentator.add(metrics.default(), record_server_error).instrument(app).expose(
    app, include_in_schema=False
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ==================== JWT Verification & Auth Helpers ====================

def decode_jwt_token(token: str) -> dict:
    try:
        payload = jwt.decode(
            token,
            settings.JWT_SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
        )
        return payload
    except jwt.ExpiredSignatureError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    except jwt.InvalidTokenError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token xác thực không hợp lệ.",
            headers={"WWW-Authenticate": "Bearer"},
        )


async def verify_jwt_token(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Security(security_scheme),
) -> dict:
    raw_token = None
    if credentials and credentials.credentials:
        raw_token = credentials.credentials
    else:
        auth_header = request.headers.get("authorization", "")
        if auth_header:
            parts = auth_header.split(" ", 1)
            if len(parts) == 2 and parts[0].lower() == "bearer":
                raw_token = parts[1].strip()
            elif len(parts) == 1 and parts[0]:
                raw_token = parts[0].strip()

    if not raw_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Yêu cầu xác thực: Vui lòng cung cấp Bearer token trong header Authorization.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return decode_jwt_token(raw_token)


ADMIN_ROLES = ("admin",)
STAFF_ROLES = ("admin", "trainer")
MEMBER_ROLES = ("member", "user")
ALL_ROLES = ("admin", "trainer", "member", "user")


def _forbid(detail: str = "Quyền truy cập bị từ chối: Bạn không có quyền thực hiện thao tác này.") -> None:
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)


def require_roles(allowed_roles: Sequence[str]):
    async def role_checker(current_user: dict = Depends(verify_jwt_token)):
        user_role = current_user.get("role")
        if user_role not in allowed_roles:
            _forbid(
                f"Quyền truy cập bị từ chối: Vai trò '{user_role}' không được phép truy cập tài nguyên này."
            )
        return current_user
    return role_checker


def is_public_path(method: str, target_path: str, clean_path: str) -> bool:
    if method == "OPTIONS":
        return True

    clean = clean_path.strip("/")
    if clean.startswith("api/"):
        clean = clean[4:].strip("/")

    if clean in ("", "health", "favicon.ico", "docs", "redoc", "openapi.json"):
        return True

    if clean.endswith("/health") or clean == "health":
        return True

    if method == "POST" and (
        target_path in ("/users/login", "/users/register")
        or clean in ("login", "register", "auth/login", "auth/register", "users/login", "users/register")
    ):
        return True
    if method == "GET" and clean.endswith("/vnpay/return"):
        return True

    return False


def match_service_url(path: str) -> Optional[Tuple[str, str]]:
    """
    Given a request path (e.g. '/api/users/1' or '/users/1'),
    returns (service_base_url, target_path) or None if no match.
    """
    clean_path = path.strip()
    if clean_path.startswith("/api/"):
        stripped = clean_path[5:]
    elif clean_path.startswith("api/"):
        stripped = clean_path[4:]
    elif clean_path.startswith("/"):
        stripped = clean_path[1:]
    else:
        stripped = clean_path

    parts = stripped.split("/", 1)
    resource = parts[0]
    remainder = "/" + parts[1] if len(parts) > 1 else ""

    if resource in SERVICE_MAP:
        base_url, target_prefix = SERVICE_MAP[resource]
        combined = target_prefix + remainder
        target_path = combined.rstrip("/") if combined != "/" else "/"
        return base_url, target_path

    return None


@app.get("/")
async def root():
    return {
        "message": "He Thong Quan Ly Gym (FastAPI + Microservices API Gateway)",
        "gateway_version": "1.0.0",
        "docs_url": "/docs",
        "health_url": "/health",
    }


@app.get("/health")
async def health_check():
    services_to_check = {
        "user-service": f"{USER_SERVICE_URL}/health",
        "membership-service": f"{MEMBERSHIP_SERVICE_URL}/health",
        "class-service": f"{CLASS_SERVICE_URL}/health",
        "booking-service": f"{BOOKING_SERVICE_URL}/health",
        "billing-service": f"{BILLING_SERVICE_URL}/health",
        "attendance-service": f"{ATTENDANCE_SERVICE_URL}/health",
    }

    client = http_client if http_client is not None else httpx.AsyncClient(timeout=2.0)
    should_close = http_client is None

    async def check_single(name: str, url: str):
        try:
            r = await client.get(url, timeout=2.0)
            if r.status_code == 200:
                return name, "UP"
            return name, f"DOWN (status: {r.status_code})"
        except Exception:
            return name, "DOWN (connection failed)"

    try:
        tasks = [check_single(name, url) for name, url in services_to_check.items()]
        results = dict(await asyncio.gather(*tasks))
    finally:
        if should_close:
            await client.aclose()

    return {
        "status": "UP",
        "gateway": "api-gateway",
        "services": results,
    }


@app.get("/api/auth/me", tags=["Auth"])
async def get_current_user_profile(current_user: dict = Depends(verify_jwt_token)):
    """
    Returns the currently authenticated user claims, synchronized with latest database profile.
    """
    user_id = current_user.get("sub")
    client, should_close = get_proxy_client()
    try:
        if user_id:
            user_data = await _fetch_upstream_item(client, f"{USER_SERVICE_URL}/users/{user_id}")
            if user_data and isinstance(user_data, dict):
                return {
                    "id": user_data.get("id"),
                    "email": user_data.get("email"),
                    "full_name": user_data.get("full_name") or "",
                    "role": user_data.get("role"),
                    "is_active": user_data.get("is_active"),
                }
    finally:
        if should_close:
            await client.aclose()

    return {
        "id": current_user.get("sub"),
        "email": current_user.get("email"),
        "full_name": current_user.get("full_name") or "",
        "role": current_user.get("role"),
    }


# ==================== Composite Aggregator Helpers & Endpoints ====================

def get_proxy_client() -> Tuple[httpx.AsyncClient, bool]:
    if http_client is not None:
        return http_client, False
    return httpx.AsyncClient(timeout=10.0), True


async def fetch_json(client: httpx.AsyncClient, url: str, *, required: bool = True) -> Any:
    try:
        response = await client.get(url, timeout=5.0)
        response.raise_for_status()
        data = response.json()
        if required and not isinstance(data, list):
            raise ValueError("Invalid upstream response")
        return data
    except (httpx.HTTPError, ValueError):
        if not required:
            return None
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Dịch vụ cần thiết tạm thời không khả dụng. Vui lòng thử lại sau.",
        ) from None


def _to_int(value: Any) -> Optional[int]:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _extract_user_context(user_claims: dict) -> Tuple[int, str]:
    user_role = user_claims.get("role")
    if user_role not in ALL_ROLES:
        _forbid(f"Quyền truy cập bị từ chối: Vai trò '{user_role}' không hợp lệ.")
    user_id = _to_int(user_claims.get("sub"))
    if user_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token xác thực không hợp lệ.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user_id, str(user_role)


def _strip_sensitive_user_fields(user_obj: Any) -> Any:
    if not isinstance(user_obj, dict):
        return user_obj
    return {k: v for k, v in user_obj.items() if k != "password"}


def _parse_json_object(body: bytes) -> dict:
    try:
        parsed = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Dữ liệu JSON không hợp lệ.")
    if not isinstance(parsed, dict):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Dữ liệu phải là đối tượng JSON.")
    return parsed


async def _fetch_upstream_item(client: httpx.AsyncClient, url: str) -> Optional[dict]:
    try:
        response = await client.get(url, timeout=5.0)
        if response.status_code == 404:
            return None
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError("Invalid upstream response")
        return data
    except (httpx.HTTPError, ValueError):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Dịch vụ cần thiết tạm thời không khả dụng. Vui lòng thử lại sau.",
        ) from None


async def _fetch_member_ids_for_user(client: httpx.AsyncClient, user_id: int) -> Set[int]:
    members = await fetch_json(client, f"{MEMBERSHIP_SERVICE_URL}/members")
    return {
        mid for m in members
        if isinstance(m, dict)
        and _to_int(m.get("user_id")) == user_id
        and (mid := _to_int(m.get("id"))) is not None
    }


async def _fetch_trainer_scope(client: httpx.AsyncClient, trainer_id: int) -> Tuple[Set[int], Set[int], Set[int]]:
    classes_data, slots_data, bookings_data = await asyncio.gather(
        fetch_json(client, f"{CLASS_SERVICE_URL}/gym-classes"),
        fetch_json(client, f"{CLASS_SERVICE_URL}/class-slots"),
        fetch_json(client, f"{BOOKING_SERVICE_URL}/bookings"),
    )
    class_ids = {
        cid for c in classes_data
        if isinstance(c, dict)
        and _to_int(c.get("trainer_id")) == trainer_id
        and (cid := _to_int(c.get("id"))) is not None
    }
    slot_ids = {
        sid for s in slots_data
        if isinstance(s, dict)
        and _to_int(s.get("class_id")) in class_ids
        and (sid := _to_int(s.get("id"))) is not None
    }
    member_ids = {
        mid for b in bookings_data
        if isinstance(b, dict)
        and _to_int(b.get("slot_id")) in slot_ids
        and (mid := _to_int(b.get("member_id"))) is not None
    }
    return class_ids, slot_ids, member_ids


def _filter_by_owner_predicate(predicate: Callable[[dict], bool]) -> Callable[[Any], Any]:
    def apply_filter(data: Any) -> Any:
        if isinstance(data, list):
            return [item for item in data if isinstance(item, dict) and predicate(item)]
        if isinstance(data, dict):
            if not predicate(data):
                _forbid("Quyền truy cập bị từ chối: Bạn không sở hữu tài nguyên này.")
            return data
        return data
    return apply_filter


@app.get("/api/composite/bookings")
async def composite_bookings(current_user: dict = Depends(require_roles(STAFF_ROLES))):
    user_id, user_role = _extract_user_context(current_user)
    client, should_close = get_proxy_client()
    try:
        tasks = [
            fetch_json(client, f"{BOOKING_SERVICE_URL}/bookings"),
            fetch_json(client, f"{MEMBERSHIP_SERVICE_URL}/members"),
            fetch_json(client, f"{CLASS_SERVICE_URL}/class-slots"),
            fetch_json(client, f"{CLASS_SERVICE_URL}/gym-classes"),
        ]
        bookings_data, members_data, slots_data, classes_data = await asyncio.gather(*tasks)

        member_map = {m["id"]: m for m in (members_data or []) if isinstance(m, dict) and "id" in m}
        class_map = {c["id"]: c for c in (classes_data or []) if isinstance(c, dict) and "id" in c}

        slot_map = {}
        for s in (slots_data or []):
            if isinstance(s, dict) and "id" in s:
                s_copy = dict(s)
                s_copy["class"] = class_map.get(s.get("class_id"))
                slot_map[s["id"]] = s_copy

        enriched_bookings = []
        for b in (bookings_data or []):
            if isinstance(b, dict):
                b_copy = dict(b)
                b_copy["member"] = member_map.get(b.get("member_id"))
                b_copy["slot"] = slot_map.get(b.get("slot_id"))
                if user_role == "trainer":
                    cls = (b_copy.get("slot") or {}).get("class")
                    if not isinstance(cls, dict) or _to_int(cls.get("trainer_id")) != user_id:
                        continue
                enriched_bookings.append(b_copy)

        return enriched_bookings
    finally:
        if should_close:
            await client.aclose()


@app.get("/api/composite/invoices")
async def composite_invoices(current_user: dict = Depends(require_roles(ADMIN_ROLES))):
    client, should_close = get_proxy_client()
    try:
        tasks = [
            fetch_json(client, f"{BILLING_SERVICE_URL}/invoices"),
            fetch_json(client, f"{MEMBERSHIP_SERVICE_URL}/members"),
        ]
        invoices_data, members_data = await asyncio.gather(*tasks)

        member_map = {m["id"]: m for m in (members_data or []) if isinstance(m, dict) and "id" in m}

        enriched_invoices = []
        for inv in (invoices_data or []):
            if isinstance(inv, dict):
                inv_copy = dict(inv)
                inv_copy["member"] = member_map.get(inv.get("member_id"))
                enriched_invoices.append(inv_copy)

        return enriched_invoices
    finally:
        if should_close:
            await client.aclose()


@app.get("/api/composite/payments")
async def composite_payments(current_user: dict = Depends(require_roles(ADMIN_ROLES))):
    client, should_close = get_proxy_client()
    try:
        tasks = [
            fetch_json(client, f"{BILLING_SERVICE_URL}/payments"),
            fetch_json(client, f"{BILLING_SERVICE_URL}/invoices"),
            fetch_json(client, f"{MEMBERSHIP_SERVICE_URL}/members"),
        ]
        payments_data, invoices_data, members_data = await asyncio.gather(*tasks)

        member_map = {m["id"]: m for m in (members_data or []) if isinstance(m, dict) and "id" in m}

        invoice_map = {}
        for inv in (invoices_data or []):
            if isinstance(inv, dict) and "id" in inv:
                inv_copy = dict(inv)
                inv_copy["member"] = member_map.get(inv.get("member_id"))
                invoice_map[inv["id"]] = inv_copy

        enriched_payments = []
        for p in (payments_data or []):
            if isinstance(p, dict):
                p_copy = dict(p)
                linked_inv = invoice_map.get(p.get("invoice_id"))
                p_copy["invoice"] = linked_inv
                p_copy["member"] = linked_inv.get("member") if linked_inv else None
                enriched_payments.append(p_copy)

        return enriched_payments
    finally:
        if should_close:
            await client.aclose()


@app.get("/api/composite/attendance")
async def composite_attendance(current_user: dict = Depends(require_roles(STAFF_ROLES))):
    user_id, user_role = _extract_user_context(current_user)
    client, should_close = get_proxy_client()
    try:
        if user_role == "trainer":
            (attendance_data, members_data), (_, _, trainer_member_ids) = await asyncio.gather(
                asyncio.gather(
                    fetch_json(client, f"{ATTENDANCE_SERVICE_URL}/attendance"),
                    fetch_json(client, f"{MEMBERSHIP_SERVICE_URL}/members"),
                ),
                _fetch_trainer_scope(client, user_id),
            )
        else:
            attendance_data, members_data = await asyncio.gather(
                fetch_json(client, f"{ATTENDANCE_SERVICE_URL}/attendance"),
                fetch_json(client, f"{MEMBERSHIP_SERVICE_URL}/members"),
            )
            trainer_member_ids = None

        member_map = {m["id"]: m for m in (members_data or []) if isinstance(m, dict) and "id" in m}

        enriched_attendance = []
        for a in (attendance_data or []):
            if isinstance(a, dict):
                if trainer_member_ids is not None and _to_int(a.get("member_id")) not in trainer_member_ids:
                    continue
                a_copy = dict(a)
                a_copy["member"] = member_map.get(a.get("member_id"))
                enriched_attendance.append(a_copy)

        return enriched_attendance
    finally:
        if should_close:
            await client.aclose()


@app.get("/api/composite/classes")
async def composite_classes(current_user: dict = Depends(require_roles(STAFF_ROLES))):
    user_id, user_role = _extract_user_context(current_user)
    client, should_close = get_proxy_client()
    try:
        tasks = [
            fetch_json(client, f"{CLASS_SERVICE_URL}/gym-classes"),
            fetch_json(client, f"{USER_SERVICE_URL}/users"),
        ]
        classes_data, users_data = await asyncio.gather(*tasks)

        user_map = {
            u["id"]: _strip_sensitive_user_fields(u)
            for u in (users_data or []) if isinstance(u, dict) and "id" in u
        }

        enriched_classes = []
        for c in (classes_data or []):
            if isinstance(c, dict):
                if user_role == "trainer" and _to_int(c.get("trainer_id")) != user_id:
                    continue
                c_copy = dict(c)
                c_copy["trainer"] = user_map.get(c.get("trainer_id"))
                enriched_classes.append(c_copy)

        return enriched_classes
    finally:
        if should_close:
            await client.aclose()


@app.get("/api/composite/members")
async def composite_members(current_user: dict = Depends(require_roles(ADMIN_ROLES))):
    client, should_close = get_proxy_client()
    try:
        tasks = [
            fetch_json(client, f"{MEMBERSHIP_SERVICE_URL}/members"),
            fetch_json(client, f"{USER_SERVICE_URL}/users"),
            fetch_json(client, f"{MEMBERSHIP_SERVICE_URL}/membership-plans"),
        ]
        members_data, users_data, plans_data = await asyncio.gather(*tasks)

        user_map = {
            u["id"]: _strip_sensitive_user_fields(u)
            for u in (users_data or []) if isinstance(u, dict) and "id" in u
        }
        plan_map = {p["id"]: p for p in (plans_data or []) if isinstance(p, dict) and "id" in p}

        enriched_members = []
        for m in (members_data or []):
            if isinstance(m, dict):
                m_copy = dict(m)
                m_copy["user"] = user_map.get(m.get("user_id"))
                m_copy["membership_plan"] = plan_map.get(m.get("membership_plan_id"))
                enriched_members.append(m_copy)

        return enriched_members
    finally:
        if should_close:
            await client.aclose()


class CompositeMemberCreate(BaseModel):
    email: str = Field(min_length=5, max_length=100)
    full_name: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=6, max_length=50)
    status: str = Field(default="active", min_length=4, max_length=20)
    membership_plan_id: Optional[int] = Field(default=None, gt=0)
    role: str = Field(default="member")


def _extract_error_detail(resp: httpx.Response, fallback: str) -> str:
    try:
        data = resp.json()
        if isinstance(data, dict) and data.get("detail"):
            return str(data["detail"])
    except ValueError:
        pass
    return fallback


@app.post("/api/composite/members", status_code=status.HTTP_201_CREATED)
async def create_composite_member(
    payload: CompositeMemberCreate,
    current_user: dict = Depends(require_roles(ADMIN_ROLES)),
):
    """Create both a login user account and a linked member profile, rolling back on failure."""
    target_role = payload.role if payload.role in ("member", "user") else "member"
    if payload.membership_plan_id is not None:
        target_role = "member"

    client, should_close = get_proxy_client()
    created_user_id: Optional[int] = None
    try:
        try:
            user_resp = await client.post(
                f"{USER_SERVICE_URL}/users",
                json={
                    "email": payload.email.strip(),
                    "full_name": payload.full_name.strip(),
                    "role": target_role,
                    "password": payload.password,
                    "is_active": True,
                },
                timeout=5.0,
            )
        except httpx.HTTPError:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Dịch vụ tài khoản tạm thời không khả dụng. Vui lòng thử lại sau.",
            ) from None

        if user_resp.status_code != status.HTTP_201_CREATED:
            raise HTTPException(
                status_code=user_resp.status_code if user_resp.status_code < 500 else status.HTTP_502_BAD_GATEWAY,
                detail=_extract_error_detail(user_resp, "Không thể tạo tài khoản người dùng."),
            )

        created_user = user_resp.json()
        created_user_id = created_user.get("id")

        try:
            member_resp = await client.post(
                f"{MEMBERSHIP_SERVICE_URL}/members",
                json={
                    "user_id": created_user_id,
                    "full_name": payload.full_name.strip(),
                    "email": payload.email.strip(),
                    "status": payload.status,
                    "membership_plan_id": payload.membership_plan_id,
                },
                timeout=5.0,
            )
        except httpx.HTTPError:
            if created_user_id is not None:
                try:
                    await client.delete(f"{USER_SERVICE_URL}/users/{created_user_id}", timeout=3.0)
                except httpx.HTTPError:
                    pass
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Dịch vụ hội viên tạm thời không khả dụng. Đã hoàn tác tài khoản vừa tạo.",
            ) from None

        if member_resp.status_code != status.HTTP_201_CREATED:
            if created_user_id is not None:
                try:
                    await client.delete(f"{USER_SERVICE_URL}/users/{created_user_id}", timeout=3.0)
                except httpx.HTTPError:
                    pass
            raise HTTPException(
                status_code=member_resp.status_code if member_resp.status_code < 500 else status.HTTP_502_BAD_GATEWAY,
                detail=_extract_error_detail(member_resp, "Không thể tạo hồ sơ hội viên."),
            )

        created_member = member_resp.json()
        plan = None
        if payload.membership_plan_id is not None:
            plan = await _fetch_upstream_item(
                client, f"{MEMBERSHIP_SERVICE_URL}/membership-plans/{payload.membership_plan_id}"
            )

        created_member["user"] = _strip_sensitive_user_fields(created_user)
        created_member["membership_plan"] = plan
        return created_member
    finally:
        if should_close:
            await client.aclose()


@app.get("/api/composite/slots")
async def composite_slots(current_user: dict = Depends(require_roles(STAFF_ROLES))):
    user_id, user_role = _extract_user_context(current_user)
    client, should_close = get_proxy_client()
    try:
        tasks = [
            fetch_json(client, f"{CLASS_SERVICE_URL}/class-slots"),
            fetch_json(client, f"{CLASS_SERVICE_URL}/gym-classes"),
            fetch_json(client, f"{BOOKING_SERVICE_URL}/bookings"),
        ]
        slots_data, classes_data, bookings_data = await asyncio.gather(*tasks)

        class_map = {c["id"]: c for c in (classes_data or []) if isinstance(c, dict) and "id" in c}

        booking_counts = {}
        if isinstance(bookings_data, list):
            for b in bookings_data:
                if isinstance(b, dict) and b.get("status") != "cancelled":
                    slot_id = b.get("slot_id")
                    if slot_id is not None:
                        booking_counts[slot_id] = booking_counts.get(slot_id, 0) + 1

        enriched_slots = []
        for s in (slots_data or []):
            if isinstance(s, dict):
                cls = class_map.get(s.get("class_id"))
                if user_role == "trainer":
                    if not isinstance(cls, dict) or _to_int(cls.get("trainer_id")) != user_id:
                        continue
                s_copy = dict(s)
                s_copy["class"] = cls
                if isinstance(bookings_data, list):
                    s_copy["current_bookings"] = booking_counts.get(s.get("id"), 0)
                enriched_slots.append(s_copy)

        return enriched_slots
    finally:
        if should_close:
            await client.aclose()


# ==================== Aggregated OpenAPI & Swagger UI ====================

SERVICE_DOCS_SOURCES: List[Tuple[str, str, str]] = [
    ("User Service", "user_service", USER_SERVICE_URL),
    ("Membership Service", "membership_service", MEMBERSHIP_SERVICE_URL),
    ("Class Service", "class_service", CLASS_SERVICE_URL),
    ("Booking Service", "booking_service", BOOKING_SERVICE_URL),
    ("Billing Service", "billing_service", BILLING_SERVICE_URL),
    ("Attendance Service", "attendance_service", ATTENDANCE_SERVICE_URL),
]


def _rewrite_schema_refs(obj: Any, prefix: str) -> Any:
    if isinstance(obj, dict):
        rewritten = {}
        for k, v in obj.items():
            if k == "$ref" and isinstance(v, str) and v.startswith("#/components/schemas/"):
                schema_name = v.split("#/components/schemas/", 1)[1]
                rewritten[k] = f"#/components/schemas/{prefix}_{schema_name}"
            else:
                rewritten[k] = _rewrite_schema_refs(v, prefix)
        return rewritten
    if isinstance(obj, list):
        return [_rewrite_schema_refs(item, prefix) for item in obj]
    return obj


@app.get("/openapi.json", include_in_schema=False)
async def aggregated_openapi():
    base_schema = get_openapi(
        title=app.title,
        version=app.version,
        description=app.description,
        routes=app.routes,
    )
    paths = base_schema.setdefault("paths", {})
    components = base_schema.setdefault("components", {})
    schemas = components.setdefault("schemas", {})
    security_schemes = components.setdefault("securitySchemes", {})
    security_schemes.setdefault("HTTPBearer", {"type": "http", "scheme": "bearer"})

    client, should_close = get_proxy_client()
    try:
        specs = await asyncio.gather(
            *[fetch_json(client, f"{base_url}/openapi.json", required=False) for _, _, base_url in SERVICE_DOCS_SOURCES]
        )
    finally:
        if should_close:
            await client.aclose()

    for (service_name, prefix, _), spec in zip(SERVICE_DOCS_SOURCES, specs):
        if not isinstance(spec, dict):
            continue

        service_schemas = spec.get("components", {}).get("schemas", {})
        if isinstance(service_schemas, dict):
            for schema_name, schema_def in service_schemas.items():
                schemas[f"{prefix}_{schema_name}"] = _rewrite_schema_refs(schema_def, prefix)

        service_paths = spec.get("paths", {})
        if not isinstance(service_paths, dict):
            continue

        for raw_path, path_item in service_paths.items():
            if raw_path in ("/", "/health") or not isinstance(path_item, dict):
                continue

            gateway_path = raw_path if raw_path.startswith("/api/") else f"/api{raw_path}"
            rewritten_item = _rewrite_schema_refs(path_item, prefix)
            merged_item = paths.setdefault(gateway_path, {})

            for method, op in rewritten_item.items():
                if not isinstance(op, dict):
                    merged_item[method] = op
                    continue
                op_copy = dict(op)
                op_copy["tags"] = [service_name]
                if not is_public_path(method.upper(), raw_path, gateway_path):
                    op_copy["security"] = [{"HTTPBearer": []}]
                merged_item[method] = op_copy

    return JSONResponse(base_schema)


@app.get("/docs", include_in_schema=False)
async def custom_swagger_ui():
    return get_swagger_ui_html(
        openapi_url="/openapi.json",
        title=f"{app.title} - Swagger UI",
        swagger_ui_parameters={"persistAuthorization": True},
    )


# ==================== Reverse Proxy with RBAC & Ownership Enforcement ====================

def _require_path_id(segments: List[str], index: int = 1) -> int:
    if len(segments) <= index or not segments[index].isdigit():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="ID tài nguyên không hợp lệ.")
    return int(segments[index])


async def _authorize_users_proxy(
    method: str, segments: List[str], body: bytes, user_id: int, user_role: str
) -> None:
    if (
        method == "PATCH"
        and len(segments) == 3
        and segments[2] == "role"
        and user_role in MEMBER_ROLES
        and _to_int(segments[1]) == user_id
    ):
        payload = _parse_json_object(body)
        if payload.get("role") == "member":
            return
    _forbid("Quyền truy cập bị từ chối: Bạn không có quyền thao tác tài khoản này.")


async def _authorize_members_proxy(
    client: httpx.AsyncClient,
    method: str,
    segments: List[str],
    body: bytes,
    user_id: int,
    user_role: str,
) -> Optional[Callable[[Any], Any]]:
    if user_role not in MEMBER_ROLES:
        _forbid("Quyền truy cập bị từ chối: Chỉ quản trị viên hoặc hội viên mới được truy cập hồ sơ hội viên.")
    if method == "GET":
        return _filter_by_owner_predicate(lambda item: _to_int(item.get("user_id")) == user_id)
    if method == "POST":
        payload = _parse_json_object(body)
        if _to_int(payload.get("user_id")) != user_id:
            _forbid("Bạn chỉ được tạo hồ sơ hội viên cho chính mình.")
        if payload.get("membership_plan_id") is not None or payload.get("status", "active") != "active":
            _forbid("Hội viên không thể tự gán gói tập hoặc thay đổi trạng thái kích hoạt.")
        return None
    if method == "PUT":
        member_id = _require_path_id(segments)
        existing = await _fetch_upstream_item(client, f"{MEMBERSHIP_SERVICE_URL}/members/{member_id}")
        if existing is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Không tìm thấy hội viên.")
        if _to_int(existing.get("user_id")) != user_id:
            _forbid("Bạn không có quyền chỉnh sửa hồ sơ hội viên khác.")
        payload = _parse_json_object(body)
        if _to_int(payload.get("user_id")) != user_id:
            _forbid("Không thể chuyển hồ sơ hội viên sang tài khoản khác.")
        if payload.get("membership_plan_id") != existing.get("membership_plan_id") or payload.get("status", existing.get("status")) != existing.get("status"):
            _forbid("Hội viên không thể tự thay đổi gói tập hoặc trạng thái hội viên.")
        return None
    _forbid()


async def _authorize_bookings_proxy(
    client: httpx.AsyncClient,
    method: str,
    segments: List[str],
    body: bytes,
    user_id: int,
    user_role: str,
) -> Optional[Callable[[Any], Any]]:
    if user_role == "trainer":
        if method != "GET":
            _forbid("Huấn luyện viên chỉ được xem danh sách đặt chỗ thuộc lớp phụ trách.")
        _, trainer_slot_ids, _ = await _fetch_trainer_scope(client, user_id)
        return _filter_by_owner_predicate(lambda item: _to_int(item.get("slot_id")) in trainer_slot_ids)

    member_ids = await _fetch_member_ids_for_user(client, user_id)
    if method == "GET":
        return _filter_by_owner_predicate(lambda item: _to_int(item.get("member_id")) in member_ids)
    if method == "POST":
        payload = _parse_json_object(body)
        if _to_int(payload.get("member_id")) not in member_ids:
            _forbid("Bạn chỉ được đặt chỗ cho hồ sơ hội viên của chính mình.")
        return None
    if method == "DELETE":
        booking_id = _require_path_id(segments)
        existing = await _fetch_upstream_item(client, f"{BOOKING_SERVICE_URL}/bookings/{booking_id}")
        if existing is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Không tìm thấy đặt chỗ.")
        if _to_int(existing.get("member_id")) not in member_ids:
            _forbid("Bạn chỉ được hủy đặt chỗ của chính mình.")
        return None
    _forbid()


async def _authorize_payments_proxy(
    client: httpx.AsyncClient,
    method: str,
    segments: List[str],
    body: bytes,
    user_id: int,
    user_role: str,
) -> None:
    if user_role not in MEMBER_ROLES or method != "POST" or len(segments) < 3 or segments[1] != "vnpay":
        _forbid("Bạn không có quyền truy cập tài nguyên thanh toán này.")

    action = segments[2]
    member_ids = await _fetch_member_ids_for_user(client, user_id)
    if action == "register":
        payload = _parse_json_object(body)
        if _to_int(payload.get("member_id")) not in member_ids:
            _forbid("Bạn chỉ được đăng ký gói tập cho hồ sơ hội viên của chính mình.")
        return
    if action == "create":
        payload = _parse_json_object(body)
        invoice_id = _to_int(payload.get("invoice_id"))
        if invoice_id is None or invoice_id <= 0:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Dữ liệu hóa đơn không hợp lệ.")
        invoice = await _fetch_upstream_item(client, f"{BILLING_SERVICE_URL}/invoices/{invoice_id}")
        if invoice is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Không tìm thấy hóa đơn.")
        if _to_int(invoice.get("member_id")) not in member_ids:
            _forbid("Bạn chỉ được thanh toán hóa đơn của chính mình.")
        return
    if action == "activate":
        invoice_id = _require_path_id(segments, index=3)
        invoice = await _fetch_upstream_item(client, f"{BILLING_SERVICE_URL}/invoices/{invoice_id}")
        if invoice is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Không tìm thấy hóa đơn.")
        if _to_int(invoice.get("member_id")) not in member_ids:
            _forbid("Bạn chỉ được kích hoạt hóa đơn của chính mình.")
        return
    _forbid()


async def _authorize_attendance_proxy(
    client: httpx.AsyncClient,
    method: str,
    segments: List[str],
    body: bytes,
    user_id: int,
    user_role: str,
) -> Optional[Callable[[Any], Any]]:
    if method not in ("GET", "POST", "PUT", "PATCH"):
        _forbid("Chỉ quản trị viên mới được xóa bản ghi điểm danh.")

    if user_role == "trainer":
        _, _, allowed_member_ids = await _fetch_trainer_scope(client, user_id)
    else:
        allowed_member_ids = await _fetch_member_ids_for_user(client, user_id)

    if method == "GET":
        return _filter_by_owner_predicate(lambda item: _to_int(item.get("member_id")) in allowed_member_ids)
    if method == "POST":
        payload = _parse_json_object(body)
        if _to_int(payload.get("member_id")) not in allowed_member_ids:
            _forbid("Bạn không có quyền điểm danh cho hội viên này.")
        return None
    attendance_id = _require_path_id(segments)
    existing = await _fetch_upstream_item(client, f"{ATTENDANCE_SERVICE_URL}/attendance/{attendance_id}")
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Không tìm thấy bản ghi điểm danh.")
    if _to_int(existing.get("member_id")) not in allowed_member_ids:
        _forbid("Bạn không có quyền cập nhật bản ghi điểm danh này.")
    payload = _parse_json_object(body)
    if _to_int(payload.get("member_id")) not in allowed_member_ids:
        _forbid("Bạn không có quyền chuyển bản ghi điểm danh sang hội viên này.")
    return None


async def _authorize_and_scope_proxy_request(
    client: httpx.AsyncClient,
    request_method: str,
    target_path: str,
    body: bytes,
    user_claims: dict,
) -> Optional[Callable[[Any], Any]]:
    method = "GET" if request_method.upper() == "HEAD" else request_method.upper()
    segments = [seg for seg in target_path.strip("/").split("/") if seg]
    resource = segments[0] if segments else ""

    if resource == "class-slots" and len(segments) >= 3 and segments[2] in ("increment-bookings", "decrement-bookings"):
        _forbid("Endpoint nội bộ không thể truy cập qua API Gateway.")

    user_id, user_role = _extract_user_context(user_claims)
    if user_role == "admin":
        return None

    if resource == "users":
        await _authorize_users_proxy(method, segments, body, user_id, user_role)
        return None
    if resource in ("membership-plans", "gym-classes", "class-slots"):
        if method != "GET":
            _forbid("Chỉ quản trị viên mới có quyền thêm, sửa hoặc xóa tài nguyên này.")
        return None
    if resource == "members":
        return await _authorize_members_proxy(client, method, segments, body, user_id, user_role)
    if resource == "bookings":
        return await _authorize_bookings_proxy(client, method, segments, body, user_id, user_role)
    if resource == "invoices":
        if user_role not in MEMBER_ROLES or method != "GET":
            _forbid("Bạn không có quyền thao tác hóa đơn này.")
        member_ids = await _fetch_member_ids_for_user(client, user_id)
        return _filter_by_owner_predicate(lambda item: _to_int(item.get("member_id")) in member_ids)
    if resource == "payments":
        await _authorize_payments_proxy(client, method, segments, body, user_id, user_role)
        return None
    if resource == "attendance":
        return await _authorize_attendance_proxy(client, method, segments, body, user_id, user_role)

    _forbid()


@app.api_route("/{full_path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"], include_in_schema=False)
async def reverse_proxy(
    full_path: str,
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Security(security_scheme),
):
    # Ignore favicon and docs paths from proxying
    if full_path in ("favicon.ico", "docs", "redoc", "openapi.json"):
        raise HTTPException(status_code=404, detail="Không tìm thấy tài nguyên.")

    match = match_service_url("/" + full_path)
    if not match:
        raise HTTPException(status_code=404, detail="Không tìm thấy dịch vụ cho đường dẫn này.")

    base_url, target_path = match
    target_url = f"{base_url}{target_path}"

    headers = {k: v for k, v in request.headers.items() if k.lower() not in ("host", "content-length")}
    params = dict(request.query_params)
    body = await request.body()

    user_claims: Optional[dict] = None
    # Authentication verification check
    if not is_public_path(request.method, target_path, full_path):
        user_claims = await verify_jwt_token(request, credentials)
        # Inject verified identity into downstream headers
        headers["x-user-id"] = str(user_claims.get("sub", ""))
        headers["x-user-email"] = str(user_claims.get("email", ""))
        headers["x-user-role"] = str(user_claims.get("role", ""))

    client, should_close = get_proxy_client()

    try:
        response_filter: Optional[Callable[[Any], Any]] = None
        if user_claims is not None:
            response_filter = await _authorize_and_scope_proxy_request(
                client, request.method, target_path, body, user_claims
            )

        resp = await client.request(
            method=request.method,
            url=target_url,
            headers=headers,
            params=params,
            content=body,
        )

        if resp.status_code >= 500:
            return JSONResponse(
                status_code=resp.status_code,
                content={"detail": "Dịch vụ đang gặp sự cố. Vui lòng thử lại sau."},
            )

        if response_filter is not None and resp.status_code == 200 and request.method.upper() != "HEAD":
            try:
                filtered_data = response_filter(resp.json())
            except ValueError:
                return JSONResponse(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    content={"detail": "Phản hồi từ dịch vụ không hợp lệ."},
                )
            return JSONResponse(content=filtered_data, status_code=resp.status_code)

        filtered_headers = {
            k: v for k, v in resp.headers.items()
            if k.lower() not in ("content-length", "content-encoding", "transfer-encoding")
        }
        return Response(
            content=resp.content,
            status_code=resp.status_code,
            headers=filtered_headers,
            media_type=resp.headers.get("content-type"),
        )
    except (httpx.ConnectError, httpx.ConnectTimeout):
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={
                "detail": "Dịch vụ tạm thời không khả dụng. Vui lòng thử lại sau."
            },
        )
    except httpx.HTTPError:
        return JSONResponse(
            status_code=status.HTTP_502_BAD_GATEWAY,
            content={"detail": "Không thể kết nối đến dịch vụ. Vui lòng thử lại sau."},
        )
    finally:
        if should_close:
            await client.aclose()


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host=settings.GATEWAY_HOST, port=settings.GATEWAY_PORT, reload=settings.ENVIRONMENT == "development")
