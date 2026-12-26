"""
Container for the game messaging.
This file contains all the network message definitions (subclasses of Message),
and handles registry of the message types, encoding and decoding.
"""

from __future__ import annotations
import struct
from dataclasses import dataclass
import pickle
import numpy as np
from game_engine.clock import Clock
from typing import ClassVar, Dict, Type, Iterable, List, Tuple, Union
from game_engine.agent_state import Action
from game_engine.entities import Pickup, Bomb, DynamicEntity, Player, BombType
from game_engine.render_state import RenderState
from common.item_dictionary import PowerupType
from game_engine.shop import Shop
from game_engine.shop_pricing import MarketType
from game_engine.session_parser import SessionPlayer
from common.item_dictionary import ItemType
from common.logger import get_logger
from network_stack.encoding import encode, decode
from uuid import UUID
from enum import IntEnum


class ClientConnectionState(IntEnum):
    NONE = 0
    CONNECTED = 1
    DISCONNECTED = 2


class Message:
    """Abstract class for message objects"""

    def __init__(self) -> None:
        self.timestamp = Clock.now_ns()

    TYPE: ClassVar[int] = -1  # override
    timestamp: int

    def to_bytes(self) -> bytes: ...
    @classmethod
    def from_bytes(cls, payload: bytes) -> Message: ...


# This is intentionally global
_REGISTRY: Dict[int, Type[Message]] = {}


def get_registered_message_types() -> Iterable[type[Message]]:
    """This returns all the message types"""
    return _REGISTRY.values()


def register_message(cls: Type[Message]) -> Type[Message]:
    """This lists a new message type to the registry"""
    if cls.TYPE in _REGISTRY:
        raise ValueError(f"Duplicate message TYPE={cls.TYPE}")
    _REGISTRY[cls.TYPE] = cls
    return cls


def encode_message(msg: Message) -> bytes:
    """
    Wire format inside a single frame:
      1 byte: type id (0-255)
      N bytes: payload
    """
    t = msg.TYPE
    stamp = getattr(msg, "timestamp", None)
    if stamp is None:
        stamp = Clock.now_ns()
        object.__setattr__(msg, "timestamp", stamp)
    stamp = msg.timestamp.to_bytes(8, "big")  # 64 bits, 8 bytes
    if not (0 <= t <= 255):
        raise ValueError(f"TYPE must be 0..255, got {t}")
    return bytes([t]) + stamp + msg.to_bytes()


def try_encode_message(msg: Message) -> bytes | None:
    try:
        return encode_message(msg)
    except (ValueError, OverflowError, struct.error) as exc:
        get_logger().warning("Dropped %s message: %s", type(msg).__name__, exc)
        return None


def decode_message(frame: bytes) -> Message:
    """Gets the message type and passes to the correct class to parse"""
    if len(frame) < 1:
        raise ValueError("Empty frame")
    t = frame[0]
    stamp = int.from_bytes(frame[1:9], "big")
    payload = frame[9:]
    cls = _REGISTRY.get(t)
    if cls is None:
        raise ValueError(f"Unknown message TYPE={t}")
    msg = cls.from_bytes(payload)
    object.__setattr__(msg, "timestamp", stamp)
    return msg


@register_message
@dataclass(frozen=True)
class Name(Message):
    """Client sends name, color and appearance when joining."""

    TYPE: ClassVar[int] = 1
    name: str
    color: tuple = (255, 255, 255)  # (r, g, b)
    appearance_id: int = 1  # 1-4

    def to_bytes(self) -> bytes:
        name_bytes = self.name.encode("utf-8")
        return (
            bytes([len(name_bytes)])
            + name_bytes
            + bytes([self.color[0], self.color[1], self.color[2]])
            + bytes([self.appearance_id])
        )

    @classmethod
    def from_bytes(cls, payload: bytes) -> Name:
        name_len = payload[0]
        name = payload[1 : 1 + name_len].decode("utf-8", errors="replace")
        off = 1 + name_len
        color = (payload[off], payload[off + 1], payload[off + 2])
        appearance_id = payload[off + 3]
        return cls(name=name, color=color, appearance_id=appearance_id)


@register_message
@dataclass(frozen=True)
class ChatText(Message):
    """This is demo message, TO BE REMOVED"""

    TYPE: ClassVar[int] = 2
    text: str

    def to_bytes(self) -> bytes:
        return self.text.encode("utf-8")

    @classmethod
    def from_bytes(cls, payload: bytes) -> ChatText:
        obj = cls(payload.decode("utf-8", errors="replace"))
        return obj


