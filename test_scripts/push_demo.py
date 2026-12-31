"""Visual demo of push speeds: a player pushes a bomb after a fleeing player.

One lane per push power. Runs the real GameEngine and EntityRenderer.

    python test_scripts/push_demo.py              # interactive window
    python test_scripts/push_demo.py --gif a.gif  # record one chase

SPACE pause | S slow motion | R restart | ESC quit
"""

import argparse
import sys
from pathlib import Path
from uuid import uuid4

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

LANES = [(0.25, "old setting"), (0.60, "new setting, averages 75% of walking"), (0.75, "faster alternative")]
SPEED = 3  # tiles per second, as in the game
ZOOM = 3
TILE = 10 * ZOOM
COLS, ROWS = 42, 4 * len(LANES)
HEADER = 36
START = 1000.0
GO_AT = START + 0.7
LINGER = 2.0  # seconds to show the result


class Demo(arcade.Window):
    def __init__(self, visible=True):
        super().__init__(COLS * TILE, ROWS * TILE + HEADER, "Push speed demo", visible=visible)
        self.background_color = (45, 45, 50)
        self.paused = self.slow = False
        self.title = arcade.Text("", 10, ROWS * TILE + 11, arcade.color.WHITE, 13)
        self.labels = [
            arcade.Text("", TILE, (ROWS - 4 * lane - 2) * TILE + 9, arcade.color.WHITE, 13)
            for lane in range(len(LANES))
        ]
        self.restart()

    def restart(self):
        self.now = START
        self.finished_at = None
        self.engine = engine = GameEngine(COLS, ROWS)
        self.lanes = []  # (chaser index, runner index, y)
        for y in range(ROWS):
            for x in range(COLS):
                if y % 4 != 2 or x in (0, COLS - 1):
                    engine.set_tile(x, y, Tile.create_concrete())
        for lane, (power, _) in enumerate(LANES):
            y = 4 * lane + 2
            chaser = Player(x=1.5, y=y + 0.5, speed=SPEED, sprite_id=1, color=(230, 60, 60),
                            direction=Direction.RIGHT)
            chaser.push_power = lambda power=power: power
            runner = Player(x=3.5, y=y + 0.5, speed=SPEED, sprite_id=2, color=(70, 130, 255),
                            direction=Direction.RIGHT)
            self.lanes.append((len(engine.players), len(engine.players) + 1, y))
            engine.players += [chaser, runner]
            engine.bombs.append(Bomb(x=2, y=y, bomb_type=BombType.BIG_BOMB, placed_at=START,
                                     owner_id=uuid4(), fuse_override=1000.0))
            for player in (runner, chaser):
                engine.schedule_event(Event(
                    trigger_at=GO_AT, event_type="command",
                    target=InputCommand(player, Action.RIGHT, GO_AT, direction=Direction.RIGHT)))
        self.state = engine.get_render_state(START)
        self.renderer = EntityRenderer(
            self.state, arcade.Texture.create_empty("demo_empty", (10, 10)),
            ZOOM, ROWS * TILE, ROWS, str(ROOT / "assets" / "sprites"))
        self.advance(0.0)

    @property
    def done(self):
        return self.finished_at is not None and self.now > self.finished_at + LINGER

    def advance(self, dt):
        self.now += dt
        # Everyone freezes when the runners reach the end, to compare the gaps
        if self.finished_at is None:
            queue = self.engine.event_resolver.queue
            while (at := queue.get_next_trigger_time()) is not None and at <= self.now:
                event = queue.pop_next()
                self.engine.resolve(event.target, event, ResolveFlags())
            self.state = self.engine.get_render_state(self.now)
            for player in self.state.players:  # clients receive PUSH as WALK
                if player.state == EntityState.PUSH:
                    player.state = EntityState.WALK
            if self.state.players[1].x >= COLS - 2.5:
                self.finished_at = self.now
        moving = dt if self.finished_at is None else 0.0
        self.renderer.on_update(self.state, self.now, moving, 0, COLS, 0, ROWS)
        for label, (power, note), (chaser, runner, _) in zip(self.labels, LANES, self.lanes):
            gap = self.state.players[runner].x - self.state.players[chaser].x
            label.text = f"push power {power:.0%} ({note}):  {gap:4.1f} tiles apart"

    def on_update(self, dt):
        if self.paused:
            return
        self.advance(min(dt, 0.1) * (0.25 if self.slow else 1.0))
        if self.done:
            self.restart()

    def on_draw(self):
        self.clear()
        for _, _, y in self.lanes:
            arcade.draw_lbwh_rectangle_filled(
                TILE, (ROWS - y - 1) * TILE, (COLS - 2) * TILE, TILE, (74, 52, 34))
        self.renderer.on_draw(splatter=True)
        self.renderer.on_draw(splatter=False)
        for label in self.labels:
            label.draw()
        elapsed = max(0.0, (self.finished_at or self.now) - GO_AT)
        self.title.text = (f"red pushes the bomb, blue walks ahead  |  {elapsed:4.1f} s"
                           "      [S] slow  [SPACE] pause  [R] restart")
        self.title.draw()

    def on_key_press(self, key, modifiers):
        if key == arcade.key.ESCAPE:
            self.close()
        elif key == arcade.key.SPACE:
            self.paused = not self.paused
        elif key == arcade.key.S:
            self.slow = not self.slow
        elif key == arcade.key.R:
            self.restart()


def record(gif_path):
    demo = Demo(visible=False)
    step = 0.05
    frames = []
    while not demo.done:
        demo.advance(step)
        demo.on_draw()
        frames.append(arcade.get_image().convert("RGB").quantize(64, dither=Image.Dither.NONE))
    frames[0].save(gif_path, save_all=True, append_images=frames[1:],
                   duration=int(step * 1000), loop=0)
    print([label.text for label in demo.labels])
    demo.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--gif", metavar="PATH", help="record one chase to a GIF and exit")
    args = parser.parse_args()
    if args.gif:
        record(args.gif)
    else:
        Demo()
        arcade.run()
