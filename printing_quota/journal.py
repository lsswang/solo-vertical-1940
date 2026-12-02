"""Append-only journal with synthetic transaction sequence numbers.

Every state change in the creative alliance and the print factory is
recorded here with a monotonically increasing ``seq`` ("合成交易序位").
The journal is the single source of truth from which balances can be
independently recomputed (see ``printing_quota.audit``).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List


@dataclass(frozen=True)
class Entry:
    seq: int
    kind: str
    data: Dict[str, Any]


class Journal:
    def __init__(self) -> None:
        self._seq = 0
        self.entries: List[Entry] = []

    @property
    def last_seq(self) -> int:
        return self._seq

    def append(self, kind: str, **data: Any) -> Entry:
        self._seq += 1
        entry = Entry(self._seq, kind, dict(data))
        self.entries.append(entry)
        return entry
