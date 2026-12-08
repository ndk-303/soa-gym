import sys
import os
import hashlib
import hmac
import ipaddress
import threading
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Annotated
from urllib.parse import parse_qs, urlencode, urlsplit
import httpx
from fastapi import FastAPI, HTTPException, Depends, Request
from fastapi.responses import RedirectResponse
from starlette import status
from sqlalchemy import text
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError
from fastapi.middleware.cors import CORSMiddleware
from prometheus_client import Counter
from prometheus_fastapi_instrumentator import Instrumentator, metrics

current_dir = os.path.dirname(os.path.abspath(__file__))
if current_dir not in sys.path:
    sys.path.insert(0, current_dir)

import models
from models import Invoice, Payment
from schemas import Invoice_Request, Payment_Request, Vnpay_Create_Request, Vnpay_Register_Request
from database import engine, SessionLocal, get_db
from config import settings

app = FastAPI(title="Billing Service - Gym SOA", version="1.0.0")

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

models.Base.metadata.create_all(bind=engine)

with engine.begin() as conn:
    if engine.dialect.name == "sqlite":
        payment_columns = [row[1] for row in conn.execute(text("PRAGMA table_info(payments)")).fetchall()]
        if "transaction_ref" not in payment_columns:
            conn.execute(text("ALTER TABLE payments ADD COLUMN transaction_ref VARCHAR"))
        invoice_columns = [row[1] for row in conn.execute(text("PRAGMA table_info(invoices)")).fetchall()]
        for column, definition in (
            ("plan_id", "INTEGER"),
            ("vnpay_transaction_ref", "VARCHAR"),
            ("membership_activated", "BOOLEAN NOT NULL DEFAULT 0"),
            ("vnpay_attempt_failed", "BOOLEAN NOT NULL DEFAULT 0"),
        ):
            if column not in invoice_columns:
                conn.execute(text(f"ALTER TABLE invoices ADD COLUMN {column} {definition}"))

db_dependency = Annotated[Session, Depends(get_db)]

# Concurrency lock for atomic invoice and payment mutations
billing_lock = threading.RLock()


def _commit_with_rollback(db: Session):
    """Commit transaction safely, rolling back on SQLAlchemyError."""
    try:
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Database error: {str(exc)}",
        )


def _recalculate_invoice_in_tx(db: Session, invoice_id: int):
    """Recompute invoice amount_paid and status inside the active transaction."""
    invoice = db.query(Invoice).filter(Invoice.id == invoice_id).first()
    if invoice is None:
        return
    payments = db.query(Payment).filter(Payment.invoice_id == invoice_id).all()
    total_paid = round(sum(float(p.amount or 0.0) for p in payments), 2)
    invoice.amount_paid = total_paid
    if invoice.status != "cancelled":
        if invoice.amount_paid >= float(invoice.amount or 0.0):
            invoice.status = "paid"
        elif invoice.amount_paid > 0:
            invoice.status = "partially_paid"
        else:
            invoice.status = "pending"
    db.add(invoice)


def _claim_invoice_balance(db: Session, invoice: Invoice, delta: float):
    claimed = db.query(Invoice).filter(
        Invoice.id == invoice.id, Invoice.status == invoice.status,
        Invoice.amount_paid == invoice.amount_paid, Invoice.amount == invoice.amount,
    ).update({Invoice.amount_paid: Invoice.amount_paid + delta}, synchronize_session=False)
    if not claimed:
        db.rollback()
        raise HTTPException(status_code=409, detail="Hóa đơn đã thay đổi. Vui lòng tải lại và thử lại.")


def _vnpay_query_string(params: dict[str, str]) -> str:
    filtered = {
        k: str(v)
        for k, v in params.items()
        if k not in ("vnp_SecureHash", "vnp_SecureHashType") and v is not None and str(v) != ""
    }
    return urlencode(sorted(filtered.items()))


def _vnpay_signature(params: dict[str, str]) -> str:
    query_string = _vnpay_query_string(params)
    return hmac.new(
        settings.VNPAY_HASH_SECRET.encode("utf-8"),
        query_string.encode("utf-8"),
        hashlib.sha512,
    ).hexdigest()


def _validate_vnpay_settings() -> None:
    if not settings.VNPAY_TMN_CODE or not settings.VNPAY_HASH_SECRET:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="VNPay Sandbox chưa được cấu hình trong .env",
        )


def _extract_client_ipv4(request: Request) -> str:
    """VNPay Sandbox rejects IPv6 addresses like ::1; normalize to IPv4."""
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    candidate = forwarded or (request.client.host if request.client else "127.0.0.1")
    try:
        ipaddress.IPv4Address(candidate)
        return candidate
    except ValueError:
        return "127.0.0.1"


