
import os
import hmac
import secrets
import math
import json
import urllib.parse
import urllib.request

from contextlib import asynccontextmanager

from fastapi import FastAPI, Depends, HTTPException, Header
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from sqlalchemy import desc

from database import Base, engine, get_db
import models

from auth import verify_telegram_init_data
from security import create_access_token, verify_access_token
from schemas import TaskCreate, TaskUpdate, TaskSubmissionCreate


# ==================================
# SETTINGS
# ==================================

REFERRAL_REWARD = 25.0
AD_REWARD = 10.0
TELEGRAM_JOIN_REWARD = 10.0

MONETAG_ZONE_ID = 12602023
MONETAG_REQUEST_VAR = "bd_task_hub_reward"

TELEGRAM_CHANNEL = "@BDTaskHubOfficial"

FIRST_WITHDRAWAL_MINIMUM = 1020.0
WITHDRAWAL_MULTIPLIER = 1.5

ALLOWED_PAYMENT_METHODS = [
    "bkash",
    "nagad",
    "rocket"
]


# ==================================
# DATABASE STARTUP
# ==================================

@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    yield


app = FastAPI(
    title="BD Task Hub API",
    version="1.6.0",
    lifespan=lifespan
)


app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ==================================
# REQUEST MODELS
# ==================================

class TelegramLogin(BaseModel):
    init_data: str


class WithdrawalCreate(BaseModel):
    amount: float
    payment_method: str
    account_number: str


# ==================================
# USER STATISTICS
# ==================================

def get_user_statistics(user, db):

    completed_tasks = db.query(
        models.TaskSubmission
    ).filter(
        models.TaskSubmission.user_id == user.id,
        models.TaskSubmission.status == "approved"
    ).count()

    referral_count = db.query(
        models.Referral
    ).filter(
        models.Referral.referrer_id == user.id
    ).count()

    return {
        "balance": float(user.balance or 0.0),
        "completed_tasks": completed_tasks,
        "referral_count": referral_count
    }


# ==================================
# AUTHENTICATION
# ==================================

def get_current_user(
    authorization: str = Header(None),
    db: Session = Depends(get_db)
):

    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "Authentication required")

    token = authorization[7:]

    try:
        user_id = verify_access_token(token)
    except ValueError:
        raise HTTPException(
            500,
            "Authentication configuration missing"
        )

    if not user_id:
        raise HTTPException(401, "Invalid or expired session")

    user = db.query(
        models.User
    ).filter(
        models.User.id == user_id
    ).first()

    if not user or user.is_banned:
        raise HTTPException(403, "Account unavailable")

    return user


def verify_admin_key(admin_key: str):

    secret = os.getenv("ADMIN_KEY")

    if not secret or len(secret) < 32:
        raise HTTPException(
            500,
            "Admin security is not configured"
        )

    if not admin_key or not hmac.compare_digest(admin_key, secret):
        raise HTTPException(403, "Admin access denied")


# ==================================
# HOME / HEALTH / INFO
# ==================================

@app.get("/")
def home():
    return {
        "status": "success",
        "app": "BD Task Hub",
        "message": "Backend is running",
        "version": "1.6.0"
    }


@app.get("/health")
def health():
    return {"status": "healthy"}


@app.get("/api/info")
def app_info():
    return {
        "name": "BD Task Hub",
        "platform": "Telegram Mini App",
        "backend": "FastAPI",
        "version": "1.6.0"
    }


# ==================================
# TELEGRAM LOGIN + REFERRAL
# ==================================

