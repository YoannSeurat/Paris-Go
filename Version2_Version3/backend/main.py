"""
main.py — Serveur FastAPI Paris Go

Modifications par rapport à la version précédente :
  - /api/route/options  : passe graph_data + departure_time → options déjà simulées
  - /api/route          : inchangé en signature, mais reçoit une simulation complète
  - /api/route/refresh  : nouveau — resimule un chemin existant (mise à jour continue)
  - /api/realtime/status: nouveau — état du cache PRIM (hits, misses, source)
"""

import time
START_TIME = time.perf_counter()

import asyncio
import concurrent.futures
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime, timedelta, timezone
import gc
import os
import traceback
from typing import Annotated

import networkx as nx
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

from bootstrap import build_metro_graph, load_initial_dataset, refresh_dataset
import config
from dataset_manager import DatasetManager, DatasetNotReadyError, DatasetSnapshot
from gtfs_service import ensure_cache_dir
from graph_builder import find_line_intersections, get_route_short_name
import prim_cache
from realtime_api import fetch_realtime_departures
from route_service import build_route_options_response, build_route_response, refresh_route
from address_routing_service import compute_address_route, AddressRouteOption
from geocoding_service import geocode, autocomplete, reverse_geocode
from schemas import (
    ConnectivityResponse,
    EdgeOut,
    RealtimeDepartureOut,
    RouteOptionsResponse,
    RouteResponse,
    StationNodeOut,
    TrafficReportOut,
    AddressRouteResponse,
    AddressRouteOptionOut,
    GeocodeResponse,
    AutocompleteResponse,
    SimulatedLegOut,
    WalkLegOut,
    SimulatedJourneySummaryOut,
)
import traffic_service


# ---------------------------------------------------------------------------
# Activation & rafraîchissement des données GTFS
# ---------------------------------------------------------------------------

def _activate_snapshot(target_app: FastAPI, snapshot: DatasetSnapshot) -> DatasetSnapshot | None:
    """Bascule atomiquement la version active et synchronise app.state."""
    manager: DatasetManager = target_app.state.dataset_manager
    previous = manager.activate(snapshot)
    target_app.state.metro_graph = snapshot.metro_graph
    target_app.state.metro_gtfs_last_modified = snapshot.gtfs_last_modified
    target_app.state.graph_data = snapshot.graph_data
    return previous


def run_dataset_refresh(target_app: FastAPI) -> str:
    """
    Exécute un cycle complet de rafraîchissement (vérification GitHub,
    téléchargement isolé, validation, basculement atomique).
    En cas d'échec, l'ancienne version reste active et inchangée.
    """
    manager: DatasetManager = target_app.state.dataset_manager
    if not manager.refresh_lock.acquire(blocking=False):
        print("[REFRESH] Un rafraîchissement est déjà en cours — cycle ignoré.", flush=True)
        return "busy"

    started = time.perf_counter()
    try:
        manager.mark_refresh_started()
        current = manager.get_active_snapshot()
        old_version = current.version if current else "none"

        status, new_snapshot, meta_update = refresh_dataset(current)

        if status == "updated" and new_snapshot is not None:
            _activate_snapshot(target_app, new_snapshot)
            prim_cache.clear()
            traffic_service.clear_cache()
            target_app.state.init_status = "ready"
            target_app.state.init_error = None
            manager.mark_refresh_finished(status="updated", error=None, updated=True)
            gc.collect()
            elapsed = time.perf_counter() - started
            print(
                f"[REFRESH] Bascule réussie : {old_version} -> {new_snapshot.version} "
                f"en {elapsed:.2f}s",
                flush=True,
            )
            return "updated"

        if meta_update and current is not None:
            manager.update_active_bundle_meta(current.version, meta_update)

        manager.mark_refresh_finished(status="up_to_date", error=None, updated=False)
        return "up_to_date"
    except Exception as exc:
        manager.mark_refresh_finished(status="failed", error=str(exc), updated=False)
        print(
            f"[REFRESH] Échec du rafraîchissement ({exc}) — conservation de la version active.",
            flush=True,
        )
        traceback.print_exc()
        return "failed"
    finally:
        manager.refresh_lock.release()


