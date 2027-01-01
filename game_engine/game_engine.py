from __future__ import annotations
import numpy as np
from typing import (
    Any,
    Optional,
    List,
    Set,
    Dict,
    Tuple,
    TYPE_CHECKING,
    Union,
    Callable,
    cast,
)
from itertools import chain
import random
from enum import Enum
from copy import deepcopy
from decimal import Decimal
from threading import Lock
from uuid import UUID
from cfg import value_limits as limits
from game_engine.agent_state import Action
from game_engine.clock import Clock
from game_engine.entities.tile import Tile, TileType
from game_engine.entities.dynamic_entity import (
    DynamicEntity,
    Direction,
    EntityType,
    EntityState,
)
from game_engine.engine_utils import (
    flood_fill,
    get_solid_map,
    get_bioslime_map,
    get_concrete_map,
)
from common.tile_dictionary import (
    C4_TILE_ID,
    URETHANE_TILE_ID,
    EMPTY_TILE_ID,
    SECURITY_DOOR_ID,
)
from game_engine.entities.player import Player, add_bomb_to_inventory
from game_engine.entities.pickup import Pickup
from game_engine.entities.bomb import Bomb, BombType, BombState
from common.bomb_dictionary import (
    GRASSHOPPER_CONFIG,
    FLAME_BARREL_CONFIG,
    FLAME_SPREAD_INTERVAL,
    CRACKER_BARREL_CONFIG,
    FLAMETHROWER_CONFIG,
    FIRE_EXTINGUISHER_CONFIG,
    GRENADE_CONFIG,
)
from game_engine.entities.explosion import (
    ExplosionType,
    SmallExplosion,
    MediumExplosion,
    LargeExplosion,
    NukeExplosion,
    SmallCrossExplosion,
    BigCrossExplosion,
)
from game_engine.events.event import Event, ResolveFlags, MoveEvent
from game_engine.movement import MovementSystem, MOVEMENT_EVENT_TYPES

# Delay between a FIRE input being processed and the resulting bomb actually
# materialising in the world. Position is captured at the moment of input
# (cmd.timestamp), but the bomb only spawns / becomes pushable this many
# seconds later. Makes "plant and push" intuitive — the player can step
# into the bomb's tile during the gap and naturally push it on spawn.
BOMB_PLACEMENT_DELAY = 0.050

# Bomb types that aren't really "placed" — they're directional / instant
# weapons fired in place. These bypass BOMB_PLACEMENT_DELAY so the input
# feels responsive.
IMMEDIATE_FIRE_BOMBS = frozenset(
    {
        BombType.GRENADE,
        BombType.FIRE_EXTINGUISHER,
        BombType.FLAMETHROWER,
    }
)

# Map ExplosionType to explosion instances
EXPLOSION_MAP = {
    ExplosionType.SMALL: SmallExplosion(),
    ExplosionType.MEDIUM: MediumExplosion(),
    ExplosionType.LARGE: LargeExplosion(),
    ExplosionType.NUKE: NukeExplosion(),
    ExplosionType.SMALL_CROSS: SmallCrossExplosion(),
    ExplosionType.BIG_CROSS: BigCrossExplosion(),
}
from game_engine.events.event_resolver import EventResolver
from game_engine.flame_spread import (
    DIRECTION_VECTORS,
    Flame,
    FlameWave,
    calculate_flame_rings,
)
from game_engine.input_queue import InputCommand, InputQueue
from game_engine.monster_controller import MonsterController
from game_engine.render_state import ExplosionVisual, RenderState, SoundType
from game_engine.utils import xy_to_tile, clamp
from game_engine.session_parser import (
    SessionPlayer,
    parse_death_penalty,
    parse_plant_cooldown,
)
from common.player_constants import DEFAULT_DEATH_PENALTY
from game_engine.spawn_points import get_spawn_points, SpawnType
from common.logger import get_logger
from game_engine.lighting_effects import LightingEffects

if TYPE_CHECKING:
    from game_engine.map_loader import MapData


class _BioslimeTick:
    """Sentinel target for bioslime tick events."""

    pass


class SwitchState(Enum):
    ON = "on"
    OFF = "off"

    def switch(self) -> SwitchState:
        if self == SwitchState.OFF:
            return SwitchState.ON
        else:
            return SwitchState.OFF


