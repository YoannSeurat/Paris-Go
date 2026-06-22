import requests
import pandas as pd
import zipfile
import io
import os
import json
import time
from datetime import datetime, timedelta
from graph_builder import (
    build_networkx_graph,
    get_or_build_graph,
    shortest_path_by_name,
    format_path,
    display_itinerary,
    update_edge_weight,
    reset_all_weights,
    find_nodes_by_station_name,
    get_route_short_name,
    find_line_intersections,
)


# --- CONFIGURATION ---
GTFS_URL = "https://eu.ftp.opendatasoft.com/stif/GTFS/IDFM-gtfs.zip"
API_BASE_URL = "https://transport.data.gouv.fr/api/stop_points"

with open(os.path.dirname(os.path.abspath(__file__)) + "\\api.env", "r") as f:
    API_KEY = f.readline()

TEST_STOP_ID = "STIF:StopPoint:Q:463079:"

CACHE_DIR       = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'data')
CACHE_META_FILE = os.path.join(CACHE_DIR, 'gtfs_meta.json')
FILES_TO_LOAD   = ['stops.txt', 'routes.txt', 'trips.txt', 'stop_times.txt', 'transfers.txt']


# ---------------------------------------------------------------------------
# Cache GTFS
# ---------------------------------------------------------------------------

def ensure_cache_dir():
    os.makedirs(CACHE_DIR, exist_ok=True)

def get_remote_last_modified() -> str | None:
    try:
        response = requests.head(GTFS_URL, timeout=10)
        response.raise_for_status()
        last_modified = response.headers.get('Last-Modified')
        if last_modified:
            print(f" Date distante du GTFS : {last_modified}")
        return last_modified
    except Exception as e:
        print(f"  Impossible de vérifier la date distante : {e}")
        return None


