"""
address_routing_service.py

Orchestrateur du calcul d'itinéraire depuis/vers des adresses libres.

Flux :
  1. Géocoder origin et destination
  2. Trouver les stations proches de chaque point
  3. Pour chaque combinaison station_départ × station_arrivée :
       a. Calcul trajet à pied origin → station_départ
       b. Dijkstra station_départ → station_arrivée
       c. Calcul trajet à pied station_arrivée → destination
       d. Simulation temporelle du trajet complet
  4. Si les points sont assez proches → ajouter une option 100% à pied
  5. Trier les options par durée totale
"""

from datetime import datetime, timezone, timedelta

import networkx as nx

from geocoding_service import geocode, GeocodedAddress
from graph_builder import shortest_path_options_by_name, find_nodes_by_station_name
from journey_simulator import JourneySimulator, SimulatedJourney, SimulatedLeg
from walking_service import (
    WalkLeg,
    compute_walk_leg,
    find_nearby_stations,
    is_walkable,
    NearbyStation,
    WALK_ONLY_MAX_KM,
    walk_duration_seconds,
    haversine_m,
)
from prim_cache import SOURCE_STATIC, SOURCE_GTFS, SOURCE_PRIM, SOURCE_MIXED
from temporal_routing import (
    compute_route_distance_km,
    compute_route_co2e_g,
)


# ---------------------------------------------------------------------------
# Constantes
# ---------------------------------------------------------------------------

MAX_NEARBY_STATIONS   = 2    # stations candidates de chaque côté
MAX_METRO_OPTIONS     = 3    # options Dijkstra par paire de stations
MAX_TOTAL_OPTIONS     = 5    # options retournées à l'utilisateur
NEARBY_RADIUS_KM      = 1.2  # rayon de recherche des stations proches


# ---------------------------------------------------------------------------
# Types de sortie
# ---------------------------------------------------------------------------

class AddressRouteOption:
    """Un itinéraire complet : marche + métro + marche."""

    def __init__(
        self,
        option_index: int,
        origin: GeocodedAddress,
        destination: GeocodedAddress,
        walk_to_first: WalkLeg | None,
        journey: SimulatedJourney | None,
        walk_from_last: WalkLeg | None,
        is_walk_only: bool = False,
    ):
        self.option_index   = option_index
        self.origin         = origin
        self.destination    = destination
        self.walk_to_first  = walk_to_first
        self.journey        = journey
        self.walk_from_last = walk_from_last
        self.is_walk_only   = is_walk_only

        # Calcul des totaux
        walk_in  = walk_to_first.duration_seconds  if walk_to_first  else 0
        walk_out = walk_from_last.duration_seconds if walk_from_last else 0
        metro    = journey.total_seconds           if journey        else 0

        self.total_seconds        = walk_in + metro + walk_out
        self.walk_to_seconds      = walk_in
        self.metro_seconds        = metro
        self.walk_from_seconds    = walk_out
        self.distance_walk_m      = (
            (walk_to_first.distance_m  if walk_to_first  else 0) +
            (walk_from_last.distance_m if walk_from_last else 0)
        )
        self.realtime_source      = journey.realtime_source if journey else SOURCE_STATIC

        self.distance_km          = 0.0
        self.co2e_g               = 0.0

        # Heure de départ et d'arrivée finales
        if journey:
            self.departure_time = journey.departure_time - timedelta(seconds=walk_in)
            self.arrival_time   = journey.arrival_time   + timedelta(seconds=walk_out)
        else:
            self.departure_time = datetime.now(timezone.utc)
            self.arrival_time   = self.departure_time + timedelta(seconds=self.total_seconds)


# ---------------------------------------------------------------------------
# Construction des legs de marche en SimulatedLeg
# ---------------------------------------------------------------------------

