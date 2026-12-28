from schemas import TaskSubmissionCreateimport os
import hmac
from schemas import TaskCreate, TaskUpdate
from contextlib import asynccontextmanager
import secrets

from fastapi import FastAPI, Depends, HTTPException, Header
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sqlalchemy.orm import Session

from database import Base, engine, get_db
import models

from auth import verify_telegram_init_data
from security import create_access_token, verify_access_token


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    yield


app = FastAPI(
    title="BD Task Hub API",
    version="1.0.0",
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


def get_current_user(
    authorization: str = Header(None),
    db: Session = Depends(get_db)
):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=401,
            detail="Authentication required"
        )

    token = authorization[7:]
    user_id = verify_access_token(token)

    if not user_id:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired session"
        )

    user = db.query(models.User).filter(
        models.User.id == user_id
    ).first()

    if not user or user.is_banned:
        raise HTTPException(
            status_code=403,
            detail="Account unavailable"
        )

    return user


@app.get("/")
def home():
    return {
        "status": "success",
        "app": "BD Task Hub",
        "message": "Backend is running"
    }


@app.get("/health")
def health():
    return {"status": "healthy"}


@app.get("/api/info")
def app_info():
    return {
        "name": "BD Task Hub",
        "platform": "Telegram Mini App",
        "backend": "FastAPI"
    }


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
            status_code=500,
            detail="Authentication configuration missing"
        )

    if not telegram_user:
        raise HTTPException(
            status_code=401,
            detail="Invalid Telegram authentication"
        )

    telegram_id = str(telegram_user["id"])

    user = db.query(models.User).filter(
        models.User.telegram_id == telegram_id
    ).first()

    if user and user.is_banned:
        raise HTTPException(
            status_code=403,
            detail="Account suspended"
        )

    if not user:
        user = models.User(
            telegram_id=telegram_id,
            username=telegram_user.get("username"),
            first_name=telegram_user.get("first_name"),
            balance=0.0,
            referral_code=secrets.token_urlsafe(8)
        )

        db.add(user)
        db.commit()
        db.refresh(user)

    token = create_access_token(user.id)

    return {
        "status": "success",
        "access_token": token,
        "token_type": "bearer",
        "user": {
            "id": user.id,
            "telegram_id": user.telegram_id,
            "username": user.username,
            "first_name": user.first_name,
            "balance": user.balance,
            "referral_code": user.referral_code
        }
    }


@app.get("/api/me")
def my_profile(
    user: models.User = Depends(get_current_user)
):
    return {
        "status": "success",
        "user": {
            "id": user.id,
            "telegram_id": user.telegram_id,
            "username": user.username,
            "first_name": user.first_name,
            "balance": user.balance,
            "referral_code": user.referral_code
        }
    }


@app.get("/api/tasks")
def get_tasks(db: Session = Depends(get_db)):
    tasks = db.query(models.Task).filter(
        models.Task.is_active.is_(True)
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

def verify_admin_key(admin_key: str):
    secret = os.getenv("ADMIN_KEY")

    if not secret or len(secret) < 32:
        raise HTTPException(
            status_code=500,
            detail="Admin security is not configured"
        )

    if not admin_key or not hmac.compare_digest(
        admin_key,
        secret
    ):
        raise HTTPException(
            status_code=403,
            detail="Admin access denied"
        )


@app.post("/api/admin/tasks")
def create_task(
    data: TaskCreate,
    admin_key: str = Header(None, alias="X-Admin-Key"),
    db: Session = Depends(get_db)
):
    verify_admin_key(admin_key)

    task = models.Task(
        title=data.title,
        description=data.description,
        reward=data.reward,
        task_type=data.task_type,
        target_url=str(data.target_url) if data.target_url else None,
        is_active=True
    )

    db.add(task)
    db.commit()
    db.refresh(task)

    return {
        "status": "success",
        "message": "Task created",
        "task_id": task.id
    }


@app.patch("/api/admin/tasks/{task_id}")
def update_task(
    task_id: int,
    data: TaskUpdate,
    admin_key: str = Header(None, alias="X-Admin-Key"),
    db: Session = Depends(get_db)
):
    verify_admin_key(admin_key)

    task = db.query(models.Task).filter(
        models.Task.id == task_id
    ).first()

    if not task:
        raise HTTPException(
            status_code=404,
            detail="Task not found"
        )

    updates = data.dict(exclude_unset=True)

    for key, value in updates.items():
        setattr(task, key, value)

    db.commit()
    db.refresh(task)

    return {
        "status": "success",
        "message": "Task updated",
        "task_id": task.id
    }


@app.get("/api/admin/tasks")
def admin_tasks(
    admin_key: str = Header(None, alias="X-Admin-Key"),
    db: Session = Depends(get_db)
):
    verify_admin_key(admin_key)

    tasks = db.query(models.Task).all()

    return [
        {
            "id": task.id,
            "title": task.title,
            "reward": task.reward,
            "is_active": task.is_active
        }
        for task in tasks
    ]

@app.post("/api/tasks/submit")
def submit_task(
    data: TaskSubmissionCreate,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    task = db.query(models.Task).filter(
        models.Task.id == data.task_id,
        models.Task.is_active.is_(True)
    ).first()

    if not task:
        raise HTTPException(404, "Task not found")

    existing = db.query(models.TaskSubmission).filter(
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

    db.add(submission)
    db.commit()
    db.refresh(submission)

    return {
        "status": "success",
        "message": "Task submitted for review",
        "submission_id": submission.id
    }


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
            raise HTTPException(
                409,
                "Submission already reviewed"
            )

        user = db.query(models.User).filter(
            models.User.id == submission.user_id
        ).with_for_update().first()

        task = db.query(models.Task).filter(
            models.Task.id == submission.task_id
        ).first()

        if not user or not task:
            raise HTTPException(
                404,
                "User or task not found"
            )

        reward = task.reward

        user.balance = (user.balance or 0) + reward
        submission.status = "approved"

        transaction = models.Transaction(
            user_id=user.id,
            amount=reward,
            transaction_type="task_reward",
            description=f"Reward for task #{task.id}"
        )

        db.add(transaction)
        db.commit()

        return {
            "status": "success",
            "message": "Task approved",
            "reward": reward
        }

    except Exception:
        db.rollback()
        raise


@app.post("/api/admin/submissions/{submission_id}/reject")
def reject_submission(
    submission_id: int,
    admin_key: str = Header(None, alias="X-Admin-Key"),
    db: Session = Depends(get_db)
):
    verify_admin_key(admin_key)

    submission = db.query(
        models.TaskSubmission
    ).filter(
        models.TaskSubmission.id == submission_id
    ).with_for_update().first()

    if not submission:
        raise HTTPException(404, "Submission not found")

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
        "balance": user.balance,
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
