"""
Lifecycle state for a single future sandbox execution.

This module is an in-memory state model only. It does not create or remove
containers, execute commands, persist state, or enforce Docker isolation.

Trusted orchestration must drive transitions based on actual container and
cleanup results.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional


class SandboxState(str, Enum):
    CREATED = "created"
    STARTING = "starting"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    TIMED_OUT = "timed_out"
    CANCELLED = "cancelled"


class CleanupState(str, Enum):
    NOT_STARTED = "not_started"
    IN_PROGRESS = "in_progress"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


TERMINAL_STATES = frozenset(
    {
        SandboxState.SUCCEEDED,
        SandboxState.FAILED,
        SandboxState.TIMED_OUT,
        SandboxState.CANCELLED,
    }
)

_ALLOWED_TRANSITIONS = {
    SandboxState.CREATED: frozenset(
        {
            SandboxState.STARTING,
            SandboxState.FAILED,
            SandboxState.CANCELLED,
        }
    ),
    SandboxState.STARTING: frozenset(
        {
            SandboxState.RUNNING,
            SandboxState.FAILED,
            SandboxState.TIMED_OUT,
            SandboxState.CANCELLED,
        }
    ),
    SandboxState.RUNNING: frozenset(
        {
            SandboxState.SUCCEEDED,
            SandboxState.FAILED,
            SandboxState.TIMED_OUT,
            SandboxState.CANCELLED,
        }
    ),
}

_ALLOWED_CLEANUP_TRANSITIONS = {
    CleanupState.NOT_STARTED: frozenset({CleanupState.IN_PROGRESS}),
    CleanupState.IN_PROGRESS: frozenset(
        {CleanupState.SUCCEEDED, CleanupState.FAILED}
    ),
    # A failed cleanup may be retried.
    CleanupState.FAILED: frozenset({CleanupState.IN_PROGRESS}),
}


class SandboxLifecycleError(RuntimeError):
    """Raised when an invalid lifecycle transition is requested."""


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class LifecycleEvent:
    timestamp: datetime
    category: str
    value: str


@dataclass
class SandboxLifecycle:
    """
    Track one sandbox execution and its cleanup.

    This object is intentionally not thread-safe or persistent. A future
    runner must serialize transitions and persist recovery information before
    creating Docker resources.
    """

    run_id: str
    state: SandboxState = field(
        default=SandboxState.CREATED,
        init=False,
    )
    cleanup_state: CleanupState = field(
        default=CleanupState.NOT_STARTED,
        init=False,
    )
    _events: List[LifecycleEvent] = field(
        default_factory=list,
        init=False,
        repr=False,
    )

    def __post_init__(self) -> None:
        if not isinstance(self.run_id, str) or not self.run_id.strip():
            raise ValueError("run_id must be a non-empty string")

        if self.run_id != self.run_id.strip():
            raise ValueError("run_id must not have surrounding whitespace")

        if len(self.run_id) > 128 or "\x00" in self.run_id:
            raise ValueError("run_id is invalid")

        self._record("run", self.state.value)

    @property
    def is_terminal(self) -> bool:
        return self.state in TERMINAL_STATES

    @property
    def is_fully_finished(self) -> bool:
        """
        A terminal run is fully finished only after successful cleanup.
        """
        return (
            self.is_terminal
            and self.cleanup_state == CleanupState.SUCCEEDED
        )

    @property
    def events(self) -> tuple[LifecycleEvent, ...]:
        """Return an immutable copy of recorded lifecycle events."""
        return tuple(self._events)

    def transition(self, new_state: SandboxState) -> None:
        if not isinstance(new_state, SandboxState):
            raise ValueError("new_state must be a SandboxState")

        allowed = _ALLOWED_TRANSITIONS.get(self.state, frozenset())

        if new_state not in allowed:
            raise SandboxLifecycleError(
                f"cannot transition run from {self.state.value} "
                f"to {new_state.value}"
            )

        self.state = new_state
        self._record("run", new_state.value)

    def transition_cleanup(self, new_state: CleanupState) -> None:
        if not isinstance(new_state, CleanupState):
            raise ValueError("new_state must be a CleanupState")

        if not self.is_terminal:
            raise SandboxLifecycleError(
                "cleanup can be recorded only after the run is terminal"
            )

        allowed = _ALLOWED_CLEANUP_TRANSITIONS.get(
            self.cleanup_state,
            frozenset(),
        )

        if new_state not in allowed:
            raise SandboxLifecycleError(
                f"cannot transition cleanup from {self.cleanup_state.value} "
                f"to {new_state.value}"
            )

        self.cleanup_state = new_state
        self._record("cleanup", new_state.value)

    def to_dict(self) -> Dict[str, Any]:
        """Return a JSON-compatible snapshot without command output."""
        return {
            "run_id": self.run_id,
            "state": self.state.value,
            "cleanup_state": self.cleanup_state.value,
            "is_terminal": self.is_terminal,
            "is_fully_finished": self.is_fully_finished,
            "events": [
                {
                    "timestamp": event.timestamp.isoformat(),
                    "category": event.category,
                    "value": event.value,
                }
                for event in self._events
            ],
        }

    def _record(self, category: str, value: str) -> None:
        self._events.append(
            LifecycleEvent(
                timestamp=_utc_now(),
                category=category,
                value=value,
            )
        )