def _walk_leg_to_simulated(
    walk: WalkLeg,
    departure_time: datetime,
) -> SimulatedLeg:
    """Convertit un WalkLeg en SimulatedLeg compatible avec JourneySimulator."""
    arrival_time = departure_time + timedelta(seconds=walk.duration_seconds)
    return SimulatedLeg(
        line_id="",
        line_name="",
        stop_id_from="",
        stop_id_to="",
        station_from=walk.from_label,
        station_to=walk.to_label,
        edge_type="walk",
        direction="",
        departure_time=departure_time,
        arrival_time=arrival_time,
        wait_seconds=0,
        travel_seconds=walk.duration_seconds,
        intermediate_stations=[],
        realtime_departures=[],
        realtime_source=SOURCE_STATIC,
    )


# ---------------------------------------------------------------------------
# Orchestrateur principal
# ---------------------------------------------------------------------------

def compute_address_route(
    origin_address: str,
    destination_address: str,
    departure_time: datetime,
    graph: nx.Graph,
    graph_data: dict,
    max_options: int = MAX_TOTAL_OPTIONS,
    use_osrm: bool = True,
) -> list[AddressRouteOption]:
    """
    Calcule les meilleures options d'itinéraire entre deux adresses libres.

    Retourne une liste d'AddressRouteOption triée par durée totale croissante.
    Retourne une liste vide si le géocodage échoue pour l'une des deux adresses.
    """
    if departure_time.tzinfo is None:
        departure_time = departure_time.replace(tzinfo=timezone.utc)

    # --- 1. Résolution de l'origine (station ou adresse) ---
    origin_nodes = find_nodes_by_station_name(graph, origin_address)
    if origin_nodes:
        node_data = graph.nodes[origin_nodes[0]]
        origin = GeocodedAddress(
            label=node_data["station_name"],
            lat=node_data.get("lat", 0.0),
            lon=node_data.get("lon", 0.0),
            score=1.0,
            city="Paris",
            postcode="",
        )
        stations_near_origin = [
            NearbyStation(
                node_id=origin_nodes[0],
                station_name=node_data["station_name"],
                lat=node_data.get("lat", 0.0),
                lon=node_data.get("lon", 0.0),
                distance_m=0.0,
                walk_leg=WalkLeg(
                    from_label=node_data["station_name"],
                    to_label=node_data["station_name"],
                    from_lat=node_data.get("lat", 0.0),
                    from_lon=node_data.get("lon", 0.0),
                    to_lat=node_data.get("lat", 0.0),
                    to_lon=node_data.get("lon", 0.0),
                    distance_m=0.0,
                    duration_seconds=0,
                    geometry=[],
                    source="haversine",
                )
            )
        ]
    else:
        origin = geocode(origin_address)
        if origin is None:
            print(f"[ADDRESS ROUTING] Impossible de géocoder l'adresse de départ : '{origin_address}'")
            return []
        stations_near_origin = find_nearby_stations(
            origin.lat, origin.lon, graph,
            max_results=MAX_NEARBY_STATIONS,
            radius_km=NEARBY_RADIUS_KM,
            use_osrm=use_osrm,
        )

    # --- 2. Résolution de la destination (station ou adresse) ---
    dest_nodes = find_nodes_by_station_name(graph, destination_address)
    if dest_nodes:
        node_data = graph.nodes[dest_nodes[0]]
        destination = GeocodedAddress(
            label=node_data["station_name"],
            lat=node_data.get("lat", 0.0),
            lon=node_data.get("lon", 0.0),
            score=1.0,
            city="Paris",
            postcode="",
        )
        stations_near_dest = [
            NearbyStation(
                node_id=dest_nodes[0],
                station_name=node_data["station_name"],
                lat=node_data.get("lat", 0.0),
                lon=node_data.get("lon", 0.0),
                distance_m=0.0,
                walk_leg=WalkLeg(
                    from_label=node_data["station_name"],
                    to_label=node_data["station_name"],
                    from_lat=node_data.get("lat", 0.0),
                    from_lon=node_data.get("lon", 0.0),
                    to_lat=node_data.get("lat", 0.0),
                    to_lon=node_data.get("lon", 0.0),
                    distance_m=0.0,
                    duration_seconds=0,
                    geometry=[],
                    source="haversine",
                )
            )
        ]
    else:
        destination = geocode(destination_address)
        if destination is None:
            print(f"[ADDRESS ROUTING] Impossible de géocoder l'adresse d'arrivée : '{destination_address}'")
            return []
        stations_near_dest = find_nearby_stations(
            destination.lat, destination.lon, graph,
            max_results=MAX_NEARBY_STATIONS,
            radius_km=NEARBY_RADIUS_KM,
            use_osrm=use_osrm,
        )

    print(f"[ADDRESS ROUTING] {origin.label} ({origin.lat:.4f},{origin.lon:.4f})"
          f" → {destination.label} ({destination.lat:.4f},{destination.lon:.4f})")

    options: list[AddressRouteOption] = []
    simulator = JourneySimulator(graph, graph_data)

    # --- 3. Option 100% à pied si assez proche ---
    if is_walkable(origin.lat, origin.lon, destination.lat, destination.lon):
        walk_only = compute_walk_leg(
            origin.lat, origin.lon,
            destination.lat, destination.lon,
            from_label=origin.label,
            to_label=destination.label,
            use_osrm=use_osrm,
        )
        opt_walk = AddressRouteOption(
            option_index=0,
            origin=origin,
            destination=destination,
            walk_to_first=walk_only,
            journey=None,
            walk_from_last=None,
            is_walk_only=True,
        )
        opt_walk.distance_km = round(walk_only.distance_m / 1000.0, 2)
        opt_walk.co2e_g = 0.0
        options.append(opt_walk)
        print(f"[ADDRESS ROUTING] Option à pied : {walk_only.duration_seconds // 60} min, {walk_only.distance_m:.0f} m")

    if not stations_near_origin:
        print("[ADDRESS ROUTING] Aucune station dans le rayon de l'origine")
        return options

    if not stations_near_dest:
        print("[ADDRESS ROUTING] Aucune station dans le rayon de la destination")
        return options

    print(f"[ADDRESS ROUTING] {len(stations_near_origin)} stations proches de l'origine, "
          f"{len(stations_near_dest)} de la destination")

    # --- 4. Pour chaque paire (station_départ × station_arrivée) ---
    seen_paths: set[tuple] = set()  # éviter les doublons

    for src_station in stations_near_origin:
        for dst_station in stations_near_dest:

            # Ignorer si même station physique
            if src_station.station_name == dst_station.station_name:
                continue

            # Dijkstra entre les deux stations
            try:
                metro_options = shortest_path_options_by_name(
                    graph,
                    src_station.station_name,
                    dst_station.station_name,
                    max_options=MAX_METRO_OPTIONS,
                )
            except Exception as exc:
                print(f"[ADDRESS ROUTING] Dijkstra échoué {src_station.station_name}"
                      f" → {dst_station.station_name} : {exc}")
                continue

            if not metro_options:
                continue

            for _, path in metro_options:
                path_key = tuple(path)
                if path_key in seen_paths:
                    continue
                seen_paths.add(path_key)

                # Obtenir les coordonnées exactes des quais de métro de départ et d'arrivée pour ce trajet spécifique
                start_node_data = graph.nodes[path[0]]
                end_node_data = graph.nodes[path[-1]]

                start_lat = start_node_data.get("lat", src_station.lat)
                start_lon = start_node_data.get("lon", src_station.lon)
                end_lat = end_node_data.get("lat", dst_station.lat)
                end_lon = end_node_data.get("lon", dst_station.lon)

                # Ajuster géométriquement le segment de marche de départ (sans nouvel appel HTTP lent)
                walk_in = src_station.walk_leg
                if start_node_data.get("station_name") == src_station.station_name:
                    diff_in = 0.0
                else:
                    diff_in = haversine_m(src_station.lat, src_station.lon, start_lat, start_lon)
                walk_in_dist = walk_in.distance_m + diff_in
                walk_in_dur = walk_duration_seconds(walk_in_dist) if walk_in_dist > 0.0 else 0
                
                walk_in_geom = list(walk_in.geometry)
                if walk_in_geom:
                    walk_in_geom.append((start_lat, start_lon))
                else:
                    walk_in_geom = [(origin.lat, origin.lon), (start_lat, start_lon)]

                walk_in_actual = WalkLeg(
                    from_label=origin.label,
                    to_label=src_station.station_name,
                    from_lat=origin.lat, from_lon=origin.lon,
                    to_lat=start_lat, to_lon=start_lon,
                    distance_m=walk_in_dist,
                    duration_seconds=walk_in_dur,
                    geometry=walk_in_geom,
                    source=walk_in.source,
                )

                # Ajuster géométriquement le segment de marche d'arrivée (sans nouvel appel HTTP lent)
                walk_out = dst_station.walk_leg
                if end_node_data.get("station_name") == dst_station.station_name:
                    diff_out = 0.0
                else:
                    diff_out = haversine_m(end_lat, end_lon, dst_station.lat, dst_station.lon)
                walk_out_dist = walk_out.distance_m + diff_out
                walk_out_dur = walk_duration_seconds(walk_out_dist) if walk_out_dist > 0.0 else 0

                walk_out_geom = list(reversed(walk_out.geometry))
                if walk_out_geom:
                    walk_out_geom.insert(0, (end_lat, end_lon))
                else:
                    walk_out_geom = [(end_lat, end_lon), (destination.lat, destination.lon)]

                walk_out_actual = WalkLeg(
                    from_label=dst_station.station_name,
                    to_label=destination.label,
                    from_lat=end_lat, from_lon=end_lon,
                    to_lat=destination.lat, to_lon=destination.lon,
                    distance_m=walk_out_dist,
                    duration_seconds=walk_out_dur,
                    geometry=walk_out_geom,
                    source=walk_out.source,
                )

                # Calculer l'heure réelle de départ du métro après la marche
                metro_departure = departure_time + timedelta(seconds=walk_in_actual.duration_seconds)

                # Simulation temporelle du trajet métro
                journey = simulator.simulate(
                    path,
                    metro_departure,
                    source_name=src_station.station_name,
                    target_name=dst_station.station_name,
                )

                # Injecter les legs de marche dans le SimulatedJourney si elles ont une durée > 0
                opt_departure_time = journey.departure_time - timedelta(seconds=walk_in_actual.duration_seconds)
                legs = []
                if walk_in_actual.duration_seconds > 0:
                    walk_in_leg  = _walk_leg_to_simulated(walk_in_actual, opt_departure_time)
                    legs.append(walk_in_leg)
                
                legs += journey.legs
                
                if walk_out_actual.duration_seconds > 0:
                    walk_out_leg = _walk_leg_to_simulated(walk_out_actual, journey.arrival_time)
                    legs.append(walk_out_leg)
                    
                journey.legs = legs

                opt = AddressRouteOption(
                    option_index=len(options),
                    origin=origin,
                    destination=destination,
                    walk_to_first=walk_in_actual if walk_in_actual.duration_seconds > 0 else None,
                    journey=journey,
                    walk_from_last=walk_out_actual if walk_out_actual.duration_seconds > 0 else None,
                )
                metro_dist = compute_route_distance_km(graph, path)
                opt.distance_km = round(metro_dist + (opt.distance_walk_m / 1000.0), 2)
                opt.co2e_g = compute_route_co2e_g(graph, path)
                options.append(opt)

    # --- 5. Trier par durée totale et renuméroter ---
    options.sort(key=lambda o: o.total_seconds)
    for i, opt in enumerate(options):
        opt.option_index = i

    print(f"[ADDRESS ROUTING] {len(options)} option(s) calculée(s)")
    return options[:max_options]