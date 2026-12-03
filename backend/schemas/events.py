from pydantic import BaseModel, Field


class AgentEvent(BaseModel):
    id: int
    task_id: str
    timestamp: str
    stage: str
    agent: str | None = None
    level: str
    message: str


class AgentEventListResponse(BaseModel):
    events: list[AgentEvent] = Field(default_factory=list)