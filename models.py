
from sqlalchemy import (
    Column,
    Integer,
    String,
    Float,
    Boolean,
    DateTime,
    ForeignKey,
    Text,
    UniqueConstraint
)
from sqlalchemy.sql import func
from database import Base


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    telegram_id = Column(String, unique=True, index=True, nullable=False)
    username = Column(String, nullable=True)
    first_name = Column(String, nullable=True)
    balance = Column(Float, default=0.0)
    referral_code = Column(String, unique=True, index=True)
    referred_by = Column(String, nullable=True)
    is_banned = Column(Boolean, default=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class Task(Base):
    __tablename__ = "tasks"

    id = Column(Integer, primary_key=True, index=True)
    title = Column(String, nullable=False)
    description = Column(Text, nullable=True)
    reward = Column(Float, default=0.0)
    task_type = Column(String, default="normal")
    target_url = Column(String, nullable=True)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class TaskSubmission(Base):
    __tablename__ = "task_submissions"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    task_id = Column(Integer, ForeignKey("tasks.id"), nullable=False)
    status = Column(String, default="pending")
    submitted_at = Column(DateTime(timezone=True), server_default=func.now())


class Transaction(Base):
    __tablename__ = "transactions"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    amount = Column(Float, nullable=False)
    transaction_type = Column(String, nullable=False)
    description = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class Withdrawal(Base):
    __tablename__ = "withdrawals"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    amount = Column(Float, nullable=False)
    payment_method = Column(String, nullable=False)
    account_number = Column(String, nullable=False)
    status = Column(String, default="pending")
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class Referral(Base):
    __tablename__ = "referrals"

    __table_args__ = (
        UniqueConstraint(
            "referred_user_id",
            name="uq_referrals_referred_user"
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    referrer_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    referred_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    reward = Column(Float, default=0.0)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class MonetagPostback(Base):
    __tablename__ = "monetag_postbacks"

    id = Column(Integer, primary_key=True, index=True)

    # One record per ad show
    ymid = Column(String(120), unique=True, index=True, nullable=False)

    telegram_id = Column(String, nullable=True)
    zone_id = Column(Integer, nullable=True)
    sub_zone_id = Column(Integer, nullable=True)

    event_type = Column(String, nullable=True)
    reward_event_type = Column(String, nullable=True)
    estimated_price = Column(Float, default=0.0)
    request_var = Column(String, nullable=True)

    rewarded = Column(Boolean, default=False)
    reward_amount = Column(Float, default=0.0)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
class TelegramJoinReward(Base):
    __tablename__ = "telegram_join_rewards"

    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "task_id",
            name="uq_telegram_join_user_task"
        ),
    )

    id = Column(Integer, primary_key=True, index=True)

    user_id = Column(
        Integer,
        ForeignKey("users.id"),
        nullable=False
    )

    task_id = Column(
        Integer,
        ForeignKey("tasks.id"),
        nullable=False
    )

    amount = Column(Float, nullable=False, default=10.0)

    created_at = Column(
        DateTime(timezone=True),
        server_default=func.now()
    )
