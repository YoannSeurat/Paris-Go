from pydantic import BaseModel


class StationNodeOut(BaseModel):
    node_id: str
    station_name: str
    line_name: str
    route_id: str
    stop_id: str
    lat: float | None = None
    lon: float | None = None
    wheelchair_boarding: int = 0


class EdgeOut(BaseModel):
    from_node: str
    to_node: str
    weight: int
    edge_type: str
    line_name: str | None = None
    destination: str | None = None


class RealtimeDepartureOut(BaseModel):
    line: str
    destination: str
    expected: str
    aimed: str
    source: str = "STATIC"


# ---------------------------------------------------------------------------
# Détail d'un segment d'itinéraire simulé
# ---------------------------------------------------------------------------

class SimulatedLegOut(BaseModel):
    """Un segment d'itinéraire après simulation temporelle complète."""

    # Identification
    line_id:     str
    line_name:   str
    stop_id_from: str
    stop_id_to:  str
    station_from: str
    station_to:  str
    edge_type:   str           # "travel" | "transfer" | "walk"
    direction:   str           # headsign vers le terminus ("Mairie d'Ivry")

    # Horaires
    departure_time:  str       # ISO 8601
    arrival_time:    str       # ISO 8601
    wait_seconds:    int       # attente au quai
    travel_seconds:  int       # temps dans le transport

    # Détail stations (affiché quand on déroule un segment)
    intermediate_stations: list[str] = []

    # Données temps réel
    realtime_departures: list[RealtimeDepartureOut] = []
    realtime_source: str = "STATIC"   # "PRIM" | "GTFS" | "STATIC" | "MIXED"


# ---------------------------------------------------------------------------
# Résumé d'un itinéraire simulé (affiché dans la liste des options)
# ---------------------------------------------------------------------------

class SimulatedJourneySummaryOut(BaseModel):
    """Résumé d'un itinéraire simulé — affiché dans la liste des 5 options."""
    departure_time:         str   # ISO 8601
    arrival_time:           str   # ISO 8601
    total_seconds:          int
    total_wait_seconds:     int
    total_travel_seconds:   int
    total_transfer_seconds: int
    realtime_source:        str   # "PRIM" | "GTFS" | "STATIC" | "MIXED"
    is_fallback:            bool  # True si les données temps réel sont absentes


# ---------------------------------------------------------------------------
# Étape individuelle du chemin (compatibilité ancien code)
# ---------------------------------------------------------------------------

class RouteStepOut(BaseModel):
    station_name:  str
    line_name:     str
    route_id:      str
    stop_id:       str
    node_id:       str
    lat:           float | None = None
    lon:           float | None = None
    edge_type:     str | None = None
    weight:        int | None = None
    destination:   str | None = None
    direction_id:  int | None = None
    departure_time: str | None = None
    arrival_time:  str | None = None
    realtime_departures: list[RealtimeDepartureOut] | None = None
    wheelchair_boarding: int = 0


# ---------------------------------------------------------------------------
# Réponse complète d'un itinéraire (GET /api/route)
# ---------------------------------------------------------------------------

class RouteResponse(BaseModel):
    source: str
    target: str

    # Durées
    duration_static:   int
    duration_realtime: int

    # Impact
    distance_km: float
    co2e_g:      float

    # Simulation complète
    simulation: SimulatedJourneySummaryOut | None = None
    legs:       list[SimulatedLegOut] = []

    # Compatibilité ancien frontend
    path:                list[RouteStepOut] = []
    realtime_departures: list[RealtimeDepartureOut] = []

    # Source des données
    realtime_source: str = "STATIC"


# ---------------------------------------------------------------------------
# Option d'itinéraire (affiché dans la liste des 5 options)
# ---------------------------------------------------------------------------

class RouteOptionOut(BaseModel):
    option_index:  int
    duration_static:   int
    duration_realtime: int          # durée simulée (pas seulement statique)
    distance_km:   float
    co2e_g:        float

    # Résumé de simulation (heure départ/arrivée, attentes)
    simulation: SimulatedJourneySummaryOut | None = None

    # Prévisualisation du trajet (lignes empruntées)
    path: list[RouteStepOut] = []

    # Source des données temps réel
    realtime_source: str = "STATIC"


class RouteOptionsResponse(BaseModel):
    source: str
    target: str
    options: list[RouteOptionOut]


# ---------------------------------------------------------------------------
# Réponse de connectivité du graphe
# ---------------------------------------------------------------------------

class ConnectivityResponse(BaseModel):
    is_connected:         bool
    node_count:           int
    edge_count:           int
    line_count:           int
    station_count:        int
    connected_components: int

# ---------------------------------------------------------------------------
# Trajet à pied
# ---------------------------------------------------------------------------

class WalkLegOut(BaseModel):
    """Un segment de marche à pied entre deux points."""
    from_label:       str
    to_label:         str
    from_lat:         float
    from_lon:         float
    to_lat:           float
    to_lon:           float
    distance_m:       float
    duration_seconds: int
    geometry:         list[tuple[float, float]] = []
    source:           str = "haversine"   # "haversine" | "osrm"

# ---------------------------------------------------------------------------
# Info Trafic et Perturbations
# ---------------------------------------------------------------------------

class TrafficSeverityOut(BaseModel):
    name: str
    effect: str
    color: str
    priority: int

class TrafficImpactedObjectOut(BaseModel):
    id: str
    name: str
    type: str  # "line" | "stop_area" | "stop_point"
    
class TrafficReportOut(BaseModel):
    id: str
    status: str
    cause: str
    severity: TrafficSeverityOut
    title: str
    detail: str
    impacted_objects: list[TrafficImpactedObjectOut]
    updated_at: str

# ---------------------------------------------------------------------------
# Itinéraire depuis/vers une adresse
# ---------------------------------------------------------------------------

class AddressRouteOptionOut(BaseModel):
    """Un itinéraire complet depuis une adresse : marche + métro + marche."""
    option_index:       int
    total_seconds:      int
    walk_to_seconds:    int
    metro_seconds:      int
    walk_from_seconds:  int
    is_walk_only:       bool

    # Adresses géocodées
    origin_label:       str
    origin_lat:         float
    origin_lon:         float
    destination_label:  str
    destination_lat:    float
    destination_lon:    float

    # Horaires
    departure_time:     str   # ISO 8601
    arrival_time:       str   # ISO 8601

    # Segments
    walk_to_first:      WalkLegOut | None = None
    legs:               list[SimulatedLegOut] = []
    walk_from_last:     WalkLegOut | None = None

    # Impact
    distance_walk_m:    float = 0.0
    distance_km:        float = 0.0
    co2e_g:             float = 0.0
    realtime_source:    str = "STATIC"


class AddressRouteResponse(BaseModel):
    origin_address:      str
    destination_address: str
    options:             list[AddressRouteOptionOut]


class GeocodeResponse(BaseModel):
    address:  str
    label:    str
    lat:      float
    lon:      float
    city:     str = ""
    postcode: str = ""


class AutocompleteResponse(BaseModel):
    label:    str
    lat:      float
    lon:      float
    city:     str = ""
    postcode: str = ""

