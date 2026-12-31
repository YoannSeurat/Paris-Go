import { useState, useEffect, useRef, useCallback, useMemo } from "react";
import { createPortal } from "react-dom";
import { useIsMobile } from "./components/ui/use-mobile";
import {
  Search, Navigation2, Clock, Leaf, AlertCircle,
  WifiOff, RefreshCw, ArrowLeftRight,
  Loader2, ChevronDown, ChevronUp, Network, Map as MapIcon,
  X, Info, Train, Sun, Moon,
  AlertTriangle, CheckCircle2,
  ChevronLeft, ChevronRight, Accessibility,
  LocateFixed, MapPin, History
} from "lucide-react";
import { renderToStaticMarkup } from "react-dom/server";
import L from "leaflet";
import { createRoot } from "react-dom/client";

// ─── Config ───────────────────────────────────────────────────────────────────

const API_BASE = (import.meta.env.VITE_API_BASE_URL || "http://localhost:8000").trim().replace(/\/+$/, "");
const REFRESH_INTERVAL_MS = 30_000;

// ─── Line colors (RATP / SNCF official) ──────────────────────────────────────

const LINE_COLORS: Record<string, { bg: string; text: string }> = {
  "1": { bg: "#FFCE00", text: "#1a1a1a" },
  "2": { bg: "#0064B0", text: "#ffffff" },
  "3": { bg: "#9F9825", text: "#ffffff" },
  "3b": { bg: "#98D4E2", text: "#1a1a1a" },
  "4": { bg: "#C04191", text: "#ffffff" },
  "5": { bg: "#F28E42", text: "#ffffff" },
  "6": { bg: "#83C491", text: "#1a1a1a" },
  "7": { bg: "#F3A4BA", text: "#1a1a1a" },
  "7b": { bg: "#83C491", text: "#1a1a1a" },
  "8": { bg: "#CEADD2", text: "#1a1a1a" },
  "9": { bg: "#D5C900", text: "#1a1a1a" },
  "10": { bg: "#C9910D", text: "#ffffff" },
  "11": { bg: "#8D5E2A", text: "#ffffff" },
  "12": { bg: "#00814F", text: "#ffffff" },
  "13": { bg: "#98D4E2", text: "#1a1a1a" },
  "14": { bg: "#662483", text: "#ffffff" },
  "A": { bg: "#E2001A", text: "#ffffff" },
  "B": { bg: "#7BA4DB", text: "#ffffff" },
  "C": { bg: "#F3A429", text: "#1a1a1a" },
  "D": { bg: "#00814F", text: "#ffffff" },
  "E": { bg: "#C04191", text: "#ffffff" },
};



function lineKey(line: string) {
  return line.replace(/^(Métro|Metro|M|RER|Bus)\s*/i, "").trim();
}
function getLineColor(line: string) {
  return LINE_COLORS[lineKey(line)] ?? { bg: "#64748B", text: "#ffffff" };
}
function getLineBg(line: string) { return getLineColor(line).bg; }

// ─── Types ────────────────────────────────────────────────────────────────────

interface Station {
  id: string;
  name: string;
  lat: number;
  lon: number;
  lines?: string[];
  stop_id?: string;
  wheelchair_boarding?: number;
}

interface GraphEdge {
  source: string;
  target: string;
  line: string;
  weight?: number;
  edge_type: string;
}

interface SimulatedJourneySummary {
  departure_time: string;
  arrival_time: string;
  total_seconds: number;
  total_wait_seconds: number;
  total_travel_seconds: number;
  total_transfer_seconds: number;
  realtime_source: string;
  is_fallback: boolean;
}

interface RouteOption {
  option_index: number;
  duration_minutes: number;
  duration_realtime: number;
  distance_km: number;
  co2_grams: number;
  n_transfers: number;
  departure_time?: string;
  arrival_time?: string;
  lines: string[];
  realtime_source: string;
  simulation?: SimulatedJourneySummary;
}

interface RealtimeDeparture {
  destination: string;
  time: string;
  delay_minutes: number;
  platform?: string;
  source?: string;
}

interface BackendLeg {
  line_id: string;
  line_name: string;
  stop_id_from: string;
  stop_id_to: string;
  station_from: string;
  station_to: string;
  edge_type: string;
  direction: string;
  departure_time: string;
  arrival_time: string;
  wait_seconds: number;
  travel_seconds: number;
  intermediate_stations: string[];
  realtime_departures: { line: string; destination: string; expected: string; aimed: string; source?: string }[];
  realtime_source: string;
}

interface RouteStep {
  type: "transit" | "walk" | "transfer";
  line?: string;
  from_station: string;
  to_station: string;
  duration_minutes: number;
  distance_km?: number;
  departure_time?: string;
  arrival_time?: string;
  wait_minutes?: number;
  n_stops?: number;
  stops?: string[];
  realtime_departures?: RealtimeDeparture[];
  geometry?: [number, number][];
  lat?: number;
  lon?: number;
  destination?: string;
  realtime_source?: string;
  wheelchair_boarding?: number;
  to_station_wheelchair_boarding?: number;
}

interface RouteDetail {
  option_index: number;
  duration_minutes: number;
  distance_km: number;
  co2_grams: number;
  n_transfers: number;
  departure_time?: string;
  arrival_time?: string;
  steps: RouteStep[];
  realtime_source: string;
  simulation?: SimulatedJourneySummary;
}

interface NetworkInfo {
  status: "ok" | "degraded" | "unavailable";
  n_nodes: number;
  n_edges: number;
  n_lines: number;
  n_stations: number;
  connected_components?: number;
}

// ─── Types adresse ────────────────────────────────────────────────────────────

interface WalkLegData {
  from_label: string;
  to_label: string;
  from_lat: number; from_lon: number;
  to_lat: number; to_lon: number;
  distance_m: number;
  duration_seconds: number;
  geometry: [number, number][];
  source: string;   // "haversine" | "osrm"
}

interface AddressRouteOption {
  option_index: number;
  total_seconds: number;
  walk_to_seconds: number;
  metro_seconds: number;
  walk_from_seconds: number;
  is_walk_only: boolean;
  origin_label: string;
  origin_lat: number; origin_lon: number;
  destination_label: string;
  destination_lat: number; destination_lon: number;
  departure_time: string;
  arrival_time: string;
  walk_to_first: WalkLegData | null;
  legs: BackendLeg[];
  walk_from_last: WalkLegData | null;
  distance_walk_m: number;
  distance_km?: number;
  co2e_g?: number;
  realtime_source: string;
}

interface AddressRouteResponse {
  origin_address: string;
  destination_address: string;
  options: AddressRouteOption[];
}

type InputMode = "station" | "address";

interface TrafficSeverity {
  name: string;
  effect: string;
  color: string;
  priority: number;
}

interface TrafficImpactedObject {
  id: string;
  name: string;
  type: "line" | "stop_area" | "stop_point";
}

interface TrafficReport {
  id: string;
  status: string;
  cause: string;
  severity: TrafficSeverity;
  title: string;
  detail: string;
  impacted_objects: TrafficImpactedObject[];
  updated_at: string;
}

// ─── API client ───────────────────────────────────────────────────────────────


class ApiError extends Error {
  constructor(public status: number, msg: string) { super(msg); }
}

async function apiFetch<T>(path: string): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, { signal: AbortSignal.timeout(15000) });
  if (!res.ok) throw new ApiError(res.status, await res.text().catch(() => res.statusText));
  return res.json() as Promise<T>;
}

interface BackendStationNode {
  node_id: string;
  station_name: string;
  line_name: string;
  route_id: string;
  stop_id: string;
  lat?: number;
  lon?: number;
  wheelchair_boarding: number;
}

interface BackendEdge {
  from_node: string;
  to_node: string;
  weight: number;
  edge_type: string;
  line_name?: string;
  destination?: string;
}

function formatDepartureTime(dep?: string): string | undefined {
  if (!dep) return undefined;
  if (/^\d{2}:\d{2}$/.test(dep)) {
    const [h, m] = dep.split(":").map(Number);
    const d = new Date();
    d.setHours(h, m, 0, 0);
    return d.toISOString();
  }
  return dep;
}

function parseBaseTime(dep?: string): Date {
  const d = new Date();
  if (dep && /^\d{2}:\d{2}$/.test(dep)) {
    const [h, m] = dep.split(":").map(Number);
    d.setHours(h, m, 0, 0);
  }
  return d;
}

function getFormattedTimes(baseTime: Date, durationMinutes: number) {
  const pad = (n: number) => String(n).padStart(2, "0");
  const departureStr = `${pad(baseTime.getHours())}:${pad(baseTime.getMinutes())}`;
  const arrivalTime = new Date(baseTime.getTime() + durationMinutes * 60 * 1000);
  const arrivalStr = `${pad(arrivalTime.getHours())}:${pad(arrivalTime.getMinutes())}`;
  return { departureStr, arrivalStr };
}

function parseRealtimeDeparture(dep: any): RealtimeDeparture {
  let timeStr = "";
  let delayMinutes = 0;
  try {
    const expectedTime = new Date(dep.expected || dep.aimed);
    const aimedTime = new Date(dep.aimed || dep.expected);
    const pad = (n: number) => String(n).padStart(2, "0");
    timeStr = `${pad(expectedTime.getHours())}:${pad(expectedTime.getMinutes())}`;
    const diffMs = expectedTime.getTime() - aimedTime.getTime();
    delayMinutes = Math.max(0, Math.round(diffMs / (60 * 1000)));
  } catch {
    timeStr = "--:--";
  }
  return {
    destination: dep.destination || "",
    time: timeStr,
    delay_minutes: delayMinutes,
    source: dep.source,
  };
}