@app.post("/api/auth/telegram")
def telegram_login(
    data: TelegramLogin,
    db: Session = Depends(get_db)
):

    try:
        telegram_user = verify_telegram_init_data(data.init_data)
    except ValueError:
        raise HTTPException(
            500,
            "Telegram bot configuration missing"
        )

    if not telegram_user:
        raise HTTPException(
            401,
            "Invalid Telegram authentication"
        )

    telegram_id = str(telegram_user["id"])

    user = db.query(
        models.User
    ).filter(
        models.User.telegram_id == telegram_id
    ).first()

    if user and user.is_banned:
        raise HTTPException(403, "Account suspended")

    if not user:

        start_param = telegram_user.get("_start_param") or ""
        referrer = None

        if start_param.startswith("ref_"):
            referral_code = start_param[4:].strip()

            if referral_code:
                referrer = db.query(
                    models.User
                ).filter(
                    models.User.referral_code == referral_code
                ).with_for_update().first()

                if referrer and referrer.telegram_id == telegram_id:
                    referrer = None

        try:
            user = models.User(
                telegram_id=telegram_id,
                username=telegram_user.get("username"),
                first_name=telegram_user.get("first_name"),
                balance=0.0,
                referral_code=secrets.token_urlsafe(8)
            )

            if referrer:
                user.referred_by = referrer.referral_code

            db.add(user)
            db.flush()

            if referrer:
                existing_referral = db.query(
                    models.Referral
                ).filter(
                    models.Referral.referred_user_id == user.id
                ).first()

                if not existing_referral:
                    referrer.balance = (
                        float(referrer.balance or 0.0)
                        + REFERRAL_REWARD
                    )

                    db.add(
                        models.Referral(
                            referrer_id=referrer.id,
                            referred_user_id=user.id,
                            reward=REFERRAL_REWARD
                        )
                    )

                    db.add(
                        models.Transaction(
                            user_id=referrer.id,
                            amount=REFERRAL_REWARD,
                            transaction_type="referral_bonus",
                            description=f"Referral bonus for new user #{user.id}"
                        )
                    )

            db.commit()
            db.refresh(user)

        except Exception:
            db.rollback()

            existing_user = db.query(
                models.User
            ).filter(
                models.User.telegram_id == telegram_id
            ).first()

            if existing_user and not existing_user.is_banned:
                user = existing_user
            else:
                raise HTTPException(500, "Could not create user")

    token = create_access_token(user.id)
    statistics = get_user_statistics(user, db)

    return {
        "status": "success",
        "access_token": token,
        "token_type": "bearer",
        "user": {
            "id": user.id,
            "telegram_id": user.telegram_id,
            "username": user.username,
            "first_name": user.first_name,
            "referral_code": user.referral_code,
            **statistics
        }
    }


# ==================================
# USER PROFILE
# ==================================

@app.get("/api/me")
def my_profile(
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db)
):

    statistics = get_user_statistics(user, db)

    return {
        "status": "success",
        "user": {
            "id": user.id,
            "telegram_id": user.telegram_id,
            "username": user.username,
            "first_name": user.first_name,
            "referral_code": user.referral_code,
            **statistics
        }
    }


# ==================================
# MONETAG: CREATE AD SESSION
# ==================================

@app.post("/api/ads/session")
def create_ad_session(
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db)
):

    ymid = secrets.token_urlsafe(24)

    ad_session = models.MonetagPostback(
        ymid=ymid,
        telegram_id=user.telegram_id,
        zone_id=MONETAG_ZONE_ID,
        request_var=MONETAG_REQUEST_VAR,
        rewarded=False,
        reward_amount=0.0
    )

    try:
        db.add(ad_session)
        db.commit()
    except Exception:
        db.rollback()
        raise HTTPException(500, "Could not create ad session")

    return {
        "status": "success",
        "ymid": ymid,
        "zone_id": MONETAG_ZONE_ID,
        "request_var": MONETAG_REQUEST_VAR,
        "reward": AD_REWARD
    }


# ==================================
# MONETAG: SERVER POSTBACK
# ==================================

