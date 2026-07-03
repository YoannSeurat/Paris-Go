"""
walking_service.py

Calcule les trajets à pied entre une adresse et les stations de métro proches.

Deux modes de calcul du temps de marche :
  1. Haversine (distance à vol d'oiseau × facteur sinuosité) — instantané, sans API
  2. OSRM (routage réel le long des rues) — précis, instance publique gratuite

Le mode OSRM est utilisé par défaut avec fallback haversine si l'API est indisponible.
"""

import math
from dataclasses import dataclass, field

import networkx as nx
import requests

# ---------------------------------------------------------------------------
# Constantes
# ---------------------------------------------------------------------------

WALK_SPEED_KMH      = 4.0         # vitesse piétonne moyenne
SINUOSITY_FACTOR    = 1.3         # distance réelle ≈ vol d'oiseau × 1.3
OSRM_BASE_URL       = "https://routing.openstreetmap.de/routed-foot/route/v1/foot"
OSRM_TIMEOUT        = 5           # secondes
MAX_WALK_MINUTES    = 20          # seuil au-delà duquel on ne propose pas le trajet 100% à pied
WALK_ONLY_MAX_KM    = 1.5         # distance max pour proposer un trajet 100% à pied


# ---------------------------------------------------------------------------
# Types
# ---------------------------------------------------------------------------

@dataclass
class WalkLeg:
    """Segment de marche à pied entre deux points géographiques."""
    from_label:   str                          # adresse ou nom de station d'origine
    to_label:     str                          # adresse ou nom de station de destination
    from_lat:     float
    from_lon:     float
    to_lat:       float
    to_lon:       float
    distance_m:   float                        # distance en mètres
    duration_seconds: int                      # durée en secondes
    geometry: list[tuple[float, float]] = field(default_factory=list)
    source: str = "haversine"                  # "haversine" ou "osrm"


@dataclass
class NearbyStation:
    """Une station de métro proche d'un point géographique."""
    node_id:       str                         # node_id dans le graphe NetworkX
    station_name:  str
    lat:           float
    lon:           float
    distance_m:    float                       # distance à vol d'oiseau
    walk_leg:      WalkLeg | None = None       # calculé lazily


# ---------------------------------------------------------------------------
# Calcul géodésique
# ---------------------------------------------------------------------------

def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """
    Distance en mètres entre deux points (lat/lon en degrés).
    Formule de Haversine — précise à ±0.5% pour les distances < 100 km.
    """
    R = 6_371_000  # rayon de la Terre en mètres
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi  = math.radians(lat2 - lat1)
    dlam  = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2) ** 2
    return R * 2 * math.asin(math.sqrt(a))


def walk_duration_seconds(distance_m: float) -> int:
    """Convertit une distance en mètres en temps de marche en secondes."""
    return int((distance_m / 1000) / WALK_SPEED_KMH * 3600)


# ---------------------------------------------------------------------------
# Calcul de trajet à pied
# ---------------------------------------------------------------------------

def _walk_osrm(
    from_lat: float, from_lon: float,
    to_lat: float,   to_lon: float,
) -> tuple[float, int, list[tuple[float, float]]] | None:
    """
    Appel à l'API OSRM pour obtenir un trajet à pied réaliste.
    Retourne (distance_m, duration_s, geometry) ou None si indisponible.
    """
    try:
        url = f"{OSRM_BASE_URL}/{from_lon},{from_lat};{to_lon},{to_lat}"
        headers = {"User-Agent": "Paris-Go/2.0 (pedestrian routing)"}
        resp = requests.get(
            url,
            params={"overview": "simplified", "geometries": "geojson"},
            headers=headers,
            timeout=OSRM_TIMEOUT,
        )
        resp.raise_for_status()
        data = resp.json()

        if data.get("code") != "Ok" or not data.get("routes"):
            return None

        route = data["routes"][0]
        distance_m = route["distance"]
        duration_s = walk_duration_seconds(distance_m)

        # Extraire la géométrie (coordonnées OSRM = [lon, lat], on inverse en [lat, lon])
        coords = route["geometry"]["coordinates"]
        geometry = [(c[1], c[0]) for c in coords]

        return distance_m, duration_s, geometry

    except Exception as exc:
        print(f"[WALKING] OSRM indisponible : {exc}")
        return None


