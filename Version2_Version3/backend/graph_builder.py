"""
graph_builder.py

Modèle de graphe : un nœud par combinaison (station × ligne).
- Arêtes de trajet  : intra-ligne, poids = temps moyen en secondes (modifiable en temps réel)
- Arêtes de correspondance : inter-ligne, même station physique, poids = TRANSFER_TIME

Format des node_id : "{stop_id}::{route_id}"
  ex. "IDFM:22137::IDFM:C01371"

Cache : le graphe construit est sérialisé en pickle dans ../data/.
Il est rechargé sans reconstruction tant que le Last-Modified GTFS n'a pas changé.
"""

import os
import json
import pickle
from collections import defaultdict

import networkx as nx
import pandas as pd

# ---------------------------------------------------------------------------
# Constantes
# ---------------------------------------------------------------------------

DEFAULT_TRANSFER_TIME = 120  # secondes

CACHE_DIR    = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'data')
GRAPH_PICKLE = os.path.join(CACHE_DIR, 'metro_graph.pkl')
GRAPH_META   = os.path.join(CACHE_DIR, 'graph_meta.json')


# ---------------------------------------------------------------------------
# Cache graphe
# ---------------------------------------------------------------------------

def load_graph_from_cache(gtfs_last_modified: str | None) -> nx.Graph | None:
    """
    Charge le graphe depuis le pickle si le Last-Modified GTFS n'a pas changé.
    Retourne None si le cache est absent ou périmé.
    """
    if not os.path.exists(GRAPH_PICKLE) or not os.path.exists(GRAPH_META):
        print("[GRAPH CACHE] Aucun cache graphe trouvé.")
        return None

    with open(GRAPH_META, 'r', encoding='utf-8') as f:
        meta = json.load(f)

    if gtfs_last_modified and meta.get('gtfs_last_modified') != gtfs_last_modified:
        print(f"[GRAPH CACHE] Périmé — GTFS mis à jour ({meta.get('gtfs_last_modified')} → {gtfs_last_modified}).")
        return None

    print("[GRAPH CACHE] Cache valide — chargement du pickle...")
    with open(GRAPH_PICKLE, 'rb') as f:
        graph = pickle.load(f)

    print(f"[GRAPH CACHE] {graph.number_of_nodes()} nœuds | {graph.number_of_edges()} arêtes")
    return graph


def save_graph_to_cache(graph: nx.Graph, gtfs_last_modified: str | None):
    """Sérialise le graphe et sauvegarde le Last-Modified GTFS associé."""
    os.makedirs(CACHE_DIR, exist_ok=True)

    with open(GRAPH_PICKLE, 'wb') as f:
        pickle.dump(graph, f, protocol=pickle.HIGHEST_PROTOCOL)

    with open(GRAPH_META, 'w', encoding='utf-8') as f:
        json.dump({'gtfs_last_modified': gtfs_last_modified}, f, indent=2)

    print(f"[GRAPH CACHE] Graphe sauvegardé ({graph.number_of_nodes()} nœuds | {graph.number_of_edges()} arêtes)")


# ---------------------------------------------------------------------------
# Identifiants
# ---------------------------------------------------------------------------

def make_node_id(stop_id: str, route_id: str) -> str:
    """Identifiant unique d'un nœud station×ligne : '{stop_id}::{route_id}'"""
    return f"{stop_id}::{route_id}"


def parse_node_id(node_id: str) -> tuple[str, str]:
    """Retourne (stop_id, route_id) depuis un node_id."""
    stop_id, route_id = node_id.split("::", 1)
    return stop_id, route_id


# ---------------------------------------------------------------------------
# Construction
# ---------------------------------------------------------------------------

