from __future__ import annotations

from dataclasses import dataclass, fields
from operator import index


def _level(name: str, value: int) -> int:
    message = f"{name} must be an integer in 0..255, got {value!r}"
    try:
        level = index(value)
    except TypeError as exc:
        raise ValueError(message) from exc
    if not 0 <= level <= 255:
        raise ValueError(message)
    return level


@dataclass(frozen=True)
class LightLevels:
    red: int = 0
    green: int = 0
    blue: int = 0
    white: int = 0
    amber: int = 0
    uv: int = 0
    strobe: int = 0
    motor: int = 0
    auto: int = 0

    def __post_init__(self) -> None:
        for field in fields(self):
            value = getattr(self, field.name)
            object.__setattr__(self, field.name, _level(field.name, value))


@dataclass(frozen=True)
class FixtureOutputs:
    jelly_ball: tuple[int, int, int, int] = (0, 0, 0, 0)
    jelly_rotation: int = 0
    dimmer: int = 128
    master_strobe: int = 0
    white_strobe: int = 0

    def __post_init__(self) -> None:
        red, green, blue, white = self.jelly_ball
        object.__setattr__(self, "jelly_ball", (
            _level("Jelly Ball red", red), _level("Jelly Ball green", green),
            _level("Jelly Ball blue", blue), _level("Jelly Ball white", white),
        ))
        for name in ("jelly_rotation", "dimmer", "master_strobe", "white_strobe"):
            object.__setattr__(self, name, _level(name, getattr(self, name)))


class DiamondDome:
    channels = 9

    @staticmethod
    def encode(levels: LightLevels, outputs: FixtureOutputs = FixtureOutputs()) -> tuple[int, ...]:
        return (
            levels.red, levels.green, levels.blue, levels.white, levels.amber,
            levels.uv, levels.strobe, levels.motor, levels.auto,
        )


class LightBox5:
    channels = 18

    @staticmethod
    def encode(levels: LightLevels, outputs: FixtureOutputs = FixtureOutputs()) -> tuple[int, ...]:
        # Approximate amber and UV with the PAR's RGB LEDs. Render auto
        # requests as a steady violet wash.
        red = max(levels.red, levels.amber, levels.auto, levels.uv // 2)
        green = max(levels.green, levels.amber // 2)
        blue = max(levels.blue, levels.auto, levels.uv)
        par = (red, green, blue, levels.white)
        dimmer = outputs.dimmer if any(par + outputs.jelly_ball) or outputs.white_strobe else 0
        master_strobe = 20 + (outputs.master_strobe - 1) * 235 // 254 if outputs.master_strobe else 0
        white_strobe = 11 + (outputs.white_strobe - 1) * 244 // 254 if outputs.white_strobe else 0

        return (
            outputs.jelly_rotation,        # 1: Rotation speed
            128 if outputs.jelly_rotation else 0,  # 2: Jelly Ball automatic rotation
            0,                             # 3: Laser rotation
            dimmer,                        # 4: Master dimmer
            master_strobe,                 # 5: Master strobe
            *outputs.jelly_ball,           # 6–9: Jelly Ball RGBW
            0, 0,                          # 10–11: Red and green lasers
            *par,                          # 12–15: PAR RGBW
            0,                             # 16: UV
            white_strobe,                  # 17: White strobe
            0,                             # 18: Auto/sound macro
        )


FIXTURE_PROFILES = {
    "fungeneration_diamond_dome": DiamondDome,
    "beamz_lightbox5": LightBox5,
}