def _parse_invoice_id_from_txn_ref(transaction_ref: str) -> int:
    if transaction_ref.startswith("GYM_"):
        return int(transaction_ref.split("_")[1])
    if transaction_ref.startswith("GYM") and "T" in transaction_ref:
        return int(transaction_ref[3:].split("T", 1)[0])
    return int(transaction_ref.split("_", 1)[0])


def _frontend_redirect_url(**params) -> str:
    base = settings.FRONTEND_URL.rstrip("/")
    return f"{base}/?{urlencode(params)}"


def _membership_get(path: str) -> dict:
    try:
        response = httpx.get(f"{settings.MEMBERSHIP_SERVICE_URL.rstrip('/')}{path}", timeout=5.0)
        if response.status_code == 404:
            raise HTTPException(status_code=404, detail="Member or membership plan not found")
        response.raise_for_status()
        return response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(status_code=503, detail="Membership service unavailable") from exc


def _activate_membership(invoice: Invoice) -> bool:
    try:
        member = _membership_get(f"/members/{invoice.member_id}")
        payload = {key: member[key] for key in ("user_id", "full_name", "email")}
        payload.update(status="active", membership_plan_id=invoice.plan_id)
        response = httpx.put(
            f"{settings.MEMBERSHIP_SERVICE_URL.rstrip('/')}/members/{invoice.member_id}",
            json=payload,
            timeout=5.0,
        )
        response.raise_for_status()
        return True
    except (HTTPException, httpx.HTTPError, KeyError, ValueError):
        return False


def _reject_registration_invoice(invoice: Invoice):
    if invoice.plan_id is not None:
        raise HTTPException(status_code=400, detail="Registration invoices are managed by VNPay")


def _query_vnpay_attempt(request: Request, transaction_ref: str, second_offset: int = 0) -> dict:
    """Ask VNPay about an attempt before allowing an unreturned payment to retry."""
    try:
        timestamp = int(transaction_ref.split("T", 1)[1][:10]) + second_offset
        transaction_date = datetime.fromtimestamp(timestamp, timezone.utc) + timedelta(hours=7)
    except (IndexError, ValueError, OverflowError, OSError):
        raise HTTPException(status_code=503, detail="Không thể kiểm tra giao dịch cũ. Vui lòng liên hệ phòng tập.")
    now = datetime.now(timezone.utc) + timedelta(hours=7)
    payload = {
        "vnp_RequestId": uuid.uuid4().hex,
        "vnp_Version": "2.1.0",
        "vnp_Command": "querydr",
        "vnp_TmnCode": settings.VNPAY_TMN_CODE,
        "vnp_TxnRef": transaction_ref,
        "vnp_TransactionDate": transaction_date.strftime("%Y%m%d%H%M%S"),
        "vnp_CreateDate": now.strftime("%Y%m%d%H%M%S"),
        "vnp_IpAddr": _extract_client_ipv4(request),
        "vnp_OrderInfo": f"Truy van giao dich {transaction_ref}",
    }
    request_fields = ("vnp_RequestId", "vnp_Version", "vnp_Command", "vnp_TmnCode",
                      "vnp_TxnRef", "vnp_TransactionDate", "vnp_CreateDate",
                      "vnp_IpAddr", "vnp_OrderInfo")
    payload["vnp_SecureHash"] = hmac.new(
        settings.VNPAY_HASH_SECRET.encode(),
        "|".join(payload[key] for key in request_fields).encode(), hashlib.sha512,
    ).hexdigest()
    try:
        response = httpx.post(settings.VNPAY_QUERY_URL, json=payload, timeout=5.0)
        response.raise_for_status()
        result = response.json()
        response_fields = ("vnp_ResponseId", "vnp_Command", "vnp_ResponseCode", "vnp_Message",
                           "vnp_TmnCode", "vnp_TxnRef", "vnp_Amount", "vnp_BankCode",
                           "vnp_PayDate", "vnp_TransactionNo", "vnp_TransactionType",
                           "vnp_TransactionStatus", "vnp_OrderInfo", "vnp_PromotionCode",
                           "vnp_PromotionAmount")
        signature = hmac.new(
            settings.VNPAY_HASH_SECRET.encode(),
            "|".join(str(result[key]) if result.get(key) is not None else "" for key in response_fields).encode(),
            hashlib.sha512,
        ).hexdigest()
        if not hmac.compare_digest(str(result.get("vnp_SecureHash", "")).lower(), signature.lower()):
            raise ValueError("Invalid VNPay query signature")
        if result.get("vnp_TmnCode") != settings.VNPAY_TMN_CODE or result.get("vnp_TxnRef") != transaction_ref:
            raise ValueError("VNPay query does not match the attempt")
    except (httpx.HTTPError, ValueError, TypeError, AttributeError) as exc:
        raise HTTPException(status_code=503, detail="Chưa thể kiểm tra giao dịch VNPay. Không thanh toán lại; vui lòng thử kiểm tra sau.") from exc
    result["_expired"] = now >= transaction_date + timedelta(minutes=15)
    return result


