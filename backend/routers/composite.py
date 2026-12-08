from fastapi import APIRouter, Depends

from auth import current_user_dependency, verify_jwt_token, visible_attendance, visible_bookings
from database import db_dependency
from models import ClassSlot, GymClass, Member, MembershipPlan, User
from routers.billing import visible_invoices, visible_payments
from routers.classes import get_all_classes, get_all_slots
from routers.membership import get_all_members
from schemas import User_Response

router = APIRouter(prefix="/composite", tags=["Composite"], dependencies=[Depends(verify_jwt_token)])


def _to_dict(row):
    return {column.name: getattr(row, column.name) for column in row.__table__.columns}


def _map_rows(db, model, ids):
    return {row.id: _to_dict(row) for row in db.query(model).filter(model.id.in_(ids)).all()}


@router.get("/bookings")
def composite_bookings(db: db_dependency, user: current_user_dependency):
    bookings = visible_bookings(db, user).all()
    members = _map_rows(db, Member, {booking.member_id for booking in bookings})
    slots = _map_rows(db, ClassSlot, {booking.slot_id for booking in bookings})
    classes = _map_rows(db, GymClass, {slot["class_id"] for slot in slots.values()})
    for slot in slots.values():
        slot["class"] = classes.get(slot["class_id"])
    return [
        {**_to_dict(booking), "member": members.get(booking.member_id), "slot": slots.get(booking.slot_id)}
        for booking in bookings
    ]


@router.get("/invoices")
def composite_invoices(db: db_dependency, user: current_user_dependency):
    invoices = visible_invoices(db, user).all()
    members = _map_rows(db, Member, {invoice.member_id for invoice in invoices})
    return [{**_to_dict(invoice), "member": members.get(invoice.member_id)} for invoice in invoices]


@router.get("/payments")
def composite_payments(db: db_dependency, user: current_user_dependency):
    invoices = {invoice["id"]: invoice for invoice in composite_invoices(db, user)}
    result = []
    for payment in visible_payments(db, user):
        invoice = invoices.get(payment.invoice_id)
        result.append({
            **_to_dict(payment),
            "invoice": invoice,
            "member": invoice["member"] if invoice else None,
        })
    return result


@router.get("/attendance")
def composite_attendance(db: db_dependency, user: current_user_dependency):
    attendance = visible_attendance(db, user).all()
    members = _map_rows(db, Member, {record.member_id for record in attendance})
    return [{**_to_dict(record), "member": members.get(record.member_id)} for record in attendance]


@router.get("/classes")
def composite_classes(db: db_dependency, user: current_user_dependency):
    classes = get_all_classes(db, user)
    trainers = db.query(User).filter(User.id.in_({gym_class.trainer_id for gym_class in classes}))
    trainer_map = {
        trainer.id: (
            User_Response.model_validate(trainer).model_dump() if user.role == "admin"
            else {"id": trainer.id, "full_name": trainer.full_name}
        )
        for trainer in trainers
    }
    return [{**_to_dict(gym_class), "trainer": trainer_map.get(gym_class.trainer_id)} for gym_class in classes]


@router.get("/members")
def composite_members(db: db_dependency, user: current_user_dependency):
    members = get_all_members(db, user)
    users = db.query(User).filter(User.id.in_({member.user_id for member in members}))
    user_map = {row.id: User_Response.model_validate(row).model_dump() for row in users}
    plans = _map_rows(db, MembershipPlan, {member.membership_plan_id for member in members if member.membership_plan_id})
    return [
        {
            **_to_dict(member),
            "user": user_map.get(member.user_id),
            "membership_plan": plans.get(member.membership_plan_id),
        }
        for member in members
    ]


@router.get("/slots")
def composite_slots(db: db_dependency, user: current_user_dependency):
    slots = get_all_slots(db, user)
    classes = _map_rows(db, GymClass, {slot.class_id for slot in slots})
    return [{**_to_dict(slot), "class": classes.get(slot.class_id)} for slot in slots]