function formatIsoToTime(isoStr?: string): string | undefined {
  if (!isoStr) return undefined;
  try {
    const d = new Date(isoStr);
    if (isNaN(d.getTime())) return undefined;
    const pad = (n: number) => String(n).padStart(2, "0");
    return `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  } catch {
    return undefined;
  }
}

// Convertit les BackendLeg en RouteStep.
// Prend stations en param pour reconstruire la geometrie (tracee sur la carte).
function legsToSteps(legs: BackendLeg[], stations: Station[]): RouteStep[] {
  const coordsByName: Record<string, [number, number]> = {};
  const coordsByStopId: Record<string, [number, number]> = {};
  stations.forEach(s => {
    if (s.name && s.lat && s.lon) coordsByName[s.name] = [s.lat, s.lon];
    if (s.stop_id && s.lat && s.lon) coordsByStopId[s.stop_id] = [s.lat, s.lon];
  });
  const getCoords = (name: string): [number, number] => coordsByName[name] ?? [0, 0];

  return legs.map((leg): RouteStep => {
    const isTransitLeg = !!leg.line_name;
    const type: RouteStep["type"] =
      leg.edge_type === "transfer" ? "transfer"
        : (leg.edge_type === "walk" && !isTransitLeg) ? "walk"
          : "transit";

    const fromCoords = coordsByStopId[leg.stop_id_from] ?? getCoords(leg.station_from);
    const toCoords = coordsByStopId[leg.stop_id_to] ?? getCoords(leg.station_to);

    const geometry: [number, number][] = [fromCoords];
    leg.intermediate_stations.forEach(name => {
      const c = getCoords(name);
      if (c[0] !== 0 || c[1] !== 0) geometry.push(c);
    });
    geometry.push(toCoords);

    const validGeometry = geometry.filter(([lat, lon]) => lat !== 0 || lon !== 0);

    return {
      type,
      line: leg.line_name || undefined,
      from_station: leg.station_from,
      to_station: leg.station_to,
      duration_minutes: Math.round(leg.travel_seconds / 60),
      departure_time: formatIsoToTime(leg.departure_time),
      arrival_time: formatIsoToTime(leg.arrival_time),
      wait_minutes: leg.wait_seconds > 0 ? Math.round(leg.wait_seconds / 60) : undefined,
      n_stops: leg.intermediate_stations.length + 1,
      stops: [leg.station_from, ...leg.intermediate_stations, leg.station_to],
      destination: leg.direction || undefined,
      geometry: validGeometry.length >= 2 ? validGeometry : undefined,
      realtime_departures: leg.realtime_departures.length > 0
        ? leg.realtime_departures.map(parseRealtimeDeparture)
        : undefined,
      realtime_source: leg.realtime_source,
    };
  });
}

// Comme legsToSteps mais gère les legs walk avec geometry déjà présente
// (utilisé pour le mode adresse où la géométrie vient de l'API walking)
function legsToStepsWithWalk(
  legs: (BackendLeg & { geometry?: [number, number][]; distance_m?: number })[],
  stations: Station[]
): RouteStep[] {
  const coordsByName: Record<string, [number, number]> = {};
  const coordsByStopId: Record<string, [number, number]> = {};
  stations.forEach(s => {
    if (s.name && s.lat && s.lon) coordsByName[s.name] = [s.lat, s.lon];
    if (s.stop_id && s.lat && s.lon) coordsByStopId[s.stop_id] = [s.lat, s.lon];
  });
  const getCoords = (name: string): [number, number] => coordsByName[name] ?? [0, 0];

  const filteredLegs = legs.filter(leg => !(leg.edge_type === "walk" && leg.travel_seconds === 0));

  return filteredLegs.map((leg): RouteStep => {
    const type: RouteStep["type"] =
      leg.edge_type === "transfer" ? "transfer"
        : leg.edge_type === "walk" ? "walk"
          : "transit";

    // Pour les legs walk du mode adresse : géométrie déjà fournie par walking_service
    let geometry: [number, number][] | undefined;
    if ((leg as any).geometry && (leg as any).geometry.length >= 2) {
      geometry = (leg as any).geometry;
    } else {
      const fromCoords = coordsByStopId[leg.stop_id_from] ?? getCoords(leg.station_from);
      const toCoords = coordsByStopId[leg.stop_id_to] ?? getCoords(leg.station_to);

      const pts: [number, number][] = [fromCoords];
      leg.intermediate_stations.forEach(name => {
        const c = getCoords(name);
        if (c[0] !== 0 || c[1] !== 0) pts.push(c);
      });
      pts.push(toCoords);

      const validGeometry = pts.filter(([lat, lon]) => lat !== 0 || lon !== 0);
      geometry = validGeometry.length >= 2 ? validGeometry : undefined;
    }

    return {
      type,
      line: leg.line_name || undefined,
      from_station: leg.station_from,
      to_station: leg.station_to,
      duration_minutes: Math.round(leg.travel_seconds / 60),
      departure_time: formatIsoToTime(leg.departure_time),
      arrival_time: formatIsoToTime(leg.arrival_time),
      wait_minutes: leg.wait_seconds > 0 ? Math.round(leg.wait_seconds / 60) : undefined,
      n_stops: leg.intermediate_stations.length + 1,
      stops: type === "transit" ? [leg.station_from, ...leg.intermediate_stations, leg.station_to] : undefined,
      destination: leg.direction || undefined,
      geometry,
      distance_km: (leg as any).distance_m ? (leg as any).distance_m / 1000 : undefined,
      realtime_departures: leg.realtime_departures?.length > 0
        ? leg.realtime_departures.map(parseRealtimeDeparture)
        : undefined,
      realtime_source: leg.realtime_source,
    };
  });
}

// Fallback : reconstruit les steps depuis le path brut (ancien format)
function parseRouteSteps(path: any[], stations: Station[]): RouteStep[] {
  if (!path || path.length === 0) return [];

  const stationCoordsByName: { [name: string]: [number, number] } = {};
  stations.forEach(s => {
    if (s && s.name) stationCoordsByName[s.name] = [s.lat, s.lon];
  });

  const steps: RouteStep[] = [];
  let currentStep: RouteStep | null = null;

  for (let i = 0; i < path.length; i++) {
    const node = path[i];
    if (i === 0) continue;
    const prevNode = path[i - 1];
    const edgeType = node.edge_type;
    const weightSeconds = node.weight ?? 0;
    const weightMinutes = Math.round(weightSeconds / 60);

    const fromCoords: [number, number] = (prevNode.lat !== undefined && prevNode.lon !== undefined)
      ? [prevNode.lat, prevNode.lon]
      : (stationCoordsByName[prevNode.station_name] || [0, 0]);
    const toCoords: [number, number] = (node.lat !== undefined && node.lon !== undefined)
      ? [node.lat, node.lon]
      : (stationCoordsByName[node.station_name] || [0, 0]);

    if (edgeType === "transfer") {
      if (currentStep) { steps.push(currentStep); currentStep = null; }
      steps.push({
        type: "transfer",
        from_station: prevNode.station_name,
        to_station: node.station_name,
        duration_minutes: weightMinutes || 1,
        geometry: [fromCoords, toCoords],
        departure_time: formatIsoToTime(prevNode.departure_time),
        arrival_time: formatIsoToTime(node.arrival_time),
      });
    } else if (edgeType === "walk" && !prevNode.line_name) {
      if (currentStep) { steps.push(currentStep); currentStep = null; }
      steps.push({
        type: "walk",
        from_station: prevNode.station_name,
        to_station: node.station_name,
        duration_minutes: weightMinutes,
        geometry: [fromCoords, toCoords],
        departure_time: formatIsoToTime(prevNode.departure_time),
        arrival_time: formatIsoToTime(node.arrival_time),
      });
    } else {
      if (currentStep && currentStep.type === "transit" && currentStep.line === prevNode.line_name) {
        currentStep.to_station = node.station_name;
        currentStep.duration_minutes += weightMinutes;
        if (currentStep.stops) currentStep.stops.push(node.station_name);
        if (currentStep.n_stops !== undefined) currentStep.n_stops += 1;
        if (currentStep.geometry) currentStep.geometry.push(toCoords);
        if (!currentStep.destination && node.destination) currentStep.destination = node.destination;
        currentStep.arrival_time = formatIsoToTime(node.arrival_time);
      } else {
        if (currentStep) steps.push(currentStep);
        currentStep = {
          type: "transit",
          line: prevNode.line_name,
          from_station: prevNode.station_name,
          to_station: node.station_name,
          duration_minutes: weightMinutes,
          n_stops: 1,
          stops: [prevNode.station_name, node.station_name],
          geometry: [fromCoords, toCoords],
          destination: node.destination || undefined,
          departure_time: formatIsoToTime(prevNode.departure_time),
          arrival_time: formatIsoToTime(node.arrival_time),
          realtime_departures: prevNode.realtime_departures
            ? prevNode.realtime_departures.map(parseRealtimeDeparture)
            : undefined,
        };
      }
    }
  }
  if (currentStep) steps.push(currentStep);
  return steps;
}

function deduplicateStations(raw: BackendStationNode[]): Station[] {
  const map = new Map<string, { lat: number; lon: number; lines: Set<string> }>();
  for (const item of raw) {
    const name = item.station_name || "";
    if (!name) continue;
    const existing = map.get(name);
    if (existing) {
      if (item.line_name) existing.lines.add(item.line_name);
      if ((!existing.lat || existing.lat === 0) && item.lat) {
        existing.lat = item.lat;
        existing.lon = item.lon ?? 0;
      }
    } else {
      map.set(name, {
        lat: item.lat ?? 0,
        lon: item.lon ?? 0,
        lines: new Set(item.line_name ? [item.line_name] : []),
      });
    }
  }
  return Array.from(map.entries()).map(([name, data]) => ({
    id: name,
    name,
    lat: data.lat,
    lon: data.lon,
    lines: Array.from(data.lines),
  }));
}

// Construit un RouteDetail depuis une réponse API /api/route ou /api/route/refresh
function parseRouteResponse(res: any, idx: number, dep: string | undefined, stations: Station[]): RouteDetail {
  const durationSeconds = res.duration_realtime ?? res.duration_static;
  const durationMinutes = Math.round(durationSeconds / 60);
  const baseTime = parseBaseTime(dep);

  const steps = (res.legs && res.legs.length > 0)
    ? legsToSteps(res.legs as BackendLeg[], stations)
    : parseRouteSteps(res.path || [], stations);

  const sim: SimulatedJourneySummary | undefined = res.simulation;
  const departureStr = sim?.departure_time
    ? (formatIsoToTime(sim.departure_time) ?? getFormattedTimes(baseTime, durationMinutes).departureStr)
    : getFormattedTimes(baseTime, durationMinutes).departureStr;
  const arrivalStr = sim?.arrival_time
    ? (formatIsoToTime(sim.arrival_time) ?? getFormattedTimes(baseTime, durationMinutes).arrivalStr)
    : getFormattedTimes(baseTime, durationMinutes).arrivalStr;

  const hasRealtime = steps.some(s => s.realtime_departures && s.realtime_departures.length > 0);

  return {
    option_index: idx,
    duration_minutes: durationMinutes,
    distance_km: res.distance_km,
    co2_grams: res.co2e_g,
    n_transfers: Math.max(0, steps.filter(s => s.type === "transfer").length),
    departure_time: departureStr,
    arrival_time: arrivalStr,
    steps,
    realtime_source: res.realtime_source ?? "STATIC",
    simulation: sim,
  };
}

const api = {
  stations: () => apiFetch<BackendStationNode[]>("/api/stations").then(data =>
    data.map(item => ({
      id: item.node_id,
      name: item.station_name || "",
      lat: item.lat ?? 0,
      lon: item.lon ?? 0,
      lines: item.line_name ? [item.line_name] : [],
      stop_id: item.stop_id,
      wheelchair_boarding: item.wheelchair_boarding,
    }))
  ),
  connectivity: () => apiFetch<any>("/api/connectivity").then(res => ({
    status: res.is_connected ? "ok" : "degraded",
    n_nodes: res.node_count ?? 0,
    n_edges: res.edge_count ?? 0,
    n_lines: res.line_count ?? 16,
    n_stations: res.station_count ?? 0,
    connected_components: res.connected_components ?? (res.is_connected ? 1 : 2),
  }) as NetworkInfo),
  edges: () => apiFetch<BackendEdge[]>("/api/edges").then(data =>
    data.map(item => ({
      source: item.from_node,
      target: item.to_node,
      line: item.line_name ?? "",
      weight: item.weight,
      edge_type: item.edge_type,
    }))
  ),

  routeOptions: (from: string, to: string, dep?: string, stations: Station[] = []) => {
    const formattedDep = formatDepartureTime(dep);
    const p = new URLSearchParams({ source: from, target: to });
    if (formattedDep) p.set("departure_time", formattedDep);
    return apiFetch<any>(`/api/route/options?${p}`).then(res => {
      if (!res || !res.options) return [];
      return res.options.map((opt: any): RouteOption => {
        const durationSeconds = opt.duration_realtime ?? opt.duration_static ?? 0;
        const durationMinutes = Math.round(durationSeconds / 60);
        const sim: SimulatedJourneySummary | undefined = opt.simulation;
        const baseTime = parseBaseTime(dep);
        const departureStr = sim?.departure_time
          ? (formatIsoToTime(sim.departure_time) ?? getFormattedTimes(baseTime, durationMinutes).departureStr)
          : getFormattedTimes(baseTime, durationMinutes).departureStr;
        const arrivalStr = sim?.arrival_time
          ? (formatIsoToTime(sim.arrival_time) ?? getFormattedTimes(baseTime, durationMinutes).arrivalStr)
          : getFormattedTimes(baseTime, durationMinutes).arrivalStr;

        const steps = parseRouteSteps(opt.path || [], stations);
        const lines = steps.filter(s => s.type === "transit" && s.line).map(s => s.line!);

        return {
          option_index: opt.option_index,
          duration_minutes: durationMinutes,
          duration_realtime: durationSeconds,
          distance_km: opt.distance_km,
          co2_grams: opt.co2e_g,
          n_transfers: Math.max(0, steps.filter(s => s.type === "transfer").length),
          lines,
          departure_time: departureStr,
          arrival_time: arrivalStr,
          realtime_source: opt.realtime_source ?? "STATIC",
          simulation: sim,
        };
      });
    });
  },

  route: (from: string, to: string, idx: number, dep?: string, stations: Station[] = []) => {
    const formattedDep = formatDepartureTime(dep);
    const p = new URLSearchParams({ source: from, target: to, option_index: String(idx) });
    if (formattedDep) p.set("departure_time", formattedDep);
    return apiFetch<any>(`/api/route?${p}`).then(res => parseRouteResponse(res, idx, dep, stations));
  },

  refresh: (from: string, to: string, idx: number, dep?: string, stations: Station[] = []) => {
    const formattedDep = formatDepartureTime(dep);
    const p = new URLSearchParams({ source: from, target: to, option_index: String(idx) });
    if (formattedDep) p.set("departure_time", formattedDep);
    return apiFetch<any>(`/api/route/refresh?${p}`).then(res => parseRouteResponse(res, idx, dep, stations));
  },

  geocode: (address: string) =>
    apiFetch<any>(`/api/geocode?${new URLSearchParams({ address })}`),

  autocomplete: (q: string) =>
    apiFetch<any[]>(`/api/geocode/autocomplete?${new URLSearchParams({ q })}`),

  reverseGeocode: (lat: number, lon: number) =>
    apiFetch<any>(`/api/geocode/reverse?${new URLSearchParams({ lat: String(lat), lon: String(lon) })}`),



  addressRoute: (
    origin: string,
    destination: string,
    dep?: string,
    maxOptions = 5,
  ) => {
    const p = new URLSearchParams({ origin, destination, max_options: String(maxOptions) });
    const formattedDep = formatDepartureTime(dep);
    if (formattedDep) p.set("departure_time", formattedDep);
    return apiFetch<AddressRouteResponse>(`/api/route/address?${p}`);
  },

  trafficReports: () => apiFetch<TrafficReport[]>("/api/traffic/reports"),
};


// ─── Recent searches & Mobile viewport helpers ────────────────────────────────

const RECENT_SEARCHES_KEY = "parisgo_recent_searches";
const POPULAR_STATION_NAMES = [
  "Châtelet",
  "Gare du Nord",
  "Gare de Lyon",
  "Saint-Lazare",
  "Montparnasse-Bienvenüe",
  "République",
  "Nation",
  "Bastille",
];

function getRecentSearches(): string[] {
  try {
    const raw = localStorage.getItem(RECENT_SEARCHES_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed.filter((x): x is string => typeof x === "string").slice(0, 5) : [];
  } catch {
    return [];
  }
}

function saveRecentSearch(label: string) {
  const trimmed = label.trim();
  if (!trimmed) return;
  try {
    const prev = getRecentSearches().filter(item => item.toLowerCase() !== trimmed.toLowerCase());
    localStorage.setItem(RECENT_SEARCHES_KEY, JSON.stringify([trimmed, ...prev].slice(0, 5)));
  } catch {
    // Ignore storage quota / private mode errors
  }
}

// Tracks the visible viewport height & top offset when mobile virtual keyboard opens
function useVisualViewport(active: boolean) {
  const [vv, setVv] = useState<{ height: number; offsetTop: number } | null>(null);

  useEffect(() => {
    if (!active || typeof window === "undefined") {
      setVv(null);
      return;
    }
    const visualViewport = window.visualViewport;
    if (!visualViewport) return;

    const update = () => {
      setVv({
        height: Math.round(visualViewport.height),
        offsetTop: Math.round(visualViewport.offsetTop),
      });
    };
    update();
    visualViewport.addEventListener("resize", update);
    visualViewport.addEventListener("scroll", update);
    return () => {
      visualViewport.removeEventListener("resize", update);
      visualViewport.removeEventListener("scroll", update);
    };
  }, [active]);

  return vv;
}

// ─── Formatting helpers ───────────────────────────────────────────────────────

function fmtMin(m: number) { return m < 60 ? `${m} min` : `${Math.floor(m / 60)}h${String(m % 60).padStart(2, "0")}`; }
function fmtCO2(g: number) { return g < 1000 ? `${g} g` : `${(g / 1000).toFixed(1)} kg`; }
function fmtDist(km: number) { return km < 1 ? `${Math.round(km * 1000)} m` : `${km.toFixed(1)} km`; }


// ─── Leaflet map setup ────────────────────────────────────────────────────────

delete (L.Icon.Default.prototype as any)._getIconUrl;
L.Icon.Default.mergeOptions({
  iconRetinaUrl: "https://unpkg.com/leaflet@1.9.4/dist/images/marker-icon-2x.png",
  iconUrl: "https://unpkg.com/leaflet@1.9.4/dist/images/marker-icon.png",
  shadowUrl: "https://unpkg.com/leaflet@1.9.4/dist/images/marker-shadow.png",
});

function createStationIcon(color: string, isHighlighted = false, isDarkMode = false): L.DivIcon {
  const size = isHighlighted ? 14 : 9;
  const stroke = isHighlighted ? 3 : 2;
  const inner = isHighlighted ? 4 : 0;
  const svgSize = size + stroke * 2;
  const fillColor = isDarkMode ? "#12151e" : "white";
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${svgSize}" height="${svgSize}" viewBox="0 0 ${svgSize} ${svgSize}">
    <circle cx="${svgSize / 2}" cy="${svgSize / 2}" r="${size / 2}" fill="${fillColor}" stroke="${color}" stroke-width="${stroke}"/>
    ${inner > 0 ? `<circle cx="${svgSize / 2}" cy="${svgSize / 2}" r="${inner}" fill="${color}"/>` : ""}
  </svg>`;
  return L.divIcon({ html: svg, className: "", iconSize: [svgSize, svgSize], iconAnchor: [svgSize / 2, svgSize / 2] });
}

function createPinIcon(fillColor: string, isDarkMode = false): L.DivIcon {
  const strokeColor = isDarkMode ? "#12151e" : "white";
  const innerColor = isDarkMode ? "#12151e" : "white";
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="28" height="36" viewBox="0 0 28 36">
    <path d="M14 0C6.268 0 0 6.268 0 14c0 10.5 14 22 14 22S28 24.5 28 14C28 6.268 21.732 0 14 0z" fill="${fillColor}" stroke="${strokeColor}" stroke-width="2"/>
    <circle cx="14" cy="14" r="6" fill="${innerColor}"/>
  </svg>`;
  return L.divIcon({ html: svg, className: "", iconSize: [28, 36], iconAnchor: [14, 36] });
}

// ─── StationPopupContent ──────────────────────────────────────────────────────

function StationPopupContent({
  station,
  rawStations,
  trafficReports,
  onSetDeparture,
  onSetArrival,
  isDarkMode,
  map,
}: {
  station: Station;
  rawStations: Station[];
  trafficReports: TrafficReport[];
  onSetDeparture?: (name: string) => void;
  onSetArrival?: (name: string) => void;
  isDarkMode?: boolean;
  map?: L.Map;
}) {
  const [departures, setDepartures] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);

  const lines = useMemo(() => {
    const lSet = new Set<string>();
    rawStations.forEach(s => {
      if (s.name === station.name) {
        s.lines?.forEach(l => lSet.add(l));
      }
    });
    return Array.from(lSet).sort((a, b) => {
      const numA = parseInt(a.replace(/\D/g, "")) || 99;
      const numB = parseInt(b.replace(/\D/g, "")) || 99;
      return numA - numB || a.localeCompare(b);
    });
  }, [station.name, rawStations]);

  const isAccessible = useMemo(() => {
    return rawStations.some(s => s.name === station.name && s.wheelchair_boarding === 1);
  }, [station.name, rawStations]);

  const accessibleLines = useMemo(() => {
    return lines.filter(l => rawStations.some(s => s.name === station.name && s.lines?.includes(l) && s.wheelchair_boarding === 1));
  }, [station.name, lines, rawStations]);

  const stationReports = useMemo(() => {
    return trafficReports.filter(r =>
      r.impacted_objects.some(obj => {
        if (obj.type === "line") {
          return lines.includes(obj.name);
        } else {
          return obj.name.toLowerCase().includes(station.name.toLowerCase()) ||
            station.name.toLowerCase().includes(obj.name.toLowerCase());
        }
      })
    );
  }, [station.name, lines, trafficReports]);

  const fetchDepartures = useCallback(async () => {
    setLoading(true);
    try {
      const platforms = rawStations.filter(s => s.name === station.name && s.stop_id);
      const results = await Promise.all(
        platforms.map(p =>
          apiFetch<any[]>(`/api/realtime/departures?stop_id=${p.stop_id}`)
            .then((list: any[]) => list.map(d => ({ ...d, line: p.lines?.[0] || d.line })))
            .catch(() => [])
        )
      );
      const flat = results.flat();
      const sorted = flat.sort((a, b) => {
        const tA = new Date(a.expected || a.aimed).getTime();
        const tB = new Date(b.expected || b.aimed).getTime();
        return tA - tB;
      });
      setDepartures(sorted);
    } catch (err) {
      console.error(err);
    } finally {
      setLoading(false);
    }
  }, [station.name, rawStations]);

  useEffect(() => {
    fetchDepartures();
  }, [fetchDepartures]);

  const groupedDepartures = useMemo(() => {
    const groups: Record<string, any[]> = {};
    departures.forEach(d => {
      const line = d.line || "Métro";
      if (!groups[line]) groups[line] = [];
      groups[line].push(d);
    });
    return groups;
  }, [departures]);

  const getMinsRemaining = (expectedStr: string, aimedStr: string) => {
    try {
      const expected = new Date(expectedStr || aimedStr);
      const diffMs = expected.getTime() - Date.now();
      const mins = Math.max(0, Math.round(diffMs / (60 * 1000)));
      return mins;
    } catch {
      return 0;
    }
  };

  return (
    <div className="p-3 text-slate-800 dark:text-slate-200 select-none text-xs font-sans max-h-[380px] overflow-y-auto no-scrollbar">
      {/* Title */}
      <div className="flex items-start justify-between gap-2 mb-2">
        <div>
          <h3 className="font-bold text-sm text-slate-900 dark:text-white leading-tight">
            {station.name}
          </h3>
          <div className="flex items-center gap-1.5 mt-1">
            <span className="text-[10px] text-slate-500 dark:text-slate-400">PMR :</span>
            {isAccessible ? (
              <span className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full text-[9px] font-semibold bg-blue-100 dark:bg-blue-900/30 text-blue-700 dark:text-blue-400">
                <Accessibility className="w-2.5 h-2.5" /> Accessible
                {accessibleLines.map(l => (
                  <LineBadge key={l} line={l} size="sm" />
                ))}
              </span>
            ) : (
              <span className="inline-flex items-center px-1.5 py-0.5 rounded-full text-[9px] font-semibold bg-slate-100 dark:bg-slate-850 text-slate-500 dark:text-slate-400 border border-slate-200 dark:border-white/5">
                Non accessible
              </span>
            )}
          </div>
        </div>
      </div>

      {/* Transfers */}
      {lines.length > 1 && (
        <div className="mb-3 pt-2 border-t border-slate-100 dark:border-white/5">
          <span className="text-[10px] text-slate-500 dark:text-slate-400 block mb-1">Correspondances :</span>
          <div className="flex flex-wrap gap-1">
            {lines.map(l => (
              <LineBadge key={l} line={l} size="sm" />
            ))}
          </div>
        </div>
      )}

      {/* Action Buttons */}
      <div className="grid grid-cols-2 gap-2 mb-3">
        <button
          onClick={() => {
            onSetDeparture?.(station.name);
            map?.closePopup();
          }}
          className="flex items-center justify-center gap-1.5 min-h-[44px] md:min-h-0 py-2.5 md:py-2 px-3 rounded-xl md:rounded-lg border border-green-500/25 bg-green-500/10 hover:bg-green-500/20 text-green-700 dark:text-green-400 transition-all font-semibold active:scale-95 cursor-pointer"
        >
          <Navigation2 className="w-4 h-4 md:w-3.5 md:h-3.5 rotate-45 text-green-500" />
          <span>Départ</span>
        </button>
        <button
          onClick={() => {
            onSetArrival?.(station.name);
            map?.closePopup();
          }}
          className="flex items-center justify-center gap-1.5 min-h-[44px] md:min-h-0 py-2.5 md:py-2 px-3 rounded-xl md:rounded-lg border border-red-500/25 bg-red-500/10 hover:bg-red-500/20 text-red-700 dark:text-red-400 transition-all font-semibold active:scale-95 cursor-pointer"
        >
          <MapIcon className="w-4 h-4 md:w-3.5 md:h-3.5 text-red-500" />
          <span>Arrivée</span>
        </button>
      </div>

      {/* Perturbations */}
      {stationReports.length > 0 && (
        <div className="mb-3 p-2 bg-amber-500/10 dark:bg-amber-500/5 border border-amber-500/20 rounded-xl space-y-1">
          <div className="flex items-center gap-1.5 text-[10px] text-amber-700 dark:text-amber-400 font-bold">
            <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
            <span>Perturbations ({stationReports.length})</span>
          </div>
          <div className="max-h-[80px] overflow-y-auto space-y-1.5 pr-1" style={{ scrollbarWidth: "thin" }}>
            {stationReports.map((r, i) => (
              <div key={i} className="text-[10px] leading-snug border-b border-amber-500/10 pb-1 last:border-0 last:pb-0">
                <span className="text-slate-650 dark:text-slate-300">{r.title}</span>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Next Departures */}
      <div className="pt-2 border-t border-slate-100 dark:border-white/5">
        <div className="flex items-center justify-between mb-2">
          <span className="text-[10px] text-slate-500 dark:text-slate-400 uppercase tracking-wider font-bold">Prochains départs</span>
          <button onClick={fetchDepartures} disabled={loading} className="text-slate-500 hover:text-slate-800 dark:hover:text-white transition-colors p-1">
            <RefreshCw className={`w-3 h-3 ${loading ? "animate-spin" : ""}`} />
          </button>
        </div>

        {loading ? (
          <div className="flex items-center justify-center gap-1.5 py-4 text-slate-500 dark:text-slate-400">
            <Loader2 className="w-4 h-4 animate-spin" />
            <span>Chargement des horaires…</span>
          </div>
        ) : Object.keys(groupedDepartures).length === 0 ? (
          <div className="text-center py-4 text-slate-500 dark:text-slate-400">
            Aucun départ imminent trouvé
          </div>
        ) : (
          <div className="space-y-3 max-h-[160px] overflow-y-auto pr-1" style={{ scrollbarWidth: "thin" }}>
            {Object.entries(groupedDepartures).map(([line, list]) => (
              <div key={line} className="space-y-1">
                <div className="flex items-center gap-1.5 border-b border-slate-100 dark:border-white/5 pb-0.5">
                  <LineBadge line={line} size="sm" />
                </div>
                <div className="space-y-1 pl-1">
                  {list.slice(0, 4).map((d, i) => {
                    const mins = getMinsRemaining(d.expected, d.aimed);
                    return (
                      <div key={i} className="flex items-center justify-between text-[11px] py-0.5">
                        <span className="font-medium text-slate-900 dark:text-slate-200 truncate max-w-[170px]">
                          {d.destination}
                        </span>
                        <span className="font-mono font-bold text-blue-600 dark:text-blue-400 shrink-0">
                          {mins === 0 ? "à l'approche" : `${mins} min`}
                        </span>
                      </div>
                    );
                  })}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

// ─── CustomMap ────────────────────────────────────────────────────────────────

interface MapProps {
  route: RouteDetail | null;
  stations: Station[];
  rawStations: Station[];
  edges: GraphEdge[];
  isDarkMode?: boolean;
  addressResult?: AddressRouteResponse | null;
  isMobile?: boolean;
  focusedStation?: Station | null;
  onFocusedStationClear?: () => void;
  onSetDeparture?: (name: string) => void;
  onSetArrival?: (name: string) => void;
  onMapBackgroundClick?: () => void;
  trafficReports?: TrafficReport[];
}

function CustomMap({
  route,
  addressResult,
  stations,
  rawStations,
  edges,
  isDarkMode,
  isMobile,
  focusedStation,
  onFocusedStationClear,
  onSetDeparture,
  onSetArrival,
  onMapBackgroundClick,
  trafficReports = [],
}: MapProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const mapRef = useRef<L.Map | null>(null);
  const networkLayerRef = useRef<L.LayerGroup | null>(null);
  const routeLayerRef = useRef<L.LayerGroup | null>(null);
  const initializedRef = useRef(false);
  const [mapReady, setMapReady] = useState(false);
  const [currentZoom, setCurrentZoom] = useState(14);
  const lastRouteSignatureRef = useRef<string>("");
  const lastSearchSignatureRef = useRef<string>("");
  const hasCenteredRef = useRef(false);
  const lastFocusedStationIdRef = useRef<string | null>(null);

  const bindStationPopup = useCallback((marker: L.Layer, stationName: string, lat: number, lon: number) => {
    marker.on("click", (e) => {
      L.DomEvent.stopPropagation(e as any);
      const map = mapRef.current;
      if (!map) return;

      // Close tooltip immediately on click
      if ((marker as any).closeTooltip) {
        (marker as any).closeTooltip();
      }

      // Center map exactly on station coordinate
      map.setView([lat, lon], map.getZoom(), { animate: true });

      // Track active station popup
      (map as any).activePopupStationName = stationName;

      const s: Station = { id: stationName, name: stationName, lat, lon };
      const popupDiv = document.createElement("div");
      const root = createRoot(popupDiv);
      root.render(
        <StationPopupContent
          station={s}
          rawStations={rawStations}
          trafficReports={trafficReports}
          onSetDeparture={onSetDeparture}
          onSetArrival={onSetArrival}
          isDarkMode={isDarkMode}
          map={map}
        />
      );
      const popupMaxW = isMobile ? Math.min(340, window.innerWidth - 28) : 380;
      const popupMinW = isMobile ? Math.min(260, popupMaxW) : 340;
      L.popup({ className: "custom-leaflet-popup", minWidth: popupMinW, maxWidth: popupMaxW, offset: [0, -4] })
        .setLatLng([lat, lon])
        .setContent(popupDiv)
        .openOn(map);

      map.on("popupclose", (closeEvent) => {
        if (closeEvent.popup.getContent() === popupDiv) {
          if ((map as any).activePopupStationName === stationName) {
            (map as any).activePopupStationName = null;
          }
          setTimeout(() => {
            try { root.unmount(); } catch (err) { }
          }, 100);
        }
      });
    });
  }, [rawStations, trafficReports, onSetDeparture, onSetArrival, isDarkMode]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    const handleZoom = () => {
      setCurrentZoom(map.getZoom());
    };
    const handleMapClick = () => {
      onMapBackgroundClick?.();
    };
    map.on("zoomend", handleZoom);
    map.on("click", handleMapClick);
    return () => {
      map.off("zoomend", handleZoom);
      map.off("click", handleMapClick);
    };
  }, [mapReady, onMapBackgroundClick]);

  const stationById = useMemo(
    () => Object.fromEntries(rawStations.filter(s => s && s.id).map(s => [s.id, s])),
    [rawStations],
  );

  const stationAccessibilityKeys = useMemo(() => {
    const keys = new Set<string>();
    rawStations.forEach(s => {
      if (s && s.name && s.wheelchair_boarding === 1) {
        const line = s.lines?.[0] || "";
        keys.add(`${s.name}::${line}`);
      }
    });
    return keys;
  }, [rawStations]);

  const isStationAccessibleOnLine = useCallback((name: string, line?: string) => {
    if (!line) {
      return rawStations.some(s => s && s.name === name && s.wheelchair_boarding === 1);
    }
    return stationAccessibilityKeys.has(`${name}::${line}`);
  }, [rawStations, stationAccessibilityKeys]);

  useEffect(() => {
    const container = containerRef.current;
    if (!container || initializedRef.current) return;
    initializedRef.current = true;

    const map = L.map(container, { center: [48.856, 2.352], zoom: 14, minZoom: 11, zoomControl: true, preferCanvas: true });
    const cartoKey = (import.meta.env.VITE_CARTO_API_KEY || "").trim();
    const getTileUrl = (dark: boolean) =>
      cartoKey
        ? `https://{s}.basemaps.cartocdn.com/${dark ? "dark_all" : "light_all"}/{z}/{x}/{y}{r}.png?key=${encodeURIComponent(cartoKey)}`
        : "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
    const tileLayer = L.tileLayer(getTileUrl(isDarkMode), {
      attribution: cartoKey
        ? '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> &copy; <a href="https://carto.com/attributions">CARTO</a>'
        : '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
      ...(cartoKey ? { subdomains: "abcd" } : { className: "osm-tile-layer" }),
      maxZoom: 19,
    }).addTo(map);
    (map as any)._tileLayer = tileLayer;
    (map as any)._getTileUrl = getTileUrl;

    networkLayerRef.current = L.layerGroup().addTo(map);
    routeLayerRef.current = L.layerGroup().addTo(map);
    mapRef.current = map;
    requestAnimationFrame(() => { map.invalidateSize({ animate: false }); setMapReady(true); });

    return () => {
      initializedRef.current = false;
      map.remove();
      mapRef.current = null; networkLayerRef.current = null; routeLayerRef.current = null;
      setMapReady(false);
    };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const map = mapRef.current as any;
    if (map && map._tileLayer && map._getTileUrl) {
      map._tileLayer.setUrl(map._getTileUrl(isDarkMode));
    }
  }, [isDarkMode]);

  useEffect(() => {
    const map = mapRef.current;
    const netLayer = networkLayerRef.current;
    if (!map || !netLayer) return;
    netLayer.clearLayers();
    if (route || stations.length === 0) return;

    const displayedKeys = new Set(stations.map(s => `${s.name}::${s.lines?.[0] || ""}`));
    const drawnPairs = new Set<string>();

    edges.forEach(e => {
      const s = stationById[e.source];
      const t = stationById[e.target];
      if (!s || !t || !s.lat || !t.lat || s.lat === 0 || t.lat === 0) return;
      const sKey = `${s.name}::${s.lines?.[0] || ""}`;
      const tKey = `${t.name}::${t.lines?.[0] || ""}`;
      if (!displayedKeys.has(sKey) || !displayedKeys.has(tKey)) return;
      const isTransfer = e.edge_type === "transfer" || e.edge_type === "walk" || s.name === t.name;
      const pairKey = isTransfer
        ? [s.name, t.name, s.lines?.[0] || "", t.lines?.[0] || ""].sort().join(" <-> ")
        : [s.name, t.name, e.line].sort().join(" <-> ");
      if (drawnPairs.has(pairKey)) return;
      drawnPairs.add(pairKey);
      const color = isTransfer
        ? (isDarkMode ? "#475569" : "#94a3b8")
        : getLineBg(e.line);

      // Calcul dynamique de l'épaisseur de ligne selon le niveau de zoom
      const weight = isTransfer
        ? Math.max(0.8, (currentZoom - 10) * 0.5)
        : Math.max(1.2, (currentZoom - 10) * 0.9);

      const opacity = 0.75;
      const dashArray = isTransfer ? "3, 3" : undefined;
      L.polyline([[s.lat, s.lon], [t.lat, t.lon]], { color, weight, opacity, dashArray }).addTo(netLayer);
    });

    const validStations = stations.filter(s => s && s.lat && s.lon && Math.abs(s.lat) > 0.001);
    validStations.forEach(s => {
      const color = s.lines?.[0] ? getLineBg(s.lines[0]) : "#64748b";

      // Calcul dynamique du rayon et de la bordure du marqueur station
      const radius = Math.max(1.8, currentZoom - 9.5);
      const markerStroke = Math.max(1, currentZoom - 12);

      const marker = L.circleMarker([s.lat, s.lon], {
        radius: radius,
        fillColor: isDarkMode ? "#12151e" : "#ffffff",
        color: color,
        weight: markerStroke,
        fillOpacity: 1,
      });
      if (!isMobile) {
        const sortedLines = [...(s.lines ?? [])].sort((a, b) => {
          const numA = parseInt(a.replace(/\D/g, "")) || 99;
          const numB = parseInt(b.replace(/\D/g, "")) || 99;
          return numA - numB || a.localeCompare(b);
        });
        const badgesHtml = sortedLines
          .map(line => renderToStaticMarkup(<LineBadge line={line} size="sm" />))
          .join(" ");
        const accessIcon = s.wheelchair_boarding === 1
          ? renderToStaticMarkup(<Accessibility className="inline-block w-3.5 h-3.5 ml-1 align-middle text-blue-500 dark:text-sky-400" />)
          : "";
        const tooltipHtml = `<span style="display:inline-flex;align-items:center;gap:4px;">${badgesHtml}<span style="vertical-align:middle;">${s.name}${accessIcon}</span></span>`;
        marker.bindTooltip(tooltipHtml, { permanent: false, direction: "top", offset: [0, -4], className: "custom-tooltip" });
        marker.on("tooltipopen", () => {
          const map = mapRef.current;
          if (map && (map as any).activePopupStationName === s.name) {
            marker.closeTooltip();
          }
        });
      }
      bindStationPopup(marker, s.name, s.lat, s.lon);
      marker.addTo(netLayer);
    });
    if (validStations.length > 0 && !hasCenteredRef.current) {
      hasCenteredRef.current = true;
      const paddingTL: L.PointExpression = [20, 20];
      const paddingBR: L.PointExpression = isMobile ? [20, window.innerHeight * 0.45] : [20, 20];
      const bounds = L.latLngBounds(validStations.map(s => [s.lat, s.lon] as L.LatLngTuple));
      map.fitBounds(bounds, {
        paddingTopLeft: paddingTL,
        paddingBottomRight: paddingBR,
        maxZoom: 15,
        animate: false
      });
      const zoom = isMobile ? 1 : 2;
      const panY = isMobile ? -500 : -700;
      map.setZoom(map.getZoom() + zoom, { animate: false });
      map.panBy([0, panY], { animate: false });
    }
  }, [mapReady, route, addressResult, stations, edges, stationById, isDarkMode, isMobile, currentZoom]);

  useEffect(() => {
    const map = mapRef.current;
    const routeLayer = routeLayerRef.current;
    if (!map || !routeLayer) return;

    routeLayer.clearLayers();

    // Aucun itinéraire métro
    if (!route) {
      lastRouteSignatureRef.current = "";
      const firstOpt = addressResult?.options?.[0];
      if (firstOpt) {
        const searchSignature = `${addressResult.origin_address}-${addressResult.destination_address}`;
        const searchChanged = searchSignature !== lastSearchSignatureRef.current;
        lastSearchSignatureRef.current = searchSignature;

        const originCoords: L.LatLngTuple = [firstOpt.origin_lat, firstOpt.origin_lon];
        const originLabel = firstOpt.origin_label || addressResult.origin_address || "";
        const destCoords: L.LatLngTuple = [firstOpt.destination_lat, firstOpt.destination_lon];
        const destLabel = firstOpt.destination_label || addressResult.destination_address || "";

        // Origin Pin
        L.marker(originCoords, {
          icon: createPinIcon("#22c55e", isDarkMode),
          title: originLabel,
          zIndexOffset: 1000,
        })
          .bindTooltip(originLabel, {
            permanent: false,
            direction: "top",
            className: "custom-tooltip",
          })
          .addTo(routeLayer);

        // Destination Pin
        L.marker(destCoords, {
          icon: createPinIcon("#f97316", isDarkMode),
          title: destLabel,
          zIndexOffset: 1000,
        })
          .bindTooltip(destLabel, {
            permanent: false,
            direction: "top",
            className: "custom-tooltip",
          })
          .addTo(routeLayer);

        if (searchChanged) {
          const bounds = L.latLngBounds([originCoords, destCoords]);
          const paddingTL: L.PointExpression = [40, 40];
          const paddingBR: L.PointExpression = isMobile
            ? [40, window.innerHeight * 0.45]
            : [40, 40];

          map.fitBounds(bounds, {
            paddingTopLeft: paddingTL,
            paddingBottomRight: paddingBR,
            maxZoom: 15,
            animate: true,
          });
        }
      } else {
        lastSearchSignatureRef.current = "";
      }
      return;
    }

    const currentSignature = `${route.steps[0]?.from_station}-${route.steps[route.steps.length - 1]?.to_station}-${route.option_index}`;
    const routeChanged = currentSignature !== lastRouteSignatureRef.current;
    lastRouteSignatureRef.current = currentSignature;

    const allPts: L.LatLngTuple[] = [];

    route.steps.forEach((step) => {
      if (!step.geometry || step.geometry.length < 2) return;

      const isTransfer = step.type === "transfer" || step.type === "walk";

      const color = isTransfer
        ? (isDarkMode ? "#64748b" : "#94a3b8")
        : (step.line ? getLineBg(step.line) : "#94a3b8");

      const latlngs = step.geometry.map(
        ([lat, lon]) => [lat, lon] as L.LatLngTuple
      );

      latlngs.forEach((p) => allPts.push(p));

      const weight = isTransfer
        ? Math.max(0.8, (currentZoom - 10) * 0.5)
        : Math.max(1.2, (currentZoom - 10) * 0.9);

      if (isTransfer) {
        L.polyline(latlngs, {
          color: "#000",
          weight: weight,
          opacity: 0.1,
          lineCap: "round",
          lineJoin: "round",
        }).addTo(routeLayer);

        L.polyline(latlngs, {
          color,
          weight: weight,
          opacity: 0.9,
          dashArray: "5, 5",
          lineCap: "round",
          lineJoin: "round",
        }).addTo(routeLayer);
      } else {
        L.polyline(latlngs, {
          color: "#000",
          weight: weight,
          opacity: 0.25,
          lineCap: "round",
          lineJoin: "round",
        }).addTo(routeLayer);

        L.polyline(latlngs, {
          color,
          weight: weight,
          opacity: 0.95,
          lineCap: "round",
          lineJoin: "round",
        }).addTo(routeLayer);
      }

      step.stops?.forEach((stopName, idx) => {
        const coords = step.geometry?.[idx];
        if (!coords) return;

        const isAcc = isStationAccessibleOnLine(stopName, step.line);
        const displayName = isAcc
          ? `${stopName} ${renderToStaticMarkup(<Accessibility className="inline-block w-3.5 h-3.5 ml-1 align-middle text-blue-500 dark:text-sky-400" />)}`
          : stopName;

        const marker = L.marker(coords, {
          icon: createStationIcon(
            step.line ? getLineBg(step.line) : "#94a3b8",
            false,
            isDarkMode
          ),
          title: stopName,
          zIndexOffset: 200,
        });
        marker.bindTooltip(displayName, {
          permanent: false,
          direction: "top",
          offset: [0, -6],
          className: "custom-tooltip",
        });
        marker.on("tooltipopen", () => {
          const map = mapRef.current;
          if (map && (map as any).activePopupStationName === stopName) {
            marker.closeTooltip();
          }
        });
        bindStationPopup(marker, stopName, coords[0], coords[1]);
        marker.addTo(routeLayer);
      });
    });

    const firstStep = route.steps[0];
    const lastStep = route.steps[route.steps.length - 1];

    const firstOpt = addressResult?.options?.[0];

    // Origin Pin
    const og = firstStep?.geometry?.length ? firstStep.geometry[0] : null;
    const originCoords: L.LatLngTuple | null = (og as L.LatLngTuple | null);
    const originLabel = firstStep?.from_station || firstOpt?.origin_label || "";

    if (originCoords) {
      const firstLine = (firstStep?.type === "transit") ? firstStep.line : undefined;
      const isAcc = isStationAccessibleOnLine(originLabel, firstLine);
      const displayName = isAcc
        ? `${originLabel} ${renderToStaticMarkup(<Accessibility className="inline-block w-3.5 h-3.5 ml-1 align-middle text-blue-500 dark:text-sky-400" />)}`
        : originLabel;
      L.marker(originCoords, {
        icon: createPinIcon("#22c55e", isDarkMode),
        title: originLabel,
        zIndexOffset: 1000,
      })
        .bindTooltip(displayName, {
          permanent: false,
          direction: "top",
          className: "custom-tooltip",
        })
        .addTo(routeLayer);
    }

    // Destination Pin
    const dg = lastStep?.geometry?.length ? lastStep.geometry[lastStep.geometry.length - 1] : null;
    const destCoords: L.LatLngTuple | null = (dg as L.LatLngTuple | null);
    const destLabel = lastStep?.to_station || firstOpt?.destination_label || "";

    if (destCoords) {
      const lastLine = (lastStep?.type === "transit") ? lastStep.line : undefined;
      const isAcc = isStationAccessibleOnLine(destLabel, lastLine);
      const displayName = isAcc
        ? `${destLabel} ${renderToStaticMarkup(<Accessibility className="inline-block w-3.5 h-3.5 ml-1 align-middle text-blue-500 dark:text-sky-400" />)}`
        : destLabel;
      L.marker(destCoords, {
        icon: createPinIcon("#f97316", isDarkMode),
        title: destLabel,
        zIndexOffset: 1000,
      })
        .bindTooltip(displayName, {
          permanent: false,
          direction: "top",
          className: "custom-tooltip",
        })
        .addTo(routeLayer);
    }

    if (allPts.length > 0 && routeChanged) {
      const paddingTL: L.PointExpression = [40, 40];
      const paddingBR: L.PointExpression = isMobile
        ? [40, window.innerHeight * 0.45]
        : [40, 40];

      map.fitBounds(L.latLngBounds(allPts), {
        paddingTopLeft: paddingTL,
        paddingBottomRight: paddingBR,
        maxZoom: 16,
        animate: true,
      });
    }
  }, [
    mapReady,
    route,
    addressResult,
    stations,
    isDarkMode,
    isMobile,
  ]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map || !focusedStation || !focusedStation.lat || !focusedStation.lon) {
      lastFocusedStationIdRef.current = null;
      return;
    }

    if (lastFocusedStationIdRef.current === focusedStation.id) {
      return;
    }
    lastFocusedStationIdRef.current = focusedStation.id;

    map.flyTo([focusedStation.lat, focusedStation.lon], 16, {
      animate: true,
      duration: 1.5
    });

    const openPopupAfterFly = () => {
      const popupDiv = document.createElement("div");
      const root = createRoot(popupDiv);
      root.render(
        <StationPopupContent
          station={focusedStation}
          rawStations={rawStations}
          trafficReports={trafficReports}
          onSetDeparture={onSetDeparture}
          onSetArrival={onSetArrival}
          isDarkMode={isDarkMode}
          map={map}
        />
      );
      (map as any).activePopupStationName = focusedStation.name;

      const popupMaxW = isMobile ? Math.min(340, window.innerWidth - 28) : 380;
      const popupMinW = isMobile ? Math.min(260, popupMaxW) : 340;
      L.popup({ className: "custom-leaflet-popup", minWidth: popupMinW, maxWidth: popupMaxW, offset: [0, -4] })
        .setLatLng([focusedStation.lat, focusedStation.lon])
        .setContent(popupDiv)
        .openOn(map);

      map.on("popupclose", (closeEvent) => {
        if (closeEvent.popup.getContent() === popupDiv) {
          if ((map as any).activePopupStationName === focusedStation.name) {
            (map as any).activePopupStationName = null;
          }
          onFocusedStationClear?.();
          lastFocusedStationIdRef.current = null;
          setTimeout(() => {
            try { root.unmount(); } catch (err) { }
          }, 100);
        }
      });
    };

    map.once("moveend", openPopupAfterFly);
  }, [focusedStation, rawStations, trafficReports, onSetDeparture, onSetArrival, isDarkMode, onFocusedStationClear]);

  return <div ref={containerRef} style={{ width: "100%", height: "100%", background: isDarkMode ? "#0e1118" : "#f1f5f9", minHeight: 0 }} />;
}

