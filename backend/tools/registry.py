from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Callable, Mapping


logger = logging.getLogger(__name__)

ToolFunction = Callable[..., Any]


class ToolRegistryError(Exception):
    """Base exception for tool registry errors."""


class ToolAlreadyRegisteredError(ToolRegistryError):
    """A tool with this name has already been registered."""


class ToolNotFoundError(ToolRegistryError):
    """The requested tool does not exist."""


class ToolPermissionError(ToolRegistryError):
    """The agent is not allowed to call the tool."""


@dataclass(frozen=True)
class ToolDefinition:
    """A registered tool and the agents allowed to invoke it."""

    name: str
    function: ToolFunction
    allowed_agents: frozenset[str]


class ToolRegistry:
    """
    Register tools and enforce an explicit per-agent allowlist.

    An agent with no listed permission is denied by default.

    This class does not validate tool arguments or provide a sandbox.
    Each tool must enforce its own input and resource safety rules.
    """

    def __init__(self) -> None:
        self._tools: dict[str, ToolDefinition] = {}

    def register(
        self,
        *,
        name: str,
        function: ToolFunction,
        allowed_agents: set[str] | frozenset[str],
    ) -> None:
        """Register one tool. Duplicate names are rejected."""
        if not name or not name.strip() or name != name.strip():
            raise ValueError("Tool name must be non-empty and trimmed.")

        if not callable(function):
            raise ValueError("Tool function must be callable.")

        if not allowed_agents:
            raise ValueError("At least one allowed agent is required.")

        if any(
            not isinstance(agent, str)
            or not agent.strip()
            or agent != agent.strip()
            for agent in allowed_agents
        ):
            raise ValueError("Agent names must be non-empty and trimmed.")

        if name in self._tools:
            raise ToolAlreadyRegisteredError(
                f"Tool '{name}' is already registered."
            )

        self._tools[name] = ToolDefinition(
            name=name,
            function=function,
            allowed_agents=frozenset(allowed_agents),
        )

    def list_allowed_tools(self, agent_name: str) -> list[str]:
        """Return the tool names available to an agent."""
        return sorted(
            definition.name
            for definition in self._tools.values()
            if agent_name in definition.allowed_agents
        )

    def invoke(
        self,
        *,
        agent_name: str,
        tool_name: str,
        arguments: Mapping[str, Any] | None = None,
    ) -> Any:
        """
        Invoke an authorized tool with keyword arguments.

        Tool exceptions propagate to the caller. The future orchestration
        layer can translate them into structured agent-visible errors.
        """
        definition = self._tools.get(tool_name)

        if definition is None:
            logger.warning(
                "Unknown tool requested: agent=%s tool=%s",
                agent_name,
                tool_name,
            )
            raise ToolNotFoundError(f"Tool '{tool_name}' is not registered.")

        if agent_name not in definition.allowed_agents:
            logger.warning(
                "Tool permission denied: agent=%s tool=%s",
                agent_name,
                tool_name,
            )
            raise ToolPermissionError(
                f"Agent '{agent_name}' cannot call tool '{tool_name}'."
            )

        if arguments is not None and not isinstance(arguments, Mapping):
            raise ValueError("Tool arguments must be a mapping.")

        # Do not log arguments: they may contain repository content or secrets.
        logger.info(
            "Tool invoked: agent=%s tool=%s",
            agent_name,
            tool_name,
        )

        return definition.function(**dict(arguments or {}))