@register_message
@dataclass(frozen=True)
class RawBytes(Message):
    """This is test type message, TO BE REMOVED"""

    TYPE: ClassVar[int] = 3
    data: bytes

    def to_bytes(self) -> bytes:
        return self.data

    @classmethod
    def from_bytes(cls, payload: bytes) -> RawBytes:
        obj = cls(payload)
        return obj


@register_message
@dataclass(frozen=True)
class Discover(Message):
    """
    This is UDP discovery signal from client to look for servers.
    UDP scanner sends this and waits Announce reply from the server.
    """

    TYPE: ClassVar[int] = 4

    def to_bytes(self) -> bytes:
        return bytes()

    @classmethod
    def from_bytes(cls, payload: bytes) -> RawBytes:
        obj = cls()
        return obj


_MAGIC = b"BMBR"
_VERSION = 1


@register_message
@dataclass(frozen=True)
class Announce(Message):
    """
    This is UDP server reply signal to the client
    UDP scanner sends this as the reply to Discovery query.
    """

    TYPE: ClassVar[int] = 5
    port: int
    name: str

    def to_bytes(self) -> bytes:
        name_b = self.name.encode("utf-8", errors="strict")
        if len(name_b) > 255:
            raise ValueError("Announce.name too long (max 255 bytes UTF-8)")

        if not (0 <= self.port <= 65535):
            raise ValueError("Announce.port out of range")

        # ! = network byte order (big endian)
        header = struct.pack("!4sBH", _MAGIC, _VERSION, self.port)
        return header + struct.pack("!B", len(name_b)) + name_b

    @classmethod
    def from_bytes(cls, payload: bytes) -> Announce:
        # Need at least magic(4) + ver(1) + port(2) + name_len(1)
        if len(payload) < 8:
            raise ValueError("Announce payload too short")

        magic, ver, port = struct.unpack("!4sBH", payload[:7])
        if magic != _MAGIC:
            raise ValueError("Bad Announce magic")
        if ver != _VERSION:
            raise ValueError(f"Unsupported Announce version: {ver}")

        (name_len,) = struct.unpack("!B", payload[7:8])
        if len(payload) != 8 + name_len:
            raise ValueError("Announce name length mismatch")

        name_b = payload[8 : 8 + name_len]
        name = name_b.decode("utf-8", errors="strict")
        return cls(port=port, name=name)


@register_message
@dataclass(frozen=True)
class Ping(Message):
    """
    Network Ping test
    """

    TYPE: ClassVar[int] = 6
    UUID: str

    def to_bytes(self) -> bytes:
        return self.UUID.encode("utf-8")

    @classmethod
    def from_bytes(cls, payload: bytes) -> Ping:
        obj = cls(UUID=payload.decode("utf-8", errors="replace"))
        return obj


@register_message
@dataclass(frozen=True)
class Pong(Message):
    """
    Network Pong test
    """

    TYPE: ClassVar[int] = 7
    ping_UUID: str
    received: int

    def to_bytes(self) -> bytes:
        return self.received.to_bytes(8, "big") + self.ping_UUID.encode("utf-8")

    @classmethod
    def from_bytes(cls, payload: bytes) -> Pong:
        received = int.from_bytes(payload[0:8], "big")
        ping_UUID = payload[8:].decode("utf-8", errors="replace")
        obj = cls(ping_UUID=ping_UUID, received=received)
        return obj


@register_message
@dataclass(frozen=True)
class ClientControl(Message):
    """
    Client control msg
    """

    TYPE: ClassVar[int] = 8
    command: Action

    def to_bytes(self) -> bytes:
        return int(self.command).to_bytes(1, "big")

    @classmethod
    def from_bytes(cls, payload: bytes) -> ClientControl:
        return cls(Action(int.from_bytes(payload, "big")))