// ─── LineBadge ────────────────────────────────────────────────────────────────

function LineBadge({ line, size = "sm" }: { line: string; size?: "sm" | "md" | "lg" }) {
  const { bg, text } = getLineColor(line);
  const label = lineKey(line);
  // Les RER ont un label d'une seule lettre majuscule A–E → carré aux coins arrondis
  const isRer = /^[A-E]$/.test(label);
  const shape = isRer ? "rounded-md" : "rounded-full";
  const cls = size === "lg" ? "w-8 h-8 text-sm" : size === "md" ? "w-6 h-6 text-xs" : "w-5 h-5 text-[10px]";
  return (
    <span
      className={`select-none inline-flex items-center justify-center font-bold ${shape} shrink-0 leading-none ${cls}`}
      style={{
        backgroundColor: bg,
        color: text,
        fontFamily: "'Parisine STD', 'Parisine', 'Helvetica Neue', Arial, sans-serif",
      }}
    >
      {label}
    </span>
  );
}

// ─── MapStationSearch ──────────────────────────────────────────────────────────

function MapStationSearch({ stations, onSelect, inlineMobile = false }: {
  stations: Station[];
  onSelect: (s: Station) => void;
  inlineMobile?: boolean;
}) {
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const portalInputRef = useRef<HTMLInputElement>(null);
  const isMobile = useIsMobile();
  const isMobileFullscreen = isMobile && open;
  const vv = useVisualViewport(isMobileFullscreen);

  const uniqueStations = useMemo(() => {
    const byName = new Map<string, Station>();
    for (const s of stations) {
      const existing = byName.get(s.name);
      if (existing) {
        const mergedLines = Array.from(new Set([...(existing.lines || []), ...(s.lines || [])]));
        byName.set(s.name, {
          ...existing,
          lines: mergedLines,
          wheelchair_boarding: existing.wheelchair_boarding === 1 || s.wheelchair_boarding === 1 ? 1 : 0,
        });
      } else {
        byName.set(s.name, { ...s, lines: [...(s.lines || [])] });
      }
    }
    return Array.from(byName.values());
  }, [stations]);

  const popularStations = useMemo(() => {
    const byName = new Map(uniqueStations.map(s => [s.name.toLowerCase(), s]));
    return POPULAR_STATION_NAMES
      .map(name => byName.get(name.toLowerCase()))
      .filter((s): s is Station => Boolean(s))
      .slice(0, 6);
  }, [uniqueStations]);

  const matches = useMemo(() => {
    if (!query.trim()) return [];
    return uniqueStations
      .map(s => ({ station: s, score: getSearchScore(s, query) }))
      .filter(x => x.score > 0)
      .sort((a, b) => b.score - a.score)
      .map(x => x.station)
      .slice(0, 7);
  }, [uniqueStations, query]);

  useEffect(() => {
    if (isMobileFullscreen) {
      const id = requestAnimationFrame(() => portalInputRef.current?.focus());
      return () => cancelAnimationFrame(id);
    }
  }, [isMobileFullscreen]);

  useEffect(() => {
    if (isMobileFullscreen) return;
    const handler = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    document.addEventListener("mousedown", handler);
    return () => document.removeEventListener("mousedown", handler);
  }, [isMobileFullscreen]);

  const handleSelectStation = (s: Station) => {
    onSelect(s);
    setQuery(s.name);
    setOpen(false);
  };

  const mobilePortal = isMobileFullscreen && typeof document !== "undefined"
    ? createPortal(
      <div
        className="fixed left-0 right-0 z-[3000] bg-white dark:bg-[#12151e] flex flex-col"
        style={{
          top: vv ? `${vv.offsetTop}px` : 0,
          height: vv ? `${vv.height}px` : "100dvh",
        }}
      >
        <div className="safe-top px-3 pb-3 border-b border-slate-200/80 dark:border-white/10 shrink-0 bg-white dark:bg-[#12151e]">
          <div className="flex items-center gap-2">
            <button
              onClick={() => setOpen(false)}
              className="w-11 h-11 flex items-center justify-center rounded-xl text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-white/10 active:scale-95 transition-all shrink-0"
              type="button"
              aria-label="Fermer la recherche"
            >
              <ChevronLeft className="w-6 h-6" />
            </button>
            <div className="flex items-center gap-2 bg-slate-100 dark:bg-[#1e2433] border border-slate-200 dark:border-white/10 focus-within:border-blue-500/60 rounded-xl px-3.5 h-12 flex-1">
              <Search className="w-4 h-4 text-slate-500 shrink-0" />
              <input
                ref={portalInputRef}
                value={query}
                onChange={e => setQuery(e.target.value)}
                placeholder="Rechercher une station sur la carte…"
                enterKeyHint="search"
                autoComplete="off"
                autoCorrect="off"
                className="bg-transparent outline-none text-base text-slate-900 dark:text-white placeholder:text-slate-500 dark:placeholder:text-slate-400 w-full"
              />
              {query && (
                <button
                  onClick={() => { setQuery(""); portalInputRef.current?.focus(); }}
                  type="button"
                  aria-label="Effacer"
                  className="w-9 h-9 -mr-1.5 flex items-center justify-center rounded-lg text-slate-500 hover:text-slate-800 dark:hover:text-white shrink-0"
                >
                  <X className="w-4 h-4" />
                </button>
              )}
            </div>
          </div>
        </div>

        <div className="flex-1 overflow-y-auto overscroll-contain px-2 py-2 divide-y divide-slate-100 dark:divide-white/5">
          {!query.trim() ? (
            popularStations.length > 0 && (
              <div>
                <div className="px-3 py-2 text-[11px] font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
                  Stations principales
                </div>
                {popularStations.map(s => (
                  <button
                    key={s.id}
                    type="button"
                    onClick={() => handleSelectStation(s)}
                    className="w-full min-h-[52px] text-left px-3 py-2.5 rounded-xl active:bg-slate-100 dark:active:bg-white/10 transition-colors flex items-center justify-between gap-2"
                  >
                    <span className="font-medium text-sm text-slate-900 dark:text-white flex items-center gap-2 truncate">
                      <Train className="w-4 h-4 text-slate-400 shrink-0" />
                      <span className="truncate">{s.name}</span>
                      {s.wheelchair_boarding === 1 && (
                        <Accessibility className="w-3.5 h-3.5 text-blue-500 dark:text-sky-400 shrink-0" />
                      )}
                    </span>
                    <div className="flex gap-1 shrink-0">
                      {s.lines?.slice(0, 4).map(l => <LineBadge key={l} line={l} size="sm" />)}
                    </div>
                  </button>
                ))}
              </div>
            )
          ) : matches.length > 0 ? (
            matches.map(s => (
              <button
                key={s.id}
                type="button"
                onClick={() => handleSelectStation(s)}
                className="w-full min-h-[52px] text-left px-3 py-2.5 active:bg-slate-100 dark:active:bg-white/10 transition-colors flex items-center justify-between gap-2"
              >
                <span className="font-medium text-sm text-slate-900 dark:text-white flex items-center gap-2 truncate">
                  <Train className="w-4 h-4 text-blue-500 shrink-0" />
                  <span className="truncate">{s.name}</span>
                  {s.wheelchair_boarding === 1 && (
                    <Accessibility className="w-3.5 h-3.5 text-blue-500 dark:text-sky-400 shrink-0" />
                  )}
                </span>
                <div className="flex gap-1 shrink-0">
                  {s.lines?.slice(0, 4).map(l => <LineBadge key={l} line={l} size="sm" />)}
                </div>
              </button>
            ))
          ) : (
            <div className="py-12 px-4 text-center text-sm text-slate-500 dark:text-slate-400">
              Aucune station trouvée pour « {query} »
            </div>
          )}
        </div>
      </div>,
      document.body
    )
    : null;

  return (
    <>
      <div
        ref={ref}
        className={
          inlineMobile
            ? "flex-1 min-w-0 md:flex-none md:absolute md:top-4 md:left-1/2 md:-translate-x-1/2 md:w-96 z-[1000] pointer-events-auto"
            : "absolute top-4 left-1/2 -translate-x-1/2 w-[90vw] md:w-96 z-[1000] pointer-events-auto"
        }
      >
        <div
          onClick={() => { if (isMobile) setOpen(true); }}
          className="flex items-center gap-2 bg-white/95 dark:bg-[#12151e]/95 shadow-lg border border-slate-200/80 dark:border-white/10 rounded-xl px-3.5 h-11 md:h-auto md:px-3 md:py-2.5 backdrop-blur-md w-full cursor-text"
        >
          <Search className="w-4 h-4 text-slate-500 shrink-0" />
          <input
            value={query}
            readOnly={isMobile}
            onChange={e => { setQuery(e.target.value); setOpen(true); }}
            onFocus={() => setOpen(true)}
            placeholder={isMobile ? "Explorer une station…" : "Rechercher une station sur la carte..."}
            className="bg-transparent outline-none text-sm text-slate-900 dark:text-white placeholder:text-slate-500 dark:placeholder:text-slate-400 w-full truncate"
          />
          {query && (
            <button
              type="button"
              onClick={e => { e.stopPropagation(); setQuery(""); setOpen(false); }}
              aria-label="Effacer"
              className="text-slate-500 hover:text-slate-700 dark:hover:text-slate-300 shrink-0 p-1"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          )}
        </div>
        {!isMobile && open && matches.length > 0 && (
          <div className="absolute top-full left-0 right-0 mt-1 bg-white/95 dark:bg-[#12151e]/95 border border-slate-200/80 dark:border-white/10 rounded-xl shadow-xl max-h-60 overflow-y-auto z-[1001] divide-y divide-slate-100 dark:divide-white/5 backdrop-blur-md">
            {matches.map(s => (
              <button
                key={s.id}
                onMouseDown={e => {
                  e.preventDefault();
                  handleSelectStation(s);
                }}
                className="w-full text-left px-4 py-2.5 text-sm hover:bg-slate-50 dark:hover:bg-white/5 transition-colors flex items-center justify-between cursor-pointer"
              >
                <span className="font-medium text-slate-900 dark:text-white flex items-center gap-1.5">
                  {s.name}
                  {s.wheelchair_boarding === 1 && (
                    <Accessibility className="w-3.5 h-3.5 text-blue-500 dark:text-sky-400 shrink-0" />
                  )}
                </span>
                <div className="flex gap-1 shrink-0">
                  {s.lines?.slice(0, 4).map(l => (
                    <LineBadge key={l} line={l} size="sm" />
                  ))}
                </div>
              </button>
            ))}
          </div>
        )}
      </div>
      {mobilePortal}
    </>
  );
}

