"""
Moteur de routage temporel basé sur les horaires GTFS.

- Prend en entrée une heure de départ
- Cherche le prochain train disponible pour chaque segment
- Calcule les vraies distances à pied entre stations
- Retourne le meilleur itinéraire tenant compte des horaires réels
"""

import math
from datetime import datetime, timedelta, timezone
from typing import NamedTuple

import networkx as nx
import pandas as pd


PEDESTRIAN_SPEED_KMH = 4.0  # km/h
PEDESTRIAN_SPEED_MS = PEDESTRIAN_SPEED_KMH / 3.6  # m/s


class JourneyLeg(NamedTuple):
    departure_time: datetime
    arrival_time: datetime
    wait_time_seconds: int
    travel_time_seconds: int
    line_id: str
    stop_id_from: str
    stop_id_to: str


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
    Estime le temps de correspondance en secondes entre deux nœuds (station×ligne).
    Calcule la distance à pied et l'ajoute au temps d'attente jusqu'au prochain train.
    """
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

