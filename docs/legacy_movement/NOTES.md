# Legacy movement: how the event queue was cleaned, and which hacks not to copy

The code in `legacy_movement_reference.py` is the movement implementation as of
commit 38e64d5, saved before the rewrite to the new movement specification
(Claude Docs: "Lanibombers movement specification"). It is not imported.

## How a superseding movement command cleaned the queue

Commands were drained in `process_inputs` (resolver thread) and applied
immediately in `change_entity_direction`:

1. Mutate intent first: STOP -> `state = IDLE`; a move -> `direction = cmd.direction`,
   `state = WALK`.
2. Capture `now = Clock.now()` once.
3. `clear_entity_dig_events`: find this actor's pending `"dig"` events (by
   `created_by`), cancel them, then resolve them early with `spawn=False`.
   The early resolve applied the **full** dig power (not the completed part),
   with no sound and no follow-up event.
4. `clear_entity_move_events`: find pending `"move"` events (by `created_by`),
   cancel, then resolve early with `resolve_time=now`, which advanced the
   position by the progress so far (capped at the event's own `trigger_at`).
   Then cancel all `"move"` **and** `"push"` events. Push events were never
   resolved early, so their progress was lost.
5. `centralize_position`: snap the cross axis on **every** command (also on
   reversals and repeats).
6. Re-decide: if centered and the next tile is solid -> `collision_check`
   (dig / boulder push / stop); if off-center and solid -> schedule a move and
   decide at the next center; else try pushing a bomb instantly, or schedule a
   move.

Rules that kept "one movement event per actor":

- `EventResolver.resolve_object_events` cancels **before** resolving, so
  follow-up events scheduled by the resolve don't collide with the in-flight one.
- `_process_due_events` pops an event before resolving it (same reason).
- `dig()` cancelled any stray `"dig"` event and any `"move"` event before
  scheduling the next dig.
- `EventQueue.add_event` **rejected** a second `"move"`/`"push"` for the same
  target ("the existing event wins") and logged a warning. This was a safety net
  that hid ordering bugs.
- Death: `_player_death` cancelled every event created by the player.
- Off-thread dedup: the server (`_on_control_game`) and `MonsterController`
  drop a STOP when already IDLE and a move when already walking that way, by a
  benign cross-thread read. These stay: the engine does the real check.

## Hacks that must not come back

| Hack | Where | Why it existed | New approach |
| --- | --- | --- | --- |
| `dt += 0.01` bonus time | `move_entity` | Make the event land past the half-tile so tolerance checks fire | Each movement event carries its kind (boundary / center) and its exact end point |
| `tolerance = 0.05` position checks | `resolve_movement` | Guess from the position whether a boundary or center was reached | Event kind decides; position is set exactly to the end point |
| `if d < 1e-9: d = 0.5` | `move_entity` | Avoid a zero-length move | Next event point is chosen from the current tile's center and edge (EVT-2) |
| Map-edge clamp (`min_allowed = 0.5`) | `resolve_movement`, client sim | Keep actors on the map | The map edge is a BLOCKED TILE (front tile check / boundary check) |
| Cap `resolve_time` at `trigger_at` | `resolve_movement` | Commands were applied before already-due events | Commands become queue events at drain time, so due events always run first |
| Duplicate move/push rejection | `EventQueue.add_event` | Hide double scheduling | EVT-1: the engine replaces the actor's single movement event |
| Cross-axis snap on every command | `centralize_position` | Keep actors on grid lines | POSITION SET only on a 90-degree turn and a refused boundary (CMD-4, EVT-4) |
| Full dig damage on interrupt | `clear_entity_dig_events` | Simplicity | CMD-2: dig power x completed part of the interval |
| Instant bomb push | `try_push_bomb` | Bombs were special-cased | Bombs are PUSHABLE objects with push time like boulders (PSH) |
| Separate grenade movement code | `resolve_grenade_movement` | Grenades were special-cased | Grenades use the same movement events (GRN rules) |
| Pickups/landmines on tile entry | `entity_enter_tile` | Old design | Tile center effects at the center (TCE-1), with the entry rule (TCE-2) |
| Teleport via position checks + `random.choice` of all teleports | `entity_reach_tile_center` | Old design | TEL-1 with arrival lock (TCE-2) |
