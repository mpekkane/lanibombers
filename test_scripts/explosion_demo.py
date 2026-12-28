"""Visual demo of explosion/smoke timing: old timing on top, current below.

Uses the game's real EntityRenderer, so the draw order matches the game.

    python test_scripts/explosion_demo.py              # interactive window
    python test_scripts/explosion_demo.py --gif a.gif  # record one loop

SPACE pause | RIGHT step 0.05s while paused | S slow motion | ESC quit
"""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import arcade
import numpy as np
from PIL import Image

from game_engine.entities import Direction, EntityState, Player
from game_engine.entities.explosion import LargeExplosion, MediumExplosion
from game_engine.render_state import ExplosionVisual, RenderState
from renderer.entity_renderer import EntityRenderer
from renderer.sprites import explosion_sprite

ZOOM = 4
TILE = 10 * ZOOM
COLS, ROWS = 28, 9
LABEL_H = 36
PANEL_H = ROWS * TILE + LABEL_H
CYCLE = 2.0       # seconds between blasts
BLAST_AT = 0.4    # blast time within a cycle

OLD = (0.10, 0.10)
NEW = (explosion_sprite.FIRE_FRAME_DURATION, explosion_sprite.SMOKE_FRAME_DURATION)

# (center tile x, explosion shape, visual, label)
BLASTS = [
    (4, MediumExplosion(), ExplosionVisual.EXPLOSION, "medium"),
    (14, LargeExplosion(), ExplosionVisual.EXPLOSION, "large"),
    (23, MediumExplosion(), ExplosionVisual.EXTINGUISHER, "extinguisher"),
]
COLORS = [(230, 60, 60), (70, 130, 255), (70, 210, 90)]


class Panel:
    """One arena drawn with a given (fire, smoke) frame timing."""

    def __init__(self, title, timing, bottom):
        self.timing = timing
        self.players = [
            Player(x=cx + 0.5, y=ROWS // 2 + 0.5, sprite_id=i + 1, color=COLORS[i],
                   direction=Direction.RIGHT, state=EntityState.WALK)
            for i, (cx, *_) in enumerate(BLASTS)
        ]
        self.state = RenderState(
            width=COLS, height=ROWS,
            tilemap=np.zeros((ROWS, COLS), dtype=np.uint8),
            explosions=np.zeros((ROWS, COLS), dtype=np.uint8),
            players=self.players,
        )
        self.renderer = EntityRenderer(
            self.state, arcade.Texture.create_empty("demo_empty", (10, 10)),
            ZOOM, PANEL_H, ROWS, str(ROOT / "assets" / "sprites"),
        )
        self.camera = arcade.Camera2D()
        cx, cy = self.camera.position
        self.camera.position = (cx, cy - bottom)
        fire, smoke = timing
        self.labels = [arcade.Text(
            f"{title}: fire {fire:.1f}s, smoke 2 x {smoke:.1f}s",
            10, ROWS * TILE + 10, arcade.color.WHITE, 14)]
        self.labels += [
            arcade.Text(name, (x + 0.5) * TILE, 6, arcade.color.LIGHT_GRAY, 11,
                        anchor_x="center")
            for x, _, _, name in BLASTS
        ]

    def update(self, now, dt, blast):
        # Players pace back and forth through the blast area
        phase = (now % CYCLE) / CYCLE
        offset = 4 * abs(phase - 0.5) - 1
        for player, (cx, *_) in zip(self.players, BLASTS):
            player.x = cx + 0.5 + offset
            player.direction = Direction.LEFT if phase < 0.5 else Direction.RIGHT

        self.state.explosions[:] = 0
        if blast:
            blockers = np.zeros((ROWS, COLS), dtype=bool)
            for cx, shape, visual, _ in BLASTS:
                hit = shape.calculate_damage(cx, ROWS // 2, blockers) > 0
                self.state.explosions[hit] = visual

        saved = (explosion_sprite.FIRE_FRAME_DURATION, explosion_sprite.SMOKE_FRAME_DURATION)
        (explosion_sprite.FIRE_FRAME_DURATION,
         explosion_sprite.SMOKE_FRAME_DURATION) = self.timing
        self.renderer.on_update(self.state, now, dt, 0, COLS, 0, ROWS)
        (explosion_sprite.FIRE_FRAME_DURATION,
         explosion_sprite.SMOKE_FRAME_DURATION) = saved

    def draw(self):
        self.camera.use()
        arcade.draw_lbwh_rectangle_filled(0, 0, COLS * TILE, ROWS * TILE, (74, 52, 34))
        self.renderer.on_draw(splatter=True)
        self.renderer.on_draw(splatter=False)
        for label in self.labels:
            label.draw()


class Demo(arcade.Window):
    def __init__(self, visible=True):
        super().__init__(COLS * TILE, 2 * PANEL_H, "Explosion timing demo", visible=visible)
        self.background_color = (20, 20, 20)
        self.panels = [Panel("BEFORE", OLD, PANEL_H), Panel("NOW", NEW, 0)]
        self.now = 100 * CYCLE  # keep initial sprites long expired
        self.paused = False
        self.slow = False

    def advance(self, dt):
        before = self.now
        self.now += dt
        blast = (before - BLAST_AT) // CYCLE != (self.now - BLAST_AT) // CYCLE
        for panel in self.panels:
            panel.update(self.now, dt, blast)

    def on_update(self, dt):
        if not self.paused:
            self.advance(dt * (0.25 if self.slow else 1.0))

    def on_draw(self):
        self.clear()
        for panel in self.panels:
            panel.draw()

    def on_key_press(self, key, modifiers):
        if key == arcade.key.ESCAPE:
            self.close()
        elif key == arcade.key.SPACE:
            self.paused = not self.paused
        elif key == arcade.key.S:
            self.slow = not self.slow
        elif key == arcade.key.RIGHT and self.paused:
            self.advance(0.05)


def record(path):
    demo = Demo(visible=False)
    step = 0.05
    frames = []
    for _ in range(round(CYCLE / step)):
        demo.advance(step)
        demo.on_draw()
        frames.append(arcade.get_image().convert("RGB").quantize(64, dither=Image.Dither.NONE))
    frames[0].save(path, save_all=True, append_images=frames[1:],
                   duration=int(step * 1000), loop=0)
    demo.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--gif", metavar="PATH", help="record one loop to a GIF and exit")
    args = parser.parse_args()
    if args.gif:
        record(args.gif)
    else:
        Demo()
        arcade.run()