@register_message
@dataclass(frozen=True)
class GameState(Message):

    TYPE: ClassVar[int] = 9
    width: int
    height: int
    tilemap: np.ndarray
    explosions: np.ndarray
    players: List[Player]
    monsters: List[DynamicEntity]
    pickups: List[Pickup]
    bombs: List[Bomb]
    server_time: float
    running: bool
    round_time_left: float
    sounds: tuple = ()

    @staticmethod
    def from_render(state: RenderState) -> GameState:
        return GameState(
            width=state.width,
            height=state.height,
            tilemap=state.tilemap,
            explosions=state.explosions,
            players=state.players,
            monsters=state.monsters,
            pickups=state.pickups,
            bombs=state.bombs,
            server_time=state.server_time,
            sounds=tuple(state.sounds),
            running=state.running,
            round_time_left=state.round_time_left,
        )

    def to_render(self) -> RenderState:
        return RenderState(
            width=self.width,
            height=self.height,
            tilemap=self.tilemap,
            explosions=self.explosions,
            players=self.players,
            monsters=self.monsters,
            pickups=self.pickups,
            bombs=self.bombs,
            server_time=self.server_time,
            sounds=list(self.sounds),
            running=self.running,
            round_time_left=self.round_time_left,
        )

    def to_bytes(self) -> bytes:
        # main data
        b_width = self.width.to_bytes(1, "big")
        b_height = self.height.to_bytes(1, "big")
        b_server_time = struct.pack("!d", self.server_time)  # 8 bytes double
        b_tilemap = self.tilemap.tobytes()
        b_explosions = encode(self.explosions, big=True)

        player_records = [player.to_bytes() for player in self.players]
        b_players = b"".join(len(record).to_bytes(2, "big") + record for record in player_records)
        b_monsters = b"".join(monster.to_bytes() for monster in self.monsters)
        b_pickups = b"".join(pickup.to_bytes() for pickup in self.pickups)
        b_bombs = b"".join(bomb.to_bytes() for bomb in self.bombs)
        b_sounds = bytes(self.sounds)
        b_running = int(self.running).to_bytes(1, "big")
        b_round_time_left = struct.pack("!d", self.round_time_left)
        # auxiliary data
        b_tilemap_size = len(b_tilemap).to_bytes(4, "big")
        b_explosions_size = len(b_explosions).to_bytes(4, "big")
        b_players_size = len(b_players).to_bytes(2, "big")
        b_monsters_size = len(b_monsters).to_bytes(2, "big")
        b_pickups_size = len(b_pickups).to_bytes(2, "big")
        b_bombs_size = len(b_bombs).to_bytes(2, "big")
        b_sounds_size = len(b_sounds).to_bytes(2, "big")

        return (
            b_width
            + b_height
            + b_server_time
            + b_tilemap_size
            + b_explosions_size
            + b_players_size
            + b_monsters_size
            + b_pickups_size
            + b_bombs_size
            + b_sounds_size
            + b_running
            + b_round_time_left
            + b_tilemap
            + b_explosions
            + b_players
            + b_monsters
            + b_pickups
            + b_bombs
            + b_sounds
        )

    @classmethod
    def from_bytes(cls, payload: bytes) -> GameState:
        width = int(payload[0])
        height = int(payload[1])
        (server_time,) = struct.unpack("!d", payload[2:10])
        tilemap_size = int.from_bytes(payload[10:14], "big")
        explosions_size = int.from_bytes(payload[14:18], "big")
        players_size = int.from_bytes(payload[18:20], "big")
        monsters_size = int.from_bytes(payload[20:22], "big")
        pickups_size = int.from_bytes(payload[22:24], "big")
        bombs_size = int.from_bytes(payload[24:26], "big")
        sounds_size = int.from_bytes(payload[26:28], "big")
        running = bool(int(payload[28]))
        (round_time_left,) = struct.unpack("!d", payload[29:37])
        start = 37
        stop = start + tilemap_size
        if tilemap_size == width * height:
            tilemap = np.frombuffer(payload[start:stop], dtype=np.uint8)
        else:
            tilemap = decode(payload[start:stop])
        tilemap = tilemap.reshape((height, width))
        start = stop
        stop = start + explosions_size
        explosions = decode(payload[start:stop], big=True).reshape((height, width))
        start = stop
        stop = start + players_size
        players = []
        while start < stop:
            if start + 2 > stop:
                raise ValueError("Truncated player record length")
            record_size = int.from_bytes(payload[start:start + 2], "big")
            start += 2
            if start + record_size > stop:
                raise ValueError("Truncated player record")
            players.append(Player.from_bytes(payload[start:start + record_size]))
            start += record_size
        start = stop
        stop = start + monsters_size
        if monsters_size % DynamicEntity.byte_size:
            raise ValueError("Invalid monster payload size")
        monsters = [
            DynamicEntity.from_bytes(payload[offset:offset + DynamicEntity.byte_size])
            for offset in range(start, stop, DynamicEntity.byte_size)
        ]
        start = stop
        stop = start + pickups_size
        if pickups_size % Pickup.byte_size:
            raise ValueError("Invalid pickup payload size")
        pickups = [
            Pickup.from_bytes(payload[offset:offset + Pickup.byte_size])
            for offset in range(start, stop, Pickup.byte_size)
        ]
        start = stop
        stop = start + bombs_size
        if bombs_size % Bomb.byte_size:
            raise ValueError("Invalid bomb payload size")
        bombs = [
            Bomb.from_bytes(payload[offset:offset + Bomb.byte_size])
            for offset in range(start, stop, Bomb.byte_size)
        ]
        start = stop
        stop = start + sounds_size
        sounds = tuple(payload[start:stop])

        return cls(
            width=width,
            height=height,
            tilemap=tilemap,
            explosions=explosions,
            players=players,
            monsters=monsters,
            pickups=pickups,
            bombs=bombs,
            server_time=server_time,
            sounds=sounds,
            running=running,
            round_time_left=round_time_left,
        )


