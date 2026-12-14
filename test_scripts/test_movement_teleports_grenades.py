"""Movement spec: teleports (TEL, TCE-2), grenades (GRN) and bomb placement (BMB-1)."""

from game_engine.agent_state import Action
from game_engine.entities.bomb import Bomb, BombType
from game_engine.entities.dynamic_entity import Direction, DynamicEntity, EntityState
from game_engine.entities.tile import Tile
from game_engine.input_queue import InputCommand

from test_scripts.movement_harness import World

TELEPORT_CORRIDOR = ["##########", "#PT...T..#", "##########"]


# --------------------------------------------------------------- teleports

def test_teleport_sends_actor_on_with_same_facing(monkeypatch):
    w = World(monkeypatch, TELEPORT_CORRIDOR)
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.run_until(1.0)
    assert (p.x, p.y) == (6.5, 1.5)
    assert w.current_tile(p) == (6, 1)
    assert p.direction == Direction.RIGHT
    assert p.state == EntityState.WALK
    assert w.movement_event(p).trigger_at == 1.5


def test_reversing_over_arrival_teleport_does_not_send_back(monkeypatch):
    w = World(monkeypatch, TELEPORT_CORRIDOR)
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.command(p, Action.LEFT, at=1.25)
    w.run_until(1.5)
    assert (p.x, p.y) == (6.5, 1.5)
    assert w.current_tile(p) == (6, 1)
    assert p.state == EntityState.WALK


def test_teleport_fires_again_after_leaving_and_coming_back(monkeypatch):
    w = World(monkeypatch, TELEPORT_CORRIDOR)
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.command(p, Action.LEFT, at=1.6)
    w.run_until(2.2)
    assert w.current_tile(p) == (2, 1)
    assert (p.x, p.y) == (2.5, 1.5)


def test_single_teleport_does_nothing(monkeypatch):
    w = World(monkeypatch, ["######", "#PT..#", "######"])
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.run_until(1.0)
    assert (p.x, p.y) == (2.5, 1.5)
    assert p.state == EntityState.WALK


def test_turn_snap_onto_teleport_does_not_teleport(monkeypatch):
    w = World(monkeypatch, ["#####", "#PT.#", "#..T#", "#####"])
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.command(p, Action.DOWN, at=0.75)
    assert (p.x, p.y) == (2.5, 1.5)
    assert w.current_tile(p) == (2, 1)
    assert p.state == EntityState.WALK
    assert p.direction == Direction.DOWN


def test_boulder_pushed_into_teleport_appears_next_to_other_teleport(monkeypatch):
    w = World(monkeypatch, ["#########", "#P.BT##T#", "#######.#", "#########"])
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.run_until(3.0)
    assert w.tile(7, 2).is_boulder()
    assert not w.tile(3, 1).solid
    assert w.tile(4, 1).is_teleport()


def test_push_into_teleport_with_no_free_exit_fails(monkeypatch):
    w = World(monkeypatch, ["#########", "#P.BT##T#", "#########"])
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.run_until(3.0)
    assert w.tile(3, 1).is_boulder()
    assert p.state == EntityState.IDLE


# ------------------------------------------------------------------ grenades

def throw_grenade(w: World, x: int, y: int, direction=Direction.RIGHT) -> DynamicEntity:
    grenade = DynamicEntity.create_grenade(
        x=x + 0.5, y=y + 0.5, direction=direction, owner_id=None, speed=1.0
    )
    w.engine.monsters.append(grenade)
    w.engine.movement.start_grenade(grenade, w.now)
    return grenade


def record_grenade_explosions(w: World, monkeypatch):
    hits = []
    original = w.engine._explode_grenade

    def spy(grenade, x, y, now=0.0):
        hits.append((x, y, now))
        original(grenade, x, y, now=now)

    monkeypatch.setattr(w.engine, "_explode_grenade", spy)
    return hits


def test_grenade_explodes_in_front_of_wall(monkeypatch):
    w = World(monkeypatch, ["####", "#..#", "####"])
    hits = record_grenade_explosions(w, monkeypatch)
    g = throw_grenade(w, 1, 1)
    w.run_until(1.0)
    assert hits == [(2, 1, 1.0)]
    assert g not in w.engine.monsters


def test_grenade_explodes_at_diggable_tile_without_digging(monkeypatch):
    w = World(monkeypatch, ["#####", "#..d#", "#####"])
    hits = record_grenade_explosions(w, monkeypatch)
    g = throw_grenade(w, 1, 1)
    w.run_until(1.0)
    assert hits == [(2, 1, 1.0)]
    assert g.state == EntityState.WALK  # never DIG


