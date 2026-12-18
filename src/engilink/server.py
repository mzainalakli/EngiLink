"""Server MCP EngiLink (stdio). Dijalankan oleh Claude Code / Claude desktop."""
from __future__ import annotations

import logging
import sys

from . import MCP_NAME, __version__
from .connectors import all_connectors


def build_server():
    from mcp.server.fastmcp import FastMCP

    mcp = FastMCP(MCP_NAME)
    for connector in all_connectors():
        connector.register(mcp)

    @mcp.tool()
    def engilink_version() -> str:
        """Versi EngiLink yang sedang berjalan."""
        return __version__

    return mcp


def main() -> None:
    # stdout dipakai protokol MCP; log harus ke stderr.
    logging.basicConfig(stream=sys.stderr, level=logging.INFO)
    build_server().run()


if __name__ == "__main__":
    main()