def _reconcile_vnpay_attempt(request: Request, db: Session, invoice: Invoice):
    result = _query_vnpay_attempt(request, invoice.vnpay_transaction_ref)
    # Older links could cross a second boundary between reference and create date.
    if result.get("vnp_ResponseCode") == "91" and result["_expired"]:
        result = _query_vnpay_attempt(request, invoice.vnpay_transaction_ref, 1)
    code = str(result.get("vnp_ResponseCode", ""))
    transaction_status = str(result.get("vnp_TransactionStatus", ""))
    if code == "00" and transaction_status == "00":
        params = {
            "vnp_TmnCode": settings.VNPAY_TMN_CODE,
            "vnp_TxnRef": invoice.vnpay_transaction_ref,
            "vnp_Amount": str(result.get("vnp_Amount", "")),
            "vnp_ResponseCode": "00",
            "vnp_TransactionStatus": "00",
            "vnp_BankCode": str(result.get("vnp_BankCode") or ""),
            "vnp_TransactionNo": str(result.get("vnp_TransactionNo") or ""),
        }
        params["vnp_SecureHash"] = _vnpay_signature(params)
        scope = dict(request.scope, method="GET", query_string=urlencode(params).encode())
        redirect = vnpay_return(Request(scope), db)
        redirect_params = parse_qs(urlsplit(redirect.headers["location"]).query)
        outcome = redirect_params.get("vnpay_status", ["failed"])[0]
        if outcome not in ("success", "activation_pending"):
            raise HTTPException(status_code=503, detail="Chưa thể ghi nhận giao dịch VNPay. Không thanh toán lại; vui lòng liên hệ phòng tập.")
        return {"invoice_id": invoice.id, "payment_recorded": True,
                "membership_activated": outcome == "success"}
    if code == "00" and transaction_status == "02":
        return None
    raise HTTPException(status_code=409, detail="Giao dịch VNPay chưa xác minh được. Không thanh toán lại; vui lòng thử kiểm tra sau hoặc liên hệ phòng tập.")


@app.on_event("startup")
def startup_populate_data():
    db = SessionLocal()
    try:
        if db.query(Invoice).count() == 0:
            db.add_all([
                Invoice(member_id=1, amount=500000.0, amount_paid=500000.0, status="paid"),
                Invoice(member_id=1, amount=1350000.0, amount_paid=0.0, status="pending"),
            ])
            db.commit()

        if db.query(Payment).count() == 0:
            db.add_all([
                Payment(invoice_id=1, amount=500000.0, payment_method="bank_transfer", notes="Chuyen khoan VietQR"),
            ])
            db.commit()
    finally:
        db.close()


@app.get("/health")
async def health():
    return {"status": "UP", "service": "billing-service"}


# ==================== Invoices Endpoints ====================

@app.get("/invoices")
async def get_all_invoices(db: db_dependency):
    return db.query(Invoice).all()


@app.get("/invoices/{id}")
async def get_invoice(db: db_dependency, id: int):
    invoice = db.query(Invoice).filter(Invoice.id == id).first()
    if invoice is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    return invoice


@app.post("/invoices", status_code=status.HTTP_201_CREATED)
def create_invoice(db: db_dependency, invoice_request: Invoice_Request):
    with billing_lock:
        if invoice_request.amount_paid > invoice_request.amount:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="amount_paid cannot exceed invoice amount",
            )
        invoice_model = Invoice(**invoice_request.dict())
        db.add(invoice_model)
        _commit_with_rollback(db)
        db.refresh(invoice_model)
        return invoice_model


