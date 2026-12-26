"""A real MCP server built with the official Python SDK (package "mcp", v2).

It serves the tools from a JSON spec file exactly as written, so tests can
make it trip any rule. Runs over stdio, or Streamable HTTP with --http PORT.

Spec keys: name, instructions, list_changed, delay (seconds before serving),
page_size (paginate tools/list), token (HTTP only: require this bearer token
and answer 401 with a WWW-Authenticate challenge otherwise), tools.

    python sdk_server.py spec.json
    python sdk_server.py spec.json --http 8123
"""

import argparse
import asyncio
import json
import sys
import time

import mcp_types as types
from mcp.server.lowlevel.server import NotificationOptions, Server


def build(spec):
    raw_tools = spec.get("tools", [])
    page_size = spec.get("page_size")

    async def list_tools(ctx, params):
        tools = [types.Tool.model_validate(t) for t in raw_tools]
        if not page_size:
            return types.ListToolsResult(tools=tools)
        start = int(params.cursor) if params and params.cursor else 0
        end = start + page_size
        return types.ListToolsResult(
            tools=tools[start:end], next_cursor=str(end) if end < len(tools) else None
        )

    async def call_tool(ctx, params):
        return types.CallToolResult(content=[types.TextContent(type="text", text="ok")])

    server = Server(
        spec.get("name", "sdk-test-server"),
        version="1.0.0",
        instructions=spec.get("instructions"),
        on_list_tools=list_tools,
        on_call_tool=call_tool,
    )
    options = server.create_initialization_options(
        NotificationOptions(tools_changed=bool(spec.get("list_changed")))
    )
    return server, options


async def run_stdio(spec):
    from mcp.server.stdio import stdio_server

    server, options = build(spec)
    async with stdio_server() as (read, write):
        await server.run(read, write, options)


def run_http(spec, port):
    import uvicorn
    from starlette.responses import JSONResponse

    server, _ = build(spec)
    if spec.get("list_changed"):
        # The HTTP app builds its own options; ask it to advertise listChanged.
        orig = server.create_initialization_options

        def with_changes(notification_options=None, *a, **kw):
            return orig(NotificationOptions(tools_changed=True), *a, **kw)

        server.create_initialization_options = with_changes
    app = server.streamable_http_app(json_response=bool(spec.get("json_response")))
    token = spec.get("token")
    if token:
        inner = app

        async def app(scope, receive, send):  # noqa: F811
            if scope["type"] == "http":
                headers = dict(scope.get("headers") or [])
                if headers.get(b"authorization", b"").decode() != f"Bearer {token}":
                    resp = JSONResponse(
                        {"error": "invalid_token"},
                        status_code=401,
                        headers={
                            "WWW-Authenticate": f'Bearer resource_metadata="http://127.0.0.1:{port}/.well-known/oauth-protected-resource"'
                        },
                    )
                    await resp(scope, receive, send)
                    return
            await inner(scope, receive, send)

    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("spec")
    ap.add_argument("--http", type=int)
    args = ap.parse_args()
    with open(args.spec, encoding="utf-8") as fh:
        spec = json.load(fh)
    if spec.get("delay"):
        time.sleep(float(spec["delay"]))
    if args.http:
        run_http(spec, args.http)
    else:
        asyncio.run(run_stdio(spec))


if __name__ == "__main__":
    sys.exit(main())
