from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Tuple

from ..graph import Edge, Graph


@dataclass
class DisjointSet:
    parent: Dict[int, int]
    rank: Dict[int, int]

    @classmethod
    def from_nodes(cls, nodes: List[int]) -> "DisjointSet":
        return cls(parent={node: node for node in nodes}, rank={node: 0 for node in nodes})

    def find(self, node: int) -> int:
        if self.parent[node] != node:
            self.parent[node] = self.find(self.parent[node])
        return self.parent[node]

    def union(self, left: int, right: int) -> bool:
        left_root = self.find(left)
        right_root = self.find(right)
        if left_root == right_root:
            return False
        if self.rank[left_root] < self.rank[right_root]:
            self.parent[left_root] = right_root
        elif self.rank[left_root] > self.rank[right_root]:
            self.parent[right_root] = left_root
        else:
            self.parent[right_root] = left_root
            self.rank[left_root] += 1
        return True


def kruskal_mst(graph: Graph) -> Tuple[List[Edge], int]:
    edges = sorted(graph.edges, key=lambda edge: edge.weight)
    dsu = DisjointSet.from_nodes(list(graph.stations.keys()))
    mst_edges: List[Edge] = []
    total_weight = 0

    for edge in edges:
        if dsu.union(edge.from_id, edge.to_id):
            mst_edges.append(edge)
            total_weight += edge.weight

    return mst_edges, total_weight

