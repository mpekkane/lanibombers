"""Limits for game values carried by the network protocol."""


class ValueLimitError(ValueError):
    """A game or session value is outside the configured limits."""


BYTE_BITS = 8
UINT16_BITS = 16
HEALTH_BITS = 10
MONEY_BITS = 14
DIG_POWER_BITS = 7
SELECTED_BITS = 5
TOOL_COUNT_BITS = 5
PICKUP_VALUE_BITS = 7

BYTE_MAX = (1 << BYTE_BITS) - 1
UINT16_MAX = (1 << UINT16_BITS) - 1
SECTION_BYTES_MAX = UINT16_MAX
MAP_DIMENSION_MAX = BYTE_MAX
ROUNDS_MAX = BYTE_MAX
PLAYERS_MAX = BYTE_MAX

HEALTH_MAX = (1 << HEALTH_BITS) - 1
MONEY_MAX = (1 << MONEY_BITS) - 1
DIG_POWER_MAX = (1 << DIG_POWER_BITS) - 1
SELECTED_MAX = (1 << SELECTED_BITS) - 1
INVENTORY_ENTRIES_MAX = SELECTED_MAX + 1
BOMB_COUNT_MAX = BYTE_MAX
TOOL_COUNT_MAX = (1 << TOOL_COUNT_BITS) - 1
PICKUP_VALUE_MAX = (1 << PICKUP_VALUE_BITS) - 1
PLAYER_NAME_CHARS_MAX = 20
PLAYER_NAME_BYTES_MAX = 40


def player_name_fits(name: str) -> bool:
    return (
        len(name) <= PLAYER_NAME_CHARS_MAX
        and len(name.encode("utf-8")) <= PLAYER_NAME_BYTES_MAX
    )


def map_dimensions_fit(width: int, height: int) -> bool:
    return 0 <= width <= MAP_DIMENSION_MAX and 0 <= height <= MAP_DIMENSION_MAX