# ---------------------------------------------------------------------------
# Lifespan : initialisation au démarrage + rafraîchissement quotidien
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.init_status = "initializing"
    app.state.init_error = None
    if getattr(app.state, "dataset_manager", None) is None:
        app.state.dataset_manager = DatasetManager(
            refresh_interval_seconds=config.GTFS_REFRESH_INTERVAL_SECONDS,
            refresh_enabled=config.GTFS_REFRESH_ENABLED,
        )

    manager: DatasetManager = app.state.dataset_manager
    stop_event = asyncio.Event()

    # Charger GTFS + graphe + index SQLite en arrière-plan pour qu'Uvicorn
    # ouvre immédiatement le port $PORT (requis par Render).
    def _initialize_backend():
        with manager.refresh_lock:
            try:
                snapshot = load_initial_dataset()
                _activate_snapshot(app, snapshot)
                app.state.init_status = "ready"
                app.state.init_error = None
                manager.mark_refresh_finished(status="ready", error=None, updated=True)
                elapsed = time.perf_counter() - START_TIME
                print(
                    f"[STARTUP] Backend entièrement chargé en {elapsed:.2f}s "
                    f"(version {snapshot.version})",
                    flush=True,
                )
            except Exception as exc:
                app.state.init_status = "error"
                app.state.init_error = str(exc)
                manager.mark_refresh_finished(status="failed", error=str(exc), updated=False)
                print(f"[STARTUP] Erreur lors de l'initialisation : {exc}", flush=True)
                traceback.print_exc()

    loop = asyncio.get_running_loop()
    executor = concurrent.futures.ThreadPoolExecutor(
        max_workers=1,
        thread_name_prefix="gtfs-refresh",
    )
    loop.run_in_executor(executor, _initialize_backend)

    async def _daily_refresh_loop():
        interval = config.GTFS_REFRESH_INTERVAL_SECONDS
        print(
            f"[REFRESH] Tâche de rafraîchissement automatique démarrée "
            f"(intervalle : {interval}s).",
            flush=True,
        )
        while not stop_event.is_set():
            next_run = datetime.now(timezone.utc) + timedelta(seconds=interval)
            manager.set_next_refresh_at(next_run)
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=interval)
                break
            except asyncio.TimeoutError:
                pass

            if stop_event.is_set():
                break

            if getattr(app.state, "init_status", None) == "initializing":
                continue

            await loop.run_in_executor(executor, run_dataset_refresh, app)

        manager.set_next_refresh_at(None)

    refresh_task: asyncio.Task | None = None
    if config.GTFS_REFRESH_ENABLED and config.GTFS_REFRESH_INTERVAL_SECONDS > 0:
        refresh_task = asyncio.create_task(_daily_refresh_loop())

    try:
        yield
    finally:
        stop_event.set()
        if refresh_task is not None:
            refresh_task.cancel()
            try:
                await refresh_task
            except asyncio.CancelledError:
                pass
        executor.shutdown(wait=False)
        prim_cache.clear()
        traffic_service.clear_cache()
        manager.cleanup_retired()
        manager.close_all_connections()


# ---------------------------------------------------------------------------
# Application
# ---------------------------------------------------------------------------

app = FastAPI(
    title="Paris Go",
    lifespan=lifespan,
    docs_url="/docs" if config.ENABLE_API_DOCS else None,
    redoc_url="/redoc" if config.ENABLE_API_DOCS else None,
    openapi_url="/openapi.json" if config.ENABLE_API_DOCS else None,
)

