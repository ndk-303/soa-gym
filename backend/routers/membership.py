import threading
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import or_
from sqlalchemy.orm import Session

from auth import current_user_dependency, require_admin, verify_jwt_token
from database import commit_or_raise, db_dependency
from models import Invoice, Member, MembershipEnrollment, MembershipPlan, User
from schemas import Enrollment_Request, Member_Request, MembershipPlan_Request

router = APIRouter(dependencies=[Depends(verify_jwt_token)])
membership_lock = threading.RLock()


def _validate_plan_exists(db: Session, plan_id: int | None):
    if plan_id is not None:
        if db.query(MembershipPlan).filter(MembershipPlan.id == plan_id).first() is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Membership Plan not found")


# ==================== Membership Plans ====================

@router.get("/membership-plans", tags=["Membership Plans"])
def get_all_plans(db: db_dependency):
    return db.query(MembershipPlan).all()


@router.get("/membership-plans/{id}", tags=["Membership Plans"])
def get_plan(db: db_dependency, id: int):
    plan = db.query(MembershipPlan).filter(MembershipPlan.id == id).first()
    if plan is None:
        raise HTTPException(status_code=404, detail="Membership Plan not found")
    return plan


@router.post("/membership-plans", dependencies=[Depends(require_admin)], status_code=status.HTTP_201_CREATED, tags=["Membership Plans"])
def create_plan(db: db_dependency, plan_request: MembershipPlan_Request):
    with membership_lock:
        if db.query(MembershipPlan).filter(MembershipPlan.name == plan_request.name).first() is not None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Membership Plan with this name already exists")
        plan_model = MembershipPlan(**plan_request.model_dump())
        db.add(plan_model)
        commit_or_raise(db, "Membership Plan with this name already exists")
        db.refresh(plan_model)
        return plan_model


@router.put("/membership-plans/{id}", dependencies=[Depends(require_admin)], tags=["Membership Plans"])
def update_plan(db: db_dependency, id: int, plan_request: MembershipPlan_Request):
    with membership_lock:
        plan = db.query(MembershipPlan).filter(MembershipPlan.id == id).first()
        if plan is None:
            raise HTTPException(status_code=404, detail="Membership Plan not found")
        if plan_request.name != plan.name:
            if db.query(MembershipPlan).filter(MembershipPlan.name == plan_request.name, MembershipPlan.id != id).first() is not None:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Membership Plan with this name already exists")
        plan.name = plan_request.name
        plan.duration_days = plan_request.duration_days
        plan.price = plan_request.price
        plan.is_active = plan_request.is_active
        db.add(plan)
        commit_or_raise(db, "Membership Plan with this name already exists")
        db.refresh(plan)
        return plan


@router.delete("/membership-plans/{id}", dependencies=[Depends(require_admin)], tags=["Membership Plans"])
def delete_plan(db: db_dependency, id: int):
    with membership_lock:
        plan = db.query(MembershipPlan).filter(MembershipPlan.id == id).first()
        if plan is None:
            raise HTTPException(status_code=404, detail="Membership Plan not found")
        db.delete(plan)
        commit_or_raise(db)
        return {"message": "Membership Plan deleted successfully"}


# ==================== Members ====================

@router.get("/members", tags=["Members"])
def get_all_members(db: db_dependency, user: current_user_dependency):
    query = db.query(Member)
    if user.role != "admin":
        query = query.filter(Member.user_id == user.id)
    return query.all()


@router.put("/members/me", tags=["Members"])
def ensure_own_profile(db: db_dependency, user: current_user_dependency):
    if user.role not in {"user", "member"}:
        raise HTTPException(status_code=403, detail="Member access required")
    member = db.query(Member).filter(Member.user_id == user.id).first()
    if member is None:
        member = Member(user_id=user.id, email=user.email, full_name=user.full_name or user.email.split("@")[0])
        db.add(member)
        commit_or_raise(db)
        db.refresh(member)
    return member