@app.put("/invoices/{id}")
def update_invoice(db: db_dependency, id: int, invoice_request: Invoice_Request):
    with billing_lock:
        invoice = db.query(Invoice).filter(Invoice.id == id).first()
        if invoice is None:
            raise HTTPException(status_code=404, detail="Invoice not found")
        _reject_registration_invoice(invoice)
        if invoice_request.amount_paid > invoice_request.amount:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="amount_paid cannot exceed invoice amount",
            )
        updated = db.query(Invoice).filter(
            Invoice.id == id, Invoice.status == invoice.status,
            Invoice.amount_paid == invoice.amount_paid, Invoice.amount == invoice.amount,
        ).update({Invoice.member_id: invoice_request.member_id,
                  Invoice.amount: invoice_request.amount,
                  Invoice.amount_paid: invoice_request.amount_paid,
                  Invoice.status: invoice_request.status}, synchronize_session=False)
        if not updated:
            db.rollback()
            raise HTTPException(status_code=409, detail="Hóa đơn đã thay đổi. Vui lòng tải lại và thử lại.")
        _commit_with_rollback(db)
        db.refresh(invoice)
        return invoice


@app.delete("/invoices/{id}")
def delete_invoice(db: db_dependency, id: int):
    with billing_lock:
        invoice = db.query(Invoice).filter(Invoice.id == id).first()
        if invoice is None:
            raise HTTPException(status_code=404, detail="Invoice not found")
        _reject_registration_invoice(invoice)
        db.delete(invoice)
        _commit_with_rollback(db)
        return {"message": "Invoice deleted successfully"}


# ==================== Payments Endpoints ====================

@app.get("/payments")
async def get_all_payments(db: db_dependency):
    return db.query(Payment).all()


@app.post("/payments/vnpay/register")
def register_vnpay_payment(request: Request, db: db_dependency, registration: Vnpay_Register_Request):
    _validate_vnpay_settings()
    user_id = request.headers.get("x-user-id", "")
    if not user_id.isdigit() or int(user_id) <= 0:
        raise HTTPException(status_code=401, detail="Authentication required")
    member = _membership_get(f"/members/{registration.member_id}")
    if request.headers.get("x-user-role") != "admin" and str(member.get("user_id")) != str(int(user_id)):
        raise HTTPException(status_code=403, detail="Member does not belong to current user")
    plan = _membership_get(f"/membership-plans/{registration.plan_id}")
    if not plan.get("is_active"):
        raise HTTPException(status_code=400, detail="Membership plan is inactive")
    try:
        amount = Decimal(str(plan["price"]))
        if not amount.is_finite() or amount <= 0 or amount >= 100000000 or amount * 100 != (amount * 100).to_integral_value():
            raise ValueError("Invalid plan price")
    except (KeyError, InvalidOperation, ValueError):
        raise HTTPException(status_code=400, detail="Invalid membership plan price")
    with billing_lock:
        existing = db.query(Invoice).filter(
            Invoice.member_id == registration.member_id,
            Invoice.plan_id.isnot(None),
            ((Invoice.status == "pending") |
             ((Invoice.status == "paid") & Invoice.membership_activated.is_(False))),
        ).first()
        if existing is not None:
            raise HTTPException(status_code=409, detail="Bạn có giao dịch gói tập chưa hoàn tất. Vào Lịch sử giao dịch để kiểm tra hoặc thử kích hoạt lại; không thanh toán lại.")
        invoice = Invoice(member_id=registration.member_id, plan_id=registration.plan_id,
                          amount=float(amount), amount_paid=0, status="pending")
        db.add(invoice)
        db.flush()
        result = _build_vnpay_payment(request, invoice, float(amount))
        invoice.vnpay_transaction_ref = result["transaction_ref"]
        _commit_with_rollback(db)
        return {**result, "invoice_id": invoice.id}


