import hashlib
import hmac
import ipaddress
import logging
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse

from auth import current_user_dependency, own_members, require_admin, verify_jwt_token
from config import settings
from database import commit_or_raise, db_dependency
from models import Invoice, Member, MembershipEnrollment, Payment, User, VnpayAttempt
from schemas import Invoice_Request, Payment_Request, Vnpay_Create_Request

public_router = APIRouter(tags=["Billing"])
router = APIRouter(dependencies=[Depends(verify_jwt_token)])
admin_only = [Depends(require_admin)]
logger = logging.getLogger(__name__)
PAYMENT_WINDOW = 15 * 60


def visible_invoices(db, user):
    query = db.query(Invoice)
    if user.role != "admin":
        query = query.filter(Invoice.member_id.in_(own_members(db, user)))
    return query


def visible_payments(db, user):
    return db.query(Payment).filter(Payment.invoice_id.in_(visible_invoices(db, user).with_entities(Invoice.id)))


def _minor(amount) -> int:
    return int((Decimal(str(amount or 0)) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _set_paid_amount(db, invoice, amount_minor):
    total = _minor(invoice.amount)
    if not 0 <= amount_minor <= total:
        raise HTTPException(status_code=400, detail="Payment exceeds invoice balance")
    invoice.amount_paid = amount_minor / 100
    invoice.status = "paid" if amount_minor == total else "partially_paid" if amount_minor else "pending"
    enrollment = db.get(MembershipEnrollment, invoice.id)
    if invoice.status == "paid" and enrollment is not None and not enrollment.activated:
        member = db.get(Member, invoice.member_id)
        member.membership_plan_id = enrollment.plan_id
        user = db.get(User, member.user_id)
        if user.role == "user":
            user.role = "member"
        enrollment.activated = True


def _active_attempt(db, invoice_id):
    return db.query(VnpayAttempt).filter(
        VnpayAttempt.invoice_id == invoice_id,
        VnpayAttempt.created_at > int(time.time()) - PAYMENT_WINDOW,
        VnpayAttempt.result.is_(None),
    ).first()


def _require_editable(db, invoice):
    if invoice.status == "cancelled" or _active_attempt(db, invoice.id) is not None:
        raise HTTPException(status_code=409, detail="Invoice is cancelled or has a VNPay payment in progress")
    enrollment = db.get(MembershipEnrollment, invoice.id)
    if enrollment is not None and enrollment.activated:
        raise HTTPException(status_code=409, detail="Payment for an activated membership is final")


def _vnpay_signature(params: dict[str, str]) -> str:
    query = urlencode(sorted(params.items()))
    return hmac.new(settings.VNPAY_HASH_SECRET.encode(), query.encode(), hashlib.sha512).hexdigest()


def _signed_vnpay_params(request):
    if not settings.VNPAY_TMN_CODE or not settings.VNPAY_HASH_SECRET:
        return None
    items = [(key, value) for key, value in request.query_params.multi_items() if key.startswith("vnp_")]
    params = dict(items)
    signature = params.pop("vnp_SecureHash", "").strip().lower()
    params.pop("vnp_SecureHashType", None)
    if len(dict(items)) != len(items) or not signature or not signature.isascii():
        return None
    if params.get("vnp_TmnCode") != settings.VNPAY_TMN_CODE:
        return None
    return params if hmac.compare_digest(signature, _vnpay_signature(params).lower()) else None


def _extract_client_ipv4(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    candidates = [part.strip() for part in forwarded.split(",") if part.strip()]
    if request.client and request.client.host:
        candidates.append(request.client.host)
    for candidate in candidates:
        try:
            addr = ipaddress.ip_address(candidate)
            if isinstance(addr, ipaddress.IPv4Address):
                return str(addr)
        except ValueError:
            continue
    return "127.0.0.1"


def _vnpay_result_redirect(status: str, **extra) -> RedirectResponse:
    parts = urlsplit(settings.VNPAY_RESULT_URL)
    query_items = dict(parse_qsl(parts.query, keep_blank_values=True))
    query_items["vnpay_status"] = status
    for key, value in extra.items():
        if value not in (None, ""):
            query_items[key] = str(value)
    return RedirectResponse(
        urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query_items), parts.fragment)),
        status_code=303,
    )


