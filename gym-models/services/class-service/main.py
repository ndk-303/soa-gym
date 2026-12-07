import sys
import os
import threading
from typing import Annotated
from fastapi import FastAPI, HTTPException, Depends
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette import status
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError
from fastapi.middleware.cors import CORSMiddleware
from prometheus_client import Counter
from prometheus_fastapi_instrumentator import Instrumentator, metrics

current_dir = os.path.dirname(os.path.abspath(__file__))
if current_dir not in sys.path:
    sys.path.insert(0, current_dir)

import models
from models import GymClass, ClassSlot
from schemas import GymClass_Request, ClassSlot_Request
from database import engine, SessionLocal, get_db
from config import settings

app = FastAPI(title="Class Service - Gym SOA", version="1.0.0")

@app.exception_handler(StarletteHTTPException)
async def http_error_handler(request, exc):
    detail = exc.detail
    if isinstance(detail, str):
        detail = {
            "Not Found": "Không tìm thấy tài nguyên.",
            "Method Not Allowed": "Phương thức không được hỗ trợ.",
        }.get(detail, detail)
    return JSONResponse(status_code=exc.status_code, content={"detail": detail}, headers=exc.headers)


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request, exc):
    return JSONResponse(status_code=422, content={"detail": [
        {"loc": list(error["loc"]), "msg": "Dữ liệu không hợp lệ.", "type": error["type"]}
        for error in exc.errors()
    ]})


@app.exception_handler(Exception)
async def unexpected_error_handler(request, exc):
    return JSONResponse(status_code=500, content={
        "detail": "Không thể xử lý yêu cầu. Vui lòng thử lại sau."
    })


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

db_dependency = Annotated[Session, Depends(get_db)]

# Concurrency lock to serialize capacity updates and prevent overbooking
slot_lock = threading.RLock()


def _commit_with_rollback(db: Session):
    """Commit transaction safely, rolling back on SQLAlchemyError."""
    try:
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Không thể xử lý yêu cầu. Vui lòng thử lại sau.",
        )


def _check_trainer_conflict(db: Session, gym_class: GymClass, start_time: str, exclude_slot_id: int = None):
    """Ensure the same trainer does not teach two active slots at the exact same start_time (CB-03)."""
    trainer_class_ids = [
        c.id for c in db.query(GymClass).filter(GymClass.trainer_id == gym_class.trainer_id).all()
    ]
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
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Huấn luyện viên đã có lịch dạy vào thời gian này.",
        )


@app.on_event("startup")
def startup_populate_data():
    db = SessionLocal()
    try:
        if db.query(GymClass).count() == 0:
            db.add_all([
                GymClass(name="Yoga Binh Minh", category="Yoga", trainer_id=2, is_active=True),
                GymClass(name="Boxing Doi Khang", category="Boxing", trainer_id=2, is_active=True),
            ])
            db.commit()

        if db.query(ClassSlot).count() == 0:
            db.add_all([
                ClassSlot(class_id=1, start_time="2026-10-19 06:00:00", max_capacity=15, current_bookings=1, is_cancelled=False),
            ])
            db.commit()
    finally:
        db.close()


@app.get("/health")
async def health():
    return {"status": "UP", "service": "class-service"}


# ==================== Gym Classes Endpoints ====================

@app.get("/gym-classes")
async def get_all_classes(db: db_dependency):
    return db.query(GymClass).all()


@app.get("/gym-classes/{id}")
async def get_class(db: db_dependency, id: int):
    gym_class = db.query(GymClass).filter(GymClass.id == id).first()
    if gym_class is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy lớp học.")
    return gym_class


@app.post("/gym-classes", status_code=status.HTTP_201_CREATED)
def create_class(db: db_dependency, class_request: GymClass_Request):
    class_model = GymClass(**class_request.dict())
    db.add(class_model)
    _commit_with_rollback(db)
    db.refresh(class_model)
    return class_model


@app.put("/gym-classes/{id}")
def update_class(db: db_dependency, id: int, class_request: GymClass_Request):
    gym_class = db.query(GymClass).filter(GymClass.id == id).first()
    if gym_class is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy lớp học.")
    gym_class.name = class_request.name
    gym_class.category = class_request.category
    gym_class.trainer_id = class_request.trainer_id
    gym_class.is_active = class_request.is_active
    db.add(gym_class)
    _commit_with_rollback(db)
    db.refresh(gym_class)
    return gym_class


