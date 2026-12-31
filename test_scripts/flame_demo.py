"""Visual demo of flame propagation in an open area and in tunnels.

Runs the real GameEngine and EntityRenderer on a map with several scenes.

    python test_scripts/flame_demo.py              # interactive window
    python test_scripts/flame_demo.py --gif a.gif  # record all three weapons
    python test_scripts/flame_demo.py --point-blank  # firing at a close wall

1/2/3 flame barrel / flamethrower / fire extinguisher (cycles by itself)
P     point-blank page: slow motion, tiles numbered in burning order
B     switch between the old and the new behaviour
UP/DOWN  slower / faster spread      R restart
SPACE pause | S slow motion | ESC quit
"""

import argparse
import sys
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import arcade
import numpy as np
from PIL import Image

from common.bomb_dictionary import FLAME_SPREAD_INTERVAL
from game_engine import game_engine as engine_module
from game_engine.engine_utils import flood_fill
from game_engine.entities import Bomb, BombType, Direction, EntityState, Player, Tile
from game_engine.events.event import Event, ResolveFlags
from game_engine.flame_spread import DIRECTION_VECTORS, cone_contains
from game_engine.game_engine import GameEngine
from renderer.entity_renderer import EntityRenderer

ZOOM = 2
TILE = 10 * ZOOM
COLS, ROWS = 80, 44
HEADER = 36
START = 1000.0
IGNITE_AT = START + 0.6
LINGER = 1.2  # seconds to show after the last ring

WEAPONS = [BombType.FLAME_BARREL, BombType.FLAMETHROWER, BombType.FIRE_EXTINGUISHER]
RIGHT, DOWN = Direction.RIGHT, Direction.DOWN


def rect(x0, y0, x1, y1):
    return [(x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)]