def _settle_vnpay_attempt(db, attempt: VnpayAttempt, params: dict[str, str]) -> tuple[str, str, str]:
    if params.get("vnp_Amount") != str(attempt.amount_minor):
        return ("04", "Invalid amount", "invalid_amount")
    if attempt.result is not None:
        return ("02", "Transaction already confirmed", attempt.result)
    invoice = db.get(Invoice, attempt.invoice_id)
    success = (params.get("vnp_ResponseCode"), params.get("vnp_TransactionStatus")) == ("00", "00")
    if success:
        if invoice is None or invoice.status == "cancelled" or attempt.amount_minor != _minor(invoice.amount) - _minor(invoice.amount_paid):
            return ("04", "Invoice balance changed", "balance_changed")
        db.add(Payment(
            invoice_id=invoice.id, amount=attempt.amount_minor / 100,
            payment_method="vnpay", transaction_ref=attempt.reference, notes="VNPay",
        ))
        _set_paid_amount(db, invoice, _minor(invoice.amount_paid) + attempt.amount_minor)
    attempt.result = "paid" if success else "failed"
    try:
        commit_or_raise(db)
    except HTTPException:
        logger.exception("Could not record VNPay transaction")
        return ("99", "Temporary database error", "error")
    return ("00", "Transaction recorded", attempt.result)


@router.get("/invoices", tags=["Invoices"])
def get_all_invoices(db: db_dependency, user: current_user_dependency):
    return visible_invoices(db, user).all()


@router.get("/invoices/{id}", tags=["Invoices"])
def get_invoice(db: db_dependency, id: int, user: current_user_dependency):
    invoice = visible_invoices(db, user).filter(Invoice.id == id).first()
    if invoice is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    return invoice


@router.post("/invoices", status_code=201, dependencies=admin_only, tags=["Invoices"])
def create_invoice(db: db_dependency, invoice_request: Invoice_Request):
    if db.get(Member, invoice_request.member_id) is None:
        raise HTTPException(status_code=404, detail="Member not found")
    if invoice_request.amount_paid or invoice_request.status not in {"pending", "cancelled"} or _minor(invoice_request.amount) <= 0:
        raise HTTPException(status_code=400, detail="Create an unpaid invoice, then record a payment")
    invoice = Invoice(**invoice_request.model_dump())
    db.add(invoice)
    commit_or_raise(db)
    db.refresh(invoice)
    return invoice


@router.put("/invoices/{id}", dependencies=admin_only, tags=["Invoices"])
def update_invoice(db: db_dependency, id: int, invoice_request: Invoice_Request, user: current_user_dependency):
    invoice = get_invoice(db, id, user)
    if db.get(Member, invoice_request.member_id) is None:
        raise HTTPException(status_code=404, detail="Member not found")
    if _active_attempt(db, id) is not None:
        raise HTTPException(status_code=409, detail="Invoice has a VNPay payment in progress")
    paid = _minor(invoice.amount_paid)
    if _minor(invoice_request.amount_paid) != paid:
        raise HTTPException(status_code=400, detail="Change the paid amount through payments")
    enrollment = db.get(MembershipEnrollment, id)
    if enrollment is not None and (
        invoice_request.member_id != invoice.member_id
        or _minor(invoice_request.amount) != _minor(invoice.amount)
        or (invoice.status == "cancelled" and invoice_request.status != "cancelled")
    ):
        raise HTTPException(status_code=409, detail="Membership enrollment invoice details are fixed")
    if (invoice_request.status == "cancelled" and paid) or (invoice_request.member_id != invoice.member_id and paid):
        raise HTTPException(status_code=409, detail="An invoice with payments cannot be cancelled or reassigned")
    if _minor(invoice_request.amount) <= 0:
        raise HTTPException(status_code=400, detail="Invoice amount must be positive")
    invoice.member_id = invoice_request.member_id
    invoice.amount = invoice_request.amount
    _set_paid_amount(db, invoice, paid)
    if invoice_request.status == "cancelled":
        invoice.status = "cancelled"
    commit_or_raise(db)
    db.refresh(invoice)
    return invoice


