import random

import arcade
from game_engine.clock import Clock
SPRITE_SIZE = 10

# Animation timing (seconds per frame)
FIRE_FRAME_DURATION = 0.20
SMOKE_FRAME_DURATION = 0.30

# Random variation per explosion sprite, in steps of 1/60 s: the fire frame
# gets 0-5 steps longer, the first smoke frame 0-8 steps shorter and the second
# smoke frame 0-1 steps shorter
VARIATION_STEP = 1 / 60
FIRE_MAX_EXTRA_STEPS = 5
SMOKE_MAX_FEWER_STEPS = (8, 1)


def all_orientations(texture: arcade.Texture) -> list:
    """The texture in its 8 orientations: 4 rotations, each also mirrored."""
    return [
        flipped.rotate_90(turns)
        for flipped in (texture, texture.flip_left_right())
        for turns in range(4)
    ]


class ExplosionSprite(arcade.Sprite):
    """Sprite class for explosion effects with timed animation"""

    def __init__(self, explosion_textures: list, transparent_texture, zoom: float, screen_height: int):
        """explosion_textures: transparent, explosion, and lists of the
        orientations of smoke1 and smoke2 to pick from."""
        super().__init__()
        self.explosion_textures = explosion_textures
        self.transparent_texture = transparent_texture
        self.zoom = zoom
        self.screen_height = screen_height
        self.scale = zoom
        self.texture = transparent_texture

        # Animation state
        self.explosion_type = 0
        self.started_at = 0.0
        self._randomize()

    def _randomize(self):
        self.fire_duration = (
            FIRE_FRAME_DURATION + random.randint(0, FIRE_MAX_EXTRA_STEPS) * VARIATION_STEP
        )
        self.smoke_durations = [
            SMOKE_FRAME_DURATION - random.randint(0, max_fewer) * VARIATION_STEP
            for max_fewer in SMOKE_MAX_FEWER_STEPS
        ]
        self.smoke1_texture = random.choice(self.explosion_textures[2])
        self.smoke2_texture = random.choice(self.explosion_textures[3])

    def update_from_type(self, explosion_type: int, current_time: float = None):
        """Update sprite based on explosion type from byte array"""
        if current_time is None:
            current_time = Clock.now()

        # New explosion started
        if explosion_type != 0:
            self.explosion_type = explosion_type
            self.started_at = current_time
            self._randomize()

        # Calculate animation frame based on elapsed time
        elapsed = current_time - self.started_at
        first_smoke, second_smoke = self.smoke_durations

        if self.explosion_type == 4:
            # Extinguisher smoke: smoke2 -> smoke1 -> transparent
            if elapsed < first_smoke:
                self.texture = self.smoke2_texture
            elif elapsed < first_smoke + second_smoke:
                self.texture = self.smoke1_texture
            else:
                self.texture = self.explosion_textures[0]
        else:
            # Normal/nuke explosion: explosion -> smoke1 -> smoke2 -> transparent
            if elapsed < self.fire_duration:
                self.texture = self.explosion_textures[1]
            elif elapsed < self.fire_duration + first_smoke:
                self.texture = self.smoke1_texture
            elif elapsed < self.fire_duration + first_smoke + second_smoke:
                self.texture = self.smoke2_texture
            else:
                self.texture = self.explosion_textures[0]
