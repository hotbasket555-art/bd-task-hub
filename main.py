
import os
import hmac
import secrets
import math
from contextlib import asynccontextmanager

from fastapi import FastAPI, Depends, HTTPException, Header
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sqlalchemy.orm import Session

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

MONETAG_ZONE_ID = 12602023
MONETAG_REQUEST_VAR = "bd_task_hub_reward"


# ==================================
# DATABASE STARTUP
# ==================================

@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    yield


app = FastAPI(
    title="BD Task Hub API",
    version="1.4.0",
    lifespan=lifespan
)


app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


class TelegramLogin(BaseModel):
    init_data: str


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
        raise HTTPException(
            401,
            "Authentication required"
        )

    token = authorization[7:]

    try:
        user_id = verify_access_token(token)
    except ValueError:
        raise HTTPException(
            500,
            "Authentication configuration missing"
        )

    if not user_id:
        raise HTTPException(
            401,
            "Invalid or expired session"
        )

    user = db.query(models.User).filter(
        models.User.id == user_id
    ).first()

    if not user or user.is_banned:
        raise HTTPException(
            403,
            "Account unavailable"
        )

    return user


def verify_admin_key(admin_key: str):
    secret = os.getenv("ADMIN_KEY")

    if not secret or len(secret) < 32:
        raise HTTPException(
            500,
            "Admin security is not configured"
        )

    if not admin_key or not hmac.compare_digest(
        admin_key,
        secret
    ):
        raise HTTPException(
            403,
            "Admin access denied"
        )


# ==================================
# HOME / HEALTH / INFO
# ==================================

@app.get("/")
def home():
    return {
        "status": "success",
        "app": "BD Task Hub",
        "message": "Backend is running",
        "version": "1.4.0"
    }


@app.get("/health")
def health():
    return {
        "status": "healthy"
    }


