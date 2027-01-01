# CLAUDE.md

## Where things are

- This folder is the workspace: the Blender MCP setup plus the scripts that
  generate the game's models. It is the `neon-arena-blender` repo on GitHub;
  the local folder is still called `blender-mcp`.
- The Godot game is a separate repo at `../godot/neon-arena` (or
  `$NEON_ARENA_DIR`). Most ticket work happens there, not in this folder.
- Paths below such as `docs/BRIEF.md` are relative to the game repo.
- Blender scripts, `.blend` files and exports are committed here. Game code,
  tests, docs and the ledger are committed in the game repo.

## How to work

- Do ticket-sized work with subagents, not inline. The main session writes the
  brief, reviews the result, re-runs the tests itself, and commits.
- Use Opus for design-heavy or risky work (gameplay systems, bot AI, animation,
  integration) and Sonnet for routine work (menus, audio, map edits, docs).
- For anything spanning several areas, split it into stages with clear file
  ownership per agent, and have every agent read `docs/BRIEF.md` and
  `docs/ARCHITECTURE.md` in the game repo first.
- Outside a ticket's worktree, agents must not commit, push or deploy. They report what they
  verified and what they could not.
- Trivial edits (one-line fixes, docs tweaks, commits) are fine inline.
- Commit or push only when asked.

## Design taste

The owner's preferences for how the game should play. Start from these when briefing work on
movement, combat or controls, and offer possible limits as options instead of building them in.

- High skill ceiling, few restrictions. Movement options should combine: dodge in the air, out of
  a slide, into another dodge; jump out of a roll; aim while jumping or sliding.
- Limit abilities with stamina, not with cooldowns or "ground only" rules. A tiny cooldown is
  acceptable only to stop accidental spam.
- Stamina pays for actions, never for speed. Sprinting on the ground drains it and a dodge spends a
  set amount; nothing else uses it. Sliding, jumping, walking, speed and time in the air cost
  nothing, and stamina refills while the player keeps playing normally.
- Nothing on a map is "out of reach". Platforming and player freedom are loved: if a player can
  jump their way to a spot, they may have it. Do not add blockers or limits to keep players off
  geometry, apart from the edges of the playable world, and report newly reachable places as a
  feature, not a risk.
- So everything drawn on a map is solid. Roofs, chimneys, ledges, masts and other decoration get
  colliders, however high up they are; a player who reaches one must be able to stand on it, never
  fall through. Only tiny trims (window frames, floor decals)
  and small ground clutter that would get in the way of movement (the short posts along ramps)
  stay drawn-only. In the map
  scripts that means putting geometry in a `-col` group unless there is a stated reason not to.
- Bunny hopping and carried momentum are loved. Nothing may slow air movement or lower the
  horizontal speed cap as a side effect.
- Input is tight. An action starts on the tick its key is pressed. No input buffering unless asked
  for; if a buffer seems needed, make it one tunable value where 0 turns it off, and flag it.
- Keys stay close to WASD, and existing bindings are not moved.
- Aiming must never hide the target: sights and reticles leave the aim point clear.
- The look is GameCube era, on purpose (see `docs/ART_STYLE.md` in the game repo). Performance on
  weak hardware matters more than modern effects.
- The owner dislikes long-lived game windows on the desktop and benchmarking for its own sake:
  keep windowed runs under about 15 seconds and prefer headless checks.

## Parallel tickets

- Tickets that only add things can be built at the same time, each in its own git worktree, with
  `tools/ticket.sh` in the game repo. `docs/HARNESS.md` there has the commands, the merge rules and
  the text to paste into an agent's brief. Run the tools from the main folder.
- Flow: `ticket.sh start <issue> [--blender]`, brief an agent, `pr`; the owner plays it
  (`tools/play.sh <issue>`) and says approve, change or drop; then `merge`,
  `changes` or `drop --yes`. Only merge or drop on the owner's word.
- Agents in a ticket's worktree do commit, on the ticket's branch only. They never push except
  through `ticket.sh pr`, never publish anything, and push only when the brief
  says so, and never touch `master`, `main`, the main folders or the ledger.
- Start them as subagents of this session, so that their work and tokens reach the ledger.
- Heavy jobs go through `tools/heavy.sh` (3 at a time). No game windows.
- Tickets that change a core system (movement, stamina, pickups, weapon handler, animation tree,
  hull, bot navigation) run alone.