@app.post("/payments/vnpay/create")
def create_vnpay_payment(
    request: Request,
    db: db_dependency,
    payment_request: Vnpay_Create_Request,
):
    _validate_vnpay_settings()
    invoice = db.query(Invoice).filter(Invoice.id == payment_request.invoice_id).first()
    if invoice is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    if invoice.plan_id is not None:
        user_id = request.headers.get("x-user-id", "")
        if not user_id.isdigit() or int(user_id) <= 0:
            raise HTTPException(status_code=401, detail="Authentication required")
        member = _membership_get(f"/members/{invoice.member_id}")
        if request.headers.get("x-user-role") != "admin" and str(member.get("user_id")) != str(int(user_id)):
            raise HTTPException(status_code=403, detail="Member does not belong to current user")
        with billing_lock:
            db.refresh(invoice)
            if invoice.status != "pending":
                raise HTTPException(status_code=400, detail="Hóa đơn không còn chờ thanh toán.")
            if payment_request.amount is not None and Decimal(str(payment_request.amount)) != Decimal(str(invoice.amount)):
                raise HTTPException(status_code=400, detail="Registration requires the full plan price")
            attempt_failed = invoice.vnpay_attempt_failed
            if not attempt_failed:
                reconciled = _reconcile_vnpay_attempt(request, db, invoice)
                if reconciled is not None:
                    return reconciled
            result = _build_vnpay_payment(request, invoice, invoice.amount)
            claimed = db.query(Invoice).filter(
                Invoice.id == invoice.id, Invoice.status == "pending",
                Invoice.vnpay_attempt_failed.is_(attempt_failed),
                Invoice.vnpay_transaction_ref == invoice.vnpay_transaction_ref,
            ).update({Invoice.vnpay_transaction_ref: result["transaction_ref"],
                      Invoice.vnpay_attempt_failed: False}, synchronize_session=False)
            if not claimed:
                db.rollback()
                raise HTTPException(status_code=400, detail="Registration payment attempt is still active")
            _commit_with_rollback(db)
            return result
    if invoice.status in ("cancelled", "paid"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Hóa đơn đã thanh toán hoặc đã bị hủy",
        )

    remaining_amount = round(float(invoice.amount or 0) - float(invoice.amount_paid or 0), 2)
    if remaining_amount <= 0:
        raise HTTPException(status_code=400, detail="Hóa đơn không còn dư nợ cần thanh toán")

    pay_amount = (
        round(float(payment_request.amount), 2)
        if payment_request.amount is not None
        else remaining_amount
    )
    if pay_amount > remaining_amount:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Số tiền thanh toán không được vượt quá số tiền còn thiếu của hóa đơn",
        )

    return _build_vnpay_payment(request, invoice, pay_amount)


def _build_vnpay_payment(request: Request, invoice: Invoice, pay_amount: float):
    # Use the same instant for the reference and VNPay's transaction date.
    created_at = datetime.now(timezone.utc)
    transaction_ref = f"GYM{invoice.id}T{int(created_at.timestamp())}{uuid.uuid4().hex[:12].upper()}"
    client_ip = _extract_client_ipv4(request)
    now = created_at + timedelta(hours=7)
    params = {
        "vnp_Version": "2.1.0",
        "vnp_Command": "pay",
        "vnp_TmnCode": settings.VNPAY_TMN_CODE,
        "vnp_Amount": str(int(round(pay_amount * 100))),
        "vnp_CurrCode": "VND",
        "vnp_TxnRef": transaction_ref,
        "vnp_OrderInfo": f"Thanh toan hoa don GYM {invoice.id}",
        "vnp_OrderType": settings.VNPAY_ORDER_TYPE,
        "vnp_Locale": "vn",
        "vnp_ReturnUrl": settings.VNPAY_RETURN_URL,
        "vnp_IpAddr": client_ip,
        "vnp_CreateDate": now.strftime("%Y%m%d%H%M%S"),
        "vnp_ExpireDate": (now + timedelta(minutes=15)).strftime("%Y%m%d%H%M%S"),
    }
    query = _vnpay_query_string(params)
    secure_hash = _vnpay_signature(params)
    return {
        "payment_url": f"{settings.VNPAY_URL}?{query}&vnp_SecureHash={secure_hash}",
        "transaction_ref": transaction_ref,
    }


