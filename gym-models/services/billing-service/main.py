import sys
import os
import hashlib
import hmac
import ipaddress
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Annotated
from urllib.parse import urlencode
from fastapi import FastAPI, HTTPException, Depends, Request
from fastapi.responses import RedirectResponse
from starlette import status
from sqlalchemy import text
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError
from fastapi.middleware.cors import CORSMiddleware

current_dir = os.path.dirname(os.path.abspath(__file__))
if current_dir not in sys.path:
    sys.path.insert(0, current_dir)

import models
from models import Invoice, Payment
from schemas import Invoice_Request, Payment_Request, Vnpay_Create_Request
from database import engine, SessionLocal, get_db
from config import settings

app = FastAPI(title="Billing Service - Gym SOA", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

models.Base.metadata.create_all(bind=engine)

with engine.begin() as conn:
    payment_columns = [row[1] for row in conn.execute(text("PRAGMA table_info(payments)")).fetchall()]
    if "transaction_ref" not in payment_columns:
        conn.execute(text("ALTER TABLE payments ADD COLUMN transaction_ref VARCHAR"))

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
        if invoice_request.amount_paid > invoice_request.amount:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="amount_paid cannot exceed invoice amount",
            )
        invoice.member_id = invoice_request.member_id
        invoice.amount = invoice_request.amount
        invoice.amount_paid = invoice_request.amount_paid
        invoice.status = invoice_request.status
        db.add(invoice)
        _commit_with_rollback(db)
        db.refresh(invoice)
        return invoice


@app.delete("/invoices/{id}")
def delete_invoice(db: db_dependency, id: int):
    with billing_lock:
        invoice = db.query(Invoice).filter(Invoice.id == id).first()
        if invoice is None:
            raise HTTPException(status_code=404, detail="Invoice not found")
        db.delete(invoice)
        _commit_with_rollback(db)
        return {"message": "Invoice deleted successfully"}


# ==================== Payments Endpoints ====================

@app.get("/payments")
async def get_all_payments(db: db_dependency):
    return db.query(Payment).all()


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

    # Prefix with 'GYM' + timestamp + random hex so vnp_TxnRef never collides with other projects sharing TMN_CODE
    transaction_ref = f"GYM{invoice.id}T{int(time.time())}{uuid.uuid4().hex[:4].upper()}"
    client_ip = _extract_client_ipv4(request)
    now = datetime.now(timezone.utc) + timedelta(hours=7)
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
        paid_amount = int(raw_params.get("vnp_Amount", "0")) / 100
    except (ValueError, TypeError):
        return RedirectResponse(
            url=_frontend_redirect_url(tab="payments", vnpay_status="failed", code="invalid_txn"),
            status_code=status.HTTP_302_FOUND,
        )

    if response_code != "00" or transaction_status not in (None, "", "00"):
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

        # Idempotency check first so browser refresh on return URL does not error out
        existing_payment = db.query(Payment).filter(Payment.transaction_ref == transaction_ref).first()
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
        if invoice.status == "cancelled":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot record payment for a cancelled invoice",
            )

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
        if target_invoice.status == "cancelled":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot assign payment to a cancelled invoice",
            )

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
        invoice_id = payment.invoice_id
        db.delete(payment)
        db.flush()
        _recalculate_invoice_in_tx(db, invoice_id)
        _commit_with_rollback(db)
        return {"message": "Payment deleted successfully"}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host=settings.HOST, port=settings.service_port, reload=settings.ENVIRONMENT == "development")