_default_cors_origins = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://192.168.1.95:5173",
    "https://yoannseurat.github.io",
    "https://paris-go.yoannseurat.com",
]
_extra_cors_origins = [
    origin.strip().rstrip("/")
    for origin in os.environ.get("CORS_ORIGINS", "").split(",")
    if origin.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(dict.fromkeys(_default_cors_origins + _extra_cors_origins)),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.state.dataset_manager = DatasetManager(
    refresh_interval_seconds=config.GTFS_REFRESH_INTERVAL_SECONDS,
    refresh_enabled=config.GTFS_REFRESH_ENABLED,
)
app.state.metro_graph = None
app.state.metro_gtfs_last_modified = None
app.state.graph_data = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

@contextmanager
def _acquire_dataset():
    """
    Acquiert de manière atomique et thread-safe la paire cohérente
    (metro_graph, graph_data) active pour la durée de la requête.
    """
    manager: DatasetManager | None = getattr(app.state, "dataset_manager", None)
    if manager is not None and manager.get_active_snapshot() is not None:
        try:
            with manager.acquire() as snapshot:
                yield snapshot
            return
        except DatasetNotReadyError:
            pass

    graph = getattr(app.state, "metro_graph", None)
    if graph is None:
        raise HTTPException(status_code=503, detail="Graphe métro non initialisé")
    yield DatasetSnapshot(
        version="manual",
        metro_graph=graph,
        graph_data=getattr(app.state, "graph_data", None) or {},
        gtfs_last_modified=getattr(app.state, "metro_gtfs_last_modified", None),
        source="manual",
        cleanup_on_retire=False,
    )


def _ensure_graph():
    manager: DatasetManager | None = getattr(app.state, "dataset_manager", None)
    active = manager.get_active_snapshot() if manager is not None else None
    graph = active.metro_graph if active is not None else getattr(app.state, "metro_graph", None)
    if graph is None:
        raise HTTPException(status_code=503, detail="Graphe métro non initialisé")
    return graph


def _parse_departure_time(departure_time: str | None) -> datetime:
    if departure_time:
        try:
            return datetime.fromisoformat(departure_time.replace("Z", "+00:00"))
        except (ValueError, AttributeError):
            raise HTTPException(
                status_code=400,
                detail="Format departure_time invalide (ISO 8601 attendu, ex: 2026-06-23T10:30:00Z)",
            )
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Endpoints existants (inchangés en signature)
# ---------------------------------------------------------------------------

@app.get("/")
@app.get("/health")
def health_check():
    manager: DatasetManager | None = getattr(app.state, "dataset_manager", None)
    dataset_status = manager.get_status() if manager is not None else None
    graph_ready = (
        (manager is not None and manager.get_active_snapshot() is not None)
        or getattr(app.state, "metro_graph", None) is not None
    )
    return {
        "status": getattr(app.state, "init_status", "initializing"),
        "graph_ready": graph_ready,
        "error": getattr(app.state, "init_error", None),
        "dataset": dataset_status,
    }


@app.get(
    "/api/data/status",
    summary="État du jeu de données GTFS actif et du rafraîchissement automatique",
)
def get_dataset_status() -> dict:
    manager: DatasetManager | None = getattr(app.state, "dataset_manager", None)
    if manager is None:
        return {"active_version": None}
    return manager.get_status()


@app.get(
    "/api/stations",
    responses={503: {"description": "Graphe métro non initialisé"}},
)
def list_stations() -> list[StationNodeOut]:
    with _acquire_dataset() as dataset:
        graph = dataset.metro_graph
        return [
            StationNodeOut(
                node_id=node_id,
                station_name=data["station_name"],
                line_name=data["line_name"],
                route_id=data["route_id"],
                stop_id=data["stop_id"],
                lat=data.get("lat"),
                lon=data.get("lon"),
                wheelchair_boarding=data.get("wheelchair_boarding", 0),
            )
            for node_id, data in graph.nodes(data=True)
        ]


@app.get(
    "/api/connectivity",
    responses={503: {"description": "Graphe métro non initialisé"}},
)
def get_connectivity() -> ConnectivityResponse:
    with _acquire_dataset() as dataset:
        graph = dataset.metro_graph
        is_conn = nx.is_weakly_connected(graph) if graph.is_directed() else nx.is_connected(graph)

        # Calculer le nombre réel de lignes et de stations uniques
        lines = {data.get("line_name") for _, data in graph.nodes(data=True) if data.get("line_name")}
        stations = {data.get("physical_station") for _, data in graph.nodes(data=True) if data.get("physical_station")}
        conn_comps = nx.number_weakly_connected_components(graph) if graph.is_directed() else nx.number_connected_components(graph)

        return ConnectivityResponse(
            is_connected=is_conn,
            node_count=graph.number_of_nodes(),
            edge_count=graph.number_of_edges(),
            line_count=len(lines),
            station_count=len(stations),
            connected_components=conn_comps,
        )


@app.get(
    "/api/edges",
    responses={503: {"description": "Graphe métro non initialisé"}},
)
def list_edges() -> list[EdgeOut]:
    with _acquire_dataset() as dataset:
        graph = dataset.metro_graph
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
    return [RealtimeDepartureOut(**d) for d in departures]


@app.get(
    "/api/traffic/reports",
    responses={503: {"description": "Graphe métro non initialisé"}},
)
def get_traffic_reports() -> list[TrafficReportOut]:
    with _acquire_dataset() as dataset:
        if not dataset.graph_data:
            raise HTTPException(status_code=503, detail="Données GTFS non chargées")
        reports = traffic_service.get_traffic_reports(dataset.graph_data)
        return [TrafficReportOut(**r) for r in reports]


# ---------------------------------------------------------------------------
# Endpoints de calcul d'itinéraire
# ---------------------------------------------------------------------------

@app.get(
    "/api/route/options",
    responses={503: {"description": "Graphe métro non initialisé"}},
    summary="Retourne jusqu'à N itinéraires, chacun déjà simulé avec horaires réels",
)
def get_route_options(
    source: Annotated[str, Query(description="Nom de la station de départ")],
    target: Annotated[str, Query(description="Nom de la station d'arrivée")],
    max_options: Annotated[int, Query(ge=1, le=10, description="Nombre maximal de trajets")] = 5,
    departure_time: Annotated[
        str | None,
        Query(description="Heure de départ ISO 8601 (défaut : maintenant)"),
    ] = None,
) -> RouteOptionsResponse:
    """
    Objectif 1 : chaque option est déjà simulée avant son affichage.
    Chaque option contient l'heure réelle de départ/arrivée, les attentes,
    les correspondances et la source des données (PRIM/GTFS/STATIC).
    """
    departure_dt = _parse_departure_time(departure_time)
    with _acquire_dataset() as dataset:
        return build_route_options_response(
            dataset.metro_graph,
            source,
            target,
            max_options=max_options,
            graph_data=dataset.graph_data,
            departure_time=departure_dt,
        )


@app.get(
    "/api/route",
    responses={
        400: {"description": "Format departure_time invalide ou index invalide"},
        503: {"description": "Graphe métro non initialisé"},
    },
    summary="Retourne le détail complet d'un itinéraire sélectionné",
)
def get_route(
    source: Annotated[str, Query(description="Nom de la station de départ")],
    target: Annotated[str, Query(description="Nom de la station d'arrivée")],
    option_index: Annotated[int, Query(ge=0, description="Indice du trajet sélectionné")] = 0,
    departure_time: Annotated[
        str | None,
        Query(description="Heure de départ ISO 8601 (défaut : maintenant)"),
    ] = None,
) -> RouteResponse:
    """
    Objectif 2 : détail complet du trajet sélectionné.
    Contient pour chaque segment : heure départ/arrivée, attente, direction,
    stations intermédiaires, données temps réel PRIM.
    Ne refait PAS Dijkstra — utilise l'index option_index.
    """
    departure_dt = _parse_departure_time(departure_time)
    with _acquire_dataset() as dataset:
        return build_route_response(
            dataset.metro_graph,
            source,
            target,
            option_index=option_index,
            graph_data=dataset.graph_data,
            departure_time=departure_dt,
        )


@app.get(
    "/api/route/refresh",
    responses={
        400: {"description": "Format departure_time invalide ou index invalide"},
        503: {"description": "Graphe métro non initialisé"},
    },
    summary="Mise à jour continue d'un itinéraire affiché",
)
def refresh_route_endpoint(
    source: Annotated[str, Query(description="Nom de la station de départ")],
    target: Annotated[str, Query(description="Nom de la station d'arrivée")],
    option_index: Annotated[int, Query(ge=0, description="Indice du trajet à rafraîchir")] = 0,
    departure_time: Annotated[
        str | None,
        Query(description="Heure de départ ISO 8601 (défaut : maintenant)"),
    ] = None,
) -> RouteResponse:
    """
    Objectif 3 : mise à jour automatique toutes les 20-30 secondes.

    Resimule le trajet existant avec les données PRIM les plus récentes.
    Ne refait PAS Dijkstra.
    Le cache PRIM (TTL 30s) garantit qu'un appel immédiatement après le
    précédent n'entraîne pas de nouvel appel réseau vers PRIM.
    Le frontend doit appeler cet endpoint en polling (ex: setInterval 30s).
    """
    departure_dt = _parse_departure_time(departure_time)
    with _acquire_dataset() as dataset:
        return refresh_route(
            dataset.metro_graph,
            source,
            target,
            option_index=option_index,
            graph_data=dataset.graph_data,
            departure_time=departure_dt,
        )


# ---------------------------------------------------------------------------
# Endpoint de statut du cache PRIM (objectif 4 & 5 : fallback + monitoring)
# ---------------------------------------------------------------------------

@app.get(
    "/api/realtime/status",
    summary="État du cache PRIM et statistiques d'utilisation",
)
def get_realtime_status() -> dict:
    """
    Retourne les statistiques du cache PRIM.
    Utile pour le monitoring et pour que le frontend sache afficher
    un avertissement si les données temps réel ne sont pas disponibles.

    Exemple de réponse :
    {
        "cache_stats": {"hits": 12, "misses": 3, "errors": 0},
        "cache_ttl_seconds": 30
    }
    """
    return {
        "cache_stats": prim_cache.get_stats(),
        "cache_ttl_seconds": prim_cache.CACHE_TTL_SECONDS,
    }


# ---------------------------------------------------------------------------
# Point d'entrée script (debug local)
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Géocodage
# ---------------------------------------------------------------------------

@app.get(
    "/api/geocode",
    summary="Géocode une adresse en coordonnées lat/lon",
)
def geocode_address(
    address: Annotated[str, Query(description="Adresse à géocoder")],
) -> GeocodeResponse:
    """
    Transforme une adresse textuelle en coordonnées géographiques.
    Utilise l'API Adresse du gouvernement français + Nominatim en fallback.
    """
    result = geocode(address)
    if result is None:
        raise HTTPException(status_code=404, detail=f"Adresse introuvable : {address}")
    return GeocodeResponse(
        address=address,
        label=result.label,
        lat=result.lat,
        lon=result.lon,
        city=result.city,
        postcode=result.postcode,
    )


@app.get(
    "/api/geocode/autocomplete",
    summary="Suggestions d'adresses pour l'autocomplétion",
)
def autocomplete_address(
    q: Annotated[str, Query(description="Texte recherché pour l'autocomplétion")],
    limit: Annotated[int, Query(ge=1, le=15, description="Nombre maximum de suggestions")] = 5,
) -> list[AutocompleteResponse]:
    """
    Retourne des suggestions d'adresses à partir d'un texte de recherche.
    Utilise l'API Adresse gouv.fr (BAN) avec un fallback Nominatim.
    """
    results = autocomplete(q, limit=limit)
    return [
        AutocompleteResponse(
            label=r.label,
            lat=r.lat,
            lon=r.lon,
            city=r.city,
            postcode=r.postcode,
        )
        for r in results
    ]


@app.get(
    "/api/geocode/reverse",
    summary="Géocodage inverse (coords -> adresse)",
)
def reverse_geocode_endpoint(
    lat: float = Query(..., description="Latitude"),
    lon: float = Query(..., description="Longitude"),
) -> GeocodeResponse:
    """
    Traduit des coordonnées GPS en adresse postale.
    """
    result = reverse_geocode(lat, lon)
    if result is None:
        raise HTTPException(status_code=404, detail="Adresse introuvable pour ces coordonnées")
    return GeocodeResponse(
        address=f"{lat},{lon}",
        label=result.label,
        lat=result.lat,
        lon=result.lon,
        city=result.city,
        postcode=result.postcode,
    )




# ---------------------------------------------------------------------------
# Itinéraire depuis/vers une adresse libre
# ---------------------------------------------------------------------------

def _serialize_address_option(opt: AddressRouteOption) -> AddressRouteOptionOut:
    """Convertit un AddressRouteOption en schéma Pydantic."""
    from walking_service import WalkLeg

    def walk_to_out(w: WalkLeg | None) -> WalkLegOut | None:
        if w is None:
            return None
        return WalkLegOut(
            from_label=w.from_label,
            to_label=w.to_label,
            from_lat=w.from_lat, from_lon=w.from_lon,
            to_lat=w.to_lat,     to_lon=w.to_lon,
            distance_m=w.distance_m,
            duration_seconds=w.duration_seconds,
            geometry=w.geometry,
            source=w.source,
        )

    # Sérialiser les legs du journey (déjà enrichis des legs de marche)
    legs_out: list[SimulatedLegOut] = []
    if opt.journey:
        for leg in opt.journey.legs:
            legs_out.append(SimulatedLegOut(
                line_id=leg.line_id,
                line_name=leg.line_name,
                stop_id_from=leg.stop_id_from,
                stop_id_to=leg.stop_id_to,
                station_from=leg.station_from,
                station_to=leg.station_to,
                edge_type=leg.edge_type,
                direction=leg.direction,
                departure_time=leg.departure_time.isoformat(),
                arrival_time=leg.arrival_time.isoformat(),
                wait_seconds=leg.wait_seconds,
                travel_seconds=leg.travel_seconds,
                intermediate_stations=leg.intermediate_stations,
                realtime_departures=[
                    RealtimeDepartureOut(
                        line=d.get("line", ""),
                        destination=d.get("destination", ""),
                        expected=d.get("expected", ""),
                        aimed=d.get("aimed", ""),
                        source=d.get("source", "STATIC"),
                    )
                    for d in leg.realtime_departures
                ],
                realtime_source=leg.realtime_source,
            ))

    return AddressRouteOptionOut(
        option_index=opt.option_index,
        total_seconds=opt.total_seconds,
        walk_to_seconds=opt.walk_to_seconds,
        metro_seconds=opt.metro_seconds,
        walk_from_seconds=opt.walk_from_seconds,
        is_walk_only=opt.is_walk_only,
        origin_label=opt.origin.label,
        origin_lat=opt.origin.lat,
        origin_lon=opt.origin.lon,
        destination_label=opt.destination.label,
        destination_lat=opt.destination.lat,
        destination_lon=opt.destination.lon,
        departure_time=opt.departure_time.isoformat(),
        arrival_time=opt.arrival_time.isoformat(),
        walk_to_first=walk_to_out(opt.walk_to_first),
        legs=legs_out,
        walk_from_last=walk_to_out(opt.walk_from_last),
        distance_walk_m=opt.distance_walk_m,
        distance_km=opt.distance_km,
        co2e_g=opt.co2e_g,
        realtime_source=opt.realtime_source,
    )


@app.get(
    "/api/route/address",
    responses={
        400: {"description": "Format departure_time invalide"},
        404: {"description": "Adresse introuvable ou aucun itinéraire trouvé"},
        503: {"description": "Graphe métro non initialisé"},
    },
    summary="Calcule un itinéraire depuis/vers des adresses libres",
)
def get_route_from_address(
    origin: Annotated[str, Query(description="Adresse de départ (ex: 15 rue de Rivoli Paris)")],
    destination: Annotated[str, Query(description="Adresse d'arrivée")],
    max_options: Annotated[int, Query(ge=1, le=5)] = 5,
    departure_time: Annotated[
        str | None,
        Query(description="Heure de départ ISO 8601 (défaut : maintenant)"),
    ] = None,
) -> AddressRouteResponse:
    """
    Calcule les meilleures options d'itinéraire entre deux adresses.

    Pour chaque option :
      - Géocode les adresses
      - Trouve les stations de métro proches
      - Calcule le trajet à pied vers/depuis les stations
      - Applique Dijkstra + simulation temporelle PRIM/GTFS
      - Ajoute une option 100% à pied si la distance le permet
    """
    dep_dt = _parse_departure_time(departure_time)

    with _acquire_dataset() as dataset:
        options = compute_address_route(
            origin_address=origin,
            destination_address=destination,
            departure_time=dep_dt,
            graph=dataset.metro_graph,
            graph_data=dataset.graph_data or {},
            max_options=max_options,
        )

    if not options:
        raise HTTPException(
            status_code=404,
            detail="Aucun itinéraire trouvé. Vérifiez les adresses ou élargissez le rayon de recherche.",
        )

    return AddressRouteResponse(
        origin_address=origin,
        destination_address=destination,
        options=[_serialize_address_option(o) for o in options],
    )


if __name__ == "__main__":
    print("=== Chargement du réseau métro ===\n")

    ensure_cache_dir()
    metro_graph, _, _ = build_metro_graph()

    print(f"\n[GRAPHE] {metro_graph.number_of_nodes()} nœuds | {metro_graph.number_of_edges()} arêtes")
    is_conn = nx.is_weakly_connected(metro_graph) if metro_graph.is_directed() else nx.is_connected(metro_graph)
    print(f"[GRAPHE] Connecté : {is_conn}")