@app.get("/payments/vnpay/return")
def vnpay_return(request: Request, db: db_dependency):
    _validate_vnpay_settings()
    vnp_keys = [key for key, _ in request.query_params.multi_items() if key.startswith("vnp_")]
    if len(vnp_keys) != len(set(vnp_keys)):
        return RedirectResponse(
            url=_frontend_redirect_url(tab="payments", vnpay_status="invalid_signature"),
            status_code=status.HTTP_302_FOUND,
        )
    raw_params = {key: value for key, value in request.query_params.items() if key.startswith("vnp_")}
    received_signature = raw_params.pop("vnp_SecureHash", "")
    raw_params.pop("vnp_SecureHashType", None)

    expected_signature = _vnpay_signature(raw_params)
    if not received_signature or not hmac.compare_digest(received_signature.lower(), expected_signature.lower()):
        return RedirectResponse(
            url=_frontend_redirect_url(tab="payments", vnpay_status="invalid_signature"),
            status_code=status.HTTP_302_FOUND,
        )

    transaction_ref = raw_params.get("vnp_TxnRef", "")
    response_code = raw_params.get("vnp_ResponseCode", "")
    transaction_status = raw_params.get("vnp_TransactionStatus")
    bank_code = raw_params.get("vnp_BankCode", "")
    txn_no = raw_params.get("vnp_TransactionNo", "")

    try:
        invoice_id = _parse_invoice_id_from_txn_ref(transaction_ref)
        paid_units = int(raw_params.get("vnp_Amount", "0"))
        paid_amount = paid_units / 100
    except (ValueError, TypeError):
        return RedirectResponse(
            url=_frontend_redirect_url(tab="payments", vnpay_status="failed", code="invalid_txn"),
            status_code=status.HTTP_302_FOUND,
        )

    if response_code != "00" or transaction_status not in (None, "", "00"):
        # A failed, signed attempt may be retried from invoice history, but
        # an unsigned or unrelated response must never release its reference.
        with billing_lock:
            invoice = db.query(Invoice).filter(Invoice.id == invoice_id).first()
            recorded = db.query(Payment).filter(
                Payment.invoice_id == invoice_id, Payment.transaction_ref == transaction_ref,
                Payment.payment_method == "vnpay", Payment.amount == paid_amount,
            ).first()
            if (invoice is not None and invoice.status != "cancelled" and recorded is not None
                    and raw_params.get("vnp_TmnCode") == settings.VNPAY_TMN_CODE):
                outcome = ("activation_pending" if invoice.plan_id is not None
                           and not invoice.membership_activated else "success")
                return RedirectResponse(
                    url=_frontend_redirect_url(tab="payments", vnpay_status=outcome, invoice_id=invoice_id),
                    status_code=status.HTTP_302_FOUND,
                )
            if (invoice is not None and invoice.plan_id is not None and invoice.status == "pending"
                    and invoice.vnpay_transaction_ref == transaction_ref
                    and transaction_status == "02"
                    and raw_params.get("vnp_TmnCode") == settings.VNPAY_TMN_CODE
                    and Decimal(paid_units) == Decimal(str(invoice.amount)) * 100):
                db.query(Invoice).filter(
                    Invoice.id == invoice_id, Invoice.status == "pending",
                    Invoice.vnpay_transaction_ref == transaction_ref,
                ).update({Invoice.vnpay_attempt_failed: True}, synchronize_session=False)
                _commit_with_rollback(db)
        return RedirectResponse(
            url=_frontend_redirect_url(
                tab="payments",
                vnpay_status="failed",
                code=response_code or "99",
                invoice_id=invoice_id,
            ),
            status_code=status.HTTP_302_FOUND,
        )

    with billing_lock:
        invoice = db.query(Invoice).filter(Invoice.id == invoice_id).first()
        if invoice is None:
            return RedirectResponse(
                url=_frontend_redirect_url(tab="payments", vnpay_status="failed", code="invoice_not_found"),
                status_code=status.HTTP_302_FOUND,
            )

        if invoice.plan_id is not None:
            if (transaction_ref != invoice.vnpay_transaction_ref
                    or raw_params.get("vnp_TmnCode") != settings.VNPAY_TMN_CODE
                    or transaction_status != "00"
                    or Decimal(paid_units) != Decimal(str(invoice.amount)) * 100):
                return RedirectResponse(
                    url=_frontend_redirect_url(tab="payments", vnpay_status="failed",
                                               code="invalid_registration_payment", invoice_id=invoice.id),
                    status_code=status.HTTP_302_FOUND,
                )
            # Claim the invoice in the same transaction as the payment. The conditional
            # update serializes duplicate callbacks even across billing processes.
            claimed = db.query(Invoice).filter(
                Invoice.id == invoice.id, Invoice.status == "pending",
                Invoice.vnpay_transaction_ref == transaction_ref,
            ).update({Invoice.status: "paid", Invoice.amount_paid: invoice.amount},
                     synchronize_session=False)
            if claimed:
                db.add(Payment(invoice_id=invoice.id, amount=paid_amount, payment_method="vnpay",
                               transaction_ref=transaction_ref, notes="VNPay Sandbox"))
                _commit_with_rollback(db)
            else:
                db.expire_all()
                invoice = db.query(Invoice).filter(Invoice.id == invoice_id).first()
                payment = db.query(Payment).filter(
                    Payment.invoice_id == invoice_id, Payment.transaction_ref == transaction_ref,
                    Payment.payment_method == "vnpay",
                ).first()
                if invoice is None or invoice.status != "paid" or payment is None or payment.amount != paid_amount:
                    return RedirectResponse(
                        url=_frontend_redirect_url(tab="payments", vnpay_status="failed",
                                                   code="invalid_registration_payment", invoice_id=invoice_id),
                        status_code=status.HTTP_302_FOUND,
                    )
            db.refresh(invoice)
            if not invoice.membership_activated:
                if not _activate_membership(invoice):
                    return RedirectResponse(
                        url=_frontend_redirect_url(tab="payments", vnpay_status="activation_pending",
                                                   invoice_id=invoice.id, txn_ref=transaction_ref),
                        status_code=status.HTTP_302_FOUND,
                    )
                invoice.membership_activated = True
                _commit_with_rollback(db)
            return RedirectResponse(
                url=_frontend_redirect_url(tab="payments", vnpay_status="success",
                                           invoice_id=invoice.id, txn_ref=transaction_ref,
                                           amount=int(round(paid_amount))),
                status_code=status.HTTP_302_FOUND,
            )

        if invoice.status == "cancelled":
            return RedirectResponse(
                url=_frontend_redirect_url(tab="payments", vnpay_status="failed",
                                           code="invoice_cancelled", invoice_id=invoice.id),
                status_code=status.HTTP_302_FOUND,
            )
        existing_payment = db.query(Payment).filter(Payment.transaction_ref == transaction_ref).first()
        if existing_payment is not None and (
            existing_payment.invoice_id != invoice.id or existing_payment.amount != paid_amount
        ):
            return RedirectResponse(
                url=_frontend_redirect_url(tab="payments", vnpay_status="failed",
                                           code="invalid_txn", invoice_id=invoice.id),
                status_code=status.HTTP_302_FOUND,
            )
        if existing_payment is None:
            remaining_amount = round(float(invoice.amount or 0) - float(invoice.amount_paid or 0), 2)
            if paid_amount <= 0 or round(paid_amount, 2) > remaining_amount:
                return RedirectResponse(
                    url=_frontend_redirect_url(
                        tab="payments",
                        vnpay_status="failed",
                        code="invalid_amount",
                        invoice_id=invoice.id,
                    ),
                    status_code=status.HTTP_302_FOUND,
                )
            claimed = db.query(Invoice).filter(
                Invoice.id == invoice.id,
                Invoice.status != "cancelled",
                Invoice.amount_paid == invoice.amount_paid,
                Invoice.amount == invoice.amount,
            ).update({Invoice.amount_paid: Invoice.amount_paid + paid_amount,
                      Invoice.status: "paid" if paid_amount == remaining_amount else "partially_paid"},
                     synchronize_session=False)
            if not claimed:
                db.rollback()
                return RedirectResponse(
                    url=_frontend_redirect_url(tab="payments", vnpay_status="failed",
                                               code="invoice_changed", invoice_id=invoice_id),
                    status_code=status.HTTP_302_FOUND,
                )

            note_parts = ["VNPay Sandbox"]
            if bank_code:
                note_parts.append(f"Bank: {bank_code}")
            if txn_no:
                note_parts.append(f"TxnNo: {txn_no}")

            payment = Payment(
                invoice_id=invoice.id,
                amount=paid_amount,
                payment_method="vnpay",
                transaction_ref=transaction_ref,
                notes=" | ".join(note_parts),
            )
            db.add(payment)
            db.flush()
            _recalculate_invoice_in_tx(db, invoice.id)
            _commit_with_rollback(db)

    return RedirectResponse(
        url=_frontend_redirect_url(
            tab="payments",
            vnpay_status="success",
            invoice_id=invoice.id,
            txn_ref=transaction_ref,
            amount=int(round(paid_amount)),
        ),
        status_code=status.HTTP_302_FOUND,
    )


