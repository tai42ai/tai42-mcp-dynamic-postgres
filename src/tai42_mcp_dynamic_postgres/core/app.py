"""The FastMCP application that serves the generated tools."""

from importlib.metadata import version

from fastmcp import FastMCP

DISTRIBUTION = "tai42-mcp-dynamic-postgres"

mcp_app: FastMCP = FastMCP(DISTRIBUTION, version=version(DISTRIBUTION))
