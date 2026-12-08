import sys
import os
import threading
from typing import Annotated
from fastapi import FastAPI, HTTPException, Depends
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette import status
from sqlalchemy import text
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from fastapi.middleware.cors import CORSMiddleware
from prometheus_client import Counter
from prometheus_fastapi_instrumentator import Instrumentator, metrics

# Ensure local imports work when run as script or module
current_dir = os.path.dirname(os.path.abspath(__file__))
if current_dir not in sys.path:
    sys.path.insert(0, current_dir)

from datetime import datetime, timedelta, timezone
import jwt
from pwdlib import PasswordHash
import models
from models import User
from schemas import User_Request, Login_Request, Register_Request, User_Role_Update
from database import engine, SessionLocal, get_db
from config import settings

SECRET_KEY = settings.JWT_SECRET_KEY
ALGORITHM = settings.JWT_ALGORITHM
ACCESS_TOKEN_EXPIRE_HOURS = settings.ACCESS_TOKEN_EXPIRE_HOURS

pwd_context = PasswordHash.recommended()

def hash_password(password: str) -> str:
    return pwd_context.hash(password)

def verify_password(plain_password: str, hashed_password: str) -> bool:
    try:
        return pwd_context.verify(plain_password, hashed_password)
    except Exception:
        return plain_password == hashed_password

def create_access_token(user: User) -> str:
    expire = datetime.now(timezone.utc) + timedelta(hours=ACCESS_TOKEN_EXPIRE_HOURS)
    payload = {
        "sub": str(user.id),
        "email": user.email,
        "full_name": user.full_name or "",
        "role": user.role,
        "exp": expire,
    }
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)

app = FastAPI(title="User Service - Gym SOA", version="1.0.0")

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

# Auto-migrate missing full_name column on legacy SQLite databases
with engine.begin() as conn:
    cols = [row[1] for row in conn.execute(text("PRAGMA table_info(users)")).fetchall()]
    if "full_name" not in cols:
        conn.execute(text("ALTER TABLE users ADD COLUMN full_name VARCHAR DEFAULT ''"))

db_dependency = Annotated[Session, Depends(get_db)]

# Concurrency lock for user account mutations
user_lock = threading.RLock()


@app.on_event("startup")
def startup_populate_data():
    db = SessionLocal()
    try:
        users = db.query(User).all()
        if len(users) == 0:
            db.add_all([
                User(email="admin@gym.com", full_name="Admin Quản Trị", role="admin", password=hash_password("password123"), is_active=True),
                User(email="trainer.nam@gym.com", full_name="HLV Nguyễn Văn Nam", role="trainer", password=hash_password("password123"), is_active=True),
                User(email="member.an@gym.com", full_name="Nguyễn Văn An", role="member", password=hash_password("password123"), is_active=True),
            ])
            db.commit()
        else:
            default_names = {
                "admin@gym.com": "Admin Quản Trị",
                "trainer.nam@gym.com": "HLV Nguyễn Văn Nam",
                "member.an@gym.com": "Nguyễn Văn An",
            }
            updated = False
            for u in users:
                if not u.password.startswith("$argon2"):
                    u.password = hash_password(u.password)
                    updated = True
                if not u.full_name:
                    u.full_name = default_names.get(u.email, u.email.split("@")[0])
                    updated = True
            if updated:
                db.commit()
    finally:
        db.close()


@app.get("/health")
async def health():
    return {"status": "UP", "service": "user-service"}


@app.get("/users")
async def get_all_users(db: db_dependency):
    return db.query(User).all()


def _auth_response(user: User) -> dict:
    return {
        "access_token": create_access_token(user),
        "token_type": "bearer",
        "user": {
            "id": user.id,
            "email": user.email,
            "full_name": user.full_name or "",
            "role": user.role,
            "is_active": user.is_active,
        },
    }


