"""PyInstaller entrypoint for Skydive-DS stdio MCP Server."""

from skydive_ds.mcp_server import run_stdio_server

if __name__ == "__main__":
    raise SystemExit(run_stdio_server())
