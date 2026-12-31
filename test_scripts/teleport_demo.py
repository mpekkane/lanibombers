"""Visual demo of the teleport flash, with the real GameEngine and EntityRenderer.

    python test_scripts/teleport_demo.py              # interactive window
    python test_scripts/teleport_demo.py --gif a.gif  # record it at 1/5 speed

B players/bombs | SPACE pause | RIGHT step 1/60 s while paused | S slow motion on/off | ESC quit
"""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import arcade
from PIL import Image

from game_engine.agent_state import Action
from game_engine.entities import Bomb, BombType, Direction, EntityState, Player, Tile
from game_engine.events.event import Event, ResolveFlags
from game_engine.game_engine import GameEngine
from game_engine.input_queue import InputCommand
from renderer.entity_renderer import EntityRenderer

ZOOM = 4
TILE = 10 * ZOOM
COLS, ROWS = 23, 13
HEADER = 36
START = 1000.0
SLOW = 0.2
PAGE_TIME = 6.0  # simulated seconds
COLORS = [(230, 60, 60), (70, 130, 255), (70, 210, 90), (250, 200, 40)]
RIGHT, LEFT = Direction.RIGHT, Direction.LEFT

# Page 1: players walk through teleports
WALK_TELEPORTS = [(3, 2), (19, 2), (11, 6), (3, 10), (19, 10)]
WALKERS = [((6, 2), RIGHT), ((15, 2), LEFT), ((5, 6), RIGHT), ((14, 10), LEFT)]
# Page 2: players push a bomb into a teleport and follow it. The yellow player
# stands on a teleport and places a bomb there.
PUSH_TELEPORTS = [(9, 2), (10, 6), (11, 10), (19, 6)]
PUSHERS = [((2, 2), RIGHT), ((2, 6), RIGHT), ((2, 10), RIGHT), ((19, 6), RIGHT)]


class Demo(arcade.Window):
    def __init__(self, visible=True):
        super().__init__(COLS * TILE, ROWS * TILE + HEADER, "Teleport flash demo", visible=visible)
        self.background_color = (45, 45, 50)
        self.paused = self.slow = False
        self.title = arcade.Text("", 10, ROWS * TILE + 11, arcade.color.WHITE, 13)
        self.set_page(False)

    def set_page(self, bombs):
        self.bombs = bombs
        self.now = START
        self.engine = engine = GameEngine(COLS, ROWS)
        self.floor = arcade.SpriteList()
        tunnel = arcade.load_texture(ROOT / "assets" / "sprites" / "tunnel.png")
        teleports = PUSH_TELEPORTS if bombs else WALK_TELEPORTS
        for y in range(ROWS):
            for x in range(COLS):
                position = ((x + 0.5) * TILE, (ROWS - y - 0.5) * TILE)
                if (x, y) in teleports:
                    engine.set_tile(x, y, Tile.create_tunnel())
                    engine.teleports.append((x, y))
                    self.floor.append(arcade.Sprite(tunnel, ZOOM, *position))
                elif y in (2, 6, 10) and 0 < x < COLS - 1:
                    self.floor.append(arcade.SpriteSolidColor(TILE, TILE, *position, (74, 52, 34)))
                else:
                    engine.set_tile(x, y, Tile.create_concrete())
        for i, ((x, y), direction) in enumerate(PUSHERS if bombs else WALKERS):
            player = Player(x=x + 0.5, y=y + 0.5, speed=3, sprite_id=i + 1, color=COLORS[i],
                            direction=direction)
            engine.players.append(player)
            if not bombs:
                continue
            on_teleport = (x, y) in teleports
            bomb = Bomb(x=x if on_teleport else 4, y=y, bomb_type=BombType.BIG_BOMB,
                        placed_at=START, owner_id=player.id, fuse_override=100.0)
            if on_teleport:
                engine.schedule_event(Event(trigger_at=START + 1, target=bomb, event_type="plant"))
            else:
                engine.bombs.append(bomb)
        self.renderer = EntityRenderer(
            engine.get_render_state(START), arcade.Texture.create_empty("demo_empty", (10, 10)),
            ZOOM, ROWS * TILE, ROWS, str(ROOT / "assets" / "sprites"))

    def advance(self, dt):
        self.now += dt
        for player in self.engine.players:
            if player.state == EntityState.IDLE:
                if self.bombs and player is self.engine.players[-1]:
                    continue
                # Start walking, and on page 1 turn around at walls
                started = self.now > START + 0.1
                if self.bombs and started:
                    continue
                left = (player.direction == RIGHT) == started
                command = InputCommand(player, Action.LEFT if left else Action.RIGHT, self.now,
                                       direction=Direction.LEFT if left else Direction.RIGHT)
                self.engine.schedule_event(
                    Event(trigger_at=self.now, target=command, event_type="command"))
        queue = self.engine.event_resolver.queue
        while (at := queue.get_next_trigger_time()) is not None and at <= self.now:
            event = queue.pop_next()
            self.engine.resolve(event.target, event, ResolveFlags())
        state = self.engine.get_render_state(self.now)
        self.renderer.on_update(state, self.now, dt, 0, COLS, 0, ROWS)

    def on_update(self, dt):
        if self.paused:
            return
        self.advance(min(dt, 0.1) * (SLOW if self.slow else 1.0))
        if self.now > START + PAGE_TIME:
            self.set_page(not self.bombs)

    def on_draw(self):
        self.clear()
        self.floor.draw(pixelated=True)
        self.renderer.on_draw(splatter=True)
        self.renderer.on_draw(splatter=False)
        speed = f"{SLOW:g}x speed" if self.slow else "real speed"
        page = "bombs" if self.bombs else "players"
        self.title.text = (f"{page}  |  {speed}      [B] players/bombs  [S] slow motion"
                           "  [SPACE] pause  [RIGHT] step 1/60 s")
        self.title.draw()

    def on_key_press(self, key, modifiers):
        if key == arcade.key.ESCAPE:
            self.close()
        elif key == arcade.key.SPACE:
            self.paused = not self.paused
        elif key == arcade.key.B:
            self.set_page(not self.bombs)
        elif key == arcade.key.S:
            self.slow = not self.slow
        elif key == arcade.key.RIGHT and self.paused:
            self.advance(1 / 60)


def record(gif_path):
    demo = Demo(visible=False)
    demo.slow = True
    frames = []
    for bombs in (False, True):
        demo.set_page(bombs)
        demo.engine.movement.rng.seed(3)
        for _ in range(4 * 60):
            demo.advance(1 / 60)
            demo.on_draw()
            frames.append(arcade.get_image().convert("RGB").quantize(
                128, dither=Image.Dither.NONE))
    frames[0].save(gif_path, save_all=True, append_images=frames[1:], duration=80, loop=0)
    demo.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--gif", metavar="PATH", help="record to a GIF and exit")
    args = parser.parse_args()
    if args.gif:
        record(args.gif)
    else:
        Demo()
        arcade.run()