// ─── Search score ─────────────────────────────────────────────────────────────

function getSearchScore(station: Station, query: string): number {
  const cleanText = (str: string) =>
    str.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().replace(/[^a-z0-9\s]/g, " ").replace(/\s+/g, " ").trim();
  const normName = cleanText(station.name);
  let normQuery = cleanText(query).replace(/\bst\b/g, "saint");
  if (!normQuery) return 0;
  let score = 0;
  if (normName === normQuery) score += 10000;
  else if (normName.startsWith(normQuery)) score += 5000;
  else if (normName.includes(" " + normQuery)) score += 2000;
  else {
    const strip = (s: string) => s.replace(/\s+/g, "");
    const sn = strip(normName), sq = strip(normQuery);
    if (sn.includes(sq)) { score += 500; if (sn.startsWith(sq)) score += 200; }
  }
  if (score > 0) score += (station.lines?.length || 0) * 10;
  return score;
}

// ─── StationInput ─────────────────────────────────────────────────────────────

// ─── SmartInput ───────────────────────────────────────────────────────────────
// Accepte à la fois les noms de stations (autocomplétion) et les adresses libres.
function SmartInput({ value, onChange, placeholder, stations, icon, label }: {
  value: string;
  onChange: (v: string) => void;
  placeholder: string;
  stations: Station[];
  icon: React.ReactNode;
  label?: string;
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState(value);
  const [recentSearches, setRecentSearches] = useState<string[]>([]);
  const ref = useRef<HTMLDivElement>(null);
  const portalInputRef = useRef<HTMLInputElement>(null);

  // States pour l'autocomplétion d'adresses
  const [addressMatches, setAddressMatches] = useState<any[]>([]);
  const [loadingSuggestions, setLoadingSuggestions] = useState(false);
  const [geolocating, setGeolocating] = useState(false);

  const isMobile = useIsMobile();
  const isMobileFullscreen = isMobile && open;
  const vv = useVisualViewport(isMobileFullscreen);

  useEffect(() => { setQuery(value); }, [value]);

  useEffect(() => {
    if (open) {
      setRecentSearches(getRecentSearches());
    }
  }, [open]);

  useEffect(() => {
    if (isMobileFullscreen) {
      const id = requestAnimationFrame(() => portalInputRef.current?.focus());
      return () => cancelAnimationFrame(id);
    }
  }, [isMobileFullscreen]);

  // Deduplicate by station name so each station appears once with all its lines
  const uniqueStations = useMemo(() => {
    const byName = new Map<string, Station>();
    for (const s of stations) {
      const existing = byName.get(s.name);
      if (existing) {
        const mergedLines = Array.from(new Set([...(existing.lines || []), ...(s.lines || [])]));
        byName.set(s.name, {
          ...existing,
          lines: mergedLines,
          wheelchair_boarding: existing.wheelchair_boarding === 1 || s.wheelchair_boarding === 1 ? 1 : 0,
        });
      } else {
        byName.set(s.name, { ...s, lines: [...(s.lines || [])] });
      }
    }
    return Array.from(byName.values());
  }, [stations]);

  const popularStations = useMemo(() => {
    const byName = new Map(uniqueStations.map(s => [s.name.toLowerCase(), s]));
    return POPULAR_STATION_NAMES
      .map(name => byName.get(name.toLowerCase()))
      .filter((s): s is Station => Boolean(s))
      .slice(0, 6);
  }, [uniqueStations]);

  const stationMatches = useMemo(() => {
    if (!query.trim()) return [];
    return uniqueStations
      .map(s => ({ station: s, score: getSearchScore(s, query) }))
      .filter(x => x.score > 0)
      .sort((a, b) => b.score - a.score)
      .map(x => x.station)
      .slice(0, 6);
  }, [uniqueStations, query]);

  // Hook d'autocomplétion des adresses avec debounce
  useEffect(() => {
    if (!query.trim() || query.length < 3) {
      setAddressMatches([]);
      setLoadingSuggestions(false);
      return;
    }

    const delayDebounceFn = setTimeout(async () => {
      setLoadingSuggestions(true);
      try {
        const matches = await api.autocomplete(query);
        setAddressMatches(matches);
      } catch (err) {
        console.error("[AUTOCOMPLETE] Error fetching suggestions:", err);
      } finally {
        setLoadingSuggestions(false);
      }
    }, 250);

    return () => clearTimeout(delayDebounceFn);
  }, [query]);

  const commitSelection = useCallback((selectedValue: string) => {
    setQuery(selectedValue);
    onChange(selectedValue);
    saveRecentSearch(selectedValue);
    setOpen(false);
  }, [onChange]);

  const geolocalize = async () => {
    if (!navigator.geolocation) {
      alert("La géolocalisation n'est pas supportée par votre navigateur.");
      return;
    }
    setGeolocating(true);
    navigator.geolocation.getCurrentPosition(
      async (position) => {
        try {
          const { latitude, longitude } = position.coords;
          const res = await api.reverseGeocode(latitude, longitude);
          if (res && res.label) {
            commitSelection(res.label);
          }
        } catch (err) {
          console.error("Erreur de géocodage inverse :", err);
          alert("Impossible de déterminer l'adresse de votre position actuelle.");
        } finally {
          setGeolocating(false);
        }
      },
      (error) => {
        console.error("Erreur de géolocalisation :", error);
        alert("Accès à la position refusé ou indisponible.");
        setGeolocating(false);
      },
      { enableHighAccuracy: true, timeout: 10000, maximumAge: 0 }
    );
  };

  useEffect(() => {
    if (isMobileFullscreen) return;
    const handler = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", handler);
    return () => document.removeEventListener("mousedown", handler);
  }, [isMobileFullscreen]);

  const clear = () => { setQuery(""); onChange(""); setAddressMatches([]); };

  const hasQuery = query.trim().length > 0;
  const hasAnyMatches = stationMatches.length > 0 || addressMatches.length > 0;

  // Fullscreen portal on mobile: escapes bottom-sheet transform & overflow-hidden,
  // and tracks visualViewport so suggestions stay visible above the virtual keyboard.
  const mobilePortal = isMobileFullscreen && typeof document !== "undefined"
    ? createPortal(
      <div
        className="fixed left-0 right-0 z-[3000] bg-white dark:bg-[#12151e] flex flex-col"
        style={{
          top: vv ? `${vv.offsetTop}px` : 0,
          height: vv ? `${vv.height}px` : "100dvh",
        }}
      >
        {/* Pinned Search Header */}
        <div className="safe-top px-3 pb-3 border-b border-slate-200/80 dark:border-white/10 shrink-0 bg-white dark:bg-[#12151e]">
          {label && (
            <div className="flex items-center justify-between px-1 pb-2">
              <span className="text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400 flex items-center gap-2">
                {icon}
                {label}
              </span>
              {hasQuery && (
                <button
                  type="button"
                  onClick={() => { onChange(query.trim()); setOpen(false); }}
                  className="text-xs font-semibold text-blue-600 dark:text-blue-400 px-2 py-1"
                >
                  Valider
                </button>
              )}
            </div>
          )}
          <div className="flex items-center gap-2">
            <button
              onClick={() => setOpen(false)}
              className="w-11 h-11 flex items-center justify-center rounded-xl text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-white/10 active:scale-95 transition-all shrink-0"
              type="button"
              aria-label="Retour"
            >
              <ChevronLeft className="w-6 h-6" />
            </button>
            <div className="flex items-center gap-2 bg-slate-100 dark:bg-[#1e2433] border border-slate-200 dark:border-white/10 focus-within:border-blue-500/60 rounded-xl px-3.5 h-12 flex-1">
              <span className="shrink-0">{icon}</span>
              <input
                ref={portalInputRef}
                value={query}
                onChange={e => { setQuery(e.target.value); onChange(e.target.value); }}
                onKeyDown={e => {
                  if (e.key === "Enter" && query.trim()) {
                    e.preventDefault();
                    if (stationMatches.length > 0) commitSelection(stationMatches[0].name);
                    else if (addressMatches.length > 0) commitSelection(addressMatches[0].label);
                    else setOpen(false);
                  }
                }}
                placeholder={placeholder}
                enterKeyHint="search"
                autoComplete="off"
                autoCorrect="off"
                className="bg-transparent outline-none text-base text-slate-900 dark:text-white placeholder:text-slate-500 dark:placeholder:text-slate-400 w-full"
              />
              {loadingSuggestions ? (
                <Loader2 className="w-4 h-4 text-blue-500 animate-spin shrink-0" />
              ) : query ? (
                <button
                  onClick={() => { clear(); portalInputRef.current?.focus(); }}
                  type="button"
                  aria-label="Effacer"
                  className="w-9 h-9 -mr-1.5 flex items-center justify-center rounded-lg text-slate-500 hover:text-slate-800 dark:hover:text-white shrink-0"
                >
                  <X className="w-4 h-4" />
                </button>
              ) : null}
            </div>
          </div>
        </div>

        {/* Scrollable Suggestions Body */}
        <div className="flex-1 overflow-y-auto overscroll-contain pb-6">
          {/* Quick action: Current location */}
          <button
            type="button"
            onClick={geolocalize}
            disabled={geolocating}
            className="w-full min-h-[54px] flex items-center gap-3 px-4 py-3 text-left border-b border-slate-100 dark:border-white/5 active:bg-slate-100 dark:active:bg-white/5 transition-colors"
          >
            <div className="w-9 h-9 rounded-full bg-blue-500/10 dark:bg-blue-400/15 flex items-center justify-center shrink-0">
              {geolocating ? (
                <Loader2 className="w-4 h-4 text-blue-600 dark:text-blue-400 animate-spin" />
              ) : (
                <LocateFixed className="w-4 h-4 text-blue-600 dark:text-blue-400" />
              )}
            </div>
            <div className="flex-1 min-w-0">
              <div className="text-sm font-semibold text-blue-600 dark:text-blue-400">
                {geolocating ? "Localisation en cours…" : "Utiliser ma position actuelle"}
              </div>
              <div className="text-xs text-slate-500 dark:text-slate-400">
                GPS automatique
              </div>
            </div>
          </button>

          {!hasQuery ? (
            <>
              {/* Recent searches */}
              {recentSearches.length > 0 && (
                <div className="pt-2">
                  <div className="px-4 py-2 text-[11px] font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400 flex items-center gap-1.5">
                    <History className="w-3.5 h-3.5" />
                    <span>Récents</span>
                  </div>
                  <div className="divide-y divide-slate-100 dark:divide-white/5">
                    {recentSearches.map(item => (
                      <button
                        key={item}
                        type="button"
                        onClick={() => commitSelection(item)}
                        className="w-full min-h-[48px] flex items-center gap-3 px-4 py-2.5 text-left active:bg-slate-100 dark:active:bg-white/5 transition-colors"
                      >
                        <Clock className="w-4 h-4 text-slate-400 shrink-0" />
                        <span className="text-sm font-medium text-slate-800 dark:text-slate-200 truncate">{item}</span>
                      </button>
                    ))}
                  </div>
                </div>
              )}

              {/* Popular Paris stations */}
              {popularStations.length > 0 && (
                <div className="pt-2">
                  <div className="px-4 py-2 text-[11px] font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400 flex items-center gap-1.5">
                    <Train className="w-3.5 h-3.5" />
                    <span>Stations principales</span>
                  </div>
                  <div className="divide-y divide-slate-100 dark:divide-white/5">
                    {popularStations.map(s => (
                      <button
                        key={s.id}
                        type="button"
                        onClick={() => commitSelection(s.name)}
                        className="w-full min-h-[50px] flex items-center gap-3 px-4 py-2.5 text-left active:bg-slate-100 dark:active:bg-white/5 transition-colors"
                      >
                        <Train className="w-4 h-4 text-slate-400 shrink-0" />
                        <span className="flex-1 text-sm font-medium text-slate-800 dark:text-slate-200 truncate flex items-center gap-1.5">
                          <span className="truncate">{s.name}</span>
                          {s.wheelchair_boarding === 1 && <Accessibility className="w-3.5 h-3.5 text-blue-500 dark:text-sky-400 shrink-0" />}
                        </span>
                        <div className="flex gap-1 shrink-0">
                          {s.lines?.slice(0, 4).map(l => <LineBadge key={l} line={l} size="sm" />)}
                        </div>
                      </button>
                    ))}
                  </div>
                </div>
              )}
            </>
          ) : (
            <>
              {/* Matching Stations */}
              {stationMatches.length > 0 && (
                <div>
                  <div className="bg-slate-50 dark:bg-white/[0.03] px-4 py-2 text-[11px] font-bold text-slate-500 dark:text-slate-400 tracking-wider uppercase flex items-center gap-1.5 border-b border-slate-100 dark:border-white/5">
                    <Train className="w-3.5 h-3.5 shrink-0" />
                    <span>Stations de Métro &amp; RER</span>
                  </div>
                  <div className="divide-y divide-slate-100 dark:divide-white/5">
                    {stationMatches.map(s => (
                      <button
                        key={s.id}
                        type="button"
                        onClick={() => commitSelection(s.name)}
                        className="w-full min-h-[52px] flex items-center gap-3 px-4 py-3 text-left active:bg-slate-100 dark:active:bg-white/10 transition-colors"
                      >
                        <Train className="w-4 h-4 text-blue-500 shrink-0" />
                        <span className="flex-1 text-sm font-medium text-slate-900 dark:text-white truncate flex items-center gap-1.5">
                          <span className="truncate">{s.name}</span>
                          {s.wheelchair_boarding === 1 && <Accessibility className="w-3.5 h-3.5 text-blue-500 dark:text-sky-400 shrink-0" />}
                        </span>
                        <div className="flex gap-1 shrink-0">
                          {s.lines?.slice(0, 4).map(l => <LineBadge key={l} line={l} size="sm" />)}
                        </div>
                      </button>
                    ))}
                  </div>
                </div>
              )}

              {/* Matching Addresses */}
              {addressMatches.length > 0 && (
                <div>
                  <div className="bg-slate-50 dark:bg-white/[0.03] px-4 py-2 text-[11px] font-bold text-slate-500 dark:text-slate-400 tracking-wider uppercase flex items-center gap-1.5 border-y border-slate-100 dark:border-white/5">
                    <MapPin className="w-3.5 h-3.5 shrink-0" />
                    <span>Adresses &amp; Lieux</span>
                  </div>
                  <div className="divide-y divide-slate-100 dark:divide-white/5">
                    {addressMatches.map((addr, idx) => (
                      <button
                        key={idx}
                        type="button"
                        onClick={() => commitSelection(addr.label)}
                        className="w-full min-h-[54px] flex items-center gap-3 px-4 py-3 text-left active:bg-slate-100 dark:active:bg-white/10 transition-colors"
                      >
                        <MapPin className="w-4 h-4 text-rose-500 shrink-0" />
                        <div className="flex-1 min-w-0">
                          <div className="text-sm font-medium text-slate-900 dark:text-white truncate">{addr.label}</div>
                          {addr.postcode && addr.city && (
                            <div className="text-xs text-slate-500 dark:text-slate-400 truncate">
                              {addr.postcode} {addr.city}
                            </div>
                          )}
                        </div>
                      </button>
                    ))}
                  </div>
                </div>
              )}

              {/* Loading state when typing an address */}
              {loadingSuggestions && !hasAnyMatches && (
                <div className="flex items-center justify-center gap-2 py-10 text-sm text-slate-500 dark:text-slate-400">
                  <Loader2 className="w-4 h-4 animate-spin text-blue-500" />
                  <span>Recherche de suggestions…</span>
                </div>
              )}

              {/* Empty state */}
              {!loadingSuggestions && !hasAnyMatches && (
                <div className="py-10 px-6 text-center space-y-1.5">
                  <p className="text-sm font-medium text-slate-700 dark:text-slate-300">
                    Aucun résultat pour « {query} »
                  </p>
                  <p className="text-xs text-slate-500 dark:text-slate-400">
                    Essayez un nom de station (ex. Châtelet) ou une adresse complète à Paris.
                  </p>
                </div>
              )}
            </>
          )}
        </div>
      </div>,
      document.body
    )
    : null;

  return (
    <>
      <div ref={ref} className="relative">
        <div
          onClick={() => { if (isMobile) setOpen(true); }}
          className="flex items-center gap-2.5 bg-slate-50 dark:bg-[#1e2433] border border-slate-200 dark:border-white/10 rounded-xl md:rounded-lg px-3.5 min-h-[48px] md:min-h-0 md:px-3 md:py-2.5 focus-within:border-blue-500/50 transition-colors w-full cursor-text"
        >
          <span className="shrink-0">{icon}</span>
          <input
            value={query}
            readOnly={isMobile}
            onChange={e => { setQuery(e.target.value); onChange(e.target.value); setOpen(true); }}
            onFocus={() => setOpen(true)}
            placeholder={placeholder}
            enterKeyHint="search"
            className="bg-transparent outline-none text-base md:text-sm text-slate-900 dark:text-white placeholder:text-slate-500 dark:placeholder:text-slate-400 w-full py-1 md:py-0.5 truncate"
          />
          <button
            onClick={e => { e.stopPropagation(); geolocalize(); }}
            type="button"
            title="Utiliser ma position actuelle"
            aria-label="Utiliser ma position actuelle"
            className="text-slate-500 hover:text-blue-500 transition-colors shrink-0 w-9 h-9 md:w-auto md:h-auto flex items-center justify-center md:p-0.5 rounded-lg hover:bg-slate-100 dark:hover:bg-white/5"
          >
            {geolocating ? (
              <Loader2 className="w-4 h-4 md:w-3.5 md:h-3.5 animate-spin" />
            ) : (
              <LocateFixed className="w-4 h-4 md:w-3.5 md:h-3.5" />
            )}
          </button>
          {!isMobile && loadingSuggestions ? (
            <Loader2 className="w-3.5 h-3.5 text-blue-500 animate-spin shrink-0" />
          ) : query ? (
            <button
              onClick={e => { e.stopPropagation(); clear(); }}
              type="button"
              aria-label="Effacer"
              className="text-slate-500 hover:text-slate-700 dark:hover:text-slate-300 transition-colors shrink-0 w-8 h-8 md:w-auto md:h-auto flex items-center justify-center"
            >
              <X className="w-4 h-4 md:w-3.5 md:h-3.5" />
            </button>
          ) : null}
        </div>

        {/* Desktop inline dropdown */}
        {!isMobile && open && (stationMatches.length > 0 || addressMatches.length > 0) && (
          <div className="absolute z-50 top-full mt-1 left-0 right-0 bg-slate-50 dark:bg-[#1e2433] border border-slate-200 dark:border-white/10 rounded-lg shadow-2xl overflow-hidden max-h-80 overflow-y-auto">
            {/* Section Stations */}
            {stationMatches.length > 0 && (
              <div>
                <div className="bg-slate-100/60 dark:bg-white/3 px-3 py-1.5 text-[10px] font-bold text-slate-500 dark:text-slate-400 tracking-wider uppercase flex items-center gap-1.5 border-b border-slate-200/50 dark:border-white/5">
                  <Train className="w-3.5 h-3.5 text-slate-400 shrink-0" />
                  <span>Stations de Métro</span>
                </div>
                {stationMatches.map(s => (
                  <button key={s.id}
                    className="w-full flex items-center gap-2.5 px-3 py-2 text-sm text-slate-800 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-white/6 transition-colors text-left"
                    onMouseDown={e => {
                      e.preventDefault();
                      commitSelection(s.name);
                    }}>
                    <Navigation2 className="w-3.5 h-3.5 text-slate-500 shrink-0" />
                    <span className="flex-1 truncate station-name-hover">
                      {s.name}
                      {s.wheelchair_boarding === 1 && <Accessibility className="pmr-emoticon hidden text-blue-500 dark:text-sky-400" />}
                    </span>
                    <div className="flex gap-1 shrink-0">
                      {s.lines?.slice(0, 3).map(l => <LineBadge key={l} line={l} size="sm" />)}
                    </div>
                  </button>
                ))}
              </div>
            )}

            {/* Section Adresses */}
            {addressMatches.length > 0 && (
              <div>
                <div className="bg-slate-100/60 dark:bg-white/3 px-3 py-1.5 text-[10px] font-bold text-slate-500 dark:text-slate-400 tracking-wider uppercase flex items-center gap-1.5 border-b border-slate-200/50 dark:border-white/5 border-t border-slate-200/50 dark:border-white/5">
                  <MapIcon className="w-3.5 h-3.5 text-slate-400 shrink-0" />
                  <span>Adresses &amp; Lieux</span>
                </div>
                {addressMatches.map((addr, idx) => (
                  <button key={idx}
                    className="w-full flex items-center gap-2.5 px-3 py-2 text-sm text-slate-800 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-white/6 transition-colors text-left"
                    onMouseDown={e => {
                      e.preventDefault();
                      commitSelection(addr.label);
                    }}>
                    <MapIcon className="w-3.5 h-3.5 text-blue-500 shrink-0" />
                    <div className="flex-1 min-w-0">
                      <div className="truncate font-medium">{addr.label}</div>
                      {addr.postcode && addr.city && (
                        <div className="text-[11px] text-slate-500 truncate">
                          {addr.postcode} {addr.city}
                        </div>
                      )}
                    </div>
                  </button>
                ))}
              </div>
            )}
          </div>
        )}
      </div>
      {mobilePortal}
    </>
  );
}


// ─── RouteOptionCard ──────────────────────────────────────────────────────────

function RouteOptionCard({ opt, selected, onClick }: { opt: RouteOption | AddressRouteOption; selected: boolean; onClick: () => void }) {
  const isAddress = "total_seconds" in opt;
  const duration_minutes = isAddress
    ? Math.round((opt as AddressRouteOption).total_seconds / 60)
    : (opt as RouteOption).duration_minutes;
  const distance_km = isAddress
    ? (opt as AddressRouteOption).distance_km || 0
    : (opt as RouteOption).distance_km;
  const co2_grams = isAddress
    ? (opt as AddressRouteOption).co2e_g || 0
    : (opt as RouteOption).co2_grams;
  const n_transfers = isAddress
    ? (opt as AddressRouteOption).legs.filter(l => l.edge_type === "transfer").length
    : (opt as RouteOption).n_transfers;
  const departure_time = isAddress
    ? formatIsoToTime((opt as AddressRouteOption).departure_time)
    : (opt as RouteOption).departure_time;
  const arrival_time = isAddress
    ? formatIsoToTime((opt as AddressRouteOption).arrival_time)
    : (opt as RouteOption).arrival_time;

  const isWalkOnly = isAddress && (opt as AddressRouteOption).is_walk_only;
  const lines = isAddress
    ? (opt as AddressRouteOption).legs.filter(l => l.edge_type === "travel").map(l => l.line_name)
    : (opt as RouteOption).lines;

  return (
    <button onClick={onClick}
      className={`w-full text-left rounded-xl border px-4 py-3 transition-all ${selected
        ? "bg-blue-600/20 border-blue-500/50 ring-1 ring-blue-500/30"
        : "bg-slate-50 dark:bg-[#1e2433] border-slate-200 dark:border-white/8 hover:bg-slate-100 dark:hover:bg-white/5 hover:border-white/15"}`}>
      <div className="flex items-start justify-between gap-3">
        <div className="flex-1 min-w-0">
          {isWalkOnly ? (
            <div className="flex items-center gap-1.5 text-sm font-medium text-slate-700 dark:text-slate-300">
              <span>Trajet à pied</span>
            </div>
          ) : (
            <div className="flex items-center gap-1.5 flex-wrap mb-1.5">
              {lines.map((l, i) => (
                <span key={i} className="flex items-center gap-1">
                  {i > 0 && <ChevronRight className="w-2.5 h-2.5 text-slate-600 dark:text-slate-500" />}
                  {l && <LineBadge line={l} size="md" />}
                </span>
              ))}
            </div>
          )}
        </div>
        <div className="text-right shrink-0">
          <div className="text-lg font-semibold text-slate-900 dark:text-white font-mono">{fmtMin(duration_minutes)}</div>
          {departure_time && arrival_time && (
            <div className="text-[11px] text-slate-500 dark:text-slate-400 font-mono flex items-center gap-1 justify-end mt-0.5">
              {departure_time} <ChevronRight className="w-2.5 h-2.5 text-slate-500" /> {arrival_time}
            </div>
          )}
        </div>
      </div>
      <div className="flex items-center gap-3 mt-2 text-[11px] text-slate-500 dark:text-slate-400 pt-1.5 border-t border-slate-200/50 dark:border-white/5">
        <span>{fmtDist(distance_km)}</span>
        <span className="text-slate-600">·</span>
        <span className="flex items-center gap-1"><Leaf className="w-3 h-3 text-green-500/70" />{fmtCO2(co2_grams)}</span>
        {n_transfers > 0 && (<><span className="text-slate-600">·</span><span>{n_transfers} corresp.</span></>)}
      </div>
    </button >
  );
}

// ─── RouteStepItem ────────────────────────────────────────────────────────────

function subtractMinutes(timeStr: string, minutes: number): string {
  try {
    const parts = timeStr.split(":");
    if (parts.length !== 2) return timeStr;
    const h = parseInt(parts[0], 10);
    const m = parseInt(parts[1], 10);
    if (isNaN(h) || isNaN(m)) return timeStr;
    let totalMin = h * 60 + m - minutes;
    if (totalMin < 0) totalMin += 24 * 60;
    const newH = Math.floor(totalMin / 60) % 24;
    const newM = totalMin % 60;
    const pad = (n: number) => String(n).padStart(2, "0");
    return `${pad(newH)}:${pad(newM)}`;
  } catch {
    return timeStr;
  }
}

function isTimeAfterOrEqual(t1: string, t2: string): boolean {
  try {
    const parts1 = t1.split(":");
    const parts2 = t2.split(":");
    if (parts1.length !== 2 || parts2.length !== 2) return true;
    const h1 = parseInt(parts1[0], 10);
    const m1 = parseInt(parts1[1], 10);
    const h2 = parseInt(parts2[0], 10);
    const m2 = parseInt(parts2[1], 10);
    if (isNaN(h1) || isNaN(m1) || isNaN(h2) || isNaN(m2)) return true;
    let diff = (h1 * 60 + m1) - (h2 * 60 + m2);
    if (diff < -1200) diff += 24 * 60;
    if (diff > 1200) diff -= 24 * 60;
    return diff >= 0;
  } catch {
    return true;
  }
}

function RouteStepItem({ step, isLast, expanded, onToggle, hideFromStation, isStationAccessible }: {
  step: RouteStep; isLast: boolean; expanded: boolean; onToggle: () => void; hideFromStation: boolean;
  isStationAccessible: (name: string, line?: string) => boolean;
}) {
  const isTransit = step.type === "transit";
  const lineColor = step.line ? getLineBg(step.line) : "#334155";

  return (
    <div className="flex gap-3">
      <div className="flex flex-col items-center shrink-0 w-3">
        <div className={`w-2.5 h-2.5 rounded-full mt-1 shrink-0 ${isTransit ? "bg-blue-400" : "bg-slate-600"}`} />
        <div className="w-0.5 flex-1 mt-1 bg-slate-200 dark:bg-white/10" style={isTransit ? { backgroundColor: lineColor } : undefined} />
        {isLast && (
          <div className={`w-2.5 h-2.5 rounded-full mt-1 mb-2 shrink-0 bg-slate-600`} />
        )}
      </div>
      <div className={`flex-1 min-w-0 ${isLast ? "pb-1" : "pb-4"}`}>
        <div className="flex items-center gap-1.5 mb-0.5">
          {step.departure_time && <span className="text-[11px] font-mono text-slate-500 dark:text-slate-400 shrink-0">{step.departure_time}</span>}
          {!hideFromStation && (
            <span className="text-sm font-medium text-slate-900 dark:text-white truncate station-name-hover">
              {step.from_station}
              {isStationAccessible(step.from_station, step.line) && <Accessibility className="pmr-emoticon hidden text-blue-500 dark:text-sky-400" />}
            </span>
          )}
        </div>

        {isTransit && step.line && (
          <div className="flex flex-col gap-1 my-1.5">
            <div className="flex items-center gap-2 flex-wrap">
              <LineBadge line={step.line} size="md" />
              {step.destination && (
                <span className="text-xs font-semibold text-slate-700 dark:text-slate-300">
                  Direction {step.destination}
                </span>
              )}
              {(step.stops?.length ?? 0) > 2 ? (
                <button
                  onClick={onToggle}
                  className="flex items-center gap-1 shrink-0 ml-auto hover:text-slate-700 dark:hover:text-slate-200 transition-colors cursor-pointer select-none"
                >
                  <span className="text-xs text-slate-500 dark:text-slate-400">
                    {step.n_stops} arrêts · {fmtMin(step.duration_minutes)}
                  </span>
                  {expanded ? <ChevronUp className="w-3.5 h-3.5 text-slate-600 dark:text-slate-500" /> : <ChevronDown className="w-3.5 h-3.5 text-slate-600 dark:text-slate-500" />}
                </button>
              ) : (
                <div className="flex items-center gap-1 shrink-0 ml-auto select-none">
                  <span className="text-xs text-slate-500 dark:text-slate-400">
                    {step.n_stops} arrêts · {fmtMin(step.duration_minutes)}
                  </span>
                </div>
              )}
            </div>
            {/* Attente au quai */}
            {step.wait_minutes !== undefined && step.wait_minutes > 0 && (
              <div className="flex items-center gap-1 text-[11px] text-amber-700 dark:text-amber-500">
                <Clock className="w-3 h-3" />
                <span>Attente {step.wait_minutes} min au quai</span>
              </div>
            )}
          </div>
        )}

        {step.type === "walk" && (
          <div className="text-xs text-slate-600 dark:text-slate-500 my-1.5">
            À pied · {fmtMin(step.duration_minutes)}{step.distance_km !== undefined && ` · ${fmtDist(step.distance_km)}`}
          </div>
        )}

        {step.type === "transfer" && (
          <div className="text-xs font-semibold text-slate-600 dark:text-slate-400 my-1.5 flex items-center gap-1.5">
            <ArrowLeftRight className="w-3.5 h-3.5" />
            <span>Correspondance · {fmtMin(step.duration_minutes)}</span>
          </div>
        )}

        {expanded && step.stops && (
          <div className="ml-2 mb-2 space-y-0.5">
            {step.stops.slice(1, -1).map(s => (
              <div key={s} className="text-[11px] text-slate-600 dark:text-slate-500 flex items-center gap-1.5 station-name-hover">
                <div className="w-1 h-1 rounded-full bg-slate-600 shrink-0" />
                {s}
                {isStationAccessible(s, step.line) && <Accessibility className="pmr-emoticon hidden text-blue-500 dark:text-sky-400" />}
              </div>
            ))}
          </div>
        )}

        {(() => {
          let departures = step.realtime_departures || [];
          if (step.departure_time) {
            const platformArrivalTime = step.wait_minutes
              ? subtractMinutes(step.departure_time, step.wait_minutes)
              : step.departure_time;
            const filterTime = subtractMinutes(platformArrivalTime, 3);
            departures = departures.filter(d => isTimeAfterOrEqual(d.time, filterTime));
          }
          if (departures.length === 0) return null;
          return (
            <div className="flex gap-1.5 flex-wrap mb-2">
              {departures.slice(0, 3).map((d, i) => (
                <span key={i} className={`inline-flex items-center gap-0.5 text-[11px] font-mono px-2 py-0.5 rounded border 
                  ${d.source === "GTFS" || (d.source === undefined && step.realtime_source === "GTFS")
                    ? "bg-blue-50 text-slate-600 border-blue-200 dark:bg-cyan-950 dark:text-blue-500 dark:border-white/10"
                    : d.delay_minutes > 1
                      ? "bg-rose-50 text-rose-700 border-rose-200/60 dark:bg-rose-950/40 dark:text-rose-400 dark:border-rose-800/30"
                      : "bg-emerald-50 text-emerald-700 border-emerald-200/60 dark:bg-emerald-950/40 dark:text-emerald-400 dark:border-emerald-800/30"
                  }`}>
                  {d.time}{d.delay_minutes > 0 && <span className="ml-0.5">+{d.delay_minutes}′</span>}
                </span>
              ))}
            </div>
          );
        })()}

        {isLast && (
          <div className="flex items-center gap-1.5 mt-2">
            {step.arrival_time && <span className="text-[11px] font-mono text-slate-500 dark:text-slate-400 shrink-0">{step.arrival_time}</span>}
            <span className="text-sm font-semibold text-slate-900 dark:text-white truncate station-name-hover">
              {step.to_station}
              {isStationAccessible(step.to_station, step.line) && <Accessibility className="pmr-emoticon hidden text-blue-500 dark:text-sky-400" />}
            </span>
          </div>
        )}
      </div>
    </div>
  );
}

// ─── NetworkPanel ─────────────────────────────────────────────────────────────

function NetworkPanel({ info, loading, onRefresh }: { info: NetworkInfo | null; loading: boolean; onRefresh: () => void }) {
  const statusColor = info?.status === "ok" ? "#4ade80" : info?.status === "degraded" ? "#facc15" : "#f87171";
  const statusLabel = info?.status === "ok" ? "Connexe" : info?.status === "degraded" ? "Dégradé" : "Indisponible";
  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between">
        <span className="text-xs font-semibold text-slate-500 dark:text-slate-400 uppercase tracking-wider">Statistiques</span>
        <button onClick={onRefresh} className="text-slate-600 dark:text-slate-500 hover:text-slate-700 dark:text-slate-300 transition-colors p-2.5 md:p-1">
          <RefreshCw className={`w-4 h-4 md:w-3.5 md:h-3.5 ${loading ? "animate-spin" : ""}`} />
        </button>
      </div>
      {loading ? (
        <div className="flex items-center gap-2 text-slate-600 dark:text-slate-500 text-sm py-2">
          <Loader2 className="w-4 h-4 animate-spin" /><span>Chargement…</span>
        </div>
      ) : info ? (
        <div className="grid grid-cols-2 gap-2">
          <StatCell value={info.n_stations.toLocaleString()} label="Stations" />
          <StatCell value={info.n_edges.toLocaleString()} label="Connexions" />
          <StatCell value={String(info.n_lines)} label="Lignes" />
          <div className="bg-slate-50 dark:bg-[#1e2433] rounded-lg p-3 border border-slate-200 dark:border-white/8">
            <div className="flex items-center gap-1.5">
              <div className="w-2 h-2 rounded-full shrink-0" style={{ backgroundColor: statusColor }} />
              <span className="text-sm font-bold text-slate-900 dark:text-white">{statusLabel}</span>
            </div>
            <div className="text-[11px] text-slate-500 dark:text-slate-400 mt-0.5">
              {info.connected_components === 1 ? "1 composante" : `${info.connected_components ?? "?"} composantes`}
            </div>
          </div>
        </div>
      ) : (
        <div className="text-xs text-slate-600 dark:text-slate-500 flex items-center gap-1.5 py-2">
          <WifiOff className="w-3.5 h-3.5" /> Données réseau indisponibles
        </div>
      )}
    </div>
  );
}