@router.delete("/invoices/{id}", dependencies=admin_only, tags=["Invoices"])
def delete_invoice(db: db_dependency, id: int, user: current_user_dependency):
    invoice = get_invoice(db, id, user)
    if _minor(invoice.amount_paid) or _active_attempt(db, id) is not None:
        raise HTTPException(status_code=409, detail="Invoice has a payment or a VNPay payment in progress")
    if db.query(Payment).filter(Payment.invoice_id == id).first() is not None:
        raise HTTPException(status_code=409, detail="Invoice has payments")
    db.delete(invoice)
    commit_or_raise(db)
    return {"message": "Invoice deleted successfully"}


@router.post("/payments/vnpay/create", tags=["Payments"])
def create_vnpay_payment(request: Request, db: db_dependency, payment_request: Vnpay_Create_Request, user: current_user_dependency):
    if not settings.VNPAY_TMN_CODE or not settings.VNPAY_HASH_SECRET:
        raise HTTPException(status_code=503, detail="VNPay chưa được cấu hình. Có thể thanh toán tại quầy.")
    invoice = get_invoice(db, payment_request.invoice_id, user)
    remaining = _minor(invoice.amount) - _minor(invoice.amount_paid)
    if invoice.status in ("cancelled", "paid") or remaining <= 0:
        raise HTTPException(status_code=400, detail="Invoice is not payable")

    attempt = _active_attempt(db, invoice.id)
    if attempt is None:
        attempt = VnpayAttempt(
            reference=f"GYMM{uuid4().hex[:20]}", invoice_id=invoice.id, amount_minor=remaining, created_at=int(time.time()),
        )
        db.add(attempt)
        commit_or_raise(db)
    now = datetime.fromtimestamp(attempt.created_at, timezone(timedelta(hours=7)))
    params = {
        "vnp_Version": "2.1.0",
        "vnp_Command": "pay",
        "vnp_TmnCode": settings.VNPAY_TMN_CODE,
        "vnp_Amount": str(attempt.amount_minor),
        "vnp_CurrCode": "VND",
        "vnp_TxnRef": attempt.reference,
        "vnp_OrderInfo": f"Thanh toan hoa don {invoice.id}",
        "vnp_OrderType": settings.VNPAY_ORDER_TYPE,
        "vnp_Locale": "vn",
        "vnp_ReturnUrl": settings.VNPAY_RETURN_URL,
        "vnp_IpAddr": _extract_client_ipv4(request),
        "vnp_CreateDate": now.strftime("%Y%m%d%H%M%S"),
        "vnp_ExpireDate": (now + timedelta(seconds=PAYMENT_WINDOW)).strftime("%Y%m%d%H%M%S"),
    }
    params["vnp_SecureHash"] = _vnpay_signature(params)
    return {"payment_url": f"{settings.VNPAY_URL}?{urlencode(params)}", "transaction_ref": attempt.reference}


@public_router.get("/payments/vnpay/return")
def vnpay_return(request: Request, db: db_dependency):
    params = _signed_vnpay_params(request)
    if params is None:
        if settings.VNPAY_RESULT_URL:
            return _vnpay_result_redirect("invalid_signature")
        raise HTTPException(status_code=400, detail="Invalid VNPay signature")
    attempt = db.get(VnpayAttempt, params.get("vnp_TxnRef", ""))
    if attempt is None:
        if settings.VNPAY_RESULT_URL:
            return _vnpay_result_redirect("not_found")
        raise HTTPException(status_code=404, detail="VNPay transaction not found")
    rsp_code, _, outcome = _settle_vnpay_attempt(db, attempt, params)
    if settings.VNPAY_RESULT_URL:
        if outcome == "paid":
            result_status = "success"
        elif params.get("vnp_ResponseCode") == "24":
            result_status = "cancelled"
        elif rsp_code == "04":
            result_status = outcome
        else:
            result_status = "failed"
        return _vnpay_result_redirect(
            result_status,
            invoice_id=attempt.invoice_id,
            code=params.get("vnp_ResponseCode", ""),
        )
    return {"invoice_id": attempt.invoice_id, "status": attempt.result or "pending"}


