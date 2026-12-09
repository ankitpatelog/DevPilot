# Deployment

This project should be deployed as two services. The Streamlit UI cannot run
as a Vercel page because Streamlit requires a long-running server process.

## Recommended layout

- **Backend:** deploy the FastAPI service on a container-capable host with a
  persistent disk, such as Render, Railway, Fly.io, or a VM. The existing
  `Dockerfile.backend` is the backend image.
- **Frontend:** deploy the Streamlit service on Streamlit Community Cloud or
  the same container-capable host. The existing `Dockerfile.frontend` is the
  frontend image.
- **Vercel:** the repository's Vercel configuration exposes the FastAPI
  function only. It does not serve the Streamlit UI.

## Backend service

Use this start command when deploying without Docker:

```text
uvicorn backend.main:app --host 0.0.0.0 --port $PORT
```

Set these environment variables in the backend service:

```text
LLM_API_KEY=<your-provider-key>
LLM_MODEL=<your-model>
CORS_ORIGINS=["https://<your-streamlit-host>"]
```

Keep `DATABASE_PATH` and `WORKSPACE_DIR` on the provider's persistent disk.
The backend also needs Git, and task execution that uses Docker requires a
host that permits Docker.

## Streamlit service

Start the UI with:

```text
streamlit run frontend/app.py --server.address=0.0.0.0 --server.port=$PORT --server.headless=true
```

Set this frontend environment variable to the public backend URL:

```text
BACKEND_API_URL=https://<your-backend-host>
```

Do not use `localhost` for this value after deployment.

## If using Vercel for the backend

Vercel can detect the FastAPI application in `api/index.py` as a Python
Function. Set the same backend environment variables in Vercel and use the
deployed Vercel URL as `BACKEND_API_URL` for Streamlit. This is suitable only
if the backend workload fits Vercel Function limits; SQLite/workspace data is
not durable there, and Docker-based tasks cannot run in the normal Python
Function runtime. For the complete application, use the container-capable
backend deployment described above.