@app.post("/payments/vnpay/activate/{invoice_id}")
def retry_vnpay_activation(invoice_id: int, request: Request, db: db_dependency):
    user_id = request.headers.get("x-user-id", "")
    if not user_id.isdigit() or int(user_id) <= 0:
        raise HTTPException(status_code=401, detail="Authentication required")
    with billing_lock:
        invoice = db.query(Invoice).filter(Invoice.id == invoice_id).first()
        if invoice is None:
            raise HTTPException(status_code=404, detail="Invoice not found")
        member = _membership_get(f"/members/{invoice.member_id}")
        if request.headers.get("x-user-role") != "admin" and str(member.get("user_id")) != str(int(user_id)):
            raise HTTPException(status_code=403, detail="Member does not belong to current user")
        if invoice.plan_id is None or invoice.status != "paid" or not invoice.vnpay_transaction_ref:
            raise HTTPException(status_code=400, detail="Registration invoice has not been paid by VNPay")
        payment = db.query(Payment).filter(
            Payment.invoice_id == invoice.id,
            Payment.transaction_ref == invoice.vnpay_transaction_ref,
            Payment.payment_method == "vnpay",
        ).first()
        if payment is None or Decimal(str(payment.amount)) != Decimal(str(invoice.amount)):
            raise HTTPException(status_code=400, detail="Registration invoice has not been paid by VNPay")
        if not invoice.membership_activated:
            if not _activate_membership(invoice):
                raise HTTPException(status_code=503, detail="Membership activation unavailable")
            invoice.membership_activated = True
            _commit_with_rollback(db)
        return {"invoice_id": invoice.id, "membership_activated": True}