def resolve_physical_station(stops_df: pd.DataFrame) -> pd.DataFrame:
    """
    Détermine la "station physique" de chaque stop_point GTFS.

    Le GTFS IDFM modélise chaque station comme :
      - un parent_station (location_type=1, la station commerciale)
      - plusieurs stop_points enfants (location_type=0, un par quai/voie),
        chacun avec son propre stop_id et pointant vers parent_station.

    Deux stop_points de quais différents (même station, lignes ou directions
    différentes) ont donc des stop_id GTFS distincts. Si on groupe les
    correspondances sur stop_id brut, on ne trouve jamais 2 nœuds à relier.

    Cette fonction ajoute une colonne "physical_station" :
      - = parent_station si renseigné
      - sinon = stop_id lui-même (le stop est déjà son propre parent)

    Fallback supplémentaire : si parent_station est vide ET qu'un autre stop
    porte exactement le même stop_name, on les regroupe quand même par nom
    (sécurité si parent_station est mal renseigné pour certains points).
    """
    df = stops_df.copy()

    if "parent_station" in df.columns:
        df["physical_station"] = df["parent_station"].fillna(df["stop_id"])
        # Une valeur vide ('' plutôt que NaN) doit aussi retomber sur stop_id
        empty_mask = df["physical_station"].astype(str).str.strip() == ""
        df.loc[empty_mask, "physical_station"] = df.loc[empty_mask, "stop_id"]
    else:
        # Pas de colonne parent_station dans ce GTFS : fallback total sur le nom
        print("[GRAPH] ⚠ Colonne 'parent_station' absente — regroupement par nom uniquement")
        df["physical_station"] = df["stop_name"]

    return df


def build_nodes(graph: nx.Graph, stops_df: pd.DataFrame, stop_to_routes: dict):
    """
    Crée un nœud par combinaison (physical_station × route_id).
    Attributs : stop_id (un représentant), physical_station, route_id, name, lat, lon.
    """
    stop_index = stops_df.set_index('stop_id')

    for stop_id, route_ids in stop_to_routes.items():
        try:
            row = stop_index.loc[stop_id]
        except KeyError:
            continue

        if isinstance(row, pd.DataFrame):
            row = row.iloc[0]

        for route_id in route_ids:
            node_id = make_node_id(str(stop_id), str(route_id))
            graph.add_node(
                node_id,
                stop_id=str(stop_id),
                physical_station=str(row.get("physical_station", stop_id)),
                route_id=str(route_id),
                name=row['stop_name'],
                lat=row.get('stop_lat'),
                lon=row.get('stop_lon'),
            )


