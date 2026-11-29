"""MCP server for the harness. Any MCP client (the local model's chat/worker, Claude Code via the
plugin, Claude Desktop, ...) gets the same tools.

    python harness.py mcp                  # streamable HTTP on http://127.0.0.1:8766/mcp
    python harness.py mcp --stdio          # stdio, for clients that launch the server themselves
"""
from mcp.server.mcpserver import MCPServer

from . import tools

INSTRUCTIONS = """Tools for nopalintucker, a crowdsourced public-records investigation into Tucker Carlson's \
career: broadcasts, published writing, guests he platforms, court records, and organizational money.
Rules: no source, no finding (primary-source URL required; timestamps for audio/video; exact quotes only). \
Separate quotes from interpretation and keep context; a guest's words aren't the host's. Public record only: \
no personal contact details, addresses, family members, private accounts or private individuals. \
Open a ticket for anything you can't resolve."""


def build():
    from .focus import focus
    server = MCPServer("nopalintucker", instructions=INSTRUCTIONS + "\n\nCurrent investigation focus: " + focus(),
                       version="0.3.0")
    for fn in tools.ALL:
        server.tool()(fn)
    return server


def serve(host="127.0.0.1", port=8766, stdio=False):
    server = build()
    if stdio:
        server.run("stdio")
    else:
        print(f"nopalintucker MCP server on http://{host}:{port}/mcp")
        server.run("streamable-http", host=host, port=port)
