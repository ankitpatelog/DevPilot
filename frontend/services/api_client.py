import os
from typing import Any

import requests


class APIClientError(Exception):
    """A user-facing error returned by the API client."""


class APIClient:
    """
    Client for the FastAPI backend.

    All frontend HTTP communication should go through this class.
    """

    def __init__(
        self,
        base_url: str | None = None,
        timeout: tuple[float, float] = (5.0, 30.0),
    ) -> None:
        configured_url = base_url or os.getenv(
            "BACKEND_API_URL",
            "http://localhost:8000",
        )

        self.base_url = configured_url.rstrip("/")
        self.timeout = timeout

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
    ) -> Any:
        url = f"{self.base_url}{path}"

        try:
            response = requests.request(
                method=method,
                url=url,
                params=params,
                json=json,
                timeout=self.timeout,
            )
        except requests.Timeout as exc:
            raise APIClientError(
                "The backend did not respond in time. Please try again."
            ) from exc
        except requests.ConnectionError as exc:
            raise APIClientError(
                f"Cannot connect to the backend at {self.base_url}. "
                "Make sure FastAPI is running."
            ) from exc
        except requests.RequestException as exc:
            raise APIClientError(
                "A network error occurred while contacting the backend."
            ) from exc

        if not response.ok:
            message = self._extract_error_message(response)
            raise APIClientError(
                f"Backend error ({response.status_code}): {message}"
            )

        if response.status_code == 204 or not response.content:
            return None

        try:
            return response.json()
        except ValueError as exc:
            raise APIClientError(
                "The backend returned an invalid JSON response."
            ) from exc

    @staticmethod
    def _extract_error_message(response: requests.Response) -> str:
        """Extract a readable error from a FastAPI-style response."""
        try:
            body = response.json()
        except ValueError:
            return response.text[:500] or "Unknown error"

        if isinstance(body, dict):
            detail = body.get("detail", body.get("message", body))

            if isinstance(detail, str):
                return detail

            return str(detail)

        return str(body)

    # -------------------------------------------------
    # Health
    # -------------------------------------------------

    def health(self) -> dict[str, Any]:
        return self._request("GET", "/health")

    # -------------------------------------------------
    # Repositories
    # -------------------------------------------------

    def connect_repository(self, url: str) -> dict[str, Any]:
        return self._request(
            "POST",
            "/repositories/connect",
            json={"url": url},
        )

    def get_repository(self, repository_id: str) -> dict[str, Any]:
        return self._request(
            "GET",
            f"/repositories/{repository_id}",
        )

    def get_repository_tree(
        self,
        repository_id: str,
        path: str = "",
    ) -> dict[str, Any]:
        return self._request(
            "GET",
            f"/repositories/{repository_id}/tree",
            params={"path": path},
        )

    def get_repository_file(
        self,
        repository_id: str,
        path: str,
    ) -> dict[str, Any]:
        return self._request(
            "GET",
            f"/repositories/{repository_id}/file",
            params={"path": path},
        )

    # -------------------------------------------------
    # Tasks
    # -------------------------------------------------

    def create_task(
        self,
        *,
        repository_id: str,
        description: str,
        task_type: str,
        target_files: list[str],
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            "/tasks",
            json={
                "repository_id": repository_id,
                "description": description,
                "task_type": task_type,
                "target_files": target_files,
            },
        )

    def get_task(self, task_id: str) -> dict[str, Any]:
        return self._request("GET", f"/tasks/{task_id}")

    def get_task_events(
        self,
        task_id: str,
        after: int = 0,
    ) -> dict[str, Any]:
        return self._request(
            "GET",
            f"/tasks/{task_id}/events",
            params={"after": after},
        )

    # -------------------------------------------------
    # Patches
    # -------------------------------------------------

    def get_task_diff(self, task_id: str) -> dict[str, Any]:
        return self._request(
            "GET",
            f"/tasks/{task_id}/diff",
        )

    def approve_task(self, task_id: str) -> dict[str, Any]:
        return self._request(
            "POST",
            f"/tasks/{task_id}/approve",
        )

    def reject_task(self, task_id: str) -> dict[str, Any]:
        return self._request(
            "POST",
            f"/tasks/{task_id}/reject",
        )