def extract_edge_weights(stop_times_df: pd.DataFrame, min_occurrences: int = 3) -> dict:
    """
    Temps de trajet moyen entre stations adjacentes, par ligne.
    Vectorisé via pandas shift().

    :param min_occurrences: nombre minimal de trips empruntant une paire
        consécutive (stop_id_u, stop_id_v) pour la garder. Les GTFS
        contiennent des trips partiels (rebroussements en terminus,
        services courts, dessertes spéciales) qui créent des paires
        d'arrêts consécutifs anormales (ex: un trip qui saute un arrêt
        intermédiaire). Ces paires n'apparaissent que rarement comparées
        au schéma normal de la ligne — les filtrer élimine les triangles
        et arêtes parasites tout en gardant le tracé réel de la ligne.

    Retourne : {(stop_id_u, stop_id_v, route_id): avg_seconds}
    """
    df = stop_times_df.sort_values(["trip_id", "stop_sequence"]).copy()

    def time_col_to_sec(series: pd.Series) -> pd.Series:
        parts = series.str.split(":", expand=True).astype(int)
        return parts[0] * 3600 + parts[1] * 60 + parts[2]

    df["dep_sec"] = time_col_to_sec(df["departure_time"])
    df["arr_sec"] = time_col_to_sec(df["arrival_time"])

    df["next_stop_id"] = df["stop_id"].shift(-1)
    df["next_arr_sec"] = df["arr_sec"].shift(-1)
    df["next_trip_id"] = df["trip_id"].shift(-1)

    mask = (
        (df["trip_id"] == df["next_trip_id"]) &
        (df["next_arr_sec"] - df["dep_sec"] > 0)
    )
    edges = df[mask].copy()
    edges["travel_time"] = (edges["next_arr_sec"] - edges["dep_sec"]).astype(int)

    # Clé canonique non-orientée (stop paire + route_id)
    edges["u"] = edges[["stop_id", "next_stop_id"]].min(axis=1).astype(str)
    edges["v"] = edges[["stop_id", "next_stop_id"]].max(axis=1).astype(str)

    grouped = edges.groupby(["u", "v", "route_id"])["travel_time"]
    avg    = grouped.mean().astype(int)
    counts = grouped.size()

    avg_df = avg.reset_index()
    avg_df["count"] = counts.values

    # Filtrer les paires trop rares : artefacts de trips partiels/rebroussements
    before = len(avg_df)
    avg_df = avg_df[avg_df["count"] >= min_occurrences]
    dropped = before - len(avg_df)
    if dropped:
        print(f"[GRAPH] {dropped} arêtes rares (< {min_occurrences} trips) écartées — probables rebroussements/trips partiels")

    # Dédupliquer : (u,v) et (v,u) pour la même route → garder une seule arête,
    # pondérée par le nombre d'occurrences de chaque sens
    seen: dict[tuple, tuple[int, int]] = {}  # key -> (weighted_sum, total_count)
    for row in avg_df.itertuples(index=False):
        key = (min(row.u, row.v), max(row.u, row.v), row.route_id)
        if key in seen:
            wsum, cnt = seen[key]
            seen[key] = (wsum + row.travel_time * row.count, cnt + row.count)
        else:
            seen[key] = (row.travel_time * row.count, row.count)

    return {(u, v, r): int(wsum / cnt) for (u, v, r), (wsum, cnt) in seen.items()}


def build_line_edges(graph: nx.Graph, stop_times_df: pd.DataFrame):
    """Arêtes intra-ligne entre stations adjacentes."""
    edge_weights = extract_edge_weights(stop_times_df)

    for (u, v, route_id), avg_weight in edge_weights.items():
        node_u = make_node_id(u, route_id)
        node_v = make_node_id(v, route_id)

        if graph.has_node(node_u) and graph.has_node(node_v):
            graph.add_edge(
                node_u, node_v,
                weight=avg_weight,
                base_weight=avg_weight,  # référence statique pour reset
                transfer=False,
                route_id=route_id,
            )


def build_transfer_edges(graph: nx.Graph, transfer_time: int = DEFAULT_TRANSFER_TIME):
    """
    Arêtes de correspondance entre nœuds de la même STATION PHYSIQUE
    (parent_station GTFS, ou nom si parent_station absent) mais de lignes
    différentes.

    C'est ce qui résout le "0 correspondances" : grouper par stop_id brut
    ne fonctionne pas car chaque quai/voie GTFS a son propre stop_id même
    au sein de la même station commerciale.
    """
    stations_by_physical: dict[str, list] = defaultdict(list)
    for node_id, data in graph.nodes(data=True):
        stations_by_physical[data["physical_station"]].append(node_id)

    for node_list in stations_by_physical.values():
        if len(node_list) < 2:
            continue
        for i in range(len(node_list)):
            for j in range(i + 1, len(node_list)):
                # Ne pas créer de correspondance entre deux nœuds de la même ligne
                # (ils sont déjà reliés, ou non-adjacents — pas une vraie correspondance)
                if graph.nodes[node_list[i]]["route_id"] == graph.nodes[node_list[j]]["route_id"]:
                    continue
                if not graph.has_edge(node_list[i], node_list[j]):
                    graph.add_edge(
                        node_list[i], node_list[j],
                        weight=transfer_time,
                        base_weight=transfer_time,
                        transfer=True,
                    )


