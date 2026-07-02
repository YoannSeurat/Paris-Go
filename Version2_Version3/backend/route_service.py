"""
route_service.py

Couche service entre les endpoints FastAPI et le moteur de simulation.

Responsabilités :
  - Orchestrer la recherche de chemins (graph_builder) et la simulation (JourneySimulator)
  - Construire les réponses Pydantic pour l'API
  - NE PAS faire d'appels PRIM directs (c'est prim_cache.py)
  - NE PAS contenir de logique de simulation (c'est journey_simulator.py)

Fonctions supprimées par rapport à l'ancienne version :
  - apply_realtime_adjustments  → absorbée par JourneySimulator
  - compute_realtime_route      → absorbée par JourneySimulator
  - _apply_temporal_constraints → absorbée par JourneySimulator
  - extract_path_segments       → absorbée par JourneySimulator
"""

from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from graph_builder import (
    format_path,
    shortest_path_by_name,
    shortest_path_options_by_name,
)
from journey_simulator import JourneySimulator, SimulatedJourney
from schemas import (
    RealtimeDepartureOut,
    RouteOptionOut,
    RouteOptionsResponse,
    RouteResponse,
    RouteStepOut,
    SimulatedJourneySummaryOut,
    SimulatedLegOut,
)
from temporal_routing import (
    METRO_CO2E_G_PER_PASSENGER_KM,
    compute_route_distance_km,
)


# ---------------------------------------------------------------------------
# Helpers internes
# ---------------------------------------------------------------------------

def _compute_impact(graph, path: list[str]) -> tuple[float, float]:
    """Distance en km et CO2e en grammes."""
    distance_km = compute_route_distance_km(graph, path)
    co2e_g = round(distance_km * METRO_CO2E_G_PER_PASSENGER_KM, 1)
    return distance_km, co2e_g


def _serialize_path(graph, path: list[str]) -> list[RouteStepOut]:
    """Sérialise un chemin brut en étapes formatées (compatibilité frontend)."""
    steps = format_path(graph, path)
    return [RouteStepOut(**step) for step in steps]


def _summary_from_journey(journey: SimulatedJourney) -> SimulatedJourneySummaryOut:
    """Construit le résumé d'une SimulatedJourney pour l'affichage en liste."""
    return SimulatedJourneySummaryOut(
        departure_time=journey.departure_time.isoformat(),
        arrival_time=journey.arrival_time.isoformat(),
        total_seconds=journey.total_seconds,
        total_wait_seconds=journey.total_wait_seconds,
        total_travel_seconds=journey.total_travel_seconds,
        total_transfer_seconds=journey.total_transfer_seconds,
        realtime_source=journey.realtime_source,
        is_fallback=journey.is_fallback,
    )


def _legs_from_journey(journey: SimulatedJourney) -> list[SimulatedLegOut]:
    """Convertit les SimulatedLeg en SimulatedLegOut Pydantic."""
    result = []
    for leg in journey.legs:
        result.append(
            SimulatedLegOut(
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
            )
        )
    return result


def _get_options(graph, source: str, target: str, max_options: int) -> list[tuple[int, list[str]]]:
    """Récupère les options de chemin ou lève une HTTPException."""
    options = shortest_path_options_by_name(graph, source, target, max_options=max_options)
    if options:
        return options

    result = shortest_path_by_name(graph, source, target)
    if result is None:
        raise HTTPException(status_code=404, detail="Aucun chemin trouvé")
    return [result]


# ---------------------------------------------------------------------------
# Fonctions publiques appelées par main.py
# ---------------------------------------------------------------------------

def make_gtfs_fallback(graph_data: dict, current_time: datetime):
    def gtfs_fallback(stop_id: str, route_id: str) -> list[dict]:
        try:
            trips_df = graph_data.get("trips")
            stop_times_df = graph_data.get("stop_times")
            if trips_df is None or stop_times_df is None or trips_df.empty or stop_times_df.empty:
                return []

            route_trips = trips_df[trips_df["route_id"] == route_id]
            if route_trips.empty:
                return []

            trip_ids = set(route_trips["trip_id"])
            stop_times = stop_times_df[
                (stop_times_df["trip_id"].isin(trip_ids)) &
                (stop_times_df["stop_id"] == stop_id)
            ].copy()
            if stop_times.empty:
                return []

            stop_times = stop_times.merge(
                route_trips[["trip_id", "service_id", "trip_headsign"]],
                on="trip_id",
                how="left"
            )

            from temporal_routing import get_active_service_ids, _parse_gtfs_time_to_seconds

            paris_tz = ZoneInfo("Europe/Paris")
            nonlocal current_time
            if current_time.tzinfo is None:
                current_time = current_time.replace(tzinfo=timezone.utc)

            current_time_paris = current_time.astimezone(paris_tz)

            departures = []
            for offset in [0, 1]:
                service_date = current_time_paris.date() + timedelta(days=offset)
                active_services = get_active_service_ids(graph_data, service_date)
                day_stops = stop_times[stop_times["service_id"].isin(active_services)]
                for row in day_stops.itertuples():
                    dep_seconds = _parse_gtfs_time_to_seconds(row.departure_time)
                    if dep_seconds is None:
                        continue
                    dep_dt = datetime.combine(service_date, datetime.min.time(), tzinfo=paris_tz) + timedelta(seconds=dep_seconds)
                    if dep_dt >= current_time_paris:
                        departures.append({
                            "line": route_id,
                            "destination": str(getattr(row, "trip_headsign", "") or ""),
                            "expected": dep_dt.isoformat(),
                            "aimed": dep_dt.isoformat(),
                            "dep_dt": dep_dt
                        })

            departures.sort(key=lambda d: d["dep_dt"])
            return [
                {
                    "line": d["line"],
                    "destination": d["destination"],
                    "expected": d["expected"],
                    "aimed": d["aimed"]
                }
                for d in departures[:5]
            ]
        except Exception as e:
            print(f"[GTFS FALLBACK] Error for stop={stop_id}, route={route_id}: {e}")
            return []

    return gtfs_fallback

