import threading
from fastapi import APIRouter, Depends, HTTPException, status

from auth import create_access_token, current_user_dependency, hash_password, require_admin, verify_jwt_token, verify_password
from database import commit_or_raise, db_dependency
from models import User
from schemas import Login_Request, User_Request, User_Response, User_Role_Update

public_router = APIRouter(tags=["Auth"])
router = APIRouter(prefix="/users", tags=["Users"], dependencies=[Depends(require_admin)])
auth_router = APIRouter(prefix="/auth", tags=["Auth"], dependencies=[Depends(verify_jwt_token)])

user_lock = threading.RLock()


@public_router.post("/users/login")
@public_router.post("/auth/login")
def login(login_req: Login_Request, db: db_dependency):
    user = db.query(User).filter(User.email == login_req.email).first()
    if not user or not verify_password(login_req.password, user.password):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password")
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Account is deactivated")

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


@auth_router.get("/me", response_model=User_Response)
def get_current_user_profile(user: current_user_dependency):
    return user


@router.get("", response_model=list[User_Response])
def get_all_users(db: db_dependency):
    return db.query(User).all()


@router.get("/{id}", response_model=User_Response)
def get_user(db: db_dependency, id: int):
    user = db.query(User).filter(User.id == id).first()
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    return user


@router.post("", status_code=status.HTTP_201_CREATED, response_model=User_Response)
def create_user(db: db_dependency, user_request: User_Request):
    if not user_request.password or len(user_request.password) < 6:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Password must be at least 6 characters long.")
    with user_lock:
        if db.query(User).filter(User.email == user_request.email).first() is not None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email already exists")

        user_data = user_request.model_dump()
        user_data["password"] = hash_password(user_data["password"])
        if not user_data.get("full_name"):
            user_data["full_name"] = user_data["email"].split("@")[0]
        user_model = User(**user_data)
        db.add(user_model)
        commit_or_raise(db, "Email already exists")
        db.refresh(user_model)
        return user_model


@router.put("/{id}", response_model=User_Response)
def update_user(db: db_dependency, id: int, user_request: User_Request):
    with user_lock:
        user = db.query(User).filter(User.id == id).first()
        if user is None:
            raise HTTPException(status_code=404, detail="User not found")
        if user_request.email and user_request.email != user.email:
            if db.query(User).filter(User.email == user_request.email, User.id != id).first() is not None:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email already exists")
            user.email = user_request.email
        if user_request.full_name is not None:
            user.full_name = user_request.full_name
        if user_request.role:
            user.role = user_request.role
        if user_request.password and user_request.password.strip():
            user.password = hash_password(user_request.password)
        if user_request.is_active is not None:
            user.is_active = user_request.is_active
        db.add(user)
        commit_or_raise(db, "Email already exists")
        db.refresh(user)
        return user


@router.patch("/{id}/role")
def update_user_role(db: db_dependency, id: int, role_update: User_Role_Update):
    with user_lock:
        user = db.query(User).filter(User.id == id).first()
        if user is None:
            raise HTTPException(status_code=404, detail="User not found")
        user.role = role_update.role
        if role_update.full_name is not None and role_update.full_name.strip():
            user.full_name = role_update.full_name.strip()
        db.add(user)
        commit_or_raise(db)
        db.refresh(user)

    return {
        "message": "User role updated successfully",
        "user": User_Response.model_validate(user),
    }


@router.delete("/{id}")
def delete_user(db: db_dependency, id: int):
    with user_lock:
        user = db.query(User).filter(User.id == id).first()
        if user is None:
            raise HTTPException(status_code=404, detail="User not found")
        db.delete(user)
        commit_or_raise(db)
        return {"message": "User deleted successfully"}
