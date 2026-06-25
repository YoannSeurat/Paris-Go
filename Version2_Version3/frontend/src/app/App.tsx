import { useState, useEffect, useRef, useCallback, useMemo } from "react";
import {
  Search, Navigation2, Clock, Leaf, AlertCircle,
  WifiOff, RefreshCw, ArrowLeftRight,
  Loader2, ChevronDown, ChevronUp, Network, Map,
  ArrowRight, X, Info, Train,
} from "lucide-react";

// ─── Config ───────────────────────────────────────────────────────────────────

const API_BASE = (import.meta.env.VITE_API_URL as string | undefined) ?? "http://localhost:8000";
const TILE_SIZE = 256;

// ─── Line colors (RATP / SNCF official) ──────────────────────────────────────

const LINE_COLORS: Record<string, { bg: string; text: string }> = {
  "1":  { bg: "#FFCE00", text: "#1a1a1a" },
  "2":  { bg: "#0064B0", text: "#ffffff" },
  "3":  { bg: "#9F9825", text: "#ffffff" },
  "3b": { bg: "#98D4E2", text: "#1a1a1a" },
  "4":  { bg: "#C04191", text: "#ffffff" },
  "5":  { bg: "#F28E42", text: "#ffffff" },
  "6":  { bg: "#83C491", text: "#1a1a1a" },
  "7":  { bg: "#F3A4BA", text: "#1a1a1a" },
  "7b": { bg: "#83C491", text: "#1a1a1a" },
  "8":  { bg: "#CEADD2", text: "#1a1a1a" },
  "9":  { bg: "#D5C900", text: "#1a1a1a" },
  "10": { bg: "#C9910D", text: "#ffffff" },
  "11": { bg: "#8D5E2A", text: "#ffffff" },
  "12": { bg: "#00814F", text: "#ffffff" },
  "13": { bg: "#98D4E2", text: "#1a1a1a" },
  "14": { bg: "#662483", text: "#ffffff" },
  "A":  { bg: "#E2001A", text: "#ffffff" },
  "B":  { bg: "#5190CC", text: "#ffffff" },
  "C":  { bg: "#FFCE00", text: "#1a1a1a" },
  "D":  { bg: "#00814F", text: "#ffffff" },
  "E":  { bg: "#B15CD1", text: "#ffffff" },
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
}

interface GraphEdge {
  source: string;
  target: string;
  line: string;
  weight?: number;
}

interface RouteOption {
  option_index: number;
  duration_minutes: number;
  distance_km: number;
  co2_grams: number;
  n_transfers: number;
  departure_time?: string;
  arrival_time?: string;
  lines: string[];
  summary?: string;
}

interface RealtimeDeparture {
  destination: string;
  time: string;
  delay_minutes: number;
  platform?: string;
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
  n_stops?: number;
  stops?: string[];
  realtime_departures?: RealtimeDeparture[];
  geometry?: [number, number][];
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
  message?: string;
}

interface NetworkInfo {
  status: "ok" | "degraded" | "unavailable";
  n_nodes: number;
  n_edges: number;
  n_lines: number;
  connected_components?: number;
}

// ─── API client ───────────────────────────────────────────────────────────────

class ApiError extends Error {
  constructor(public status: number, msg: string) { super(msg); }
}

async function apiFetch<T>(path: string): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, { signal: AbortSignal.timeout(8000) });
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
    delay_minutes: delayMinutes
  };
}

function parseRouteSteps(path: any[], stations: Station[]): RouteStep[] {
  if (!path || path.length === 0) return [];

  const stationCoordsByName: { [name: string]: [number, number] } = {};
  stations.forEach(s => {
    if (s && s.name) {
      stationCoordsByName[s.name] = [s.lat, s.lon];
    }
  });

  const steps: RouteStep[] = [];
  let currentStep: RouteStep | null = null;

  for (let i = 0; i < path.length; i++) {
    const node = path[i];
    
    if (i === 0) {
      continue;
    }

    const prevNode = path[i - 1];
    const edgeType = node.edge_type;
    const weightSeconds = node.weight ?? 0;
    const weightMinutes = Math.round(weightSeconds / 60);

    if (edgeType === "transfer") {
      if (currentStep) {
        steps.push(currentStep);
        currentStep = null;
      }
      const fromCoords = stationCoordsByName[prevNode.station_name] || [0, 0];
      const toCoords = stationCoordsByName[node.station_name] || [0, 0];
      steps.push({
        type: "transfer",
        from_station: prevNode.station_name,
        to_station: node.station_name,
        duration_minutes: weightMinutes || 1,
        geometry: [fromCoords, toCoords],
      });
    } else {
      if (currentStep && currentStep.type === "transit" && currentStep.line === prevNode.line_name) {
        currentStep.to_station = node.station_name;
        currentStep.duration_minutes += weightMinutes;
        if (currentStep.stops) {
          currentStep.stops.push(node.station_name);
        }
        if (currentStep.n_stops !== undefined) {
          currentStep.n_stops += 1;
        }
        const coords = stationCoordsByName[node.station_name];
        if (coords && currentStep.geometry) {
          currentStep.geometry.push(coords);
        }
      } else {
        if (currentStep) {
          steps.push(currentStep);
        }
        const fromCoords = stationCoordsByName[prevNode.station_name] || [0, 0];
        const toCoords = stationCoordsByName[node.station_name] || [0, 0];
        currentStep = {
          type: "transit",
          line: prevNode.line_name,
          from_station: prevNode.station_name,
          to_station: node.station_name,
          duration_minutes: weightMinutes,
          n_stops: 1,
          stops: [prevNode.station_name, node.station_name],
          geometry: [fromCoords, toCoords],
        };
      }
    }
  }

  if (currentStep) {
    steps.push(currentStep);
  }

  return steps;
}

