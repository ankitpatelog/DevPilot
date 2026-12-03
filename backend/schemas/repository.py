from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class RepositoryConnectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = Field(min_length=1, max_length=2048)


class ProjectMetadata(BaseModel):
    languages: list[str] = Field(default_factory=list)
    frameworks: list[str] = Field(default_factory=list)
    package_managers: list[str] = Field(default_factory=list)
    test_frameworks: list[str] = Field(default_factory=list)
    build_tools: list[str] = Field(default_factory=list)
    entry_points: list[str] = Field(default_factory=list)
    total_files: int | None = None
    evidence: dict[str, list[str]] = Field(default_factory=dict)


class RepositoryResponse(BaseModel):
    id: str
    name: str
    url: str
    status: str
    commit_sha: str | None = None
    error: str | None = None
    project_metadata: ProjectMetadata = Field(
        default_factory=ProjectMetadata
    )


class RepositoryEntry(BaseModel):
    name: str
    path: str
    type: Literal["file", "directory"]


class RepositoryTreeResponse(BaseModel):
    path: str
    entries: list[RepositoryEntry]


class RepositoryFileResponse(BaseModel):
    path: str
    content: str
    language: str
    size_bytes: int
    hash: str