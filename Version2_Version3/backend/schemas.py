from pydantic import BaseModel


class StationNodeOut(BaseModel):
    node_id: str
    station_name: str
    line_name: str
    route_id: str
    stop_id: str
    lat: float | None = None
    lon: float | None = None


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


class RouteStepOut(BaseModel):
    station_name: str
    line_name: str
    route_id: str
    stop_id: str
    node_id: str
    lat: float | None = None
    lon: float | None = None
    edge_type: str | None = None
    weight: int | None = None
    destination: str | None = None
    direction_id: int | None = None
    departure_time: str | None = None
    arrival_time: str | None = None
    realtime_departures: list[RealtimeDepartureOut] | None = None


class RouteResponse(BaseModel):
    source: str
    target: str
    duration_static: int
    duration_realtime: int
    distance_km: float
    co2e_g: float
    path: list[RouteStepOut]
    realtime_departures: list[RealtimeDepartureOut]


class RouteOptionOut(BaseModel):
    option_index: int
    duration_static: int
    distance_km: float
    co2e_g: float
    path: list[RouteStepOut]


class RouteOptionsResponse(BaseModel):
    source: str
    target: str
    options: list[RouteOptionOut]


class ConnectivityResponse(BaseModel):
    is_connected: bool
    node_count: int
    edge_count: int