const api = {
  stations: () => apiFetch<BackendStationNode[]>("/api/stations").then(data =>
    data.map(item => ({
      id: item.node_id,
      name: item.station_name || "",
      lat: item.lat ?? 0,
      lon: item.lon ?? 0,
      lines: item.line_name ? [item.line_name] : []
    }))
  ),
  connectivity: () => apiFetch<any>("/api/connectivity").then(res => ({
    status: res.is_connected ? "ok" : "degraded",
    n_nodes: res.node_count ?? 0,
    n_edges: res.edge_count ?? 0,
    n_lines: 16,
    connected_components: res.is_connected ? 1 : 2
  }) as NetworkInfo),
  edges: () => apiFetch<BackendEdge[]>("/api/edges").then(data =>
    data.map(item => ({
      source: item.from_node,
      target: item.to_node,
      line: item.line_name ?? "",
      weight: item.weight
    }))
  ),
  routeOptions: (from: string, to: string, dep?: string, stations: Station[] = []) => {
    const formattedDep = formatDepartureTime(dep);
    const p = new URLSearchParams({ source: from, target: to });
    if (formattedDep) p.set("departure_time", formattedDep);
    return apiFetch<any>(`/api/route/options?${p}`).then(res => {
      if (!res || !res.options) return [];
      return res.options.map((opt: any) => {
        const steps = parseRouteSteps(opt.path || [], stations);
        const lines = steps.filter(s => s.type === "transit" && s.line).map(s => s.line!);
        const lineSummaries = steps
          .filter(s => s.type === "transit" && s.line)
          .map(s => s.line);
        const summary = lineSummaries.length > 0
          ? `Métro ${lineSummaries.join(" → ")}`
          : "Direct à pied";
        const durationMinutes = Math.round(opt.duration_static / 60);
        
        const baseTime = parseBaseTime(dep);
        const { departureStr, arrivalStr } = getFormattedTimes(baseTime, durationMinutes);

        return {
          option_index: opt.option_index,
          duration_minutes: durationMinutes,
          distance_km: opt.distance_km,
          co2_grams: opt.co2e_g,
          n_transfers: Math.max(0, steps.filter(s => s.type === "transfer").length),
          lines: lines,
          summary: summary,
          departure_time: departureStr,
          arrival_time: arrivalStr,
        } as RouteOption;
      });
    });
  },
  route: (from: string, to: string, idx: number, dep?: string, stations: Station[] = []) => {
    const formattedDep = formatDepartureTime(dep);
    const p = new URLSearchParams({ source: from, target: to, option_index: String(idx) });
    if (formattedDep) p.set("departure_time", formattedDep);
    return apiFetch<any>(`/api/route?${p}`).then(res => {
      const durationSeconds = res.duration_realtime ?? res.duration_static;
      const durationMinutes = Math.round(durationSeconds / 60);
      const steps = parseRouteSteps(res.path || [], stations);
      const baseTime = parseBaseTime(dep);
      const { departureStr, arrivalStr } = getFormattedTimes(baseTime, durationMinutes);

      let transitIdx = 0;
      steps.forEach(step => {
        if (step.type === "transit") {
          const backendDep = res.realtime_departures?.[transitIdx];
          if (backendDep) {
            step.realtime_departures = [parseRealtimeDeparture(backendDep)];
          }
          transitIdx++;
        }
      });

      return {
        option_index: idx,
        duration_minutes: durationMinutes,
        distance_km: res.distance_km,
        co2_grams: res.co2e_g,
        n_transfers: Math.max(0, steps.filter(s => s.type === "transfer").length),
        departure_time: departureStr,
        arrival_time: arrivalStr,
        steps: steps,
        message: res.realtime_departures && res.realtime_departures.length > 0
          ? `Départs temps réel récupérés pour les quais.`
          : undefined
      } as RouteDetail;
    });
  },
};

// ─── Demo / fallback data ─────────────────────────────────────────────────────

const DEMO_STATIONS: Station[] = [
  { id: "chatelet",               name: "Châtelet–Les Halles",        lat: 48.8604, lon: 2.3474, lines: ["1","4","7","11","14","A","B","D"] },
  { id: "nation",                 name: "Nation",                      lat: 48.8483, lon: 2.3961, lines: ["1","2","6","9","A"] },
  { id: "gare-du-nord",           name: "Gare du Nord",                lat: 48.8809, lon: 2.3553, lines: ["4","5","B","D","E"] },
  { id: "opera",                  name: "Opéra",                       lat: 48.8722, lon: 2.3316, lines: ["3","7","8"] },
  { id: "republique",             name: "République",                   lat: 48.8675, lon: 2.3633, lines: ["3","5","8","9","11"] },
  { id: "bastille",               name: "Bastille",                    lat: 48.8533, lon: 2.3692, lines: ["1","5","8"] },
  { id: "montparnasse",           name: "Montparnasse–Bienvenüe",      lat: 48.8421, lon: 2.3222, lines: ["4","6","12","13"] },
  { id: "saint-lazare",           name: "Saint-Lazare",                lat: 48.8757, lon: 2.3250, lines: ["3","9","12","13","14","A","E"] },
  { id: "invalides",              name: "Invalides",                   lat: 48.8617, lon: 2.3133, lines: ["8","13","C"] },
  { id: "defense",                name: "La Défense",                  lat: 48.8913, lon: 2.2382, lines: ["1","A"] },
  { id: "vincennes",              name: "Château de Vincennes",        lat: 48.8447, lon: 2.4390, lines: ["1"] },
  { id: "gare-de-lyon",           name: "Gare de Lyon",                lat: 48.8448, lon: 2.3739, lines: ["1","14","A","D"] },
  { id: "porte-de-clignancourt",  name: "Porte de Clignancourt",       lat: 48.8986, lon: 2.3447, lines: ["4"] },
  { id: "gabriel-peri",           name: "Gabriel Péri",                lat: 48.9124, lon: 2.2957, lines: ["13"] },
  { id: "hotel-de-ville",         name: "Hôtel de Ville",              lat: 48.8576, lon: 2.3527, lines: ["1","11"] },
  { id: "saint-paul",             name: "Saint-Paul",                  lat: 48.8548, lon: 2.3587, lines: ["1"] },
  { id: "reuilly-diderot",        name: "Reuilly–Diderot",             lat: 48.8496, lon: 2.3872, lines: ["1","8"] },
];