@app.get("/api/monetag/postback")
def monetag_postback(
    secret: str = "",
    ymid: str = "",
    telegram_id: str = "",
    zone_id: int = 0,
    sub_zone_id: int = 0,
    event_type: str = "",
    reward_event_type: str = "",
    estimated_price: float = 0.0,
    request_var: str = "",
    db: Session = Depends(get_db)
):

    configured_secret = os.getenv("POSTBACK_SECRET")

    if not configured_secret or len(configured_secret) < 32:
        raise HTTPException(503, "Postback security not configured")

    if not secret or not hmac.compare_digest(secret, configured_secret):
        raise HTTPException(403, "Invalid postback secret")

    if not ymid or len(ymid) > 120:
        raise HTTPException(400, "Invalid ymid")

    if not telegram_id:
        raise HTTPException(400, "Telegram ID missing")

    if zone_id != MONETAG_ZONE_ID:
        raise HTTPException(400, "Invalid zone")

    if event_type not in ["impression", "click"]:
        raise HTTPException(400, "Invalid event type")

    if reward_event_type not in ["valued", "non_valued"]:
        raise HTTPException(400, "Invalid reward event")

    if not math.isfinite(estimated_price) or estimated_price < 0:
        raise HTTPException(400, "Invalid estimated price")

    if request_var != MONETAG_REQUEST_VAR:
        raise HTTPException(400, "Invalid ad placement")

    try:
        ad_session = db.query(
            models.MonetagPostback
        ).filter(
            models.MonetagPostback.ymid == ymid
        ).with_for_update().first()

        if not ad_session:
            raise HTTPException(404, "Ad session not found")

        if ad_session.telegram_id != telegram_id:
            raise HTTPException(403, "Telegram ID mismatch")

        if ad_session.zone_id != zone_id:
            raise HTTPException(403, "Zone mismatch")

        if ad_session.request_var != request_var:
            raise HTTPException(403, "Placement mismatch")

        ad_session.sub_zone_id = sub_zone_id
        ad_session.event_type = event_type
        ad_session.reward_event_type = reward_event_type
        ad_session.estimated_price = estimated_price

        if (
            event_type == "impression"
            and reward_event_type == "valued"
            and not ad_session.rewarded
        ):
            user = db.query(
                models.User
            ).filter(
                models.User.telegram_id == telegram_id
            ).with_for_update().first()

            if not user or user.is_banned:
                raise HTTPException(404, "User unavailable")

            user.balance = float(user.balance or 0.0) + AD_REWARD

            ad_session.rewarded = True
            ad_session.reward_amount = AD_REWARD

            db.add(
                models.Transaction(
                    user_id=user.id,
                    amount=AD_REWARD,
                    transaction_type="ad_reward",
                    description=f"Monetag rewarded ad: {ymid}"
                )
            )

        db.commit()

        return {
            "status": "success",
            "rewarded": ad_session.rewarded,
            "reward": ad_session.reward_amount
        }

    except HTTPException:
        db.rollback()
        raise

    except Exception:
        db.rollback()
        raise HTTPException(500, "Postback processing failed")


# ==================================
# TELEGRAM MEMBERSHIP VERIFICATION
# ==================================

def check_telegram_membership(telegram_id: str):

    bot_token = os.getenv("BOT_TOKEN")

    if not bot_token:
        raise HTTPException(503, "Telegram bot token not configured")

    base_url = f"https://api.telegram.org/bot{bot_token}/getChatMember"

    params = urllib.parse.urlencode({
        "chat_id": TELEGRAM_CHANNEL,
        "user_id": telegram_id
    })

    request = urllib.request.Request(
        f"{base_url}?{params}",
        method="GET"
    )

    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            result = json.loads(response.read().decode("utf-8"))

        if not result.get("ok"):
            raise HTTPException(
                502,
                "Telegram membership verification failed"
            )

        member = result.get("result", {})
        status = member.get("status")

        return (
            status in ["creator", "administrator", "member"]
            or (
                status == "restricted"
                and member.get("is_member") is True
            )
        )

    except HTTPException:
        raise

    except Exception:
        raise HTTPException(502, "Could not contact Telegram")


# ==================================
# TELEGRAM JOIN TASK: CLAIM REWARD
# ==================================

@app.post("/api/tasks/{task_id}/join")
def claim_telegram_join_reward(
    task_id: int,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db)
):

    try:
        locked_user = db.query(
            models.User
        ).filter(
            models.User.id == user.id
        ).with_for_update().first()

        if not locked_user or locked_user.is_banned:
            raise HTTPException(403, "Account unavailable")

        task = db.query(
            models.Task
        ).filter(
            models.Task.id == task_id,
            models.Task.is_active.is_(True),
            models.Task.task_type == "telegram_join"
        ).first()

        if not task:
            raise HTTPException(404, "Telegram join task not found")

        existing = db.query(
            models.TelegramJoinReward
        ).filter(
            models.TelegramJoinReward.user_id == locked_user.id,
            models.TelegramJoinReward.task_id == task.id
        ).first()

        if existing:
            raise HTTPException(409, "Reward already claimed")

        if not check_telegram_membership(locked_user.telegram_id):
            raise HTTPException(
                403,
                "Please join our Telegram channel first"
            )

        reward = TELEGRAM_JOIN_REWARD

        locked_user.balance = float(locked_user.balance or 0.0) + reward

        db.add(
            models.TelegramJoinReward(
                user_id=locked_user.id,
                task_id=task.id,
                amount=reward
            )
        )

        db.add(
            models.Transaction(
                user_id=locked_user.id,
                amount=reward,
                transaction_type="telegram_join_reward",
                description=f"Telegram Join Task #{task.id}"
            )
        )

        db.commit()

        return {
            "status": "success",
            "message": "Telegram join task completed",
            "reward": reward,
            "balance": float(locked_user.balance)
        }

    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Reward already claimed")

    except HTTPException:
        db.rollback()
        raise

    except Exception:
        db.rollback()
        raise HTTPException(500, "Could not process reward")


