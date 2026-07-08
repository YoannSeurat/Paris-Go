from datetime import date, datetime, timezone
import os
import sys

import networkx as nx
import pandas as pd

sys.path.append(os.path.dirname(os.path.dirname(__file__)))

from route_service import build_route_response
from temporal_routing import METRO_CO2E_G_PER_PASSENGER_KM, compute_route_distance_km, get_active_service_ids, temporal_shortest_path_by_name


def _build_minimal_graph() -> nx.DiGraph:
    graph = nx.DiGraph()
    graph.add_node(
        "stop_a::route_1",
        station_name="A",
        line_name="1",
        route_id="route_1",
        stop_id="stop_a",
        physical_station="A",
        lat=48.0,
        lon=2.0,
    )
    graph.add_node(
        "stop_b::route_1",
        station_name="B",
        line_name="1",
        route_id="route_1",
        stop_id="stop_b",
        physical_station="B",
        lat=48.001,
        lon=2.001,
    )
    # DiGraph : arc A→B direction 0
    graph.add_edge(
        "stop_a::route_1",
        "stop_b::route_1",
        weight=600,
        base_weight=600,
        edge_type="travel",
        route_id="route_1",
        line_name="1",
        destination="B",
        direction_id=0,
    )
    # DiGraph : arc B→A direction 1
    graph.add_edge(
        "stop_b::route_1",
        "stop_a::route_1",
        weight=600,
        base_weight=600,
        edge_type="travel",
        route_id="route_1",
        line_name="1",
        destination="A",
        direction_id=1,
    )
    return graph


def _build_minimal_graph_data() -> dict:
    stops = pd.DataFrame(
        [
            {"stop_id": "stop_a", "stop_name": "A", "stop_lat": 48.0, "stop_lon": 2.0, "parent_station": "A"},
            {"stop_id": "stop_b", "stop_name": "B", "stop_lat": 48.001, "stop_lon": 2.001, "parent_station": "B"},
        ]
    )
    routes = pd.DataFrame([{"route_id": "route_1", "route_short_name": "1", "route_type": 1}])
    trips = pd.DataFrame(
        [
            {"trip_id": "trip_1", "route_id": "route_1", "service_id": "weekday", "direction_id": 0, "trip_headsign": "B"},
            {"trip_id": "trip_2", "route_id": "route_1", "service_id": "weekday", "direction_id": 0, "trip_headsign": "B"},
        ]
    )
    stop_times = pd.DataFrame(
        [
            {"trip_id": "trip_1", "arrival_time": "10:35:00", "departure_time": "10:35:00", "stop_id": "stop_a", "stop_sequence": 0},
            {"trip_id": "trip_1", "arrival_time": "10:45:00", "departure_time": "10:45:00", "stop_id": "stop_b", "stop_sequence": 1},
            {"trip_id": "trip_2", "arrival_time": "11:00:00", "departure_time": "11:00:00", "stop_id": "stop_a", "stop_sequence": 0},
            {"trip_id": "trip_2", "arrival_time": "11:10:00", "departure_time": "11:10:00", "stop_id": "stop_b", "stop_sequence": 1},
        ]
    )
    calendar = pd.DataFrame(
        [
            {
                "service_id": "weekday",
                "monday": 1,
                "tuesday": 1,
                "wednesday": 1,
                "thursday": 1,
                "friday": 1,
                "saturday": 0,
                "sunday": 0,
                "start_date": 20240101,
                "end_date": 20261231,
            }
        ]
    )
    calendar_dates = pd.DataFrame(columns=["service_id", "date", "exception_type"])
    return {
        "stops": stops,
        "routes": routes,
        "trips": trips,
        "stop_times": stop_times,
        "calendar": calendar,
        "calendar_dates": calendar_dates,
    }


def test_get_active_service_ids_uses_calendar():
    graph_data = _build_minimal_graph_data()
    active = get_active_service_ids(graph_data, date(2026, 6, 25))
    assert active == {"weekday"}


def test_temporal_shortest_path_by_name_picks_next_departure():
    graph = _build_minimal_graph()
    graph_data = _build_minimal_graph_data()
    result = temporal_shortest_path_by_name(
        graph,
        graph_data,
        "A",
        "B",
        datetime(2026, 6, 25, 10, 30, tzinfo=timezone.utc),
    )

    assert result is not None
    duration_seconds, path, legs = result
    assert duration_seconds == 900
    assert path == ["stop_a::route_1", "stop_b::route_1"]
    assert len(legs) == 1
    assert legs[0].departure_time.hour == 10
    assert legs[0].arrival_time.hour == 10
    assert legs[0].wait_time_seconds == 300


