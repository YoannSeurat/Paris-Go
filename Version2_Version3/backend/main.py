from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Annotated

import networkx as nx
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

from bootstrap import build_metro_graph
from gtfs_service import ensure_cache_dir
from graph_builder import find_line_intersections, get_route_short_name
from realtime_api import fetch_realtime_departures
from route_service import build_route_options_response, build_route_response
from schemas import ConnectivityResponse, EdgeOut, RealtimeDepartureOut, RouteOptionsResponse, RouteResponse, StationNodeOut
from temporal_routing import warmup_schedule_index


@asynccontextmanager
async def lifespan(app: FastAPI):
    import asyncio, concurrent.futures
    metro_graph, gtfs_last_modified, graph_data = build_metro_graph()
    app.state.metro_graph = metro_graph
    app.state.metro_gtfs_last_modified = gtfs_last_modified
    app.state.graph_data = graph_data
    # Pré-construire l'index horaire en arrière-plan pour que le premier
    # appel de trajet soit instantané (sans bloquer le démarrage du serveur).
    loop = asyncio.get_event_loop()
    executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    loop.run_in_executor(executor, warmup_schedule_index, graph_data)
    yield


app = FastAPI(title="Paris Go", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.state.metro_graph = None
app.state.metro_gtfs_last_modified = None
app.state.graph_data = None


def _ensure_graph():
    graph = getattr(app.state, "metro_graph", None)
    if graph is None:
        raise HTTPException(status_code=503, detail="Graphe métro non initialisé")
    return graph


@app.get(
    "/api/stations",
    responses={503: {"description": "Graphe métro non initialisé"}},
)
def list_stations() -> list[StationNodeOut]:
    graph = _ensure_graph()
    return [
        StationNodeOut(
            node_id=node_id,
            station_name=data["station_name"],
            line_name=data["line_name"],
            route_id=data["route_id"],
            stop_id=data["stop_id"],
            lat=data.get("lat"),
            lon=data.get("lon"),
        )
        for node_id, data in graph.nodes(data=True)
    ]


@app.get(
    "/api/connectivity",
    responses={503: {"description": "Graphe métro non initialisé"}},
)
def get_connectivity() -> ConnectivityResponse:
    graph = _ensure_graph()
    return ConnectivityResponse(
        is_connected=nx.is_connected(graph),
        node_count=graph.number_of_nodes(),
        edge_count=graph.number_of_edges(),
    )


@app.get(
    "/api/edges",
    responses={503: {"description": "Graphe métro non initialisé"}},
)
def list_edges() -> list[EdgeOut]:
    graph = _ensure_graph()
    return [
        EdgeOut(
            from_node=u,
            to_node=v,
            weight=data.get("weight", 0),
            edge_type=data.get("edge_type", "travel"),
            line_name=data.get("line_name"),
            destination=data.get("destination"),
        )
        for u, v, data in graph.edges(data=True)
    ]


@app.get(
    "/api/realtime/departures",
    responses={503: {"description": "Graphe métro non initialisé"}},
)
def get_realtime_departures(
    stop_id: Annotated[str, Query(description="Identifiant GTFS du quai")],
    line_id: Annotated[str | None, Query(description="Identifiant PRIM ou GTFS de la ligne")] = None,
) -> list[RealtimeDepartureOut]:
    departures = fetch_realtime_departures(stop_id, line_id=line_id, debug=False)
    return [RealtimeDepartureOut(**departure) for departure in departures]


@app.get(
    "/api/route",
    responses={
        400: {"description": "Format departure_time invalide"},
        503: {"description": "Graphe métro non initialisé"},
    },
)
def get_route(
    source: Annotated[str, Query(description="Nom de la station de départ")],
    target: Annotated[str, Query(description="Nom de la station d'arrivée")],
    option_index: Annotated[int, Query(ge=0, description="Indice du trajet à sélectionner")] = 0,
    departure_time: Annotated[
        str | None,
        Query(description="Heure de départ (ISO 8601 UTC, ex: 2026-06-23T10:30:00Z)"),
    ] = None,
) -> RouteResponse:
    graph = _ensure_graph()
    graph_data = getattr(app.state, "graph_data", None)

    departure_dt = None
    if departure_time:
        try:
            departure_dt = datetime.fromisoformat(departure_time.replace("Z", "+00:00"))
        except (ValueError, AttributeError):
            raise HTTPException(status_code=400, detail="Format departure_time invalide (ISO 8601 attendu)")
    else:
        departure_dt = datetime.now(timezone.utc)

    return build_route_response(
        graph,
        source,
        target,
        option_index=option_index,
        graph_data=graph_data,
        departure_time=departure_dt,
    )


@app.get(
    "/api/route/options",
    responses={503: {"description": "Graphe métro non initialisé"}},
)
def get_route_options(
    source: Annotated[str, Query(description="Nom de la station de départ")],
    target: Annotated[str, Query(description="Nom de la station d'arrivée")],
    max_options: Annotated[int, Query(ge=1, le=10, description="Nombre maximal de trajets à proposer")] = 5,
) -> RouteOptionsResponse:
    graph = _ensure_graph()
    return build_route_options_response(graph, source, target, max_options=max_options)


if __name__ == "__main__":
    print("=== Chargement du réseau métro ===\n")

    ensure_cache_dir()
    metro_graph, _, _ = build_metro_graph()

    print(f"\n[GRAPHE] {metro_graph.number_of_nodes()} nœuds | {metro_graph.number_of_edges()} arêtes")
    print(f"[GRAPHE] Connecté : {nx.is_connected(metro_graph)}")