# ==================================
# PUBLIC TASKS
# ==================================

@app.get("/api/tasks")
def get_tasks(db: Session = Depends(get_db)):

    tasks = db.query(
        models.Task
    ).filter(
        models.Task.is_active.is_(True)
    ).order_by(
        models.Task.id.desc()
    ).all()

    return [
        {
            "id": task.id,
            "title": task.title,
            "description": task.description,
            "reward": (
                TELEGRAM_JOIN_REWARD
                if task.task_type == "telegram_join"
                else task.reward
            ),
            "task_type": task.task_type,
            "target_url": task.target_url
        }
        for task in tasks
    ]


@app.get("/api/task/{task_id}")
def get_task(
    task_id: int,
    db: Session = Depends(get_db)
):

    task = db.query(
        models.Task
    ).filter(
        models.Task.id == task_id,
        models.Task.is_active.is_(True)
    ).first()

    if not task:
        raise HTTPException(404, "Task not found")

    return {
        "id": task.id,
        "title": task.title,
        "description": task.description,
        "reward": (
            TELEGRAM_JOIN_REWARD
            if task.task_type == "telegram_join"
            else task.reward
        ),
        "task_type": task.task_type,
        "target_url": task.target_url
    }


# ==================================
# ADMIN: CREATE TASK
# ==================================

@app.post("/api/admin/tasks")
def create_task(
    data: TaskCreate,
    admin_key: str = Header(None, alias="X-Admin-Key"),
    db: Session = Depends(get_db)
):

    verify_admin_key(admin_key)

    task_type = data.task_type

    reward = (
        TELEGRAM_JOIN_REWARD
        if task_type == "telegram_join"
        else data.reward
    )

    task = models.Task(
        title=data.title,
        description=data.description,
        reward=reward,
        task_type=task_type,
        target_url=str(data.target_url) if data.target_url else None,
        is_active=True
    )

    try:
        db.add(task)
        db.commit()
        db.refresh(task)
    except Exception:
        db.rollback()
        raise HTTPException(500, "Could not create task")

    return {
        "status": "success",
        "message": "Task created",
        "task_id": task.id
    }


# ==================================
# ADMIN: UPDATE TASK
# ==================================

@app.patch("/api/admin/tasks/{task_id}")
def update_task(
    task_id: int,
    data: TaskUpdate,
    admin_key: str = Header(None, alias="X-Admin-Key"),
    db: Session = Depends(get_db)
):

    verify_admin_key(admin_key)

    task = db.query(
        models.Task
    ).filter(
        models.Task.id == task_id
    ).first()

    if not task:
        raise HTTPException(404, "Task not found")

    updates = data.model_dump(exclude_unset=True)

    for key, value in updates.items():

        if key == "reward" and task.task_type == "telegram_join":
            continue

        if key == "task_type" and value == "telegram_join":
            task.reward = TELEGRAM_JOIN_REWARD

        setattr(task, key, value)

    if task.task_type == "telegram_join":
        task.reward = TELEGRAM_JOIN_REWARD

    try:
        db.commit()
        db.refresh(task)
    except Exception:
        db.rollback()
        raise HTTPException(500, "Could not update task")

    return {
        "status": "success",
        "message": "Task updated",
        "task_id": task.id
    }


# ==================================
# ADMIN: VIEW ALL TASKS
# ==================================

@app.get("/api/admin/tasks")
def admin_tasks(
    admin_key: str = Header(None, alias="X-Admin-Key"),
    db: Session = Depends(get_db)
):

    verify_admin_key(admin_key)

    tasks = db.query(
        models.Task
    ).order_by(
        models.Task.id.desc()
    ).all()

    return [
        {
            "id": task.id,
            "title": task.title,
            "reward": (
                TELEGRAM_JOIN_REWARD
                if task.task_type == "telegram_join"
                else task.reward
            ),
            "task_type": task.task_type,
            "is_active": task.is_active
        }
        for task in tasks
    ]


# ==================================
# USER: SUBMIT TASK
# ==================================

