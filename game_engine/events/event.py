from dataclasses import dataclass, field
from typing import Any, Tuple
from uuid import UUID, uuid4
from game_engine.entities.dynamic_entity import Direction


@dataclass
class ResolveFlags:
    """This enables message passing from forced resolvation"""
    spawn: bool = True


@dataclass
class Event:
    """Scheduled event in the game."""
    trigger_at: float                       # When to fire (time.time())
    target: Any                             # Object with trigger() method
    id: UUID = field(default_factory=uuid4)
    created_at: float = 0.0                 # Timestamp when created
    created_by: UUID = None                 # GameObject that created it
    event_type: str = ''                    # Optional type identifier
    source: str = ''                        # Method that created this event
    # Insertion order, set by the queue. Events at the same time fire in the
    # order they were queued (movement spec EVT-3).
    seq: int = field(default=0, compare=False)

    def __lt__(self, other: 'Event') -> bool:
        """Comparison for heapq ordering."""
        return (self.trigger_at, self.seq) < (other.trigger_at, other.seq)


@dataclass
class MoveEvent(Event):
    """Movement event of one actor: "boundary", "center", "dig" or "push".

    The actor moves in a straight line from `start` (at `created_at`) to `end`
    (at `trigger_at`). For "dig" both points are the tile center.
    """
    direction: Direction = Direction.DOWN
    start: Tuple[float, float] = (0.0, 0.0)
    end: Tuple[float, float] = (0.0, 0.0)
