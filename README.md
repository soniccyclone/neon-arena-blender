# neon-arena-blender

The Blender side of [Neon Arena](https://github.com/soniccyclone/neon-arena), a small Godot
arena shooter built end-to-end with AI coding agents. This repo is the workspace the whole
thing was built from: Claude Code was run in this folder, drove Blender through the official
[Blender Lab MCP server](https://www.blender.org/lab/mcp-server/), and wrote the scripts here
that generate every model in the game.

The full conversation, prompts included, is in the game repo's
[build ledger](https://github.com/soniccyclone/neon-arena/blob/master/docs/LEDGER.md).

![Avatars](renders/avatars.png)

## What's here

| Path | What it is |
|---|---|
| `scenes/*.py` | Generator scripts: lighthouse, avatars, avatar animations, weapons, arena map, rooftop map. Everything is procedural; no model was hand-edited. |
| `scenes/*.blend` | The saved results of those scripts. |
| `exports/` | Avatar and arena exports (`.glb`, `.fbx`). |
| `renders/` | Preview renders the agent made to check its own work. |
| `tools/` | Small helpers: a command-line MCP client (`call.py`), a camera-and-render script (`shot.sh`), pose and export scripts. |
| `blender_mcp/` | Upstream MCP server and add-on, as a git submodule. |
| `.mcp.json` | Registers the server with Claude Code as `blender`. |

## Regenerating the game's models

Requires Blender 5.1+. All of these run headless and need no MCP server:

```sh
blender -b --python scenes/arena.py -- --no-render   # map (textures and baked vertex lighting)
blender -b --python scenes/rooftops.py -- --no-render   # second map; `-- --check` only checks spawns, cover and sight lines
blender -b --python scenes/weapons.py                # weapon models
blender -b --python scenes/avatars.py                # avatar meshes and rig; writes scenes/avatars.blend
blender -b --python scenes/avatar_anims.py           # avatar animations (reads scenes/avatars.blend)
blender -b --python scenes/sprint_strip.py -- ...    # draws poses of the game's animation tree as strips (see its header)
```

They export straight into the game's `assets/` folder. The game project is found at
`$NEON_ARENA_DIR` if set, otherwise at `../neon-arena` or `../godot/neon-arena`.

The map and avatars follow the game's GameCube-era art style
([docs/ART_STYLE.md](https://github.com/soniccyclone/neon-arena/blob/master/docs/ART_STYLE.md)):
small generated textures (`scenes/arena_textures.py`), lighting baked into vertex colours
(`scenes/arena_bake.py`), and characters of about 3,000 triangles.

`scenes/lighthouse.py` was written to be sent to an open Blender through the MCP server:

```sh
.venv/bin/python tools/call.py execute_blender_code '{"code":"@scenes/lighthouse.py"}'
```

## Setting up the MCP server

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

`.mcp.json` holds an absolute path to `.venv/bin/blender-mcp` on the author's machine;
change it to match your checkout.

To update the server later:

```sh
git submodule update --remote blender_mcp
.venv/bin/pip install --upgrade ./blender_mcp/mcp
```

Then rebuild and reinstall the add-on as above.

## Safety

The server runs model-written Python inside Blender with no real sandbox.
Save your work first.

## Licence

MIT, see `LICENSE`. That covers the scripts, `.blend` files, exports and renders in this repo.
The `blender_mcp/` submodule is Blender's own project and is GPL-3; none of its code is
stored here.