@app.post("/api/tasks/submit")
def submit_task(
    data: TaskSubmissionCreate,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db)
):

    task = db.query(
        models.Task
    ).filter(
        models.Task.id == data.task_id,
        models.Task.is_active.is_(True)
    ).first()

    if not task:
        raise HTTPException(404, "Task not found")

    if task.task_type == "telegram_join":
        raise HTTPException(
            400,
            "Use the Telegram Join verification endpoint"
        )

    existing = db.query(
        models.TaskSubmission
    ).filter(
        models.TaskSubmission.user_id == user.id,
        models.TaskSubmission.task_id == task.id,
        models.TaskSubmission.status.in_(["pending", "approved"])
    ).first()

    if existing:
        raise HTTPException(
            409,
            "You have already submitted this task"
        )

    submission = models.TaskSubmission(
        user_id=user.id,
        task_id=task.id,
        status="pending"
    )

    try:
        db.add(submission)
        db.commit()
        db.refresh(submission)
    except Exception:
        db.rollback()
        raise HTTPException(500, "Could not submit task")

    return {
        "status": "success",
        "message": "Task submitted for review",
        "submission_id": submission.id
    }


# ==================================
# ADMIN: VIEW PENDING SUBMISSIONS
# ==================================

@app.get("/api/admin/submissions")
def get_submissions(
    admin_key: str = Header(None, alias="X-Admin-Key"),
    db: Session = Depends(get_db)
):

    verify_admin_key(admin_key)

    submissions = db.query(
        models.TaskSubmission
    ).filter(
        models.TaskSubmission.status == "pending"
    ).order_by(
        models.TaskSubmission.id.asc()
    ).all()

    return [
        {
            "id": item.id,
            "user_id": item.user_id,
            "task_id": item.task_id,
            "status": item.status
        }
        for item in submissions
    ]


# ==================================
# ADMIN: APPROVE SUBMISSION
# ==================================

@app.post("/api/admin/submissions/{submission_id}/approve")
def approve_submission(
    submission_id: int,
    admin_key: str = Header(None, alias="X-Admin-Key"),
    db: Session = Depends(get_db)
):

    verify_admin_key(admin_key)

    try:
        submission = db.query(
            models.TaskSubmission
        ).filter(
            models.TaskSubmission.id == submission_id
        ).with_for_update().first()

        if not submission:
            raise HTTPException(404, "Submission not found")

        if submission.status != "pending":
            raise HTTPException(409, "Submission already reviewed")

        user = db.query(
            models.User
        ).filter(
            models.User.id == submission.user_id
        ).with_for_update().first()

        task = db.query(
            models.Task
        ).filter(
            models.Task.id == submission.task_id
        ).first()

        if not user or not task:
            raise HTTPException(404, "User or task not found")

        if task.task_type == "telegram_join":
            raise HTTPException(
                400,
                "Telegram Join tasks cannot be approved manually"
            )

        reward = float(task.reward)

        user.balance = float(user.balance or 0.0) + reward
        submission.status = "approved"

        db.add(
            models.Transaction(
                user_id=user.id,
                amount=reward,
                transaction_type="task_reward",
                description=f"Reward for task #{task.id}"
            )
        )

        db.commit()

        return {
            "status": "success",
            "message": "Task approved",
            "reward": reward
        }

    except HTTPException:
        db.rollback()
        raise

    except Exception:
        db.rollback()
        raise HTTPException(500, "Could not approve submission")


# ==================================
# ADMIN: REJECT SUBMISSION
# ==================================

@app.post("/api/admin/submissions/{submission_id}/reject")
def reject_submission(
    submission_id: int,
    admin_key: str = Header(None, alias="X-Admin-Key"),
    db: Session = Depends(get_db)
):

    verify_admin_key(admin_key)

    try:
        submission = db.query(
            models.TaskSubmission
        ).filter(
            models.TaskSubmission.id == submission_id
        ).with_for_update().first()

        if not submission:
            raise HTTPException(404, "Submission not found")

        if submission.status != "pending":
            raise HTTPException(409, "Submission already reviewed")

        submission.status = "rejected"
        db.commit()

        return {
            "status": "success",
            "message": "Task rejected"
        }

    except HTTPException:
        db.rollback()
        raise

    except Exception:
        db.rollback()
        raise HTTPException(500, "Could not reject submission")


# ==================================
# USER: TRANSACTION HISTORY
# ==================================