def get_or_build_graph(
    gtfs_last_modified: str | None,
    load_gtfs_callback,
    transfer_time: int = DEFAULT_TRANSFER_TIME,
) -> nx.Graph:
    """
    Point d'entrée optimisé — à utiliser à la place de build_networkx_graph
    directement depuis main.py.

    Évite de charger les CSV GTFS (stop_times ~1.3M lignes) quand le graphe
    en cache est déjà à jour.

    Stratégie :
      1. Vérifier le cache pickle avec gtfs_last_modified (déjà connu via un
         simple HEAD request, donc pas besoin des CSV pour cette étape).
      2. Si valide → retourner directement le graphe, AUCUN chargement GTFS.
      3. Si invalide/absent → appeler load_gtfs_callback() (qui charge les
         CSV ou télécharge le GTFS), prétraiter, puis reconstruire le graphe.

    :param gtfs_last_modified: Last-Modified distant (depuis un HEAD request léger)
    :param load_gtfs_callback: fonction sans argument qui retourne graph_data
                                (dict avec stops/routes/trips/stop_times déjà filtrés métro).
                                N'est appelée QUE si le cache graphe est périmé.
    :param transfer_time: temps de correspondance en secondes
    """
    cached = load_graph_from_cache(gtfs_last_modified)
    if cached is not None:
        print("[GRAPH] Cache graphe valide — chargement du GTFS complet ignoré ✓")
        return cached

    # Cache absent ou périmé : on a besoin des données GTFS complètes
    print("[GRAPH] Cache graphe absent/périmé — chargement des données GTFS nécessaire...")
    graph_data = load_gtfs_callback()
    if graph_data is None:
        raise RuntimeError("Impossible de charger les données GTFS pour reconstruire le graphe.")

    return build_networkx_graph(graph_data, gtfs_last_modified, transfer_time)


def build_networkx_graph(
    graph_data: dict,
    gtfs_last_modified: str | None = None,
    transfer_time: int = DEFAULT_TRANSFER_TIME,
) -> nx.Graph:
    """
    Construit le graphe depuis des données GTFS déjà chargées en mémoire.
    Tente d'abord le cache pickle, reconstruit si nécessaire.

    Note : si vous ne savez pas encore si le GTFS doit être chargé, préférez
    get_or_build_graph() qui évite le chargement GTFS quand c'est inutile.

    gtfs_last_modified : valeur du header Last-Modified distant (depuis main.py).
    """
    cached = load_graph_from_cache(gtfs_last_modified)
    if cached is not None:
        return cached

    print("[GRAPH] Construction du graphe station×ligne...")

    stops_df      = graph_data["stops"]
    stop_times_df = graph_data["stop_times"]
    trips_df      = graph_data["trips"]

    # Résoudre la station physique (parent_station) de chaque quai GTFS,
    # nécessaire pour que les correspondances inter-lignes soient détectées.
    stops_df = resolve_physical_station(stops_df)

    trip_to_route = trips_df.set_index("trip_id")["route_id"].to_dict()
    stop_times_df = stop_times_df.copy()
    stop_times_df["route_id"] = stop_times_df["trip_id"].map(trip_to_route)

    # Supprimer les lignes où route_id n'a pas pu être résolu
    unmapped = stop_times_df["route_id"].isna().sum()
    if unmapped:
        print(f"[GRAPH] ⚠ {unmapped} passages sans route_id (trips inconnus) — ignorés")
    stop_times_df = stop_times_df.dropna(subset=["route_id"])

    stop_to_routes: dict[str, set] = defaultdict(set)
    for row in stop_times_df[["stop_id", "route_id"]].drop_duplicates().itertuples(index=False):
        stop_to_routes[str(row.stop_id)].add(str(row.route_id))

    # Log de diagnostic
    total_nodes_expected = sum(len(r) for r in stop_to_routes.values())
    print(f"[GRAPH] {len(stop_to_routes)} stops physiques → {total_nodes_expected} nœuds attendus (stop×ligne)")

    graph = nx.Graph()
    build_nodes(graph, stops_df, stop_to_routes)
    print(f"[GRAPH] {graph.number_of_nodes()} nœuds (station×ligne)")

    build_line_edges(graph, stop_times_df)
    print(f"[GRAPH] Arêtes après lignes : {graph.number_of_edges()}")

    build_transfer_edges(graph, transfer_time)
    print(f"[GRAPH] Arêtes totales (trajet + correspondances) : {graph.number_of_edges()}")

    # Stocker les métadonnées légères (noms de lignes) directement dans le
    # graphe pour qu'elles survivent au cache pickle, sans dépendre du
    # rechargement de routes.csv à chaque run.
    routes_df = graph_data.get("routes")
    if routes_df is not None:
        graph.graph["route_names"] = (
            routes_df.set_index("route_id")["route_short_name"].astype(str).to_dict()
        )

    save_graph_to_cache(graph, gtfs_last_modified)
    return graph