def compute_walk_leg(
    from_lat: float, from_lon: float,
    to_lat: float,   to_lon: float,
    from_label: str = "",
    to_label: str = "",
    use_osrm: bool = True,
) -> WalkLeg:
    """
    Calcule un segment de marche entre deux points.

    Essaie OSRM en premier (trajet réel le long des rues) puis fallback haversine.

    :param from_lat/lon: coordonnées du point de départ
    :param to_lat/lon:   coordonnées du point d'arrivée
    :param from_label:   label affiché (adresse, nom de station)
    :param to_label:     label affiché
    :param use_osrm:     tenter l'appel OSRM (True par défaut)
    """
    if use_osrm:
        osrm_result = _walk_osrm(from_lat, from_lon, to_lat, to_lon)
        if osrm_result:
            distance_m, duration_s, geometry = osrm_result
            return WalkLeg(
                from_label=from_label,
                to_label=to_label,
                from_lat=from_lat, from_lon=from_lon,
                to_lat=to_lat,     to_lon=to_lon,
                distance_m=distance_m,
                duration_seconds=duration_s,
                geometry=geometry,
                source="osrm",
            )

    # Fallback haversine
    dist_m = haversine_m(from_lat, from_lon, to_lat, to_lon) * SINUOSITY_FACTOR
    dur_s  = walk_duration_seconds(dist_m)
    return WalkLeg(
        from_label=from_label,
        to_label=to_label,
        from_lat=from_lat, from_lon=from_lon,
        to_lat=to_lat,     to_lon=to_lon,
        distance_m=dist_m,
        duration_seconds=dur_s,
        geometry=[(from_lat, from_lon), (to_lat, to_lon)],
        source="haversine",
    )


# ---------------------------------------------------------------------------
# Recherche de stations proches
# ---------------------------------------------------------------------------

def find_nearby_stations(
    lat: float,
    lon: float,
    graph: nx.Graph,
    max_results: int = 5,
    radius_km: float = 1.0,
    use_osrm: bool = True,
) -> list[NearbyStation]:
    """
    Trouve les N stations de métro les plus proches d'un point géographique.

    Stratégie :
      1. Calculer la distance haversine depuis (lat, lon) vers tous les nœuds
         du graphe qui ont des coordonnées valides.
      2. Dédupliquer par nom de station (plusieurs nœuds par station physique).
      3. Filtrer par radius_km.
      4. Prendre les max_results plus proches.
      5. Calculer le WalkLeg pour chacun (OSRM ou haversine).

    :param lat/lon:     point d'origine
    :param graph:       graphe NetworkX du réseau
    :param max_results: nombre max de stations retournées
    :param radius_km:   rayon de recherche en km
    :param use_osrm:    utiliser OSRM pour le calcul du temps de marche
    """
    radius_m = radius_km * 1000

    # Dédupliquer par station physique (on ne garde qu'un nœud représentatif par station)
    seen_stations: dict[str, NearbyStation] = {}

    for node_id, data in graph.nodes(data=True):
        node_lat = data.get("lat")
        node_lon = data.get("lon")

        if not node_lat or not node_lon:
            continue
        if abs(node_lat) < 0.001 and abs(node_lon) < 0.001:
            continue

        station_name = data.get("station_name", "")
        if not station_name:
            continue

        dist = haversine_m(lat, lon, node_lat, node_lon)

        if dist > radius_m:
            continue

        # Ne garder que le nœud le plus proche pour chaque station physique
        if station_name not in seen_stations or dist < seen_stations[station_name].distance_m:
            seen_stations[station_name] = NearbyStation(
                node_id=node_id,
                station_name=station_name,
                lat=node_lat,
                lon=node_lon,
                distance_m=dist,
            )

    # Trier par distance et prendre les N plus proches
    candidates = sorted(seen_stations.values(), key=lambda s: s.distance_m)[:max_results]

    # Calculer le WalkLeg pour chaque station candidate
    for station in candidates:
        station.walk_leg = compute_walk_leg(
            lat, lon,
            station.lat, station.lon,
            from_label="",
            to_label=station.station_name,
            use_osrm=use_osrm,
        )

    return candidates


def is_walkable(
    from_lat: float, from_lon: float,
    to_lat: float,   to_lon: float,
) -> bool:
    """
    Retourne True si la distance entre deux points est suffisamment courte
    pour être proposée comme trajet 100% à pied.
    """
    dist_km = haversine_m(from_lat, from_lon, to_lat, to_lon) / 1000
    return dist_km <= WALK_ONLY_MAX_KM