@app.get("/api/transactions")
def get_my_transactions(
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db)
):

    transactions = db.query(
        models.Transaction
    ).filter(
        models.Transaction.user_id == user.id
    ).order_by(
        models.Transaction.id.desc()
    ).limit(100).all()

    return {
        "status": "success",
        "balance": float(user.balance or 0.0),
        "total_transactions": len(transactions),
        "transactions": [
            {
                "id": item.id,
                "amount": item.amount,
                "type": item.transaction_type,
                "description": item.description,
                "created_at": (
                    item.created_at.isoformat()
                    if item.created_at else None
                )
            }
            for item in transactions
        ]
    }


# ==================================
# WITHDRAWAL: MINIMUM LIMIT CALCULATION
# ==================================

def get_next_withdrawal_minimum(user_id: int, db: Session):

    last_withdrawal = db.query(
        models.Withdrawal
    ).filter(
        models.Withdrawal.user_id == user_id,
        models.Withdrawal.status == "approved"
    ).order_by(
        models.Withdrawal.id.desc()
    ).first()

    if not last_withdrawal:
        return FIRST_WITHDRAWAL_MINIMUM

    return round(
        float(last_withdrawal.amount) * WITHDRAWAL_MULTIPLIER,
        2
    )


# ==================================
# USER: WITHDRAWAL INFORMATION
# ==================================

@app.get("/api/withdrawals/info")
def withdrawal_info(
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db)
):

    minimum = get_next_withdrawal_minimum(user.id, db)

    pending = db.query(
        models.Withdrawal
    ).filter(
        models.Withdrawal.user_id == user.id,
        models.Withdrawal.status == "pending"
    ).first()

    return {
        "status": "success",
        "balance": float(user.balance or 0.0),
        "minimum_withdrawal": minimum,
        "has_pending_withdrawal": pending is not None,
        "payment_methods": ALLOWED_PAYMENT_METHODS
    }


# ==================================
# USER: CREATE WITHDRAWAL
# ==================================

@app.post("/api/withdrawals")
def create_withdrawal(
    data: WithdrawalCreate,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db)
):

    if not math.isfinite(data.amount) or data.amount <= 0:
        raise HTTPException(400, "Invalid withdrawal amount")

    method = data.payment_method.strip().lower()

    if method not in ALLOWED_PAYMENT_METHODS:
        raise HTTPException(400, "Unsupported payment method")

    account = data.account_number.strip()

    if not account or len(account) > 40:
        raise HTTPException(400, "Invalid account number")

    try:
        locked_user = db.query(
            models.User
        ).filter(
            models.User.id == user.id
        ).with_for_update().first()

        if not locked_user or locked_user.is_banned:
            raise HTTPException(403, "Account unavailable")

        pending = db.query(
            models.Withdrawal
        ).filter(
            models.Withdrawal.user_id == locked_user.id,
            models.Withdrawal.status == "pending"
        ).first()

        if pending:
            raise HTTPException(
                409,
                "You already have a pending withdrawal"
            )

        minimum = get_next_withdrawal_minimum(
            locked_user.id,
            db
        )

        if data.amount < minimum:
            raise HTTPException(
                400,
                f"Minimum withdrawal is {minimum:.2f}"
            )

        balance = float(locked_user.balance or 0.0)

        if balance < data.amount:
            raise HTTPException(400, "Insufficient balance")

        locked_user.balance = balance - data.amount

        withdrawal = models.Withdrawal(
            user_id=locked_user.id,
            amount=data.amount,
            payment_method=method,
            account_number=account,
            status="pending"
        )

        db.add(withdrawal)

        db.add(
            models.Transaction(
                user_id=locked_user.id,
                amount=-data.amount,
                transaction_type="withdrawal_hold",
                description="Withdrawal request submitted"
            )
        )

        db.commit()
        db.refresh(withdrawal)

        return {
            "status": "success",
            "message": "Withdrawal submitted for admin review",
            "withdrawal_id": withdrawal.id,
            "amount": withdrawal.amount,
            "remaining_balance": float(locked_user.balance),
            "withdrawal_status": "pending"
        }

    except HTTPException:
        db.rollback()
        raise

    except Exception:
        db.rollback()
        raise HTTPException(500, "Could not create withdrawal")


# ==================================
# USER: WITHDRAWAL HISTORY
# ==================================

