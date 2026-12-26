from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
from PySide6.QtGui import QTransform

from common.tile_dictionary import EMPTY_TILE_ID, GOLD_RUBY_ID, MONSTER_SPAWN_TILES
from game_engine.map_loader import load_map
from map_editor import MapDocument
from map_editor_tools import FILLED_OUTLINE, TileSelection, flood_fill, geometry_layers


class MapEditorToolTests(unittest.TestCase):
    def test_fill_uses_four_connected_tile_ids(self):
        tiles = np.array([[48, 48, 49], [48, 49, 48], [49, 48, 48]], dtype=np.uint8)
        flood_fill(tiles, 0, 0, 83)
        np.testing.assert_array_equal(tiles, [[83, 83, 49], [83, 49, 48], [49, 48, 48]])

    def test_filled_shape_has_separate_fill_and_outline_tiles(self):
        layers = geometry_layers(9, 8, "Rectangle", [(2, 1), (6, 5)], 1, FILLED_OUTLINE, 49, 67)
        tiles = np.full((8, 9), EMPTY_TILE_ID, dtype=np.uint8)
        for mask, tile in layers:
            tiles[mask] = tile
        self.assertEqual(tiles[1, 2], 49)
        self.assertEqual(tiles[5, 6], 49)
        self.assertEqual(tiles[3, 4], 67)
        self.assertEqual(tiles[0, 0], EMPTY_TILE_ID)

    def test_transparent_clipboard_keeps_entity_ids_and_clips_at_map_edges(self):
        monster = next(iter(MONSTER_SPAWN_TILES))
        source = np.array([[EMPTY_TILE_ID, monster], [GOLD_RUBY_ID, 49]], dtype=np.uint8)
        selection = TileSelection(0, 0, source, np.ones(source.shape, dtype=bool))
        payload = selection.encode(EMPTY_TILE_ID, transparent=True)
        pasted = TileSelection.decode(payload, -1, 0)
        self.assertIsNotNone(pasted)
        assert pasted is not None
        tiles = np.full((2, 2), 67, dtype=np.uint8)
        pasted.composite(tiles, EMPTY_TILE_ID, transparent=True)
        np.testing.assert_array_equal(tiles, [[monster, 67], [49, 67]])
        pasted.x = 0
        pasted.composite(tiles, EMPTY_TILE_ID, transparent=True)
        np.testing.assert_array_equal(tiles, [[monster, monster], [GOLD_RUBY_ID, 49]])

    def test_rotated_tile_grid_exports_to_the_game_loader(self):
        monster = next(iter(MONSTER_SPAWN_TILES))
        tiles = np.array([[monster, GOLD_RUBY_ID, 49], [48, 48, 48]], dtype=np.uint8)
        selection = TileSelection(0, 0, tiles, np.ones(tiles.shape, dtype=bool))
        rotated = selection.transformed(QTransform().rotate(90), maximum=255)
        np.testing.assert_array_equal(rotated.tiles, np.rot90(tiles, -1))
        document = MapDocument(rotated.width, rotated.height, bytearray(rotated.tiles.tobytes()))

        with TemporaryDirectory() as folder:
            filename = Path(folder) / "rotated.MNE"
            filename.write_bytes(document.encode())
            loaded = load_map(str(filename))
            self.assertEqual((loaded.width, loaded.height), (2, 3))
            self.assertEqual(len(loaded.monsters), 1)
            self.assertEqual(len(loaded.treasures), 1)
            self.assertEqual(MapDocument.read(filename), document)


if __name__ == "__main__":
    unittest.main()