@register_message
@dataclass(frozen=True)
class ClientSelect(Message):
    """Client sends specific weapon selection by BombType enum value."""

    TYPE: ClassVar[int] = 10
    bomb_type: int

    def to_bytes(self) -> bytes:
        return self.bomb_type.to_bytes(1, "big")

    @classmethod
    def from_bytes(cls, payload: bytes) -> ClientSelect:
        return cls(bomb_type=int.from_bytes(payload, "big"))


@register_message
@dataclass(frozen=True)
class ShopState(Message):

    TYPE: ClassVar[int] = 11
    players: List[SessionPlayer]
    state: List[Tuple[str, bool]]
    market_type: MarketType
    items: List[Tuple[Union[BombType, PowerupType], int]]
    cursor_positions: List[Tuple[UUID, ItemType | str]]
    running: bool

    def to_bytes(self) -> bytes:
        b_market_type = int(self.market_type).to_bytes(1, "big")
        b_running = int(self.running).to_bytes(1, "big")
        b_players = pickle.dumps(self.players)
        b_state = pickle.dumps(self.state)
        b_items = pickle.dumps(self.items)
        b_cursor_positions = pickle.dumps(self.cursor_positions)

        # auxiliary data
        b_players_size = len(b_players).to_bytes(2, "big")
        b_state_size = len(b_state).to_bytes(2, "big")
        b_items_size = len(b_items).to_bytes(2, "big")
        b_cursor_positions_size = len(b_cursor_positions).to_bytes(2, "big")

        return (
            b_market_type
            + b_running
            + b_players_size
            + b_state_size
            + b_items_size
            + b_cursor_positions_size
            + b_players
            + b_state
            + b_items
            + b_cursor_positions
        )

    @classmethod
    def from_bytes(cls, payload: bytes) -> ShopState:
        market_type = MarketType(payload[0])
        running = bool(int(payload[1]))
        players_size = int.from_bytes(payload[2:4], "big")
        state_size = int.from_bytes(payload[4:6], "big")
        items_size = int.from_bytes(payload[6:8], "big")
        cursor_positions_size = int.from_bytes(payload[8:10], "big")
        start = 10
        stop = start + players_size
        players = pickle.loads(payload[start:stop])
        start = stop
        stop = start + state_size
        state = pickle.loads(payload[start:stop])
        start = stop
        stop = start + items_size
        items = pickle.loads(payload[start:stop])
        start = stop
        stop = start + cursor_positions_size
        cursor_positions = pickle.loads(payload[start:stop])

        return cls(
            market_type=market_type,
            players=players,
            state=state,
            items=items,
            cursor_positions=cursor_positions,
            running=running,
        )

    @staticmethod
    def from_shop(shop: Shop) -> ShopState:
        return ShopState(
            market_type=shop.market_type,
            players=shop.players,
            state=shop.state,
            items=shop.items,
            cursor_positions=shop.cursor_positions,
            running=shop.all_done,
        )

    @staticmethod
    def to_shop(state: ShopState) -> Shop:
        shop = Shop(
            market_type=state.market_type,
            players=state.players,
        )
        shop.update_state(
            state=state.state,
            items=state.items,
            cursor_positions=state.cursor_positions,
            players=state.players
        )
        return shop


