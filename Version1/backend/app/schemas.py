from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel


class StationOut(BaseModel):
    id: int
    name: str
    line: str
    is_terminus: bool
    branch: int
    x: Optional[int] = None
    y: Optional[int] = None


class EdgeOut(BaseModel):
    from_id: int
    to_id: int
    weight: int


class RouteResponse(BaseModel):
    total_time: int
    nodes: List[StationOut]
    edges: List[EdgeOut]


class ConnectivityResponse(BaseModel):
    is_connected: bool
    visited_count: int
    node_count: int


class MstResponse(BaseModel):
    total_weight: int
    node_count: int
    edges: List[EdgeOut]