def path(*points):
    tiles = []
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        tiles += rect(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
    return tiles


# (label, label tile, open tiles, barrel tile, shooter tile, direction, bomb to defuse)
SCENES = [
    ("open area", (1, 0), rect(1, 1, 23, 21), (12, 11), (4, 11), RIGHT, (13, 13)),
    ("rooms with a doorway", (26, 0),
     rect(26, 1, 36, 11) + [(37, 6)] + rect(38, 1, 50, 11),
     (31, 6), (31, 6), RIGHT, (44, 8)),
    ("dead end", (26, 14), path((26, 15), (36, 15)), (31, 15), (26, 15), RIGHT, (35, 15)),
    ("loop back to the shooter", (39, 14),
     path((40, 15), (49, 15), (49, 20), (40, 20), (40, 15)),
     (44, 15), (42, 15), RIGHT, (45, 20)),
    ("corners", (53, 0), path((53, 2), (60, 2), (60, 20), (53, 20)),
     (55, 2), (53, 2), RIGHT, (60, 14)),
    ("zigzag", (64, 0),
     path((64, 2), (70, 2), (70, 6), (64, 6), (64, 10), (70, 10), (70, 14),
          (64, 14), (64, 18), (70, 18)),
     (67, 6), (64, 2), RIGHT, (66, 10)),
    ("2 wide", (74, 0), rect(74, 1, 75, 21), (74, 11), (74, 1), DOWN, (75, 14)),
    ("T-junction", (1, 23), path((2, 31), (14, 31)) + path((24, 25), (14, 25), (14, 38), (24, 38)),
     (8, 31), (2, 31), RIGHT, (14, 27)),
    ("3 wide tunnel", (28, 24), rect(28, 25, 78, 27), (53, 26), (28, 26), RIGHT, (42, 26)),
    ("mine grid", (28, 29),
     [t for y in (31, 34, 37) for t in rect(28, y, 76, y)]
     + [t for x in range(28, 77, 4) for t in rect(x, 31, x, 37)],
     (52, 34), (28, 34), RIGHT, (40, 34)),
    ("straight tunnel (cut short for the barrel, which reaches 60 tiles each way)",
     (1, 41), path((1, 42), (78, 42)), (39, 42), (1, 42), RIGHT, (30, 42)),
]


def point_blank_scene(column, row, label, walls):
    """A 17x17 arena with the shooter in the middle, facing right."""
    left, top = 2 + 20 * column, 2 + 22 * row
    x, y = left + 8, top + 8
    blocked = {(x + dx, y + dy) for dx, dy in walls}
    tiles = [t for t in rect(left, top, left + 16, top + 16) if t not in blocked]
    return (label, (left, top - 1), tiles, None, (x, y), RIGHT, None)


def wall(distance):
    return rect(distance, -8, distance, 8)


POINT_BLANK_SCENES = [
    point_blank_scene(0, 0, "wall, 1 free tile", wall(2)),
    point_blank_scene(1, 0, "wall, 2 free tiles", wall(3)),
    point_blank_scene(2, 0, "wall, 3 free tiles", wall(4)),
    point_blank_scene(3, 0, "wall, 1 free, wall beside you", wall(2) + rect(-8, 1, 2, 1)),
    point_blank_scene(0, 1, "single rock, 1 free tile", [(2, 0)]),
    point_blank_scene(1, 1, "single rock, 2 free tiles", [(3, 0)]),
    point_blank_scene(2, 1, "3 wide tunnel end, 1 free tile",
                      rect(-8, -2, 2, -2) + rect(-8, 2, 2, 2) + rect(2, -2, 2, 2)),
    point_blank_scene(3, 1, "1 wide tunnel end, 1 free tile",
                      rect(-8, -1, 2, -1) + rect(-8, 1, 2, 1) + [(2, 0)]),
]
POINT_BLANK_SPEED = 0.1


def old_rings(walkable, origin, max_distance, direction=None, rng=None):
    """The previous behaviour: one instant flood fill, cut by the cone."""
    x, y = origin
    if direction is not None:
        dx, dy = DIRECTION_VECTORS[direction]
        x, y = x + dx, y + dy
    ys, xs = np.ogrid[:walkable.shape[0], :walkable.shape[1]]
    fill = flood_fill(walkable, (y, x), max_distance)
    return [fill & cone_contains(direction, xs - x, ys - y)]


class Simulation:
    """One detonation of the same weapon in every scene, on simulated time."""

    def __init__(self, weapon, old, interval, scenes):
        self.old = old
        self.ring_numbers = {}  # tile -> burning order
        self.interval = interval
        self.now = START
        self.finished_at = None
        self.engine = engine = GameEngine(COLS, ROWS)
        open_tiles = {tile for scene in scenes for tile in scene[2]}
        for x, y in rect(0, 0, COLS - 1, ROWS - 1):
            if (x, y) not in open_tiles:
                engine.set_tile(x, y, Tile.create_concrete())
        for i, (_, _, _, barrel, shooter, direction, target) in enumerate(scenes):
            x, y = barrel if weapon == BombType.FLAME_BARREL else shooter
            bomb = Bomb(x=x, y=y, bomb_type=weapon, placed_at=START,
                        owner_id=uuid4(), direction=direction)
            engine.schedule_event(
                Event(trigger_at=IGNITE_AT, target=bomb, event_type="explode"))
            if weapon == BombType.FLAME_BARREL:
                engine.bombs.append(bomb)
            else:
                engine.players.append(Player(
                    x=x + 0.5, y=y + 0.5, sprite_id=i % 4 + 1, color=(70, 130, 255),
                    direction=direction, state=EntityState.WALK))
            if weapon == BombType.FIRE_EXTINGUISHER:
                engine.bombs.append(Bomb(
                    x=target[0], y=target[1], bomb_type=BombType.BIG_BOMB,
                    placed_at=START, owner_id=uuid4(), fuse_override=1000.0))

    def advance(self, dt):
        self.now += dt
        queue = self.engine.event_resolver.queue
        calculate = old_rings if self.old else engine_module.calculate_flame_rings

        def rings(*args):
            result = calculate(*args)
            for number, mask in enumerate(result):
                self.ring_numbers.update({(x, y): number for y, x in np.argwhere(mask)})
            return result

        with patch.object(engine_module, "calculate_flame_rings", rings), \
                patch.object(engine_module, "FLAME_SPREAD_INTERVAL", self.interval):
            while (at := queue.get_next_trigger_time()) is not None and at <= self.now:
                event = queue.pop_next()
                self.engine.resolve(event.target, event, ResolveFlags())
        next_time = queue.get_next_trigger_time()
        if self.finished_at is None and (next_time is None or next_time > self.now + 60):
            self.finished_at = self.now
        return self.engine.get_render_state(self.now)

    @property
    def done(self):
        return self.finished_at is not None and self.now > self.finished_at + LINGER


class Demo(arcade.Window):
    def __init__(self, visible=True, point_blank=False):
        super().__init__(COLS * TILE, ROWS * TILE + HEADER, "Flame propagation demo",
                         visible=visible)
        self.background_color = (20, 20, 20)
        self.interval = FLAME_SPREAD_INTERVAL
        self.weapon = 0
        self.old = self.paused = self.slow = False

        self.title = arcade.Text("", 10, ROWS * TILE + 11, arcade.color.WHITE, 13)
        self.renderer = None
        self.numbers = {}
        self.set_page(point_blank)

    def set_page(self, point_blank):
        self.point_blank = point_blank
        self.weapon = 1 if point_blank else 0
        self.scenes = POINT_BLANK_SCENES if point_blank else SCENES
        self.floor = arcade.SpriteList()
        for x, y in {tile for scene in self.scenes for tile in scene[2]}:
            self.floor.append(arcade.SpriteSolidColor(
                TILE, TILE, (x + 0.5) * TILE, (ROWS - y - 0.5) * TILE, (74, 52, 34)))
        self.labels = [
            arcade.Text(label, x * TILE, (ROWS - y - 1) * TILE + 5, arcade.color.LIGHT_GRAY, 10)
            for label, (x, y), *_ in self.scenes
        ]
        self.restart()

    def restart(self):
        self.sim = Simulation(WEAPONS[self.weapon], self.old, self.interval, self.scenes)
        if self.point_blank:
            self.sim.now = IGNITE_AT - 0.05
        self.numbers = {}
        # A fresh renderer per run: it keeps per-player and explosion state
        self.renderer = EntityRenderer(
            self.sim.engine.get_render_state(START),
            arcade.Texture.create_empty("demo_empty", (10, 10)),
            ZOOM, ROWS * TILE, ROWS, str(ROOT / "assets" / "sprites"))

    def advance(self, dt):
        state = self.sim.advance(dt)
        self.renderer.on_update(state, self.sim.now, dt, 0, COLS, 0, ROWS)

    def on_update(self, dt):
        if self.paused:
            return
        speed = POINT_BLANK_SPEED if self.point_blank else 1.0
        self.advance(min(dt, 0.1) * speed * (0.25 if self.slow else 1.0))
        if self.sim.done:
            if not self.point_blank:
                self.weapon = (self.weapon + 1) % len(WEAPONS)
            self.restart()

    def on_draw(self):
        self.clear((45, 45, 50))
        self.floor.draw()
        self.renderer.on_draw(splatter=True)
        self.renderer.on_draw(splatter=False)
        for label in self.labels:
            label.draw()
        if self.point_blank:
            self.draw_point_blank()
        name = WEAPONS[self.weapon].name.replace("_", " ")
        mode = "OLD (instant)" if self.old else f"NEW, {self.interval * 60:.1f}/60 s per ring"
        elapsed = max(0.0, self.sim.now - IGNITE_AT)
        self.title.text = (
            f"{name}  |  {mode}  |  {elapsed:4.2f} s      "
            "[1/2/3] weapon  [P] point-blank  [B] old/new  [UP/DOWN] speed  [S] slow  [SPACE] pause  [R] restart")
        self.title.draw()

    def draw_point_blank(self):
        """Number the burnt tiles, and mark which shooters got hit."""
        ring = (self.sim.now - IGNITE_AT) / self.interval
        for (x, y), number in self.sim.ring_numbers.items():
            if number > ring:
                continue
            if (x, y) not in self.numbers:
                self.numbers[x, y] = arcade.Text(
                    str(number), (x + 0.5) * TILE, (ROWS - y - 0.5) * TILE,
                    arcade.color.WHITE, 9, bold=True, anchor_x="center", anchor_y="center")
            arcade.draw_lbwh_rectangle_filled(
                x * TILE + 3, (ROWS - y - 1) * TILE + 3, TILE - 6, TILE - 6, (0, 0, 0, 170))
            self.numbers[x, y].draw()
        for i, (scene, player) in enumerate(zip(self.scenes, self.sim.engine.players)):
            burnt = player.health < 100
            color = arcade.color.RED if burnt else arcade.color.GREEN
            x, y = scene[4]
            arcade.draw_lbwh_rectangle_outline(
                x * TILE, (ROWS - y - 1) * TILE, TILE, TILE, color, 2)
            self.labels[i].text = f"{scene[0]}: {'SHOOTER BURNT' if burnt else 'safe'}"
            self.labels[i].color = color

    def on_key_press(self, key, modifiers):
        weapon_keys = (arcade.key.KEY_1, arcade.key.KEY_2, arcade.key.KEY_3)
        if key == arcade.key.ESCAPE:
            self.close()
        elif key == arcade.key.SPACE:
            self.paused = not self.paused
        elif key == arcade.key.S:
            self.slow = not self.slow
        elif key == arcade.key.P:
            self.set_page(not self.point_blank)
        elif key in weapon_keys:
            self.weapon = weapon_keys.index(key)
            self.restart()
        elif key == arcade.key.B:
            self.old = not self.old
            self.restart()
        elif key in (arcade.key.UP, arcade.key.DOWN):
            step = 1 / 120 if key == arcade.key.UP else -1 / 120
            self.interval = max(1 / 120, self.interval + step)
            self.restart()
        elif key == arcade.key.R:
            self.restart()


def record(gif_path, point_blank):
    demo = Demo(visible=False, point_blank=point_blank)
    frame_time = 0.06 if point_blank else 0.03
    step = frame_time * (POINT_BLANK_SPEED if point_blank else 1.0)
    frames = []
    for demo.weapon in [1] if point_blank else range(len(WEAPONS)):
        demo.restart()
        while not demo.sim.done:
            demo.advance(step)
            demo.on_draw()
            frames.append(arcade.get_image().convert("RGB").quantize(
                32, dither=Image.Dither.NONE))
    frames[0].save(gif_path, save_all=True, append_images=frames[1:],
                   duration=int(frame_time * 1000), loop=0)
    demo.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--gif", metavar="PATH", help="record to a GIF and exit")
    parser.add_argument("--point-blank", action="store_true", help="start on that page")
    args = parser.parse_args()
    if args.gif:
        record(args.gif, args.point_blank)
    else:
        Demo(point_blank=args.point_blank)
        arcade.run()
