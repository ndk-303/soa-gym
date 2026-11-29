from typing import Literal, Optional
from pydantic import BaseModel, ConfigDict, Field


class User_Response(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    email: str
    full_name: str | None
    role: str
    is_active: bool


UserRole = Literal["admin", "trainer", "member", "user"]


class User_Request(BaseModel):
    email: str = Field(min_length=5, max_length=100)
    full_name: Optional[str] = Field(default="", max_length=100)
    role: UserRole = "user"
    password: Optional[str] = Field(default=None, max_length=50)
    is_active: bool = True


class User_Role_Update(BaseModel):
    role: UserRole
    full_name: Optional[str] = None


class Login_Request(BaseModel):
    email: str
    password: str


class MembershipPlan_Request(BaseModel):
    name: str = Field(min_length=3, max_length=100)
    duration_days: int = Field(gt=0, lt=366)
    price: float = Field(ge=0.01, lt=100000000)
    is_active: bool = True


class Member_Request(BaseModel):
    user_id: int = Field(gt=0)
    full_name: str = Field(min_length=3, max_length=100)
    email: str = Field(min_length=5, max_length=100)
    status: str = Field(default="active", min_length=4, max_length=20)
    membership_plan_id: Optional[int] = Field(default=None, gt=0)


class GymClass_Request(BaseModel):
    name: str = Field(min_length=3, max_length=100)
    category: str = Field(min_length=3, max_length=50)
    trainer_id: int = Field(gt=0)
    is_active: bool = True


class ClassSlot_Request(BaseModel):
    class_id: int = Field(gt=0)
    start_time: str = Field(min_length=10, max_length=30)
    max_capacity: int = Field(gt=0, lt=101)
    current_bookings: int = Field(default=0, ge=0)
    is_cancelled: bool = False


class Booking_Request(BaseModel):
    member_id: int = Field(gt=0)
    slot_id: int = Field(gt=0)
    status: Literal["confirmed", "cancelled", "waitlist", "waitlisted"] = "confirmed"
    waitlist_position: Optional[int] = Field(default=None, ge=1)


class Invoice_Request(BaseModel):
    member_id: int = Field(gt=0)
    amount: float = Field(ge=0.01, lt=100000000)
    amount_paid: float = Field(default=0.0, ge=0, lt=100000000)
    status: Literal["pending", "partially_paid", "paid", "cancelled"] = "pending"


class Payment_Request(BaseModel):
    invoice_id: int = Field(gt=0)
    amount: float = Field(ge=0.01, lt=100000000)
    payment_method: str = Field(min_length=3, max_length=30)
    notes: Optional[str] = Field(default="", max_length=255)


class Vnpay_Create_Request(BaseModel):
    invoice_id: int = Field(gt=0)


class Enrollment_Request(BaseModel):
    plan_id: int = Field(gt=0)


class Attendance_Request(BaseModel):
    member_id: int = Field(gt=0)
    status: Literal["checked_in", "checked_out"] = "checked_in"
    check_in_time: str = Field(min_length=10, max_length=30)
    check_out_time: Optional[str] = None
    notes: Optional[str] = Field(default="", max_length=255)
