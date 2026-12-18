"""
Tile renderer for lanibombers.
Handles background tiles and transition rendering.
"""

import os
from typing import Dict, Optional, Tuple

import arcade
import numpy as np
from PIL import Image
from game_engine.render_state import RenderState

from common.tile_dictionary import (
    TILE_DICTIONARY,
    EMPTY_TILE_NAMES,
    BEDROCK_TILE_NAMES,
    DIRT_TILE_NAMES,
    BEDROCK_NW_ID,
    BEDROCK_NE_ID,
    BEDROCK_SE_ID,
    BEDROCK_SW_ID,
)

SPRITES_PATH = os.path.join(os.path.dirname(__file__), "..", "assets", "sprites")

SPRITE_SIZE = 10
SPRITE_CENTER_OFFSET = SPRITE_SIZE // 2

# Horizontal transition textures (8x10 pixels, between columns)
HORIZONTAL_TRANSITION_TEXTURES = {
    "empty_bedrock": "transition_horizontal_empty_bedrock",
    "bedrock_empty": "transition_horizontal_bedrock_empty",
    "empty_dirt": "transition_horizontal_empty_dirt",
    "dirt_empty": "transition_horizontal_dirt_empty",
    "empty_bedrock_burnt": "transition_horizontal_empty_bedrock_burnt",
    "bedrock_empty_burnt": "transition_horizontal_bedrock_empty_burnt",
    "empty_dirt_burnt": "transition_horizontal_empty_dirt_burnt",
    "dirt_empty_burnt": "transition_horizontal_dirt_empty_burnt",
}

# Vertical transition textures (10x6 pixels, between rows)
VERTICAL_TRANSITION_TEXTURES = {
    "empty_bedrock": "transition_vertical_empty_bedrock",
    "bedrock_empty": "transition_vertical_bedrock_empty",
    "empty_dirt": "transition_vertical_empty_dirt",
    "dirt_empty": "transition_vertical_dirt_empty",
    "empty_bedrock_burnt": "transition_vertical_empty_bedrock_burnt",
    "bedrock_empty_burnt": "transition_vertical_bedrock_empty_burnt",
    "empty_dirt_burnt": "transition_vertical_empty_dirt_burnt",
    "dirt_empty_burnt": "transition_vertical_dirt_empty_burnt",
}

BURNT_EMPTY_OFFSET = 256


# Round-start marker opacity by ring distance from the player; the marker
# spans (2 * len - 1) tiles per side.
PLAYER_MARKER_OPACITY = (1.0, 0.8, 0.6, 0.3, 0.1)  # own player: 9x9
ENEMY_MARKER_OPACITY = (1.0, 0.5)  # other players: 3x3
# Black overlay opacity for the rings just outside the own marker: the map
# shows through, darkening towards the black around it.
PLAYER_FADE_OPACITY = (0.33, 0.67)


def marker_alphas(opacity) -> list:
    """Alpha values (0-255) for a marker opacity profile."""
    return [round(255 * o) for o in opacity]