def build_route_options_response(
    graph,
    source: str,
    target: str,
    max_options: int = 5,
    graph_data: dict | None = None,
    departure_time: datetime | None = None,
) -> RouteOptionsResponse:
    """
    Construit la réponse /api/route/options.

    Objectif 1 du prompt : chaque option est DÉJÀ simulée avant son affichage.
    Chaque RouteOptionOut contient la durée réelle, les horaires, la source.

    Si graph_data et departure_time sont fournis → simulation complète.
    Sinon → durée statique uniquement (fallback de sécurité).
    """
    if departure_time is None:
        departure_time = datetime.now(timezone.utc)

    options = _get_options(graph, source, target, max_options)

    fallback = make_gtfs_fallback(graph_data, departure_time) if graph_data else None
    simulator = JourneySimulator(graph, graph_data or {}, gtfs_fallback=fallback) if graph_data else None

    route_options = []
    for index, (duration_static, path) in enumerate(options):
        distance_km, co2e_g = _compute_impact(graph, path)

        if simulator is not None:
            # Simulation complète : heure réelle, attentes, correspondances
            journey = simulator.simulate(
                path,
                departure_time,
                source_name=source,
                target_name=target,
            )
            duration_realtime = journey.total_seconds
            simulation_summary = _summary_from_journey(journey)
            realtime_source = journey.realtime_source
        else:
            # Fallback statique
            duration_realtime = duration_static
            simulation_summary = None
            realtime_source = "STATIC"

        route_options.append(
            RouteOptionOut(
                option_index=index,
                duration_static=duration_static,
                duration_realtime=duration_realtime,
                distance_km=distance_km,
                co2e_g=co2e_g,
                simulation=simulation_summary,
                path=_serialize_path(graph, path),
                realtime_source=realtime_source,
            )
        )
    
    # Sort options by best travel time (duration_realtime)
    route_options.sort(key=lambda x: x.duration_realtime)

    return RouteOptionsResponse(
        source=source,
        target=target,
        options=route_options,
    )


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
    Construit la réponse /api/route (détail d'un itinéraire sélectionné).

    Ne refait PAS Dijkstra : récupère le chemin à l'index demandé parmi
    les options disponibles, puis simule uniquement ce chemin.

    Objectif 2 du prompt : détail complet avec heure départ/arrivée,
    attentes, correspondances, direction, stations intermédiaires.
    """
    if departure_time is None:
        departure_time = datetime.now(timezone.utc)

    options = _get_options(graph, source, target, max_options)

    if option_index < 0 or option_index >= len(options):
        raise HTTPException(status_code=400, detail="Index de trajet invalide")

    duration_static, path = options[option_index]
    distance_km, co2e_g = _compute_impact(graph, path)

    if graph_data:
        fallback = make_gtfs_fallback(graph_data, departure_time)
        simulator = JourneySimulator(graph, graph_data, gtfs_fallback=fallback)

        journey = simulator.simulate(
            path,
            departure_time,
            source_name=source,
            target_name=target,
        )
        duration_realtime = journey.total_seconds
        simulation_summary = _summary_from_journey(journey)
        legs_out = _legs_from_journey(journey)
        realtime_source = journey.realtime_source

        # Compatibilité ancien frontend : extraire les départs temps réel
        realtime_departures = []
        for leg in journey.legs:
            for dep in leg.realtime_departures:
                realtime_departures.append(
                    RealtimeDepartureOut(
                        line=dep.get("line", ""),
                        destination=dep.get("destination", ""),
                        expected=dep.get("expected", ""),
                        aimed=dep.get("aimed", ""),
                    )
                )
    else:
        # Fallback statique
        duration_realtime = duration_static
        simulation_summary = None
        legs_out = []
        realtime_source = "STATIC"
        realtime_departures = []

    return RouteResponse(
        source=source,
        target=target,
        duration_static=duration_static,
        duration_realtime=duration_realtime,
        distance_km=distance_km,
        co2e_g=co2e_g,
        simulation=simulation_summary,
        legs=legs_out,
        path=_serialize_path(graph, path),
        realtime_departures=realtime_departures,
        realtime_source=realtime_source,
    )


def refresh_route(
    graph,
    source: str,
    target: str,
    option_index: int = 0,
    max_options: int = 5,
    graph_data: dict | None = None,
    departure_time: datetime | None = None,
) -> RouteResponse:
    """
    Objectif 3 du prompt : mise à jour continue d'un itinéraire déjà affiché.

    Identique à build_route_response mais appelé par /api/route/refresh.
    Ne refait pas Dijkstra — resimule uniquement le chemin existant avec
    les données PRIM les plus récentes (le cache prim_cache expire en 30s,
    donc chaque appel après expiration déclenchera un nouvel appel PRIM).
    """
    return build_route_response(
        graph,
        source,
        target,
        option_index=option_index,
        max_options=max_options,
        graph_data=graph_data,
        departure_time=departure_time or datetime.now(timezone.utc),
    )
    