@router.post("/members/me/enrollments", status_code=201, tags=["Members"])
def enroll_in_plan(db: db_dependency, user: current_user_dependency, enrollment: Enrollment_Request):
    if user.role not in {"user", "member"}:
        raise HTTPException(status_code=403, detail="Member access required")
    member = db.query(Member).filter(Member.user_id == user.id, Member.status == "active").first()
    if member is None:
        raise HTTPException(status_code=403, detail="Active member profile required")
    plan = db.get(MembershipPlan, enrollment.plan_id)
    if plan is None or not plan.is_active:
        raise HTTPException(status_code=404, detail="Active membership plan not found")
    if member.membership_plan_id == plan.id:
        raise HTTPException(status_code=409, detail="Membership plan is already active")
    existing = (
        db.query(Invoice)
        .join(MembershipEnrollment, MembershipEnrollment.invoice_id == Invoice.id)
        .filter(Invoice.member_id == member.id, Invoice.status.in_(("pending", "partially_paid")))
        .first()
    )
    if existing is not None:
        if db.get(MembershipEnrollment, existing.id).plan_id != plan.id:
            raise HTTPException(status_code=409, detail="Another membership enrollment is awaiting payment")
        return existing
    invoice = Invoice(member_id=member.id, amount=plan.price, amount_paid=0, status="pending")
    db.add(invoice)
    db.flush()
    db.add(MembershipEnrollment(invoice_id=invoice.id, plan_id=plan.id))
    commit_or_raise(db)
    db.refresh(invoice)
    return invoice


@router.get("/members/{id}", tags=["Members"])
def get_member(db: db_dependency, id: int, user: current_user_dependency):
    member = db.get(Member, id)
    if member is None or (user.role != "admin" and member.user_id != user.id):
        raise HTTPException(status_code=404, detail="Member not found")
    return member


@router.post("/members", dependencies=[Depends(require_admin)], status_code=status.HTTP_201_CREATED, tags=["Members"])
def create_member(db: db_dependency, member_request: Member_Request):
    with membership_lock:
        if db.get(User, member_request.user_id) is None:
            raise HTTPException(status_code=404, detail="User not found")
        duplicate = (
            db.query(Member)
            .filter(or_(Member.user_id == member_request.user_id, Member.email == member_request.email))
            .first()
        )
        if duplicate is not None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Member with this user_id or email already exists")
        _validate_plan_exists(db, member_request.membership_plan_id)

        member_model = Member(**member_request.model_dump())
        db.add(member_model)
        commit_or_raise(db, "Member with this user_id or email already exists")
        db.refresh(member_model)
        return member_model


@router.put("/members/{id}", dependencies=[Depends(require_admin)], tags=["Members"])
def update_member(db: db_dependency, id: int, member_request: Member_Request):
    with membership_lock:
        member = db.query(Member).filter(Member.id == id).first()
        if member is None:
            raise HTTPException(status_code=404, detail="Member not found")
        if db.get(User, member_request.user_id) is None:
            raise HTTPException(status_code=404, detail="User not found")
        duplicate = (
            db.query(Member)
            .filter(
                Member.id != id,
                or_(Member.user_id == member_request.user_id, Member.email == member_request.email),
            )
            .first()
        )
        if duplicate is not None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Member with this user_id or email already exists")
        _validate_plan_exists(db, member_request.membership_plan_id)

        member.user_id = member_request.user_id
        member.full_name = member_request.full_name
        member.email = member_request.email
        member.status = member_request.status
        member.membership_plan_id = member_request.membership_plan_id
        db.add(member)
        commit_or_raise(db, "Member with this user_id or email already exists")
        db.refresh(member)
        return member


@router.delete("/members/{id}", dependencies=[Depends(require_admin)], tags=["Members"])
def delete_member(db: db_dependency, id: int):
    with membership_lock:
        member = db.query(Member).filter(Member.id == id).first()
        if member is None:
            raise HTTPException(status_code=404, detail="Member not found")
        db.delete(member)
        commit_or_raise(db)
        return {"message": "Member deleted successfully"}
