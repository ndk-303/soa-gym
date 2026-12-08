from fastapi import APIRouter, Depends, HTTPException

from auth import attendance_members, current_user_dependency, require_admin, verify_jwt_token, visible_attendance
from database import commit_or_raise, db_dependency
from models import AttendanceRecord, Member, MembershipPlan
from schemas import Attendance_Request

router = APIRouter(tags=["Attendance"], dependencies=[Depends(verify_jwt_token)])


def _apply_attendance(db, record, request, user):
    member = db.get(Member, request.member_id)
    if member is None:
        raise HTTPException(status_code=404, detail="Member not found")
    if user.role != "admin":
        allowed = attendance_members(db, user).subquery()
        if db.query(allowed).filter(allowed.c[0] == member.id).first() is None:
            raise HTTPException(status_code=403, detail="Attendance belongs to another member")
        if record.id is not None and record.member_id != member.id:
            raise HTTPException(status_code=403, detail="Cannot reassign attendance")
        if user.role != "trainer":
            if record.id is None and request.status != "checked_in":
                raise HTTPException(status_code=400, detail="Start the attendance session before checking out")
            if record.id is not None and (
                record.status != "checked_in" or request.status != "checked_out" or
                request.check_in_time != record.check_in_time
            ):
                raise HTTPException(status_code=400, detail="Only an open attendance session can be checked out")

    if request.status == "checked_in":
        plan = db.get(MembershipPlan, member.membership_plan_id) if member.membership_plan_id else None
        if member.status != "active" or plan is None or not plan.is_active:
            raise HTTPException(status_code=403, detail="An active membership plan is required")
        duplicate = db.query(AttendanceRecord).filter(
            AttendanceRecord.member_id == member.id, AttendanceRecord.status == "checked_in",
        )
        if record.id is not None:
            duplicate = duplicate.filter(AttendanceRecord.id != record.id)
        if duplicate.first() is not None:
            raise HTTPException(status_code=409, detail="Member already has an open attendance session")

    for field, value in request.model_dump().items():
        setattr(record, field, value)
    db.add(record)
    commit_or_raise(db)
    db.refresh(record)
    return record


@router.get("/attendance")
@router.get("/attendances", include_in_schema=False)
def get_all_attendance(db: db_dependency, user: current_user_dependency):
    return visible_attendance(db, user).all()


@router.get("/attendance/{id}")
@router.get("/attendances/{id}", include_in_schema=False)
def get_attendance(db: db_dependency, id: int, user: current_user_dependency):
    record = visible_attendance(db, user).filter(AttendanceRecord.id == id).first()
    if record is None:
        raise HTTPException(status_code=404, detail="Attendance record not found")
    return record


@router.post("/attendance", status_code=201)
@router.post("/attendances", status_code=201, include_in_schema=False)
def create_attendance(db: db_dependency, attendance_request: Attendance_Request, user: current_user_dependency):
    return _apply_attendance(db, AttendanceRecord(), attendance_request, user)


@router.put("/attendance/{id}")
@router.put("/attendances/{id}", include_in_schema=False)
def update_attendance(db: db_dependency, id: int, attendance_request: Attendance_Request, user: current_user_dependency):
    record = get_attendance(db, id, user)
    return _apply_attendance(db, record, attendance_request, user)


@router.delete("/attendance/{id}", dependencies=[Depends(require_admin)])
@router.delete("/attendances/{id}", dependencies=[Depends(require_admin)], include_in_schema=False)
def delete_attendance(db: db_dependency, id: int, user: current_user_dependency):
    db.delete(get_attendance(db, id, user))
    commit_or_raise(db)
    return {"message": "Attendance deleted successfully"}
