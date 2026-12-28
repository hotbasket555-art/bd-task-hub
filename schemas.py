
from pydantic import BaseModel, Field, HttpUrl
from typing import Optional


class TaskCreate(BaseModel):
    title: str = Field(min_length=3, max_length=150)
    description: Optional[str] = Field(
        default=None,
        max_length=2000
    )
    reward: float = Field(gt=0, le=10000)
    task_type: str = Field(
        default="normal",
        max_length=50
    )
    target_url: Optional[HttpUrl] = None


class TaskUpdate(BaseModel):
    title: Optional[str] = Field(
        default=None,
        min_length=3,
        max_length=150
    )
    description: Optional[str] = Field(
        default=None,
        max_length=2000
    )
    reward: Optional[float] = Field(
        default=None,
        gt=0,
        le=10000
    )
    is_active: Optional[bool] = None


class TaskSubmissionCreate(BaseModel):
    task_id: int = Field(gt=0)
    proof: Optional[str] = Field(
        default=None,
        max_length=2000
    )
