"""
Map loader for loading game maps from .MNE files.
"""

from __future__ import annotations

import array
from dataclasses import dataclass, field
from itertools import chain
from pathlib import Path
from typing import List

from cfg import value_limits as limits
from common.config_reader import resource_path
from common.tile_dictionary import (
    EMPTY_TILE_ID,
    ROCK1_TILE_ID,
    ROCK2_TILE_ID,
    MONSTER_SPAWN_TILES,
    TREASURE_TILES,
    TOOL_TILES,
    BEDROCK_TILES,
    BEDROCK_CORNER_TILES,
    DIRT_TILES,
    CONCRETE_TILES,
    URETHANE_TILES,
    BIOSLIME_TILES,
    BOULDER_TILES,
    BRICKS_TILES,
    SWITCH_TILES,
    SECURITY_DOOR_TILES,
    TUNNEL_TILES,
    C4_TILES,
)
from game_engine.entities import (
    DynamicEntity,
    Pickup,
    Direction,
    EntityType,
    Tile,
    TileType,
    Treasure,
    TreasureType,
    Tool,
    ToolType,
)


@dataclass
class MapData:
    """Loaded map data containing tiles and entities."""

    width: int
    height: int
    tiles: List[List[Tile]]
    tilemap: array.array  # Raw byte array for renderer
    monsters: List[DynamicEntity] = field(default_factory=list)
    treasures: List[Treasure] = field(default_factory=list)
    tools: List[Tool] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not limits.map_dimensions_fit(self.width, self.height):
            raise limits.ValueLimitError(f"Map dimensions must be between 0 and {limits.MAP_DIMENSION_MAX}")
        if len(self.monsters) * DynamicEntity.byte_size > limits.SECTION_BYTES_MAX:
            raise limits.ValueLimitError("Map monster list exceeds the network payload limit")
        if (len(self.treasures) + len(self.tools)) * Pickup.byte_size > limits.SECTION_BYTES_MAX:
            raise limits.ValueLimitError("Map pickup list exceeds the network payload limit")
        if any(not 0 <= pickup.value <= limits.PICKUP_VALUE_MAX
               for pickup in chain(self.treasures, self.tools)):
            raise limits.ValueLimitError(f"Map pickup values must be between 0 and {limits.PICKUP_VALUE_MAX}")


MAP_WIDTH = 64
MAP_HEIGHT = 45
SIZED_MAP_HEADER = b"LANIBOMBERS MAP 1"


def parse_sized_rows(rows: list[bytes]) -> tuple[int, int, list[bytes]]:
    if len(rows) < 2 or any(not row.isdigit() or len(row) > 3 for row in rows[:2]):
        raise limits.ValueLimitError("Expected map width and height on separate header lines.")
    width, height = map(int, rows[:2])
    if not (1 <= width <= limits.MAP_DIMENSION_MAX and 1 <= height <= limits.MAP_DIMENSION_MAX):
        raise limits.ValueLimitError(f"Map dimensions must be between 1 and {limits.MAP_DIMENSION_MAX}.")
    tiles = rows[2:]
    if len(tiles) != height or any(len(row) != width for row in tiles):
        raise limits.ValueLimitError(f"Expected {height} rows of {width} tiles.")
    return width, height, tiles


def load_map(path: str, width: int = MAP_WIDTH, height: int = MAP_HEIGHT) -> MapData:
    """
    Load a map file and return MapData with tiles and monsters.

    Args:
        path: Path to the .MNE map file
        width: Legacy map width in tiles (default 64)
        height: Legacy map height in tiles (default 45)

    Returns:
        MapData containing tile grid and monster list
    """
    map_path = Path(path)
    if not map_path.exists() and not map_path.is_absolute():
        map_path = resource_path(path)

    with map_path.open("rb") as f:
        rows = [line.rstrip(b"\r\n") for line in f]
    if rows and rows[0] == SIZED_MAP_HEADER:
        width, height, rows = parse_sized_rows(rows[1:])
    tilemap = array.array("B", b"".join(rows))
    return parse_map(tilemap, width, height)


