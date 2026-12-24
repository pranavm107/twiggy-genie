from __future__ import annotations

from mcp.server.mcpserver import MCPServer

from app.mcp.tools.cart import register_cart_tools
from app.mcp.tools.checkout import register_checkout_tools
from app.mcp.tools.menu import register_menu_tools
from app.mcp.tools.orders import register_order_tools
from app.mcp.tools.restaurants import register_restaurant_tools


def register_all_tools(mcp: MCPServer) -> None:
    """Register the exact eight official Twiggy Genie commerce tools."""
    register_restaurant_tools(mcp)
    register_menu_tools(mcp)
    register_cart_tools(mcp)
    register_checkout_tools(mcp)
    register_order_tools(mcp)
