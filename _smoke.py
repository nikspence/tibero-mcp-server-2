import asyncio
import os
import sys

sys.path.insert(0, "src")

os.environ.setdefault("TIBERO_USER", "x")
os.environ.setdefault("TIBERO_PASSWORD", "x")

from tibero_mcp_server import server as srv


async def main():
    tools = await srv.app.get_tools()
    print("registered tools:", sorted(tools.keys()))
    templates = await srv.app._resource_manager.get_resource_templates()
    items = []
    for t in templates.values() if isinstance(templates, dict) else templates:
        items.append(getattr(t, "uri_template", None) or getattr(t, "template", None) or t)
    print("registered resource templates:", sorted(map(str, items)))
    # Confirm we're on standalone FastMCP 2.x, not the mcp-bundled v1.
    import importlib.metadata as im

    print("fastmcp:", im.version("fastmcp"))
    print("OK")


asyncio.run(main())
