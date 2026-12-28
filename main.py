
from contextlib import asynccontextmanager

from fastapi import FastAPI, Depends, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session

from database import Base, engine, get_db
import models


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Automatically create database tables
    Base.metadata.create_all(bind=engine)
    yield


app = FastAPI(
    title="BD Task Hub API",
    description="Telegram Earning Mini App Backend",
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


@app.get("/")
def home():
    return {
        "status": "success",
        "app": "BD Task Hub",
        "message": "Backend is running"
    }


@app.get("/health")
def health():
    return {
        "status": "healthy",
        "service": "BD Task Hub"
    }


@app.get("/api/info")
def app_info():
    return {
        "name": "BD Task Hub",
        "platform": "Telegram Mini App",
        "backend": "FastAPI",
        "database": "PostgreSQL"
    }


@app.get("/api/tasks")
def get_tasks(db: Session = Depends(get_db)):
    tasks = (
        db.query(models.Task)
        .filter(models.Task.is_active == True)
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


@app.get("/api/task/{task_id}")
def get_task(task_id: int, db: Session = Depends(get_db)):
    task = (
        db.query(models.Task)
        .filter(
            models.Task.id == task_id,
            models.Task.is_active == True
        )
        .first()
    )

    if not task:
        raise HTTPException(
            status_code=404,
            detail="Task not found"
        )

    return {
        "id": task.id,
        "title": task.title,
        "description": task.description,
        "reward": task.reward,
        "task_type": task.task_type,
        "target_url": task.target_url
    }
