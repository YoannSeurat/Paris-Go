import requests
import pandas as pd
import zipfile
import io
import os
import json
import time
import matplotlib.pyplot as plt
from datetime import datetime
from graph_builder import (
    build_networkx_graph,
    get_or_build_graph,
    shortest_path_by_name,
    format_path,
    update_edge_weight,
    reset_all_weights,
    find_nodes_by_station_name,
)



# --- CONFIGURATION ---
GTFS_URL = "https://eu.ftp.opendatasoft.com/stif/GTFS/IDFM-gtfs.zip"
API_BASE_URL = "https://transport.data.gouv.fr/api/stop_points"

with open(os.path.dirname(os.path.abspath(__file__)) + "\\api.env", "r") as f:
    API_KEY = f.readline()

TEST_STOP_ID = "STIF:StopPoint:Q:463079:"

CACHE_DIR      = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'data')
CACHE_META_FILE = os.path.join(CACHE_DIR, 'gtfs_meta.json')
FILES_TO_LOAD  = ['stops.txt', 'routes.txt', 'trips.txt', 'stop_times.txt', 'transfers.txt']


# ---------------------------------------------------------------------------
# Cache GTFS
# ---------------------------------------------------------------------------

def display_network(graph):

                pos = {}

                for node, data in graph.nodes(data=True):

                    lat = data.get("lat")
                    lon = data.get("lon")

                    if lat is not None and lon is not None:
                        pos[node] = (lon, lat)

                plt.figure(figsize=(15, 15))

                nx.draw_networkx_edges(
                    graph,
                    pos,
                    alpha=0.3,
                    width=0.5
                )

                plt.axis("equal")
                plt.show()

def display_route(graph, path, duration):

    print("\n===== ITINÉRAIRE =====\n")

    print(
        f"Durée totale : {duration//60} min "
        f"{duration%60} s\n"
    )

    current_line = None

    for node in path:

        data = graph.nodes[node]

        station = data["name"]
        line = data["line"]

        if line != current_line:

            print(
                f"\n--- Ligne {line} ---"
            )

            current_line = line

        print(
            f"   {station}"
        )

def ensure_cache_dir():
    os.makedirs(CACHE_DIR, exist_ok=True)

import networkx as nx

def shortest_route(graph, start_node, end_node):

    path = nx.shortest_path(
        graph,
        source=start_node,
        target=end_node,
        weight="weight"
    )

    duration = nx.shortest_path_length(
        graph,
        source=start_node,
        target=end_node,
        weight="weight"
    )

    return path, duration

def find_station_nodes(graph, station_name):

    return [
        node
        for node, data in graph.nodes(data=True)
        if data["name"].lower() == station_name.lower()
    ]

def shortest_between_names(
        graph,
        start_name,
        end_name
):

    starts = find_station_nodes(
        graph,
        start_name
    )

    ends = find_station_nodes(
        graph,
        end_name
    )

    best_path = None
    best_time = float("inf")

    for s in starts:

        for e in ends:

            try:

                path = nx.shortest_path(
                    graph,
                    s,
                    e,
                    weight="weight"
                )

                time = nx.shortest_path_length(
                    graph,
                    s,
                    e,
                    weight="weight"
                )

                if time < best_time:

                    best_time = time
                    best_path = path

            except nx.NetworkXNoPath:
                pass

    return best_path, best_time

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
    gtfs_last_modified est transmis à build_networkx_graph pour le cache graphe.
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
            try:
                siri_error = response.json()
                deliveries = (
                    siri_error.get("Siri", {})
                              .get("ServiceDelivery", {})
                              .get("StopMonitoringDelivery", [{}])
                )
                for d in deliveries:
                    error_condition = d.get("ErrorCondition", {})
                    error_text = (
                        error_condition.get("Description", {}).get("value")
                        or error_condition.get("OtherError", {}).get("ErrorText")
                        or str(error_condition)
                    )
                    if error_text:
                        print(f"   SIRI Erreur : {error_text}")
            except Exception:
                print(f"   Réponse brute : {response.text}")
        return []

    except requests.exceptions.Timeout:
        print("  Timeout PRIM.")
        return []
    except Exception as e:
        print(f"  Impossible de joindre l'API PRIM: {e}")
        return []