@app.delete("/gym-classes/{id}")
def delete_class(db: db_dependency, id: int):
    gym_class = db.query(GymClass).filter(GymClass.id == id).first()
    if gym_class is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy lớp học.")
    db.delete(gym_class)
    _commit_with_rollback(db)
    return {"message": "Gym Class deleted successfully"}


# ==================== Class Slots Endpoints ====================

@app.get("/class-slots")
async def get_all_slots(db: db_dependency):
    return db.query(ClassSlot).all()


@app.get("/class-slots/{id}")
async def get_slot(db: db_dependency, id: int):
    slot = db.query(ClassSlot).filter(ClassSlot.id == id).first()
    if slot is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy buổi tập.")
    return slot


@app.post("/class-slots", status_code=status.HTTP_201_CREATED)
def create_slot(db: db_dependency, slot_request: ClassSlot_Request):
    with slot_lock:
        gym_class = db.query(GymClass).filter(GymClass.id == slot_request.class_id).first()
        if gym_class is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy lớp học.")
        if slot_request.current_bookings > slot_request.max_capacity:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Số lượt đặt không được vượt quá sức chứa.",
            )
        if not slot_request.is_cancelled:
            _check_trainer_conflict(db, gym_class, slot_request.start_time)

        slot_model = ClassSlot(**slot_request.dict())
        db.add(slot_model)
        _commit_with_rollback(db)
        db.refresh(slot_model)
        return slot_model


@app.put("/class-slots/{id}")
def update_slot(db: db_dependency, id: int, slot_request: ClassSlot_Request):
    with slot_lock:
        slot = db.query(ClassSlot).filter(ClassSlot.id == id).first()
        if slot is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy buổi tập.")
        gym_class = db.query(GymClass).filter(GymClass.id == slot_request.class_id).first()
        if gym_class is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy lớp học.")
        if slot_request.max_capacity < slot_request.current_bookings:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Sức chứa không được nhỏ hơn số lượt đặt.",
            )
        if not slot_request.is_cancelled:
            _check_trainer_conflict(db, gym_class, slot_request.start_time, exclude_slot_id=id)

        slot.class_id = slot_request.class_id
        slot.start_time = slot_request.start_time
        slot.max_capacity = slot_request.max_capacity
        slot.current_bookings = slot_request.current_bookings
        slot.is_cancelled = slot_request.is_cancelled
        db.add(slot)
        _commit_with_rollback(db)
        db.refresh(slot)
        return slot


@app.delete("/class-slots/{id}")
def delete_slot(db: db_dependency, id: int):
    with slot_lock:
        slot = db.query(ClassSlot).filter(ClassSlot.id == id).first()
        if slot is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy buổi tập.")
        db.delete(slot)
        _commit_with_rollback(db)
        return {"message": "Class Slot deleted successfully"}


# ==================== Internal Booking Capacity Endpoints (Concurrency-Safe) ====================

def _increment_slot_bookings_tx(db: Session, id: int):
    with slot_lock:
        slot = db.query(ClassSlot).filter(ClassSlot.id == id).first()
        if slot is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy buổi tập.")
        if slot.is_cancelled:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Không thể đặt buổi tập đã hủy.",
            )
        current = slot.current_bookings or 0
        if current >= slot.max_capacity:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Buổi tập đã hết chỗ.",
            )
        slot.current_bookings = current + 1
        db.add(slot)
        _commit_with_rollback(db)
        db.refresh(slot)
        return slot


def _decrement_slot_bookings_tx(db: Session, id: int):
    with slot_lock:
        slot = db.query(ClassSlot).filter(ClassSlot.id == id).first()
        if slot is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy buổi tập.")
        slot.current_bookings = max(0, (slot.current_bookings or 0) - 1)
        db.add(slot)
        _commit_with_rollback(db)
        db.refresh(slot)
        return slot


@app.patch("/class-slots/{id}/increment-bookings")
@app.post("/class-slots/{id}/increment-bookings")
def increment_slot_bookings(db: db_dependency, id: int):
    return _increment_slot_bookings_tx(db, id)


@app.patch("/class-slots/{id}/decrement-bookings")
@app.post("/class-slots/{id}/decrement-bookings")
def decrement_slot_bookings(db: db_dependency, id: int):
    return _decrement_slot_bookings_tx(db, id)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host=settings.HOST, port=settings.service_port, reload=settings.ENVIRONMENT == "development")