def _create_user_record(db: Session, email: str, full_name: str, role: str, password: str, is_active: bool = True) -> User:
    clean_email = email.strip()
    if not password or len(password) < 6:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Mật khẩu phải có ít nhất 6 ký tự.",
        )
    with user_lock:
        existing = db.query(User).filter(User.email == clean_email).first()
        if existing is not None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email đã tồn tại.")

        user_model = User(
            email=clean_email,
            full_name=full_name.strip() if full_name and full_name.strip() else clean_email.split("@")[0],
            role=role,
            password=hash_password(password),
            is_active=is_active,
        )
        db.add(user_model)
        _commit_with_rollback(db, "Email đã tồn tại.")
        db.refresh(user_model)
        return user_model


@app.post("/users/login")
async def login(login_req: Login_Request, db: db_dependency):
    user = db.query(User).filter(User.email == login_req.email).first()
    if not user or not verify_password(login_req.password, user.password):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Email hoặc mật khẩu không đúng.")
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Tài khoản đã bị vô hiệu hóa.")

    return _auth_response(user)


@app.post("/users/register", status_code=status.HTTP_201_CREATED)
def register(register_req: Register_Request, db: db_dependency):
    # Public self-registration always pins role to 'user' regardless of caller input.
    user = _create_user_record(
        db=db,
        email=register_req.email,
        full_name=register_req.full_name,
        role="user",
        password=register_req.password,
        is_active=True,
    )
    return _auth_response(user)

@app.get("/users/{id}")
async def get_user(db: db_dependency, id: int):
    user = db.query(User).filter(User.id == id).first()
    if user is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy người dùng.")
    return user


def _commit_with_rollback(db: Session, conflict_detail: str = "Email đã tồn tại."):
    """Commit the current DB transaction, mapping integrity/SQL errors to HTTP errors."""
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=conflict_detail)
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Không thể xử lý yêu cầu. Vui lòng thử lại sau.",
        )


@app.post("/users", status_code=status.HTTP_201_CREATED)
def create_user(db: db_dependency, user_request: User_Request):
    return _create_user_record(
        db=db,
        email=user_request.email,
        full_name=user_request.full_name or "",
        role=user_request.role,
        password=user_request.password or "",
        is_active=user_request.is_active,
    )


@app.put("/users/{id}")
def update_user(db: db_dependency, id: int, user_request: User_Request):
    with user_lock:
        user = db.query(User).filter(User.id == id).first()
        if user is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy người dùng.")
        if user_request.email and user_request.email != user.email:
            duplicate = (
                db.query(User)
                .filter(User.email == user_request.email, User.id != id)
                .first()
            )
            if duplicate is not None:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email đã tồn tại.")
            user.email = user_request.email
        if user_request.full_name is not None:
            user.full_name = user_request.full_name
        if user_request.role:
            user.role = user_request.role
        if user_request.password and user_request.password.strip():
            if not user_request.password.startswith("$argon2"):
                user.password = hash_password(user_request.password)
            else:
                user.password = user_request.password
        if user_request.is_active is not None:
            user.is_active = user_request.is_active
        db.add(user)
        _commit_with_rollback(db, "Email đã tồn tại.")
        db.refresh(user)
        return user


@app.patch("/users/{id}/role")
def update_user_role(db: db_dependency, id: int, role_update: User_Role_Update):
    valid_roles = ["admin", "trainer", "member", "user"]
    if role_update.role not in valid_roles:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Vai trò không hợp lệ. Các vai trò được phép: admin, trainer, member, user.",
        )

    with user_lock:
        user = db.query(User).filter(User.id == id).first()
        if user is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy người dùng.")

        user.role = role_update.role
        if role_update.full_name is not None and role_update.full_name.strip():
            user.full_name = role_update.full_name.strip()
        db.add(user)
        _commit_with_rollback(db)
        db.refresh(user)

    new_token = create_access_token(user)
    return {
        "message": "User role updated successfully",
        "user": {
            "id": user.id,
            "email": user.email,
            "full_name": user.full_name or "",
            "role": user.role,
            "is_active": user.is_active,
        },
        "access_token": new_token,
        "token_type": "bearer",
    }


@app.delete("/users/{id}")
def delete_user(db: db_dependency, id: int):
    with user_lock:
        user = db.query(User).filter(User.id == id).first()
        if user is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy người dùng.")
        db.delete(user)
        _commit_with_rollback(db)
        return {"message": "User deleted successfully"}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host=settings.HOST, port=settings.service_port, reload=settings.ENVIRONMENT == "development")