const DEMO_EDGES: GraphEdge[] = [
  // Line 1: La Défense ↔ … ↔ Châtelet ↔ … ↔ Nation ↔ Vincennes
  { source: "defense",               target: "chatelet",               line: "1" },
  { source: "chatelet",              target: "hotel-de-ville",         line: "1" },
  { source: "hotel-de-ville",        target: "saint-paul",             line: "1" },
  { source: "saint-paul",            target: "bastille",               line: "1" },
  { source: "bastille",              target: "gare-de-lyon",           line: "1" },
  { source: "gare-de-lyon",          target: "reuilly-diderot",        line: "1" },
  { source: "reuilly-diderot",       target: "nation",                 line: "1" },
  { source: "nation",                target: "vincennes",              line: "1" },
  // Line 4: Clignancourt ↔ Gare du Nord ↔ Châtelet ↔ Montparnasse
  { source: "porte-de-clignancourt", target: "gare-du-nord",          line: "4" },
  { source: "gare-du-nord",          target: "chatelet",               line: "4" },
  { source: "chatelet",              target: "montparnasse",           line: "4" },
  // Line 5: Gare du Nord ↔ République ↔ Bastille ↔ Gare de Lyon
  { source: "gare-du-nord",          target: "republique",             line: "5" },
  { source: "republique",            target: "bastille",               line: "5" },
  { source: "bastille",              target: "gare-de-lyon",           line: "5" },
  // Line 8: Invalides ↔ Opéra ↔ Bastille ↔ Reuilly-Diderot
  { source: "invalides",             target: "opera",                  line: "8" },
  { source: "opera",                 target: "bastille",               line: "8" },
  { source: "bastille",              target: "reuilly-diderot",        line: "8" },
  // Line 9: Saint-Lazare ↔ Opéra ↔ République ↔ Nation
  { source: "saint-lazare",          target: "opera",                  line: "9" },
  { source: "opera",                 target: "republique",             line: "9" },
  { source: "republique",            target: "nation",                 line: "9" },
  // Line 11: Châtelet ↔ République
  { source: "chatelet",              target: "republique",             line: "11" },
  // Line 12: Saint-Lazare ↔ Montparnasse
  { source: "saint-lazare",          target: "montparnasse",           line: "12" },
  // Line 13: Gabriel Péri ↔ Saint-Lazare ↔ Invalides ↔ Montparnasse
  { source: "gabriel-peri",          target: "saint-lazare",           line: "13" },
  { source: "saint-lazare",          target: "invalides",              line: "13" },
  { source: "invalides",             target: "montparnasse",           line: "13" },
  // Line 14: Saint-Lazare ↔ Châtelet ↔ Gare de Lyon ↔ Nation
  { source: "saint-lazare",          target: "chatelet",               line: "14" },
  { source: "chatelet",              target: "gare-de-lyon",           line: "14" },
  { source: "gare-de-lyon",          target: "nation",                 line: "14" },
  // RER A: La Défense ↔ Châtelet ↔ Gare de Lyon ↔ Nation ↔ Vincennes
  { source: "defense",               target: "chatelet",               line: "A" },
  { source: "chatelet",              target: "gare-de-lyon",           line: "A" },
  { source: "gare-de-lyon",          target: "nation",                 line: "A" },
  { source: "nation",                target: "vincennes",              line: "A" },
  // RER B/D: Gare du Nord ↔ Châtelet ↔ Gare de Lyon
  { source: "gare-du-nord",          target: "chatelet",               line: "B" },
  { source: "gare-du-nord",          target: "chatelet",               line: "D" },
  { source: "chatelet",              target: "gare-de-lyon",           line: "D" },
  // RER E: Saint-Lazare ↔ Gare du Nord
  { source: "saint-lazare",          target: "gare-du-nord",           line: "E" },
];

const DEMO_OPTIONS: RouteOption[] = [
  { option_index: 0, duration_minutes: 12, distance_km: 5.2, co2_grams: 28, n_transfers: 0, departure_time: "08:34", arrival_time: "08:46", lines: ["1"], summary: "Métro 1 direct" },
  { option_index: 1, duration_minutes: 16, distance_km: 6.1, co2_grams: 32, n_transfers: 1, departure_time: "08:36", arrival_time: "08:52", lines: ["14","A"], summary: "Métro 14 + RER A" },
  { option_index: 2, duration_minutes: 31, distance_km: 6.8, co2_grams: 52, n_transfers: 2, departure_time: "08:38", arrival_time: "09:09", lines: ["9","8"], summary: "Métro 9 + Métro 8" },
];

const DEMO_ROUTE: RouteDetail = {
  option_index: 0, duration_minutes: 12, distance_km: 5.2, co2_grams: 28,
  n_transfers: 0, departure_time: "08:34", arrival_time: "08:46",
  steps: [{
    type: "transit", line: "1",
    from_station: "Châtelet–Les Halles", to_station: "Nation",
    duration_minutes: 12, distance_km: 5.2,
    departure_time: "08:34", arrival_time: "08:46", n_stops: 7,
    stops: ["Châtelet", "Hôtel de Ville", "Saint-Paul", "Bastille", "Gare de Lyon", "Reuilly-Diderot", "Nation"],
    realtime_departures: [
      { destination: "Château de Vincennes", time: "08:34", delay_minutes: 0, platform: "Voie A" },
      { destination: "Château de Vincennes", time: "08:40", delay_minutes: 2, platform: "Voie A" },
    ],
    geometry: [
      [48.8604, 2.3474],[48.8576, 2.3527],[48.8548, 2.3587],
      [48.8533, 2.3692],[48.8448, 2.3739],[48.8496, 2.3872],[48.8483, 2.3961],
    ],
  }],
};

const DEMO_NETWORK: NetworkInfo = {
  status: "ok", n_nodes: 1842, n_edges: 4216, n_lines: 27, connected_components: 1,
};

// ─── Formatting ───────────────────────────────────────────────────────────────

function fmtMin(m: number)  { return m < 60 ? `${m} min` : `${Math.floor(m / 60)}h${String(m % 60).padStart(2, "0")}`; }
function fmtCO2(g: number)  { return g < 1000 ? `${g} g` : `${(g / 1000).toFixed(1)} kg`; }
function fmtDist(km: number){ return km < 1 ? `${Math.round(km * 1000)} m` : `${km.toFixed(1)} km`; }

// ─── Web Mercator projection ──────────────────────────────────────────────────

function ll2world(lat: number, lon: number): [number, number] {
  const x = (lon + 180) / 360;
  const s = Math.sin((lat * Math.PI) / 180);
  const y = 0.5 - Math.log((1 + s) / (1 - s)) / (4 * Math.PI);
  return [x, y];
}

function world2px(
  wx: number, wy: number,
  cwx: number, cwy: number,
  zoom: number, W: number, H: number,
): [number, number] {
  const scale = Math.pow(2, zoom) * TILE_SIZE;
  return [(wx - cwx) * scale + W / 2, (wy - cwy) * scale + H / 2];
}