@register_message
@dataclass(frozen=True)
class Scoreboard(Message):

    TYPE: ClassVar[int] = 12
    players: List[SessionPlayer]

    def to_bytes(self) -> bytes:
        b_players = pickle.dumps(self.players)

        # auxiliary data
        b_players_size = len(b_players).to_bytes(2, "big")

        return b_players_size + b_players

    @classmethod
    def from_bytes(cls, payload: bytes) -> ShopState:
        players_size = int.from_bytes(payload[0:2], "big")
        start = 2
        stop = start + players_size
        players = pickle.loads(payload[start:stop])

        return cls(
            players=players,
        )


@register_message
@dataclass(frozen=True)
class SessionInfo(Message):

    TYPE: ClassVar[int] = 13
    rounds_left: int
    width: int
    height: int
    tilemap: np.ndarray
    pickups: List[Pickup]

    def to_bytes(self) -> bytes:
        # main data
        b_rounds = self.rounds_left.to_bytes(1, "big")
        b_width = self.width.to_bytes(1, "big")
        b_height = self.height.to_bytes(1, "big")
        b_tilemap = self.tilemap.tobytes()
        b_pickups = b"".join(pickup.to_bytes() for pickup in self.pickups)
        b_tilemap_size = self.tilemap.size.to_bytes(4, "big")
        b_pickups_size = len(b_pickups).to_bytes(2, "big")

        return (
            b_rounds
            + b_width
            + b_height
            + b_tilemap_size
            + b_pickups_size
            + b_tilemap
            + b_pickups
        )

    @classmethod
    def from_bytes(cls, payload: bytes) -> SessionInfo:
        rounds = int(payload[0])
        width = int(payload[1])
        height = int(payload[2])
        tilemap_size = int.from_bytes(payload[3:7], "big")
        pickups_size = int.from_bytes(payload[7:9], "big")
        start = 9
        stop = start + tilemap_size
        tilemap = np.frombuffer(payload[start:stop], dtype=np.uint8).reshape(
            (height, width)
        )
        start = stop
        stop = start + pickups_size
        if pickups_size % Pickup.byte_size:
            raise ValueError("Invalid pickup payload size")
        pickups = [
            Pickup.from_bytes(payload[offset:offset + Pickup.byte_size])
            for offset in range(start, stop, Pickup.byte_size)
        ]

        return cls(
            rounds_left=rounds,
            width=width,
            height=height,
            tilemap=tilemap,
            pickups=pickups,
        )


@register_message
@dataclass(frozen=True)
class Countdown(Message):

    TYPE: ClassVar[int] = 14
    count: int

    def to_bytes(self) -> bytes:
        # main data
        b_count = self.count.to_bytes(1, "big")

        return b_count

    @classmethod
    def from_bytes(cls, payload: bytes) -> Countdown:
        count = int(payload[0])

        return cls(count=count)


@register_message
@dataclass(frozen=True)
class ClientConnectionStateMessage(Message):

    TYPE: ClassVar[int] = 15
    state: ClientConnectionState
    msg: str = ""

    def to_bytes(self) -> bytes:
        # main data
        b_state = int(self.state).to_bytes(1, "big")
        b_msg = self.msg.encode("utf-8")

        return b_state + b_msg

    @classmethod
    def from_bytes(cls, payload: bytes) -> ClientConnectionStateMessage:
        state = ClientConnectionState(int(payload[0]))
        msg = payload[1:].decode("utf-8")
        return cls(state=state, msg=msg)


@register_message
@dataclass(frozen=True)
class LobbyPlayers(Message):

    TYPE: ClassVar[int] = 16
    players: List[SessionPlayer]

    def to_bytes(self) -> bytes:
        b_players = pickle.dumps(self.players)
        b_players_size = len(b_players).to_bytes(2, "big")

        return b_players_size + b_players

    @classmethod
    def from_bytes(cls, payload: bytes) -> GameState:
        players_size = int.from_bytes(payload[0:2], "big")
        start = 2
        stop = start + players_size
        players = pickle.loads(payload[start:stop])

        return cls(
            players=players,
        )


class JoinMode(IntEnum):
    LOBBY = 0
    SHOP = 1
    SPECTATE = 2


@register_message
@dataclass(frozen=True)
class JoinReply(Message):
    TYPE: ClassVar[int] = 17
    mode: JoinMode

    def to_bytes(self) -> bytes:
        return bytes((int(self.mode),))

    @classmethod
    def from_bytes(cls, payload: bytes) -> JoinReply:
        return cls(JoinMode(payload[0]))
