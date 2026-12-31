from __future__ import annotations
from dataclasses import dataclass
from enum import IntEnum

from common.item_dictionary import PowerupType
from game_engine.entities.pickup import Pickup, PickupType
from common.tile_dictionary import (
    MEDPACK_ID,
    CRATE_ID,
    SMALLPICK_ID,
    BIGPICK_ID,
    DRILL_ID,
)


class ToolType(IntEnum):
    SMALL_PICK = 0
    BIG_PICK = 1
    DRILL = 2
    MEDPACK = 3
    CRATE = 4
    SUPER_DRILL = 5
    KEVLAR_VEST = 6

    @staticmethod
    def from_str(string: str) -> ToolType:
        if string == "bigpick":
            return ToolType.BIG_PICK
        elif string == "smallpick":
            return ToolType.SMALL_PICK
        elif string == "drill":
            return ToolType.DRILL
        elif string == "superdrill":
            return ToolType.SUPER_DRILL
        elif string == "kevlar":
            return ToolType.KEVLAR_VEST
        elif string == "medpack":
            return ToolType.MEDPACK
        elif string == "crate":
            return ToolType.CRATE
        else:
            raise ValueError("Unknown tool string")

    @staticmethod
    def from_powerup(pt: PowerupType) -> ToolType:
        if pt == PowerupType.BIG_PICK:
            return ToolType.BIG_PICK
        elif pt == PowerupType.SMALL_PICK:
            return ToolType.SMALL_PICK
        elif pt == PowerupType.DRILL:
            return ToolType.DRILL
        elif pt == PowerupType.SUPER_DRILL:
            return ToolType.SUPER_DRILL
        elif pt == PowerupType.KEVLAR_VEST:
            return ToolType.KEVLAR_VEST


# Dig power bonus for each tool type
TOOL_DIG_POWER = {
    ToolType.SMALL_PICK: 1,
    ToolType.BIG_PICK: 3,
    ToolType.DRILL: 5,
    ToolType.SUPER_DRILL: 10,
    ToolType.MEDPACK: 0,
    ToolType.CRATE: 0,
    ToolType.KEVLAR_VEST: 0
}

KEVLAR_HEALTH_BOOST = 50

@dataclass(kw_only=True)
class Tool(Pickup):
    """Tool item that can be picked up to increase dig power."""
    tool_type: ToolType

    # TODO: kevlar vests and superdrills don't have tile ids?
    @staticmethod
    def create(x: int, y: int, tool_type: ToolType) -> Tool:
        if tool_type == ToolType.MEDPACK:
            return Tool(x=x, y=y, tool_type=ToolType.MEDPACK, visual_id=MEDPACK_ID)
        elif tool_type == ToolType.SMALL_PICK:
            return Tool(x=x, y=y, tool_type=ToolType.SMALL_PICK, visual_id=SMALLPICK_ID)
        elif tool_type == ToolType.BIG_PICK:
            return Tool(x=x, y=y, tool_type=ToolType.BIG_PICK, visual_id=BIGPICK_ID)
        elif tool_type == ToolType.DRILL:
            return Tool(x=x, y=y, tool_type=ToolType.DRILL, visual_id=DRILL_ID)
        elif tool_type == ToolType.CRATE:
            return Tool(x=x, y=y, tool_type=ToolType.CRATE, visual_id=CRATE_ID)
        else:
            raise ValueError("Undefined tool")

    def __post_init__(self):
        self.pickup_type = PickupType.TOOL
        self.dig_power = TOOL_DIG_POWER[self.tool_type]