def load_cache_meta() -> dict:
    if os.path.exists(CACHE_META_FILE):
        try:
            with open(CACHE_META_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception as e:
            print(f"  Impossible de lire le fichier meta : {e}")
    return {}


def save_cache_meta(last_modified: str):
    meta = {
        'last_modified': last_modified,
        'downloaded_at': datetime.now().isoformat(),
    }
    with open(CACHE_META_FILE, 'w', encoding='utf-8') as f:
        json.dump(meta, f, indent=2)
    print(f" Métadonnées du cache sauvegardées dans {CACHE_META_FILE}")


def cache_is_valid(remote_last_modified: str | None) -> bool:
    for name in FILES_TO_LOAD:
        csv_path = os.path.join(CACHE_DIR, name.replace('.txt', '.csv'))
        if not os.path.exists(csv_path):
            print(f" Fichier manquant dans le cache : {name}")
            return False

    if remote_last_modified is None:
        print("  Date distante indisponible — utilisation du cache existant.")
        return True

    meta = load_cache_meta()
    cached_last_modified = meta.get('last_modified')

    if cached_last_modified and cached_last_modified == remote_last_modified:
        print(f" Cache GTFS à jour (Last-Modified : {cached_last_modified})")
        return True

    print(f" Cache GTFS périmé — ancienne date : {cached_last_modified or 'inconnue'}")
    return False


def load_from_cache() -> dict:
    print(" Chargement des données depuis le cache local...")
    dataframes = {}
    for file_name in FILES_TO_LOAD:
        csv_path = os.path.join(CACHE_DIR, file_name.replace('.txt', '.csv'))
        df = pd.read_csv(csv_path, low_memory=False)
        key = file_name.replace('.txt', '')
        dataframes[key] = df
        print(f"    Chargé depuis cache : {file_name} ({len(df)} lignes)")
    return dataframes


def save_to_cache(dataframes: dict):
    print(" Sauvegarde des données dans le cache local...")
    for key, df in dataframes.items():
        csv_path = os.path.join(CACHE_DIR, f"{key}.csv")
        df.to_csv(csv_path, index=False)
        print(f"    Sauvegardé : {key}.csv ({len(df)} lignes)")


def download_gtfs() -> dict | None:
    print(" Téléchargement du fichier GTFS statique (peut être lourd ~100Mo+)...")
    try:
        response = requests.get(GTFS_URL, timeout=120)
        response.raise_for_status()
        with zipfile.ZipFile(io.BytesIO(response.content)) as z:
            print(" Extraction des fichiers...")
            dataframes = {}
            for file_name in z.namelist():
                if any(file_name.endswith(f) for f in FILES_TO_LOAD):
                    df = pd.read_csv(z.open(file_name), low_memory=False)
                    key = file_name.replace('.txt', '')
                    dataframes[key] = df
                    print(f"    Extrait : {file_name} ({len(df)} lignes)")
        return dataframes
    except Exception as e:
        print(f" Erreur lors du téléchargement du GTFS : {e}")
        return None


def fetch_static_gtfs() -> tuple[dict | None, str | None]:
    """
    Retourne (dataframes, gtfs_last_modified).
    """
    ensure_cache_dir()
    remote_last_modified = get_remote_last_modified()

    if cache_is_valid(remote_last_modified):
        return load_from_cache(), remote_last_modified

    dataframes = download_gtfs()
    if dataframes is None:
        meta = load_cache_meta()
        if meta:
            print("  Téléchargement échoué — utilisation du cache existant.")
            return load_from_cache(), meta.get('last_modified')
        return None, None

    save_to_cache(dataframes)
    if remote_last_modified:
        save_cache_meta(remote_last_modified)

    return dataframes, remote_last_modified


# ---------------------------------------------------------------------------
# API Temps Réel PRIM
# ---------------------------------------------------------------------------

PRIM_STOP_MONITORING_URL = "https://prim.iledefrance-mobilites.fr/marketplace/stop-monitoring"


def _to_stif_ref(stop_id: str) -> str:
    if stop_id.startswith("STIF:StopPoint:Q:"):
        return stop_id
    numeric_id = stop_id.replace("IDFM:", "").strip(":")
    return f"STIF:StopPoint:Q:{numeric_id}:"

def _to_stif_line_ref(route_id: str) -> str:
    """
    Convertit un route_id GTFS (ex. 'IDFM:C01371')
    en LineRef PRIM IDFM (ex. 'STIF:Line::C01371:').
    """
    if route_id.startswith("STIF:Line::"):
        return route_id  # Déjà au bon format
    numeric_id = route_id.replace("IDFM:", "").strip(":")
    return f"STIF:Line::{numeric_id}:"


def fetch_realtime_departures(stop_id: str, line_id: str | None = None, debug: bool = False) -> list:
    monitoring_ref = _to_stif_ref(stop_id)
    params: dict = {"MonitoringRef": monitoring_ref}
    if line_id:
        params["LineRef"] = line_id
    headers = {"Accept": "application/json", "apikey": API_KEY.strip()}

    try:
        print(f" Appel API PRIM IDFM — MonitoringRef={monitoring_ref}...")
        response = requests.get(PRIM_STOP_MONITORING_URL, params=params, headers=headers, timeout=10)

        if response.status_code == 200:
            data = response.json()
            results = parse_siri_response(data)
            if not results and debug:
                print(json.dumps(data, indent=2, ensure_ascii=False))
            return results
        elif response.status_code == 401:
            print(" Clé API invalide (401).")
        elif response.status_code == 429:
            print("  Quota dépassé (429).")
        else:
            print(f" Erreur API PRIM ({response.status_code})")
    except Exception as e:
        print(f" Exception lors de l'appel API PRIM : {e}")
    return []


def parse_siri_response(data: dict) -> list:
    results = []
    try:
        deliveries = (
            data.get("Siri", {})
                .get("ServiceDelivery", {})
                .get("StopMonitoringDelivery", [])
        )
        for delivery in deliveries:
            for visit in delivery.get("MonitoredStopVisit", []):
                journey = visit.get("MonitoredVehicleJourney", {})
                call    = journey.get("MonitoredCall", {})
                results.append({
                    "line":        journey.get("LineRef", {}).get("value", ""),
                    "destination": journey.get("DestinationName", [{}])[0].get("value", ""),
                    "expected":    call.get("ExpectedDepartureTime", call.get("ExpectedArrivalTime", "")),
                    "aimed":       call.get("AimedDepartureTime",    call.get("AimedArrivalTime",    "")),
                })
    except Exception as e:
        print(f" Erreur de parsing SIRI : {e}")
    return results


# ---------------------------------------------------------------------------
# Pré-traitement GTFS pour le graphe
# ---------------------------------------------------------------------------

def process_graph_data(gtfs_data: dict) -> dict | None:
    if not gtfs_data:
        return None

    stops      = gtfs_data['stops']
    routes     = gtfs_data['routes']
    stop_times = gtfs_data['stop_times']
    trips      = gtfs_data['trips']

    metro_routes    = routes[routes['route_type'] == 1]
    metro_route_ids = set(metro_routes['route_id'])
    print(f"{len(metro_routes)} lignes de métro identifiées.")

    metro_trips    = trips[trips['route_id'].isin(metro_route_ids)]
    metro_trip_ids = set(metro_trips['trip_id'])

    metro_stop_times = stop_times[stop_times['trip_id'].isin(metro_trip_ids)].copy()
    metro_stop_ids   = set(metro_stop_times["stop_id"])
    metro_stops      = stops[stops["stop_id"].isin(metro_stop_ids)]

    print(f"  {len(metro_stop_times)} passages extraits | {len(metro_stops)} stations")

    return {
        "stops":      metro_stops,
        "routes":     metro_routes,
        "trips":      metro_trips,
        "stop_times": metro_stop_times,
    }


# ---------------------------------------------------------------------------
# Point d'entrée
# ---------------------------------------------------------------------------

if __name__ == "__main__":

    print("=== Chargement du réseau métro ===\n")

    ensure_cache_dir()
    gtfs_last_modified = get_remote_last_modified()

    def _load_gtfs_for_graph():
        gtfs_raw = (
            load_from_cache()
            if cache_is_valid(gtfs_last_modified)
            else (download_gtfs() or _fallback_to_cache())
        )
        if gtfs_raw is None:
            return None

        if not cache_is_valid(gtfs_last_modified):
            save_to_cache(gtfs_raw)
            if gtfs_last_modified:
                save_cache_meta(gtfs_last_modified)

        return process_graph_data(gtfs_raw)

    def _fallback_to_cache():
        meta = load_cache_meta()
        if meta:
            print("  Téléchargement échoué — utilisation du cache existant.")
            return load_from_cache()
        return None

    metro_graph = get_or_build_graph(
        gtfs_last_modified=gtfs_last_modified,
        load_gtfs_callback=_load_gtfs_for_graph,
    )

    import networkx as nx

    # 1. Taille du graphe
    print(f"\n[GRAPHE] {metro_graph.number_of_nodes()} nœuds | {metro_graph.number_of_edges()} arêtes")
    print(f"[GRAPHE] Connecté : {nx.is_connected(metro_graph)}")

    # 2. Exemples d'arêtes (travel + transfer)
    print("\n[ARÊTES] Exemples :")
    for i, (u, v, data) in enumerate(metro_graph.edges(data=True)):
        etype  = data.get("edge_type", "?")
        u_name = metro_graph.nodes[u]["station_name"]
        v_name = metro_graph.nodes[v]["station_name"]
        u_line = metro_graph.nodes[u]["line_name"]
        v_line = metro_graph.nodes[v]["line_name"]
        dest   = f" → {data['destination']}" if data.get("destination") else ""
        print(f"  {u_name} (L{u_line}) <-> {v_name} (L{v_line}) | {data['weight']}s | {etype}{dest}")
        if i >= 9:
            break

    # 3. Chemin le plus court entre deux stations (affichage enrichi)
    print("\n[CHEMIN] Châtelet → Nation :")
    result = shortest_path_by_name(metro_graph, "Châtelet", "Nation")
    if result:
        duration, path = result
        display_itinerary(metro_graph, path, duration)

    # 4. Hubs (stations les plus connectées)
    print("\n[HUBS] Top 5 :")
    top = sorted(metro_graph.degree(), key=lambda x: x[1], reverse=True)[:5]
    for node_id, degree in top:
        name = metro_graph.nodes[node_id]["station_name"]
        line = metro_graph.nodes[node_id]["line_name"]
        print(f"  {name} (L{line}) — {degree} connexions")

    # 5. Sanity check arêtes
    transfers = [(u, v) for u, v, d in metro_graph.edges(data=True) if d.get("edge_type") == "transfer"]
    lines     = [(u, v) for u, v, d in metro_graph.edges(data=True) if d.get("edge_type") == "travel"]
    print(f"\n[SANITY] {len(lines)} arêtes travel | {len(transfers)} arêtes transfer")

    # 6. Démo update temps réel
    print("\n[RT] Simulation d'un retard sur Châtelet :")
    src_nodes = find_nodes_by_station_name(metro_graph, "Châtelet")
    if src_nodes:
        u = src_nodes[0]
        neighbors = list(metro_graph.neighbors(u))
        if neighbors:
            v = neighbors[0]
            old_w = metro_graph[u][v]['weight']
            update_edge_weight(metro_graph, u, v, old_w + 120)
            print(f"  {metro_graph.nodes[u]['station_name']} <-> {metro_graph.nodes[v]['station_name']} : {old_w}s → {metro_graph[u][v]['weight']}s")
            reset_all_weights(metro_graph)
            print(f"  Après reset : {metro_graph[u][v]['weight']}s (valeur statique restaurée)")

    # 7. Intersections entre lignes
    print("\n=== INTERSECTIONS ENTRE LIGNES ===")
    intersections = find_line_intersections(metro_graph)

    for (route_a, route_b), station_names in sorted(intersections.items()):
        name_a = get_route_short_name(metro_graph, route_a)
        name_b = get_route_short_name(metro_graph, route_b)
        stations_str = ", ".join(sorted(set(station_names)))
        print(f"  Ligne {name_a} ↔ Ligne {name_b} : {stations_str}")

    if not intersections:
        print("  Aucune intersection détectée — vérifier parent_station dans le GTFS")

    # ---------------------------------------------------------------------------
    # Temps réel : mise à jour des poids et recalcul du trajet
    # ---------------------------------------------------------------------------

    import threading

    def _parse_expected_seconds(time_str: str) -> float | None:
        """Retourne dans combien de secondes part le prochain véhicule."""
        if not time_str:
            return None
        try:
            # Format ISO 8601 : 2024-06-22T14:35:00+02:00
            from datetime import timezone
            dt = datetime.fromisoformat(time_str)
            now = datetime.now(timezone.utc).astimezone(dt.tzinfo)
            delta = (dt - now).total_seconds()
            return max(delta, 0)
        except Exception:
            return None


    def _extract_path_segments(metro_graph, path: list) -> list[dict]:
        """
        Retourne une liste de segments : chaque segment = une ligne continue.
        [
        {
            "line_id":   "IDFM:...",
            "line_name": "1",
            "stop_id":   "IDFM:...",   ← stop de montée
            "edges":     [(u, v), ...]  ← arêtes du graphe concernées
        },
        ...
        ]
        Les transferts (changements de ligne) délimitent les segments.
        """
        segments = []
        current = None

        for i in range(len(path) - 1):
            u, v = path[i], path[i + 1]
            edge_data = metro_graph[u][v]
            etype = edge_data.get("edge_type", "travel")

            if etype == "transfer":
                current = None  # On coupe le segment à chaque correspondance
                continue

            node_u = metro_graph.nodes[u]
            line_id   = node_u.get("route_id", "")
            line_name = node_u.get("line_name", "?")
            stop_id   = node_u.get("stop_id", "")

            if current is None or current["line_id"] != line_id:
                current = {
                    "line_id":   line_id,
                    "line_name": line_name,
                    "stop_id":   stop_id,
                    "edges":     [],
                }
                segments.append(current)

            current["edges"].append((u, v))

        return segments


    def _apply_realtime_weights(metro_graph, segments: list[dict]) -> int:
        """
        Pour chaque segment, appelle l'API PRIM et ajoute le temps d'attente
        au poids de la première arête (montée dans le véhicule).
        Retourne le nouveau temps total en secondes.
        """
        total = 0

        for seg in segments:
            # Temps de trajet statique sur ce segment
            static_segment_time = sum(
                metro_graph[u][v]["weight"] for u, v in seg["edges"]
            )

            # Appel API temps réel
            line_ref = _to_stif_line_ref(seg["line_id"])
            departures = fetch_realtime_departures(seg["stop_id"], line_id=line_ref, debug=True)

            wait_seconds = 0
            if departures:
                # On prend le premier départ disponible
                next_dep = departures[0]
                secs = _parse_expected_seconds(next_dep.get("expected") or next_dep.get("aimed", ""))
                if secs is not None:
                    wait_seconds = secs
                    print(f"  [RT] Ligne {seg['line_name']} depuis stop {seg['stop_id']} : "
                        f"prochain départ dans {abs(int(wait_seconds)) // 60}min {abs(int(wait_seconds)) % 60}s à {datetime.strptime(str(datetime.now().time()), '%H:%M:%S.%f')+ timedelta(seconds=wait_seconds)}"
                        f"(dest. {next_dep.get('destination', '?')})")
                else:
                    print(f"  [RT] Ligne {seg['line_name']} : impossible de parser l'heure de départ.")
            else:
                print(f"  [RT] Ligne {seg['line_name']} : aucune donnée temps réel, poids statique conservé.")

            # Mise à jour du poids de la première arête avec le temps d'attente
            if seg["edges"] and wait_seconds > 0:
                u, v = seg["edges"][0]
                original_weight = metro_graph[u][v]["weight"]
                update_edge_weight(metro_graph, u, v, original_weight + wait_seconds)

            total += static_segment_time + wait_seconds

        return int(total)


    def realtime_itinerary_loop(metro_graph, path: list, duration_static: int, refresh_interval: int = 30):
        """
        Boucle temps réel : met à jour les poids et réaffiche l'itinéraire
        toutes les `refresh_interval` secondes.
        Quitter avec Ctrl+C.
        """
        segments = _extract_path_segments(metro_graph, path)

        if not segments:
            print("[RT] Aucun segment exploitable pour le temps réel.")
            return

        print(f"\n[RT] Suivi temps réel démarré ({len(segments)} ligne(s) détectée(s)).")
        print(f"[RT] Rafraîchissement toutes les {refresh_interval}s — Ctrl+C pour quitter.\n")

        try:
            while True:
                print(f"\n{'='*60}")
                print(f"[RT] Mise à jour — {datetime.now().strftime('%H:%M:%S')}")
                print('='*60)

                # Reset des poids avant chaque cycle
                reset_all_weights(metro_graph)

                # Appliquer les données temps réel et recalculer
                new_total = _apply_realtime_weights(metro_graph, segments)

                # Réafficher l'itinéraire avec les nouveaux poids
                display_itinerary(metro_graph, path, new_total)

                diff = new_total - duration_static
                if diff > 0:
                    print(f"  ⚠  Retard estimé : +{diff // 60}min {diff % 60}s par rapport au temps statique.")
                elif diff < 0:
                    print(f"  ✓  Avance estimée : {abs(diff) // 60}min {abs(diff) % 60}s.")
                else:
                    print(f"  ✓  Pas d'écart avec le temps statique.")

                # Reset après affichage pour ne pas polluer le graphe
                reset_all_weights(metro_graph)

                print(f"\n[RT] Prochain rafraîchissement dans {refresh_interval}s...")
                time.sleep(refresh_interval)

        except KeyboardInterrupt:
            reset_all_weights(metro_graph)
            print("\n[RT] Suivi temps réel arrêté.")


    # ---------------------------------------------------------------------------
    # 8. Boucle interactive de recherche d'itinéraire 
    # ---------------------------------------------------------------------------

    print("\n=== RECHERCHE D'ITINÉRAIRE ===")
    try:
        while True:
            start = input("\nStation de départ  : ").strip()
            end   = input("Station d'arrivée  : ").strip()

            result = shortest_path_by_name(metro_graph, start, end)
            if result is None:
                print("Aucun chemin trouvé.")
                continue

            duration, path = result
            display_itinerary(metro_graph, path, duration)

            # Lancement du suivi temps réel
            realtime_itinerary_loop(metro_graph, path, duration_static=duration, refresh_interval=30)

            # Après Ctrl+C, on revient ici pour proposer un nouvel itinéraire
            print("\n[INFO] Retour à la recherche d'itinéraire.")

    except KeyboardInterrupt:
        print("\nArrêt demandé par l'utilisateur.")