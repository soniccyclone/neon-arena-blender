# Blender MCP setup

Local setup for driving Blender from Claude Code through the official
[Blender Lab MCP server](https://www.blender.org/lab/mcp-server/).

- `blender_mcp/` — upstream source, as a git submodule (server in `mcp/`, add-on in `addon/`)
- `.mcp.json` — registers the server with Claude Code as `blender`
- `.venv/`, `build/` — generated, not committed

## Rebuilding from a fresh clone

Requires Blender 5.1+ and Python 3.10+.

```sh
git submodule update --init

# MCP server
python3 -m venv .venv
.venv/bin/pip install ./blender_mcp/mcp

# Blender add-on
mkdir -p build
blender --command extension build --source-dir blender_mcp/addon/blender_mcp_addon --output-dir build
blender --command extension install-file -r user_default --enable build/mcp-1.0.0.zip
```

Then in Blender, turn on Preferences → System → Network → Allow Online Access
(the add-on will not start without it). The add-on auto-starts on `localhost:9876`.

`.mcp.json` uses an absolute path to `.venv/bin/blender-mcp`; update it if the
checkout lives somewhere other than `/home/nathan/code-stuff/blender-mcp`.

## Updating

```sh
git submodule update --remote blender_mcp
.venv/bin/pip install --upgrade ./blender_mcp/mcp
```

Then rebuild and reinstall the add-on as above.

## Safety

The server runs model-written Python inside Blender with no real sandbox.
Save your work first.
