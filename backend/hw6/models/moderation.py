from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


class TaskCreated(BaseModel):
    task_id: int
    status: Literal["pending"] = "pending"


class ModerationResult(BaseModel):
    task_id: int
    status: Literal["pending", "completed", "failed"]
    is_violation: bool | None
    error_message: str | None


class ModerationEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_id: UUID
    task_id: int = Field(strict=True, gt=0, le=2_147_483_647)
    item_id: int = Field(strict=True, gt=0, le=2_147_483_647)
    created_at: AwareDatetime