@public_router.get("/payments/vnpay/ipn")
def vnpay_ipn(request: Request, db: db_dependency):
    params = _signed_vnpay_params(request)
    if params is None:
        return {"RspCode": "97", "Message": "Invalid signature"}
    attempt = db.get(VnpayAttempt, params.get("vnp_TxnRef", ""))
    if attempt is None:
        return {"RspCode": "01", "Message": "Transaction not found"}
    rsp_code, message, _ = _settle_vnpay_attempt(db, attempt, params)
    return {"RspCode": rsp_code, "Message": message}


@router.get("/payments", tags=["Payments"])
def get_all_payments(db: db_dependency, user: current_user_dependency):
    return visible_payments(db, user).all()


@router.get("/payments/{id}", tags=["Payments"])
def get_payment(db: db_dependency, id: int, user: current_user_dependency):
    payment = visible_payments(db, user).filter(Payment.id == id).first()
    if payment is None:
        raise HTTPException(status_code=404, detail="Payment not found")
    return payment


def _manual_amount(request):
    amount = _minor(request.amount)
    if request.payment_method.strip().lower() == "vnpay" or amount <= 0:
        raise HTTPException(status_code=400, detail="Record a positive manual payment or use VNPay checkout")
    return amount


@router.post("/payments", status_code=201, dependencies=admin_only, tags=["Payments"])
def create_payment(db: db_dependency, payment_request: Payment_Request, user: current_user_dependency):
    invoice = get_invoice(db, payment_request.invoice_id, user)
    _require_editable(db, invoice)
    amount = _manual_amount(payment_request)
    _set_paid_amount(db, invoice, _minor(invoice.amount_paid) + amount)
    payment = Payment(**payment_request.model_dump(exclude={"amount"}), amount=amount / 100)
    db.add(payment)
    commit_or_raise(db)
    db.refresh(payment)
    return payment


@router.put("/payments/{id}", dependencies=admin_only, tags=["Payments"])
def update_payment(db: db_dependency, id: int, payment_request: Payment_Request, user: current_user_dependency):
    payment = get_payment(db, id, user)
    if payment.payment_method == "vnpay" or payment.transaction_ref is not None:
        raise HTTPException(status_code=409, detail="Confirmed VNPay payments are final")
    old_invoice = get_invoice(db, payment.invoice_id, user)
    target = get_invoice(db, payment_request.invoice_id, user)
    _require_editable(db, old_invoice)
    _require_editable(db, target)
    amount = _manual_amount(payment_request)
    old_balance = _minor(old_invoice.amount_paid) - _minor(payment.amount)
    if old_invoice.id == target.id:
        _set_paid_amount(db, target, old_balance + amount)
    else:
        _set_paid_amount(db, old_invoice, old_balance)
        _set_paid_amount(db, target, _minor(target.amount_paid) + amount)
    payment.invoice_id = target.id
    payment.amount = amount / 100
    payment.payment_method = payment_request.payment_method
    payment.notes = payment_request.notes
    commit_or_raise(db)
    db.refresh(payment)
    return payment


@router.delete("/payments/{id}", dependencies=admin_only, tags=["Payments"])
def delete_payment(db: db_dependency, id: int, user: current_user_dependency):
    payment = get_payment(db, id, user)
    if payment.payment_method == "vnpay" or payment.transaction_ref is not None:
        raise HTTPException(status_code=409, detail="Confirmed VNPay payments are final")
    invoice = get_invoice(db, payment.invoice_id, user)
    _require_editable(db, invoice)
    _set_paid_amount(db, invoice, _minor(invoice.amount_paid) - _minor(payment.amount))
    db.delete(payment)
    commit_or_raise(db)
    return {"message": "Payment deleted successfully"}
