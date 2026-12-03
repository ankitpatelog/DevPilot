"""
Validated policy for future Docker sandbox execution.

This module does not start containers, access Docker, mount directories, or
execute repository code.

Trusted backend code must select the container image and construct the policy.
Do not allow an LLM or repository instructions to override these settings.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict


# Require immutable image references rather than mutable tags such as :latest.
# Examples:
#   python@sha256:<64 hex characters>
#   registry.example.com/team/python@sha256:<64 hex characters>
_IMAGE_PATTERN = re.compile(
    r"^[a-z0-9][a-z0-9._:/-]*@sha256:[0-9a-f]{64}$"
)


def _require_int(
    name: str,
    value: int,
    *,
    minimum: int,
    maximum: int,
) -> int:
    # bool is a subclass of int in Python, but is not a valid numeric limit.
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer")

    if not minimum <= value <= maximum:
        raise ValueError(
            f"{name} must be between {minimum} and {maximum}"
        )

    return value


@dataclass(frozen=True)
class ExecutionPolicy:
    """
    Resource and isolation requirements for one future sandbox container.

    An image digest pins the image bytes, but does not establish that the image
    is safe or trusted. Trusted application configuration must select an
    approved image.
    """

    image: str

    timeout_seconds: int = 60
    memory_mb: int = 512
    cpus: int = 1
    pids_limit: int = 128
    tmpfs_mb: int = 128
    max_output_bytes: int = 1_000_000

    def __post_init__(self) -> None:
        if not isinstance(self.image, str):
            raise ValueError("image must be a string")

        if not _IMAGE_PATTERN.fullmatch(self.image):
            raise ValueError(
                "image must be a lowercase image reference pinned by "
                "a full sha256 digest"
            )

        _require_int(
            "timeout_seconds",
            self.timeout_seconds,
            minimum=1,
            maximum=600,
        )
        _require_int(
            "memory_mb",
            self.memory_mb,
            minimum=128,
            maximum=4096,
        )
        _require_int(
            "cpus",
            self.cpus,
            minimum=1,
            maximum=4,
        )
        _require_int(
            "pids_limit",
            self.pids_limit,
            minimum=16,
            maximum=512,
        )
        _require_int(
            "tmpfs_mb",
            self.tmpfs_mb,
            minimum=16,
            maximum=512,
        )
        _require_int(
            "max_output_bytes",
            self.max_output_bytes,
            minimum=1024,
            maximum=10_000_000,
        )

    def isolation_requirements(self) -> Dict[str, Any]:
        """
        Return requirements the future container runner must enforce.

        This dictionary is descriptive: it is not a Docker API configuration
        and must not be passed directly to Docker as proof of isolation.
        """
        return {
            "image": self.image,
            "network_disabled": True,
            "read_only_root_filesystem": True,
            "drop_all_capabilities": True,
            "no_new_privileges": True,
            "non_root_user_required": True,
            "docker_socket_mount_allowed": False,
            "privileged_container_allowed": False,
            "timeout_seconds": self.timeout_seconds,
            "memory_mb": self.memory_mb,
            "cpus": self.cpus,
            "pids_limit": self.pids_limit,
            "tmpfs_mb": self.tmpfs_mb,
            "max_output_bytes": self.max_output_bytes,
        }