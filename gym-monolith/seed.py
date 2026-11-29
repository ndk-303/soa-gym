from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from auth import hash_password
from config import settings
from database import SessionLocal, engine
from models import AttendanceRecord, Booking, ClassSlot, GymClass, Invoice, Member, MembershipPlan, Payment, User

DEMO_ADMIN_EMAIL = "admin@monolith.test"
DEMO_TRAINER_EMAIL = "trainer@monolith.test"
DEMO_MEMBER_EMAIL = "member@monolith.test"
DEMO_PASSWORD = "gym-demo-2026"


def _seed_demo(db: Session) -> None:
    admin = User(email=DEMO_ADMIN_EMAIL, full_name="Phạm Minh Anh", role="admin", password=hash_password(DEMO_PASSWORD))
    trainer = User(email=DEMO_TRAINER_EMAIL, full_name="Lê Gia Hân", role="trainer", password=hash_password(DEMO_PASSWORD))
    account = User(email=DEMO_MEMBER_EMAIL, full_name="Trần Bảo Linh", role="member", password=hash_password(DEMO_PASSWORD))
    starter = MembershipPlan(name="Linh hoạt 30 ngày", duration_days=30, price=450000)
    plus = MembershipPlan(name="Tập đều 90 ngày", duration_days=90, price=1200000)
    yearly = MembershipPlan(name="Năng động 365 ngày", duration_days=365, price=4200000)
    db.add_all([admin, trainer, account, starter, plus, yearly])
    db.flush()

    member = Member(user_id=account.id, email=account.email, full_name=account.full_name, membership_plan_id=starter.id)
    strength = GymClass(name="Sức mạnh nền tảng", category="Strength", trainer_id=trainer.id)
    mobility = GymClass(name="Giãn cơ cuối ngày", category="Mobility", trainer_id=trainer.id)
    db.add_all([member, strength, mobility])
    db.flush()

    now = datetime.now(timezone(timedelta(hours=7)))
    starts = (now + timedelta(days=1)).replace(hour=18, minute=0, second=0)
    slot = ClassSlot(class_id=strength.id, start_time=starts.strftime("%Y-%m-%d %H:%M:%S"), max_capacity=12, current_bookings=1)
    invoice = Invoice(member_id=member.id, amount=starter.price, amount_paid=starter.price, status="paid")
    pending = Invoice(member_id=member.id, amount=plus.price, status="pending")
    db.add_all([slot, invoice, pending])
    db.flush()

    db.add_all([
        Booking(member_id=member.id, slot_id=slot.id, status="confirmed"),
        Payment(invoice_id=invoice.id, amount=starter.price, payment_method="cash", notes="Thanh toán tại quầy"),
        AttendanceRecord(member_id=member.id, check_in_time=now.strftime("%Y-%m-%d %H:%M:%S")),
    ])


def seed_initial_data() -> None:
    with SessionLocal.begin() as db:
        if engine.dialect.name == "sqlite":
            db.connection().exec_driver_sql("BEGIN IMMEDIATE")
        if settings.SEED_DEMO_DATA and db.query(User.id).first() is None and db.query(MembershipPlan.id).first() is None:
            _seed_demo(db)
        elif settings.BOOTSTRAP_ADMIN_EMAIL and db.query(User.id).filter(User.role == "admin").first() is None:
            if len(settings.BOOTSTRAP_ADMIN_PASSWORD) < 12:
                raise RuntimeError("Bootstrap administrator password must have at least 12 characters")
            db.add(User(
                email=settings.BOOTSTRAP_ADMIN_EMAIL,
                full_name="Administrator",
                role="admin",
                password=hash_password(settings.BOOTSTRAP_ADMIN_PASSWORD),
            ))
