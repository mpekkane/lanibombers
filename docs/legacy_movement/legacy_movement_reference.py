"""LEGACY movement implementation, saved for reference only. NOT imported anywhere.

Snapshot of the movement-related code as of commit 38e64d5, taken before the
rewrite to the new movement specification. See NOTES.md in this folder.
"""
# flake8: noqa
# ruff: noqa
# fmt: off
if False:  # never executed

    # ===== game_engine/game_engine.py : process_inputs (lines 252-300) =====
    def process_inputs(self) -> None:
        """Drain the input queue and apply commands. Called from the resolver thread."""
        for cmd in self.input_queue.drain():
            if cmd.entity.state == EntityState.DEAD:
                continue
            if cmd.action.is_move():
                self.change_entity_direction(cmd.entity, cmd)
            elif cmd.action == Action.FIRE:
                if cmd.bomb is not None:
                    # 1. Inventory check — must own this bomb type.
                    if not isinstance(cmd.entity, Player):
                        continue
                    inv_index = None
                    for i, (bt, count) in enumerate(cmd.entity.inventory):
                        if bt == cmd.bomb.bomb_type and count > 0:
                            inv_index = i
                            break
                    if inv_index is None:
                        continue
                    # 2. Tile-occupancy check — one bomb per tile across
                    # both live bombs and in-flight delayed placements.
                    occupied = any(
                        b.x == cmd.bomb.x and b.y == cmd.bomb.y for b in self.bombs
                    ) or any(
                        b.x == cmd.bomb.x and b.y == cmd.bomb.y
                        for b in self.pending_bombs
                    )
                    if occupied:
                        continue
                    # 3. Commit: decrement inventory and place.
                    bt, count = cmd.entity.inventory[inv_index]
                    cmd.entity.inventory[inv_index] = (bt, count - 1)
                    # Immediate-effect weapons fire on press — no spawn
                    # delay (they aren't pushable objects you'd want to
                    # step away from). Everything else gets the small
                    # placement delay so "plant and push" feels natural.
                    if cmd.bomb.bomb_type in IMMEDIATE_FIRE_BOMBS:
                        self.plant_bomb(cmd.bomb)
                    else:
                        self.pending_bombs.append(cmd.bomb)
                        plant_event = Event(
                            trigger_at=cmd.timestamp + BOMB_PLACEMENT_DELAY,
                            target=cmd.bomb,
                            event_type="plant",
                        )
                        self.event_resolver.schedule_event(plant_event)
            elif cmd.action == Action.REMOTE:
                if isinstance(cmd.entity, Player):
                    self.detonate_remotes(cmd.entity)

    # ===== game_engine/game_engine.py : movement command + event chain (lines 542-757) =====
    def clear_entity_move_events(
        self, player: DynamicEntity, resolve_time: float = 0.0
    ) -> None:
        """Clear all move actions by the player"""
        # Note: We assume that this is not needed. However, in the original game,
        # the move is sometimes rounded up, i.e., you gain speed by turning.
        # Up for discussion.
        # First resolve undergoing events, i.e., stop to the place the entity
        # has already made progress to
        self.event_resolver.resolve_object_events(
            player.id, "move", ResolveFlags(spawn=False, resolve_time=resolve_time)
        )
        # Safety: clear all movement events from the queue
        self.event_resolver.cancel_object_events(player.id, "move")
        self.event_resolver.cancel_object_events(player.id, "push")

    def clear_entity_dig_events(self, player: DynamicEntity) -> None:
        """Clear all dig actions by the player"""
        # First resolve undergoing events, i.e., apply the dig damage
        # already done
        self.event_resolver.resolve_object_events(
            player.id, "dig", ResolveFlags(spawn=False)
        )
        # Safety: clear all dig events from the queue
        self.event_resolver.cancel_object_events(player.id, "dig")

    def change_entity_direction(
        self,
        player: DynamicEntity,
        cmd: Optional[InputCommand] = None,
    ) -> None:
        """Create and handle player movement events"""
        if player.state == EntityState.DEAD:
            return

        # Apply the input command's captured intent. This is now the single
        # point where entity.direction / entity.state is mutated for
        # movement commands — network and monster-AI threads only submit
        # InputCommands, they no longer mutate the entity directly.
        if cmd is not None:
            if cmd.action == Action.STOP:
                player.state = EntityState.IDLE
            elif cmd.direction is not None:
                player.direction = cmd.direction
                player.state = EntityState.WALK

        # Capture wall-clock time once for premature event resolution.
        # This is the single place where Clock.now() is used for movement
        # resolution, making future lag compensation straightforward.
        now = Clock.now()

        # Cancel dig events, this needs to be done first as the resolve
        # init a move event
        self.clear_entity_dig_events(player)
        # When changing dir, all previous movement events are cleared
        self.clear_entity_move_events(player, now)

        self.centralize_position(player)

        # collision check
        in_bounds, next_tile = self.get_neighbor_tile(player)
        if in_bounds:
            # Only kick off dig / boulder interaction from here if the
            # player is already centered on a tile. Otherwise schedule a
            # normal move first — the natural `resolve_movement` flow will
            # fire `collision_check` from `entity_reach_tile_center`, which
            # is guaranteed centered. This prevents off-center dig (and
            # off-center boulder push) when reversing/turning mid-traverse.
            px, py = xy_to_tile(player.x, player.y)
            at_tile_center = (
                abs(player.x - (px + 0.5)) < 0.01 and abs(player.y - (py + 0.5)) < 0.01
            )
            if next_tile.solid and at_tile_center:
                self.collision_check(player, next_tile, now)
            elif next_tile.solid:
                # Off-center: defer to resolve_movement at the next center.
                self.move_entity(player, now=now)
            elif not self.try_push_bomb(player):
                # Create new movement (no bomb blocked us)
                self.move_entity(player, now=now)

        # send renderstate
        if self.state_callback:
            self.state_callback(self.get_render_state(now))

    def collision_check(self, entity: DynamicEntity, next_tile: Tile, now: float = 0.0):
        # dig
        if next_tile.diggable:
            entity.state = EntityState.DIG
            self.dig(entity, now)
        # interact
        elif next_tile.interactable:
            if next_tile.is_switch():
                self.use_switch()
            elif next_tile.is_boulder():
                # TODO: can you push boulders on top of items?
                in_bounds, tile_behind_push = self.get_neighbor_tile(entity, range=2)
                if in_bounds and not tile_behind_push.solid:
                    # Check no bomb blocking the destination
                    _, _, nx, ny = self.get_entity_movement_vector(entity)
                    bomb_blocked = any(b.x == nx and b.y == ny for b in self.bombs)
                    if not bomb_blocked:
                        self.move_entity(entity, push=True, now=now)
                    else:
                        entity.state = EntityState.IDLE
                else:
                    entity.state = EntityState.IDLE
        # if nothing can be done: stop
        else:
            entity.state = EntityState.IDLE

    def try_push_bomb(self, entity: DynamicEntity) -> bool:
        """Try to push a bomb in the next tile ahead of entity.
        Returns True if movement is blocked (bomb couldn't be pushed)."""
        target_x, target_y, _, _ = self.get_entity_movement_vector(entity)
        for bomb in self.bombs:
            if (
                bomb.x == target_x
                and bomb.y == target_y
                and not (
                    bomb.bomb_type == BombType.LANDMINE
                    or bomb.bomb_type == BombType.CRACKER_BARREL
                )
            ):
                # Check destination tile for the bomb
                _, _, new_x, new_y = self.get_entity_movement_vector(entity)
                dest_tile = self.get_tile(new_x, new_y)
                if dest_tile is not None and not dest_tile.solid:
                    # Check no other bomb at destination
                    bomb_blocked = any(
                        b.x == new_x and b.y == new_y for b in self.bombs
                    )
                    if not bomb_blocked:
                        bomb.x = new_x
                        bomb.y = new_y
                        cx, cy = self.clamp_to_map_size(bomb.x, bomb.y)
                        bomb.x, bomb.y = int(cx), int(cy)
                        return False  # pushed successfully, entity can continue
                # Can't push — block movement
                entity.state = EntityState.IDLE
                return True
        return False  # no bomb ahead, entity can continue

    def move_entity(self, entity: DynamicEntity, push: bool = False, now: float = 0.0):
        """Main movement generator function from dynamic entities"""
        if entity.state == EntityState.DEAD:
            return

        # When walking, calculate distance to the next half-tile boundary
        # (0.0 or 0.5 fractional) in the movement direction.
        # d is always positive; direction is stored separately in the event.
        if entity.state == EntityState.WALK:
            if entity.direction in (Direction.RIGHT, Direction.LEFT):
                frac = entity.x % 1.0
            elif entity.direction in (Direction.DOWN, Direction.UP):
                frac = entity.y % 1.0
            else:
                return

            if entity.direction in (Direction.RIGHT, Direction.DOWN):
                # Moving toward higher values: next stop is 0.5 or 1.0
                if frac < 0.5:
                    d = 0.5 - frac
                else:
                    d = 1.0 - frac
            else:
                # Moving toward lower values: next stop is 0.0 or 0.5
                if frac > 0.5:
                    d = frac - 0.5
                else:
                    d = frac

            if d < 1e-9:
                d = 0.5

            # this is the required time to cross the thershold
            speed_modifier = 1
            if push:
                speed_modifier = entity.push_power()
            dt = d / (entity.speed * speed_modifier)
            # HACK: since the movement is calculated with actual time, add some bonus
            # time to cross the threshold properly, to make tile transition logic
            # nicee
            dt += 0.01

            event = "move" if not push else "push"

            caller = sys._getframe(1).f_code.co_name
            movement_event = MoveEvent(
                trigger_at=now + dt,
                target=entity,
                event_type=event,
                created_at=now,
                created_by=entity.id,
                direction=entity.direction,
                source=f"move_entity<-{caller}",
            )
            self.event_resolver.schedule_event(movement_event)

    def dig(self, entity: DynamicEntity, now: float = 0.0) -> None:
        self.event_resolver.cancel_object_events(entity.id, "move")
        # Enforce a single active dig event per entity. dig() is the only place
        # dig events are scheduled, so cancelling any stray pending dig here
        # guarantees at most one dig chain — preventing two overlapping chains
        # from damaging a tile at double rate. The in-flight event currently
        # being resolved is already popped from the queue, so this never
        # cancels the tick that is re-arming us.
        self.event_resolver.cancel_object_events(entity.id, "dig")
        dig_event = Event(
            trigger_at=now + DIG_INTERVAL,
            target=entity,
            event_type="dig",
            created_at=now,
            created_by=entity.id,
        )
        self.event_resolver.schedule_event(dig_event)

    # ===== game_engine/game_engine.py : resolve() dispatch (lines 767-806) =====
    def resolve(self, target: Any, event: Event, flags: ResolveFlags) -> None:
        """
        Called when an event fires. Handles event resolution.

        Args:
            target: The object associated with the event (e.g., Bomb, Pickup)
            event: The event that triggered
        """
        # Handle bomb explosion
        if isinstance(target, Bomb) and event.event_type == "explode":
            self.resolve_bomb(target, event, flags)
        # Delayed bomb materialisation (BOMB_PLACEMENT_DELAY after FIRE).
        elif isinstance(target, Bomb) and event.event_type == "plant":
            # Remove from pending list so future tile-occupancy checks
            # only see it via self.bombs after this point.
            try:
                self.pending_bombs.remove(target)
            except ValueError:
                pass
            # Reset placed_at to the actual spawn time so the fuse starts
            # ticking when the bomb appears (full fuse_pct on first render),
            # and so any immediate-fire bomb types schedule their explosion
            # from now rather than from the input time.
            target.placed_at = event.trigger_at
            self.plant_bomb(target)
        elif isinstance(target, DynamicEntity) and event.event_type == "move":
            if target.entity_type == EntityType.GRENADE:
                self.resolve_grenade_movement(target, event, flags)
            else:
                self.resolve_movement(target, event, flags)
        elif isinstance(target, DynamicEntity) and event.event_type == "push":
            self.resolve_push(target, event, flags)
        elif isinstance(target, DynamicEntity) and event.event_type == "dig":
            self.resolve_dig(target, event, flags)
        elif isinstance(target, _BioslimeTick) and event.event_type == "bioslime_tick":
            self._bioslime_tick(event.trigger_at)

        # send renderstate — use event's logical time for consistent interpolation
        if self.state_callback:
            self.state_callback(self.get_render_state(event.trigger_at))

    # ===== game_engine/game_engine.py : grenades (lines 1213-1329) =====
    def _resolve_grenade(self, bomb: Bomb, now: float = 0.0) -> None:
        """Resolve GRENADE - create a grenade projectile entity."""
        cfg = GRENADE_CONFIG
        direction = bomb.direction if bomb.direction is not None else Direction.DOWN

        # Create grenade entity at bomb position
        grenade = DynamicEntity.create_grenade(
            x=bomb.x + 0.5,  # Center in tile
            y=bomb.y + 0.5,
            direction=direction,
            owner_id=bomb.owner_id,
            speed=cfg["speed"],
        )

        # Add grenade to monsters list (for rendering and movement)
        self.monsters.append(grenade)

        # Start the grenade moving
        self.move_entity(grenade, now=now)

        # Remove bomb from list
        if bomb in self.bombs:
            self.bombs.remove(bomb)

    def resolve_grenade_movement(
        self, grenade: DynamicEntity, event: MoveEvent, flags: ResolveFlags
    ) -> None:
        """Resolve grenade movement - moves until hitting wall or player."""
        # Calculate actual distance based on elapsed time
        current_time = event.trigger_at
        dt = current_time - event.created_at
        d = dt * grenade.speed

        # Move in stored direction
        dir = Direction(event.direction)
        if dir == Direction.RIGHT:
            grenade.x += d
        elif dir == Direction.LEFT:
            grenade.x -= d
        elif dir == Direction.UP:
            grenade.y -= d
        elif dir == Direction.DOWN:
            grenade.y += d

        # self.round_position(grenade)

        # Get current and next tile positions
        gx, gy = xy_to_tile(grenade.x, grenade.y)

        # Check for teleport at current position
        current_tile = self.get_tile(gx, gy)
        if current_tile and current_tile.is_teleport():
            # Find available teleports (excluding current)
            available = [(tx, ty) for tx, ty in self.teleports if tx != gx or ty != gy]
            if available:
                dest = random.choice(available)
                grenade.x = dest[0] + 0.5
                grenade.y = dest[1] + 0.5
                gx, gy = dest[0], dest[1]

        # Calculate next tile based on direction
        nx, ny = gx, gy
        if dir == Direction.RIGHT:
            nx += 1
        elif dir == Direction.LEFT:
            nx -= 1
        elif dir == Direction.UP:
            ny -= 1
        elif dir == Direction.DOWN:
            ny += 1

        # Check for player in next tile
        for player in self.players:
            px, py = xy_to_tile(player.x, player.y)
            if px == nx and py == ny and player.state != EntityState.DEAD:
                # Explode in the tile with the player
                self._explode_grenade(grenade, nx, ny, now=current_time)
                return

        # Check if next tile is solid or out of bounds
        next_tile = self.get_tile(nx, ny)
        if next_tile is None or next_tile.solid:
            # Explode in current tile (clamped to map)
            gx = max(0, min(self.width - 1, gx))
            gy = max(0, min(self.height - 1, gy))
            self._explode_grenade(grenade, gx, gy, now=current_time)
            return

        # Continue moving
        if flags.spawn:
            self.move_entity(grenade, now=current_time)

    def _explode_grenade(
        self, grenade: DynamicEntity, x: int, y: int, now: float = 0.0
    ) -> None:
        """Trigger a small explosion at the given position and remove grenade."""
        # Create a small bomb at explosion location
        explosion_bomb = Bomb(
            x=x,
            y=y,
            bomb_type=BombType.SMALL_BOMB,
            placed_at=now,
            owner_id=grenade.owner_id,
            fuse_override=0.0,  # Instant
        )

        # Schedule immediate explosion
        explosion_event = Event(
            trigger_at=now,
            target=explosion_bomb,
            event_type="explode",
        )
        self.event_resolver.schedule_event(explosion_event)

        # Remove grenade from monsters list
        if grenade in self.monsters:
            self.monsters.remove(grenade)

    # ===== game_engine/game_engine.py : push/move/dig resolution, tile enter/center (lines 1544-1753) =====
    def resolve_push(
        self, target: DynamicEntity, event: MoveEvent, flags: ResolveFlags
    ) -> None:
        target_x, target_y, new_x, new_y = self.get_entity_movement_vector(target)

        # TODO: do boulders crush items?
        self.tiles[new_y][new_x] = deepcopy(self.tiles[target_y][target_x])
        self.set_tile(target_x, target_y, Tile.create_empty())
        self.resolve_movement(target, event, flags)

    def resolve_movement(
        self, target: DynamicEntity, event: MoveEvent, flags: ResolveFlags
    ) -> None:
        """
        Resolve move events.

        There's a lot of printing, as there's a lot to debug, also in future
        """
        if target.state == EntityState.DEAD:
            return

        # Use event's scheduled time for normal resolution (timer-fired).
        # For premature resolution (direction change), use the resolve_time
        # captured in change_entity_direction — but cap it at trigger_at so
        # we never advance the entity FURTHER than the event originally
        # targeted (otherwise a late wake-up + premature resolve combo can
        # overshoot the next half-tile, causing a 1-tile teleport when the
        # caller then snaps via centralize_position).
        if flags.resolve_time > 0:
            current_time = min(flags.resolve_time, event.trigger_at)
        else:
            current_time = event.trigger_at
        dt = current_time - event.created_at
        speedmod = 1
        if event.event_type == "push":
            speedmod = target.push_power()
        d = dt * target.speed * speedmod

        # move target to the stored direction, not the current one!
        # this is due to the fact that when changing direction, the target (pointer)
        # has different direction than in the move command
        dir = Direction(event.direction)
        moved: float

        if dir == Direction.RIGHT:
            target.x += d
            moved = target.x
        elif dir == Direction.LEFT:
            target.x -= d
            moved = target.x
        elif dir == Direction.UP:
            target.y -= d
            moved = target.y
        elif dir == Direction.DOWN:
            target.y += d
            moved = target.y
        else:
            raise ValueError("Invalid move direction")

        # check map bounds
        min_allowed = 0.5
        if target.y < min_allowed:
            target.y = min_allowed
        if target.x < min_allowed:
            target.x = min_allowed
        if target.y > self.height - min_allowed:
            target.y = self.height - min_allowed
        if target.x > self.width - min_allowed:
            target.x = self.width - min_allowed

        tolerance = 0.05
        blocked = False
        px, py = xy_to_tile(target.x, target.y)
        # enter tile
        if (
            abs(moved - int(moved)) < tolerance
            or abs(moved - int(moved) - 1) < tolerance
        ):
            self.entity_enter_tile(target, now=current_time)
        # middle
        if abs(moved - int(moved) - 0.5) < tolerance:
            self.entity_reach_tile_center(target)

            # check the neighboring tiles
            # wall
            # interact
            in_bounds, next_tile = self.get_neighbor_tile(target)
            if not in_bounds:
                blocked = True
                target.state = EntityState.IDLE
            elif next_tile.solid:
                blocked = True
                self.collision_check(target, next_tile, current_time)
            elif self.try_push_bomb(target):
                blocked = True

        if flags.spawn and not blocked:
            self.move_entity(target, now=current_time)

        # fight monsters
        self.fight(target)

    def centralize_position(self, entity: DynamicEntity) -> None:
        if entity.direction in (Direction.UP, Direction.DOWN):
            entity.x = round(entity.x - 0.5) + 0.5
        if entity.direction in (Direction.RIGHT, Direction.LEFT):
            entity.y = round(entity.y - 0.5) + 0.5

    def resolve_dig(
        self, target: DynamicEntity, event: Event, flags: ResolveFlags
    ) -> None:
        if target.state == EntityState.DEAD:
            return

        is_player = target.entity_type == EntityType.PLAYER

        in_bounds, target_tile = self.get_neighbor_tile(target)
        if not in_bounds:
            return
        dig_power = target.get_dig_power() if isinstance(target, Player) else 1
        target_tile.take_damage(dig_power)

        # Premature resolution (spawn=False, e.g. clear_entity_dig_events
        # during a direction change) only wants the damage applied — no
        # follow-up dig or move event should be scheduled here, the caller
        # will set up whatever comes next. It must also stay silent: playing
        # the dig sound here fires an extra off-cadence "beat" every time a
        # movement command flushes a pending dig tick early.
        if not flags.spawn:
            return

        if is_player:
            self.pending_sounds.append(SoundType.DIG)

        if target_tile.health > 0:
            self.dig(target, event.trigger_at)
        else:
            target.state = EntityState.WALK
            self.move_entity(target, now=event.trigger_at)

    def get_neighbor_tile(
        self, entity: DynamicEntity, range: int = 1
    ) -> Tuple[bool, Tile]:
        px, py = xy_to_tile(entity.x, entity.y)
        nx, ny = px, py
        dir = Direction(entity.direction)
        if dir == Direction.RIGHT:
            nx += range
        elif dir == Direction.LEFT:
            nx -= range
        elif dir == Direction.UP:
            ny -= range
        elif dir == Direction.DOWN:
            ny += range
        else:
            raise ValueError(f"Invalid move direction for {entity}")

        tile = self.get_tile(nx, ny)
        if tile is None:
            return False, Tile()
        else:
            return True, tile

    # TODO: tile entering logic
    def entity_enter_tile(self, target: DynamicEntity, now: float = 0.0) -> None:
        """Events that happen when entity enters a tile"""
        # check for mines
        px, py = xy_to_tile(target.x, target.y)
        for bomb in self.bombs:
            if bomb.bomb_type == BombType.LANDMINE:
                if bomb.x == px and bomb.y == py:
                    explosion_event = Event(
                        trigger_at=now,
                        target=bomb,
                        event_type="explode",
                    )
                    self.event_resolver.schedule_event(explosion_event)

        # pickup items (only players pick up items)
        if isinstance(target, Player):
            pickup = self.pickups[py][px]
            if pickup:
                if pickup.pickup_type == PickupType.TOOL:
                    assert isinstance(pickup, Tool)
                    target.pickup_tool(pickup)
                else:
                    assert isinstance(pickup, Treasure)
                    target.pickup_treasure(pickup)
                    # TODO:
                    self.pending_sounds.append(SoundType.TREASURE)
                self.pickups[py][px] = None

    # TODO: tile center reached logic
    def entity_reach_tile_center(self, entity: DynamicEntity) -> None:
        """Events that happen when entity enters a tile center"""
        px, py = xy_to_tile(entity.x, entity.y)

        # teleport (applies to all entities)
        tile = self.tiles[py][px]
        if tile.is_teleport():
            available: List[Tuple[int, int]] = []
            for teleport in self.teleports:
                if teleport[0] == px and teleport[1] == py:
                    continue
                else:
                    available.append(teleport)
            if available:
                val = random.choice(available)
                entity.x = val[0] + 0.5
                entity.y = val[1] + 0.5

    # ===== game_engine/game_engine.py : fight, obsolete tick update, render interpolation (lines 1765-1877) =====
    def fight(self, agent: DynamicEntity) -> None:
        if not agent.is_alive():
            return

        entities = self.players + self.monsters
        px, py = xy_to_tile(agent.x, agent.y)
        for other in entities:
            if not other.is_alive():
                continue

            ox, oy = (int)(other.x), (int)(other.y)
            if (
                ox == px
                and oy == py
                and other.state != EntityState.DEAD
                and other.id != agent.id
            ):
                # only monster/player combat
                if (
                    other.entity_type.is_player() and agent.entity_type.is_monster()
                ) or (other.entity_type.is_monster() and agent.entity_type.is_player()):
                    # note: current melee is symmetric,
                    # maybe the entering entity should strike first?
                    other_died = other.take_damage(agent.fight_power)
                    agent_died = agent.take_damage(other.fight_power)
                    self.log.info("FIGHT!")
                    self.log.info(f"Agent deals {agent.fight_power} damage")
                    self.log.info(f"Enemy deals {other.fight_power} damage")
                    self.log.info(f"Agent health {agent.health}")
                    self.log.info(f"Enemy health {other.health}")
                    if other_died:
                        if other.entity_type.is_player():
                            self._player_death(cast(Player, other))
                        else:
                            self._monster_death(other, agent.id)

                    if agent_died:
                        if agent.entity_type.is_player():
                            self._player_death(cast(Player, agent))
                        else:
                            self.pending_sounds.append(SoundType.DIE)
                            self._monster_death(agent, other.id)
                        break

    def update_player_state(self):
        """OBSOLETE: used for tick-rendering"""
        if self.prev_time < 0:
            self.prev_time = Clock.now()
        elapsed = Clock.now() - self.prev_time

        for player in self.players:
            dt = elapsed * player.speed  # blocks per second
            dx = 0
            dy = 0
            if player.state == EntityState.WALK:
                if player.direction == Direction.RIGHT:
                    dx = dt
                elif player.direction == Direction.LEFT:
                    dx = -dt
                elif player.direction == Direction.UP:
                    dy = -dt
                elif player.direction == Direction.DOWN:
                    dy = dt

            player.x += dx
            player.y += dy
        self.prev_time = Clock.now()

    def _interpolate_entity_position(
        self, entity: DynamicEntity, render_entity: DynamicEntity, now: float
    ) -> None:
        """Update render_entity position based on pending move event progress.

        Uses progress fraction (elapsed / total_duration) to interpolate exactly
        0.5 tiles per move segment. This naturally handles push speed modifiers
        (baked into trigger_at) and caps at the tile boundary.

        Looks up events by target identity on `entity` (the authoritative object)
        and writes the interpolated position to `render_entity` (the deep copy).
        """
        move_events = self.event_resolver.get_events_by_target(entity, "move")
        if not move_events:
            move_events = self.event_resolver.get_events_by_target(entity, "push")
        if not move_events:
            return

        assert (
            len(move_events) <= 1
        ), f"Expected at most 1 move event, got {len(move_events)}"
        event: MoveEvent = move_events[0]  # type: ignore[assignment]
        total_duration = event.trigger_at - event.created_at
        if total_duration <= 0:
            return
        progress = min((now - event.created_at) / total_duration, 1.0)
        d = progress * 0.5
        # Report the effective speed implied by the event's timing so the
        # client extrapolator advances at the same rate the server's
        # interpolation does. Critical for slow events like boulder push
        # (push_power scales the duration) — without this the client
        # extrapolates at base walk speed and visibly snaps backwards on
        # every server packet until the push completes.
        render_entity.speed = 0.5 / total_duration

        direction = Direction(event.direction)
        if direction == Direction.RIGHT:
            render_entity.x = entity.x + d
        elif direction == Direction.LEFT:
            render_entity.x = entity.x - d
        elif direction == Direction.UP:
            render_entity.y = entity.y - d
        elif direction == Direction.DOWN:
            render_entity.y = entity.y + d


    # ===== game_engine/game_engine.py : get_entity_movement_vector (lines 1957-1978) =====
    def get_entity_movement_vector(
        self, target: DynamicEntity
    ) -> Tuple[int, int, int, int]:
        player_x, player_y = xy_to_tile(target.x, target.y)
        target_x, target_y = player_x, player_y
        new_x, new_y = target_x, target_y
        if target.direction == Direction.RIGHT:
            target_x = player_x + 1
            new_x = target_x + 1
        elif target.direction == Direction.LEFT:
            target_x = player_x - 1
            new_x = target_x - 1
        elif target.direction == Direction.UP:
            target_y = player_y - 1
            new_y = target_y - 1
        elif target.direction == Direction.DOWN:
            target_y = player_y + 1
            new_y = target_y + 1
        else:
            raise ValueError("Invalid move direction")

        return target_x, target_y, new_x, new_y