def parse_map(tilemap: array.array, width: int, height: int) -> MapData:
    # Create tile grid and entity lists
    tiles = []
    monsters = []
    treasures = []
    tools = []

    for y in range(height):
        row = []
        for x in range(width):
            i = y * width + x
            tile_id = tilemap[i] if i < len(tilemap) else EMPTY_TILE_ID

            # Check for monster spawn tile
            if tile_id in MONSTER_SPAWN_TILES:
                entity_type_str, direction_str = MONSTER_SPAWN_TILES[tile_id]
                # offset to the center of the tile. (0,0) is the last pixel in the grid, (.5,.5) is the center of the first tile
                monster = DynamicEntity.create_monster(
                    EntityType[entity_type_str.upper()],
                    float(x + 0.5),
                    float(y + 0.5),
                    Direction[direction_str.upper()],
                )
                monsters.append(monster)
                # Replace spawn tile with empty in tilemap
                tilemap[i] = EMPTY_TILE_ID
                tile_id = EMPTY_TILE_ID

            # Check for treasure tile
            elif tile_id in TREASURE_TILES:
                treasure_type_str = TREASURE_TILES[tile_id]
                treasure = Treasure(
                    x=x,
                    y=y,
                    treasure_type=TreasureType(treasure_type_str),
                    visual_id=tile_id,
                )
                treasures.append(treasure)
                # Replace treasure tile with empty in tilemap
                tilemap[i] = EMPTY_TILE_ID
                tile_id = EMPTY_TILE_ID

            # Check for tool tile
            elif tile_id in TOOL_TILES:
                tool_type_str = TOOL_TILES[tile_id]
                tool = Tool(
                    x=x, y=y, tool_type=ToolType.from_str(tool_type_str), visual_id=tile_id
                )
                tools.append(tool)
                # Replace tool tile with empty in tilemap
                tilemap[i] = EMPTY_TILE_ID
                tile_id = EMPTY_TILE_ID

            # Create tile object
            # Handle rock1 and rock2 as damaged bedrock tiles
            tile = Tile.create_by_id(tile_id)
            row.append(tile)
        tiles.append(row)

    return MapData(
        width=width,
        height=height,
        tiles=tiles,
        tilemap=tilemap,
        monsters=monsters,
        treasures=treasures,
        tools=tools,
    )


def _get_tile_type(tile_id: int) -> TileType:
    """Determine tile type from tile ID."""
    if tile_id in BEDROCK_TILES:
        return TileType.BEDROCK
    if tile_id in DIRT_TILES:
        return TileType.DIRT
    if tile_id in CONCRETE_TILES:
        return TileType.CONCRETE
    if tile_id in URETHANE_TILES:
        return TileType.URETHANE
    if tile_id in BIOSLIME_TILES:
        return TileType.BIOSLIME
    if tile_id in BOULDER_TILES:
        return TileType.BOULDER
    if tile_id in BRICKS_TILES:
        return TileType.BRICKS
    if tile_id in SWITCH_TILES:
        return TileType.SWITCH
    if tile_id in SECURITY_DOOR_TILES:
        return TileType.SECURITY_DOOR
    if tile_id in TUNNEL_TILES:
        return TileType.TUNNEL
    return TileType.EMPTY


def _is_solid(tile_id: int) -> bool:
    """Determine if a tile blocks movement."""
    solid_tiles = (
        BEDROCK_TILES
        | CONCRETE_TILES
        | BOULDER_TILES
        | BRICKS_TILES
        | SECURITY_DOOR_TILES
        | DIRT_TILES
        | SWITCH_TILES
    )
    return tile_id in solid_tiles


def _is_diggable(tile_id: int) -> bool:
    """Determine if a tile can be digged"""
    solid_tiles = BEDROCK_TILES | BRICKS_TILES | DIRT_TILES | URETHANE_TILES | C4_TILES
    return tile_id in solid_tiles


def _is_interactable(tile_id: int) -> bool:
    """Determine if a tile can be interacted with."""
    interactable_tiles = BOULDER_TILES | SWITCH_TILES | TUNNEL_TILES
    return tile_id in interactable_tiles
