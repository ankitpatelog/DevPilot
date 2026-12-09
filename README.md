# DevPilot

## Screenshots

![DevPilot screenshot 1](<test images/Screenshot 2026-12-09 193542.png>)

![DevPilot screenshot 2](<test images/Screenshot 2026-12-09 193559.png>)

![DevPilot screenshot 3](<test images/Screenshot 2026-12-09 193616.png>)

![DevPilot screenshot 4](<test images/Screenshot 2026-12-09 193851.png>)

DevPilot is an AI software engineering workspace with a Streamlit frontend
and a FastAPI backend. It can connect to a public GitHub repository, browse
files, create engineering tasks, show agent activity, and review proposed
changes.

## Quick start

Clone the repository:

```bash
git clone https://github.com/ankitpatelog/DevPilot.git
cd DevPilot
```

Or fork [ankitpatelog/DevPilot](https://github.com/ankitpatelog/DevPilot) on
GitHub and clone your fork.

For local Python setup, Docker Desktop setup, environment variables, and
troubleshooting, read [SETUP.md](SETUP.md). For the complete data flow,
agent graph, task lifecycle, and code map, read [WORKING.md](WORKING.md).

## Run locally

Start the backend:

```bash
uvicorn backend.main:app --reload --port 8000
```

Start the frontend in another terminal:

```bash
BACKEND_API_URL=http://localhost:8000 streamlit run frontend/app.py
```

On Windows PowerShell, use:

```powershell
$env:BACKEND_API_URL="http://localhost:8000"
python -m streamlit run frontend/app.py
```

Open `http://localhost:8501` in your browser.

## Docker Desktop images

Prebuilt images are available on Docker Hub:

- [DevPilot backend image](https://hub.docker.com/repository/docker/ankitpatel21/devpilot-backend/general)
- [DevPilot frontend image](https://hub.docker.com/repository/docker/ankitpatel21/devpilot-frontend/general)

The frontend must be given the backend URL. Docker Desktop users can run the
images with the commands in [SETUP.md](SETUP.md).

## Project links

- [GitHub repository](https://github.com/ankitpatelog/DevPilot)
- [Setup guide](SETUP.md)
- [How DevPilot works](WORKING.md)
- [Contributing guide](CONTRIBUTING.md)
- [Architecture](docs/architecture.md)
- [Security notes](docs/security.md)

## Tests

The repository includes unit and integration tests.

Run all tests:

```bash
python -m pytest -q
```

Run only unit tests:

```bash
python -m pytest tests/unit -q
```

Run API and repository integration tests:

```bash
python -m pytest tests/integration/test_api.py tests/integration/test_repository_ingestion.py -q
```

Run Docker sandbox integration tests when Docker Desktop is running:

```bash
python -m pytest tests/integration/test_docker_runner_integration.py -q
```

### Test files

- `tests/integration/test_api.py` — health, repository, file, task, event,
  path safety, and patch endpoints.
- `tests/integration/test_repository_ingestion.py` — ingestion, indexing,
  code search, symbol search, architecture reports, and dependencies.
- `tests/integration/test_repository_flow.py` — repository workflow behavior.
- `tests/integration/test_docker_runner_integration.py` — Docker execution,
  isolation, read-only behavior, timeouts, and cleanup.
- `tests/unit/test_agent_workflow.py` — graph routing, retries, validation,
  and reviewer behavior.
- `tests/unit/test_llm_agents.py` — model-backed agent adapters and safety
  instructions without network calls.
- `tests/unit/test_repository_workflow.py` — context creation and proposal
  validation around the agent workflow.
- `tests/unit/test_task_workflow_integration.py` — task claiming, proposal
  persistence, failure states, and duplicate-run protection.
- `tests/unit/test_repository_tools.py` and `tests/unit/test_search_tools.py`
  — agent tool permissions, repository scoping, and search behavior.
- `tests/unit/test_downloader.py`, `test_github_client.py`, and
  `test_file_filter.py` — cloning, GitHub URL/API handling, and safe file
  filtering.
- `tests/unit/test_parser.py`, `test_symbol_extractor.py`, and
  `test_dependency_graph.py` — source parsing and dependency relationships.
- `tests/unit/test_scanner.py`, `test_project_detector.py`, and
  `test_report.py` — repository scanning, project detection, and reports.

## License

See the repository for licensing information.