@app.get("/payments/{id}")
async def get_payment(db: db_dependency, id: int):
    payment = db.query(Payment).filter(Payment.id == id).first()
    if payment is None:
        raise HTTPException(status_code=404, detail="Payment not found")
    return payment


@app.post("/payments", status_code=status.HTTP_201_CREATED)
def create_payment(db: db_dependency, payment_request: Payment_Request):
    with billing_lock:
        invoice = db.query(Invoice).filter(Invoice.id == payment_request.invoice_id).first()
        if invoice is None:
            raise HTTPException(status_code=404, detail="Invoice not found")
        _reject_registration_invoice(invoice)
        if invoice.status == "cancelled":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot record payment for a cancelled invoice",
            )

        if Decimal(str(invoice.amount_paid or 0)) + Decimal(str(payment_request.amount)) > Decimal(str(invoice.amount)):
            raise HTTPException(status_code=400, detail="Số tiền thanh toán không được vượt quá số tiền còn thiếu của hóa đơn")
        _claim_invoice_balance(db, invoice, payment_request.amount)

        payment_model = Payment(**payment_request.dict())
        db.add(payment_model)
        db.flush()
        _recalculate_invoice_in_tx(db, payment_model.invoice_id)
        _commit_with_rollback(db)
        db.refresh(payment_model)
        return payment_model


@app.put("/payments/{id}")
def update_payment(db: db_dependency, id: int, payment_request: Payment_Request):
    with billing_lock:
        payment = db.query(Payment).filter(Payment.id == id).first()
        if payment is None:
            raise HTTPException(status_code=404, detail="Payment not found")

        target_invoice = db.query(Invoice).filter(Invoice.id == payment_request.invoice_id).first()
        if target_invoice is None:
            raise HTTPException(status_code=404, detail="Invoice not found")
        _reject_registration_invoice(target_invoice)
        old_invoice = db.query(Invoice).filter(Invoice.id == payment.invoice_id).first()
        if old_invoice is not None:
            _reject_registration_invoice(old_invoice)
        if target_invoice.status == "cancelled":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot assign payment to a cancelled invoice",
            )

        previous_amount = payment.amount if payment.invoice_id == target_invoice.id else 0
        if (Decimal(str(target_invoice.amount_paid or 0)) - Decimal(str(previous_amount))
                + Decimal(str(payment_request.amount)) > Decimal(str(target_invoice.amount))):
            raise HTTPException(status_code=400, detail="Số tiền thanh toán không được vượt quá số tiền còn thiếu của hóa đơn")
        adjustments = [(target_invoice, payment_request.amount - previous_amount)]
        if old_invoice is not None and old_invoice.id != target_invoice.id:
            adjustments.append((old_invoice, -payment.amount))
        for affected_invoice, delta in sorted(adjustments, key=lambda item: item[0].id):
            _claim_invoice_balance(db, affected_invoice, delta)

        old_invoice_id = payment.invoice_id
        payment.invoice_id = payment_request.invoice_id
        payment.amount = payment_request.amount
        payment.payment_method = payment_request.payment_method
        payment.notes = payment_request.notes
        db.add(payment)
        db.flush()

        _recalculate_invoice_in_tx(db, old_invoice_id)
        if payment.invoice_id != old_invoice_id:
            _recalculate_invoice_in_tx(db, payment.invoice_id)
        _commit_with_rollback(db)
        db.refresh(payment)
        return payment


@app.delete("/payments/{id}")
def delete_payment(db: db_dependency, id: int):
    with billing_lock:
        payment = db.query(Payment).filter(Payment.id == id).first()
        if payment is None:
            raise HTTPException(status_code=404, detail="Payment not found")
        invoice = db.query(Invoice).filter(Invoice.id == payment.invoice_id).first()
        if invoice is not None:
            _reject_registration_invoice(invoice)
        invoice_id = payment.invoice_id
        db.delete(payment)
        db.flush()
        _recalculate_invoice_in_tx(db, invoice_id)
        _commit_with_rollback(db)
        return {"message": "Payment deleted successfully"}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host=settings.HOST, port=settings.service_port, reload=settings.ENVIRONMENT == "development")
