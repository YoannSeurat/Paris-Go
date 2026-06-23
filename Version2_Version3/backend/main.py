from contextlib import asynccontextmanager

import networkx as nx
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

from bootstrap import build_metro_graph
from gtfs_service import ensure_cache_dir
from graph_builder import find_line_intersections, get_route_short_name
from realtime_api import fetch_realtime_departures
from route_service import build_route_options_response, build_route_response
from schemas import ConnectivityResponse, EdgeOut, RealtimeDepartureOut, RouteOptionsResponse, RouteResponse, StationNodeOut


@asynccontextmanager
async def lifespan(app: FastAPI):
    metro_graph, gtfs_last_modified = build_metro_graph()
    app.state.metro_graph = metro_graph
    app.state.metro_gtfs_last_modified = gtfs_last_modified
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


def _ensure_graph():
    graph = getattr(app.state, "metro_graph", None)
    if graph is None:
        raise HTTPException(status_code=503, detail="Graphe métro non initialisé")
    return graph


@app.get("/api/stations", response_model=list[StationNodeOut])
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


@app.get("/api/connectivity", response_model=ConnectivityResponse)
def get_connectivity() -> ConnectivityResponse:
    graph = _ensure_graph()
    return ConnectivityResponse(
        is_connected=nx.is_connected(graph),
        node_count=graph.number_of_nodes(),
        edge_count=graph.number_of_edges(),
    )


@app.get("/api/edges", response_model=list[EdgeOut])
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


@app.get("/api/realtime/departures", response_model=list[RealtimeDepartureOut])
def get_realtime_departures(
    stop_id: str = Query(..., description="Identifiant GTFS du quai"),
    line_id: str | None = Query(None, description="Identifiant PRIM ou GTFS de la ligne"),
) -> list[RealtimeDepartureOut]:
    departures = fetch_realtime_departures(stop_id, line_id=line_id, debug=False)
    return [RealtimeDepartureOut(**departure) for departure in departures]


@app.get("/api/route", response_model=RouteResponse)
def get_route(
    source: str = Query(..., description="Nom de la station de départ"),
    target: str = Query(..., description="Nom de la station d'arrivée"),
    option_index: int = Query(0, ge=0, description="Indice du trajet à sélectionner"),
) -> RouteResponse:
    graph = _ensure_graph()
    return build_route_response(graph, source, target, option_index=option_index)


@app.get("/api/route/options", response_model=RouteOptionsResponse)
def get_route_options(
    source: str = Query(..., description="Nom de la station de départ"),
    target: str = Query(..., description="Nom de la station d'arrivée"),
    max_options: int = Query(5, ge=1, le=10, description="Nombre maximal de trajets à proposer"),
) -> RouteOptionsResponse:
    graph = _ensure_graph()
    return build_route_options_response(graph, source, target, max_options=max_options)


if __name__ == "__main__":
    print("=== Chargement du réseau métro ===\n")

    ensure_cache_dir()
    metro_graph, _ = build_metro_graph()

    print(f"\n[GRAPHE] {metro_graph.number_of_nodes()} nœuds | {metro_graph.number_of_edges()} arêtes")
    print(f"[GRAPHE] Connecté : {nx.is_connected(metro_graph)}")

    print("\n=== INTERSECTIONS ENTRE LIGNES ===")
    intersections = find_line_intersections(metro_graph)
    for (route_a, route_b), station_names in sorted(intersections.items()):
        name_a = get_route_short_name(metro_graph, route_a)
        name_b = get_route_short_name(metro_graph, route_b)
        stations_str = ", ".join(sorted(set(station_names)))
        print(f"  Ligne {name_a} ↔ Ligne {name_b} : {stations_str}")

    if not intersections:
        print("  Aucune intersection détectée — vérifier parent_station dans le GTFS")