def test_build_route_response_uses_temporal_path():
    graph = _build_minimal_graph()
    graph_data = _build_minimal_graph_data()
    response = build_route_response(
        graph,
        source="A",
        target="B",
        graph_data=graph_data,
        departure_time=datetime(2026, 6, 25, 10, 30, tzinfo=timezone.utc),
    )

    assert response.duration_realtime == 600
    assert response.duration_static == 600
    assert [step.station_name for step in response.path] == ["A", "B"]
    assert response.distance_km > 0
    assert response.co2e_g == round(response.distance_km * METRO_CO2E_G_PER_PASSENGER_KM, 1)


def test_compute_route_distance_km_matches_edge_geometry():
    graph = _build_minimal_graph()
    distance_km = compute_route_distance_km(graph, ["stop_a::route_1", "stop_b::route_1"])
    assert distance_km > 0


def test_real_transfer_time_applied():
    from graph_builder import build_networkx_graph
    from temporal_routing import estimate_transfer_time
    from unittest.mock import patch

    stops = pd.DataFrame(
        [
            {"stop_id": "stop_a", "stop_name": "A", "stop_lat": 48.0, "stop_lon": 2.0, "parent_station": "PHYS_STATION"},
            {"stop_id": "stop_c", "stop_name": "C", "stop_lat": 48.0, "stop_lon": 2.0, "parent_station": "PHYS_STATION"},
        ]
    )
    routes = pd.DataFrame([
        {"route_id": "route_1", "route_short_name": "1", "route_type": 1},
        {"route_id": "route_2", "route_short_name": "2", "route_type": 1},
    ])
    trips = pd.DataFrame([
        {"trip_id": "trip_1", "route_id": "route_1", "service_id": "weekday", "direction_id": 0, "trip_headsign": "A"},
        {"trip_id": "trip_2", "route_id": "route_2", "service_id": "weekday", "direction_id": 0, "trip_headsign": "C"},
    ])
    stop_times = pd.DataFrame([
        {"trip_id": "trip_1", "arrival_time": "10:35:00", "departure_time": "10:35:00", "stop_id": "stop_a", "stop_sequence": 0},
        {"trip_id": "trip_2", "arrival_time": "10:45:00", "departure_time": "10:45:00", "stop_id": "stop_c", "stop_sequence": 0},
    ])
    transfers = pd.DataFrame([
        {"from_stop_id": "stop_a", "to_stop_id": "stop_c", "transfer_type": 2, "min_transfer_time": 180}
    ])

    graph_data = {
        "stops": stops,
        "routes": routes,
        "trips": trips,
        "stop_times": stop_times,
        "transfers": transfers,
    }

    with patch("graph_builder.load_graph_from_cache", return_value=None), \
         patch("graph_builder.save_graph_to_cache"):
        graph = build_networkx_graph(graph_data)

    node_a = "stop_a::route_1"
    node_c = "stop_c::route_2"

    assert graph.has_edge(node_a, node_c)
    edge_data = graph[node_a][node_c]
    assert edge_data["weight"] == 180
    assert edge_data["is_real_transfer"] is True

    # Test estimate_transfer_time
    assert estimate_transfer_time(graph, node_a, node_c) == 180


def test_compute_route_co2e_g():
    from temporal_routing import compute_route_co2e_g, RER_CO2E_G_PER_PASSENGER_KM, METRO_CO2E_G_PER_PASSENGER_KM
    import networkx as nx

    graph = nx.DiGraph()

    # Latitudes/longitudes: 48.8566, 2.3522 (Paris Center)
    # A to B: Metro Line 1, distance = ~1km
    # B to C: Transfer, distance = 0km
    # C to D: RER Line A, distance = ~2km

    graph.add_node("A", lat=48.8566, lon=2.3522, line_name="1")
    graph.add_node("B", lat=48.8656, lon=2.3522, line_name="1")
    graph.add_node("C", lat=48.8656, lon=2.3522, line_name="A")
    graph.add_node("D", lat=48.8836, lon=2.3522, line_name="A")

    graph.add_edge("A", "B", edge_type="travel", line_name="1")
    graph.add_edge("B", "C", edge_type="transfer")
    graph.add_edge("C", "D", edge_type="travel", line_name="A")

    from temporal_routing import haversine_distance
    dist_ab_km = haversine_distance(48.8566, 2.3522, 48.8656, 2.3522) / 1000.0
    dist_cd_km = haversine_distance(48.8656, 2.3522, 48.8836, 2.3522) / 1000.0

    expected_co2e = dist_ab_km * METRO_CO2E_G_PER_PASSENGER_KM + dist_cd_km * RER_CO2E_G_PER_PASSENGER_KM
    expected_co2e = round(expected_co2e, 1)

    path = ["A", "B", "C", "D"]
    calculated_co2e = compute_route_co2e_g(graph, path)

    assert calculated_co2e == expected_co2e