@app.get("/api/withdrawals")
def my_withdrawals(
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db)
):

    records = db.query(
        models.Withdrawal
    ).filter(
        models.Withdrawal.user_id == user.id
    ).order_by(
        models.Withdrawal.id.desc()
    ).limit(100).all()

    return {
        "status": "success",
        "withdrawals": [
            {
                "id": item.id,
                "amount": item.amount,
                "payment_method": item.payment_method,
                "account_number": item.account_number,
                "status": item.status,
                "created_at": (
                    item.created_at.isoformat()
                    if item.created_at else None
                )
            }
            for item in records
        ]
    }


# ==================================
# ADMIN: VIEW WITHDRAWAL REQUESTS
# ==================================

@app.get("/api/admin/withdrawals")
def admin_withdrawals(
    status: str = "pending",
    admin_key: str = Header(None, alias="X-Admin-Key"),
    db: Session = Depends(get_db)
):

    verify_admin_key(admin_key)

    query = db.query(models.Withdrawal)

    if status != "all":
        if status not in ["pending", "approved", "rejected"]:
            raise HTTPException(400, "Invalid status")

        query = query.filter(
            models.Withdrawal.status == status
        )

    records = query.order_by(
        models.Withdrawal.id.asc()
    ).limit(200).all()

    return {
        "status": "success",
        "withdrawals": [
            {
                "id": item.id,
                "user_id": item.user_id,
                "amount": item.amount,
                "payment_method": item.payment_method,
                "account_number": item.account_number,
                "withdrawal_status": item.status,
                "created_at": (
                    item.created_at.isoformat()
                    if item.created_at else None
                )
            }
            for item in records
        ]
    }


# ==================================
# ADMIN: APPROVE WITHDRAWAL
# ==================================

@app.post("/api/admin/withdrawals/{withdrawal_id}/approve")
def approve_withdrawal(
    withdrawal_id: int,
    admin_key: str = Header(None, alias="X-Admin-Key"),
    db: Session = Depends(get_db)
):

    verify_admin_key(admin_key)

    try:
        item = db.query(
            models.Withdrawal
        ).filter(
            models.Withdrawal.id == withdrawal_id
        ).with_for_update().first()

        if not item:
            raise HTTPException(404, "Withdrawal not found")

        if item.status != "pending":
            raise HTTPException(409, "Withdrawal already processed")

        item.status = "approved"

        db.add(
            models.Transaction(
                user_id=item.user_id,
                amount=0.0,
                transaction_type="withdrawal_approved",
                description=f"Withdrawal #{item.id} approved by admin"
            )
        )

        db.commit()

        return {
            "status": "success",
            "message": "Withdrawal approved",
            "withdrawal_id": item.id,
            "amount": item.amount
        }

    except HTTPException:
        db.rollback()
        raise

    except Exception:
        db.rollback()
        raise HTTPException(500, "Could not approve withdrawal")


# ==================================
# ADMIN: REJECT WITHDRAWAL AND REFUND
# ==================================

@app.post("/api/admin/withdrawals/{withdrawal_id}/reject")
def reject_withdrawal(
    withdrawal_id: int,
    admin_key: str = Header(None, alias="X-Admin-Key"),
    db: Session = Depends(get_db)
):

    verify_admin_key(admin_key)

    try:
        item = db.query(
            models.Withdrawal
        ).filter(
            models.Withdrawal.id == withdrawal_id
        ).with_for_update().first()

        if not item:
            raise HTTPException(404, "Withdrawal not found")

        if item.status != "pending":
            raise HTTPException(409, "Withdrawal already processed")

        locked_user = db.query(
            models.User
        ).filter(
            models.User.id == item.user_id
        ).with_for_update().first()

        if not locked_user:
            raise HTTPException(404, "User not found")

        locked_user.balance = (
            float(locked_user.balance or 0.0)
            + float(item.amount)
        )

        item.status = "rejected"

        db.add(
            models.Transaction(
                user_id=locked_user.id,
                amount=item.amount,
                transaction_type="withdrawal_refund",
                description=f"Refund for rejected withdrawal #{item.id}"
            )
        )

        db.commit()

        return {
            "status": "success",
            "message": "Withdrawal rejected and refunded",
            "withdrawal_id": item.id,
            "refunded_amount": item.amount,
            "balance": float(locked_user.balance)
        }

    except HTTPException:
        db.rollback()
        raise

    except Exception:
        db.rollback()
        raise HTTPException(500, "Could not reject withdrawal")
