from __future__ import annotations

import heapq
from typing import Dict, List, Optional, Tuple

from ..graph import Edge, Graph


def shortest_path(
    graph: Graph, start_id: int, end_id: int
) -> Optional[Tuple[int, List[int], List[Edge]]]:
    if start_id not in graph.stations or end_id not in graph.stations:
        return None

    distances: Dict[int, int] = {start_id: 0}
    previous: Dict[int, Optional[int]] = {start_id: None}
    heap: List[Tuple[int, int]] = [(0, start_id)]

    while heap:
        current_distance, current = heapq.heappop(heap)
        if current == end_id:
            break
        if current_distance != distances.get(current, 0):
            continue
        for edge in graph.neighbors(current):
            candidate = current_distance + edge.weight
            if candidate < distances.get(edge.to_id, float("inf")):
                distances[edge.to_id] = candidate
                previous[edge.to_id] = current
                heapq.heappush(heap, (candidate, edge.to_id))

    if end_id not in distances:
        return None

    path_ids = _reconstruct_path(previous, end_id)
    path_edges = _build_path_edges(graph, path_ids)
    return distances[end_id], path_ids, path_edges


def _reconstruct_path(previous: Dict[int, Optional[int]], end_id: int) -> List[int]:
    path: List[int] = []
    current: Optional[int] = end_id
    while current is not None:
        path.append(current)
        current = previous.get(current)
    path.reverse()
    return path


def _build_path_edges(graph: Graph, path_ids: List[int]) -> List[Edge]:
    edges: List[Edge] = []
    for index in range(len(path_ids) - 1):
        from_id = path_ids[index]
        to_id = path_ids[index + 1]
        weight = _find_edge_weight(graph, from_id, to_id)
        edges.append(Edge(from_id=from_id, to_id=to_id, weight=weight))
    return edges


def _find_edge_weight(graph: Graph, from_id: int, to_id: int) -> int:
    for edge in graph.neighbors(from_id):
        if edge.to_id == to_id:
            return edge.weight
    return 0

