from sqlalchemy import Boolean, Column, Float, ForeignKey, Index, Integer, String, text
from database import Base


class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True, index=True)
    email = Column(String, unique=True, index=True)
    full_name = Column(String, default="")
    role = Column(String)
    password = Column(String)
    is_active = Column(Boolean, default=True)


class MembershipPlan(Base):
    __tablename__ = "membership_plans"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String)
    duration_days = Column(Integer)
    price = Column(Float)
    is_active = Column(Boolean, default=True)


class Member(Base):
    __tablename__ = "members"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), unique=True, index=True, nullable=False)
    full_name = Column(String)
    email = Column(String, unique=True, index=True)
    status = Column(String, default="active")
    membership_plan_id = Column(Integer, ForeignKey("membership_plans.id", ondelete="RESTRICT"), nullable=True)


class GymClass(Base):
    __tablename__ = "gym_classes"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String)
    category = Column(String)
    trainer_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    is_active = Column(Boolean, default=True)


class ClassSlot(Base):
    __tablename__ = "class_slots"
    id = Column(Integer, primary_key=True, index=True)
    class_id = Column(Integer, ForeignKey("gym_classes.id", ondelete="RESTRICT"), nullable=False)
    start_time = Column(String)
    max_capacity = Column(Integer, default=20)
    current_bookings = Column(Integer, default=0)
    is_cancelled = Column(Boolean, default=False)


class Booking(Base):
    __tablename__ = "bookings"
    __table_args__ = (
        Index(
            "uq_booking_active_member_slot", "member_id", "slot_id", unique=True,
            sqlite_where=text("status != 'cancelled'"),
            postgresql_where=text("status != 'cancelled'"),
        ),
    )
    id = Column(Integer, primary_key=True, index=True)
    member_id = Column(Integer, ForeignKey("members.id", ondelete="RESTRICT"), nullable=False)
    slot_id = Column(Integer, ForeignKey("class_slots.id", ondelete="RESTRICT"), nullable=False)
    status = Column(String, default="confirmed")
    waitlist_position = Column(Integer, nullable=True)


class Invoice(Base):
    __tablename__ = "invoices"
    id = Column(Integer, primary_key=True, index=True)
    member_id = Column(Integer, ForeignKey("members.id", ondelete="RESTRICT"), nullable=False)
    amount = Column(Float)
    amount_paid = Column(Float, default=0.0)
    status = Column(String, default="pending")


class Payment(Base):
    __tablename__ = "payments"
    id = Column(Integer, primary_key=True, index=True)
    invoice_id = Column(Integer, ForeignKey("invoices.id", ondelete="RESTRICT"), nullable=False)
    amount = Column(Float)
    payment_method = Column(String, default="cash")
    transaction_ref = Column(String, nullable=True, unique=True)
    notes = Column(String, default="")


class AttendanceRecord(Base):
    __tablename__ = "attendance_records"
    __table_args__ = (
        Index(
            "uq_attendance_open_member", "member_id", unique=True,
            sqlite_where=text("status = 'checked_in'"),
            postgresql_where=text("status = 'checked_in'"),
        ),
    )
    id = Column(Integer, primary_key=True, index=True)
    member_id = Column(Integer, ForeignKey("members.id", ondelete="RESTRICT"), nullable=False)
    status = Column(String, default="checked_in")
    check_in_time = Column(String)
    check_out_time = Column(String, nullable=True)
    notes = Column(String, default="")


class MembershipEnrollment(Base):
    __tablename__ = "membership_enrollments"
    invoice_id = Column(Integer, ForeignKey("invoices.id", ondelete="CASCADE"), primary_key=True)
    plan_id = Column(Integer, ForeignKey("membership_plans.id", ondelete="RESTRICT"), nullable=False)
    activated = Column(Boolean, nullable=False, default=False)


class VnpayAttempt(Base):
    __tablename__ = "vnpay_attempts"
    reference = Column(String, primary_key=True)
    invoice_id = Column(Integer, ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False)
    amount_minor = Column(Integer, nullable=False)
    created_at = Column(Integer, nullable=False)
    result = Column(String, nullable=True)
