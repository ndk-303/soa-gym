import threading
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from auth import current_user_dependency, require_admin, trainer_slots, verify_jwt_token
from database import commit_or_raise, db_dependency
from models import Booking, ClassSlot, GymClass, User
from routers.bookings import sync_slot_bookings
from schemas import ClassSlot_Request, GymClass_Request

router = APIRouter(dependencies=[Depends(verify_jwt_token)])
slot_lock = threading.RLock()


def _check_trainer_conflict(db: Session, gym_class: GymClass, start_time: str, exclude_slot_id: int | None = None):
    trainer_class_ids = [c.id for c in db.query(GymClass).filter(GymClass.trainer_id == gym_class.trainer_id).all()]
    if not trainer_class_ids:
        return
    query = db.query(ClassSlot).filter(
        ClassSlot.class_id.in_(trainer_class_ids),
        ClassSlot.start_time == start_time,
        ClassSlot.is_cancelled == False,
    )
    if exclude_slot_id is not None:
        query = query.filter(ClassSlot.id != exclude_slot_id)
    if query.first() is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Trainer already has an active slot scheduled at this time")


def _validate_trainer(db, trainer_id):
    trainer = db.get(User, trainer_id)
    if trainer is None or trainer.role != "trainer":
        raise HTTPException(status_code=400, detail="Trainer not found")


# ==================== Gym Classes ====================

@router.get("/gym-classes", tags=["Gym Classes"])
def get_all_classes(db: db_dependency, user: current_user_dependency):
    query = db.query(GymClass)
    if user.role == "trainer":
        query = query.filter(GymClass.trainer_id == user.id)
    return query.all()


@router.get("/gym-classes/{id}", tags=["Gym Classes"])
def get_class(db: db_dependency, id: int, user: current_user_dependency):
    gym_class = db.query(GymClass).filter(GymClass.id == id).first()
    if gym_class is None or (user.role == "trainer" and gym_class.trainer_id != user.id):
        raise HTTPException(status_code=404, detail="Gym Class not found")
    return gym_class


@router.post("/gym-classes", dependencies=[Depends(require_admin)], status_code=status.HTTP_201_CREATED, tags=["Gym Classes"])
def create_class(db: db_dependency, class_request: GymClass_Request):
    _validate_trainer(db, class_request.trainer_id)
    class_model = GymClass(**class_request.model_dump())
    db.add(class_model)
    commit_or_raise(db)
    db.refresh(class_model)
    return class_model


@router.put("/gym-classes/{id}", dependencies=[Depends(require_admin)], tags=["Gym Classes"])
def update_class(db: db_dependency, id: int, class_request: GymClass_Request):
    gym_class = db.query(GymClass).filter(GymClass.id == id).first()
    if gym_class is None:
        raise HTTPException(status_code=404, detail="Gym Class not found")
    _validate_trainer(db, class_request.trainer_id)
    gym_class.name = class_request.name
    gym_class.category = class_request.category
    gym_class.trainer_id = class_request.trainer_id
    gym_class.is_active = class_request.is_active
    db.add(gym_class)
    commit_or_raise(db)
    db.refresh(gym_class)
    return gym_class


@router.delete("/gym-classes/{id}", dependencies=[Depends(require_admin)], tags=["Gym Classes"])
def delete_class(db: db_dependency, id: int):
    gym_class = db.query(GymClass).filter(GymClass.id == id).first()
    if gym_class is None:
        raise HTTPException(status_code=404, detail="Gym Class not found")
    db.delete(gym_class)
    commit_or_raise(db)
    return {"message": "Gym Class deleted successfully"}


# ==================== Class Slots ====================

@router.get("/class-slots", tags=["Class Slots"])
def get_all_slots(db: db_dependency, user: current_user_dependency):
    query = db.query(ClassSlot)
    if user.role == "trainer":
        query = query.filter(ClassSlot.id.in_(trainer_slots(db, user)))
    return query.all()


@router.get("/class-slots/{id}", tags=["Class Slots"])
def get_slot(db: db_dependency, id: int, user: current_user_dependency):
    query = db.query(ClassSlot).filter(ClassSlot.id == id)
    if user.role == "trainer":
        query = query.filter(ClassSlot.id.in_(trainer_slots(db, user)))
    slot = query.first()
    if slot is None:
        raise HTTPException(status_code=404, detail="Class Slot not found")
    return slot


@router.post("/class-slots", dependencies=[Depends(require_admin)], status_code=status.HTTP_201_CREATED, tags=["Class Slots"])
def create_slot(db: db_dependency, slot_request: ClassSlot_Request):
    with slot_lock:
        gym_class = db.query(GymClass).filter(GymClass.id == slot_request.class_id).first()
        if gym_class is None:
            raise HTTPException(status_code=404, detail="Gym Class not found")
        if not slot_request.is_cancelled:
            _check_trainer_conflict(db, gym_class, slot_request.start_time)

        slot_model = ClassSlot(**slot_request.model_dump(exclude={"current_bookings"}))
        db.add(slot_model)
        commit_or_raise(db)
        db.refresh(slot_model)
        return slot_model


@router.put("/class-slots/{id}", dependencies=[Depends(require_admin)], tags=["Class Slots"])
def update_slot(db: db_dependency, id: int, slot_request: ClassSlot_Request):
    with slot_lock:
        slot = db.query(ClassSlot).filter(ClassSlot.id == id).first()
        if slot is None:
            raise HTTPException(status_code=404, detail="Class Slot not found")
        gym_class = db.query(GymClass).filter(GymClass.id == slot_request.class_id).first()
        if gym_class is None:
            raise HTTPException(status_code=404, detail="Gym Class not found")
        confirmed = db.query(Booking).filter(Booking.slot_id == id, Booking.status == "confirmed").count()
        if slot_request.max_capacity < confirmed:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="max_capacity cannot be less than current_bookings")
        if not slot_request.is_cancelled:
            _check_trainer_conflict(db, gym_class, slot_request.start_time, exclude_slot_id=id)

        promote = slot_request.max_capacity > slot.max_capacity or (slot.is_cancelled and not slot_request.is_cancelled)
        slot.class_id = slot_request.class_id
        slot.start_time = slot_request.start_time
        slot.max_capacity = slot_request.max_capacity
        slot.current_bookings = confirmed
        slot.is_cancelled = slot_request.is_cancelled
        db.add(slot)
        if promote:
            sync_slot_bookings(db, id, promote=True)
        commit_or_raise(db)
        db.refresh(slot)
        return slot


@router.delete("/class-slots/{id}", dependencies=[Depends(require_admin)], tags=["Class Slots"])
def delete_slot(db: db_dependency, id: int):
    with slot_lock:
        slot = db.query(ClassSlot).filter(ClassSlot.id == id).first()
        if slot is None:
            raise HTTPException(status_code=404, detail="Class Slot not found")
        db.delete(slot)
        commit_or_raise(db)
        return {"message": "Class Slot deleted successfully"}
