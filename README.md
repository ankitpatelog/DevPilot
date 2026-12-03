"# DevPilot" 
python -m streamlit run frontend/app.py
uvicorn backend.main:app --reload --port 8000

<!-- tests -->
python -m pytest tests/integration/test_api.py -v




set "DEVPILOT_TEST_IMAGE=python@sha256:7032841967d07aa3353905945dc186901c89b6b319c61425f4439f677a4a8a34"
python -m pytest tests/integration/test_docker_runner_integration.py -v






subsegment --> 01
14. Backend API contract
To make this frontend and the future FastAPI backend work together, implement the following responses.

Health
GET /health
JSON

{
  "status": "healthy"
}
Connect repository
POST /repositories/connect
Request:

JSON

{
  "url": "https://github.com/example/project"
}
Response:

JSON

{
  "id": "repo_001",
  "status": "pending"
}
The endpoint should return promptly and perform the clone/indexing work in the background.

Repository details
GET /repositories/repo_001
JSON

{
  "id": "repo_001",
  "name": "project",
  "url": "https://github.com/example/project",
  "status": "ready",
  "commit_sha": "abc123",
  "error": null,
  "project_metadata": {
    "languages": ["Python"],
    "frameworks": ["FastAPI"],
    "test_frameworks": ["pytest"],
    "total_files": 42
  }
}
Directory listing
GET /repositories/repo_001/tree?path=
JSON

{
  "path": "",
  "entries": [
    {
      "name": "backend",
      "path": "backend",
      "type": "directory"
    },
    {
      "name": "README.md",
      "path": "README.md",
      "type": "file"
    }
  ]
}
A request for path=backend returns only that directory’s immediate children.

File content
GET /repositories/repo_001/file?path=README.md
JSON

{
  "path": "README.md",
  "content": "# Project\n",
  "language": "markdown",
  "size_bytes": 10,
  "hash": "example-hash"
}
The backend must validate paths and reject traversal and unsafe symlinks.

Create task
POST /tasks
Request:

JSON

{
  "repository_id": "repo_001",
  "description": "Fix the error handling.",
  "task_type": "BUG_FIX",
  "target_files": ["backend/main.py"]
}
Response:

JSON

{
  "id": "task_001",
  "status": "pending"
}
Task status and plan
GET /tasks/task_001
JSON

{
  "id": "task_001",
  "status": "running",
  "current_agent": "planner",
  "error": null,
  "plan": {
    "summary": "Improve error handling.",
    "steps": [
      "Inspect the current implementation.",
      "Update the error handling.",
      "Run relevant tests."
    ],
    "acceptance_criteria": [
      "Errors are handled consistently."
    ],
    "risks": [
      "Existing error messages may change."
    ]
  }
}
plan may be null while the planner is still working.

Task events
GET /tasks/task_001/events?after=0
JSON

{
  "events": [
    {
      "id": 1,
      "timestamp": "2025-01-01T12:00:00Z",
      "stage": "planning",
      "agent": "planner",
      "level": "info",
      "message": "Creating an implementation plan."
    }
  ]
}
Event IDs must be increasing integers. The endpoint should return events whose IDs are greater than after.

Diff
GET /tasks/task_001/diff
Before a patch exists:

JSON

{
  "status": "pending",
  "files": [],
  "test_results": {},
  "review_findings": []
}
When ready for approval:

JSON

{
  "status": "awaiting_approval",
  "files": [
    {
      "path": "backend/main.py",
      "diff": "--- a/backend/main.py\n+++ b/backend/main.py\n@@ -1 +1 @@\n-old\n+new"
    }
  ],
  "test_results": {
    "status": "passed",
    "summary": "All relevant tests passed.",
    "logs": "2 passed"
  },
  "review_findings": [
    "No critical issues found."
  ]
}
Approval and rejection
text

POST /tasks/{id}/approve
POST /tasks/{id}/reject
The backend must check that the patch is eligible for the requested transition. Approval should only apply the validated patch to the designated working repository.

Step checklist
Step	File	Included
1.1	state.py, app.py	Session state and main layout
1.2	services/api_client.py	API calls, timeouts and errors
1.3	components/repository_view.py	Connect form and status polling
1.4	components/file_explorer.py	Lazy directory browsing and filename filter
1.5	components/code_viewer.py	Read-only code and metadata
1.6	components/task_panel.py	Task creation form
1.7	components/agent_activity.py	Incremental event polling
1.8	components/plan_viewer.py	Plan, criteria and risks
1.9	components/diff_viewer.py	Diff, tests, review and approval