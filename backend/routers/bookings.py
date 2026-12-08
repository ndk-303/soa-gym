from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func

from auth import current_user_dependency, own_members, require_admin, verify_jwt_token, visible_bookings
from database import commit_or_raise, db_dependency
from models import Booking, ClassSlot, Member
from schemas import Booking_Request

router = APIRouter(prefix="/bookings", tags=["Bookings"], dependencies=[Depends(verify_jwt_token)])


def _confirmed_count(db, slot_id: int) -> int:
    return db.query(func.count(Booking.id)).filter(Booking.slot_id == slot_id, Booking.status == "confirmed").scalar()


def sync_slot_bookings(db, slot_id: int, *, promote: bool = False, exclude_id: int | None = None):
    slot = db.get(ClassSlot, slot_id)
    if slot is None:
        return
    db.flush()
    count = _confirmed_count(db, slot_id)
    if promote and not slot.is_cancelled and count < slot.max_capacity:
        waitlist = db.query(Booking).join(Member, Booking.member_id == Member.id).filter(
            Booking.slot_id == slot_id, Booking.status.in_(("waitlist", "waitlisted")), Member.status == "active",
        )
        if exclude_id is not None:
            waitlist = waitlist.filter(Booking.id != exclude_id)
        waiting = waitlist.order_by(Booking.waitlist_position.asc().nulls_last(), Booking.id.asc())
        for next_booking in waiting.limit(slot.max_capacity - count):
            next_booking.status = "confirmed"
            next_booking.waitlist_position = None
            count += 1
    slot.current_bookings = count


def _apply_booking(db, booking, request):
    old_slot_id, old_status = booking.slot_id, booking.status
    slot = db.get(ClassSlot, request.slot_id)
    member = db.get(Member, request.member_id)
    if slot is None or member is None:
        raise HTTPException(status_code=404, detail="Member or class slot not found")

    next_status = request.status
    position = None
    if next_status != "cancelled":
        if member.status != "active" or slot.is_cancelled:
            raise HTTPException(status_code=400, detail="Member or class slot is inactive")
        duplicate = db.query(Booking).filter(
            Booking.member_id == member.id, Booking.slot_id == slot.id, Booking.status != "cancelled",
        )
        if booking.id is not None:
            duplicate = duplicate.filter(Booking.id != booking.id)
        if duplicate.first() is not None:
            raise HTTPException(status_code=409, detail="Member already has a booking for this slot")

        already_confirmed = old_status == "confirmed" and old_slot_id == slot.id
        if next_status == "confirmed" and not already_confirmed and _confirmed_count(db, slot.id) >= slot.max_capacity:
            next_status = "waitlisted"
        if next_status in {"waitlist", "waitlisted"}:
            next_status = "waitlisted"
            if old_slot_id == slot.id and old_status in {"waitlist", "waitlisted"}:
                position = booking.waitlist_position
            if position is None:
                last = db.query(func.max(Booking.waitlist_position)).filter(
                    Booking.slot_id == slot.id, Booking.status.in_(("waitlist", "waitlisted")),
                ).scalar()
                position = (last or 0) + 1

    booking.member_id = member.id
    booking.slot_id = slot.id
    booking.status = next_status
    booking.waitlist_position = position
    db.add(booking)
    released = old_status == "confirmed" and (old_slot_id != slot.id or next_status != "confirmed")
    if released:
        sync_slot_bookings(db, old_slot_id, promote=True, exclude_id=booking.id)
    if not released or old_slot_id != slot.id:
        sync_slot_bookings(db, slot.id)
    commit_or_raise(db)
    db.refresh(booking)
    return booking


@router.get("")
def get_all_bookings(db: db_dependency, user: current_user_dependency):
    return visible_bookings(db, user).all()


@router.get("/{id}")
def get_booking(db: db_dependency, id: int, user: current_user_dependency):
    booking = visible_bookings(db, user).filter(Booking.id == id).first()
    if booking is None:
        raise HTTPException(status_code=404, detail="Booking not found")
    return booking


@router.post("", status_code=201)
def create_booking(db: db_dependency, booking_request: Booking_Request, user: current_user_dependency):
    if user.role != "admin":
        if user.role not in {"member", "user"} or own_members(db, user).filter(Member.id == booking_request.member_id).first() is None:
            raise HTTPException(status_code=403, detail="Cannot book for another member")
        booking_request = booking_request.model_copy(update={"status": "confirmed"})
    return _apply_booking(db, Booking(), booking_request)


@router.put("/{id}", dependencies=[Depends(require_admin)])
def update_booking(db: db_dependency, id: int, booking_request: Booking_Request):
    booking = db.get(Booking, id)
    if booking is None:
        raise HTTPException(status_code=404, detail="Booking not found")
    return _apply_booking(db, booking, booking_request)


@router.delete("/{id}")
def delete_booking(db: db_dependency, id: int, user: current_user_dependency):
    if user.role == "trainer":
        raise HTTPException(status_code=403, detail="Members manage their own bookings")
    booking = visible_bookings(db, user).filter(Booking.id == id).first()
    if booking is None:
        raise HTTPException(status_code=404, detail="Booking not found")
    slot_id, was_confirmed = booking.slot_id, booking.status == "confirmed"
    db.delete(booking)
    sync_slot_bookings(db, slot_id, promote=was_confirmed)
    commit_or_raise(db)
    return {"message": "Booking deleted successfully"}
