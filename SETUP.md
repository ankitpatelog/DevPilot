# Setup Guide

## Option 1: GitHub clone or fork

Clone the original repository:

```bash
git clone https://github.com/ankitpatelog/DevPilot.git
cd DevPilot
```

Or select **Fork** on GitHub, then clone your fork:

```bash
git clone https://github.com/YOUR_USERNAME/DevPilot.git
cd DevPilot
```

Create and activate a virtual environment:

```bash
python -m venv venv
```

Windows PowerShell:

```powershell
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

macOS/Linux:

```bash
source venv/bin/activate
pip install -r requirements.txt
```

Set the backend environment variables before starting the services:

```text
LLM_API_KEY=your_provider_key
LLM_MODEL=your_model_name
```

Start the backend in one terminal:

```bash
uvicorn backend.main:app --reload --port 8000
```

Start the Streamlit frontend in a second terminal.

Windows PowerShell:

```powershell
$env:BACKEND_API_URL="http://localhost:8000"
python -m streamlit run frontend/app.py
```

macOS/Linux:

```bash
BACKEND_API_URL=http://localhost:8000 python -m streamlit run frontend/app.py
```

Open `http://localhost:8501`.

## Option 2: Docker Desktop images

Install and start Docker Desktop, then pull the images:

```bash
docker pull ankitpatel21/devpilot-backend:1.0
docker pull ankitpatel21/devpilot-frontend:1.0
```

Create local data folders:

```bash
mkdir data
mkdir workspaces
```

Start the backend:

```bash
docker run -d --name devpilot-backend -p 8000:8000 \
  -e LLM_API_KEY=your_provider_key \
  -e LLM_MODEL=your_model_name \
  -e DATABASE_PATH=/app/data/engineering.db \
  -e WORKSPACE_DIR=/app/workspaces \
  -e CORS_ORIGINS='["http://localhost:8501"]' \
  -v "${PWD}/data:/app/data" \
  -v "${PWD}/workspaces:/app/workspaces" \
  ankitpatel21/devpilot-backend:1.0
```

Start the frontend:

```bash
docker run -d --name devpilot-frontend -p 8501:8501 \
  -e BACKEND_API_URL=http://host.docker.internal:8000 \
  ankitpatel21/devpilot-frontend:1.0
```

On Windows PowerShell, use `${PWD}` as shown. On macOS/Linux, replace it with
the absolute path to this project directory if needed.

Open `http://localhost:8501`.

Check the backend directly at `http://localhost:8000/health`. It should return
`{"status":"healthy"}`.

Stop and remove the containers when finished:

```bash
docker stop devpilot-frontend devpilot-backend
docker rm devpilot-frontend devpilot-backend
```

## Docker Compose alternative

From the repository root, run:

```bash
docker compose up --build
```

Then open `http://localhost:8501`.

## Environment variables

| Variable | Required | Description |
| --- | --- | --- |
| `LLM_API_KEY` | For AI tasks | Provider API key |
| `LLM_MODEL` | No | Model name used by the backend |
| `BACKEND_API_URL` | Frontend | Public or local FastAPI URL |
| `DATABASE_PATH` | No | SQLite database location |
| `WORKSPACE_DIR` | No | Repository workspace location |
| `CORS_ORIGINS` | No | JSON list of allowed frontend origins |

Never commit `.env` or API keys to GitHub.