# ---------------------------------------------------------------------------
# Mise à jour des poids (temps réel)
# ---------------------------------------------------------------------------

def update_edge_weight(graph: nx.Graph, u: str, v: str, new_weight: int):
    """
    Met à jour le poids d'une arête.
    u, v : node_ids au format "{stop_id}::{route_id}"
    base_weight (valeur GTFS statique) est conservé pour reset.
    """
    if graph.has_edge(u, v):
        graph[u][v]['weight'] = new_weight
    else:
        print(f"[RT] Arête inconnue : {u} <-> {v}")


def reset_edge_weight(graph: nx.Graph, u: str, v: str):
    """Remet le poids d'une arête à sa valeur GTFS statique."""
    if graph.has_edge(u, v):
        graph[u][v]['weight'] = graph[u][v]['base_weight']


def reset_all_weights(graph: nx.Graph):
    """Remet tous les poids à leur valeur statique."""
    for u, v, data in graph.edges(data=True):
        data['weight'] = data['base_weight']


# ---------------------------------------------------------------------------
# Utilitaires de recherche et de chemin
# ---------------------------------------------------------------------------

def find_line_intersections(graph: nx.Graph) -> dict:
    """
    Retourne, pour chaque paire de lignes, la liste des stations physiques
    communes (correspondances possibles).

    Retourne : {(route_id_a, route_id_b): [nom_station, ...]}
    avec route_id_a < route_id_b (ordre alphabétique, pour éviter les doublons).
    """
    # station physique -> ensemble des (route_id, nom) présents sur cette station
    stations: dict[str, set[tuple[str, str]]] = defaultdict(set)
    for node_id, data in graph.nodes(data=True):
        stations[data["physical_station"]].add((data["route_id"], data["name"]))

    intersections: dict[tuple[str, str], list[str]] = defaultdict(list)
    for physical_station, route_name_pairs in stations.items():
        if len(route_name_pairs) < 2:
            continue
        routes = sorted(route_name_pairs)
        for i in range(len(routes)):
            for j in range(i + 1, len(routes)):
                route_a, name_a = routes[i]
                route_b, name_b = routes[j]
                key = (route_a, route_b)
                intersections[key].append(name_a)  # name_a == name_b en pratique

    return dict(intersections)


def get_route_short_name(graph: nx.Graph, route_id: str) -> str:
    """Raccourci pour lire le nom court d'une ligne depuis les métadonnées du graphe."""
    return graph.graph.get("route_names", {}).get(route_id, route_id)


