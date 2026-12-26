"""Call one tool on the Blender MCP server: call.py TOOL '{"json": "args"}'  (use @file for a code file)."""
import asyncio, json, sys
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

async def main():
    tool = sys.argv[1]
    args = json.loads(sys.argv[2]) if len(sys.argv) > 2 else {}
    for k, v in list(args.items()):
        if isinstance(v, str) and v.startswith("@"):
            args[k] = open(v[1:]).read()
    p = StdioServerParameters(command="/home/nathan/code-stuff/blender-mcp/.venv/bin/blender-mcp", args=[])
    async with stdio_client(p, errlog=open("/dev/null", "w")) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            if tool == "--schema":
                for t in (await s.list_tools()).tools:
                    if not args or t.name in args.get("names", []):
                        print(t.name, json.dumps(t.inputSchema.get("properties", {})))
                return
            res = await s.call_tool(tool, args)
            print("isError:", res.isError)
            for c in res.content:
                print(getattr(c, "text", "<%s>" % c.type))
asyncio.run(main())