function StatCell({ value, label }: { value: string; label: string }) {
  return (
    <div className="bg-slate-50 dark:bg-[#1e2433] rounded-lg p-3 border border-slate-200 dark:border-white/8">
      <div className="text-xl font-bold text-slate-900 dark:text-white font-mono">{value}</div>
      <div className="text-[11px] text-slate-500 dark:text-slate-400 mt-0.5">{label}</div>
    </div>
  );
}
// ─── Helpers Info Trafic ────────────────────────────────────────────────────────

function isTravaux(r: TrafficReport) {
  const c = r.cause?.toLowerCase() || "";
  const t = r.title.toLowerCase();
  return c.includes("travaux") || t.includes("travaux");
}

function renderReportTitle(report: TrafficReport) {
  const lines = Array.from(new Set(report.impacted_objects.filter(o => o.type === "line").map(o => o.name)));
  let cleanTitle = report.title;
  const colonIdx = cleanTitle.indexOf(":");
  if (colonIdx !== -1) {
    const prefix = cleanTitle.substring(0, colonIdx);
    if (prefix.toLowerCase().includes("métro") || prefix.toLowerCase().includes("metro") || prefix.toLowerCase().includes("ligne")) {
      cleanTitle = cleanTitle.substring(colonIdx + 1).trim();
    }
  }

  return (
    <div className="flex items-start gap-1.5 flex-wrap">
      {lines.map(l => <LineBadge key={l} line={l} size="sm" />)}
      <span className="font-bold leading-tight">{cleanTitle}</span>
    </div>
  );
}