class GameEngine:
    """Main game engine containing the tile grid and event system."""

    def __init__(
        self,
        width: int = 64,
        height: int = 45,
        spawn_type: SpawnType = SpawnType.EDGES,
        max_round_time: int = -1,
        lighting_fx: Optional[LightingEffects] = None,
        death_penalty: float | None = DEFAULT_DEATH_PENALTY,
        plant_cooldown: float = 0.0,
        reset_plant_cooldown_on_switch: bool = False,
    ):
        if not limits.map_dimensions_fit(width, height):
            raise limits.ValueLimitError(f"Map dimensions must be between 0 and {limits.MAP_DIMENSION_MAX}")
        self.running = True
        self.width = width
        self.height = height
        self.tiles: list[list[Tile]] = [
            [Tile() for _ in range(width)] for _ in range(height)
        ]
        self.explosions = np.zeros((self.height, self.width), dtype=np.uint8)
        # Flame rings that still burn whoever enters them: (burns until, ring)
        self.burning_waves: List[Tuple[float, FlameWave]] = []
        self.players: List[Player] = []
        self.player_death_times: List[Tuple[UUID, str, float]] = []
        self.player_kills: Dict[UUID, int] = {}
        self.monster_kills: Dict[UUID, int] = {}
        self.player_map: Dict[str, int] = {}
        self.monsters: List[DynamicEntity] = []
        self.pickups: List[List[Optional[Pickup]]] = [
            [None for _ in range(width)] for _ in range(height)
        ]
        self.bombs: List[Bomb] = []
        # Bombs that have been accepted but are waiting on a delayed "plant"
        # event (see BOMB_PLACEMENT_DELAY). Tracked separately so the
        # one-bomb-per-tile rule also considers in-flight placements.
        self.pending_bombs: List[Bomb] = []
        self.explosion_times: Dict[Tuple[int, int], Tuple[float, int]] = (
            {}
        )  # (x, y) -> (start_time, type)
        self.event_resolver = EventResolver(resolve=self.resolve)
        self.movement = MovementSystem(self)
        self.input_queue = InputQueue()
        # FIXME this has to be set by the map so you don't start in illegal position
        self.starting_poses: List[Tuple[int, int]]
        self.prev_time = -1
        self.pending_sounds: List[int] = []
        self._sound_lock = Lock()
        self.teleports: List[Tuple[int, int]] = []
        self.switch_state = SwitchState.OFF
        self.security_doors: List[Tuple[int, int, Tile]] = []
        self.state_callback: Optional[Callable[[RenderState], None]] = None
        self._external_state_callback: Optional[Callable[[RenderState], None]] = None
        self.monster_controllers: List[MonsterController] = []
        self._bioslime_tick_active = False
        self._bioslime_sentinel = _BioslimeTick()
        self.spawn_type = spawn_type
        self.max_round_time = max_round_time
        self.round_start_time: Optional[float] = None
        self.log = get_logger()
        self.lighting_fx = lighting_fx
        self.death_penalty = parse_death_penalty(death_penalty)
        self.plant_cooldown = parse_plant_cooldown(plant_cooldown)
        self.reset_plant_cooldown_on_switch = reset_plant_cooldown_on_switch
        self._last_plant_times: dict[UUID, float] = {}
        self.starting_players = 0

    def set_render_callback(self, callback: Callable[[RenderState], None]) -> None:
        self._external_state_callback = callback
        self.state_callback = self._dispatch_render_state

    def _dispatch_render_state(self, state: RenderState) -> None:
        if self._external_state_callback:
            self._external_state_callback(state)
        for controller in self.monster_controllers:
            controller.push_state(state)

    def load_map(self, map_data: MapData) -> None:
        """Load map data into the engine."""
        self.width = map_data.width
        self.height = map_data.height
        self.tiles = map_data.tiles
        self.monsters = map_data.monsters
        self.map_data = map_data
        for pickup in list(map_data.tools):
            self.pickups[pickup.y][pickup.x] = pickup
        for pickup in list(map_data.treasures):
            self.pickups[pickup.y][pickup.x] = pickup

        # list teleports, here we add also weapon teleports
        for y, tiles in enumerate(self.tiles):
            for x, tile in enumerate(tiles):
                if tile.is_teleport():
                    self.teleports.append((x, y))

        # list security tiles
        for y, tiles in enumerate(self.tiles):
            for x, tile in enumerate(tiles):
                if tile.is_security_door():
                    self.security_doors.append((x, y, tile))

    def set_starting_points(self, num_players: Optional[int] = None):
        if num_players is not None:
            n = num_players
        else:
            n = len(self.players)
        self.starting_poses = get_spawn_points(n, self.map_data, self.spawn_type)

        d = 3
        for x, y in self.starting_poses:
            for offset in range(-d, d + 1):
                tile = self.get_tile(y + offset, x)
                if tile is not None and tile.diggable:
                    self.set_tile(y + offset, x, Tile.create_empty())
                tile = self.get_tile(y, x + offset)
                if tile is not None and tile.diggable:
                    self.set_tile(y, x + offset, Tile.create_empty())

    def start(self) -> None:
        """Start the game engine and event processing."""
        self.starting_players = len(self.players)
        self.round_start_time = Clock.now()
        # server should block commands during countdown, but to prevent premature
        # commands
        self.event_resolver.clear()
        self.input_queue.set_notify(self.event_resolver.notify)
        self.event_resolver.pre_process = self.process_inputs
        for actor in self.players + self.monsters:
            if actor.is_alive():
                actor.state = EntityState.IDLE
        self.event_resolver.start()
        self._start_monster_controllers()

        # Kick off the spreading tick for any bioslime authored into the map.
        # The tick chain is otherwise only started when a bioslime BOMB
        # resolves (_resolve_bioslime), so map-placed bioslime would sit inert
        # and never spread until a player happened to detonate one.
        if get_bioslime_map(self.tiles, self.height, self.width).any():
            self._schedule_bioslime_tick(self.round_start_time)

    def process_inputs(self) -> None:
        """Drain the input queue and apply commands. Called from the resolver thread.

        Movement commands are not applied here: each one becomes a "command"
        event at the drain time, so every event due before it resolves first
        (movement spec EVT-3). This is the single Clock.now() capture for them.
        """
        commands = self.input_queue.drain()
        if not commands:
            return
        now = Clock.now()
        for cmd in commands:
            if cmd.entity.state == EntityState.DEAD:
                continue
            if cmd.action.is_move():
                self.event_resolver.schedule_event(
                    Event(trigger_at=now, target=cmd, event_type="command")
                )
            elif cmd.action == Action.CHOOSE:
                if isinstance(cmd.entity, Player) and cmd.weapon is not None:
                    switched = cmd.entity.select(cmd.weapon)
                    if switched and self.reset_plant_cooldown_on_switch:
                        self._last_plant_times.pop(cmd.entity.id, None)
            elif cmd.action == Action.FIRE and isinstance(cmd.entity, Player):
                if self.plant_cooldown:
                    last_plant = self._last_plant_times.get(cmd.entity.id)
                    if last_plant is not None and cmd.timestamp < last_plant + self.plant_cooldown:
                        continue
                bomb = cmd.bomb
                if bomb is None:
                    bomb = cmd.entity.plant_bomb(cmd.timestamp)
                    if bomb is not None and cmd.direction is not None:
                        bomb.direction = cmd.direction
                if bomb is not None:
                    # GEN-5: bombs go into the actor's current tile.
                    bomb.x, bomb.y = self.movement.current_tile(cmd.entity)
                    # 1. Inventory check — must own this bomb type.
                    inv_index = None
                    for i, (bt, count) in enumerate(cmd.entity.inventory):
                        if bt == bomb.bomb_type and count > 0:
                            inv_index = i
                            break
                    if inv_index is None:
                        continue
                    # 2. Tile-occupancy check — one bomb per tile across
                    # both live bombs and in-flight delayed placements.
                    occupied = any(
                        b.x == bomb.x and b.y == bomb.y for b in self.bombs
                    ) or any(
                        b.x == bomb.x and b.y == bomb.y
                        for b in self.pending_bombs
                    )
                    if occupied:
                        continue
                    if not self._has_bomb_capacity():
                        self.log.warning("Skipped bomb placement: active bomb limit")
                        continue
                    # 3. Commit: decrement inventory and place.
                    bt, count = cmd.entity.inventory[inv_index]
                    cmd.entity.inventory[inv_index] = (bt, count - 1)
                    if self.plant_cooldown:
                        self._last_plant_times[cmd.entity.id] = cmd.timestamp
                    # Immediate-effect weapons fire on press — no spawn
                    # delay (they aren't pushable objects you'd want to
                    # step away from). Everything else gets the small
                    # placement delay so "plant and push" feels natural.
                    if bomb.bomb_type in IMMEDIATE_FIRE_BOMBS:
                        self.plant_bomb(bomb)
                    else:
                        self.pending_bombs.append(bomb)
                        plant_event = Event(
                            trigger_at=cmd.timestamp + BOMB_PLACEMENT_DELAY,
                            target=bomb,
                            event_type="plant",
                        )
                        self.event_resolver.schedule_event(plant_event)
            elif cmd.action == Action.FIRE:
                # Monsters only throw grenades. They have no inventory, and
                # their AI limits the fire rate.
                bomb = cmd.bomb
                if bomb is not None and bomb.bomb_type == BombType.GRENADE:
                    bomb.x, bomb.y = self.movement.current_tile(cmd.entity)
                    self.plant_bomb(bomb)
            elif cmd.action == Action.REMOTE:
                if isinstance(cmd.entity, Player):
                    self.detonate_remotes(cmd.entity)

    def _start_monster_controllers(self) -> None:
        for monster in self.monsters:
            if monster.entity_type == EntityType.GRENADE:
                continue  # projectiles, not AI
            controller = MonsterController(monster, self)
            self.monster_controllers.append(controller)
            controller.start()
        # Ensure dispatch is wired up even if no external callback was set
        if self.monster_controllers and self.state_callback is None:
            self.state_callback = self._dispatch_render_state

    def stop(self) -> None:
        """Stop the game engine and event processing."""
        for controller in self.monster_controllers:
            controller.stop()
        self.monster_controllers.clear()
        self.event_resolver.stop()
        self.event_resolver.clear()

    def create_player(self, session_player: SessionPlayer) -> bool:
        num_players = len(self.players)
        if num_players >= limits.PLAYERS_MAX or num_players >= len(self.starting_poses):
            self.log.warning("Skipped spawning %s: no available player slot", session_player.name)
            return False
        start_pose = self.starting_poses[num_players]
        player = Player(
            id=session_player.id,
            x=start_pose[1] + 0.5,
            y=start_pose[0] + 0.5,
            direction=Direction.RIGHT,
            name=session_player.name,
            sprite_id=num_players + 1,
            state=EntityState.IDLE,
            speed=3,
            fight_power=20,
            health=session_player.max_health,
            dig_power=session_player.dig_power,
            inventory=session_player.inventory,
            tools=session_player.tools,
            money=session_player.money,
        )
        return self._create_player(player)

    def remove_player(self, name: str) -> None:
        index = self.player_map.pop(name, None)
        if index is None:
            return

        player = self.players.pop(index)
        for i in range(index, len(self.players)):
            self.player_map[self.players[i].name] = i
        if player.is_alive():
            self._player_death(player)
        else:
            self.event_resolver.cancel_object_events(player.id)
        self.movement.forget(player)

    def _create_players(self, players: List[Player]) -> None:
        """Create players"""
        for player in players:
            self._create_player(player)

    def _create_player(self, player: Player) -> bool:
        """Create players"""
        if len(self.players) >= limits.PLAYERS_MAX:
            self.log.warning("Skipped spawning %s: the player limit was reached", player.name)
            return False
        self.players.append(player)
        idx = len(self.players) - 1
        self.player_map[player.name] = idx
        return True

    def get_player_by_name(self, name: str) -> Optional[Player]:
        idx = self.player_map.get(name)
        if idx is not None:
            return self.get_player_by_id(idx)
        else:
            return None

    def get_player_by_id(self, idx: int) -> Optional[Player]:
        if idx >= 0 and idx < len(self.players):
            return self.players[idx]
        else:
            return None

    def get_tile(self, x: int, y: int) -> Optional[Tile]:
        """Get tile at grid position."""
        if 0 <= x < self.width and 0 <= y < self.height:
            return self.tiles[y][x]
        return None

    def set_tile(self, x: int, y: int, tile: Tile) -> bool:
        """Set tile at grid position. Returns True if successful."""
        if 0 <= x < self.width and 0 <= y < self.height:
            self.tiles[y][x] = tile
            return True
        return False

    def _has_bomb_capacity(self) -> bool:
        count = len(self.bombs) + len(self.pending_bombs)
        return count < limits.SECTION_BYTES_MAX // Bomb.byte_size

    def queue_sound(self, sound: SoundType) -> bool:
        with self._sound_lock:
            if len(self.pending_sounds) >= limits.SECTION_BYTES_MAX:
                self.log.warning("Dropped %s sound: sound queue limit", sound.name)
                return False
            self.pending_sounds.append(sound)
            return True

    def plant_bomb(self, bomb: Bomb) -> bool:
        """Plant a bomb in the game and schedule its explosion event."""
        if not self._has_bomb_capacity():
            self.log.warning("Skipped bomb placement: active bomb limit")
            return False
        self.bombs.append(bomb)

        if bomb.bomb_type.is_timed():
            explosion_event = Event(
                trigger_at=bomb.placed_at + bomb.fuse_duration,
                target=bomb,
                event_type="explode",
            )
            self.event_resolver.schedule_event(explosion_event)
        elif bomb.bomb_type == BombType.FLAMETHROWER:
            # Flamethrower fires immediately
            explosion_event = Event(
                trigger_at=bomb.placed_at,
                target=bomb,
                event_type="explode",
            )
            self.event_resolver.schedule_event(explosion_event)
        elif bomb.bomb_type == BombType.FIRE_EXTINGUISHER:
            # Fire extinguisher fires immediately
            explosion_event = Event(
                trigger_at=bomb.placed_at,
                target=bomb,
                event_type="explode",
            )
            self.event_resolver.schedule_event(explosion_event)
        elif bomb.bomb_type == BombType.CLONE:
            # Clone fires immediately
            explosion_event = Event(
                trigger_at=bomb.placed_at,
                target=bomb,
                event_type="explode",
            )
            self.event_resolver.schedule_event(explosion_event)
        elif bomb.bomb_type == BombType.GRENADE:
            # Grenade fires immediately
            explosion_event = Event(
                trigger_at=bomb.placed_at,
                target=bomb,
                event_type="explode",
            )
            self.event_resolver.schedule_event(explosion_event)

        if self.lighting_fx is not None and bomb.bomb_type == BombType.NUKE:
            self._update_nuke_warning()

        # send renderstate
        if self.state_callback:
            self.state_callback(self.get_render_state(bomb.placed_at))
        return True

    def _place_through_teleport(self, bomb: Bomb) -> bool:
        """BMB-1, TEL-3: a bomb placed on a teleport appears next to another one.

        Returns False when no tile is free: the placement is cancelled and the
        owner keeps the bomb.
        """
        tile = self.get_tile(bomb.x, bomb.y)
        if tile is None or not tile.is_teleport():
            return True
        destination = self.movement.object_teleport_destination(
            (bomb.x, bomb.y), first_direction=None, pushed=False
        )
        if destination is None:
            self._refund_bomb(bomb)
            return False
        bomb.x, bomb.y = destination
        return True

    def _refund_bomb(self, bomb: Bomb) -> None:
        for player in self.players:
            if player.id != bomb.owner_id:
                continue
            if not add_bomb_to_inventory(player.inventory, bomb.bomb_type):
                self.log.warning("Skipped bomb refund for %s: bomb inventory limit", player.name)
            return

    def detonate_remotes(self, player: Player) -> None:
        now = Clock.now()
        for bomb in self.bombs:
            if (
                bomb.bomb_type in (BombType.SMALL_REMOTE, BombType.BIG_REMOTE)
                and bomb.owner_id == player.id
            ):
                explosion_event = Event(
                    trigger_at=now,
                    target=bomb,
                    event_type="explode",
                )
                self.event_resolver.schedule_event(explosion_event)

    def _trigger_bombs_in_area(
        self,
        source_bomb: Bomb,
        affected_area: np.ndarray,
        delay: float = 1.0 / 60.0,
        now: float = 0.0,
    ) -> None:
        """
        Trigger all bombs in the affected area to explode after a delay.

        Args:
            source_bomb: The bomb causing the explosion (will be skipped)
            affected_area: Boolean or numeric numpy array where truthy values indicate affected tiles
            delay: Time delay before triggered bombs explode (default 1/60s)
            now: Base timestamp for scheduling (0 = use Clock.now())
        """
        for other_bomb in self.bombs:
            if other_bomb is source_bomb:
                continue
            if affected_area[other_bomb.y, other_bomb.x]:
                self.event_resolver.reschedule_events_by_target(
                    other_bomb, "explode", delay, now
                )

    def _damage_entities_in_area(
        self,
        damage_array: np.ndarray,
        planter: UUID,
        already_hit: Optional[Set[UUID]] = None,
    ) -> None:
        """Damage players, monsters, and pickups in the affected area.

        Args:
            damage_array: Numeric numpy array where values indicate damage per tile.
            already_hit: Ids of players and monsters to skip. Those hit now are added.
        """
        if already_hit is None:
            already_hit = set()
        for player in self.players:
            if player.state == EntityState.DEAD or player.id in already_hit:
                continue
            px, py = self.movement.current_tile(player)
            dmg = damage_array[py, px]
            if dmg > 0:
                already_hit.add(player.id)
                player_died = player.take_damage(int(dmg))
                if player_died:
                    self._player_death(player, planter)

        for monster in self.monsters:
            if monster.state == EntityState.DEAD or monster.id in already_hit:
                continue
            mx, my = self.movement.current_tile(monster)
            if 0 <= mx < self.width and 0 <= my < self.height:
                dmg = damage_array[my, mx]
                if dmg > 0:
                    already_hit.add(monster.id)
                    died = monster.take_damage(int(dmg))
                    if died:
                        self._monster_death(monster, planter)

        for y in range(len(self.pickups)):
            for x in range(len(self.pickups[y])):
                if self.pickups[y][x] is not None and damage_array[y, x] > 0:
                    self.pickups[y][x] = None

    def _player_death(self, player: Player, killer: UUID = None):
        self.player_death_times.append((player.id, player.name, Clock.now()))
        self.queue_sound(SoundType.DIE)
        self.event_resolver.cancel_object_events(player.id)
        self.movement.forget(player)

        if self.death_penalty is not None:
            player.money = int(player.money * Decimal(str(self.death_penalty)))

        # record kill
        if killer is not None and player.id != killer:
            kills = self.player_kills.get(killer, 0)
            self.player_kills[killer] = kills + 1
            self.log.info(f"{killer} killed {player.name}. Total kills: {kills+1}")

        # ending condition: all dead
        number_players_alive = 0
        all_dead = True
        for player in self.players:
            if player.state != EntityState.DEAD:
                all_dead = False
                number_players_alive += 1

        if self.starting_players > 1 and number_players_alive == 1:
            self.running = False
        if all_dead:
            self.running = False

    def _monster_death(self, monster: DynamicEntity, killer: UUID = None):
        self.movement.forget(monster)
        kills = self.monster_kills.get(killer, 0)
        self.monster_kills[killer] = kills + 1
        self.log.info(
            f"{killer} killed {monster.id}. Total kills: {kills+1}"
        )

    def schedule_event(self, event: Event) -> None:
        """Schedule an event for later execution."""
        self.event_resolver.schedule_event(event)

    def cancel_event(self, event_id) -> bool:
        """Cancel a scheduled event."""
        return self.event_resolver.cancel_event(event_id)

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
            if self._place_through_teleport(target) and not self.plant_bomb(target):
                self._refund_bomb(target)
        elif isinstance(target, InputCommand) and event.event_type == "command":
            self.movement.handle_command(target, event.trigger_at)
        elif isinstance(target, DynamicEntity) and event.event_type in MOVEMENT_EVENT_TYPES:
            assert isinstance(event, MoveEvent)
            self.movement.resolve(target, event, event.trigger_at)
        elif isinstance(target, _BioslimeTick) and event.event_type == "bioslime_tick":
            self._bioslime_tick(event.trigger_at)
        elif isinstance(target, FlameWave) and event.event_type == "flame":
            self._resolve_flame_wave(target, event.trigger_at)

        # send renderstate — use event's logical time for consistent interpolation
        if self.state_callback:
            self.state_callback(self.get_render_state(event.trigger_at))

    def resolve_bomb(self, target: Bomb, event: Event, flags: ResolveFlags) -> None:
        """Resolve explosion events"""
        # C4 has special behavior - flood fill with c4 tiles instead of exploding
        if target.bomb_type == BombType.C4:
            self._resolve_c4(target)
            return

        # URETHANE has special behavior - flood fill with urethane tiles (no chain reaction)
        if target.bomb_type == BombType.URETHANE:
            self._resolve_urethane(target)
            return

        # FLAME_BARREL flood fills and damages all non-solid tiles in range
        if target.bomb_type == BombType.FLAME_BARREL:
            self._resolve_flame_barrel(target, now=event.trigger_at)
            return

        # CRACKER_BARREL does flood fill damage + scattered medium explosions
        if target.bomb_type == BombType.CRACKER_BARREL:
            self._resolve_cracker_barrel(target, event.trigger_at)
            return

        # DIGGER_BOMB only damages bedrock tiles using large explosion radius
        if target.bomb_type == BombType.DIGGER_BOMB:
            self._resolve_digger_bomb(target)
            return

        # BIOSLIME places a bioslime tile at bomb location
        if target.bomb_type == BombType.BIOSLIME:
            self._resolve_bioslime(target)
            return

        # METAL_PLATE places a concrete tile at bomb location
        if target.bomb_type == BombType.METAL_PLATE:
            self._resolve_metal_plate(target)
            return

        # FLAMETHROWER does a 90-degree cone flame in player's facing direction
        if target.bomb_type == BombType.FLAMETHROWER:
            self._resolve_flamethrower(target, now=event.trigger_at)
            return

        # FIRE_EXTINGUISHER defuses bombs in a 90-degree cone
        if target.bomb_type == BombType.FIRE_EXTINGUISHER:
            self._resolve_fire_extinguisher(target, now=event.trigger_at)
            return

        # CLONE spawns a decoy entity
        if target.bomb_type == BombType.CLONE:
            self._resolve_clone(target)
            return

        # TELEPORT places a tunnel tile at bomb location
        if target.bomb_type == BombType.TELEPORT:
            self._resolve_teleport(target, event.trigger_at)
            return

        # GRENADE is a thrown projectile
        if target.bomb_type == BombType.GRENADE:
            self._resolve_grenade(target, now=event.trigger_at)
            return

        # Grasshopper bombs have special spawning behavior after explosion
        is_grasshopper = target.bomb_type in (
            BombType.GRASSHOPPER,
            BombType.GRASSHOPPER_HOP,
        )

        # Get explosion instance and calculate damage pattern. Cross explosions
        # halt their arms at concrete tiles; other explosions ignore the mask.
        explosion = EXPLOSION_MAP[target.explosion_type]
        if target.explosion_type in (
            ExplosionType.SMALL_CROSS,
            ExplosionType.BIG_CROSS,
        ):
            blockers = get_concrete_map(self.tiles, self.height, self.width)
        else:
            blockers = np.zeros((self.height, self.width), dtype=bool)
        damage_array = explosion.calculate_damage(target.x, target.y, blockers)

        # Choose visual code for the explosion array
        visual = (
            ExplosionVisual.NUKE
            if target.explosion_type == ExplosionType.NUKE
            else ExplosionVisual.EXPLOSION
        )

        # Track C4 tiles that will be hit for chain reaction
        c4_tiles_hit = []

        # Apply damage to tiles
        for y in range(self.height):
            for x in range(self.width):
                dmg = damage_array[y, x]
                if dmg > 0:
                    tile = self.get_tile(x, y)
                    if tile:
                        # Check if this is a C4 tile before damaging
                        if tile.tile_type == TileType.C4:
                            c4_tiles_hit.append((x, y))
                        tile.take_damage(dmg, target.explosion_type)
                        if not tile.solid:
                            self.explosions[y, x] = visual

        # Schedule chain explosions for C4 tiles that were hit (1/60s delay)
        chain_delay = 1.0 / 60.0
        current_time = event.trigger_at
        for cx, cy in c4_tiles_hit:
            c4_bomb = Bomb(
                x=cx,
                y=cy,
                bomb_type=BombType.C4_TILE,
                placed_at=current_time,
                owner_id=target.owner_id,
            )
            explosion_event = Event(
                trigger_at=current_time + chain_delay,
                target=c4_bomb,
                event_type="explode",
            )
            self.event_resolver.schedule_event(explosion_event)

        # Trigger any bombs in the damage area
        self._trigger_bombs_in_area(target, damage_array, now=event.trigger_at)

        # Damage players, monsters, and pickups
        self._damage_entities_in_area(damage_array, target.owner_id)

        # Grasshopper: spawn next hop if we haven't reached 13 explosions
        if is_grasshopper:
            self._spawn_grasshopper_hop(target, current_time)

        if target.bomb_type == BombType.C4_TILE:
            pass  # No sound for C4 tile chain explosions
        elif target.bomb_type == BombType.SMALL_BOMB:
            self.queue_sound(SoundType.SMALL_EXPLOSION)
        elif target.explosion_type == ExplosionType.SMALL:
            self.queue_sound(SoundType.SMALL_EXPLOSION)
        else:
            self.queue_sound(SoundType.EXPLOSION)

        # Remove bomb from list
        if target in self.bombs:
            self.bombs.remove(target)

        if self.lighting_fx is not None:
            if target.bomb_type == BombType.NUKE:
                self._update_nuke_warning()
            if target.explosion_type == ExplosionType.NUKE:
                self.lighting_fx.nuke()
            elif target.explosion_type == ExplosionType.LARGE:
                self.lighting_fx.big_bomb()
            elif target.explosion_type == ExplosionType.MEDIUM:
                self.lighting_fx.medium_bomb()
            elif target.explosion_type == ExplosionType.SMALL:
                self.lighting_fx.small_bomb()
            else:
                self.lighting_fx.random_bomb()

    def _resolve_c4(self, bomb: Bomb) -> None:
        """Resolve C4 bomb - flood fill empty tiles with c4_tiles."""
        # Get solid map (True = solid, we need inverse for flood fill which expects True = walkable)
        solid_map = get_solid_map(self.tiles, self.height, self.width)
        walkable_map = ~solid_map  # Invert: True = empty/walkable

        # Flood fill from bomb position, max 8 tiles away
        fill_mask = flood_fill(walkable_map, (bomb.y, bomb.x), max_dist=8)

        # Convert all filled empty tiles to c4_tiles, except those with a pickup
        for y in range(self.height):
            for x in range(self.width):
                if fill_mask[y, x] and self.pickups[y][x] is None:
                    tile = self.get_tile(x, y)
                    if tile and tile.tile_type == TileType.EMPTY:
                        self.set_tile(x, y, Tile.create_c4())
        self.queue_sound(SoundType.URETHANE)

        # Remove bomb from list
        if bomb in self.bombs:
            self.bombs.remove(bomb)

    def _resolve_urethane(self, bomb: Bomb) -> None:
        """Resolve URETHANE bomb - flood fill empty tiles with urethane tiles (no chain reaction)."""
        # Get solid map (True = solid, we need inverse for flood fill which expects True = walkable)
        solid_map = get_solid_map(self.tiles, self.height, self.width)
        walkable_map = ~solid_map  # Invert: True = empty/walkable

        # Flood fill from bomb position, max 8 tiles away
        fill_mask = flood_fill(walkable_map, (bomb.y, bomb.x), max_dist=8)

        # Convert all filled empty tiles to urethane tiles, except those with a pickup
        for y in range(self.height):
            for x in range(self.width):
                if fill_mask[y, x] and self.pickups[y][x] is None:
                    tile = self.get_tile(x, y)
                    if tile and tile.tile_type == TileType.EMPTY:
                        self.set_tile(x, y, Tile.create_urethane())

        self.queue_sound(SoundType.URETHANE)

        # Remove bomb from list
        if bomb in self.bombs:
            self.bombs.remove(bomb)

    def _resolve_bioslime(self, bomb: Bomb) -> None:
        """Resolve BIOSLIME bomb - place a bioslime tile at bomb location."""
        tile = self.get_tile(bomb.x, bomb.y)
        if tile and tile.tile_type == TileType.EMPTY:
            self.set_tile(bomb.x, bomb.y, Tile.create_bioslime())
            self._schedule_bioslime_tick(bomb.placed_at)

        self.queue_sound(
            SoundType.URETHANE
        )  # FIXME: Use urethane sound for now

        # Remove bomb from list
        if bomb in self.bombs:
            self.bombs.remove(bomb)

    def _schedule_bioslime_tick(self, now: float) -> None:
        """Schedule the next bioslime tick if not already active."""
        if self._bioslime_tick_active:
            return
        self._bioslime_tick_active = True
        event = Event(
            trigger_at=now + 0.25,
            target=self._bioslime_sentinel,
            event_type="bioslime_tick",
        )
        self.event_resolver.schedule_event(event)

    def _bioslime_tick(self, now: float) -> None:
        """Process one bioslime spreading tick."""
        self._bioslime_tick_active = False

        bioslime = get_bioslime_map(self.tiles, self.height, self.width)

        # Stop if all bioslime is gone
        if not bioslime.any():
            return

        # Bioslime spreads to walkable tiles, but not over items or teleports
        walkable = ~get_solid_map(self.tiles, self.height, self.width)
        for y in range(self.height):
            for x in range(self.width):
                if self.pickups[y][x] is not None or self.tiles[y][x].is_teleport():
                    walkable[y, x] = False

        # Frontier: bioslime tiles with at least one walkable cardinal neighbor
        # Pad walkable with False border, then slice to check all 4 neighbors
        padded = np.pad(walkable, 1, constant_values=False)
        has_walkable_neighbor = (
            padded[:-2, 1:-1]  # up
            | padded[2:, 1:-1]  # down
            | padded[1:-1, :-2]  # left
            | padded[1:-1, 2:]  # right
        )
        frontier = bioslime & has_walkable_neighbor

        # Process frontier tiles
        ys, xs = np.where(frontier)
        for y, x in zip(ys, xs):
            tile = self.tiles[y][x]
            tile.spread_ticks -= 1
            if tile.spread_ticks <= 0:
                # Find walkable cardinal neighbors
                neighbors = []
                if y > 0 and walkable[y - 1, x]:
                    neighbors.append((x, y - 1))
                if y < self.height - 1 and walkable[y + 1, x]:
                    neighbors.append((x, y + 1))
                if x > 0 and walkable[y, x - 1]:
                    neighbors.append((x - 1, y))
                if x < self.width - 1 and walkable[y, x + 1]:
                    neighbors.append((x + 1, y))

                if neighbors:
                    nx, ny = random.choice(neighbors)
                    self.set_tile(nx, ny, Tile.create_bioslime())

                # Reset timer so it can spread again
                tile.spread_ticks = random.randint(4, 8)

        # Always reschedule as long as bioslime exists
        self._schedule_bioslime_tick(now)

    def _resolve_metal_plate(self, bomb: Bomb) -> None:
        """Resolve METAL_PLATE bomb - place a concrete tile at bomb location."""
        tile = self.get_tile(bomb.x, bomb.y)
        if tile and tile.tile_type == TileType.EMPTY:
            self.set_tile(bomb.x, bomb.y, Tile.create_concrete())

        self.queue_sound(
            SoundType.URETHANE
        )  # FIXME: Use urethane sound for now

        # Remove bomb from list
        if bomb in self.bombs:
            self.bombs.remove(bomb)

    def _resolve_flamethrower(self, bomb: Bomb, now: float = 0.0) -> None:
        """Resolve FLAMETHROWER - flame cone in player's facing direction."""
        cfg = FLAMETHROWER_CONFIG
        direction = bomb.direction if bomb.direction is not None else Direction.DOWN
        self._start_flame(
            Flame(bomb, damage=cfg["damage"]), cfg["max_distance"], direction, now
        )
        self.queue_sound(SoundType.EXPLOSION)

    def _resolve_fire_extinguisher(self, bomb: Bomb, now: float = 0.0) -> None:
        """Resolve FIRE_EXTINGUISHER - smoke cone that defuses bombs."""
        cfg = FIRE_EXTINGUISHER_CONFIG
        direction = bomb.direction if bomb.direction is not None else Direction.DOWN
        self._start_flame(
            Flame(bomb, extinguisher=True), cfg["max_distance"], direction, now
        )

    def _start_flame(
        self,
        flame: Flame,
        max_distance: int,
        direction: Optional[Direction],
        now: float,
    ) -> None:
        """Burn the first ring of a flame and queue the rest as events."""
        bomb = flame.source
        walkable = ~get_solid_map(self.tiles, self.height, self.width)
        rings = calculate_flame_rings(
            walkable, (bomb.x, bomb.y), max_distance, direction
        )
        for i, mask in enumerate(rings):
            wave = FlameWave(flame, mask)
            if direction is not None:
                dx, dy = DIRECTION_VECTORS[direction]
                ahead = (bomb.x + dx * (i + 1), bomb.y + dy * (i + 1))
                if self.get_tile(*ahead) is not None and mask[ahead[1], ahead[0]]:
                    wave.shooter_safe_tile = ahead
            if i == 0:
                self._resolve_flame_wave(wave, now)
                continue
            self.event_resolver.schedule_event(
                Event(
                    trigger_at=now + i * FLAME_SPREAD_INTERVAL,
                    target=wave,
                    event_type="flame",
                )
            )

        # Remove bomb from list
        if bomb in self.bombs:
            self.bombs.remove(bomb)

    def _resolve_flame_wave(self, wave: FlameWave, now: float) -> None:
        """Apply one ring of a flame to the tiles, bombs and entities in it."""
        flame = wave.flame
        visual = (
            ExplosionVisual.EXTINGUISHER
            if flame.extinguisher
            else ExplosionVisual.EXPLOSION
        )
        for y, x in np.argwhere(wave.mask):
            tile = self.tiles[y][x]
            if not flame.extinguisher:
                tile.take_damage(flame.damage)
            if not tile.solid:
                self.explosions[y, x] = visual

        self.burning_waves.append((now + FLAME_SPREAD_INTERVAL, wave))

        if flame.extinguisher:
            self._defuse_bombs_in_area(flame.source, wave.mask, now)
            for monster in list(self.monsters):
                if monster.entity_type == EntityType.GRENADE:
                    x, y = self.movement.current_tile(monster)
                    if wave.mask[y, x]:
                        self._defuse_grenade(monster)
            return

        self._trigger_bombs_in_area(flame.source, wave.mask, now=now)
        spared = {
            p.id for p in self.players if wave.spares(p.id, self.movement.current_tile(p))
        }
        hit = flame.hit | spared
        self._damage_entities_in_area(
            wave.mask * flame.damage, flame.source.owner_id, already_hit=hit
        )
        flame.hit |= hit - spared

    def _defuse_grenade(self, grenade: DynamicEntity) -> None:
        """A flying grenade in extinguisher smoke disappears without exploding."""
        self.movement.forget(grenade)
        self.monsters.remove(grenade)

    def enter_flames(self, actor: DynamicEntity, now: float) -> None:
        """Apply flame rings to an actor that moved into one between flame events.

        A ring burns until the next one starts. Otherwise an actor moving
        against the flame could swap tiles with it and pass unharmed. Flames
        damage players and monsters, extinguisher smoke defuses grenades.
        """
        self.burning_waves = [w for w in self.burning_waves if w[0] >= now]
        x, y = self.movement.current_tile(actor)
        is_grenade = actor.entity_type == EntityType.GRENADE
        for _, wave in self.burning_waves:
            flame = wave.flame
            if flame.extinguisher != is_grenade:
                continue
            if is_grenade:
                if wave.mask[y, x]:
                    self._defuse_grenade(actor)
                    return
                continue
            if not wave.mask[y, x] or actor.id in flame.hit or wave.spares(actor.id, (x, y)):
                continue
            flame.hit.add(actor.id)
            if actor.take_damage(flame.damage):
                if isinstance(actor, Player):
                    self._player_death(actor, flame.source.owner_id)
                else:
                    self._monster_death(actor, flame.source.owner_id)
                return

    def _defuse_bombs_in_area(
        self, source_bomb: Bomb, affected_area: np.ndarray, now: float
    ) -> None:
        """Defuse all bombs in the affected area, except the source."""
        defuse_delay = 24 * 60 * 60  # 24 hours in seconds
        nuke_defused = False
        for other_bomb in self.bombs:
            if other_bomb is source_bomb:
                continue
            if affected_area[other_bomb.y, other_bomb.x]:
                other_bomb.state = BombState.DEFUSED
                if other_bomb.bomb_type == BombType.NUKE:
                    nuke_defused = True
                # Reschedule explosion to 24 hours from now
                self.event_resolver.reschedule_events_by_target(
                    other_bomb, "explode", defuse_delay, now
                )

        if nuke_defused and self.lighting_fx is not None:
            self._update_nuke_warning()

    def _update_nuke_warning(self) -> None:
        assert self.lighting_fx is not None
        self.lighting_fx.nuke_warning(any(
            bomb.bomb_type == BombType.NUKE and bomb.state == BombState.ACTIVE
            for bomb in self.bombs
        ))

    def _resolve_clone(self, bomb: Bomb) -> None:
        """Resolve CLONE bomb - spawns a decoy entity."""
        # TODO: Implement decoy entity spawning
        pass

        # Remove bomb from list
        if bomb in self.bombs:
            self.bombs.remove(bomb)

    def _resolve_teleport(self, bomb: Bomb, now: float) -> None:
        """Resolve TELEPORT bomb - places a tunnel tile at bomb location."""
        tile = self.get_tile(bomb.x, bomb.y)
        if tile and tile.tile_type == TileType.EMPTY:
            self.set_tile(bomb.x, bomb.y, Tile.create_tunnel())
            # Add to teleport list
            self.teleports.append((bomb.x, bomb.y))
            self.movement.on_teleport_created(bomb.x, bomb.y, now)

        self.queue_sound(
            SoundType.URETHANE
        )  # FIXME: Use urethane sound for now

        # Remove bomb from list
        if bomb in self.bombs:
            self.bombs.remove(bomb)

    def _resolve_grenade(self, bomb: Bomb, now: float = 0.0) -> None:
        """Resolve GRENADE - create a grenade projectile entity."""
        if (len(self.monsters) + 1) * DynamicEntity.byte_size > limits.SECTION_BYTES_MAX:
            self.log.warning("Skipped grenade launch: active monster and projectile limit")
            if bomb in self.bombs:
                self.bombs.remove(bomb)
            self._refund_bomb(bomb)
            return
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

        # Start the grenade moving (GRN-1)
        self.movement.start_grenade(grenade, now)

        # Remove bomb from list
        if bomb in self.bombs:
            self.bombs.remove(bomb)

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

    def _resolve_flame_barrel(self, bomb: Bomb, now: float = 0.0) -> None:
        """Resolve FLAME_BARREL bomb - flame that spreads to all directions."""
        cfg = FLAME_BARREL_CONFIG
        self._start_flame(
            Flame(bomb, damage=cfg["damage"]), cfg["max_distance"], None, now
        )
        self.queue_sound(SoundType.EXPLOSION)

    def _resolve_cracker_barrel(self, bomb: Bomb, now: float = 0.0) -> None:
        """Resolve CRACKER_BARREL bomb - flood fill damage + scattered medium explosions."""
        cfg = CRACKER_BARREL_CONFIG
        current_time = now

        # Get solid map for flood fill
        solid_map = get_solid_map(self.tiles, self.height, self.width)
        walkable_map = ~solid_map

        # Flood fill from bomb position (like flame barrel but shorter range)
        fill_mask = flood_fill(
            walkable_map, (bomb.y, bomb.x), max_dist=cfg["flood_fill_distance"]
        )

        # Apply damage to all tiles in the flood fill area
        damage = cfg["flood_fill_damage"]
        for y in range(self.height):
            for x in range(self.width):
                if fill_mask[y, x]:
                    tile = self.get_tile(x, y)
                    if tile:
                        tile.take_damage(damage)
                        if not tile.solid:
                            self.explosions[y, x] = 1

        # Trigger any bombs in the flood fill area
        self._trigger_bombs_in_area(bomb, fill_mask, now=now)

        # Damage players, monsters, and pickups
        self._damage_entities_in_area(
            fill_mask * cfg["flood_fill_damage"], bomb.owner_id
        )

        # Schedule scattered medium explosions
        scatter_count = cfg["scatter_explosions"]
        scatter_dist = cfg["scatter_distance"]
        interval = cfg["scatter_interval"]

        for i in range(scatter_count):
            # Random position up to scatter_dist away
            offset_x = random.randint(-scatter_dist, scatter_dist)
            offset_y = random.randint(-scatter_dist, scatter_dist)
            new_x = bomb.x + offset_x
            new_y = bomb.y + offset_y

            # Clamp to game area with 1-tile border
            new_x = max(1, min(self.width - 2, new_x))
            new_y = max(1, min(self.height - 2, new_y))

            # Create a medium explosion bomb (using C4_TILE type for instant explosion)
            scatter_bomb = Bomb(
                x=new_x,
                y=new_y,
                bomb_type=BombType.C4_TILE,  # Reuse C4_TILE for medium instant explosion
                placed_at=current_time,
                owner_id=bomb.owner_id,
            )

            # Schedule at 1/60 second intervals
            trigger_time = current_time + (i * interval)
            explosion_event = Event(
                trigger_at=trigger_time,
                target=scatter_bomb,
                event_type="explode",
            )
            self.event_resolver.schedule_event(explosion_event)

        self.queue_sound(SoundType.EXPLOSION)

        # Remove bomb from list
        if bomb in self.bombs:
            self.bombs.remove(bomb)

    def _resolve_digger_bomb(self, bomb: Bomb) -> None:
        """Resolve DIGGER_BOMB - only damages bedrock tiles using large explosion radius."""
        # Use LARGE explosion pattern
        explosion = EXPLOSION_MAP[ExplosionType.LARGE]
        solids = np.zeros((self.height, self.width), dtype=bool)
        damage_array = explosion.calculate_damage(bomb.x, bomb.y, solids)

        # Apply damage only to bedrock tiles
        for y in range(self.height):
            for x in range(self.width):
                dmg = damage_array[y, x]
                if dmg > 0:
                    tile = self.get_tile(x, y)
                    if tile and tile.tile_type == TileType.BEDROCK:
                        tile.take_damage(dmg)
                        # Show explosion visual on the tile
                        self.explosions[y, x] = 1

        self.queue_sound(SoundType.EXPLOSION)

        # Remove bomb from list
        if bomb in self.bombs:
            self.bombs.remove(bomb)

    def _spawn_grasshopper_hop(self, source_bomb: Bomb, current_time: float) -> None:
        """
        Spawn the next grasshopper hop bomb after an explosion.
        Configuration is loaded from GRASSHOPPER_CONFIG in bomb_dictionary.py.
        """
        if not self._has_bomb_capacity():
            self.log.warning("Skipped grasshopper hop: active bomb limit")
            return
        cfg = GRASSHOPPER_CONFIG

        # Count this explosion
        new_hop_count = source_bomb.hop_count + 1

        # Stop after max hops
        if new_hop_count >= cfg["max_hops"]:
            return

        # Possible positions: up to max_hop_distance away in each direction,
        # clamped to the game area with a 1-tile border
        max_dist = cfg["max_hop_distance"]
        offsets = range(-max_dist, max_dist + 1)
        targets = [
            (
                max(1, min(self.width - 2, source_bomb.x + offset_x)),
                max(1, min(self.height - 2, source_bomb.y + offset_y)),
            )
            for offset_x in offsets
            for offset_y in offsets
        ]
        # Avoid concrete, unless there is nothing else in range
        free_targets = [
            (x, y) for x, y in targets if self.tiles[y][x].tile_type != TileType.CONCRETE
        ]
        new_x, new_y = random.choice(free_targets or targets)

        # Determine explosion type for next hop
        if source_bomb.bomb_type == BombType.GRASSHOPPER:
            # First hop after initial bomb: random from first_hop_explosions
            next_explosion = random.choice(cfg["first_hop_explosions"])
        else:
            # Subsequent hops: shrink/stay/grow based on configured chances
            current_explosion = source_bomb.explosion_type
            explosion_order = cfg["explosion_order"]
            roll = random.random()

            if roll < cfg["shrink_chance"]:
                # Shrink: move down in explosion_order, stay at minimum
                try:
                    idx = explosion_order.index(current_explosion)
                    next_explosion = explosion_order[max(0, idx - 1)]
                except ValueError:
                    next_explosion = explosion_order[0]
            elif roll < cfg["shrink_chance"] + cfg["stay_chance"]:
                # Stay same
                next_explosion = current_explosion
            else:
                # Grow: move up in explosion_order, stay at maximum
                try:
                    idx = explosion_order.index(current_explosion)
                    next_explosion = explosion_order[
                        min(len(explosion_order) - 1, idx + 1)
                    ]
                except ValueError:
                    next_explosion = explosion_order[-1]

        # Random fuse between configured min and max
        fuse_time = random.uniform(cfg["fuse_min"], cfg["fuse_max"])

        # Create the hop bomb
        hop_bomb = Bomb(
            x=new_x,
            y=new_y,
            bomb_type=BombType.GRASSHOPPER_HOP,
            placed_at=current_time,
            owner_id=source_bomb.owner_id,
            fuse_override=fuse_time,
            explosion_override=next_explosion,
            hop_count=new_hop_count,
        )

        # Add to bombs list and schedule explosion
        self.bombs.append(hop_bomb)
        explosion_event = Event(
            trigger_at=current_time + fuse_time,
            target=hop_bomb,
            event_type="explode",
        )
        self.event_resolver.schedule_event(explosion_event)

    def use_switch(self) -> None:
        if self.switch_state == SwitchState.OFF:
            for x, y, _ in self.security_doors:
                self.set_tile(x, y, Tile.create_empty())
        else:
            for x, y, tile in self.security_doors:
                self.set_tile(x, y, tile)

        self.switch_state = self.switch_state.switch()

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
                            self.queue_sound(SoundType.DIE)
                            self._monster_death(agent, other.id)
                        break

    def _interpolate_entity_position(
        self, entity: DynamicEntity, render_entity: DynamicEntity, now: float
    ) -> None:
        """Write the position along the entity's movement event to render_entity.

        The speed sent is the one the event implies (slower while pushing), so
        the client extrapolates at the same rate.
        """
        motion = self.movement.render_motion(entity, now)
        if motion is None:
            return
        render_entity.x, render_entity.y, render_entity.speed = motion

    @staticmethod
    def tilemap_to_numpy(tiles: list[list[Tile]]) -> np.ndarray:
        return np.array(
            [[tile.visual_id for tile in row] for row in tiles], dtype=np.uint8
        )

    def get_render_state(self, now: Optional[float] = None) -> RenderState:
        """Build and return a RenderState for the renderer."""
        # round time limit
        round_time_left = -1
        if self.max_round_time > 0:
            if self.round_start_time is not None:
                elapsed = Clock.now() - self.round_start_time
                round_time_left = self.max_round_time - elapsed
                if elapsed > self.max_round_time:
                    self.running = False
            else:
                round_time_left = self.max_round_time

        # Build tilemap as 2D numpy array
        tilemap = GameEngine.tilemap_to_numpy(self.tiles)
        explosions_copy = self.explosions.copy()

        self.cleanup_render_state()

        # Deep copy entities and interpolate positions for rendering
        render_players = [deepcopy(p) for p in self.players]
        render_monsters = [deepcopy(m) for m in self.monsters]

        if now is None:
            now = Clock.now()
        for player, render_player in zip(self.players, render_players):
            self._interpolate_entity_position(player, render_player, now)

        for monster, render_monster in zip(self.monsters, render_monsters):
            self._interpolate_entity_position(monster, render_monster, now)

        with self._sound_lock:
            sounds = self.pending_sounds.copy()
            self.pending_sounds.clear()

        for bomb in self.bombs:
            bomb.fuse_pct = bomb.get_fuse_percentage(now)

        return RenderState(
            width=self.width,
            height=self.height,
            tilemap=tilemap,
            explosions=explosions_copy,
            players=render_players,
            monsters=render_monsters,
            pickups=list(
                filter(lambda x: x is not None, chain.from_iterable(self.pickups))
            ),
            bombs=self.bombs,
            server_time=now,
            sounds=sounds,
            running=self.running,
            round_time_left=round_time_left,
        )

    def cleanup_render_state(self):
        # clean explosions array (0=none)
        self.explosions.fill(0)

    def clamp_to_map_size(
        self, x: Optional[Union[int, float]], y: Optional[Union[int, float]]
    ) -> Tuple[Union[int, float], Union[int, float]]:
        if not x:
            x = 0
        if not y:
            y = 0
        return self.clamp_x(x), self.clamp_y(y)

    def clamp_x(self, x: Union[int, float]):
        return clamp(x, 0, self.width)

    def clamp_y(self, y: Union[int, float]):
        return clamp(y, 0, self.height)
