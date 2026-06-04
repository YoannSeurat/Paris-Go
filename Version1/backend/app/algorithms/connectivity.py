from __future__ import annotations

from collections import deque
from typing import Tuple

from ..graph import Graph


def check_connectivity(graph: Graph) -> Tuple[bool, int, int]:
    if not graph.stations:
        return True, 0, 0

    start = next(iter(graph.stations.keys()))
    visited = {start}
    queue = deque([start])

    while queue:
        current = queue.popleft()
        for edge in graph.neighbors(current):
            if edge.to_id not in visited:
                visited.add(edge.to_id)
                queue.append(edge.to_id)

    node_count = len(graph.stations)
    return len(visited) == node_count, len(visited), node_count

