
from contextlib import asynccontextmanager
import secrets

from fastapi import FastAPI, Depends, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sqlalchemy.orm import Session

from database import Base, engine, get_db
import models
from auth import verify_telegram_init_data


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
            detail="Bot configuration missing"
        )

    if not telegram_user:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired Telegram authentication"
        )

    telegram_id = str(telegram_user["id"])

    user = (
        db.query(models.User)
        .filter(models.User.telegram_id == telegram_id)
        .first()
    )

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
    tasks = (
        db.query(models.Task)
        .filter(models.Task.is_active.is_(True))
        .all()
    )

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
