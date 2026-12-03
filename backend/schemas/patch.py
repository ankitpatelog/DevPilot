from pydantic import BaseModel, Field


class FilePatch(BaseModel):
    path: str
    diff: str


class TestResultResponse(BaseModel):
    status: str
    summary: str | None = None
    logs: str | None = None


class PatchResponse(BaseModel):
    status: str
    files: list[FilePatch] = Field(default_factory=list)
    test_results: TestResultResponse | None = None
    review_findings: list[str] = Field(default_factory=list)