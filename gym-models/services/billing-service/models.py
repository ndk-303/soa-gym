from sqlalchemy import Boolean, Column, Integer, String, Float
from database import Base


class Invoice(Base):
    __tablename__ = 'invoices'
    id = Column(Integer, primary_key=True, index=True)
    member_id = Column(Integer)
    amount = Column(Float)
    amount_paid = Column(Float, default=0.0)
    status = Column(String, default="pending")
    plan_id = Column(Integer, nullable=True)
    vnpay_transaction_ref = Column(String, nullable=True)
    membership_activated = Column(Boolean, default=False, nullable=False)
    vnpay_attempt_failed = Column(Boolean, default=False, nullable=False)


class Payment(Base):
    __tablename__ = 'payments'
    id = Column(Integer, primary_key=True, index=True)
    invoice_id = Column(Integer)
    amount = Column(Float)
    payment_method = Column(String, default="cash")
    transaction_ref = Column(String, nullable=True, index=True)
    notes = Column(String, default="")
