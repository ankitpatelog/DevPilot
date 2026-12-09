# How DevPilot Works

DevPilot is a Streamlit client for a FastAPI service that ingests public GitHub
repositories, builds a searchable local representation, runs a guarded
multi-agent workflow, and presents a proposed one-file change for review. The
system deliberately separates model suggestions from file modification.

## System map

```mermaid
flowchart LR
    User[User browser] --> UI[Streamlit frontend]
    UI -->|HTTP requests| API[FastAPI backend]
    API --> DB[(SQLite database)]
    API --> WS[(Workspace files)]
    API --> GH[GitHub public repository]
    API --> IDX[Scanner, parser, indexer]
    API --> WF[Multi-agent workflow]
    WF --> LLM[Configured LLM provider]
    WF --> SANDBOX[Optional Docker test sandbox]
    WF --> PROP[Validated proposal store]
    UI -->|poll status/events/diff| API
```

The backend owns repository identity, commit selection, filesystem paths,
tool permissions, task state, and proposal validation. The model receives
selected context and produces text or a structured proposal, but it cannot
choose another repository, directly write files, choose arbitrary commands,
or approve its own change.

## Startup and lifecycle

`backend/main.py` creates the FastAPI application, registers CORS and the
repository, file, task, patch, and intelligence routers, and installs the
exception handlers. During application startup it creates the configured
workspace directory, initializes SQLite tables, and marks previously running
work as interrupted.

The Streamlit entry point is `frontend/app.py`. It keeps only UI selections
such as the selected repository and task in Streamlit session state. Durable
repository, task, event, index, and proposal data belongs to the backend.

## Repository ingestion flow

```mermaid
sequenceDiagram
    participant U as User
    participant S as Streamlit
    participant A as FastAPI
    participant D as SQLite
    participant G as GitHub
    participant W as Workspace
    participant I as Indexer

    U->>S: Submit public GitHub URL
    S->>A: POST /repositories/connect
    A->>D: Create pending repository UUID
    A-->>S: Return repository record
    A->>G: Read public metadata and clone repository
    G-->>W: Repository checkout
    A->>W: Scan and filter safe files
    A->>I: Parse source, symbols, imports, dependencies
    I->>D: Save file records and searchable indexes
    A->>D: Save project metadata and commit SHA
    A->>D: Mark repository ready or failed
    S->>A: Poll GET /repositories/{id}
    A-->>S: Status and metadata
```

1. `repository_routes.py` validates the GitHub URL and creates a pending
   repository row.
2. FastAPI schedules `clone_repository()` as an in-process background task.
3. The downloader clones the requested public repository into
   `WORKSPACE_DIR/repos/{repository_id}` and records the commit.
4. The scanner applies the file filter: source files and useful project
   metadata are retained while secrets, binaries, ignored directories,
   oversized files, unsafe paths, and unsafe symlinks are excluded.
5. Project detection identifies languages, frameworks, test frameworks, and
   build tools.
6. The indexer stores file metadata, parsed symbols, imports, code search
   content, and dependency relationships in SQLite.
7. The repository is marked `ready` only after ingestion and indexing succeed.

## Read and intelligence flow

The frontend lazily calls these backend capabilities after a repository is
ready:

- `GET /repositories/{id}/tree` lists a safe directory view.
- `GET /repositories/{id}/file` returns safe text file content and metadata.
- `GET /repositories/{id}/search` searches indexed code.
- `GET /repositories/{id}/symbols` searches indexed symbols.
- `GET /repositories/{id}/report` returns an architecture report.
- `GET /repositories/{id}/dependencies` returns dependency relationships.
- `POST /repositories/{id}/context` previews task context selection.

Repository paths are resolved against the registered workspace. Traversal,
unknown files, excluded files, and unsafe symlinks are rejected before content
is returned to the frontend or an agent.

## The seven-agent graph

The graph is implemented in `backend/agents/workflow.py` with LangGraph. Every
agent receives a copy of the current `AgentState` and returns only its state
update. The state carries the task, repository context, analysis, research,
plan, proposal, test status, review, and retry counters.

```mermaid
flowchart TD
    Start([START]) --> Analyst[Repository analyst\nunderstands structure and task]
    Analyst --> Researcher[Researcher\nfinds relevant evidence and patterns]
    Researcher --> Planner[Planner\ncreates implementation plan]
    Planner --> Coder[Coder\nreturns one structured proposal]
    Coder --> Tester[Tester\nruns trusted test function]
    Tester -->|failed and retry available| Debugger[Debugger\nrevises proposal]
    Debugger --> Tester
    Tester -->|passed, not_run, or retries exhausted| Reviewer[Reviewer\nreviews proposal and evidence]
    Reviewer --> End([END])
```

