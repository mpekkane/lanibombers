"""Visual demo of explosion/smoke timing: old timing on top, current below.

Uses the game's real EntityRenderer, so the draw order matches the game.

    python test_scripts/explosion_demo.py              # interactive window
    python test_scripts/explosion_demo.py --variations # the random variants
    python test_scripts/explosion_demo.py --gif a.gif  # record one loop

SPACE pause | RIGHT step while paused | S slow motion on/off | ESC quit
"""

import argparse
import sys
from pathlib import Path
from unittest.mock import patch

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
            f"{title}: fire {fire:.1f}s, smoke 2 x {smoke:.1f}s"
            + (" + random variation" if timing == NEW else ""),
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

        fire, smoke = self.timing
        variation = {} if self.timing == NEW else {
            "FIRE_MAX_EXTRA_STEPS": 0, "SMOKE_MAX_FEWER_STEPS": (0, 0)}
        with patch.multiple(explosion_sprite, FIRE_FRAME_DURATION=fire,
                            SMOKE_FRAME_DURATION=smoke, **variation):
            self.renderer.on_update(self.state, now, dt, 0, COLS, 0, ROWS)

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


class Variations(arcade.Window):
    """Fire/smoke 1 lengths side by side, and blasts that mix them.

    Smoke 2 is shown at its full length; in the game it can be a step shorter.
    """

    CELL_W, CELL_H = 140, 76
    LENGTH = 1.1  # simulated seconds per loop
    SLOW = 0.2
    BLAST_TILE = 40
    PREVIOUS_FEWER_STEPS = (5, 1)

    def __init__(self, visible=True):
        steps = explosion_sprite.VARIATION_STEP
        fires = [explosion_sprite.FIRE_FRAME_DURATION + i * steps
                 for i in range(explosion_sprite.FIRE_MAX_EXTRA_STEPS + 1)]
        smokes = [explosion_sprite.SMOKE_FRAME_DURATION - i * steps
                  for i in range(explosion_sprite.SMOKE_MAX_FEWER_STEPS[0] + 1)]
        self.grid_w = len(fires) * self.CELL_W
        super().__init__(self.grid_w + 8 * self.BLAST_TILE, len(smokes) * self.CELL_H + 40,
                         "Explosion variations", visible=visible)
        self.background_color = (74, 52, 34)
        sprites = ROOT / "assets" / "sprites"
        empty = arcade.Texture.create_empty("demo_empty", (10, 10))
        fire, *smoke = [arcade.load_texture(sprites / f"{name}.png")
                        for name in ("explosion", "smoke1", "smoke2")]
        textures = [empty, fire, *map(explosion_sprite.all_orientations, smoke)]
        self.sprite_list = arcade.SpriteList()

        def add(x, y, zoom):
            sprite = explosion_sprite.ExplosionSprite(textures, empty, zoom, self.height)
            sprite.position = (x, y)
            self.sprite_list.append(sprite)
            return sprite

        self.cells = []  # (sprite, durations, left, bottom)
        self.labels = []
        for column, fire in enumerate(fires):
            for row, smoke in enumerate((a, smokes[0]) for a in smokes):
                left, bottom = column * self.CELL_W, (len(smokes) - 1 - row) * self.CELL_H
                durations = (fire, *smoke)
                self.cells.append((add(left + self.CELL_W / 2, bottom + 53, 4),
                                   durations, left, bottom))
                self.labels.append(arcade.Text(
                    " + ".join(str(round(d * 60)) for d in durations),
                    left + self.CELL_W / 2, bottom + 6, arcade.color.WHITE, 10,
                    anchor_x="center"))
        hit = LargeExplosion().calculate_damage(4, 4, np.zeros((9, 9), dtype=bool)) > 0
        self.blasts = []
        for bottom, text in ((345, "PREVIOUS mix"), (10, "NEW mix, as in the game")):
            self.blasts.append([
                add(self.grid_w + x * self.BLAST_TILE, bottom + (y - 0.5) * self.BLAST_TILE,
                    self.BLAST_TILE / 10)
                for y, x in np.argwhere(hit)
            ])
            self.labels.append(arcade.Text(
                text, self.grid_w + 4 * self.BLAST_TILE, bottom + 7 * self.BLAST_TILE + 8,
                arcade.color.WHITE, 12, anchor_x="center"))
        self.title = arcade.Text("", 10, len(smokes) * self.CELL_H + 12, arcade.color.WHITE, 13)
        self.paused, self.slow = False, True
        self.start()

    def start(self):
        self.now = 0.0
        for sprite in self.sprite_list:
            sprite.update_from_type(ExplosionVisual.EXPLOSION, 0.0)
        with patch.object(explosion_sprite, "SMOKE_MAX_FEWER_STEPS", self.PREVIOUS_FEWER_STEPS):
            for sprite in self.blasts[0]:
                sprite.update_from_type(ExplosionVisual.EXPLOSION, 0.0)
                sprite.smoke1_texture = sprite.explosion_textures[2][0]
                sprite.smoke2_texture = sprite.explosion_textures[3][0]
        for sprite, durations, *_ in self.cells:
            sprite.fire_duration = durations[0]
            sprite.smoke_durations = list(durations[1:])

    def advance(self, dt):
        self.now += dt
        if self.now >= self.LENGTH:
            self.start()
        for sprite in self.sprite_list:
            sprite.update_from_type(0, self.now)

    def on_update(self, dt):
        if not self.paused:
            self.advance(dt * (self.SLOW if self.slow else 1.0))

    def on_draw(self):
        self.clear()
        self.sprite_list.draw(pixelated=True)
        for _, durations, left, bottom in self.cells:
            # Timeline of the three frames, with the current time marked
            x, scale = left + 10, (self.CELL_W - 20) / 0.9
            for length, color in zip(durations, ((255, 170, 0), (150, 150, 150), (95, 95, 95))):
                arcade.draw_lbwh_rectangle_filled(x, bottom + 21, length * scale, 7, color)
                x += length * scale
            cursor = left + 10 + min(self.now, 0.9) * scale
            arcade.draw_lbwh_rectangle_filled(cursor - 1, bottom + 18, 2, 13, arcade.color.WHITE)
        for label in self.labels:
            label.draw()
        speed = f"{self.SLOW:g}x speed" if self.slow else "real speed"
        self.title.text = (
            f"fire + smoke 1 + smoke 2, in 1/60 s   |   {self.now * 60:4.0f}/60 s   |   {speed}"
            "      [S] real speed / slow  [SPACE] pause  [RIGHT] step 1/60 s")
        self.title.draw()

    def on_key_press(self, key, modifiers):
        if key == arcade.key.ESCAPE:
            self.close()
        elif key == arcade.key.SPACE:
            self.paused = not self.paused
        elif key == arcade.key.S:
            self.slow = not self.slow
        elif key == arcade.key.RIGHT and self.paused:
            self.advance(1 / 60)


def record(path, variations):
    demo = Variations(visible=False) if variations else Demo(visible=False)
    step = 1 / 60 if variations else 0.05
    frame_ms = 80 if variations else 50
    frames = []
    for _ in range(round((demo.LENGTH if variations else CYCLE) / step)):
        demo.advance(step)
        demo.on_draw()
        frames.append(arcade.get_image().convert("RGB").quantize(64, dither=Image.Dither.NONE))
    frames[0].save(path, save_all=True, append_images=frames[1:],
                   duration=frame_ms, loop=0)
    demo.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--gif", metavar="PATH", help="record one loop to a GIF and exit")
    parser.add_argument("--variations", action="store_true", help="show all variants")
    args = parser.parse_args()
    if args.gif:
        record(args.gif, args.variations)
    else:
        Variations() if args.variations else Demo()
        arcade.run()