def parse_siri_response(data: dict) -> list:
    results = []
    try:
        deliveries = (
            data.get('Siri', {})
                .get('ServiceDelivery', {})
                .get('StopMonitoringDelivery', [])
        )
        for delivery in deliveries:
            for visit in delivery.get('MonitoredStopVisit', []):
                journey = visit.get('MonitoredVehicleJourney', {})
                call    = journey.get('MonitoredCall', {})

                line_raw   = journey.get('LineRef', {})
                line_ref   = line_raw.get('value', '') if isinstance(line_raw, dict) else str(line_raw)
                line_short = line_ref.split('::')[-1].rstrip(':') if '::' in line_ref else line_ref

                dest_list   = journey.get('DestinationName', [])
                destination = dest_list[0].get('value', 'Inconnu') if dest_list else 'Inconnu'

                dir_list  = journey.get('DirectionName', [])
                direction = dir_list[0].get('value', '') if dir_list else ''

                stop_list = call.get('StopPointName', [])
                stop_name = stop_list[0].get('value', '') if stop_list else ''

                at_stop       = call.get('VehicleAtStop', False)
                expected_time = call.get('ExpectedDepartureTime') or call.get('ExpectedArrivalTime')
                aimed_time    = call.get('AimedDepartureTime')    or call.get('AimedArrivalTime')
                dep_status    = call.get('DepartureStatus', '')

                minutes_left = None
                if expected_time:
                    try:
                        from datetime import timezone
                        exp_dt = datetime.fromisoformat(expected_time.replace('Z', '+00:00'))
                        minutes_left = max(0, int((exp_dt - datetime.now(tz=timezone.utc)).total_seconds() / 60))
                    except Exception:
                        pass

                if aimed_time and expected_time:
                    delay = calculate_delay(expected_time, aimed_time)
                elif dep_status.lower() == 'ontime':
                    delay = 0
                else:
                    delay = None

                if expected_time:
                    results.append({
                        "line":          line_short,
                        "destination":   destination,
                        "direction":     direction,
                        "stop_name":     stop_name,
                        "expected_time": expected_time,
                        "minutes_left":  minutes_left,
                        "delay_seconds": delay,
                        "dep_status":    dep_status,
                        "at_stop":       at_stop,
                        "real_time":     True,
                    })
    except Exception as e:
        print(f"Erreur de parsing SIRI: {e}")
    return results


def calculate_delay(expected_time_str: str, aimed_time_str: str) -> int:
    if not expected_time_str or not aimed_time_str:
        return 0

    def parse_iso(s):
        return datetime.fromisoformat(s.replace('Z', '+00:00'))

    try:
        return int((parse_iso(expected_time_str) - parse_iso(aimed_time_str)).total_seconds())
    except Exception as e:
        print(f"  Erreur calcul retard : {e}")
        return 0


