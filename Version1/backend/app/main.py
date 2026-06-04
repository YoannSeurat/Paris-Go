from __future__ import annotations

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from .algorithms.connectivity import check_connectivity
from .algorithms.dijkstra import shortest_path
from .algorithms.mst import kruskal_mst
from .data_loader import load_graph
from .graph import Graph
from .schemas import (
    ConnectivityResponse,
    EdgeOut,
    MstResponse,
    RouteResponse,
    StationOut,
)

app = FastAPI(title="Metro Version 1")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def startup() -> None:
    app.state.graph = load_graph()


def get_graph() -> Graph:
    graph = getattr(app.state, "graph", None)
    if graph is None:
        graph = load_graph()
        app.state.graph = graph
    return graph


@app.get("/api/stations", response_model=list[StationOut])
def list_stations() -> list[StationOut]:
    graph = get_graph()
    return [
        StationOut(
            id=station.id,
            name=station.name,
            line=station.line,
            is_terminus=station.is_terminus,
            branch=station.branch,
            x=station.x,
            y=station.y,
        )
        for station in graph.stations.values()
    ]


@app.get("/api/edges", response_model=list[EdgeOut])
def list_edges() -> list[EdgeOut]:
    graph = get_graph()
    return [EdgeOut(from_id=edge.from_id, to_id=edge.to_id, weight=edge.weight) for edge in graph.edges]


@app.get("/api/route", response_model=RouteResponse)
def get_route(from_id: int, to_id: int) -> RouteResponse:
    graph = get_graph()
    if from_id not in graph.stations or to_id not in graph.stations:
        raise HTTPException(status_code=404, detail="Station not found")
    result = shortest_path(graph, from_id, to_id)
    if result is None:
        raise HTTPException(status_code=404, detail="No path found")
    total_time, path_ids, path_edges = result
    stations = [graph.stations[station_id] for station_id in path_ids]
    return RouteResponse(
        total_time=total_time,
        nodes=[
            StationOut(
                id=station.id,
                name=station.name,
                line=station.line,
                is_terminus=station.is_terminus,
                branch=station.branch,
                x=station.x,
                y=station.y,
            )
            for station in stations
        ],
        edges=[EdgeOut(from_id=edge.from_id, to_id=edge.to_id, weight=edge.weight) for edge in path_edges],
    )


@app.get("/api/connectivity", response_model=ConnectivityResponse)
def get_connectivity() -> ConnectivityResponse:
    graph = get_graph()
    is_connected, visited_count, node_count = check_connectivity(graph)
    return ConnectivityResponse(
        is_connected=is_connected,
        visited_count=visited_count,
        node_count=node_count,
    )


@app.get("/api/mst", response_model=MstResponse)
def get_mst() -> MstResponse:
    graph = get_graph()
    mst_edges, total_weight = kruskal_mst(graph)
    return MstResponse(
        total_weight=total_weight,
        node_count=len(graph.stations),
        edges=[EdgeOut(from_id=edge.from_id, to_id=edge.to_id, weight=edge.weight) for edge in mst_edges],
    )

