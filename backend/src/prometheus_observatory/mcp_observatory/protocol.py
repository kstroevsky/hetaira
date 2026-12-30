"""Protocol versions that the MCP server speaks, and how a request says which one it uses.

Up to 2025-11-25 a client opens with ``initialize`` and both sides keep a session. From 2026-07-28
on there is no handshake: every request carries its version and capabilities in ``_meta``, and the
server must not rely on anything that an earlier request said.
"""

from __future__ import annotations

from typing import Any

SESSION_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
SESSIONLESS_VERSIONS = ("2026-07-28",)
SUPPORTED_VERSIONS = SESSIONLESS_VERSIONS + SESSION_VERSIONS

INVALID_PARAMS = -32602
METHOD_NOT_FOUND = -32601
UNSUPPORTED_VERSION = -32022

_VERSION_KEY = "io.modelcontextprotocol/protocolVersion"
_CAPABILITIES_KEY = "io.modelcontextprotocol/clientCapabilities"
_SERVER_KEY = "io.modelcontextprotocol/serverInfo"

# The snapshot and the profile are fixed while the process runs. The ledger is not.
_CACHE_MS = 300_000
_CACHEABLE_METHODS = frozenset(
    {"server/discover", "tools/list", "prompts/list", "resources/list", "resources/read"}
)
_CHANGING_RESOURCES = frozenset({"hetaira://session/ledger"})
# With --follow-latest the snapshot can change as well.
FOLLOWING_CHANGING_RESOURCES = _CHANGING_RESOURCES | {"hetaira://scope"}

# The first version that has each field of a tool. ISO dates compare as text.
_STRUCTURED_SINCE = "2025-06-18"
_TOOL_FIELD_SINCE = {
    "annotations": "2025-03-26",
    "title": "2025-06-18",
    "outputSchema": _STRUCTURED_SINCE,
}


class ProtocolError(Exception):
    """A request that is answered with a JSON-RPC error."""

    def __init__(self, code: int, message: str, data: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.data = data


def agree_on_session_version(requested: Any) -> str:
    return requested if requested in SESSION_VERSIONS else SESSION_VERSIONS[0]


def tool_for_version(tool: dict[str, Any], version: str) -> dict[str, Any]:
    return {k: v for k, v in tool.items() if version >= _TOOL_FIELD_SINCE.get(k, "")}


def knows_structured_results(version: str) -> bool:
    return version >= _STRUCTURED_SINCE


def is_sessionless(method: str, params: dict[str, Any]) -> bool:
    """True for a request that carries its own version; raises when it does so wrongly."""
    if method == "initialize":
        return False
    meta = params.get("_meta")
    meta = meta if isinstance(meta, dict) else {}
    if method != "server/discover" and not {_VERSION_KEY, _CAPABILITIES_KEY} & meta.keys():
        return False
    version = meta.get(_VERSION_KEY)
    if not isinstance(version, str):
        raise ProtocolError(INVALID_PARAMS, f"Invalid params: _meta needs '{_VERSION_KEY}'")
    if version in SESSION_VERSIONS and method != "server/discover":
        return False
    if version not in SESSIONLESS_VERSIONS:
        raise ProtocolError(
            UNSUPPORTED_VERSION,
            "Unsupported protocol version",
            {"supported": list(SUPPORTED_VERSIONS), "requested": version},
        )
    if not isinstance(meta.get(_CAPABILITIES_KEY), dict):
        raise ProtocolError(INVALID_PARAMS, f"Invalid params: _meta needs '{_CAPABILITIES_KEY}'")
    return True


def as_sessionless_result(
    result: dict[str, Any],
    method: str,
    params: dict[str, Any],
    server_info: dict[str, str],
    changing_resources: frozenset[str] = _CHANGING_RESOURCES,
) -> dict[str, Any]:
    """Add what every result must carry since there is no session to have said it in."""
    completed = {"resultType": "complete", **result, "_meta": {_SERVER_KEY: server_info}}
    if method in _CACHEABLE_METHODS:
        changing = params.get("uri") in changing_resources
        completed |= {"ttlMs": 0 if changing else _CACHE_MS, "cacheScope": "private"}
    return completed
