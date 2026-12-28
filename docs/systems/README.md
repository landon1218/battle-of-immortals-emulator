# Conventions for one game system

- Code: `server/boi/systems/<name>.py` (loaded by itself; `@on(opcode)` handlers, optional `setup(world)`). Module docstring = packet layouts with the client addresses they come from.
- Hooks: `world.listen(event, fn)`, `stats.SOURCES` (attribute bonuses), `npcs.EXTRA_FUNCTIONS` / `npcs.SERVICES` (NPC menu entries), `chat.command_` (GM commands), `DATA.rows(table)`.
- State: `player.vars['<name>']` (saved with the character), `db.load/store('<name>', ...)` for shared state.
- Tests: `server/tests/test_<name>.py` with the scripted client.
- Notes: `docs/systems/<name>.md`: layouts, what the client confirms, what is our own value, what was seen in the real client, what was not tried.
- Costs, odds and rewards come from the client's tables or code when they exist there. Anything else is named as our own value, in one constant at the top of the module.
