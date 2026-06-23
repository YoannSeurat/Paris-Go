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


def extract_path_segments(metro_graph, path: list) -> list[dict]:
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


def serialize_route(graph, path: list[str]) -> list[RouteStepOut]:
    return [RouteStepOut(**step) for step in format_path(graph, path)]


def _resolve_route_path(graph, source: str, target: str, option_index: int, max_options: int) -> tuple[int, list[str]]:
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
) -> RouteResponse:
    duration_static, path = _resolve_route_path(graph, source, target, option_index, max_options)
    segments = extract_path_segments(graph, path)
    duration_realtime, departures_payload = compute_realtime_route(graph, segments)

    reset_all_weights(graph)

    return RouteResponse(
        source=source,
        target=target,
        duration_static=duration_static,
        duration_realtime=duration_realtime,
        path=serialize_route(graph, path),
        realtime_departures=[RealtimeDepartureOut(**departure) for departure in departures_payload],
    )


def build_route_options_response(graph, source: str, target: str, max_options: int = 5) -> RouteOptionsResponse:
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
                path=serialize_route(graph, path),
            )
            for index, (duration_static, path) in enumerate(options)
        ],
    )