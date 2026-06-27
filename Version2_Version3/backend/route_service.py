from datetime import datetime, timedelta, timezone

from fastapi import HTTPException

from graph_builder import (
    format_path,
    reset_all_weights,
    shortest_path_by_name,
    shortest_path_options_by_name,
    update_edge_weight,
)
from realtime_api import _to_stif_line_ref, fetch_realtime_departures, parse_expected_seconds
from schemas import RealtimeDepartureOut, RouteOptionOut, RouteOptionsResponse, RouteResponse, RouteStepOut
from temporal_routing import METRO_CO2E_G_PER_PASSENGER_KM, compute_route_distance_km, estimate_transfer_time, temporal_shortest_path_by_name


def extract_path_segments(metro_graph, path: list) -> list[dict]:
    """Extrait les segments de trajet par ligne métro."""
    segments = []
    current = None

    for i in range(len(path) - 1):
        u, v = path[i], path[i + 1]
        edge_data = metro_graph[u][v]
        etype = edge_data.get("edge_type", "travel")

        if etype == "transfer":
            current = None
            continue

        node_u = metro_graph.nodes[u]
        line_id = node_u.get("route_id", "")
        line_name = node_u.get("line_name", "?")
        stop_id = node_u.get("stop_id", "")

        if current is None or current["line_id"] != line_id:
            current = {"line_id": line_id, "line_name": line_name, "stop_id": stop_id, "edges": []}
            segments.append(current)

        current["edges"].append((u, v))

    return segments


def compute_realtime_route(metro_graph, segments: list[dict]) -> tuple[int, list[dict]]:
    """Calcule les durées en temps réel avec PRIM IDFM."""
    total = 0
    departures_payload: list[dict] = []

    for seg in segments:
        static_segment_time = sum(metro_graph[u][v]["weight"] for u, v in seg["edges"])
        line_ref = _to_stif_line_ref(seg["line_id"])
        departures = fetch_realtime_departures(seg["stop_id"], line_id=line_ref, debug=False)

        wait_seconds = 0
        next_departure = None
        if departures:
            next_departure = departures[0]
            secs = parse_expected_seconds(next_departure.get("expected") or next_departure.get("aimed", ""))
            if secs is not None:
                wait_seconds = int(secs)

        if next_departure:
            departures_payload.append(next_departure)

        if seg["edges"] and wait_seconds > 0:
            u, v = seg["edges"][0]
            original_weight = metro_graph[u][v]["weight"]
            update_edge_weight(metro_graph, u, v, original_weight + wait_seconds)

        total += static_segment_time + wait_seconds

    return int(total), departures_payload


def serialize_route(graph, path: list[str], legs: list = None) -> list[RouteStepOut]:
    """Convertit un chemin en liste d'étapes formatées."""
    steps = format_path(graph, path)
    if legs and len(legs) == len(steps) - 1:
        for i in range(len(steps)):
            if i < len(legs):
                steps[i]["departure_time"] = legs[i].departure_time.isoformat()
            if i > 0:
                steps[i]["arrival_time"] = legs[i - 1].arrival_time.isoformat()
    return [RouteStepOut(**step) for step in steps]


def compute_route_impact(graph, path: list[str]) -> tuple[float, float]:
    """Retourne la distance en km et le CO2e en grammes pour un trajet métro."""
    distance_km = compute_route_distance_km(graph, path)
    co2e_g = round(distance_km * METRO_CO2E_G_PER_PASSENGER_KM, 1)
    return distance_km, co2e_g