# ---------------------------------------------------------------------------
# Prétraitement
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

    # 1. Vérification légère (HEAD request, pas de téléchargement)
    #    pour savoir si le graphe en cache est encore valide.
    ensure_cache_dir()
    gtfs_last_modified = get_remote_last_modified()

    # 2. callback appelé UNIQUEMENT si le graphe en cache est périmé/absent.
    #    C'est ici, et seulement ici, que les CSV GTFS (stop_times ~1.3M lignes)
    #    sont chargés ou téléchargés.
    def _load_gtfs_for_graph():
        gtfs_raw = (
            load_from_cache()
            if cache_is_valid(gtfs_last_modified)
            else (download_gtfs() or _fallback_to_cache())
        )
        if gtfs_raw is None:
            return None

        # Sauvegarder le cache GTFS si on vient de télécharger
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

    # 3. Graphe : charge directement le pickle si possible, sinon déclenche
    #    le chargement GTFS via le callback ci-dessus.
    metro_graph = get_or_build_graph(
        gtfs_last_modified=gtfs_last_modified,
        load_gtfs_callback=_load_gtfs_for_graph,
    )

    # =====================================================
    # VÉRIFICATIONS
    # =====================================================

    import networkx as nx

    # 1. Taille du graphe
    print(f"\n[GRAPHE] {metro_graph.number_of_nodes()} nœuds | {metro_graph.number_of_edges()} arêtes")
    print(f"[GRAPHE] Connecté : {nx.is_connected(metro_graph)}")

    # 2. Exemples d'arêtes (trajets + correspondances)
    print("\n[ARÊTES] Exemples :")
    for i, (u, v, data) in enumerate(metro_graph.edges(data=True)):
        kind   = "correspondance" if data.get("transfer") else "trajet"
        u_name = metro_graph.nodes[u]["name"]
        v_name = metro_graph.nodes[v]["name"]
        u_line = metro_graph.nodes[u]["route_id"].split(":")[-1]
        v_line = metro_graph.nodes[v]["route_id"].split(":")[-1]
        print(f"  {u_name} (L{u_line}) <-> {v_name} (L{v_line}) | {data['weight']}s | {kind}")
        if i >= 9:
            break

    # 3. Chemin le plus court entre deux stations
    print("\n[CHEMIN] Châtelet → Nation :")
    result = shortest_path_by_name(metro_graph, "Châtelet", "Nation")
    if result:
        duration, path = result
        steps = format_path(metro_graph, path)
        print(f"  Durée totale : {duration // 60} min {duration % 60}s")
        for step in steps:
            line = step['line'].split(':')[-1]
            if step.get('transfer'):
                print(f"  ↔ [correspondance {step['weight']}s] {step['station']}")
            elif 'weight' in step:
                print(f"  → {step['station']} (L{line}, {step['weight']}s)")
            else:
                print(f"  ◎ {step['station']} (L{line})")

    # 4. Hubs (stations les plus connectées)
    print("\n[HUBS] Top 5 :")
    top = sorted(metro_graph.degree(), key=lambda x: x[1], reverse=True)[:5]
    for node_id, degree in top:
        name = metro_graph.nodes[node_id]["name"]
        line = metro_graph.nodes[node_id]["route_id"].split(":")[-1]
        print(f"  {name} (L{line}) — {degree} connexions")

    # 5. Sanity check arêtes
    transfers = [(u, v) for u, v, d in metro_graph.edges(data=True) if d.get("transfer")]
    lines     = [(u, v) for u, v, d in metro_graph.edges(data=True) if not d.get("transfer")]
    print(f"\n[SANITY] {len(lines)} arêtes trajet | {len(transfers)} correspondances")

    # 6. Démo update temps réel : on simule un retard sur une arête
    print("\n[RT] Simulation d'un retard sur Châtelet → Les Halles :")
    src_nodes = find_nodes_by_station_name(metro_graph, "Châtelet")
    if src_nodes:
        u = src_nodes[0]
        neighbors = list(metro_graph.neighbors(u))
        if neighbors:
            v = neighbors[0]
            old_w = metro_graph[u][v]['weight']
            update_edge_weight(metro_graph, u, v, old_w + 120)
            print(f"  {metro_graph.nodes[u]['name']} <-> {metro_graph.nodes[v]['name']} : {old_w}s → {metro_graph[u][v]['weight']}s")
            reset_all_weights(metro_graph)
            print(f"  Après reset : {metro_graph[u][v]['weight']}s (valeur statique restaurée)")

    # 7. Temps réel PRIM
    print("\n=== TEMPS RÉEL ===")
    try:
        from collections import defaultdict
        import networkx as nx

        route_names = metro_graph.graph.get("route_names", {})

        edges_by_route: dict[str, list] = defaultdict(list)
        for u, v, data in metro_graph.edges(data=True):
            if not data.get("transfer"):
                edges_by_route[data["route_id"]].append((u, v, data["weight"]))

        def reconstruct_ordered_path(sub: nx.Graph) -> list[str] | None:
            """
            Reconstruit la séquence ordonnée des nœuds d'une ligne.
            - Ligne simple (2 terminus de degré 1) : chemin hamiltonien depuis un terminus.
            - Ligne circulaire (tous degrés == 2) : on part d'un nœud quelconque.
            Retourne None si la structure est trop irrégulière (branches, données incomplètes).
            """
            degrees = dict(sub.degree())
            endpoints = [n for n, d in degrees.items() if d == 1]
            
            if len(endpoints) == 2:
                start = endpoints[0]
            elif all(d == 2 for d in degrees.values()):
                # Circulaire : on part de n'importe où
                start = next(iter(sub.nodes))
            else:
                return None  # branches ou données incomplètes

            # Parcours en chaîne (chaque nœud a au plus 2 voisins sur la ligne)
            path = [start]
            prev = None
            current = start
            while True:
                neighbors = [n for n in sub.neighbors(current) if n != prev]
                if not neighbors:
                    break
                nxt = neighbors[0]
                if nxt == start:
                    # Bouclage : ligne circulaire complète
                    path.append(nxt)
                    break
                path.append(nxt)
                prev = current
                current = nxt
                if len(path) > len(sub.nodes) + 1:
                    break  # sécurité anti-boucle infinie

            # Chemin valide si on a traversé tous les nœuds
            if len(set(path)) == len(sub.nodes):
                return path
            return None


        def print_direction(sub, graph, ordered, label_fwd, label_bwd):
            """Affiche les deux sens d'une ligne ordonnée."""
            # Sens aller
            print(f"\n  ▶ {label_fwd}")
            for i in range(len(ordered) - 1):
                a, b = ordered[i], ordered[i + 1]
                if not sub.has_edge(a, b):
                    continue
                w = sub[a][b]["weight"]
                print(f"    {graph.nodes[a]['name']:<35} → {graph.nodes[b]['name']:<35} {w:>4}s  ({w // 60}min {w % 60:02d}s)")

            # Sens retour
            print(f"\n  ◀ {label_bwd}")
            for i in range(len(ordered) - 1, 0, -1):
                a, b = ordered[i], ordered[i - 1]
                if not sub.has_edge(a, b):
                    continue
                w = sub[a][b]["weight"]
                print(f"    {graph.nodes[a]['name']:<35} → {graph.nodes[b]['name']:<35} {w:>4}s  ({w // 60}min {w % 60:02d}s)")


        for route_id, edge_list in sorted(edges_by_route.items()):
            line_name = route_names.get(route_id, route_id)

            sub = nx.Graph()
            seen_edges = set()
            for u, v, w in edge_list:
                key = (min(u, v), max(u, v))  # clé canonique non-orientée
                if key in seen_edges:
                    # Moyenne avec le poids déjà enregistré
                    sub[key[0]][key[1]]["weight"] = (sub[key[0]][key[1]]["weight"] + w) // 2
                else:
                    seen_edges.add(key)
                    sub.add_edge(u, v, weight=w)

            print(f"\n{'='*60}")

            ordered = reconstruct_ordered_path(sub)

            if ordered is None:
                print(f"  Ligne {line_name}  (structure irrégulière — affichage brut)")
                print(f"{'='*60}")
                for u, v, w in edge_list:
                    print(f"  {metro_graph.nodes[u]['name']} <-> {metro_graph.nodes[v]['name']} | {w}s")
                continue

            is_circular = ordered[0] == ordered[-1]
            start_name  = metro_graph.nodes[ordered[0]]["name"]
            end_name    = metro_graph.nodes[ordered[-2 if is_circular else -1]]["name"]

            if is_circular:
                print(f"  Ligne {line_name}  (circulaire — {start_name})")
            else:
                print(f"  Ligne {line_name}  ({start_name} ↔ {end_name})")
            print(f"{'='*60}")

            print_direction(
                sub, metro_graph, ordered,
                label_fwd=f"{start_name} → {end_name}",
                label_bwd=f"{end_name} → {start_name}",
            )

            import matplotlib.pyplot as plt
            import networkx as nx

            

        display_network(metro_graph)

        while True:

            start = input(
                "\nStation de départ : "
            )

            end = input(
                "Station d'arrivée : "
            )

            path, duration = shortest_between_names(
                metro_graph,
                start,
                end
            )

            if path is None:

                print(
                    "Aucun chemin trouvé."
                )

                continue

            display_route(
                metro_graph,
                path,
                duration
            )

    except KeyboardInterrupt:
        print("\nArrêt demandé par l'utilisateur.")