@app.get("/api/info")
def app_info():
    return {
        "name": "BD Task Hub",
        "platform": "Telegram Mini App",
        "backend": "FastAPI",
        "version": "1.4.0"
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
        telegram_user = verify_telegram_init_data(
            data.init_data
        )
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

    user = db.query(models.User).filter(
        models.User.telegram_id == telegram_id
    ).first()

    if user and user.is_banned:
        raise HTTPException(
            403,
            "Account suspended"
        )

    # Create new user
    if not user:
        start_param = telegram_user.get(
            "_start_param"
        ) or ""

        referrer = None

        if start_param.startswith("ref_"):
            referral_code = start_param[4:].strip()

            if referral_code:
                referrer = db.query(
                    models.User
                ).filter(
                    models.User.referral_code == referral_code
                ).with_for_update().first()

                if (
                    referrer
                    and referrer.telegram_id == telegram_id
                ):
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

            # Give referral reward once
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

                    db.add(models.Referral(
                        referrer_id=referrer.id,
                        referred_user_id=user.id,
                        reward=REFERRAL_REWARD
                    ))

                    db.add(models.Transaction(
                        user_id=referrer.id,
                        amount=REFERRAL_REWARD,
                        transaction_type="referral_bonus",
                        description=(
                            f"Referral bonus for new user #{user.id}"
                        )
                    ))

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
                raise HTTPException(
                    500,
                    "Could not create user"
                )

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
        raise HTTPException(
            500,
            "Could not create ad session"
        )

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

    if (
        not configured_secret
        or len(configured_secret) < 32
    ):
        raise HTTPException(
            503,
            "Postback security not configured"
        )

    if not secret or not hmac.compare_digest(
        secret,
        configured_secret
    ):
        raise HTTPException(
            403,
            "Invalid postback secret"
        )

    if not ymid or len(ymid) > 120:
        raise HTTPException(
            400,
            "Invalid ymid"
        )

    if not telegram_id:
        raise HTTPException(
            400,
            "Telegram ID missing"
        )

    if zone_id != MONETAG_ZONE_ID:
        raise HTTPException(
            400,
            "Invalid zone"
        )

    if event_type not in ["impression", "click"]:
        raise HTTPException(
            400,
            "Invalid event type"
        )

    if reward_event_type not in ["valued", "non_valued"]:
        raise HTTPException(
            400,
            "Invalid reward event"
        )

    if (
        not math.isfinite(estimated_price)
        or estimated_price < 0
    ):
        raise HTTPException(
            400,
            "Invalid estimated price"
        )

    if request_var != MONETAG_REQUEST_VAR:
        raise HTTPException(
            400,
            "Invalid ad placement"
        )

    try:
        ad_session = db.query(
            models.MonetagPostback
        ).filter(
            models.MonetagPostback.ymid == ymid
        ).with_for_update().first()

        if not ad_session:
            raise HTTPException(
                404,
                "Ad session not found"
            )

        if ad_session.telegram_id != telegram_id:
            raise HTTPException(
                403,
                "Telegram ID mismatch"
            )

        if ad_session.zone_id != zone_id:
            raise HTTPException(
                403,
                "Zone mismatch"
            )

        if ad_session.request_var != request_var:
            raise HTTPException(
                403,
                "Placement mismatch"
            )

        # Save the latest event details
        ad_session.sub_zone_id = sub_zone_id
        ad_session.event_type = event_type
        ad_session.reward_event_type = reward_event_type
        ad_session.estimated_price = estimated_price

        # Reward only a valued impression, once per session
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
                raise HTTPException(
                    404,
                    "User unavailable"
                )

            user.balance = (
                float(user.balance or 0.0)
                + AD_REWARD
            )

            ad_session.rewarded = True
            ad_session.reward_amount = AD_REWARD

            db.add(models.Transaction(
                user_id=user.id,
                amount=AD_REWARD,
                transaction_type="ad_reward",
                description=f"Monetag rewarded ad: {ymid}"
            ))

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
        raise HTTPException(
            500,
            "Postback processing failed"
        )


# ==================================
# PUBLIC TASKS
# ==================================

@app.get("/api/tasks")
def get_tasks(
    db: Session = Depends(get_db)
):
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
            "reward": task.reward,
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
        raise HTTPException(
            404,
            "Task not found"
        )

    return {
        "id": task.id,
        "title": task.title,
        "description": task.description,
        "reward": task.reward,
        "task_type": task.task_type,
        "target_url": task.target_url
    }


# ==================================
# ADMIN: CREATE TASK
# ==================================

@app.post("/api/admin/tasks")
def create_task(
    data: TaskCreate,
    admin_key: str = Header(
        None,
        alias="X-Admin-Key"
    ),
    db: Session = Depends(get_db)
):
    verify_admin_key(admin_key)

    task = models.Task(
        title=data.title,
        description=data.description,
        reward=data.reward,
        task_type=data.task_type,
        target_url=(
            str(data.target_url)
            if data.target_url else None
        ),
        is_active=True
    )

    try:
        db.add(task)
        db.commit()
        db.refresh(task)
    except Exception:
        db.rollback()
        raise HTTPException(
            500,
            "Could not create task"
        )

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
    admin_key: str = Header(
        None,
        alias="X-Admin-Key"
    ),
    db: Session = Depends(get_db)
):
    verify_admin_key(admin_key)

    task = db.query(
        models.Task
    ).filter(
        models.Task.id == task_id
    ).first()

    if not task:
        raise HTTPException(
            404,
            "Task not found"
        )

    updates = data.model_dump(
        exclude_unset=True
    )

    for key, value in updates.items():
        setattr(task, key, value)

    try:
        db.commit()
        db.refresh(task)
    except Exception:
        db.rollback()
        raise HTTPException(
            500,
            "Could not update task"
        )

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
    admin_key: str = Header(
        None,
        alias="X-Admin-Key"
    ),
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
            "reward": task.reward,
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
        raise HTTPException(
            404,
            "Task not found"
        )

    existing = db.query(
        models.TaskSubmission
    ).filter(
        models.TaskSubmission.user_id == user.id,
        models.TaskSubmission.task_id == task.id,
        models.TaskSubmission.status.in_(
            ["pending", "approved"]
        )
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
        raise HTTPException(
            500,
            "Could not submit task"
        )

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
    admin_key: str = Header(
        None,
        alias="X-Admin-Key"
    ),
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
    admin_key: str = Header(
        None,
        alias="X-Admin-Key"
    ),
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
            raise HTTPException(
                404,
                "Submission not found"
            )

        if submission.status != "pending":
            raise HTTPException(
                409,
                "Submission already reviewed"
            )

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
            raise HTTPException(
                404,
                "User or task not found"
            )

        reward = float(task.reward)

        user.balance = (
            float(user.balance or 0.0)
            + reward
        )

        submission.status = "approved"

        db.add(models.Transaction(
            user_id=user.id,
            amount=reward,
            transaction_type="task_reward",
            description=f"Reward for task #{task.id}"
        ))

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
        raise HTTPException(
            500,
            "Could not approve submission"
        )


# ==================================
# ADMIN: REJECT SUBMISSION
# ==================================

@app.post("/api/admin/submissions/{submission_id}/reject")
def reject_submission(
    submission_id: int,
    admin_key: str = Header(
        None,
        alias="X-Admin-Key"
    ),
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
            raise HTTPException(
                404,
                "Submission not found"
            )

        if submission.status != "pending":
            raise HTTPException(
                409,
                "Submission already reviewed"
            )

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
        raise HTTPException(
            500,
            "Could not reject submission"
        )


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
