from enum import Enum

from pydantic import BaseModel, ConfigDict, Field


class TaskType(str, Enum):
    BUG_FIX = "BUG_FIX"
    FILE_IMPROVEMENT = "FILE_IMPROVEMENT"
    FEATURE_IMPLEMENTATION = "FEATURE_IMPLEMENTATION"
    CODE_REFACTOR = "CODE_REFACTOR"
    CODE_OPTIMIZATION = "CODE_OPTIMIZATION"


class EngineeringTaskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repository_id: str = Field(min_length=1, max_length=100)
    description: str = Field(min_length=1, max_length=20_000)
    task_type: TaskType
    target_files: list[str] = Field(default_factory=list, max_length=50)


class TaskPlan(BaseModel):
    summary: str | None = None
    steps: list[str] = Field(default_factory=list)
    acceptance_criteria: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)


class EngineeringTaskResponse(BaseModel):
    id: str
    repository_id: str
    description: str
    task_type: TaskType
    target_files: list[str]
    status: str
    current_agent: str | None = None
    error: str | None = None
    plan: TaskPlan | None = None