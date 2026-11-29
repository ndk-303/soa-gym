from datetime import datetime, timedelta, timezone
from typing import Annotated
import jwt
from fastapi import Depends, HTTPException, Security, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pwdlib import PasswordHash
from pwdlib.exceptions import UnknownHashError

from config import settings
from database import db_dependency
from models import AttendanceRecord, Booking, ClassSlot, GymClass, Member, User

pwd_context = PasswordHash.recommended()
security_scheme = HTTPBearer(auto_error=False)


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    try:
        return pwd_context.verify(plain_password, hashed_password)
    except (UnknownHashError, ValueError, TypeError):
        return False


def create_access_token(user: User) -> str:
    expire = datetime.now(timezone.utc) + timedelta(hours=settings.ACCESS_TOKEN_EXPIRE_HOURS)
    payload = {
        "sub": str(user.id),
        "email": user.email,
        "full_name": user.full_name or "",
        "role": user.role,
        "exp": expire,
    }
    return jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def decode_jwt_token(token: str) -> dict:
    try:
        return jwt.decode(token, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM], options={"require": ["sub", "exp"]})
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


def verify_jwt_token(
    db: db_dependency,
    credentials: HTTPAuthorizationCredentials | None = Security(security_scheme),
) -> User:
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Yêu cầu xác thực: Vui lòng cung cấp Bearer token trong header Authorization.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    claims = decode_jwt_token(credentials.credentials)
    try:
        user_id = int(claims["sub"])
    except (ValueError, TypeError):
        raise HTTPException(status_code=401, detail="Invalid token subject")
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise HTTPException(status_code=401, detail="Account is unavailable")
    return user


current_user_dependency = Annotated[User, Depends(verify_jwt_token)]


def require_admin(user: current_user_dependency) -> None:
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Administrator access required")


def own_members(db, user: User):
    return db.query(Member.id).filter(Member.user_id == user.id)


def trainer_slots(db, user: User):
    return db.query(ClassSlot.id).join(GymClass, ClassSlot.class_id == GymClass.id).filter(GymClass.trainer_id == user.id)


def visible_bookings(db, user: User):
    query = db.query(Booking)
    if user.role == "admin":
        return query
    if user.role == "trainer":
        return query.filter(Booking.slot_id.in_(trainer_slots(db, user)))
    return query.filter(Booking.member_id.in_(own_members(db, user)))


def attendance_members(db, user: User):
    if user.role == "trainer":
        return visible_bookings(db, user).with_entities(Booking.member_id).filter(Booking.status == "confirmed")
    return own_members(db, user)


def visible_attendance(db, user: User):
    query = db.query(AttendanceRecord)
    if user.role == "admin":
        return query
    return query.filter(AttendanceRecord.member_id.in_(attendance_members(db, user)))