// ─── RouteDisruptions ─────────────────────────────────────────────────────────

function RouteDisruptions({ disruptions, routeLines }: { disruptions: TrafficReport[], routeLines: string[] }) {
  const byLine = useMemo(() => {
    const map = new Map<string, TrafficReport[]>();
    disruptions.forEach(r => {
      const lines = Array.from(new Set(r.impacted_objects.filter(o => o.type === "line" && routeLines.includes(o.name)).map(o => o.name)));
      if (lines.length === 0) {
        const key = "Général";
        if (!map.has(key)) map.set(key, []);
        map.get(key)!.push(r);
      } else {
        lines.forEach(l => {
          if (!map.has(l)) map.set(l, []);
          map.get(l)!.push(r);
        });
      }
    });
    const sorted = Array.from(map.entries()).sort((a, b) => {
      const aList = a[1];
      const bList = b[1];
      const aHasPert = aList.some(r => !isTravaux(r));
      const bHasPert = bList.some(r => !isTravaux(r));

      if (aHasPert && !bHasPert) return -1;
      if (!aHasPert && bHasPert) return 1;

      const aPertCount = aList.filter(r => !isTravaux(r)).length;
      const bPertCount = bList.filter(r => !isTravaux(r)).length;
      if (aHasPert && bHasPert) {
        if (aPertCount !== bPertCount) return bPertCount - aPertCount;
        return bList.length - aList.length;
      }
      return bList.length - aList.length;
    });

    return sorted;
  }, [disruptions, routeLines]);

  const [expanded, setExpanded] = useState<Set<string>>(() => new Set(byLine.length === 1 ? [byLine[0][0]] : []));

  const toggle = (key: string) => {
    const n = new Set(expanded);
    n.has(key) ? n.delete(key) : n.add(key);
    setExpanded(n);
  };

  return (
    <div className="space-y-2 mt-3">
      {byLine.map(([key, rawList]) => {
        const isExp = expanded.has(key);
        const list = [...rawList].sort((a, b) => (isTravaux(a) ? 1 : 0) - (isTravaux(b) ? 1 : 0));
        const hasPerturbation = list.some(r => !isTravaux(r));
        const bgClass = hasPerturbation ? "bg-red-500/10 dark:bg-red-500/5 border-red-500/20" : "bg-amber-500/10 dark:bg-amber-500/5 border-amber-500/20";
        const textClass = hasPerturbation ? "text-red-700 dark:text-red-400" : "text-amber-700 dark:text-amber-400";
        const hoverClass = hasPerturbation ? "hover:bg-red-500/10" : "hover:bg-amber-500/10";

        return (
          <div key={key} className={`border ${bgClass} rounded-xl overflow-hidden`}>
            <button onClick={() => toggle(key)} className={`w-full flex items-center justify-between px-3 py-2.5 text-xs ${textClass} font-bold ${hoverClass} transition-colors`}>
              <div className="flex items-center gap-2">
                <AlertTriangle className="w-4 h-4 shrink-0" />
                <span>{key === "Général" ? "Perturbations stations" : `Ligne ${key}`} ({list.length})</span>
              </div>
              {isExp ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
            </button>
            {isExp && (
              <div className="px-2 pb-2 space-y-1.5">
                {list.map((r, i) => {
                  const trav = isTravaux(r);
                  const itemBg = trav
                    ? "bg-amber-50/70 border-amber-200/85 text-amber-950 dark:bg-amber-950/20 dark:border-amber-900/30 dark:text-amber-200"
                    : "bg-red-50/70 border-red-200/85 text-red-950 dark:bg-red-950/20 dark:border-red-900/30 dark:text-red-200";
                  return (
                    <div key={r.id || i} className={`p-2.5 rounded-lg border text-xs flex flex-col gap-1.5 ${itemBg}`}>
                      {renderReportTitle(r)}
                      <p className="mt-0.5 text-[11px] text-slate-700 dark:text-slate-300 leading-snug whitespace-pre-line">{r.detail}</p>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}

// ─── Traffic Reports Widget ────────────────────────────────────────────────────

interface TrafficReportsWidgetProps {
  reports: TrafficReport[];
  inlineMobile?: boolean;
}

function TrafficReportsWidget({ reports, inlineMobile = false }: TrafficReportsWidgetProps) {
  const [isExpanded, setIsExpanded] = useState(false);
  const [selectedLine, setSelectedLine] = useState<string | null>(null);
  const isMobile = useIsMobile();

  const metroLines = ["1", "2", "3", "3b", "4", "5", "6", "7", "7b", "8", "9", "10", "11", "12", "13", "14"];
  const rerLines = ["A", "B", "C", "D", "E"];

  const reportsByLine = useMemo(() => {
    const map: Record<string, TrafficReport[]> = {};
    [...metroLines, ...rerLines].forEach(line => {
      map[line] = reports.filter(r =>
        r.impacted_objects.some(obj => obj.type === "line" && obj.name === line)
      );
    });
    return map;
  }, [reports]);

  const getLineStatus = (line: string): "normal" | "delay" | "interrupted" => {
    const lineReports = reportsByLine[line] || [];
    if (lineReports.length === 0) return "normal";
    const hasPerturbation = lineReports.some(r => !isTravaux(r));
    return hasPerturbation ? "interrupted" : "delay";
  };

  const displayReports = useMemo(() => {
    let filtered = reports;
    if (selectedLine !== null) {
      filtered = reports.filter(r =>
        r.impacted_objects.some(obj => obj.type === "line" && obj.name === selectedLine)
      );
    }
    const map = new Map<string, TrafficReport>();
    for (const r of filtered) {
      const key = `${r.title}-${r.detail}`;
      if (map.has(key)) {
        const existing = map.get(key)!;
        const newObjs = [...existing.impacted_objects, ...r.impacted_objects];
        const uniqueObjs = Array.from(new Map(newObjs.map(o => [o.id, o])).values());
        map.set(key, { ...existing, impacted_objects: uniqueObjs });
      } else {
        map.set(key, { ...r });
      }
    }
    return Array.from(map.values());
  }, [reports, selectedLine]);

  const hasDisruptions = reports.length > 0;

  if (!isExpanded) {
    return (
      <button
        onClick={() => setIsExpanded(true)}
        aria-label="Afficher les informations trafic"
        className={`${inlineMobile ? "shrink-0 h-11 md:h-auto md:absolute md:top-4 md:right-4" : "fixed md:absolute top-4 right-4"} z-[1000] flex items-center gap-2 px-3.5 py-2.5 md:px-3 md:py-2 rounded-xl shadow-lg border text-white md:text-sm font-semibold transition-all hover:scale-105 active:scale-95 cursor-pointer bg-[#FF639C]/80 border-[#FF639C]/60 hover:bg-[#FF639C]/90 dark:text-slate-100 pointer-events-auto`}
        style={{ backdropFilter: "blur(8px)" }}
      >
        {hasDisruptions ? (() => {
          const hasPerturbation = reports.some(r => !isTravaux(r));
          const pingClass = hasPerturbation ? "bg-red-300" : "bg-amber-300";
          const dotClass = hasPerturbation ? "bg-red-500" : "bg-amber-400";
          return (
            <>
              <span className="relative flex h-2.5 w-2.5 shrink-0">
                <span className={`animate-ping absolute inline-flex h-full w-full rounded-full ${pingClass} opacity-75`}></span>
                <span className={`relative inline-flex rounded-full h-2.5 w-2.5 ${dotClass}`}></span>
              </span>
              <span className="text-xs whitespace-nowrap">
                {isMobile ? `${reports.length}` : `${reports.length} perturbation${reports.length > 1 ? "s" : ""}`}
              </span>
            </>
          );
        })() : (
          <>
            <span className="h-2.5 w-2.5 rounded-full bg-emerald-400 shrink-0" />
            <span className="text-xs whitespace-nowrap">{isMobile ? "Trafic" : "Trafic normal"}</span>
          </>
        )}
      </button>
    );
  }

  return (
    <>
      {isMobile && (
        <div
          onClick={() => { setIsExpanded(false); setSelectedLine(null); }}
          className="fixed inset-0 z-[2400] bg-black/40 backdrop-blur-[2px]"
          aria-hidden="true"
        />
      )}
      <div
        className="fixed md:absolute top-3 md:top-4 left-3 right-3 md:left-auto md:right-4 z-[2500] md:z-[1000] md:w-[340px] rounded-2xl shadow-2xl border flex flex-col max-h-[80dvh] overflow-hidden bg-white/95 border-slate-200/80 dark:bg-slate-900/95 dark:border-white/10 pointer-events-auto"
        style={{ backdropFilter: "blur(12px)" }}
      >
      {/* Header */}
      <div className="flex items-center justify-between px-4 py-3 border-b border-slate-200/80 dark:border-white/10">
        <div className="flex items-center gap-1.5 text-slate-800 dark:text-white">
          <Info className="w-4 h-4 text-blue-600 dark:text-blue-400" />
          <span className="font-bold text-sm">Info Trafic Métro &amp; RER</span>
        </div>
        <button
          onClick={() => {
            setIsExpanded(false);
            setSelectedLine(null);
          }}
          className="text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-white transition-colors p-2.5 md:p-1"
        >
          <X className="w-5 h-5 md:w-4 md:h-4" />
        </button>
      </div>

      {/* Grid of Lines */}
      <div className="p-3 border-b border-slate-200/60 dark:border-white/5">
        <div className="space-y-2">
          {/* Métro */}
          <div>
            <p className="text-[10px] font-bold uppercase tracking-wider text-slate-400 dark:text-slate-500 mb-1.5 px-0.5">Métro</p>
            <div className="grid grid-cols-4 md:grid-cols-8 gap-1.5">
              {metroLines.map(line => {
                const status = getLineStatus(line);
                const isSelected = selectedLine === line;
                return (
                  <button
                    key={line}
                    onClick={() => setSelectedLine(isSelected ? null : line)}
                    className={`relative flex items-center justify-center p-2.5 md:p-1.5 rounded-lg border transition-all cursor-pointer ${isSelected
                      ? "bg-blue-600/10 border-blue-500/50 dark:bg-blue-500/10 dark:border-blue-400/50 ring-1 ring-blue-500/30"
                      : "bg-white/50 border-slate-200 hover:bg-white/80 hover:border-slate-300 dark:bg-slate-800/40 dark:border-white/5 dark:hover:bg-slate-800/80"
                      }`}
                  >
                    <LineBadge line={line} size="sm" />
                    {status === "delay" && (
                      <span className="absolute -top-1 -right-1 w-2.5 h-2.5 bg-amber-500 border border-white dark:border-slate-900 rounded-full" />
                    )}
                    {status === "interrupted" && (
                      <span className="absolute -top-1 -right-1 w-2.5 h-2.5 bg-red-500 border border-white dark:border-slate-900 rounded-full" />
                    )}
                  </button>
                );
              })}
            </div>
          </div>
          {/* RER */}
          <div>
            <p className="text-[10px] font-bold uppercase tracking-wider text-slate-400 dark:text-slate-500 mb-1.5 px-0.5">RER</p>
            <div className="grid grid-cols-5 gap-1.5">
              {rerLines.map(line => {
                const status = getLineStatus(line);
                const isSelected = selectedLine === line;
                return (
                  <button
                    key={line}
                    onClick={() => setSelectedLine(isSelected ? null : line)}
                    className={`relative flex items-center justify-center p-2.5 md:p-1.5 rounded-lg border transition-all cursor-pointer ${isSelected
                      ? "bg-blue-600/10 border-blue-500/50 dark:bg-blue-500/10 dark:border-blue-400/50 ring-1 ring-blue-500/30"
                      : "bg-white/50 border-slate-200 hover:bg-white/80 hover:border-slate-300 dark:bg-slate-800/40 dark:border-white/5 dark:hover:bg-slate-800/80"
                      }`}
                  >
                    <LineBadge line={line} size="sm" />
                    {status === "delay" && (
                      <span className="absolute -top-1 -right-1 w-2.5 h-2.5 bg-amber-500 border border-white dark:border-slate-900 rounded-full" />
                    )}
                    {status === "interrupted" && (
                      <span className="absolute -top-1 -right-1 w-2.5 h-2.5 bg-red-500 border border-white dark:border-slate-900 rounded-full" />
                    )}
                  </button>
                );
              })}
            </div>
          </div>
        </div>
        {selectedLine && (
          <div className="mt-2 flex items-center justify-between text-[11px] text-slate-500 dark:text-slate-400 px-1">
            <span>Filtre : Ligne {selectedLine}</span>
            <button
              onClick={() => setSelectedLine(null)}
              className="text-[13px] text-blue-600 dark:text-blue-400 hover:underline"
            >
              Afficher tout
            </button>
          </div>
        )}
      </div>

      {/* List of Reports */}
      <div className="flex-1 overflow-y-auto p-3 space-y-2.5 min-h-[150px] max-h-[300px] bg-slate-50/50 dark:bg-slate-950/20" style={{ scrollbarWidth: "thin" }}>
        {displayReports.length === 0 ? (
          <div className="flex flex-col items-center justify-center py-6 text-center text-slate-500 dark:text-slate-400">
            <span className="text-xs">Aucune perturbation à signaler</span>
            {selectedLine && (
              <span className="text-[10px] text-slate-400 dark:text-slate-500 mt-0.5">sur la ligne {selectedLine}</span>
            )}
          </div>
        ) : (
          displayReports
            .sort((a, b) => (isTravaux(a) ? 1 : 0) - (isTravaux(b) ? 1 : 0))
            .map(report => {
              const trav = isTravaux(report);
              return (
                <div
                  key={report.id}
                  className={`p-2.5 rounded-xl border text-xs flex flex-col gap-1.5 ${!trav
                    ? "bg-red-50/70 border-red-200/85 text-red-950 dark:bg-red-950/20 dark:border-red-900/30 dark:text-red-200"
                    : "bg-amber-50/70 border-amber-200/85 text-amber-950 dark:bg-amber-950/20 dark:border-amber-900/30 dark:text-amber-200"
                    }`}
                >
                  <div className="flex items-start justify-between gap-1">
                    {renderReportTitle(report)}
                    <span
                      className={`text-[9px] uppercase font-extrabold px-1.5 py-0.5 rounded shrink-0 ${!trav
                        ? "bg-red-200/80 text-red-800 dark:bg-red-900/50 dark:text-red-300"
                        : "bg-amber-200/80 text-amber-800 dark:bg-amber-900/50 dark:text-amber-300"
                        }`}
                    >
                      {report.cause}
                    </span>
                  </div>
                  <p className="text-[11px] text-slate-700 dark:text-slate-300 leading-snug whitespace-pre-line mt-0.5">
                    {report.detail}
                  </p>
                </div>
              )
            })
        )}
      </div>
      </div>
    </>
  );
}

// ─── App ──────────────────────────────────────────────────────────────────────


type SidebarView = "search" | "network";
type SheetSnap = "peek" | "half" | "full";

export default function App() {
  const isMobile = useIsMobile();
  const [sheetSnap, setSheetSnap] = useState<SheetSnap>("peek");
  const [dragOffsetY, setDragOffsetY] = useState<number | null>(null);
  const [viewportH, setViewportH] = useState(() => (typeof window !== "undefined" ? window.innerHeight : 800));
  const [isDarkMode, setIsDarkMode] = useState(false);

  useEffect(() => {
    const updateH = () => setViewportH(window.innerHeight);
    window.addEventListener("resize", updateH);
    return () => window.removeEventListener("resize", updateH);
  }, []);

  useEffect(() => {
    if (isDarkMode) {
      document.documentElement.classList.add("dark");
    } else {
      document.documentElement.classList.remove("dark");
    }
  }, [isDarkMode]);

  const [focusedStation, setFocusedStation] = useState<Station | null>(null);
  const clearFocusedStation = useCallback(() => {
    setFocusedStation(null);
  }, []);
  const [stations, setStations] = useState<Station[]>([]);
  const [edges, setEdges] = useState<GraphEdge[]>([]);
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [departureTime, setDepartureTime] = useState("");
  const [showDepTime, setShowDepTime] = useState(false);
  const [selectedIdx, setSelectedIdx] = useState<number | null>(null);
  const [routeDetail, setRouteDetail] = useState<RouteDetail | null>(null);
  const [networkInfo, setNetworkInfo] = useState<NetworkInfo | null>(null);
  const [loading, setLoading] = useState(false);
  const [networkLoading, setNetworkLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [backendOk, setBackendOk] = useState<boolean | null>(null);
  const [sidebarView, setSidebarView] = useState<SidebarView>("search");
  const [expandedSteps, setExpandedSteps] = useState<Set<number>>(new Set());
  const [trafficReports, setTrafficReports] = useState<TrafficReport[]>([]);
  const hasDraggedRef = useRef(false);
  const contentRef = useRef<HTMLDivElement>(null);
  const [addressResult, setAddressResult] = useState<AddressRouteResponse | null>(null);
  const [selectedAddressOption, setSelectedAddressOption] = useState<AddressRouteOption | null>(null);

  // Ref pour le polling refresh — stocke l'intervalle sans déclencher de re-render
  const refreshIntervalRef = useRef<ReturnType<typeof setInterval> | null>(null);

  // ── Mobile bottom sheet snap geometry (GPU-composited translateY) ──────────
  const sheetMetrics = useMemo(() => {
    const fullH = Math.round(viewportH * 0.9);
    const halfH = Math.max(320, Math.round(viewportH * 0.56));
    const peekH = routeDetail ? 168 : 160;
    return {
      fullH,
      offsets: {
        full: 0,
        half: Math.max(0, fullH - halfH),
        peek: Math.max(0, fullH - peekH),
      },
    };
  }, [viewportH, routeDetail]);

  const currentTranslateY = dragOffsetY !== null ? dragOffsetY : sheetMetrics.offsets[sheetSnap];

  // Shared pointer-drag controller for handle, header, and content pull-down
  const startSheetDrag = useCallback((startY: number, pointerId: number | null, captureEl: HTMLElement | null) => {
    hasDraggedRef.current = false;
    const baseOffset = sheetMetrics.offsets[sheetSnap];
    const maxOffset = sheetMetrics.offsets.peek;

    let lastY = startY;
    let lastTime = performance.now();
    let velocityY = 0; // px / ms (positive = dragging down)
    let latestOffset = baseOffset;

    if (captureEl && pointerId !== null) {
      try { captureEl.setPointerCapture(pointerId); } catch { }
    }

    const onPointerMove = (moveEvent: PointerEvent) => {
      const dy = moveEvent.clientY - startY;
      if (!hasDraggedRef.current && Math.abs(dy) < 6) return;
      hasDraggedRef.current = true;

      const now = performance.now();
      const dt = Math.max(1, now - lastTime);
      const instantVy = (moveEvent.clientY - lastY) / dt;
      velocityY = velocityY * 0.4 + instantVy * 0.6;
      lastY = moveEvent.clientY;
      lastTime = now;

      let nextOffset = baseOffset + dy;
      // Rubber-band resistance past top/bottom bounds
      if (nextOffset < 0) {
        nextOffset = nextOffset * 0.22;
      } else if (nextOffset > maxOffset) {
        nextOffset = maxOffset + (nextOffset - maxOffset) * 0.22;
      }
      latestOffset = nextOffset;
      setDragOffsetY(nextOffset);
    };

    const onPointerUp = (upEvent: PointerEvent) => {
      if (captureEl && pointerId !== null) {
        try { captureEl.releasePointerCapture(upEvent.pointerId); } catch { }
      }
      window.removeEventListener("pointermove", onPointerMove);
      window.removeEventListener("pointerup", onPointerUp);
      window.removeEventListener("pointercancel", onPointerUp);

      if (!hasDraggedRef.current) {
        setDragOffsetY(null);
        return;
      }

      const { full, half, peek } = sheetMetrics.offsets;
      let targetSnap: SheetSnap = sheetSnap;

      // Velocity-aware fling physics (MD3 / Apple HIG)
      if (velocityY > 0.35) {
        if (velocityY > 1.1) targetSnap = "peek";
        else targetSnap = sheetSnap === "full" ? "half" : "peek";
      } else if (velocityY < -0.35) {
        if (velocityY < -1.1) targetSnap = "full";
        else targetSnap = sheetSnap === "peek" ? "half" : "full";
      } else {
        // Snap to nearest point
        const candidates: [SheetSnap, number][] = [
          ["full", Math.abs(latestOffset - full)],
          ["half", Math.abs(latestOffset - half)],
          ["peek", Math.abs(latestOffset - peek)],
        ];
        candidates.sort((a, b) => a[1] - b[1]);
        targetSnap = candidates[0][0];
      }

      setSheetSnap(targetSnap);
      setDragOffsetY(null);
    };

    window.addEventListener("pointermove", onPointerMove);
    window.addEventListener("pointerup", onPointerUp);
    window.addEventListener("pointercancel", onPointerUp);
  }, [sheetMetrics, sheetSnap]);

  const handleSheetHeaderPointerDown = useCallback((e: React.PointerEvent<HTMLElement>) => {
    if (!isMobile) return;
    if (e.button !== 0 && e.pointerType === "mouse") return;
    // Let interactive buttons inside the header handle their own taps
    const targetEl = e.target as HTMLElement | null;
    if (targetEl?.closest("button[data-no-drag='true'], input, a")) return;
    startSheetDrag(e.clientY, e.pointerId, e.currentTarget);
  }, [isMobile, startSheetDrag]);

  // Seamless pull-down from top of scrollable sheet content (MD3 rule)
  const contentTouchStartYRef = useRef<number | null>(null);
  const contentDragActiveRef = useRef(false);
  const contentDragLastYRef = useRef(0);
  const contentDragLastTimeRef = useRef(0);
  const contentDragVelRef = useRef(0);
  const contentDragBaseRef = useRef(0);
  const contentDragOffsetRef = useRef(0);

  const handleContentTouchStart = useCallback((e: React.TouchEvent<HTMLDivElement>) => {
    if (!isMobile || e.touches.length !== 1) return;
    contentTouchStartYRef.current = e.touches[0].clientY;
    contentDragActiveRef.current = false;
    contentDragLastYRef.current = e.touches[0].clientY;
    contentDragLastTimeRef.current = performance.now();
    contentDragVelRef.current = 0;
    contentDragBaseRef.current = sheetMetrics.offsets[sheetSnap];
    contentDragOffsetRef.current = contentDragBaseRef.current;
  }, [isMobile, sheetMetrics, sheetSnap]);

  const handleContentTouchMove = useCallback((e: React.TouchEvent<HTMLDivElement>) => {
    if (!isMobile || contentTouchStartYRef.current === null || e.touches.length !== 1) return;
    const el = contentRef.current;
    if (!el) return;

    const currentY = e.touches[0].clientY;
    const dy = currentY - contentTouchStartYRef.current;
    const atTop = el.scrollTop <= 0;

    // Activate sheet drag if pulling down at scrollTop === 0, OR pulling up while in peek
    if (!contentDragActiveRef.current) {
      if ((atTop && dy > 10) || (sheetSnap === "peek" && dy < -10)) {
        contentDragActiveRef.current = true;
      } else {
        return;
      }
    }

    const now = performance.now();
    const dt = Math.max(1, now - contentDragLastTimeRef.current);
    const instantVy = (currentY - contentDragLastYRef.current) / dt;
    contentDragVelRef.current = contentDragVelRef.current * 0.4 + instantVy * 0.6;
    contentDragLastYRef.current = currentY;
    contentDragLastTimeRef.current = now;

    const maxOffset = sheetMetrics.offsets.peek;
    let nextOffset = contentDragBaseRef.current + dy;
    if (nextOffset < 0) nextOffset = nextOffset * 0.22;
    else if (nextOffset > maxOffset) nextOffset = maxOffset + (nextOffset - maxOffset) * 0.22;

    contentDragOffsetRef.current = nextOffset;
    setDragOffsetY(nextOffset);
  }, [isMobile, sheetMetrics, sheetSnap]);

  const handleContentTouchEnd = useCallback(() => {
    if (!contentDragActiveRef.current) {
      contentTouchStartYRef.current = null;
      return;
    }
    contentDragActiveRef.current = false;
    contentTouchStartYRef.current = null;

    const vy = contentDragVelRef.current;
    const latestOffset = contentDragOffsetRef.current;
    const { full, half, peek } = sheetMetrics.offsets;
    let targetSnap: SheetSnap = sheetSnap;

    if (vy > 0.35) {
      targetSnap = vy > 1.1 ? "peek" : (sheetSnap === "full" ? "half" : "peek");
    } else if (vy < -0.35) {
      targetSnap = vy < -1.1 ? "full" : (sheetSnap === "peek" ? "half" : "full");
    } else {
      const candidates: [SheetSnap, number][] = [
        ["full", Math.abs(latestOffset - full)],
        ["half", Math.abs(latestOffset - half)],
        ["peek", Math.abs(latestOffset - peek)],
      ];
      candidates.sort((a, b) => a[1] - b[1]);
      targetSnap = candidates[0][0];
    }

    setSheetSnap(targetSnap);
    setDragOffsetY(null);
  }, [sheetMetrics, sheetSnap]);

  const cycleSheetSnap = useCallback(() => {
    setSheetSnap(prev => (prev === "peek" ? "half" : prev === "half" ? "full" : "peek"));
  }, []);

  const handleSetDepartureFromMap = useCallback((name: string) => {
    setFrom(name);
    setSidebarView("search");
    if (isMobile) setSheetSnap("half");
  }, [isMobile]);

  const handleSetArrivalFromMap = useCallback((name: string) => {
    setTo(name);
    setSidebarView("search");
    if (isMobile) setSheetSnap("half");
  }, [isMobile]);

  const handleMapBackgroundClick = useCallback(() => {
    if (isMobile && sheetSnap !== "peek") {
      setSheetSnap("peek");
    }
  }, [isMobile, sheetSnap]);

  const deduplicatedStations = useMemo(() => {
    const map = new Map<string, Station>();
    stations.forEach(s => {
      if (!s || !s.name) return;
      const line = s.lines?.[0] || "";
      const key = `${s.name}::${line}`;
      if (!map.has(key)) {
        map.set(key, {
          id: s.id,
          name: s.name,
          lat: s.lat,
          lon: s.lon,
          lines: [line],
          wheelchair_boarding: s.wheelchair_boarding,
        });
      }
    });
    return Array.from(map.values());
  }, [stations]);

  // Bootstrap: vérifier le backend, charger stations + edges + trafic
  useEffect(() => {
    api.stations()
      .then(data => { setStations(data); setBackendOk(true); })
      .catch(() => { setBackendOk(false); setStations([]); });
    api.edges()
      .then(data => setEdges(data))
      .catch(() => setEdges([]));
    api.trafficReports()
      .then(data => setTrafficReports(data))
      .catch(() => setTrafficReports([]));
  }, []);


  const loadNetworkInfo = useCallback(async () => {
    setNetworkLoading(true);
    try { setNetworkInfo(await api.connectivity()); }
    catch { setNetworkInfo(null); }
    finally { setNetworkLoading(false); }
  }, []);

  useEffect(() => {
    if (sidebarView === "network") loadNetworkInfo();
  }, [sidebarView, loadNetworkInfo]);

  const reset = useCallback(() => {
    setRouteDetail(null);
    setAddressResult(null);
    setSelectedAddressOption(null);
    setSelectedIdx(null);
    setError(null);
    setExpandedSteps(new Set());
    if (refreshIntervalRef.current) { clearInterval(refreshIntervalRef.current); refreshIntervalRef.current = null; }
  }, []);

  const search = useCallback(async () => {
    if (!from || !to) return;
    setLoading(true);
    setError(null);
    setRouteDetail(null);
    setAddressResult(null);
    setSelectedAddressOption(null);
    setSelectedIdx(null);
    setExpandedSteps(new Set());
    if (refreshIntervalRef.current) { clearInterval(refreshIntervalRef.current); refreshIntervalRef.current = null; }

    try {
      if (!backendOk) {
        await new Promise(r => setTimeout(r, 500));
        return;
      }

      const depTime = showDepTime ? (departureTime || undefined) : undefined;
      const res = await api.addressRoute(from, to, depTime);
      setAddressResult(res);
      if (isMobile) setSheetSnap("half");
    } catch (e) {
      setError("Aucun trajet trouvé. Vérifiez les stations ou adresses.");
    } finally {
      setLoading(false);
    }
  }, [from, to, departureTime, showDepTime, backendOk, isMobile]);

  const selectOption = useCallback(async (idx: number) => {
    setSelectedIdx(idx);
    setRouteDetail(null);
    setExpandedSteps(new Set());
    if (refreshIntervalRef.current) { clearInterval(refreshIntervalRef.current); refreshIntervalRef.current = null; }
    try {
      if (!backendOk) {
        setError("Le serveur est hors ligne. Impossible de charger le détail du trajet.");
      } else {
        const depTime = showDepTime ? (departureTime || undefined) : undefined;
        setRouteDetail(await api.route(from, to, idx, depTime, stations));
        if (isMobile) setSheetSnap("half");
      }
    } catch (e: any) {
      setError("Impossible de charger le détail du trajet : " + (e?.message || String(e)));
    }
  }, [from, to, departureTime, showDepTime, backendOk, stations, isMobile]);

  const selectAddressOption = useCallback((opt: AddressRouteOption) => {
    setSelectedAddressOption(opt);

    // Construire un RouteDetail depuis les legs déjà simulés
    // pour réutiliser le même composant d'affichage que le mode station
    // On filtre tous les segments de marche de opt.legs car ils ne contiennent pas la géométrie des rues (ils provoqueraient des tracés rectilignes).
    const filteredLegs = opt.legs.filter(leg => leg.edge_type !== "walk");

    const allLegs = [
      ...(opt.walk_to_first ? [{
        edge_type: "walk",
        line_name: "",
        station_from: opt.walk_to_first.from_label,
        station_to: opt.walk_to_first.to_label,
        travel_seconds: opt.walk_to_first.duration_seconds,
        wait_seconds: 0,
        departure_time: opt.departure_time,
        arrival_time: "",
        direction: "",
        intermediate_stations: [],
        realtime_departures: [],
        realtime_source: "STATIC",
        stop_id_from: "",
        stop_id_to: "",
        line_id: "",
        geometry: opt.walk_to_first.geometry,
        distance_m: opt.walk_to_first.distance_m,
      } as BackendLeg & { geometry?: [number, number][]; distance_m?: number }] : []),
      ...filteredLegs,
      ...(opt.walk_from_last ? [{
        edge_type: "walk",
        line_name: "",
        station_from: opt.walk_from_last.from_label,
        station_to: opt.walk_from_last.to_label,
        travel_seconds: opt.walk_from_last.duration_seconds,
        wait_seconds: 0,
        departure_time: "",
        arrival_time: opt.arrival_time,
        direction: "",
        intermediate_stations: [],
        realtime_departures: [],
        realtime_source: "STATIC",
        stop_id_from: "",
        stop_id_to: "",
        line_id: "",
        geometry: opt.walk_from_last.geometry,
        distance_m: opt.walk_from_last.distance_m,
      } as BackendLeg & { geometry?: [number, number][]; distance_m?: number }] : []),
    ];

    // Convertir en RouteStep avec géométrie pour la carte
    const steps = legsToStepsWithWalk(allLegs, stations);

    setRouteDetail({
      option_index: opt.option_index,
      duration_minutes: Math.round(opt.total_seconds / 60),
      distance_km: opt.distance_km || 0,
      co2_grams: opt.co2e_g || 0,
      n_transfers: opt.legs.filter(l => l.edge_type === "transfer").length,
      departure_time: formatIsoToTime(opt.departure_time),
      arrival_time: formatIsoToTime(opt.arrival_time),
      steps,
      realtime_source: opt.realtime_source,
    });

    if (isMobile) setSheetSnap("half");
  }, [stations, isMobile]);

  // Polling refresh toutes les 30s quand un détail est affiché
  useEffect(() => {
    if (!routeDetail || !backendOk) return;

    const doRefresh = async () => {
      try {
        const depTime = showDepTime ? (departureTime || undefined) : undefined;
        const res = await api.addressRoute(from, to, depTime);
        const opt = res.options.find(o => o.option_index === routeDetail.option_index);
        if (opt) {
          const filteredLegs = opt.legs.filter(leg => leg.edge_type !== "walk");

          const allLegs = [
            ...(opt.walk_to_first ? [{
              edge_type: "walk",
              line_name: "",
              station_from: opt.walk_to_first.from_label,
              station_to: opt.walk_to_first.to_label,
              travel_seconds: opt.walk_to_first.duration_seconds,
              wait_seconds: 0,
              departure_time: opt.departure_time,
              arrival_time: "",
              direction: "",
              intermediate_stations: [],
              realtime_departures: [],
              realtime_source: "STATIC",
              stop_id_from: "",
              stop_id_to: "",
              line_id: "",
              geometry: opt.walk_to_first.geometry,
              distance_m: opt.walk_to_first.distance_m,
            } as BackendLeg & { geometry?: [number, number][]; distance_m?: number }] : []),
            ...filteredLegs,
            ...(opt.walk_from_last ? [{
              edge_type: "walk",
              line_name: "",
              station_from: opt.walk_from_last.from_label,
              station_to: opt.walk_from_last.to_label,
              travel_seconds: opt.walk_from_last.duration_seconds,
              wait_seconds: 0,
              departure_time: "",
              arrival_time: opt.arrival_time,
              direction: "",
              intermediate_stations: [],
              realtime_departures: [],
              realtime_source: "STATIC",
              stop_id_from: "",
              stop_id_to: "",
              line_id: "",
              geometry: opt.walk_from_last.geometry,
              distance_m: opt.walk_from_last.distance_m,
            } as BackendLeg & { geometry?: [number, number][]; distance_m?: number }] : []),
          ];

          const steps = legsToStepsWithWalk(allLegs, stations);

          setRouteDetail(prev => prev ? {
            option_index: opt.option_index,
            duration_minutes: Math.round(opt.total_seconds / 60),
            distance_km: opt.distance_km || 0,
            co2_grams: opt.co2e_g || 0,
            n_transfers: opt.legs.filter(l => l.edge_type === "transfer").length,
            departure_time: formatIsoToTime(opt.departure_time),
            arrival_time: formatIsoToTime(opt.arrival_time),
            steps,
            realtime_source: opt.realtime_source,
          } : null);
        }
      } catch {
        // Échec silencieux — on conserve l'état actuel
      }
    };

    refreshIntervalRef.current = setInterval(doRefresh, REFRESH_INTERVAL_MS);
    return () => {
      if (refreshIntervalRef.current) { clearInterval(refreshIntervalRef.current); refreshIntervalRef.current = null; }
    };
  }, [routeDetail?.option_index, backendOk, from, to, departureTime, showDepTime, stations]);

  const swap = () => { const t = from; setFrom(to); setTo(t); };
  const toggleStep = (i: number) => setExpandedSteps(prev => {
    const n = new Set(prev); n.has(i) ? n.delete(i) : n.add(i); return n;
  });

  const isStationAccessible = useMemo(() => {
    const accKeys = new Set<string>();
    const accNames = new Set<string>();
    stations.forEach(s => {
      if (s.name && s.wheelchair_boarding === 1) {
        accNames.add(s.name);
        s.lines?.forEach(line => {
          accKeys.add(`${s.name}::${line}`);
        });
      }
    });
    return (name: string, line?: string) => {
      if (!line) return accNames.has(name);
      return accKeys.has(`${name}::${line}`);
    };
  }, [stations]);

  const selectedLines = selectedAddressOption
    ? selectedAddressOption.legs.filter(l => l.edge_type === "travel" && l.line_name).map(l => l.line_name)
    : [];

  const routeLines = useMemo(() => {
    if (!routeDetail) return [];
    return routeDetail.steps.filter(s => s.type === "transit" && s.line).map(s => s.line!);
  }, [routeDetail]);

  const routeStations = useMemo(() => {
    if (!routeDetail) return [];
    const stationsSet = new Set<string>();
    routeDetail.steps.forEach(s => {
      if (s.from_station) stationsSet.add(s.from_station);
      if (s.to_station) stationsSet.add(s.to_station);
      s.stops?.forEach(stopName => stationsSet.add(stopName));
    });
    return Array.from(stationsSet);
  }, [routeDetail]);

  const relevantDisruptions = useMemo(() => {
    if (!routeDetail) return [];
    const filtered = trafficReports.filter(r =>
      r.impacted_objects.some(obj => {
        if (obj.type === "line") {
          return routeLines.includes(obj.name);
        } else {
          return routeStations.some(sName => sName.toLowerCase().includes(obj.name.toLowerCase()) || obj.name.toLowerCase().includes(sName.toLowerCase()));
        }
      })
    );
    const seen = new Set<string>();
    return filtered.filter(r => {
      const key = `${r.title}-${r.detail}`;
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    });
  }, [routeDetail, trafficReports, routeLines, routeStations]);


  return (
    <div className={`flex flex-col md:flex-row h-[100dvh] overflow-hidden relative ${isDarkMode ? "dark" : ""}`}
      style={{ fontFamily: "Inter, system-ui, sans-serif", background: isDarkMode ? "#0e1118" : "#f8fafc" }}>

      {/* ── Sidebar / Mobile Bottom Sheet ── */}
      <aside
        role="complementary"
        aria-label="Panneau de navigation"
        className={[
          // shared
          "flex flex-col overflow-hidden bg-white dark:bg-[#12151e] border-slate-200 dark:border-white/8",
          // mobile: fixed bottom-sheet with GPU-composited translateY
          "fixed bottom-0 left-0 right-0 z-[2000]",
          "rounded-t-[24px] border-t shadow-[0_-8px_30px_rgba(0,0,0,0.14)] dark:shadow-[0_-8px_32px_rgba(0,0,0,0.5)]",
          dragOffsetY !== null ? "transition-none will-change-transform" : "mobile-sheet-spring",
          // tablet: static sidebar, narrower
          "md:relative md:translate-y-0 md:max-h-full md:transition-none",
          "md:rounded-none md:border-t-0 md:border-r md:shadow-none",
          "md:w-[320px] md:shrink-0",
          // desktop: full sidebar width
          "lg:w-[360px]",
        ].join(" ")}
        style={
          isMobile
            ? {
              height: `${sheetMetrics.fullH}px`,
              transform: `translate3d(0, ${currentTranslateY}px, 0)`,
            }
            : undefined
        }
      >

        {/* Mobile draggable header zone (handle + brand bar) */}
        <div
          onPointerDown={handleSheetHeaderPointerDown}
          className="shrink-0 touch-none select-none md:touch-auto"
        >
          {/* Mobile drag handle (MD3: >=44px hit area, tappable to cycle snaps) */}
          <button
            type="button"
            className="md:hidden flex items-center justify-center pt-3 pb-2 w-full min-h-[36px] focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500 cursor-ns-resize"
            onClick={(e) => {
              if (hasDraggedRef.current) {
                e.preventDefault();
                e.stopPropagation();
                return;
              }
              cycleSheetSnap();
            }}
            aria-label={sheetSnap === "peek" ? "Ouvrir le panneau" : sheetSnap === "half" ? "Agrandir le panneau" : "Réduire le panneau"}
            aria-expanded={sheetSnap !== "peek"}
          >
            <div className="w-11 h-1.5 rounded-full bg-slate-300 dark:bg-white/25" aria-hidden="true" />
          </button>

          {/* Header */}
          <div className="flex items-center justify-between px-4 md:px-5 pb-2.5 md:py-4 border-b border-slate-200/80 dark:border-white/8">
            <div className="flex items-center gap-2.5">
              {isDarkMode ? (
                <img src={`${import.meta.env.BASE_URL}logo_dark.png`} alt="Paris'Go Logo" className="w-28 md:w-32 h-7 md:h-8 object-contain" />
              ) : (
                <img src={`${import.meta.env.BASE_URL}logo.png`} alt="Paris'Go Logo" className="w-28 md:w-32 h-7 md:h-8 object-contain" />
              )}
            </div>
            <div className="flex items-center gap-0.5">
              <button
                data-no-drag="true"
                onClick={() => { setSidebarView("search"); if (isMobile && sheetSnap === "peek") setSheetSnap("half"); }}
                className={`w-10 h-10 md:w-auto md:h-auto flex items-center justify-center md:p-1.5 rounded-lg md:rounded-md transition-colors ${sidebarView === "search" ? "bg-slate-200 dark:bg-white/10 text-slate-900 dark:text-white" : "text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-white"}`}
                title="Recherche"
                aria-label="Recherche d'itinéraire"
              >
                <MapIcon className="w-5 h-5 md:w-4 md:h-4" />
              </button>
              <button
                data-no-drag="true"
                onClick={() => { setSidebarView("network"); if (isMobile && sheetSnap === "peek") setSheetSnap("half"); }}
                className={`w-10 h-10 md:w-auto md:h-auto flex items-center justify-center md:p-1.5 rounded-lg md:rounded-md transition-colors ${sidebarView === "network" ? "bg-slate-200 dark:bg-white/10 text-slate-900 dark:text-white" : "text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-white"}`}
                title="Réseau"
                aria-label="Statistiques du réseau"
              >
                <Network className="w-5 h-5 md:w-4 md:h-4" />
              </button>
              <div className="w-px h-5 bg-slate-200 dark:bg-white/10 mx-1" />
              <button
                data-no-drag="true"
                onClick={() => setIsDarkMode(!isDarkMode)}
                className="w-10 h-10 md:w-auto md:h-auto flex items-center justify-center md:p-1.5 rounded-lg md:rounded-md transition-colors text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-white hover:bg-slate-200 dark:hover:bg-white/10"
                title={isDarkMode ? "Thème clair" : "Thème sombre"}
                aria-label={isDarkMode ? "Passer au thème clair" : "Passer au thème sombre"}
              >
                {isDarkMode ? <Sun className="w-5 h-5 md:w-4 md:h-4 text-yellow-500" /> : <Moon className="w-5 h-5 md:w-4 md:h-4" />}
              </button>
            </div>
          </div>

          {/* Mobile Peek Quick-Action Bar (visible when collapsed to peek so user immediately knows what to do) */}
          {isMobile && sheetSnap === "peek" && dragOffsetY === null && (
            <div className="px-4 py-3 bg-white dark:bg-[#12151e]">
              {routeDetail ? (
                <button
                  type="button"
                  data-no-drag="true"
                  onClick={() => setSheetSnap("half")}
                  className="w-full min-h-[48px] flex items-center justify-between gap-2 px-3.5 py-2.5 rounded-xl bg-slate-100 dark:bg-[#1e2433] border border-slate-200/80 dark:border-white/10 active:scale-[0.99] transition-transform"
                >
                  <div className="flex items-center gap-2 min-w-0">
                    <span className="text-sm font-bold font-mono text-slate-900 dark:text-white shrink-0">
                      {fmtMin(routeDetail.duration_minutes)}
                    </span>
                    <span className="text-slate-300 dark:text-white/20">·</span>
                    <div className="flex items-center gap-1 overflow-x-auto no-scrollbar">
                      {selectedLines.slice(0, 4).map((l, i) => (
                        <span key={i} className="flex items-center">
                          {i > 0 && <ChevronRight className="w-2.5 h-2.5 text-slate-400" />}
                          <LineBadge line={l} size="sm" />
                        </span>
                      ))}
                    </div>
                  </div>
                  <span className="flex items-center gap-1 text-xs font-semibold text-blue-600 dark:text-blue-400 shrink-0">
                    Étapes <ChevronUp className="w-4 h-4" />
                  </span>
                </button>
              ) : addressResult && addressResult.options.length > 0 ? (
                <button
                  type="button"
                  data-no-drag="true"
                  onClick={() => setSheetSnap("half")}
                  className="w-full min-h-[48px] flex items-center justify-between px-4 py-2.5 rounded-xl bg-[#FF639C]/15 dark:bg-[#FF9FC2]/15 border border-[#FF639C]/30 text-slate-900 dark:text-white active:scale-[0.99] transition-transform"
                >
                  <span className="text-sm font-semibold">
                    {addressResult.options.length} itinéraire{addressResult.options.length > 1 ? "s" : ""} trouvé{addressResult.options.length > 1 ? "s" : ""}
                  </span>
                  <span className="flex items-center gap-1 text-xs font-semibold text-[#d93672] dark:text-[#FF9FC2]">
                    Voir <ChevronUp className="w-4 h-4" />
                  </span>
                </button>
              ) : (
                <button
                  type="button"
                  data-no-drag="true"
                  onClick={() => { setSidebarView("search"); setSheetSnap("half"); }}
                  className="w-full min-h-[48px] flex items-center justify-between px-4 py-2.5 rounded-xl bg-slate-100 dark:bg-[#1e2433] border border-slate-200 dark:border-white/10 text-left active:scale-[0.99] transition-transform"
                >
                  <span className="flex items-center gap-2.5 text-sm font-medium text-slate-600 dark:text-slate-300 truncate">
                    <Search className="w-4 h-4 text-[#FF639C] shrink-0" />
                    <span className="truncate">
                      {from || to ? `${from || "Départ"} → ${to || "Arrivée"}` : "Où allez-vous ? Planifier un trajet…"}
                    </span>
                  </span>
                  <ChevronUp className="w-4 h-4 text-slate-400 shrink-0" />
                </button>
              )}
            </div>
          )}
        </div>

        {/* Content */}
        <div
          ref={contentRef}
          onTouchStart={handleContentTouchStart}
          onTouchMove={handleContentTouchMove}
          onTouchEnd={handleContentTouchEnd}
          className="flex-1 overflow-y-auto px-4 py-4 space-y-4 mobile-panel-content"
          style={{ scrollbarWidth: "thin" }}
        >

          {backendOk === false && (
            <div className="flex items-center gap-2 px-3 py-2.5 bg-red-900/20 border border-red-500/20 rounded-lg text-xs text-red-400">
              <WifiOff className="w-3.5 h-3.5 shrink-0" /><span>Le serveur est hors ligne. La recherche d'itinéraires est indisponible.</span>
            </div>
          )}

          {sidebarView === "search" && (
            <>
              {!addressResult && (
                <div className="space-y-1 pb-1 hidden md:block">
                  <p className="text-s text-slate-500 dark:text-slate-400 leading-normal">
                    Go, Go, Paris'Go !
                  </p>
                </div>
              )}
              {/* Formulaire */}
              <div className="space-y-2.5 md:space-y-2">
                <SmartInput
                  value={from} onChange={v => { setFrom(v); if (addressResult) reset(); }}
                  placeholder="Départ (adresse ou station)" stations={deduplicatedStations}
                  label="Point de départ"
                  icon={<div className="w-2.5 h-2.5 md:w-2 md:h-2 rounded-full bg-green-400" />}
                />
                <div className="flex items-center gap-2">
                  <div className="flex-1 h-px bg-slate-100 dark:bg-white/5" />
                  <button
                    onClick={swap}
                    aria-label="Inverser départ et arrivée"
                    className="w-10 h-10 md:w-auto md:h-auto flex items-center justify-center md:p-1.5 rounded-lg md:rounded-md bg-slate-100 dark:bg-white/5 hover:bg-slate-200 dark:hover:bg-white/10 text-slate-500 dark:text-slate-400 hover:text-slate-900 dark:hover:text-white active:scale-95 transition-all"
                  >
                    <ArrowLeftRight className="w-4 h-4 md:w-3.5 md:h-3.5" />
                  </button>
                  <div className="flex-1 h-px bg-slate-100 dark:bg-white/5" />
                </div>
                <SmartInput
                  value={to} onChange={v => { setTo(v); if (addressResult) reset(); }}
                  placeholder="Arrivée (adresse ou station)" stations={deduplicatedStations}
                  label="Destination"
                  icon={<div className="w-2.5 h-2.5 md:w-2 md:h-2 rounded-full bg-red-400" />}
                />

                <div>
                  <button onClick={() => setShowDepTime(v => {
                    const next = !v;
                    if (!next) {
                      setDepartureTime("");
                    }
                    return next;
                  })}
                    className="flex items-center gap-2 text-xs text-slate-600 dark:text-slate-500 hover:text-slate-700 dark:text-slate-300 transition-colors py-1.5 px-2 md:p-0">
                    <Clock className="w-3.5 h-3.5 md:w-3 md:h-3" />
                    {showDepTime ? "Retirer l'heure" : "Heure de départ"}
                  </button>
                  {showDepTime && (
                    <input type="time" value={departureTime} onChange={e => setDepartureTime(e.target.value)}
                      className="mt-1.5 w-full bg-slate-50 dark:bg-[#1e2433] border border-slate-200 dark:border-white/10 rounded-xl px-4 py-3 md:py-2 md:px-3 text-base md:text-sm text-slate-900 dark:text-white outline-none focus:border-blue-500/50 transition-colors font-mono" />
                  )}
                </div>
                <button onClick={search} disabled={!from || !to || loading}
                  className="w-full flex items-center justify-center gap-2.5 py-3.5 md:py-2.5 rounded-xl text-base md:text-sm font-semibold transition-all disabled:opacity-40 disabled:cursor-not-allowed bg-[#FF639C]/85 dark:bg-[#FF9FC2]/85 dark:text-black disabled:bg-slate-200 disabled:text-slate-400 dark:disabled:bg-[#1e2433] dark:disabled:text-slate-500 text-white">
                  {loading ? <Loader2 className="w-5 h-5 md:w-4 md:h-4 animate-spin" /> : <Search className="w-5 h-5 md:w-4 md:h-4" />}
                  {loading ? "Recherche…" : "Rechercher"}
                </button>
              </div>

              {/* Erreur */}
              {error && (
                <div className="flex items-start gap-2.5 px-3 py-3 bg-red-900/20 border border-red-500/20 rounded-lg">
                  <AlertCircle className="w-4 h-4 text-red-400 shrink-0 mt-0.5" />
                  <p className="text-xs text-red-300">{error}</p>
                </div>
              )}

              {/* Pas de résultats */}
              {addressResult !== null && addressResult.options.length === 0 && !error && (
                <div className="text-center py-8">
                  <p className="text-slate-600 dark:text-slate-500 text-sm">Aucun trajet disponible</p>
                  <p className="text-slate-600 text-xs mt-1">entre ces deux adresses ou stations</p>
                </div>
              )}

              {/* Résultats mode adresse — liste */}
              {addressResult && addressResult.options.length > 0 && !routeDetail && (
                <div className="space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-semibold text-slate-500 dark:text-slate-400 uppercase tracking-wider">
                      {addressResult.options.length} option{addressResult.options.length > 1 ? "s" : ""}
                    </span>
                    <button onClick={reset}
                      className="text-xs text-slate-500 hover:text-slate-300 transition-colors py-1 px-2">
                      Effacer
                    </button>
                  </div>
                  {addressResult.options.map(opt => (
                    <RouteOptionCard
                      key={opt.option_index}
                      opt={opt}
                      selected={selectedAddressOption?.option_index === opt.option_index}
                      onClick={() => selectAddressOption(opt)}
                    />
                  ))}
                </div>
              )}

              {/* Détail du trajet sélectionné */}
              {routeDetail && (
                <div className="space-y-3">
                  <div className="flex items-center justify-between">
                    <button
                      onClick={() => {
                        setRouteDetail(null);
                        setSelectedIdx(null);
                        setSelectedAddressOption(null);
                      }}
                      className="text-xs text-slate-600 dark:text-slate-500 hover:text-slate-700 dark:text-slate-300 transition-colors py-1 px-2.5 dark:bg-white/5 bg-blue-50 rounded-lg flex items-center gap-1">
                      <ChevronLeft className="w-3 h-3" /> Options
                    </button>
                    <div className="flex items-center gap-2 text-xs text-slate-500 dark:text-slate-400">
                      <span>{fmtDist(routeDetail.distance_km)}</span>
                      <span>·</span>
                      <span className="flex items-center gap-1"><Leaf className="w-3 h-3 text-green-500/70" />{fmtCO2(routeDetail.co2_grams)}</span>
                    </div>
                  </div>

                  {/* Résumé horaire */}
                  {routeDetail.departure_time && routeDetail.arrival_time && (
                    <div className="flex items-center gap-2 px-3 py-3 bg-slate-50 dark:bg-[#1e2433] rounded-xl border border-slate-200 dark:border-white/8">
                      <div className="flex-1 text-center">
                        <div className="text-xl font-bold text-slate-900 dark:text-white font-mono">{routeDetail.departure_time}</div>
                        <div className="text-[10px] text-slate-600 dark:text-slate-500 mt-0.5">Départ</div>
                      </div>
                      <div className="flex-1 flex flex-col items-center gap-1 px-2">
                        <div className="text-[11px] text-slate-500 dark:text-slate-400">{fmtMin(routeDetail.duration_minutes)}</div>
                        <div className="w-full h-px bg-slate-200 dark:bg-white/10" />
                      </div>
                      <div className="flex-1 text-center">
                        <div className="text-xl font-bold text-slate-900 dark:text-white font-mono">{routeDetail.arrival_time}</div>
                        <div className="text-[10px] text-slate-600 dark:text-slate-500 mt-0.5">Arrivée</div>
                      </div>
                    </div>
                  )}

                  {relevantDisruptions.length > 0 && (
                    <RouteDisruptions key={`${from}-${to}-${routeDetail.option_index}`} disruptions={relevantDisruptions} routeLines={routeLines} />
                  )}

                  {/* Étapes */}
                  <div className="bg-slate-100 dark:bg-[#1a1e2b] rounded-xl border border-slate-200 dark:border-white/8 px-4 pt-3 pb-1">

                    {routeDetail.steps.filter(step => !(step.type === "transfer" && step.duration_minutes === 0)).map((step, i, filteredList) => {
                      return (
                        <RouteStepItem key={i} step={step} isLast={i === filteredList.length - 1}
                          expanded={expandedSteps.has(i)} onToggle={() => toggleStep(i)} hideFromStation={false}
                          isStationAccessible={isStationAccessible} />
                      );
                    })}
                  </div>
                </div>
              )}
            </>
          )}

          {sidebarView === "network" && (
            <NetworkPanel info={networkInfo} loading={networkLoading} onRefresh={loadNetworkInfo} />
          )}
        </div>

        {/* Footer */}
        <div className="safe-bottom px-4 py-3 border-t text-[11px] text-slate-600 flex items-center justify-between shrink-0 border-slate-200 dark:border-white/8">
          <span>&copy; 2026 Paris'Go</span>
          <span className="flex items-center gap-1.5">
            <span className={`w-1.5 h-1.5 rounded-full ${backendOk === null ? "bg-yellow-500 animate-pulse" : backendOk ? "bg-green-500" : "bg-red-500"}`} />
            {backendOk === null ? "Connexion…" : backendOk ? "Backend connecté" : "Serveur hors ligne"}
          </span>
        </div>
      </aside>

      {/* ── Carte ── */}
      <main
        aria-label="Carte du réseau de transport"
        className="absolute inset-0 md:relative md:h-auto md:flex-1 z-0"
      >
        {/* Top Floating Controls: single clean row on mobile, independent anchors on desktop */}
        <div className="safe-top px-3 md:p-0 fixed md:static top-0 left-0 right-0 z-[1000] flex items-center gap-2 md:block pointer-events-none">
          <MapStationSearch stations={deduplicatedStations} onSelect={setFocusedStation} inlineMobile />
          <TrafficReportsWidget reports={trafficReports} inlineMobile />
        </div>

        <CustomMap
          focusedStation={focusedStation}
          onFocusedStationClear={clearFocusedStation}
          route={routeDetail}
          addressResult={addressResult}
          stations={deduplicatedStations}
          rawStations={stations}
          edges={edges}
          isDarkMode={isDarkMode}
          isMobile={isMobile}
          onSetDeparture={handleSetDepartureFromMap}
          onSetArrival={handleSetArrivalFromMap}
          onMapBackgroundClick={handleMapBackgroundClick}
          trafficReports={trafficReports}
        />

        {/* Pill de résumé flottante (desktop uniquement ; sur mobile le résumé est intégré dans le tiroir) */}

        {routeDetail && (
          <div className="hidden md:flex absolute bottom-6 left-1/2 -translate-x-1/2 z-[1000] pointer-events-none w-full justify-center px-4">
            <div className="flex items-center justify-center gap-2.5 md:gap-3 px-4 py-2.5 rounded-full shadow-2xl text-xs md:text-sm font-medium text-slate-900 dark:text-white border border-slate-200 dark:border-white/10 max-w-[90vw] md:max-w-none"
              style={{ background: isDarkMode ? "rgba(18,21,30,0.92)" : "rgba(255,255,255,0.92)", backdropFilter: "blur(8px)" }}>
              <span className="font-mono whitespace-nowrap shrink-0 flex flex-row items-center">{routeDetail.departure_time} <ChevronRight className="w-3 h-3 mx-2" /> {routeDetail.arrival_time}</span>
              <span className="text-slate-400 dark:text-white/25 shrink-0">|</span>
              <div className="flex items-center justify-center gap-1 overflow-x-auto no-scrollbar py-0.5 max-w-[60px] sm:max-w-[120px] md:max-w-none shrink-0">
                {selectedLines.map((l, i) => (
                  <span key={i} className="flex items-center">
                    {i > 0 && <ChevronRight className="w-3 h-3" />}
                    <LineBadge line={l} size="sm" />
                  </span>
                ))}
              </div>
              <span className="text-slate-400 dark:text-white/25 shrink-0">|</span>
              <span className="text-green-500 dark:text-green-400 flex items-center gap-1 whitespace-nowrap shrink-0">
                <Leaf className="w-3.5 h-3.5" />{fmtCO2(routeDetail.co2_grams)}
              </span>
            </div>
          </div>
        )}
      </main>
    </div>
  );
}
