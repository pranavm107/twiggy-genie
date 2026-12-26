from __future__ import annotations

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import ConfigDict, create_model

from app.mcp.tools import register_all_tools


def _enforce_strict_tool_schemas(server: MCPServer) -> None:
    """Enforce additionalProperties=false (extra='forbid') on all flat MCP tool schemas."""
    for tool in server._tool_manager.list_tools():
        orig_cls = tool.fn_metadata.arg_model
        strict_cls = create_model(
            orig_cls.__name__,
            __base__=orig_cls,
            __config__=ConfigDict(
                extra="forbid",
                arbitrary_types_allowed=True,
                hide_input_in_errors=True,
            ),
        )
        tool.fn_metadata.arg_model = strict_cls
        tool.parameters = strict_cls.model_json_schema(by_alias=True)


def create_mcp_server() -> MCPServer:
    """Create and configure the stateless Twiggy Genie MCPServer with 8 commerce tools."""
    server = MCPServer(
        name="Twiggy Genie",
        title="Twiggy Genie Commerce MCP Server",
        description=(
            "Stateless Streamable HTTP MCP server exposing Twiggy Genie's eight official "
            "commerce tools backed by TrustLedger and shared domain services."
        ),
        version="0.1.0",
    )
    register_all_tools(server)
    _enforce_strict_tool_schemas(server)
    return server


def build_mcp_http_app():
    """Build a fresh Streamable HTTP Starlette app for the MCP server."""
    if getattr(mcp_server._lowlevel_server, "_session_manager", None) is not None:
        mcp_server._lowlevel_server._session_manager = None
    return mcp_server.streamable_http_app(
        streamable_http_path="/mcp",
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )


class _DynamicMCPASGI:
    """Delegates ASGI calls to the active Streamable HTTP app across lifespan restarts."""

    def __init__(self) -> None:
        self.app = build_mcp_http_app()

    def reset(self) -> None:
        self.app = build_mcp_http_app()

    async def __call__(self, scope, receive, send) -> None:
        await self.app(scope, receive, send)


mcp_server = create_mcp_server()
mcp_http_app = _DynamicMCPASGI()
