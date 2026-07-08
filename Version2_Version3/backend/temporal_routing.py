"""
Moteur de routage temporel basé sur les horaires GTFS.

- Prend en entrée une heure de départ
- Cherche le prochain train disponible pour chaque segment
- Calcule les vraies distances à pied entre stations
- Retourne le meilleur itinéraire tenant compte des horaires réels
"""

import heapq
import math
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from typing import NamedTuple

import networkx as nx
import pandas as pd

from graph_builder import find_nodes_by_station_name


PEDESTRIAN_SPEED_KMH = 4.0  # km/h
PEDESTRIAN_SPEED_MS = PEDESTRIAN_SPEED_KMH / 3.6  # m/s
METRO_CO2E_G_PER_PASSENGER_KM = 3.8
RER_CO2E_G_PER_PASSENGER_KM = 5.5


class JourneyLeg(NamedTuple):
    departure_time: datetime
    arrival_time: datetime
    wait_time_seconds: int
    travel_time_seconds: int
    line_id: str
    stop_id_from: str
    stop_id_to: str
    edge_type: str = "travel"
    realtime_departures: list = None


def haversine_distance(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """
    Calcule la distance en mètres entre deux points (lat, lon) en utilisant la formule de Haversine.
    """
    R = 6371000  # rayon de la Terre en mètres
    lat1_rad = math.radians(lat1)
    lat2_rad = math.radians(lat2)
    delta_lat = math.radians(lat2 - lat1)
    delta_lon = math.radians(lon2 - lon1)

    a = math.sin(delta_lat / 2) ** 2 + math.cos(lat1_rad) * math.cos(lat2_rad) * math.sin(delta_lon / 2) ** 2
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return R * c


def estimate_transfer_time(
    graph: nx.Graph,
    from_node_id: str,
    to_node_id: str,
) -> int:
    """
    Retourne le temps de correspondance en secondes entre deux nœuds (station×ligne).
    Utilise le poids de l'arête (qui contient le vrai min_transfer_time ou le fallback estimé).
    """
    if graph.has_edge(from_node_id, to_node_id):
        return int(graph[from_node_id][to_node_id].get("weight", 120))

    from_data = graph.nodes[from_node_id]
    to_data = graph.nodes[to_node_id]

    # Distance à pied en mètres
    distance_m = haversine_distance(
        from_data["lat"],
        from_data["lon"],
        to_data["lat"],
        to_data["lon"],
    )

    # Temps à pied en secondes
    walking_time_sec = int(distance_m / PEDESTRIAN_SPEED_MS) if distance_m > 0 else 0

    # Temps minimum : marche + attente minimale (supposer 30s pour trouver son chemin)
    return walking_time_sec + 30


def compute_route_distance_km(graph: nx.Graph, path: list[str]) -> float:
    """Estime la distance totale du trajet en km en ne comptant que les segments métro."""
    total_distance_m = 0.0

    for current_node_id, next_node_id in zip(path[:-1], path[1:]):
        edge_data = graph[current_node_id][next_node_id]
        if edge_data.get("edge_type", "travel") != "travel":
            continue

        current_node = graph.nodes[current_node_id]
        next_node = graph.nodes[next_node_id]
        current_lat = current_node.get("lat")
        current_lon = current_node.get("lon")
        next_lat = next_node.get("lat")
        next_lon = next_node.get("lon")

        if None in (current_lat, current_lon, next_lat, next_lon):
            continue

        total_distance_m += haversine_distance(float(current_lat), float(current_lon), float(next_lat), float(next_lon))

    return round(total_distance_m / 1000.0, 3)


def compute_route_co2e_g(graph: nx.Graph, path: list[str]) -> float:
    """
    Calcule les émissions de CO2e totales en grammes pour les segments de transport ferré,
    en différenciant les émissions Métro (3.8g) et RER (5.5g) par km par voyageur.
    """
    from config import RER_SHORT_NAMES
    total_co2e_g = 0.0

    for current_node_id, next_node_id in zip(path[:-1], path[1:]):
        edge_data = graph[current_node_id][next_node_id]
        if edge_data.get("edge_type", "travel") != "travel":
            continue

        current_node = graph.nodes[current_node_id]
        next_node = graph.nodes[next_node_id]
        current_lat = current_node.get("lat")
        current_lon = current_node.get("lon")
        next_lat = next_node.get("lat")
        next_lon = next_node.get("lon")

        if None in (current_lat, current_lon, next_lat, next_lon):
            continue

        dist_m = haversine_distance(float(current_lat), float(current_lon), float(next_lat), float(next_lon))
        dist_km = dist_m / 1000.0

        # Identifier si c'est RER ou Métro
        line_name = edge_data.get("line_name")
        if not line_name:
            line_name = current_node.get("line_name")

        if line_name in RER_SHORT_NAMES:
            rate = RER_CO2E_G_PER_PASSENGER_KM
        else:
            rate = METRO_CO2E_G_PER_PASSENGER_KM

        total_co2e_g += dist_km * rate

    return round(total_co2e_g, 1)


def get_next_departures_for_segment(
    stop_times_df: pd.DataFrame,
    trips_df: pd.DataFrame,
    from_stop_id: str,
    to_stop_id: str,
    route_id: str,
    from_time: datetime,
    limit: int = 5,
) -> list[dict]:
    """
    Trouve les prochains trains qui passent par from_stop_id puis to_stop_id sur une route donnée.

    Retourne une liste de dicts avec keys:
      - trip_id
      - departure_time (datetime UTC)
      - arrival_time (datetime UTC)
      - travel_seconds
    """
    # Filtrer les trips pour cette route
    route_trips = trips_df[trips_df["route_id"] == route_id]
    if route_trips.empty:
        return []

    trip_ids = route_trips["trip_id"].tolist()

    # Trouver les stop_times pour from_stop -> to_stop sur ces trips
    relevant_stops = stop_times_df[
        (stop_times_df["trip_id"].isin(trip_ids))
        & (stop_times_df["stop_id"].isin([from_stop_id, to_stop_id]))
    ].copy()

    if relevant_stops.empty:
        return []

    departures = []

    for trip_id in trip_ids:
        trip_stops = relevant_stops[relevant_stops["trip_id"] == trip_id].copy()
        if len(trip_stops) < 2:
            continue

        # Trouver les arrêts dans l'ordre
        from_row = trip_stops[trip_stops["stop_id"] == from_stop_id]
        to_row = trip_stops[trip_stops["stop_id"] == to_stop_id]

        if from_row.empty or to_row.empty:
            continue

        from_stop = from_row.iloc[0]
        to_stop = to_row.iloc[0]

        # Parser les heures (format HH:MM:SS, peut dépasser 24h)
        try:
            dep_h, dep_m, dep_s = map(int, str(from_stop["departure_time"]).split(":"))
            arr_h, arr_m, arr_s = map(int, str(to_stop["arrival_time"]).split(":"))

            # Supposer que le voyage démarre à partir de la date du from_time
            base_date = from_time.date()

            # Calculer l'heure absolue de départ
            dep_seconds_today = dep_h * 3600 + dep_m * 60 + dep_s
            departure_dt = datetime.combine(base_date, datetime.min.time(), tzinfo=timezone.utc)
            departure_dt += timedelta(seconds=dep_seconds_today)

            # Si le départ est avant l'heure de recherche, essayer demain
            if departure_dt < from_time:
                departure_dt += timedelta(days=1)

            # Calculer l'heure d'arrivée
            arr_seconds_today = arr_h * 3600 + arr_m * 60 + arr_s
            arrival_dt = departure_dt.replace(hour=0, minute=0, second=0, microsecond=0)
            arrival_dt += timedelta(seconds=arr_seconds_today)

            # Si l'arrivée est avant le départ, ajouter un jour (voyage qui passe minuit)
            if arrival_dt <= departure_dt:
                arrival_dt += timedelta(days=1)

            travel_seconds = int((arrival_dt - departure_dt).total_seconds())

            departures.append({
                "trip_id": trip_id,
                "departure_time": departure_dt,
                "arrival_time": arrival_dt,
                "travel_seconds": travel_seconds,
            })

        except (ValueError, KeyError):
            continue

    # Trier par heure de départ et garder les N premiers
    departures.sort(key=lambda x: x["departure_time"])
    return departures[:limit]


def find_next_departure(
    stop_times_df: pd.DataFrame,
    stop_id: str,
    trip_id: str,
    departure_time_utc: datetime,
) -> dict | None:
    """
    Trouve le prochain départ après departure_time_utc pour un arrêt/trip donné.

    Retourne {
        "departure_time": datetime,
        "arrival_time": datetime,
        "travel_seconds": int,
    } ou None si pas de départ trouvé.
    """
    # Filtrer les stop_times pour l'arrêt
    stop_times = stop_times_df[
        (stop_times_df["stop_id"] == stop_id) & (stop_times_df["trip_id"] == trip_id)
    ]

    if stop_times.empty:
        return None

    row = stop_times.iloc[0]

    # Parser les heures GTFS (HH:MM:SS)
    try:
        hour, minute, second = map(int, row["departure_time"].split(":"))
        dep_seconds = hour * 3600 + minute * 60 + second

        # Pour aujourd'hui (supposer la même date que departure_time)
        date_part = departure_time_utc.date()
        departure = datetime.combine(date_part, datetime.min.time()).replace(tzinfo=timezone.utc)
        departure += timedelta(seconds=dep_seconds)

        # Si avant l'heure de départ, essayer le lendemain
        if departure < departure_time_utc:
            departure += timedelta(days=1)

        # Pareil pour l'arrivée
        hour_arr, minute_arr, second_arr = map(int, row["arrival_time"].split(":"))
        arr_seconds = hour_arr * 3600 + minute_arr * 60 + second_arr

        arrival = departure.replace(hour=0, minute=0, second=0, microsecond=0)
        arrival += timedelta(seconds=arr_seconds)

        if arrival < departure:
            arrival += timedelta(days=1)

        travel_seconds = int((arrival - departure).total_seconds())

        return {
            "departure_time": departure,
            "arrival_time": arrival,
            "travel_seconds": max(travel_seconds, 0),
        }

    except Exception as exc:
        print(f"[TEMPORAL] Erreur parsing horaire : {exc}")
        return None


def temporal_shortest_path(
    graph: nx.Graph,
    stop_times_df: pd.DataFrame,
    trips_df: pd.DataFrame,
    source_node_id: str,
    target_node_id: str,
    departure_time_utc: datetime,
    max_legs: int = 10,
) -> tuple[int, list[str], list[JourneyLeg]] | None:
    """
    Recherche le plus court trajet entre deux nœuds en tenant compte des horaires.

    Retourne (durée_totale_sec, chemin_node_ids, détails_trajets) ou None.

    Utilise une variante temporelle de Dijkstra:
    - Pour chaque nœud, on considère le coût = délai jusqu'à la gare + temps d'attente jusqu'au prochain train
    - Les arêtes de correspondance ont un coût = temps de marche
    - On limite à max_legs pour éviter les boucles infinies
    """
    # Simplification : utiliser NetworkX mais avec les poids statiques pour commencer,
    # puis affiner avec les horaires
    try:
        path = nx.shortest_path(graph, source_node_id, target_node_id, weight="weight")
    except nx.NetworkXNoPath:
        return None

    # Calculer les durées en tenant compte des horaires réels
    legs: list[JourneyLeg] = []
    current_time = departure_time_utc
    total_seconds = 0

    for i in range(len(path) - 1):
        from_node = path[i]
        to_node = path[i + 1]
        edge_data = graph[from_node][to_node]
        edge_type = edge_data.get("edge_type", "travel")

        if edge_type == "transfer":
            # Correspondance à pied
            transfer_seconds = estimate_transfer_time(graph, from_node, to_node)
            current_time += timedelta(seconds=transfer_seconds)
            total_seconds += transfer_seconds
        else:
            # Segment de trajet
            from_data = graph.nodes[from_node]
            to_data = graph.nodes[to_node]
            route_id = from_data["route_id"]

            # Chercher le prochain train disponible
            departures = get_next_departures_for_segment(
                stop_times_df,
                trips_df,
                from_data["stop_id"],
                to_data["stop_id"],
                route_id,
                current_time,
                limit=1,
            )

            if departures:
                dep = departures[0]
                wait_seconds = int((dep["departure_time"] - current_time).total_seconds())
                travel_seconds = dep["travel_seconds"]
                arrival_time = dep["arrival_time"]

                legs.append(
                    JourneyLeg(
                        departure_time=dep["departure_time"],
                        arrival_time=arrival_time,
                        wait_time_seconds=wait_seconds,
                        travel_time_seconds=travel_seconds,
                        line_id=route_id,
                        stop_id_from=from_data["stop_id"],
                        stop_id_to=to_data["stop_id"],
                    )
                )

                current_time = arrival_time
                total_seconds += wait_seconds + travel_seconds
            else:
                # Fallback : utiliser le poids statique
                static_weight = edge_data.get("weight", 0)
                total_seconds += static_weight
                current_time += timedelta(seconds=static_weight)

    return int(total_seconds), path, legs


def _parse_gtfs_time_to_seconds(value: object) -> int | None:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None

    try:
        hour, minute, second = map(int, str(value).split(":"))
    except ValueError:
        return None

    return hour * 3600 + minute * 60 + second


def _service_datetime(service_date: date, seconds: int) -> datetime:
    return datetime.combine(service_date, time.min, tzinfo=timezone.utc) + timedelta(seconds=seconds)


def _weekday_column(service_date: date) -> str:
    return ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"][service_date.weekday()]


def get_active_service_ids(graph_data: dict, service_date: date) -> set[str]:
    cache_key = f"_active_services_{service_date.strftime('%Y%m%d')}"
    if cache_key in graph_data:
        return graph_data[cache_key]

    trips_df = graph_data.get("trips")
    if trips_df is None or trips_df.empty or "service_id" not in trips_df.columns:
        return set()

    base_service_ids = set(trips_df["service_id"].dropna().astype(str).unique())
    active_service_ids = set(base_service_ids)

    calendar_df = graph_data.get("calendar")
    if calendar_df is not None and not calendar_df.empty:
        ymd = int(service_date.strftime("%Y%m%d"))
        weekday_column = _weekday_column(service_date)
        calendar_filtered = calendar_df.copy()
        calendar_filtered["service_id"] = calendar_filtered["service_id"].astype(str)
        calendar_filtered = calendar_filtered[
            (calendar_filtered["start_date"].astype(int) <= ymd)
            & (calendar_filtered["end_date"].astype(int) >= ymd)
            & (calendar_filtered[weekday_column].astype(int) == 1)
        ]
        active_service_ids = set(calendar_filtered["service_id"].astype(str).unique())

    calendar_dates_df = graph_data.get("calendar_dates")
    if calendar_dates_df is not None and not calendar_dates_df.empty:
        ymd = int(service_date.strftime("%Y%m%d"))
        calendar_dates_filtered = calendar_dates_df.copy()
        calendar_dates_filtered["service_id"] = calendar_dates_filtered["service_id"].astype(str)
        calendar_dates_filtered = calendar_dates_filtered[calendar_dates_filtered["date"].astype(int) == ymd]
        added = set(calendar_dates_filtered[calendar_dates_filtered["exception_type"].astype(int) == 1]["service_id"].astype(str))
        removed = set(calendar_dates_filtered[calendar_dates_filtered["exception_type"].astype(int) == 2]["service_id"].astype(str))
        if active_service_ids:
            active_service_ids |= added
            active_service_ids -= removed
        else:
            active_service_ids = (base_service_ids | added) - removed

    result = active_service_ids or base_service_ids
    graph_data[cache_key] = result
    return result


def _build_segment_schedule_index(graph_data: dict) -> dict[tuple[str, str, str], list[dict]]:
    cached_index = graph_data.get("_segment_schedule_index")
    if cached_index is not None:
        return cached_index

    trips_df = graph_data.get("trips")
    stop_times_df = graph_data.get("stop_times")
    if trips_df is None or stop_times_df is None or trips_df.empty or stop_times_df.empty:
        graph_data["_segment_schedule_index"] = {}
        return graph_data["_segment_schedule_index"]

    trip_meta = trips_df[["trip_id", "route_id", "service_id"]].copy()
    if "direction_id" in trips_df.columns:
        trip_meta["direction_id"] = trips_df["direction_id"]
    else:
        trip_meta["direction_id"] = 0
    # trip_headsign = vrai terminus GTFS de CE trip precis. Fiable car
    # specifique au trip reellement trouve, contrairement a la destination
    # pre-agregee par arete (ambigue sur le tronc commun des lignes a
    # embranchement comme la 7, 13, 3B, 7B).
    if "trip_headsign" in trips_df.columns:
        trip_meta["trip_headsign"] = trips_df["trip_headsign"].fillna("").astype(str)
    else:
        trip_meta["trip_headsign"] = ""

    schedule = stop_times_df.copy()
    schedule = schedule.merge(trip_meta, on="trip_id", how="left")
    schedule = schedule.sort_values(["trip_id", "stop_sequence"]).copy()
    schedule["next_stop_id"] = schedule.groupby("trip_id")["stop_id"].shift(-1)
    schedule["next_departure_time"] = schedule.groupby("trip_id")["departure_time"].shift(-1)
    schedule["next_arrival_time"] = schedule.groupby("trip_id")["arrival_time"].shift(-1)

    schedule = schedule[
        schedule["next_stop_id"].notna()
        & schedule["route_id"].notna()
        & schedule["service_id"].notna()
    ].copy()

    schedule["departure_seconds"] = schedule["departure_time"].apply(_parse_gtfs_time_to_seconds)
    schedule["arrival_seconds"] = schedule["next_arrival_time"].apply(_parse_gtfs_time_to_seconds)
    schedule = schedule[
        schedule["departure_seconds"].notna()
        & schedule["arrival_seconds"].notna()
    ].copy()

    schedule["departure_seconds"] = schedule["departure_seconds"].astype(int)
    schedule["arrival_seconds"] = schedule["arrival_seconds"].astype(int)
    schedule["route_id"] = schedule["route_id"].astype(str)
    schedule["service_id"] = schedule["service_id"].astype(str)
    schedule["stop_id"] = schedule["stop_id"].astype(str)
    schedule["next_stop_id"] = schedule["next_stop_id"].astype(str)

    index: dict[tuple[str, str, str], list[dict]] = defaultdict(list)
    for row in schedule.itertuples(index=False):
        key = (row.stop_id, row.next_stop_id, row.route_id)
        index[key].append(
            {
                "trip_id": str(row.trip_id),
                "service_id": str(row.service_id),
                "direction_id": int(getattr(row, "direction_id", 0) or 0),
                "trip_headsign": str(getattr(row, "trip_headsign", "") or ""),
                "departure_seconds": int(row.departure_seconds),
                "arrival_seconds": int(row.arrival_seconds),
                "travel_seconds": int(row.arrival_seconds - row.departure_seconds),
            }
        )

    for key in index:
        index[key].sort(key=lambda item: (item["departure_seconds"], item["arrival_seconds"], item["trip_id"]))

    graph_data["_segment_schedule_index"] = dict(index)

    # Index complementaire : pour chaque trip_id, l'ensemble des stop_id
    # qu'il dessert. Sert a departager deux branches qui partagent le meme
    # (u, v, route_id, direction_id) sur un tronc commun : on ne garde que
    # les trips qui desservent bien la station finale reellement empruntee
    # par le voyageur sur cette ligne.
    trip_stops_index: dict[str, set] = defaultdict(set)
    for row in stop_times_df[["trip_id", "stop_id"]].itertuples(index=False):
        trip_stops_index[str(row.trip_id)].add(str(row.stop_id))
    graph_data["_trip_stops_index"] = dict(trip_stops_index)

    return graph_data["_segment_schedule_index"]


def _get_trip_stops_index(graph_data: dict) -> dict[str, set]:
    """Construit (si besoin) et retourne l'index trip_id -> {stop_id desservis}."""
    cached = graph_data.get("_trip_stops_index")
    if cached is not None:
        return cached
    # Force la construction (effet de bord de _build_segment_schedule_index)
    _build_segment_schedule_index(graph_data)
    return graph_data.get("_trip_stops_index", {})


def _find_next_scheduled_leg_impl(
    graph_data: dict,
    from_stop_id: str,
    to_stop_id: str,
    route_id: str,
    current_time: datetime,
    direction_id: int | None = None,   # NOUVEAU
    via_stop_id: str | None = None,    # NOUVEAU : derniere station du segment reellement emprunte
) -> dict | None:
    schedule_index = _build_segment_schedule_index(graph_data)
    candidates = schedule_index.get((str(from_stop_id), str(to_stop_id), str(route_id)), [])
    if not candidates:
        print(f"[DEBUG SCHED] cle absente de l'index: ({from_stop_id!r}, {to_stop_id!r}, {route_id!r}) | index_size={len(schedule_index)}")
        return None

    n_before_dir = len(candidates)
    # Filtrer par direction si connue — c'est ici qu'on élimine les trains
    # qui vont vers Mairie d'Ivry quand on veut Villejuif
    if direction_id is not None:
        candidates = [c for c in candidates if c["direction_id"] == direction_id]
    if not candidates:
        print(f"[DEBUG SCHED] direction_id={direction_id} a tout elimine ({n_before_dir} candidats avant)")
        return None

    n_before_via = len(candidates)
    # Filtrer par la station finale reellement empruntee sur cette ligne.
    # Indispensable sur le tronc commun d'une ligne a embranchement : deux
    # branches differentes peuvent partager le meme (from_stop_id,
    # to_stop_id, route_id, direction_id), et seul le fait de savoir que le
    # trip dessert bien via_stop_id plus loin permet de determiner la bonne
    # branche (et donc le bon terminus/trip_headsign).
    if via_stop_id is not None:
        trip_stops_index = _get_trip_stops_index(graph_data)
        via_filtered = [
            c for c in candidates
            if str(via_stop_id) in trip_stops_index.get(c["trip_id"], set())
        ]
        print(f"[DEBUG SCHED] via_stop_id={via_stop_id!r} : {len(via_filtered)}/{n_before_via} candidats desservent cette station")
        if via_filtered:
            candidates = via_filtered
        # Si aucun trip ne dessert via_stop_id (donnees GTFS incompletes ou
        # incoherentes), on garde les candidats non filtres plutot que de
        # renvoyer aucun resultat — mieux vaut un terminus potentiellement
        # imprecis qu'aucun horaire du tout.

    search_dates = [current_time.date() + timedelta(days=offset) for offset in range(0, 4)]
    for service_date in search_dates:
        candidate_choice = _select_leg_for_service_date(graph_data, candidates, service_date, current_time)
        if candidate_choice is not None:
            return candidate_choice
    print(f"[DEBUG SCHED] aucun service actif trouve sur {len(search_dates)} jours pour {len(candidates)} candidats restants")
    return None


def _select_leg_for_service_date(
    graph_data: dict,
    candidates: list[dict],
    service_date: date,
    current_time: datetime,
) -> dict | None:
    # Service dates in the past relative to current_time can't contain future departures
    if service_date < current_time.date():
        return None

    active_service_ids = get_active_service_ids(graph_data, service_date)

    # Convert current_time to seconds since midnight of service_date in UTC
    service_midnight = datetime.combine(service_date, datetime.min.time(), tzinfo=timezone.utc)
    current_seconds = int((current_time - service_midnight).total_seconds())

    # Binary search to find the first candidate with departure_seconds >= current_seconds
    low = 0
    high = len(candidates)
    while low < high:
        mid = (low + high) // 2
        if candidates[mid]["departure_seconds"] < current_seconds:
            low = mid + 1
        else:
            high = mid

    for i in range(low, len(candidates)):
        candidate = candidates[i]
        if active_service_ids and candidate["service_id"] not in active_service_ids:
            continue

        departure_dt = service_midnight + timedelta(seconds=candidate["departure_seconds"])
        if departure_dt < current_time:
            continue

        arrival_dt = service_midnight + timedelta(seconds=candidate["arrival_seconds"])
        if arrival_dt < departure_dt:
            arrival_dt += timedelta(days=1)

        return {
            "trip_id": candidate["trip_id"],
            "service_id": candidate["service_id"],
            "direction_id": candidate["direction_id"],
            "trip_headsign": candidate.get("trip_headsign", ""),
            "departure_time": departure_dt,
            "arrival_time": arrival_dt,
            "wait_time_seconds": int((departure_dt - current_time).total_seconds()),
            "travel_time_seconds": int((arrival_dt - departure_dt).total_seconds()),
        }

    return None

def _find_next_scheduled_departures_impl(
    graph_data: dict,
    from_stop_id: str,
    to_stop_id: str,
    route_id: str,
    current_time: datetime,
    direction_id: int | None = None,
    limit: int = 5,
) -> list[dict]:

    schedule_index = _build_segment_schedule_index(graph_data)

    candidates = schedule_index.get(
        (str(from_stop_id), str(to_stop_id), str(route_id)),
        [],
    )

    if not candidates:
        return []

    if direction_id is not None:
        candidates = [
            c for c in candidates
            if c["direction_id"] == direction_id
        ]

    if not candidates:
        return []

    departures = []

    search_dates = [
        current_time.date() + timedelta(days=i)
        for i in range(4)
    ]

    for service_date in search_dates:

        current = current_time

        while len(departures) < limit:

            leg = _select_leg_for_service_date(
                graph_data,
                candidates,
                service_date,
                current,
            )

            if leg is None:
                break

            departures.append(leg)

            current = leg["departure_time"] + timedelta(seconds=1)

        if len(departures) >= limit:
            break

    return departures


def _find_next_scheduled_leg(
    graph_data: dict,
    from_stop_id: str,
    to_stop_id: str,
    route_id: str,
    current_time: datetime,
) -> dict | None:
    return _find_next_scheduled_leg_impl(graph_data, from_stop_id, to_stop_id, route_id, current_time)


def _reconstruct_temporal_path(
    current_node: str,
    departure_time: datetime,
    previous_nodes: dict[str, str | None],
    previous_legs: dict[str, JourneyLeg | None],
) -> tuple[int, list[str], list[JourneyLeg]]:
    path_nodes: list[str] = []
    legs: list[JourneyLeg] = []
    node_cursor: str | None = current_node

    while node_cursor is not None:
        path_nodes.append(node_cursor)
        leg = previous_legs.get(node_cursor)
        if leg is not None:
            legs.append(leg)
        node_cursor = previous_nodes.get(node_cursor)

    path_nodes.reverse()
    legs.reverse()
    total_seconds = int((legs[-1].arrival_time - departure_time).total_seconds()) if legs else 0
    return total_seconds, path_nodes, legs


def _search_temporal_path_from_source(
    graph: nx.Graph,
    graph_data: dict,
    source_node: str,
    target_nodes: set[str],
    departure_time: datetime,
) -> tuple[int, list[str], list[JourneyLeg]] | None:
    arrival_times: dict[str, datetime] = {source_node: departure_time}
    previous_nodes: dict[str, str | None] = {source_node: None}
    previous_legs: dict[str, JourneyLeg | None] = {source_node: None}
    frontier: list[tuple[datetime, str]] = [(departure_time, source_node)]

    while frontier:
        current_time, current_node = heapq.heappop(frontier)
        if current_time != arrival_times.get(current_node):
            continue

        if current_node in target_nodes:
            return _reconstruct_temporal_path(current_node, departure_time, previous_nodes, previous_legs)

        for neighbor in graph.successors(current_node):
            arrival_time, leg = _build_temporal_transition(graph, graph_data, current_node, neighbor, current_time)

            if arrival_time >= arrival_times.get(neighbor, datetime.max.replace(tzinfo=timezone.utc)):
                continue

            arrival_times[neighbor] = arrival_time
            previous_nodes[neighbor] = current_node
            previous_legs[neighbor] = leg
            heapq.heappush(frontier, (arrival_time, neighbor))

    return None


def _build_temporal_transition(
    graph: nx.Graph,
    graph_data: dict,
    current_node: str,
    neighbor: str,
    current_time: datetime,
) -> tuple[datetime, JourneyLeg]:
    edge_data = graph[current_node][neighbor]
    edge_type = edge_data.get("edge_type", "travel")

    if edge_type == "transfer":
        travel_seconds = int(edge_data.get("weight", 0) or 0)
        arrival_time = current_time + timedelta(seconds=travel_seconds)
        leg = JourneyLeg(
            departure_time=current_time,
            arrival_time=arrival_time,
            wait_time_seconds=0,
            travel_time_seconds=travel_seconds,
            line_id=str(graph.nodes[current_node].get("route_id", "")),
            stop_id_from=str(graph.nodes[current_node].get("stop_id", "")),
            stop_id_to=str(graph.nodes[neighbor].get("stop_id", "")),
            edge_type="transfer",
        )
        return arrival_time, leg

    from_data = graph.nodes[current_node]
    to_data = graph.nodes[neighbor]
    route_id = str(edge_data.get("route_id") or from_data.get("route_id") or "")

    # DiGraph : l'arc current_node→neighbor porte directement le bon direction_id.
    # Plus besoin de la clé orientée direction_id_{current_node}_{neighbor}.
    direction_id_filter = edge_data.get("direction_id")
    if direction_id_filter is not None:
        direction_id_filter = int(direction_id_filter)

    scheduled_leg = _find_next_scheduled_leg_impl(
        graph_data,
        str(from_data.get("stop_id", "")),
        str(to_data.get("stop_id", "")),
        route_id,
        current_time,
        direction_id=direction_id_filter,
    )

    if scheduled_leg is None:
        static_weight = int(edge_data.get("weight", 0) or 0)
        arrival_time = current_time + timedelta(seconds=static_weight)
        leg = JourneyLeg(
            departure_time=current_time,
            arrival_time=arrival_time,
            wait_time_seconds=0,
            travel_time_seconds=static_weight,
            line_id=route_id,
            stop_id_from=str(from_data.get("stop_id", "")),
            stop_id_to=str(to_data.get("stop_id", "")),
            edge_type="walk",
        )
        return arrival_time, leg

    arrival_time = scheduled_leg["arrival_time"]
    leg = JourneyLeg(
        departure_time=scheduled_leg["departure_time"],
        arrival_time=arrival_time,
        wait_time_seconds=scheduled_leg["wait_time_seconds"],
        travel_time_seconds=scheduled_leg["travel_time_seconds"],
        line_id=route_id,
        stop_id_from=str(from_data.get("stop_id", "")),
        stop_id_to=str(to_data.get("stop_id", "")),
        edge_type="travel",
    )
    return arrival_time, leg

def evaluate_temporal_path(
    graph: nx.Graph,
    graph_data: dict,
    path: list[str],
    departure_time: datetime,
) -> tuple[int, list[JourneyLeg]]:
    """
    Évalue un chemin déjà connu en tenant compte des horaires GTFS.

    Contrairement à temporal_shortest_path_by_name(), cette fonction NE
    RECHERCHE PAS un itinéraire — elle suit simplement le chemin fourni.

    Regroupement des arêtes par segment de ligne :
    Un trajet de 6 stations sur la ligne 1 est représenté comme UN SEUL
    JourneyLeg (pas 6 legs individuels). Cela correspond à la réalité :
    on monte dans un train et on ne change pas de rame entre deux stations.

    La logique est :
      1. Identifier les "segments" : séquences d'arêtes travel consécutives
         sur la même route_id, séparées par des arêtes transfer.
      2. Pour chaque segment, chercher le prochain train disponible sur le
         premier tronçon (stop_from → stop_to_suivant), puis appliquer les
         temps de trajet successifs de chaque arête pour calculer l'arrivée
         finale du segment.
      3. Les arêtes transfer restent des legs individuels (marche à pied).
    """
    legs: list[JourneyLeg] = []
    current_time = departure_time

    # --- Découper le chemin en segments homogènes (travel par route / transfer) ---
    # Un segment est une liste de (current_node, next_node, edge_data)
    segments: list[list[tuple[str, str, dict]]] = []
    current_segment: list[tuple[str, str, dict]] = []
    current_route: str | None = None

    for current_node, next_node in zip(path[:-1], path[1:]):
        edge_data = graph[current_node][next_node]
        edge_type = edge_data.get("edge_type", "travel")
        route_id = str(edge_data.get("route_id") or graph.nodes[current_node].get("route_id") or "")

        if edge_type == "transfer":
            # Fermer le segment travel en cours s'il y en a un
            if current_segment:
                segments.append(current_segment)
                current_segment = []
                current_route = None
            # Le transfer est un segment solo
            segments.append([(current_node, next_node, edge_data)])
        else:
            # Même ligne → prolonger le segment courant
            if current_route is None or current_route == route_id:
                current_segment.append((current_node, next_node, edge_data))
                current_route = route_id
            else:
                # Changement de ligne sans transfer explicite (cas rare)
                segments.append(current_segment)
                current_segment = [(current_node, next_node, edge_data)]
                current_route = route_id

    if current_segment:
        segments.append(current_segment)

    # --- Traiter chaque segment ---
    for segment in segments:
        first_node, second_node, first_edge = segment[0]
        edge_type = first_edge.get("edge_type", "travel")

        if edge_type == "transfer":
            # Leg de correspondance : durée fixe stockée dans l'arête
            transfer_seconds = int(first_edge.get("weight", 120))
            arrival_time = current_time + timedelta(seconds=transfer_seconds)
            legs.append(
                JourneyLeg(
                    departure_time=current_time,
                    arrival_time=arrival_time,
                    wait_time_seconds=0,
                    travel_time_seconds=transfer_seconds,
                    line_id=str(graph.nodes[first_node].get("route_id", "")),
                    stop_id_from=str(graph.nodes[first_node].get("stop_id", "")),
                    stop_id_to=str(graph.nodes[second_node].get("stop_id", "")),
                    edge_type="transfer",
                )
            )
            current_time = arrival_time
            continue

        # Segment travel : regrouper toutes les arêtes en un seul leg
        route_id = str(first_edge.get("route_id") or graph.nodes[first_node].get("route_id") or "")
        stop_id_from = str(graph.nodes[first_node].get("stop_id", ""))
        last_node = segment[-1][1]  # nœud d'arrivée finale du segment
        stop_id_to = str(graph.nodes[last_node].get("stop_id", ""))

        # Temps de trajet total du segment = somme des poids des aretes
        static_travel_seconds = sum(int(e.get("weight", 0)) for _, _, e in segment)

        # DiGraph : l'arc first_node→second_node porte directement le bon direction_id.
        # Plus besoin de la clé orientée direction_id_{first_node}_{second_node}.
        direction_id_filter = first_edge.get("direction_id")
        if direction_id_filter is not None:
            direction_id_filter = int(direction_id_filter)

        # Chercher le premier train disponible dans le bon sens
        scheduled = _find_next_scheduled_leg_impl(
            graph_data,
            stop_id_from,
            str(graph.nodes[second_node].get("stop_id", "")),
            route_id,
            current_time,
            direction_id=direction_id_filter,
        )

        if scheduled is None:
            # Fallback statique : pas d'horaire trouvé, on utilise les poids
            wait_seconds = 0
            travel_seconds = static_travel_seconds
            departure_dt = current_time
            arrival_dt = current_time + timedelta(seconds=travel_seconds)
            used_edge_type = "walk"
        else:
            # Le train part à scheduled["departure_time"]
            # Le temps d'attente est calculé depuis l'arrivée au quai
            wait_seconds = scheduled["wait_time_seconds"]
            departure_dt = scheduled["departure_time"]

            # Temps réel = somme des poids statiques des arêtes du segment
            # (on dispose du temps du premier tronçon via scheduled, mais pour
            # les tronçons suivants on utilise les poids statiques du graphe
            # qui sont déjà une moyenne sur tous les trips — c'est la meilleure
            # approximation sans charger le GTFS complet pour chaque segment)
            travel_seconds = static_travel_seconds
            arrival_dt = departure_dt + timedelta(seconds=travel_seconds)
            used_edge_type = "travel"

        legs.append(
            JourneyLeg(
                departure_time=departure_dt,
                arrival_time=arrival_dt,
                wait_time_seconds=wait_seconds,
                travel_time_seconds=travel_seconds,
                line_id=route_id,
                stop_id_from=stop_id_from,
                stop_id_to=stop_id_to,
                edge_type=used_edge_type,
            )
        )
        current_time = arrival_dt

    duration = int((current_time - departure_time).total_seconds())
    return duration, legs

def temporal_shortest_path_by_name(
    graph: nx.Graph,
    graph_data: dict,
    source_name: str,
    target_name: str,
    departure_time: datetime,
) -> tuple[int, list[str], list[JourneyLeg]] | None:
    source_nodes = find_nodes_by_station_name(graph, source_name)
    target_nodes = set(find_nodes_by_station_name(graph, target_name))
    if not source_nodes or not target_nodes:
        return None

    best_result: tuple[int, list[str], list[JourneyLeg]] | None = None

    for source_node in source_nodes:
        candidate_result = _search_temporal_path_from_source(
            graph,
            graph_data,
            source_node,
            target_nodes,
            departure_time,
        )
        if candidate_result is None:
            continue

        if best_result is None or candidate_result[0] < best_result[0]:
            best_result = candidate_result

    return best_result


def warmup_schedule_index(graph_data: dict) -> None:
    """
    Pré-construit l'index des horaires GTFS au démarrage du serveur.

    Appeler cette fonction dans le lifespan de l'application pour éviter
    toute latence lors du premier appel à une route avec correspondances.
    """
    import time as _time
    print("[STARTUP] Pré-construction de l'index des horaires GTFS...")
    t0 = _time.perf_counter()
    index = _build_segment_schedule_index(graph_data)
    elapsed = _time.perf_counter() - t0
    n_segments = len(index)
    print(f"[STARTUP] Index horaires prêt : {n_segments} segments en {elapsed:.1f}s")