def test_grenade_passes_over_landmine(monkeypatch):
    """GRN-4: landmines do not explode for grenades."""
    w = World(monkeypatch, ["######", "#.L..#", "######"])
    hits = record_grenade_explosions(w, monkeypatch)
    landmine = w.bomb_at(2, 1)
    throw_grenade(w, 1, 1)
    w.run_until(1.2)
    assert hits == []
    assert landmine in w.engine.bombs


def test_grenade_explodes_at_pickup(monkeypatch):
    """GRN-4: a grenade explodes at a pickup."""
    w = World(monkeypatch, ["######", "#.$..#", "######"])
    hits = record_grenade_explosions(w, monkeypatch)
    throw_grenade(w, 1, 1)
    w.run_until(1.0)
    assert hits == [(2, 1, 1.0)]


def test_grenade_explodes_entering_tile_with_actor(monkeypatch):
    w = World(monkeypatch, ["######", "#..Q.#", "######"])
    hits = record_grenade_explosions(w, monkeypatch)
    throw_grenade(w, 1, 1)
    w.run_until(1.5)
    assert hits == [(3, 1, 1.5)]


def test_grenade_uses_teleport(monkeypatch):
    """GRN-4, TEL-1: grenades use teleports."""
    w = World(monkeypatch, ["##########", "#.T...T..#", "##########"])
    g = throw_grenade(w, 1, 1)
    w.run_until(1.0)
    assert (g.x, g.y) == (6.5, 1.5)
    assert g.state == EntityState.WALK


def test_grenade_ignores_commands(monkeypatch):
    w = World(monkeypatch, ["######", "#....#", "######"])
    g = throw_grenade(w, 1, 1)
    event = w.movement_event(g)
    w.command(g, Action.STOP, at=0.2)
    assert w.movement_event(g) is event


# --------------------------------------------------------- bomb placement

def place_bomb(w: World, player, at: float) -> Bomb:
    player.inventory = [(BombType.SMALL_BOMB, 1)]
    bomb = Bomb(x=0, y=0, bomb_type=BombType.SMALL_BOMB, placed_at=at, owner_id=player.id)
    w.run_until(at)
    w.engine.input_queue.submit(
        InputCommand(entity=player, action=Action.FIRE, timestamp=at, bomb=bomb)
    )
    w.engine.process_inputs()
    return bomb


def test_bomb_goes_into_current_tile(monkeypatch):
    """GEN-5, BMB-1, CMD-5: the bomb goes into the current tile; the state does not change."""
    w = World(monkeypatch, ["######", "#P...#", "######"])
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.command(p, Action.STOP, at=0.5)  # exactly on the boundary, now in (2, 1)
    bomb = place_bomb(w, p, at=0.5)
    assert (bomb.x, bomb.y) == (2, 1)
    assert p.state == EntityState.IDLE


def put_player_on_teleport(w: World, player) -> None:
    w.engine.set_tile(1, 1, Tile.create_tunnel())
    w.engine.teleports.append((1, 1))


def test_bomb_placed_on_teleport_appears_next_to_other_teleport(monkeypatch):
    w = World(monkeypatch, ["#####", "#P#T#", "###.#", "#####"])
    p = w.actors["P"]
    put_player_on_teleport(w, p)
    bomb = place_bomb(w, p, at=0.0)
    w.run_until(0.1)
    assert bomb in w.engine.bombs
    assert (bomb.x, bomb.y) == (3, 2)


def test_bomb_placed_on_teleport_without_free_tile_is_cancelled(monkeypatch):
    w = World(monkeypatch, ["#####", "#P#T#", "#####"])
    p = w.actors["P"]
    put_player_on_teleport(w, p)
    bomb = place_bomb(w, p, at=0.0)
    w.run_until(0.1)
    assert bomb not in w.engine.bombs
    assert p.inventory == [(BombType.SMALL_BOMB, 1)]


class FirstChoice:
    """Deterministic RNG: always the first option, no shuffling."""

    def choice(self, options):
        return options[0]

    def shuffle(self, options):
        pass


def test_teleported_object_never_lands_on_a_teleport(monkeypatch):
    w = World(monkeypatch, ["#########", "#P.BT#TT#", "######.##", "#########"])
    w.engine.movement.rng = FirstChoice()
    p = w.actors["P"]
    w.command(p, Action.RIGHT, at=0.0)
    w.run_until(3.0)
    assert w.tile(6, 2).is_boulder()
    assert w.tile(7, 1).is_teleport()
