from pathlib import Path

from app.data_loader import build_graph, parse_metro_file, parse_pospoints


def test_parse_metro_file_has_data() -> None:
    base_dir = Path(__file__).resolve().parents[2]
    metro_path = base_dir / "metro.txt"
    stations, edges = parse_metro_file(metro_path)
    assert len(stations) > 0
    assert len(edges) > 0


def test_parse_pospoints_has_bastille() -> None:
    base_dir = Path(__file__).resolve().parents[2]
    pos_path = base_dir / "pospoints.txt"
    positions = parse_pospoints(pos_path)
    assert "Bastille" in positions


def test_build_graph_assigns_positions() -> None:
    base_dir = Path(__file__).resolve().parents[2]
    metro_path = base_dir / "metro.txt"
    pos_path = base_dir / "pospoints.txt"
    stations, edges = parse_metro_file(metro_path)
    positions = parse_pospoints(pos_path)
    graph = build_graph(stations, edges, positions)
    assert any(station.x is not None and station.y is not None for station in graph.stations.values())