function computeView(route: RouteDetail | null): { lat: number; lon: number; zoom: number } {
  if (!route) return { lat: 48.856, lon: 2.352, zoom: 13 };
  const pts: [number, number][] = [];
  route.steps.forEach(s => s.geometry?.forEach(p => pts.push(p)));
  if (pts.length < 2) return { lat: 48.856, lon: 2.352, zoom: 13 };
  const lats = pts.map(p => p[0]);
  const lons = pts.map(p => p[1]);
  const lat = (Math.min(...lats) + Math.max(...lats)) / 2;
  const lon = (Math.min(...lons) + Math.max(...lons)) / 2;
  const span = Math.max(Math.max(...lats) - Math.min(...lats), Math.max(...lons) - Math.min(...lons));
  return { lat, lon, zoom: span > 0.2 ? 11 : span > 0.08 ? 12 : 13 };
}

// ─── Custom tile + SVG map ────────────────────────────────────────────────────

interface MapProps {
  route: RouteDetail | null;
  stations: Station[];
  edges: GraphEdge[];
}

function CustomMap({ route, stations, edges }: MapProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [W, setW] = useState(800);
  const [H, setH] = useState(600);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const { width, height } = el.getBoundingClientRect();
    if (width > 0) setW(width);
    if (height > 0) setH(height);
    const ro = new ResizeObserver(entries => {
      const r = entries[0].contentRect;
      if (r.width > 0)  setW(r.width);
      if (r.height > 0) setH(r.height);
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const { lat: clat, lon: clon, zoom } = useMemo(() => computeView(route), [route]);
  const n2 = Math.pow(2, zoom);
  const [cwx, cwy] = ll2world(clat, clon);

  // Station lookup by id
  const stationById = useMemo(
    () => Object.fromEntries(stations.filter(s => s && s.id).map(s => [s.id, s])),
    [stations],
  );

  // Tiles grid
  const tiles = useMemo(() => {
    if (W === 0 || H === 0) return [];
    const ctx = cwx * n2;
    const cty = cwy * n2;
    const hw = Math.ceil(W / (2 * TILE_SIZE)) + 1;
    const hh = Math.ceil(H / (2 * TILE_SIZE)) + 1;
    const out: { tx: number; ty: number; left: number; top: number; key: string }[] = [];
    for (let dx = -hw; dx <= hw; dx++) {
      for (let dy = -hh; dy <= hh; dy++) {
        const tx = Math.floor(ctx) + dx;
        const ty = Math.floor(cty) + dy;
        if (tx < 0 || ty < 0 || tx >= n2 || ty >= n2) continue;
        out.push({
          tx, ty,
          left: (tx - ctx) * TILE_SIZE + W / 2,
          top:  (ty - cty) * TILE_SIZE + H / 2,
          key: `${zoom}/${tx}/${ty}`,
        });
      }
    }
    return out;
  }, [cwx, cwy, n2, zoom, W, H]);

  // Metro network edges (shown when no route selected)
  const networkLines = useMemo(() => {
    if (route || W === 0) return [];
    return edges.flatMap(e => {
      const s = stationById[e.source];
      const t = stationById[e.target];
      if (!s || !t) return [];
      const [x1, y1] = world2px(...ll2world(s.lat, s.lon), cwx, cwy, zoom, W, H);
      const [x2, y2] = world2px(...ll2world(t.lat, t.lon), cwx, cwy, zoom, W, H);
      return [{ x1, y1, x2, y2, color: getLineBg(e.line), key: `${e.source}-${e.target}-${e.line}` }];
    });
  }, [route, edges, stationById, cwx, cwy, zoom, W, H]);

  // Station dots (shown when no route selected)
  const stationDots = useMemo(() => {
    if (route || W === 0) return [];
    return stations
      .filter(s => s && s.lat !== undefined && s.lon !== undefined)
      .map(s => {
        const [x, y] = world2px(...ll2world(s.lat, s.lon), cwx, cwy, zoom, W, H);
        return { ...s, x, y };
      })
      .filter(s => s.x > -10 && s.x < W + 10 && s.y > -10 && s.y < H + 10);
  }, [route, stations, cwx, cwy, zoom, W, H]);

  // Route polylines
  const routeLines = useMemo(() => {
    if (!route || W === 0) return [];
    return route.steps
      .filter(s => s.geometry && s.geometry.length > 1)
      .map(s => ({
        color: s.line ? getLineBg(s.line) : "#94a3b8",
        points: s.geometry!.map(([lat, lon]) =>
          world2px(...ll2world(lat, lon), cwx, cwy, zoom, W, H)
        ),
      }));
  }, [route, cwx, cwy, zoom, W, H]);

  // Origin / destination
  const { originPt, destPt } = useMemo(() => {
    if (!route?.steps?.length || W === 0) return { originPt: null, destPt: null };
    const first = route.steps[0];
    const last  = route.steps[route.steps.length - 1];
    const og = first.geometry;
    const dg = last.geometry;
    return {
      originPt: og?.length ? world2px(...ll2world(og[0][0], og[0][1]), cwx, cwy, zoom, W, H) : null,
      destPt:   dg?.length ? world2px(...ll2world(dg[dg.length-1][0], dg[dg.length-1][1]), cwx, cwy, zoom, W, H) : null,
    };
  }, [route, cwx, cwy, zoom, W, H]);

  return (
    <div ref={containerRef} className="relative w-full h-full overflow-hidden" style={{ background: "#e8e0d5" }}>
      {/* OSM tiles */}
      {tiles.map(({ tx, ty, left, top, key }) => (
        <img
          key={key}
          src={`https://tile.openstreetmap.org/${zoom}/${tx}/${ty}.png`}
          alt=""
          draggable={false}
          referrerPolicy="no-referrer"
          className="absolute select-none"
          style={{ left, top, width: TILE_SIZE, height: TILE_SIZE }}
        />
      ))}

      {/* SVG overlay */}
      <svg
        className="absolute inset-0 pointer-events-none"
        style={{ width: "100%", height: "100%", zIndex: 10 }}
      >
        {/* Network edges */}
        {networkLines.map(({ x1, y1, x2, y2, color, key }) => (
          <line key={key} x1={x1} y1={y1} x2={x2} y2={y2} stroke={color} strokeWidth={3} strokeOpacity={0.75} strokeLinecap="round" />
        ))}

        {/* Station dots */}
        {stationDots.map(s => (
          <circle key={s.id} cx={s.x} cy={s.y} r={5}
            fill="#fff" stroke={s.lines?.[0] ? getLineBg(s.lines[0]) : "#64748b"}
            strokeWidth={2.5} />
        ))}

        {/* Route polylines */}
        {routeLines.map((pl, i) => (
          <polyline
            key={i}
            points={pl.points.map(([x, y]) => `${x},${y}`).join(" ")}
            fill="none" stroke={pl.color} strokeWidth={5}
            strokeLinecap="round" strokeLinejoin="round" opacity={0.92}
          />
        ))}

        {/* Origin marker */}
        {originPt && (
          <>
            <circle cx={originPt[0]} cy={originPt[1]} r={10} fill="#22c55e" stroke="#fff" strokeWidth={2.5} />
            <circle cx={originPt[0]} cy={originPt[1]} r={4}  fill="#fff" />
          </>
        )}

        {/* Destination marker */}
        {destPt && (
          <>
            <circle cx={destPt[0]} cy={destPt[1]} r={10} fill="#ef4444" stroke="#fff" strokeWidth={2.5} />
            <circle cx={destPt[0]} cy={destPt[1]} r={4}  fill="#fff" />
          </>
        )}
      </svg>

      {/* Attribution */}
      <div className="absolute bottom-2 right-2 text-[10px] text-slate-600 bg-white/80 px-1.5 py-0.5 rounded select-none" style={{ zIndex: 20 }}>
        © <a href="https://openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer" className="underline">OpenStreetMap</a>
      </div>
    </div>
  );
}

// ─── LineBadge ────────────────────────────────────────────────────────────────

function LineBadge({ line, size = "sm" }: { line: string; size?: "sm" | "md" | "lg" }) {
  const { bg, text } = getLineColor(line);
  const label = lineKey(line).slice(0, 2);
  const cls = size === "lg" ? "w-8 h-8 text-sm" : size === "md" ? "w-6 h-6 text-xs" : "w-5 h-5 text-[10px]";
  return (
    <span
      className={`inline-flex items-center justify-center font-bold rounded font-mono shrink-0 leading-none ${cls}`}
      style={{ backgroundColor: bg, color: text }}
    >
      {label}
    </span>
  );
}

// ─── StationInput ─────────────────────────────────────────────────────────────

function StationInput({
  value, onChange, placeholder, stations, icon,
}: {
  value: string;
  onChange: (v: string) => void;
  placeholder: string;
  stations: Station[];
  icon: React.ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState(value);
  const ref = useRef<HTMLDivElement>(null);

  // Only sync from parent when parent sets a real station name (not "")
  useEffect(() => { if (value) setQuery(value); }, [value]);

  const matches = useMemo(
    () => stations.filter(s => s && s.name && s.name.toLowerCase().includes(query.toLowerCase()) && query.length > 0).slice(0, 7),
    [stations, query],
  );

  useEffect(() => {
    const handler = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", handler);
    return () => document.removeEventListener("mousedown", handler);
  }, []);

  const clear = () => { setQuery(""); onChange(""); setOpen(false); };

  return (
    <div ref={ref} className="relative">
      <div className="flex items-center gap-2 bg-[#1e2433] border border-white/10 rounded-lg px-3 py-2.5 focus-within:border-blue-500/50 transition-colors">
        <span className="shrink-0">{icon}</span>
        <input
          value={query}
          onChange={e => { setQuery(e.target.value); setOpen(true); }}
          onFocus={() => setOpen(true)}
          placeholder={placeholder}
          className="bg-transparent outline-none text-sm text-white placeholder:text-slate-500 w-full"
        />
        {query && (
          <button onClick={clear} className="text-slate-500 hover:text-slate-300 transition-colors shrink-0">
            <X className="w-3.5 h-3.5" />
          </button>
        )}
      </div>
      {open && matches.length > 0 && (
        <div className="absolute z-50 top-full mt-1 left-0 right-0 bg-[#1e2433] border border-white/10 rounded-lg shadow-2xl overflow-hidden">
          {matches.map(s => (
            <button
              key={s.id}
              className="w-full flex items-center gap-2.5 px-3 py-2 text-sm text-slate-200 hover:bg-white/6 transition-colors text-left"
              onMouseDown={e => {
                e.preventDefault();
                setQuery(s.name);
                onChange(s.name);
                setOpen(false);
              }}
            >
              <Navigation2 className="w-3.5 h-3.5 text-slate-500 shrink-0" />
              <span className="flex-1 truncate">{s.name}</span>
              <div className="flex gap-1 shrink-0">
                {s.lines?.slice(0, 3).map(l => <LineBadge key={l} line={l} size="sm" />)}
              </div>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

// ─── RouteOptionCard ──────────────────────────────────────────────────────────

function RouteOptionCard({ opt, selected, onClick }: { opt: RouteOption; selected: boolean; onClick: () => void }) {
  return (
    <button
      onClick={onClick}
      className={`w-full text-left rounded-xl border px-4 py-3 transition-all ${
        selected
          ? "bg-blue-600/20 border-blue-500/50 ring-1 ring-blue-500/30"
          : "bg-[#1e2433] border-white/8 hover:bg-white/5 hover:border-white/15"
      }`}
    >
      <div className="flex items-start justify-between gap-3">
        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-1.5 flex-wrap mb-1.5">
            {opt.lines.map((l, i) => (
              <span key={i} className="flex items-center gap-1">
                {i > 0 && <ArrowRight className="w-2.5 h-2.5 text-slate-500" />}
                <LineBadge line={l} size="md" />
              </span>
            ))}
          </div>
          {opt.summary && <p className="text-xs text-slate-400 truncate">{opt.summary}</p>}
        </div>
        <div className="text-right shrink-0">
          <div className="text-lg font-semibold text-white font-mono">{fmtMin(opt.duration_minutes)}</div>
          {opt.departure_time && opt.arrival_time && (
            <div className="text-[11px] text-slate-400 font-mono">{opt.departure_time} → {opt.arrival_time}</div>
          )}
        </div>
      </div>
      <div className="flex items-center gap-3 mt-2 text-[11px] text-slate-400">
        <span>{fmtDist(opt.distance_km)}</span>
        <span className="text-slate-600">·</span>
        <span className="flex items-center gap-1"><Leaf className="w-3 h-3 text-green-500/70" />{fmtCO2(opt.co2_grams)}</span>
        {opt.n_transfers > 0 && (
          <><span className="text-slate-600">·</span><span>{opt.n_transfers} corresp.</span></>
        )}
      </div>
    </button>
  );
}

// ─── RouteStepItem ────────────────────────────────────────────────────────────

function RouteStepItem({ step, isLast, expanded, onToggle }: {
  step: RouteStep; isLast: boolean; expanded: boolean; onToggle: () => void;
}) {
  const isTransit = step.type === "transit";
  const lineColor = step.line ? getLineBg(step.line) : "#334155";

  return (
    <div className="flex gap-3">
      <div className="flex flex-col items-center shrink-0 w-3">
        <div className={`w-2.5 h-2.5 rounded-full mt-1 shrink-0 ${isTransit ? "bg-blue-400" : "bg-slate-600"}`} />
        {!isLast && (
          <div className="w-0.5 flex-1 mt-1" style={{ backgroundColor: isTransit ? lineColor : "rgba(255,255,255,0.08)" }} />
        )}
      </div>
      <div className="flex-1 pb-4 min-w-0">
        <div className="flex items-center gap-1.5 mb-0.5">
          {step.departure_time && <span className="text-[11px] font-mono text-slate-400 shrink-0">{step.departure_time}</span>}
          <span className="text-sm font-medium text-white truncate">{step.from_station}</span>
        </div>

        {isTransit && step.line && (
          <div className="flex items-center gap-2 my-1.5">
            <LineBadge line={step.line} size="md" />
            <span className="text-xs text-slate-400">{step.n_stops} arrêts · {fmtMin(step.duration_minutes)}</span>
            {(step.stops?.length ?? 0) > 2 && (
              <button onClick={onToggle} className="ml-auto text-slate-500 hover:text-slate-300 transition-colors p-0.5">
                {expanded ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
              </button>
            )}
          </div>
        )}

        {step.type === "walk" && (
          <div className="text-xs text-slate-500 my-1.5">
            À pied · {fmtMin(step.duration_minutes)}
            {step.distance_km !== undefined && ` · ${fmtDist(step.distance_km)}`}
          </div>
        )}

        {expanded && step.stops && (
          <div className="ml-2 mb-2 space-y-0.5">
            {step.stops.slice(1, -1).map(s => (
              <div key={s} className="text-[11px] text-slate-500 flex items-center gap-1.5">
                <div className="w-1 h-1 rounded-full bg-slate-600 shrink-0" />
                {s}
              </div>
            ))}
          </div>
        )}

        {step.realtime_departures && step.realtime_departures.length > 0 && (
          <div className="flex gap-1.5 flex-wrap mb-2">
            {step.realtime_departures.slice(0, 3).map((d, i) => (
              <span key={i} className={`inline-flex items-center gap-0.5 text-[11px] font-mono px-2 py-0.5 rounded ${
                d.delay_minutes > 1 ? "bg-red-900/40 text-red-400" : "bg-green-900/40 text-green-400"
              }`}>
                {d.time}{d.delay_minutes > 0 && <span className="ml-0.5">+{d.delay_minutes}′</span>}
              </span>
            ))}
          </div>
        )}

        <div className="flex items-center gap-1.5">
          {step.arrival_time && <span className="text-[11px] font-mono text-slate-400 shrink-0">{step.arrival_time}</span>}
          <span className="text-sm text-slate-300 truncate">{step.to_station}</span>
        </div>
      </div>
    </div>
  );
}

// ─── NetworkPanel ─────────────────────────────────────────────────────────────

function NetworkPanel({ info, loading, onRefresh }: {
  info: NetworkInfo | null; loading: boolean; onRefresh: () => void;
}) {
  const statusColor = info?.status === "ok" ? "#4ade80" : info?.status === "degraded" ? "#facc15" : "#f87171";
  const statusLabel = info?.status === "ok" ? "Connexe" : info?.status === "degraded" ? "Dégradé" : "Indisponible";

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between">
        <span className="text-xs font-semibold text-slate-400 uppercase tracking-wider">Réseau</span>
        <button onClick={onRefresh} className="text-slate-500 hover:text-slate-300 transition-colors p-1">
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
        </button>
      </div>
      {loading ? (
        <div className="flex items-center gap-2 text-slate-500 text-sm py-2">
          <Loader2 className="w-4 h-4 animate-spin" /><span>Chargement…</span>
        </div>
      ) : info ? (
        <>
          <div className="grid grid-cols-2 gap-2">
            <StatCell value={info.n_nodes.toLocaleString()} label="Stations" />
            <StatCell value={info.n_edges.toLocaleString()} label="Connexions" />
            <StatCell value={String(info.n_lines)} label="Lignes" />
            <div className="bg-[#1e2433] rounded-lg p-3 border border-white/8">
              <div className="flex items-center gap-1.5">
                <div className="w-2 h-2 rounded-full shrink-0" style={{ backgroundColor: statusColor }} />
                <span className="text-sm font-bold text-white">{statusLabel}</span>
              </div>
              <div className="text-[11px] text-slate-400 mt-0.5">
                {info.connected_components === 1 ? "1 composante" : `${info.connected_components ?? "?"} composantes`}
              </div>
            </div>
          </div>
        </>
      ) : (
        <div className="text-xs text-slate-500 flex items-center gap-1.5 py-2">
          <WifiOff className="w-3.5 h-3.5" /> Données réseau indisponibles
        </div>
      )}
    </div>
  );
}

function StatCell({ value, label }: { value: string; label: string }) {
  return (
    <div className="bg-[#1e2433] rounded-lg p-3 border border-white/8">
      <div className="text-xl font-bold text-white font-mono">{value}</div>
      <div className="text-[11px] text-slate-400 mt-0.5">{label}</div>
    </div>
  );
}

// ─── App ──────────────────────────────────────────────────────────────────────

type SidebarView = "search" | "network";

export default function App() {
  const [stations, setStations]         = useState<Station[]>([]);
  const [edges, setEdges]               = useState<GraphEdge[]>([]);
  const [from, setFrom]                 = useState("");
  const [to, setTo]                     = useState("");
  const [departureTime, setDepartureTime] = useState("");
  const [showDepTime, setShowDepTime]   = useState(false);
  const [options, setOptions]           = useState<RouteOption[] | null>(null);
  const [selectedIdx, setSelectedIdx]   = useState<number | null>(null);
  const [routeDetail, setRouteDetail]   = useState<RouteDetail | null>(null);
  const [networkInfo, setNetworkInfo]   = useState<NetworkInfo | null>(null);
  const [loading, setLoading]           = useState(false);
  const [networkLoading, setNetworkLoading] = useState(false);
  const [error, setError]               = useState<string | null>(null);
  const [backendOk, setBackendOk]       = useState<boolean | null>(null);
  const [sidebarView, setSidebarView]   = useState<SidebarView>("search");
  const [expandedSteps, setExpandedSteps] = useState<Set<number>>(new Set());

  // Bootstrap: check backend, load stations + edges
  useEffect(() => {
    api.stations()
      .then(data => { setStations(data); setBackendOk(true); })
      .catch(() => { setBackendOk(false); setStations(DEMO_STATIONS); });

    api.edges()
      .then(data => setEdges(data))
      .catch(() => setEdges(DEMO_EDGES));
  }, []);

  const loadNetworkInfo = useCallback(async () => {
    setNetworkLoading(true);
    try {
      setNetworkInfo(await api.connectivity());
    } catch {
      setNetworkInfo(backendOk === false ? DEMO_NETWORK : null);
    } finally {
      setNetworkLoading(false);
    }
  }, [backendOk]);

  useEffect(() => {
    if (sidebarView === "network") loadNetworkInfo();
  }, [sidebarView, loadNetworkInfo]);

  const reset = useCallback(() => {
    setOptions(null);
    setRouteDetail(null);
    setSelectedIdx(null);
    setError(null);
    setExpandedSteps(new Set());
  }, []);

  const search = useCallback(async () => {
    if (!from || !to) return;
    setLoading(true);
    setError(null);
    setOptions(null);
    setRouteDetail(null);
    setSelectedIdx(null);
    setExpandedSteps(new Set());
    try {
      if (!backendOk) {
        await new Promise(r => setTimeout(r, 500));
        setOptions(DEMO_OPTIONS);
      } else {
        setOptions(await api.routeOptions(from, to, departureTime || undefined, stations));
      }
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) setOptions([]);
      else setError("Aucun trajet trouvé. Vérifiez les stations.");
    } finally {
      setLoading(false);
    }
  }, [from, to, departureTime, backendOk, stations]);

  const selectOption = useCallback(async (idx: number) => {
    setSelectedIdx(idx);
    setRouteDetail(null);
    setExpandedSteps(new Set());
    try {
      if (!backendOk) {
        await new Promise(r => setTimeout(r, 300));
        setRouteDetail({ ...DEMO_ROUTE, option_index: idx });
      } else {
        setRouteDetail(await api.route(from, to, idx, departureTime || undefined, stations));
      }
    } catch {
      setError("Impossible de charger le détail du trajet.");
    }
  }, [from, to, departureTime, backendOk, stations]);

  const swap = () => { const t = from; setFrom(to); setTo(t); };
  const toggleStep = (i: number) => setExpandedSteps(prev => {
    const n = new Set(prev);
    n.has(i) ? n.delete(i) : n.add(i);
    return n;
  });

  const selectedLines = options?.find(o => o.option_index === selectedIdx)?.lines ?? [];

  return (
    <div
      className="flex h-screen overflow-hidden"
      style={{ fontFamily: "Inter, system-ui, sans-serif", background: "#0e1118" }}
    >
      {/* ── Sidebar ── */}
      <aside
        className="w-[360px] shrink-0 flex flex-col overflow-hidden border-r"
        style={{ background: "#12151e", borderColor: "rgba(255,255,255,0.07)" }}
      >
        {/* Header */}
        <div className="flex items-center justify-between px-5 py-4 border-b shrink-0" style={{ borderColor: "rgba(255,255,255,0.07)" }}>
          <div className="flex items-center gap-2.5">
            <div className="w-7 h-7 rounded-lg bg-[#E2001A] flex items-center justify-center shrink-0">
              <Train className="w-4 h-4 text-white" />
            </div>
            <span className="font-semibold text-white text-[15px] tracking-tight">Paris Go</span>
          </div>
          <div className="flex items-center gap-0.5">
            <button
              onClick={() => setSidebarView("search")}
              className={`p-1.5 rounded-md transition-colors ${sidebarView === "search" ? "bg-white/10 text-white" : "text-slate-500 hover:text-slate-300"}`}
              title="Recherche"
            >
              <Map className="w-4 h-4" />
            </button>
            <button
              onClick={() => setSidebarView("network")}
              className={`p-1.5 rounded-md transition-colors ${sidebarView === "network" ? "bg-white/10 text-white" : "text-slate-500 hover:text-slate-300"}`}
              title="Réseau"
            >
              <Network className="w-4 h-4" />
            </button>
          </div>
        </div>

        {/* Content */}
        <div
          className="flex-1 overflow-y-auto px-4 py-4 space-y-4"
          style={{ scrollbarWidth: "thin", scrollbarColor: "rgba(255,255,255,0.08) transparent" }}
        >
          {/* Offline notice */}
          {backendOk === false && (
            <div className="flex items-center gap-2 px-3 py-2.5 bg-amber-900/20 border border-amber-500/20 rounded-lg text-xs text-amber-400">
              <WifiOff className="w-3.5 h-3.5 shrink-0" />
              <span>Backend hors ligne — mode démo activé</span>
            </div>
          )}

          {sidebarView === "search" && (
            <>
              {/* Form */}
              <div className="space-y-2">
                <StationInput
                  value={from}
                  onChange={v => { setFrom(v); if (options) reset(); }}
                  placeholder="Station de départ"
                  stations={stations}
                  icon={<div className="w-2 h-2 rounded-full bg-green-400" />}
                />
                <div className="flex items-center gap-2">
                  <div className="flex-1 h-px bg-white/5" />
                  <button
                    onClick={swap}
                    className="p-1.5 rounded-md bg-white/5 hover:bg-white/10 text-slate-400 hover:text-white transition-colors"
                  >
                    <ArrowLeftRight className="w-3.5 h-3.5" />
                  </button>
                  <div className="flex-1 h-px bg-white/5" />
                </div>
                <StationInput
                  value={to}
                  onChange={v => { setTo(v); if (options) reset(); }}
                  placeholder="Station d'arrivée"
                  stations={stations}
                  icon={<div className="w-2 h-2 rounded-full bg-red-400" />}
                />

                <div>
                  <button
                    onClick={() => setShowDepTime(v => !v)}
                    className="flex items-center gap-1.5 text-xs text-slate-500 hover:text-slate-300 transition-colors py-1"
                  >
                    <Clock className="w-3 h-3" />
                    {showDepTime ? "Retirer l'heure" : "Heure de départ"}
                  </button>
                  {showDepTime && (
                    <input
                      type="time"
                      value={departureTime}
                      onChange={e => setDepartureTime(e.target.value)}
                      className="mt-1.5 w-full bg-[#1e2433] border border-white/10 rounded-lg px-3 py-2 text-sm text-white outline-none focus:border-blue-500/50 transition-colors font-mono"
                    />
                  )}
                </div>

                <button
                  onClick={search}
                  disabled={!from || !to || loading}
                  className="w-full flex items-center justify-center gap-2 py-2.5 rounded-lg text-sm font-semibold text-white transition-all disabled:opacity-40 disabled:cursor-not-allowed"
                  style={{ backgroundColor: !from || !to || loading ? "#1e2433" : "#0066cc" }}
                >
                  {loading ? <Loader2 className="w-4 h-4 animate-spin" /> : <Search className="w-4 h-4" />}
                  {loading ? "Recherche…" : "Rechercher"}
                </button>
              </div>

              {/* Error */}
              {error && (
                <div className="flex items-start gap-2.5 px-3 py-3 bg-red-900/20 border border-red-500/20 rounded-lg">
                  <AlertCircle className="w-4 h-4 text-red-400 shrink-0 mt-0.5" />
                  <p className="text-xs text-red-300">{error}</p>
                </div>
              )}

              {/* No results */}
              {options !== null && options.length === 0 && !error && (
                <div className="text-center py-8">
                  <p className="text-slate-500 text-sm">Aucun trajet disponible</p>
                  <p className="text-slate-600 text-xs mt-1">entre ces deux stations</p>
                </div>
              )}

              {/* Route options */}
              {options && options.length > 0 && !routeDetail && (
                <div className="space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-semibold text-slate-400 uppercase tracking-wider">
                      {options.length} option{options.length > 1 ? "s" : ""}
                    </span>
                    <button onClick={reset} className="text-xs text-slate-500 hover:text-slate-300 transition-colors">
                      Effacer
                    </button>
                  </div>
                  {options.map(opt => (
                    <RouteOptionCard
                      key={opt.option_index}
                      opt={opt}
                      selected={selectedIdx === opt.option_index}
                      onClick={() => selectOption(opt.option_index)}
                    />
                  ))}
                </div>
              )}

              {/* Route detail */}
              {routeDetail && (
                <div className="space-y-3">
                  <div className="flex items-center justify-between">
                    <button
                      onClick={() => { setRouteDetail(null); setSelectedIdx(null); }}
                      className="text-xs text-slate-500 hover:text-slate-300 transition-colors"
                    >
                      ← Options
                    </button>
                    <div className="flex items-center gap-2 text-xs text-slate-400">
                      <span className="text-white font-semibold font-mono">{fmtMin(routeDetail.duration_minutes)}</span>
                      <span>·</span>
                      <span>{fmtDist(routeDetail.distance_km)}</span>
                      <span>·</span>
                      <span className="flex items-center gap-1">
                        <Leaf className="w-3 h-3 text-green-500/70" />{fmtCO2(routeDetail.co2_grams)}
                      </span>
                    </div>
                  </div>

                  {routeDetail.departure_time && routeDetail.arrival_time && (
                    <div className="flex items-center gap-2 px-3 py-3 bg-[#1e2433] rounded-xl border border-white/8">
                      <div className="flex-1 text-center">
                        <div className="text-xl font-bold text-white font-mono">{routeDetail.departure_time}</div>
                        <div className="text-[10px] text-slate-500 mt-0.5">Départ</div>
                      </div>
                      <div className="flex-1 flex flex-col items-center gap-1 px-2">
                        <div className="text-[11px] text-slate-400">{fmtMin(routeDetail.duration_minutes)}</div>
                        <div className="w-full h-px bg-white/10" />
                      </div>
                      <div className="flex-1 text-center">
                        <div className="text-xl font-bold text-white font-mono">{routeDetail.arrival_time}</div>
                        <div className="text-[10px] text-slate-500 mt-0.5">Arrivée</div>
                      </div>
                    </div>
                  )}

                  <div className="bg-[#1a1e2b] rounded-xl border border-white/8 px-4 pt-3 pb-1">
                    {routeDetail.steps.map((step, i) => (
                      <RouteStepItem
                        key={i}
                        step={step}
                        isLast={i === routeDetail.steps.length - 1}
                        expanded={expandedSteps.has(i)}
                        onToggle={() => toggleStep(i)}
                      />
                    ))}
                  </div>

                  {routeDetail.message && (
                    <div className="text-xs text-slate-500 px-1 flex items-start gap-1.5">
                      <Info className="w-3.5 h-3.5 shrink-0 mt-0.5" />{routeDetail.message}
                    </div>
                  )}
                </div>
              )}
            </>
          )}

          {sidebarView === "network" && (
            <NetworkPanel info={networkInfo} loading={networkLoading} onRefresh={loadNetworkInfo} />
          )}
        </div>

        {/* Footer */}
        <div
          className="px-4 py-3 border-t text-[11px] text-slate-600 flex items-center justify-between shrink-0"
          style={{ borderColor: "rgba(255,255,255,0.05)" }}
        >
          <span>Paris Go</span>
          <span className="flex items-center gap-1.5">
            <span className={`w-1.5 h-1.5 rounded-full ${backendOk === null ? "bg-yellow-500 animate-pulse" : backendOk ? "bg-green-500" : "bg-red-500"}`} />
            {backendOk === null ? "Connexion…" : backendOk ? "Backend connecté" : "Mode démo"}
          </span>
        </div>
      </aside>

      {/* ── Map ── */}
      <main className="flex-1 relative overflow-hidden">
        <CustomMap route={routeDetail} stations={stations} edges={edges} />

        {/* Floating summary pill */}
        {routeDetail && (
          <div className="absolute bottom-6 left-1/2 -translate-x-1/2 z-20 pointer-events-none">
            <div
              className="flex items-center gap-3 px-4 py-2.5 rounded-full shadow-2xl text-sm font-medium text-white border border-white/10"
              style={{ background: "rgba(18,21,30,0.92)", backdropFilter: "blur(8px)" }}
            >
              <span className="font-mono">{routeDetail.departure_time} → {routeDetail.arrival_time}</span>
              <span className="text-white/25">|</span>
              <div className="flex items-center gap-1">
                {selectedLines.map((l, i) => <LineBadge key={i} line={l} size="sm" />)}
              </div>
              <span className="text-white/25">|</span>
              <span className="text-green-400 flex items-center gap-1">
                <Leaf className="w-3.5 h-3.5" />{fmtCO2(routeDetail.co2_grams)}
              </span>
            </div>
          </div>
        )}
      </main>
    </div>
  );
}