def get_ordered_stations(graph: nx.Graph, route_id: str) -> list[str] | None:
    """
    Retourne la séquence ordonnée des node_ids d'une ligne (un seul sens),
    en parcourant le sous-graphe des arêtes non-transfer de cette ligne.

    Méthode : parcours en chaîne depuis un terminus (nœud de degré 1).
    Si la ligne est circulaire (tous degrés == 2), part d'un nœud arbitraire.
    Retourne None si la structure est irrégulière (branches/données incomplètes).
    """
    sub = nx.Graph()
    for u, v, data in graph.edges(data=True):
        if not data.get("transfer") and data.get("route_id") == route_id:
            if sub.has_edge(u, v):
                sub[u][v]["weight"] = (sub[u][v]["weight"] + data["weight"]) // 2
            else:
                sub.add_edge(u, v, weight=data["weight"])

    if sub.number_of_nodes() == 0:
        return None

    degrees = dict(sub.degree())
    endpoints = [n for n, d in degrees.items() if d == 1]

    if len(endpoints) == 2:
        start = endpoints[0]
    elif all(d == 2 for d in degrees.values()):
        start = next(iter(sub.nodes))
    else:
        return None  # branches ou données incomplètes -> pas un simple chemin

    path = [start]
    prev = None
    current = start
    while True:
        neighbors = [n for n in sub.neighbors(current) if n != prev]
        if not neighbors:
            break
        nxt = neighbors[0]
        path.append(nxt)
        if nxt == start:
            break  # ligne circulaire bouclée
        prev = current
        current = nxt
        if len(path) > sub.number_of_nodes() + 1:
            break  # garde-fou anti-boucle infinie

    if len(set(path)) == sub.number_of_nodes():
        return path
    return None


def find_nodes_by_station_name(graph: nx.Graph, name: str) -> list[str]:
    """Tous les node_ids dont le nom de station correspond (insensible à la casse)."""
    name_lower = name.lower()
    return [
        node_id
        for node_id, data in graph.nodes(data=True)
        if data["name"].lower() == name_lower
    ]


def shortest_path(graph: nx.Graph, source_id: str, target_id: str) -> tuple[int, list[str]]:
    """
    Dijkstra NetworkX.
    source_id / target_id : node_ids "{stop_id}::{route_id}"
    Retourne (durée_secondes, chemin_node_ids).
    """
    path = nx.shortest_path(graph, source=source_id, target=target_id, weight="weight")
    duration = nx.shortest_path_length(graph, source=source_id, target=target_id, weight="weight")
    return duration, path


def shortest_path_by_name(
    graph: nx.Graph,
    source_name: str,
    target_name: str,
) -> tuple[int, list[str]] | None:
    """
    Cherche le chemin optimal entre deux noms de station.
    Teste toutes les combinaisons de nœuds (une station peut être sur plusieurs lignes)
    et retourne le plus court.
    """
    src_nodes = find_nodes_by_station_name(graph, source_name)
    dst_nodes = find_nodes_by_station_name(graph, target_name)

    if not src_nodes:
        print(f"[PATH] Station source introuvable : '{source_name}'")
        return None
    if not dst_nodes:
        print(f"[PATH] Station destination introuvable : '{target_name}'")
        return None

    best = None
    for s in src_nodes:
        for d in dst_nodes:
            try:
                duration, path = shortest_path(graph, s, d)
                if best is None or duration < best[0]:
                    best = (duration, path)
            except nx.NetworkXNoPath:
                continue

    if best is None:
        print(f"[PATH] Aucun chemin trouvé entre '{source_name}' et '{target_name}'")
    return best


def format_path(graph: nx.Graph, path: list[str]) -> list[dict]:
    """
    Transforme une liste de node_ids en étapes lisibles.
    Chaque step : {"station", "line", "stop_id", "physical_station", "node_id", "transfer", "weight"}
    """
    steps = []
    for i, node_id in enumerate(path):
        data = graph.nodes[node_id]
        step = {
            "station":          data["name"],
            "line":             data["route_id"],
            "stop_id":          data["stop_id"],
            "physical_station": data.get("physical_station", data["stop_id"]),
            "node_id":          node_id,
        }
        if i > 0:
            edge_data = graph[path[i - 1]][node_id]
            step["transfer"] = edge_data.get("transfer", False)
            step["weight"]   = edge_data.get("weight", 0)
        steps.append(step)
    return steps