class TileRenderer:
    """Handles background tile and transition rendering."""

    def __init__(self, state, transparent_texture, zoom, show_grid=False):
        self.zoom = zoom
        self.transparent_texture = transparent_texture

        EMPTY_TILE_IDS = {
            tile_id
            for tile_id, name in TILE_DICTIONARY.items()
            if name in EMPTY_TILE_NAMES
        }
        BEDROCK_TILE_IDS = {
            tile_id
            for tile_id, name in TILE_DICTIONARY.items()
            if name in BEDROCK_TILE_NAMES
        }
        DIRT_TILE_IDS = {
            tile_id
            for tile_id, name in TILE_DICTIONARY.items()
            if name in DIRT_TILE_NAMES
        }

        # Load sprite textures from files
        self.textures = {}
        for tile_id, sprite_name in TILE_DICTIONARY.items():
            if sprite_name not in self.textures:
                path = os.path.join(SPRITES_PATH, f"{sprite_name}.png")
                self.textures[sprite_name] = arcade.load_texture(path)

        # Load horizontal transition textures
        horizontal_transition_textures = {}
        for key, sprite_name in HORIZONTAL_TRANSITION_TEXTURES.items():
            path = os.path.join(SPRITES_PATH, f"{sprite_name}.png")
            horizontal_transition_textures[key] = arcade.load_texture(path)

        # Load vertical transition textures
        vertical_transition_textures = {}
        for key, sprite_name in VERTICAL_TRANSITION_TEXTURES.items():
            path = os.path.join(SPRITES_PATH, f"{sprite_name}.png")
            vertical_transition_textures[key] = arcade.load_texture(path)

        # Build transition texture lookup tables
        # Index 0 = transparent
        # Indices 1-4 = normal transitions
        # Indices 5-8 = burnt transitions (same order, offset by 4)
        self.horizontal_transition_textures_list = [
            transparent_texture,
            horizontal_transition_textures["empty_bedrock"],  # 1
            horizontal_transition_textures["bedrock_empty"],  # 2
            horizontal_transition_textures["empty_dirt"],  # 3
            horizontal_transition_textures["dirt_empty"],  # 4
            horizontal_transition_textures["empty_bedrock_burnt"],  # 5
            horizontal_transition_textures["bedrock_empty_burnt"],  # 6
            horizontal_transition_textures["empty_dirt_burnt"],  # 7
            horizontal_transition_textures["dirt_empty_burnt"],  # 8
        ]
        self.vertical_transition_textures_list = [
            transparent_texture,
            vertical_transition_textures["empty_bedrock"],  # 1
            vertical_transition_textures["bedrock_empty"],  # 2
            vertical_transition_textures["empty_dirt"],  # 3
            vertical_transition_textures["dirt_empty"],  # 4
            vertical_transition_textures["empty_bedrock_burnt"],  # 5
            vertical_transition_textures["bedrock_empty_burnt"],  # 6
            vertical_transition_textures["empty_dirt_burnt"],  # 7
            vertical_transition_textures["dirt_empty_burnt"],  # 8
        ]

        # Lookup tables: [effective_tile_id_1, effective_tile_id_2] -> texture index
        # 512x512 to accommodate burnt empty IDs (normal ID + 256)
        self.horizontal_transition_lookup = np.zeros((512, 512), dtype=np.uint8)
        self.vertical_transition_lookup = np.zeros((512, 512), dtype=np.uint8)

        empty_ids = np.array(list(EMPTY_TILE_IDS))
        bedrock_ids = np.array(list(BEDROCK_TILE_IDS))
        dirt_ids = np.array(list(DIRT_TILE_IDS))
        burnt_empty_ids = empty_ids + BURNT_EMPTY_OFFSET

        # Empty <-> Bedrock transitions (normal)
        self.horizontal_transition_lookup[np.ix_(empty_ids, bedrock_ids)] = 1
        self.horizontal_transition_lookup[np.ix_(bedrock_ids, empty_ids)] = 2
        self.vertical_transition_lookup[np.ix_(empty_ids, bedrock_ids)] = 1
        self.vertical_transition_lookup[np.ix_(bedrock_ids, empty_ids)] = 2

        # Empty <-> Dirt transitions (normal)
        self.horizontal_transition_lookup[np.ix_(empty_ids, dirt_ids)] = 3
        self.horizontal_transition_lookup[np.ix_(dirt_ids, empty_ids)] = 4
        self.vertical_transition_lookup[np.ix_(empty_ids, dirt_ids)] = 3
        self.vertical_transition_lookup[np.ix_(dirt_ids, empty_ids)] = 4

        # Burnt empty <-> Bedrock transitions
        self.horizontal_transition_lookup[np.ix_(burnt_empty_ids, bedrock_ids)] = 5
        self.horizontal_transition_lookup[np.ix_(bedrock_ids, burnt_empty_ids)] = 6
        self.vertical_transition_lookup[np.ix_(burnt_empty_ids, bedrock_ids)] = 5
        self.vertical_transition_lookup[np.ix_(bedrock_ids, burnt_empty_ids)] = 6

        # Burnt empty <-> Dirt transitions
        self.horizontal_transition_lookup[np.ix_(burnt_empty_ids, dirt_ids)] = 7
        self.horizontal_transition_lookup[np.ix_(dirt_ids, burnt_empty_ids)] = 8
        self.vertical_transition_lookup[np.ix_(burnt_empty_ids, dirt_ids)] = 7
        self.vertical_transition_lookup[np.ix_(dirt_ids, burnt_empty_ids)] = 8

        # Corner bedrock tiles have directional transitions
        # The direction in the name indicates the dirt side(s)
        # Horizontal: tile1 exposes RIGHT side, tile2 exposes LEFT side
        # Vertical: tile1 exposes BOTTOM side, tile2 exposes TOP side

        # bedrock_nw: top=dirt, left=dirt, bottom=bedrock, right=bedrock
        self.horizontal_transition_lookup[BEDROCK_NW_ID, empty_ids] = 2  # right=bedrock
        self.horizontal_transition_lookup[empty_ids, BEDROCK_NW_ID] = 3  # left=dirt
        self.vertical_transition_lookup[BEDROCK_NW_ID, empty_ids] = 2  # bottom=bedrock
        self.vertical_transition_lookup[empty_ids, BEDROCK_NW_ID] = 3  # top=dirt
        self.horizontal_transition_lookup[BEDROCK_NW_ID, burnt_empty_ids] = 6
        self.horizontal_transition_lookup[burnt_empty_ids, BEDROCK_NW_ID] = 7
        self.vertical_transition_lookup[BEDROCK_NW_ID, burnt_empty_ids] = 6
        self.vertical_transition_lookup[burnt_empty_ids, BEDROCK_NW_ID] = 7

        # bedrock_ne: top=dirt, right=dirt, bottom=bedrock, left=bedrock
        self.horizontal_transition_lookup[BEDROCK_NE_ID, empty_ids] = 4  # right=dirt
        self.horizontal_transition_lookup[empty_ids, BEDROCK_NE_ID] = 1  # left=bedrock
        self.vertical_transition_lookup[BEDROCK_NE_ID, empty_ids] = 2  # bottom=bedrock
        self.vertical_transition_lookup[empty_ids, BEDROCK_NE_ID] = 3  # top=dirt
        self.horizontal_transition_lookup[BEDROCK_NE_ID, burnt_empty_ids] = 8
        self.horizontal_transition_lookup[burnt_empty_ids, BEDROCK_NE_ID] = 5
        self.vertical_transition_lookup[BEDROCK_NE_ID, burnt_empty_ids] = 6
        self.vertical_transition_lookup[burnt_empty_ids, BEDROCK_NE_ID] = 7

        # bedrock_se: bottom=dirt, right=dirt, top=bedrock, left=bedrock
        self.horizontal_transition_lookup[BEDROCK_SE_ID, empty_ids] = 4  # right=dirt
        self.horizontal_transition_lookup[empty_ids, BEDROCK_SE_ID] = 1  # left=bedrock
        self.vertical_transition_lookup[BEDROCK_SE_ID, empty_ids] = 4  # bottom=dirt
        self.vertical_transition_lookup[empty_ids, BEDROCK_SE_ID] = 1  # top=bedrock
        self.horizontal_transition_lookup[BEDROCK_SE_ID, burnt_empty_ids] = 8
        self.horizontal_transition_lookup[burnt_empty_ids, BEDROCK_SE_ID] = 5
        self.vertical_transition_lookup[BEDROCK_SE_ID, burnt_empty_ids] = 8
        self.vertical_transition_lookup[burnt_empty_ids, BEDROCK_SE_ID] = 5

        # bedrock_sw: bottom=dirt, left=dirt, top=bedrock, right=bedrock
        self.horizontal_transition_lookup[BEDROCK_SW_ID, empty_ids] = 2  # right=bedrock
        self.horizontal_transition_lookup[empty_ids, BEDROCK_SW_ID] = 3  # left=dirt
        self.vertical_transition_lookup[BEDROCK_SW_ID, empty_ids] = 4  # bottom=dirt
        self.vertical_transition_lookup[empty_ids, BEDROCK_SW_ID] = 1  # top=bedrock
        self.horizontal_transition_lookup[BEDROCK_SW_ID, burnt_empty_ids] = 6
        self.horizontal_transition_lookup[burnt_empty_ids, BEDROCK_SW_ID] = 7
        self.vertical_transition_lookup[BEDROCK_SW_ID, burnt_empty_ids] = 8
        self.vertical_transition_lookup[burnt_empty_ids, BEDROCK_SW_ID] = 5

        # Precompute which tile IDs are "empty" for effective tilemap building
        self.is_empty_tile = np.zeros(256, dtype=np.uint16)
        for eid in EMPTY_TILE_IDS:
            self.is_empty_tile[eid] = BURNT_EMPTY_OFFSET

        # Map tile IDs to textures
        self.tile_id_to_texture_dictionary = list()

        for j in range(255):
            self.tile_id_to_texture_dictionary.insert(j, transparent_texture)

        for tile_id, sprite_name in TILE_DICTIONARY.items():
            self.tile_id_to_texture_dictionary.insert(
                tile_id, self.textures[sprite_name]
            )

        # Track which tiles have ever had an explosion (for burnt transitions)
        self.explosion_history = np.zeros((state.height, state.width), dtype=bool)

        # Background tile sprites - one per map tile at world positions
        self.background_tile_sprite_list = arcade.SpriteList()
        self.background_tile_sprite_list.initialize()
        self.background_tile_sprite_list.preload_textures(self.textures.values())
        tile_sprite_count = state.width * state.height
        self.sprites = [arcade.Sprite() for _ in range(tile_sprite_count)]

        # Position sprites at world coordinates (Y increases upward in world space)
        sprite_idx = 0
        for y in range(state.height):
            # World Y: row 0 at bottom, row (height-1) at top
            world_y = (
                state.height - 1 - y
            ) * SPRITE_SIZE * zoom + SPRITE_CENTER_OFFSET * zoom
            for x in range(state.width):
                world_x = x * SPRITE_SIZE * zoom + SPRITE_CENTER_OFFSET * zoom
                sprite = self.sprites[sprite_idx]
                sprite.center_x = world_x
                sprite.center_y = world_y
                sprite.scale = zoom
                sprite.texture = transparent_texture
                sprite_idx += 1

        self.background_tile_sprite_list.extend(self.sprites)

        # Horizontal transition sprites - between columns
        h_transition_count = state.width * state.height
        self.horizontal_transition_sprite_list = arcade.SpriteList()
        self.horizontal_transition_sprite_list.initialize()
        self.horizontal_transition_sprite_list.preload_textures(
            horizontal_transition_textures.values()
        )
        self.horizontal_transition_sprites = [
            arcade.Sprite() for _ in range(h_transition_count)
        ]

        sprite_idx = 0
        for y in range(state.height):
            world_y = (
                state.height - 1 - y
            ) * SPRITE_SIZE * zoom + SPRITE_CENTER_OFFSET * zoom
            for x in range(state.width):
                sprite = self.horizontal_transition_sprites[sprite_idx]
                # Position at midpoint between tile x and tile x+1
                world_x = (x + 1) * SPRITE_SIZE * zoom
                sprite.center_x = world_x
                sprite.center_y = world_y
                sprite.scale = zoom
                sprite.texture = transparent_texture
                sprite_idx += 1

        self.horizontal_transition_sprite_list.extend(
            self.horizontal_transition_sprites
        )

        # Vertical transition sprites - between rows
        v_transition_count = state.width * state.height
        self.vertical_transition_sprite_list = arcade.SpriteList()
        self.vertical_transition_sprite_list.initialize()
        self.vertical_transition_sprite_list.preload_textures(
            vertical_transition_textures.values()
        )
        self.vertical_transition_sprites = [
            arcade.Sprite() for _ in range(v_transition_count)
        ]

        sprite_idx = 0
        for y in range(state.height):
            # Position at boundary between row y and row y+1
            world_y = (
                state.height - 1 - y - 1
            ) * SPRITE_SIZE * zoom + SPRITE_SIZE * zoom
            for x in range(state.width):
                sprite = self.vertical_transition_sprites[sprite_idx]
                world_x = x * SPRITE_SIZE * zoom + SPRITE_CENTER_OFFSET * zoom
                sprite.center_x = world_x
                sprite.center_y = world_y
                sprite.scale = zoom
                sprite.texture = transparent_texture
                sprite_idx += 1

        self.vertical_transition_sprite_list.extend(self.vertical_transition_sprites)

        # Grid line overlay for diagnostics
        self.grid_sprite_list = arcade.SpriteList()
        if show_grid:
            grid_image = Image.new("RGBA", (1, 1), (0, 0, 0, 64))
            grid_texture = arcade.Texture(grid_image, name="grid_line")
            self.grid_sprite_list.initialize()
            map_px_w = state.width * SPRITE_SIZE * zoom
            map_px_h = state.height * SPRITE_SIZE * zoom
            line_width = 2

            # Vertical lines at column boundaries
            for x in range(state.width + 1):
                sprite = arcade.Sprite()
                sprite.texture = grid_texture
                sprite.width = line_width
                sprite.height = map_px_h
                sprite.center_x = x * SPRITE_SIZE * zoom
                sprite.center_y = map_px_h / 2
                self.grid_sprite_list.append(sprite)

            # Horizontal lines at row boundaries
            for y in range(state.height + 1):
                sprite = arcade.Sprite()
                sprite.texture = grid_texture
                sprite.width = map_px_w
                sprite.height = line_width
                sprite.center_x = map_px_w / 2
                sprite.center_y = (state.height - y) * SPRITE_SIZE * zoom
                self.grid_sprite_list.append(sprite)

        # ── Countdown reveal overlay ───────────────────────────────────────
        # One sprite per tile, drawn on top of the real tilemap. During the
        # round-start countdown it shows solid-colour blocks (black + player
        # colours) so the map is hidden; in the final second it transparents
        # out radially from each player so the real map "reveals" outward.
        self._color_tile_cache: Dict[Tuple[int, int, int, int], arcade.Texture] = {}
        self._black_tile_texture = self._make_color_tile_texture((0, 0, 0))

        self.overlay_sprite_list = arcade.SpriteList()
        self.overlay_sprite_list.initialize()
        self.overlay_sprites = [
            arcade.Sprite() for _ in range(state.width * state.height)
        ]
        sprite_idx = 0
        for y in range(state.height):
            world_y = (
                state.height - 1 - y
            ) * SPRITE_SIZE * zoom + SPRITE_CENTER_OFFSET * zoom
            for x in range(state.width):
                world_x = x * SPRITE_SIZE * zoom + SPRITE_CENTER_OFFSET * zoom
                sprite = self.overlay_sprites[sprite_idx]
                sprite.center_x = world_x
                sprite.center_y = world_y
                sprite.scale = zoom
                sprite.texture = transparent_texture
                sprite_idx += 1
        self.overlay_sprite_list.extend(self.overlay_sprites)

        # Track each overlay sprite's currently-bound texture so we only
        # reassign when it actually changes (avoids buffer churn).
        self._overlay_current_textures: list = [
            transparent_texture for _ in self.overlay_sprites
        ]

    def _make_color_tile_texture(
        self, rgb: Tuple[int, int, int], alpha: int = 255
    ) -> arcade.Texture:
        img = Image.new("RGBA", (SPRITE_SIZE, SPRITE_SIZE), (rgb[0], rgb[1], rgb[2], alpha))
        return arcade.Texture(
            img, name=f"countdown_color_{rgb[0]}_{rgb[1]}_{rgb[2]}_{alpha}"
        )

    def _get_color_tile_texture(self, rgb, alpha: int = 255) -> arcade.Texture:
        key = (int(rgb[0]), int(rgb[1]), int(rgb[2]), alpha)
        tex = self._color_tile_cache.get(key)
        if tex is None:
            tex = self._make_color_tile_texture(key[:3], alpha)
            self._color_tile_cache[key] = tex
        return tex

    def _marker_textures(self, rgb, opacity) -> list:
        """Player marker textures by ring distance from the center."""
        return [self._get_color_tile_texture(rgb, a) for a in marker_alphas(opacity)]

    def update_countdown_overlay(
        self,
        state: RenderState,
        countdown: Optional[int],
        time_in_value: float,
        client_player_name: str,
    ) -> None:
        """Set overlay textures for the round-start countdown reveal.

        Phases (countdown values are integers ticking 5 → 1):
          5, 4 : black everywhere except a 9x9 block around the client player
                 (filled with the client player's colour).
          3, 2 : same plus a 3x3 block of each enemy player's colour around them.
          The marker blocks are opaque at the player and fade with each ring
          outwards (PLAYER_MARKER_OPACITY, ENEMY_MARKER_OPACITY), letting the
          map show through. Around the client's block, PLAYER_FADE_OPACITY
          rings of translucent black fade the map into the black.
          1    : radial reveal. A growing radius around every player exposes
                 the real tile beneath; `time_in_value` (0 → 1 seconds) scales
                 the radius so the whole map is revealed exactly at countdown
                 end. Outside the radius, the phase-2 colour-block scheme
                 still applies.
          None / 0 : overlay cleared (fully transparent).
        """
        H, W = state.height, state.width

        def assign_all(texture):
            for i, sprite in enumerate(self.overlay_sprites):
                if self._overlay_current_textures[i] is not texture:
                    sprite.texture = texture
                    self._overlay_current_textures[i] = texture

        if countdown is None or countdown <= 0:
            assign_all(self.transparent_texture)
            return

        client_player = None
        enemies = []
        for p in state.players:
            if p.name == client_player_name:
                client_player = p
            else:
                enemies.append(p)
        if client_player is None:
            # No anchor — render the map as black until we know who we are.
            assign_all(self._black_tile_texture)
            return

        yy, xx = np.indices((H, W))
        cp_dist = np.maximum(
            np.abs(yy - int(client_player.y)),
            np.abs(xx - int(client_player.x)),
        )
        enemy_dists = [
            np.maximum(np.abs(yy - int(e.y)), np.abs(xx - int(e.x)))
            for e in enemies
        ]

        # Phase-2 colour-block layout (applies in phases 2 and 3 too):
        # client's 9x9 wins over enemy 3x3 on overlap.
        client_rgb = (
            int(client_player.color[0]),
            int(client_player.color[1]),
            int(client_player.color[2]),
        )
        client_mask = cp_dist < len(PLAYER_MARKER_OPACITY)
        enemy_marks_active = countdown <= 3
        enemy_masks = []
        if enemy_marks_active:
            for ed in enemy_dists:
                enemy_masks.append((ed < len(ENEMY_MARKER_OPACITY)) & ~client_mask)

        # Phase 3: radial reveal threshold.
        revealed_mask = np.zeros((H, W), dtype=bool)
        if countdown == 1:
            all_dists = [cp_dist] + enemy_dists
            nearest = (
                np.stack(all_dists).min(axis=0) if enemy_dists else cp_dist
            )
            max_dist = float(nearest.max())
            progress = max(0.0, min(1.0, time_in_value))
            threshold = max_dist * progress
            revealed_mask = nearest <= threshold

        client_texs = self._marker_textures(client_rgb, PLAYER_MARKER_OPACITY)
        fade_texs = self._marker_textures((0, 0, 0), PLAYER_FADE_OPACITY)
        marker_radius = len(PLAYER_MARKER_OPACITY)
        enemy_texs = [
            self._marker_textures(e.color, ENEMY_MARKER_OPACITY) for e in enemies
        ] if enemy_marks_active else []

        for y in range(H):
            for x in range(W):
                idx = y * W + x
                if revealed_mask[y, x]:
                    tex = self.transparent_texture
                elif client_mask[y, x]:
                    tex = client_texs[cp_dist[y, x]]
                else:
                    fade_ring = cp_dist[y, x] - marker_radius
                    tex = (
                        fade_texs[fade_ring]
                        if fade_ring < len(fade_texs)
                        else self._black_tile_texture
                    )
                    if enemy_marks_active:
                        for em, ed, et in zip(enemy_masks, enemy_dists, enemy_texs):
                            if em[y, x]:
                                tex = et[ed[y, x]]
                                break
                if self._overlay_current_textures[idx] is not tex:
                    self.overlay_sprites[idx].texture = tex
                    self._overlay_current_textures[idx] = tex

    def on_update(
        self,
        state: RenderState,
        view_start_x: int,
        view_end_x: int,
        view_start_y: int,
        view_end_y: int,
    ) -> None:
        """Update visible tile textures and transitions."""
        # Accumulate explosion history (OR in new explosions)
        self.explosion_history |= state.explosions.astype(bool)

        # Build effective tilemap: empty tiles with explosion history get shifted IDs
        # is_empty_tile[id] = 256 for empty tiles, 0 otherwise
        # explosion_history is bool, so multiplying gives 256 or 0
        effective_tilemap = (
            state.tilemap.astype(np.uint16)
            + self.is_empty_tile[state.tilemap] * self.explosion_history
        )

        # Update only visible tile textures (no position updates needed - camera handles scrolling)
        for y in range(view_start_y, view_end_y):
            for x in range(view_start_x, view_end_x):
                sprite_idx = y * state.width + x
                self.sprites[sprite_idx].texture = self.tile_id_to_texture_dictionary[
                    state.tilemap[y, x]
                ]

        # Update visible horizontal transitions
        for y in range(view_start_y, view_end_y):
            for x in range(view_start_x, min(view_end_x, state.width - 1)):
                sprite_idx = y * state.width + x
                transition_idx = self.horizontal_transition_lookup[
                    effective_tilemap[y, x], effective_tilemap[y, x + 1]
                ]
                self.horizontal_transition_sprites[sprite_idx].texture = (
                    self.horizontal_transition_textures_list[transition_idx]
                )

        # Update visible vertical transitions
        for y in range(view_start_y, min(view_end_y, state.height - 1)):
            for x in range(view_start_x, view_end_x):
                sprite_idx = y * state.width + x
                transition_idx = self.vertical_transition_lookup[
                    effective_tilemap[y, x], effective_tilemap[y + 1, x]
                ]
                self.vertical_transition_sprites[sprite_idx].texture = (
                    self.vertical_transition_textures_list[transition_idx]
                )
