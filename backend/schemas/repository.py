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
    
class CodeSearchResult(BaseModel):
    path: str
    score: float


class CodeSearchResponse(BaseModel):
    results: list[CodeSearchResult] = Field(default_factory=list)


class SymbolSearchResult(BaseModel):
    file_path: str
    language: str
    name: str
    qualified_name: str
    symbol_type: Literal["class", "function", "method"]
    line: int
    end_line: int
    class_name: str | None = None
    is_async: bool | None = None


class SymbolSearchResponse(BaseModel):
    results: list[SymbolSearchResult] = Field(default_factory=list)


class ReportFinding(BaseModel):
    name: str
    evidence: list[str]


class ArchitectureReportResponse(BaseModel):
    repository_id: str
    commit_sha: str
    total_files: int
    languages: list[ReportFinding]
    frameworks: list[ReportFinding]
    package_managers: list[ReportFinding]
    test_frameworks: list[ReportFinding]
    build_tools: list[ReportFinding]
    entry_points: list[str]
    
class DependencyParseIssue(BaseModel):
    path: str
    status: Literal["error", "partial"]


class DependencyResponse(BaseModel):
    repository_id: str
    commit_sha: str
    path: str

    # Files directly imported by the requested file.
    dependencies: list[str] = Field(default_factory=list)

    # Files that directly import the requested file.
    importers: list[str] = Field(default_factory=list)

    # Direct and indirect importers that might be affected by a change.
    affected_files: list[str] = Field(default_factory=list)

    unresolved_import_count: int = 0
    parse_issues: list[DependencyParseIssue] = Field(
        default_factory=list
    )
    
    
class ContextPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task: str = Field(min_length=1, max_length=20_000)
    target_file: str | None = Field(default=None, max_length=4096)
    max_context_tokens: int = Field(default=4_000, ge=1, le=20_000)
    max_candidate_files: int = Field(default=20, ge=1, le=100)


class ContextCandidate(BaseModel):
    path: str
    score: int
    reasons: list[str]


class ContextPreviewResponse(BaseModel):
    repository_id: str
    commit_sha: str
    task: str
    target_file: str | None
    repository_text: str
    token_count: int
    candidates: list[ContextCandidate]
    included_labels: list[str]
    truncated_labels: list[str]
    omitted_labels: list[str]
    duplicate_labels: list[str]
    warnings: list[str]