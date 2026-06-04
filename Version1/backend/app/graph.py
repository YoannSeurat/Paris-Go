from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional


@dataclass(frozen=True)
class Station:
    id: int
    name: str
    line: str
    is_terminus: bool
    branch: int
    x: Optional[int] = None
    y: Optional[int] = None


@dataclass(frozen=True)
class Edge:
    from_id: int
    to_id: int
    weight: int


@dataclass
class Graph:
    stations: Dict[int, Station]
    adjacency: Dict[int, List[Edge]]
    edges: List[Edge]
    name_index: Dict[str, List[int]]

    def neighbors(self, station_id: int) -> List[Edge]:
        return self.adjacency.get(station_id, [])