- Generated files are never merged by picking a side: `merge` re-runs their scripts. A new generator
  script gets a line in `tools/generators.txt`.
- After a merge: pull both main folders, reimport the game folder (`godot --headless --path .
  --import`, or the game does not start there), update the ledger, commit and push it. Release only when
  asked.

## Handing over gameplay changes

- The game has a developer sandbox (Settings > DEVELOPER TOOLS; console on the backquote key,
  developer menu on G) and saved test setups called recipes, in `sandbox/recipes/*.json` in the
  game repo. `docs/ARCHITECTURE.md` there describes the format and the console commands.
- When a gameplay change is handed to the owner for testing, it comes with a recipe that drops
  them straight into the situation: add or update one, say in its notes what to try and what
  should happen, and name it in the hand-over message with how to open it
  (`godot --path . -- --sandbox=<id>`).
- Brief agents to do the same, and to add a console command when a change needs a new way to set
  a situation up.

## Tests

- The game's test suite must stay green:
  `godot --headless --path ../godot/neon-arena -s tests/run_tests.gd`

## Changing models, animations or the map

- Edit the script in `scenes/` here, then run it headless, for example:
  `blender -b --python scenes/arena.py -- --no-render`
  It exports straight into the game's `assets/` folder.
- Then, in the game repo: reimport (`godot --headless --path . --import`) and,
  if the map or the character's size changed, rebake the navmesh
  (`godot --headless --path . -s tools/bake_arena_nav.gd`).
- Commit in both repos.

## Publishing

- Releases are made by the `Release` workflow in the game repo, started by hand only:
  `gh workflow run release.yml` (in the game repo), or the "Run workflow" button on its Actions
  page. It runs the tests and creates a GitHub
  release with Windows, Linux and macOS downloads. Options: `-f downloads=false`,
  `-f tag=v0.2`, `-f tests=false`. It builds what is pushed, so push first.
- The other way, for Linux and Windows only: `tools/release_local.sh --publish` in the game repo. It builds in
  podman on this machine from what is pushed: about 15 minutes with the tests, about 1 with `--no-tests` when
  the merge has just run them. Without `--publish` it uploads nothing. Agents never use `--publish` without
  `--dry-run`.
- Both ways share `tools/release_steps.sh`: change a release step there, not in the workflow.
- There is no browser build for now (dropped in ticket #76 of the game repo).
- Only run it when asked.

## The build ledger

These two repos are meant as an open example of how this game was built with AI, so the full
conversation history is published in the game repo. It must cover every conversation held in this
workspace, not only the first one.

- Layout: `docs/LEDGER.md` is the front page, `docs/ledger/session-*.md` hold the conversations in
  parts, `docs/ledger/TICKETS.md` is the index by issue and `docs/ledger/USAGE.md` has tokens, cost
  and time per subagent. The game repo's own `CLAUDE.md` has the full rules; they apply here too.
- The ledger is additive: it only grows. Whenever you push the game repo, first update the ledger
  and include it in that push. Also update it whenever asked.
- Update it from every session of this workspace (run in the game repo; the project folder is named
  after this folder's path with `/` as `-`):
  `python3 tools/make_ledger.py --refresh-titles ~/.claude/projects/<this workspace's project folder>`
  If sessions were also run from the game repo's folder, pass that project folder as well.
- Then commit:
  `git add docs/LEDGER.md docs/ledger docs/ledger_sessions.json docs/ledger_titles.json docs/ledger_notes.json`
- When a ticket is merged or dropped, add one or two plain sentences on how it went to
  `docs/ledger_notes.json`, what went wrong included. That file is the only hand-written part.
- The script scrubs email addresses, the home path and internal ids, and stops if something private
  is left. Other words to remove are listed in `.ledger-scrub` in the game repo, which is not
  committed. Keep it that way.
- After updating, check `git diff --stat docs/`: of the parts, only the last one of a session that
  went on should have changed, or a new one been added. Scan the new part for personal details
  before committing.
- The ledger also tracks token usage, per session and per subagent, ticket and model, so the cost
  of the whole project can be read off at the end. Never type usage figures in by hand. When
  reporting usage or cost to the user, take the numbers from those tables or from `ccusage`, and
  say that the cost is an estimate at API list prices, not a bill.
- Never hand-edit the generated files, and never leave a conversation out because it went badly;
  mistakes and corrections are part of what it is for.