### Agent responsibilities

- **Repository analyst:** explains the repository and task using the supplied
  context.
- **Researcher:** identifies relevant implementation evidence, dependencies,
  and conventions.
- **Planner:** turns the task and evidence into an ordered plan with risks and
  acceptance criteria.
- **Coder:** proposes exactly one create, replace, or delete operation using
  the required JSON shape.
- **Tester:** is trusted backend code, not free-form model output. It returns
  `passed`, `failed`, or `not_run` with a summary.
- **Debugger:** receives a failed test result and produces a revised proposal
  when the retry limit allows it.
- **Reviewer:** evaluates the final proposal, test result, and workflow output.

All text outputs must be non-empty. Tester results are normalized and invalid
or contradictory results fail the workflow instead of being treated as a
passing test. The retry limit is bounded from zero through three attempts.

## Context and tool boundary

`repository_workflow.py` builds context from the current indexed commit using
the context builder and retriever. The context can include target files,
direct dependencies, importers, related tests, documentation, symbol matches,
and search results, subject to configured limits.

The trusted controller registers repository-bound tools in `ToolRegistry`.
The model cannot supply a different repository ID or bypass the registry. The
coder and debugger responses are parsed as JSON and passed through the
`propose_file_change` tool, which validates the operation, relative path,
content, repository, and base commit before a proposal is accepted.

## Task flow and events

```mermaid
sequenceDiagram
    participant S as Streamlit
    participant A as FastAPI
    participant D as SQLite
    participant W as Workflow
    participant P as Proposal store

    S->>A: POST /tasks
    A->>D: Insert pending task
    A->>D: Emit queued event
    A-->>S: Return task ID
    A->>W: Run in-process background task
    W->>D: Emit workflow events
    W->>P: Save validated proposal and test result
    P->>D: Mark task proposed
    S->>A: Poll GET /tasks/{id}
    S->>A: GET /tasks/{id}/events?after=n
    S->>A: GET /tasks/{id}/diff
```

Task creation requires a ready repository. The current first integration
supports at most one target file. A task becomes `proposed` when the workflow
produces a validated proposal; no repository file is changed at this stage.
If the workflow raises an exception, the task becomes `failed` and the
frontend receives a safe error message while details remain in backend logs.

FastAPI `BackgroundTasks` are in-process and are not a durable queue. A
backend restart can interrupt work, which is why startup marks pending and
running work as interrupted.

## Testing and approval boundary

The diff endpoint exposes the proposed change, test result, and review
findings. `POST /tasks/{id}/approve` performs the server-side approval checks
and applies the validated replacement only when the task, repository, base
commit, content hashes, and proposal state are valid. Rejection discards the
proposal state without applying a change.

The normal task tester is `not_run` unless `SANDBOX_IMAGE` is configured. When
configured, trusted backend code selects the image and pytest command, runs it
through the Docker execution policy, enforces timeouts and filesystem rules,
and maps the result into the graph. The model never chooses the image or shell
command.

## Deployment implications

The Streamlit frontend and FastAPI backend are separate processes. The
frontend calls the backend using `BACKEND_API_URL`. The backend requires a
persistent location for SQLite and workspaces, Git for cloning, and Docker
access if sandbox testing is enabled. See [SETUP.md](SETUP.md) for local and
Docker Desktop usage.

## Main code map

| Area | Location | Responsibility |
| --- | --- | --- |
| Streamlit UI | `frontend/` | Pages, controls, session state, API client |
| FastAPI app | `backend/main.py` | Application setup, middleware, lifecycle |
| HTTP routes | `backend/api/` | Repository, file, task, patch, intelligence endpoints |
| Repository ingestion | `backend/repository/` | GitHub, download, scan, parse, index, reports |
| Agent graph | `backend/agents/workflow.py` | State graph, routing, validation |
| Workflow integration | `backend/agents/repository_workflow.py` | Context and proposal-tool boundary |
| Task execution | `backend/tasks/` | Background tasks, events, proposals, approval |
| Persistence | `backend/database/` | SQLite connection, schema, lifecycle |
| Context selection | `backend/context/` | Relevant files, dependencies, token limits |
| Security controls | `backend/core/`, `backend/tools/` | Exceptions, policies, registry, safe paths |
