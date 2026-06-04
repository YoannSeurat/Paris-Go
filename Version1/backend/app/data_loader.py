from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Dict, Iterable, List, Tuple

from .graph import Edge, Graph, Station


def normalize_station_name(name: str) -> str:
    cleaned = name.replace("@", " ").replace(",", ", ")
    return " ".join(cleaned.split())


def parse_metro_file(path: Path) -> Tuple[Dict[int, Station], List[Tuple[int, int, int]]]:
    stations: Dict[int, Station] = {}
    edges: List[Tuple[int, int, int]] = []

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith("-"):
            continue
        if line.startswith("V "):
            station = _parse_station_line(line)
            if station:
                stations[station.id] = station
        elif line.startswith("E "):
            parts = line.split()
            if len(parts) >= 4:
                try:
                    edges.append((int(parts[1]), int(parts[2]), int(parts[3])))
                except ValueError:
                    continue

    return stations, edges


def _parse_station_line(line: str) -> Station | None:
    try:
        rest = line[2:].strip()
        station_id_str, rest = rest.split(" ", 1)
        parts = rest.split(";")
        if len(parts) < 3:
            return None
        name = normalize_station_name(parts[0].strip())
        line_name = parts[1].strip()
        terminus_parts = parts[2].strip().split()
        is_terminus = terminus_parts[0].lower() == "true" if terminus_parts else False
        branch = int(terminus_parts[1]) if len(terminus_parts) > 1 else 0
        return Station(
            id=int(station_id_str),
            name=name,
            line=line_name,
            is_terminus=is_terminus,
            branch=branch,
        )
    except ValueError:
        return None


def parse_pospoints(path: Path) -> Dict[str, List[Tuple[int, int]]]:
    positions: Dict[str, List[Tuple[int, int]]] = defaultdict(list)
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split(";")
        if len(parts) < 3:
            continue
        try:
            x = int(parts[0])
            y = int(parts[1])
        except ValueError:
            continue
        name = normalize_station_name(parts[2].strip())
        positions[name].append((x, y))
    return positions


def build_graph(
    stations: Dict[int, Station],
    edges: Iterable[Tuple[int, int, int]],
    positions: Dict[str, List[Tuple[int, int]]],
) -> Graph:
    assigned_index: Dict[str, int] = defaultdict(int)
    enriched: Dict[int, Station] = {}
    name_index: Dict[str, List[int]] = defaultdict(list)

    for station_id in sorted(stations.keys()):
        station = stations[station_id]
        name_index[station.name].append(station_id)
        pos_list = positions.get(station.name, [])
        index = assigned_index[station.name]
        x = y = None
        if pos_list:
            x, y = pos_list[index % len(pos_list)]
            assigned_index[station.name] = index + 1
        enriched[station_id] = Station(
            id=station.id,
            name=station.name,
            line=station.line,
            is_terminus=station.is_terminus,
            branch=station.branch,
            x=x,
            y=y,
        )

    adjacency: Dict[int, List[Edge]] = {station_id: [] for station_id in enriched.keys()}
    unique_edges: Dict[Tuple[int, int, int], Edge] = {}

    for from_id, to_id, weight in edges:
        if from_id not in enriched or to_id not in enriched:
            continue
        from_edge = Edge(from_id=from_id, to_id=to_id, weight=weight)
        to_edge = Edge(from_id=to_id, to_id=from_id, weight=weight)
        adjacency[from_id].append(from_edge)
        adjacency[to_id].append(to_edge)
        key = (min(from_id, to_id), max(from_id, to_id), weight)
        if key not in unique_edges:
            unique_edges[key] = Edge(from_id=key[0], to_id=key[1], weight=weight)

    return Graph(
        stations=enriched,
        adjacency=adjacency,
        edges=list(unique_edges.values()),
        name_index=dict(name_index),
    )


def load_graph() -> Graph:
    base_dir = Path(__file__).resolve().parents[2]
    metro_path = base_dir / "metro.txt"
    pospoints_path = base_dir / "pospoints.txt"
    stations, edges = parse_metro_file(metro_path)
    positions = parse_pospoints(pospoints_path)
    return build_graph(stations, edges, positions)