# ===== game_engine/events/event_queue.py : add_event (duplicate move/push rejection) =====
class _LegacyEventQueue:
    def add_event(self, event: Event) -> None:
        """Add an event to the queue."""
        # Check for duplicate move/push events targeting the same entity
        if event.event_type in ("move", "push"):
            existing = self.get_events_by_target(
                event.target, "move"
            ) + self.get_events_by_target(event.target, "push")
            if existing:
                self.log.warning(f"[DUPLICATE MOVE] Adding {event.event_type} for entity {event.created_by} but {len(existing)} already queued:")
                for e in existing:
                    self.log.warning(f"  existing: type={e.event_type} dir={getattr(e, 'direction', '?')} source={e.source} trigger_at={e.trigger_at:.4f} created_at={e.created_at:.4f} id={e.id}")
                self.log.warning(f"  new:      type={event.event_type} dir={getattr(event, 'direction', '?')} source={event.source} trigger_at={event.trigger_at:.4f} created_at={event.created_at:.4f} id={event.id}")
                return  # Reject duplicate — the existing event (from user input) wins
        heapq.heappush(self._events, event)
        self._event_map[event.id] = event

# ===== game_engine/events/event_resolver.py : resolve_object_events (premature resolution) =====
class _LegacyEventResolver:
    def resolve_object_events(
        self,
        creator: UUID,
        type: str = "",
        flags: ResolveFlags = ResolveFlags(),
    ) -> None:
        events = self.get_object_events(creator, type)
        # Cancel BEFORE invoking the resolve callback so any follow-up events
        # the callback schedules don't see the in-flight event as a duplicate
        # (mirrors the pop-then-resolve discipline of _process_due_events).
        for event in events:
            self.cancel_event(event.id)
        for event in events:
            self._resolve_event(event, flags)