def _apply_temporal_constraints(
    graph,
    path: list[str],
    graph_data: dict,
) -> int:
    """
    Affine les durées en utilisant:
      - Distances à pied réelles pour les correspondances (haversine)
      - Attentes pour le prochain train (GTFS stop_times)
    """
    stop_times_df = graph_data.get("stop_times") if graph_data else None
    if stop_times_df is None:
        # Fallback au poids statique
        return sum(graph[u][v].get("weight", 0) for u, v in zip(path[:-1], path[1:]))

    total_seconds = 0

    for i in range(len(path) - 1):
        u, v = path[i], path[i + 1]
        edge_data = graph[u][v]
        edge_type = edge_data.get("edge_type", "travel")

        if edge_type == "transfer":
            # Correspondance à pied : distance réelle + orientation
            transfer_time = estimate_transfer_time(graph, u, v)
            total_seconds += transfer_time
        else:
            # Trajet de train : utiliser le poids statique
            static_weight = edge_data.get("weight", 0)
            total_seconds += static_weight

    return int(total_seconds)


def _resolve_route_path(
    graph, source: str, target: str, option_index: int, max_options: int
) -> tuple[int, list[str]]:
    """Résout le chemin pour un indice donné."""
    options = shortest_path_options_by_name(graph, source, target, max_options=max_options)
    if options:
        if option_index < 0 or option_index >= len(options):
            raise HTTPException(status_code=400, detail="Index de trajet invalide")
        return options[option_index]

    result = shortest_path_by_name(graph, source, target)
    if result is None:
        raise HTTPException(status_code=404, detail="Aucun chemin trouvé")
    return result


def build_route_response(
    graph,
    source: str,
    target: str,
    option_index: int = 0,
    max_options: int = 5,
    graph_data: dict | None = None,
    departure_time: datetime | None = None,
) -> RouteResponse:
    """
    Construit une réponse d'itinéraire.

    Si graph_data et departure_time sont fournis, utilise le routing temporel :
      - Temps de correspondance réels basés sur la géolocalisation (haversine)
      - Horaires réels GTFS pour les départs de trains
      - Attentes jusqu'au prochain train disponible

    Sinon, utilise le routing statique (poids constants du graphe).
    """
    path = None
    duration_static = 0
    duration_realtime = 0
    distance_km = 0.0
    co2e_g = 0.0
    departures_payload = []
    _legs = None

    # Si graph_data est disponible, utiliser le routage temporel réel pour recalculer le meilleur chemin
    if graph_data and departure_time is not None:
        temporal_result = temporal_shortest_path_by_name(graph, graph_data, source, target, departure_time)
        if temporal_result is not None:
            duration_realtime, path, _legs = temporal_result
            duration_static = sum(graph[u][v].get("weight", 0) for u, v in zip(path[:-1], path[1:]))
            distance_km, co2e_g = compute_route_impact(graph, path)
            departures_payload = []

    if path is None:
        # Fallback ou routing statique de base
        duration_static, path = _resolve_route_path(graph, source, target, option_index, max_options)
        segments = extract_path_segments(graph, path)
        distance_km, co2e_g = compute_route_impact(graph, path)
        duration_realtime, departures_payload = compute_realtime_route(graph, segments)

    reset_all_weights(graph)

    return RouteResponse(
        source=source,
        target=target,
        duration_static=duration_static,
        duration_realtime=duration_realtime,
        distance_km=distance_km,
        co2e_g=co2e_g,
        path=serialize_route(graph, path, _legs),
        realtime_departures=[RealtimeDepartureOut(**departure) for departure in departures_payload],
    )


def build_route_options_response(graph, source: str, target: str, max_options: int = 5) -> RouteOptionsResponse:
    """Construit une réponse avec multiple options de trajet."""
    options = shortest_path_options_by_name(graph, source, target, max_options=max_options)
    if not options:
        result = shortest_path_by_name(graph, source, target)
        if result is None:
            raise HTTPException(status_code=404, detail="Aucun chemin trouvé")
        options = [result]

    return RouteOptionsResponse(
        source=source,
        target=target,
        options=[
            RouteOptionOut(
                option_index=index,
                duration_static=duration_static,
                distance_km=compute_route_impact(graph, path)[0],
                co2e_g=compute_route_impact(graph, path)[1],
                path=serialize_route(graph, path),
            )
            for index, (duration_static, path) in enumerate(options)
        ],
    )
