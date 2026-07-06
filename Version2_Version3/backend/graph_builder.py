"""
graph_builder.py

Modèle de graphe : un nœud par combinaison (station × ligne).
- Arêtes de trajet       : edge_type="travel",   poids = temps moyen en secondes
- Arêtes de correspondance : edge_type="transfer", poids = TRANSFER_TIME (120 s)

Format des node_id : "{stop_id}::{route_id}"
  ex. "IDFM:22137::IDFM:C01371"

Attributs des nœuds :
  {
      "station_name": str,   # nom affiché de la station
      "stop_id":      str,   # identifiant GTFS du quai
      "route_id":     str,   # identifiant GTFS de la ligne
      "line_name":    str,   # nom court de la ligne (ex. "1", "7", "13")
  }

Attributs des arêtes de trajet (edge_type="travel") :
  {
      "weight":       int,       # temps en secondes (modifiable en temps réel)
      "base_weight":  int,       # valeur statique GTFS, pour reset
      "edge_type":    "travel",
      "line_name":    str,       # nom court de la ligne
      "destination":  str,       # terminus dans ce sens (ex. "Mairie d'Ivry")
      "direction_id": int,       # 0 ou 1 (sens GTFS)
      "route_id":     str,       # identifiant GTFS de la ligne
  }

Attributs des arêtes de correspondance (edge_type="transfer") :
  {
      "weight":      int,        # TRANSFER_TIME
      "base_weight": int,
      "edge_type":   "transfer",
  }

Cache : le graphe construit est sérialisé en pickle dans ../data/.
Il est rechargé sans reconstruction tant que le Last-Modified GTFS n'a pas changé.
"""

import json
import os
import pickle
from collections import defaultdict
from itertools import combinations, islice

import networkx as nx
import pandas as pd

from config import GRAPH_PICKLE, GRAPH_META

# ---------------------------------------------------------------------------
# Constantes
# ---------------------------------------------------------------------------

DEFAULT_TRANSFER_TIME = 120  # secondes

CACHE_DIR    = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'data')



# ---------------------------------------------------------------------------
# Cache graphe
# ---------------------------------------------------------------------------

def load_graph_from_cache(gtfs_last_modified: str | None) -> nx.DiGraph | None:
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
        print(f"[GRAPH CACHE] Perime - GTFS mis a jour ({meta.get('gtfs_last_modified')} -> {gtfs_last_modified}).")
        return None

    print("[GRAPH CACHE] Cache valide — chargement du pickle...")
    with open(GRAPH_PICKLE, 'rb') as f:
        graph = pickle.load(f)

    print(f"[GRAPH CACHE] {graph.number_of_nodes()} nœuds | {graph.number_of_edges()} arcs")
    return graph


def save_graph_to_cache(graph: nx.DiGraph, gtfs_last_modified: str | None):
    """Sérialise le graphe et sauvegarde le Last-Modified GTFS associé."""
    os.makedirs(CACHE_DIR, exist_ok=True)

    with open(GRAPH_PICKLE, 'wb') as f:
        pickle.dump(graph, f, protocol=pickle.HIGHEST_PROTOCOL)

    with open(GRAPH_META, 'w', encoding='utf-8') as f:
        json.dump({'gtfs_last_modified': gtfs_last_modified}, f, indent=2)

    print(f"[GRAPH CACHE] Graphe sauvegardé ({graph.number_of_nodes()} nœuds | {graph.number_of_edges()} arcs)")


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
# Construction des nœuds
# ---------------------------------------------------------------------------

def resolve_physical_station(stops_df: pd.DataFrame) -> pd.DataFrame:
    """
    Détermine la "station physique" de chaque stop_point GTFS.
    Ajoute une colonne "physical_station" :
      - = parent_station si renseigné
      - sinon = stop_id lui-même
    """
    df = stops_df.copy()

    if "parent_station" in df.columns:
        df["physical_station"] = df["parent_station"].fillna(df["stop_id"])
        empty_mask = df["physical_station"].astype(str).str.strip() == ""
        df.loc[empty_mask, "physical_station"] = df.loc[empty_mask, "stop_id"]
    else:
        print("[GRAPH] ⚠ Colonne 'parent_station' absente — regroupement par nom uniquement")
        df["physical_station"] = df["stop_name"]

    return df


def build_nodes(
    graph: nx.DiGraph,
    stops_df: pd.DataFrame,
    stop_to_routes: dict,
    route_short_names: dict,
):
    """
    Crée un nœud par combinaison (stop_id × route_id).

    Attributs du nœud :
      station_name, stop_id, route_id, line_name
    (+ physical_station et coordonnées pour usage interne)
    """
    stop_index = stops_df.set_index('stop_id')

    for stop_id, route_ids in stop_to_routes.items():
        try:
            row = stop_index.loc[stop_id]
        except KeyError:
            continue

        if isinstance(row, pd.DataFrame):
            row = row.iloc[0]

        wheelchair_boarding = 0
        if 'wheelchair_boarding' in row:
            val = row['wheelchair_boarding']
            if pd.notna(val):
                try:
                    wheelchair_boarding = int(val)
                except ValueError:
                    pass

        for route_id in route_ids:
            node_id = make_node_id(str(stop_id), str(route_id))
            graph.add_node(
                node_id,
                # Attributs requis (interface publique du graphe)
                station_name=str(row['stop_name']),
                stop_id=str(stop_id),
                route_id=str(route_id),
                line_name=route_short_names.get(str(route_id), str(route_id)),
                # Attributs internes utiles
                physical_station=str(row.get("physical_station", stop_id)),
                lat=row.get('stop_lat'),
                lon=row.get('stop_lon'),
                wheelchair_boarding=wheelchair_boarding,
            )


# ---------------------------------------------------------------------------
# Construction des arêtes de trajet (edge_type="travel")
# ---------------------------------------------------------------------------

def _time_str_to_sec(series: pd.Series) -> pd.Series:
    """Convertit 'HH:MM:SS' en secondes (gère les heures > 24)."""
    parts = series.str.split(":", expand=True).astype(int)
    return parts[0] * 3600 + parts[1] * 60 + parts[2]


def extract_directed_edge_info(
    stop_times_df: pd.DataFrame,
    trips_df: pd.DataFrame,
    min_occurrences: int = 3,
) -> dict:
    """
    Calcule, pour chaque paire (stop_id_u → stop_id_v, route_id, direction_id) :
      - le temps de trajet moyen (secondes)
      - le terminus (destination) le plus fréquent dans ce sens

    Retourne un dict :
      {(stop_id_u, stop_id_v, route_id, direction_id): {"weight": int, "destination": str}}

    La clé est orientée (u → v) pour distinguer les deux sens.
    Les trips partiels trop rares sont filtrés (< min_occurrences).
    """
    df = stop_times_df.sort_values(["trip_id", "stop_sequence"]).copy()
    df["dep_sec"] = _time_str_to_sec(df["departure_time"])
    df["arr_sec"] = _time_str_to_sec(df["arrival_time"])

    # Enrichir avec direction_id depuis trips
    trip_meta = trips_df[["trip_id", "direction_id", "trip_headsign"]].copy()
    trip_meta["direction_id"] = trip_meta["direction_id"].fillna(0).astype(int)
    trip_meta["trip_headsign"] = trip_meta["trip_headsign"].fillna("").astype(str)

    df = df.merge(trip_meta, on="trip_id", how="left")
    df["direction_id"] = df["direction_id"].fillna(0).astype(int)
    df["trip_headsign"] = df["trip_headsign"].fillna("")

    # Paires adjacentes orientées
    df["next_stop_id"]  = df.groupby("trip_id")["stop_id"].shift(-1)
    df["next_arr_sec"]  = df.groupby("trip_id")["arr_sec"].shift(-1)
    df["next_dep_sec"]  = df.groupby("trip_id")["dep_sec"].shift(-1)
    df["next_trip_id"]  = df["trip_id"].shift(-1)

    mask = (
        (df["trip_id"] == df["next_trip_id"]) &
        (df["next_arr_sec"] - df["dep_sec"] > 0) &
        df["next_stop_id"].notna()
    )
    edges = df[mask].copy()
    # dep[v] - dep[u] : inclut le roulement ET le temps d'arrêt à la station v.
    # Dans le GTFS IDFM, arrival_time < departure_time pour chaque arrêt
    # (le train arrive, marque l'arrêt, repart) — arr[v] - dep[u] omettait
    # ce temps d'arrêt, causant un écart de ~25s par station vs Google Maps.
    # Sur les GTFS où arr == dep (cas rare), les deux formules sont équivalentes.
    edges["travel_time"] = (edges["next_dep_sec"] - edges["dep_sec"]).astype(int)
    edges["u"] = edges["stop_id"].astype(str)
    edges["v"] = edges["next_stop_id"].astype(str)

    # Filtrer les paires trop rares
    group_cols = ["u", "v", "route_id", "direction_id"]
    counts = edges.groupby(group_cols).size().reset_index(name="count")
    edges = edges.merge(counts, on=group_cols, how="left")
    edges = edges[edges["count"] >= min_occurrences]

    if edges.empty:
        return {}

    dropped = len(edges)
    print(f"[GRAPH] Paires orientées retenues après filtrage : {dropped}")

    # Temps moyen par paire orientée
    avg_time = (
        edges.groupby(group_cols)["travel_time"]
        .mean()
        .astype(int)
        .reset_index()
        .rename(columns={"travel_time": "weight"})
    )

    # Destination (headsign) majoritaire pour cette paire orientée
    dest_mode = (
        edges.groupby(group_cols)["trip_headsign"]
        .agg(lambda x: x.value_counts().idxmax() if len(x) > 0 else "")
        .reset_index()
        .rename(columns={"trip_headsign": "destination"})
    )

    result_df = avg_time.merge(dest_mode, on=group_cols, how="left")

    edge_info = {}
    for row in result_df.itertuples(index=False):
        direction_id = 0 if row.direction_id is None else int(float(row.direction_id))
        weight = int(float(row.weight))
        key = (str(row.u), str(row.v), str(row.route_id), direction_id)
        edge_info[key] = {
            "weight":      weight,
            "destination": str(row.destination),
        }

    return edge_info


def build_line_edges(
    graph: nx.DiGraph,
    stop_times_df: pd.DataFrame,
    trips_df: pd.DataFrame,
    route_short_names: dict,
):
    """
    Arcs intra-ligne avec edge_type="travel".
    Avec un DiGraph, chaque sens (u→v, direction_id) crée directement son
    propre arc avec ses attributs. Plus de logique canonique min/max, plus
    de clés direction_id_{u}_{v} ni destination_{u}_{v}.
    """
    edge_info = extract_directed_edge_info(stop_times_df, trips_df)

    for (u, v, route_id, direction_id), info in edge_info.items():
    
        node_u = make_node_id(u, route_id)
        node_v = make_node_id(v, route_id)

        if not (graph.has_node(node_u) and graph.has_node(node_v)):
            continue

        # Chaque arc orienté u→v porte directement ses propres attributs.
        # Pas de fusion des deux sens, pas de clé canonique.
        graph.add_edge(
            node_u,
            node_v,
            weight=info["weight"],
            base_weight=info["weight"],
            edge_type="travel",
            route_id=route_id,
            line_name=route_short_names.get(route_id, route_id),
            destination=info["destination"],
            direction_id=direction_id,
        )


# ---------------------------------------------------------------------------
# Construction des arêtes de correspondance (edge_type="transfer")
# ---------------------------------------------------------------------------

def build_transfer_edges(graph: nx.DiGraph, transfers_df: pd.DataFrame | None, transfer_time: int = DEFAULT_TRANSFER_TIME):
    """
    Arêtes de correspondance entre nœuds de la même station physique
    mais de lignes différentes.
    Utilise transfers_df pour trouver les vrais minimum transfer times si disponibles.
    """
    transfers_dict = {}
    if transfers_df is not None and not transfers_df.empty:
        for row in transfers_df.itertuples(index=False):
            try:
                from_id = str(row.from_stop_id)
                to_id = str(row.to_stop_id)
                val = row.min_transfer_time
                if not pd.isna(val):
                    transfers_dict[(from_id, to_id)] = int(val)
            except Exception:
                continue

    stations_by_physical: dict[str, list] = defaultdict(list)
    for node_id, data in graph.nodes(data=True):
        stations_by_physical[data["physical_station"]].append(node_id)

    for node_list in stations_by_physical.values():
        if len(node_list) < 2:
            continue
        _add_transfer_edges_for_station(graph, node_list, transfers_dict, transfer_time)


def _add_transfer_edges_for_station(graph: nx.DiGraph, node_list: list[str], transfers_dict: dict, transfer_time: int):
    from temporal_routing import haversine_distance, PEDESTRIAN_SPEED_MS

    for ni, nj in combinations(node_list, 2):
        stop_i = graph.nodes[ni]["stop_id"]
        stop_j = graph.nodes[nj]["stop_id"]

        t_time = transfers_dict.get((stop_i, stop_j)) or transfers_dict.get((stop_j, stop_i))

        if t_time is not None:
            weight = t_time
            is_real = True
        else:
            lat_i = graph.nodes[ni].get("lat")
            lon_i = graph.nodes[ni].get("lon")
            lat_j = graph.nodes[nj].get("lat")
            lon_j = graph.nodes[nj].get("lon")

            if None not in (lat_i, lon_i, lat_j, lon_j):
                dist = haversine_distance(float(lat_i), float(lon_i), float(lat_j), float(lon_j))
                walking_time = int(dist / PEDESTRIAN_SPEED_MS) if dist > 0 else 0
                weight = walking_time + 30
            else:
                weight = transfer_time
            is_real = False

        attrs = dict(weight=weight, base_weight=weight, edge_type="transfer", is_real_transfer=is_real)
        # DiGraph : correspondance dans les deux sens (on peut changer de quai dans les deux directions)
        if not graph.has_edge(ni, nj):
            graph.add_edge(ni, nj, **attrs)
        if not graph.has_edge(nj, ni):
            graph.add_edge(nj, ni, **attrs)


# ---------------------------------------------------------------------------
# Désambiguïsation des stations homonymes distantes
# ---------------------------------------------------------------------------

def _disambiguate_duplicate_station_names(graph: nx.DiGraph):
    """
    Désambiguïse les stations qui ont le même nom de station mais qui sont
    géographiquement distantes (> 1000m) en ajoutant leur ligne en suffixe.
    Ex: 'Malesherbes (Ligne 3)' vs 'Malesherbes (RER D)'
    """
    from temporal_routing import haversine_distance

    # 1. Grouper les nœuds par (physical_station, original station_name)
    phys_stations = defaultdict(list)
    for node_id, data in graph.nodes(data=True):
        phys_id = data.get("physical_station")
        name = data.get("station_name")
        lat = data.get("lat")
        lon = data.get("lon")
        line = data.get("line_name")

        key = (phys_id, name)
        phys_stations[key].append((node_id, line, lat, lon))

    # 2. Grouper les stations physiques par nom (insensible à la casse)
    name_groups = defaultdict(list)
    for (phys_id, name), node_infos in phys_stations.items():
        name_groups[name.lower()].append((phys_id, name, node_infos))

    # 3. Traiter les doublons potentiels
    for name_lower, phys_list in name_groups.items():
        if len(phys_list) < 2:
            continue

        # Récupérer les coordonnées moyennes de chaque station physique
        phys_coords = []
        for phys_id, name, node_infos in phys_list:
            lats = [info[2] for info in node_infos if info[2] is not None and abs(info[2]) > 0.001]
            lons = [info[3] for info in node_infos if info[3] is not None and abs(info[3]) > 0.001]
            avg_lat = sum(lats) / len(lats) if lats else None
            avg_lon = sum(lons) / len(lons) if lons else None
            phys_coords.append((phys_id, name, node_infos, avg_lat, avg_lon))

        # Regrouper en hubs géographiques (les stations à moins de 1000m font partie du même hub)
        hubs = []
        for item in phys_coords:
            phys_id, name, node_infos, lat, lon = item
            added = False
            if lat is not None and lon is not None:
                for hub in hubs:
                    ref_lat, ref_lon = hub[0][3], hub[0][4]
                    if ref_lat is not None and ref_lon is not None:
                        dist = haversine_distance(lat, lon, ref_lat, ref_lon)
                        if dist <= 1000:
                            hub.append(item)
                            added = True
                            break
            if not added:
                hubs.append([item])

        # S'il y a plus d'un hub géographique avec ce nom, on renomme pour désambiguïser
        if len(hubs) > 1:
            for hub in hubs:
                lines = set()
                for phys_id, name, node_infos, lat, lon in hub:
                    for node_id, line, _, _ in node_infos:
                        lines.add(line)

                # Formatage du suffixe (ex: "Ligne 3" ou "RER D")
                sorted_lines = sorted(list(lines), key=lambda x: (len(x), x))
                formatted_lines = []
                for l in sorted_lines:
                    if l in {"A", "B", "C", "D", "E"}:
                        formatted_lines.append(f"RER {l}")
                    else:
                        formatted_lines.append(f"Ligne {l}")
                suffix = ", ".join(formatted_lines)

                # Mettre à jour le station_name de tous les nœuds de ce hub
                for phys_id, name, node_infos, lat, lon in hub:
                    new_name = f"{name} ({suffix})"
                    for node_id, _, _, _ in node_infos:
                        graph.nodes[node_id]["station_name"] = new_name


# ---------------------------------------------------------------------------
# Orchestration : construction complète
# ---------------------------------------------------------------------------

def build_networkx_graph(
    graph_data: dict,
    gtfs_last_modified: str | None = None,
    transfer_time: int = DEFAULT_TRANSFER_TIME,
) -> nx.DiGraph:
    """
    Construit le graphe depuis des données GTFS déjà chargées en mémoire.
    Tente d'abord le cache pickle, reconstruit si nécessaire.
    """
    cached = load_graph_from_cache(gtfs_last_modified)
    if cached is not None:
        return cached

    print("[GRAPH] Construction du graphe station×ligne...")

    stops_df      = graph_data["stops"]
    stop_times_df = graph_data["stop_times"]
    trips_df      = graph_data["trips"]
    routes_df     = graph_data.get("routes")

    # Noms courts des lignes (ex: "1", "7", "13")
    route_short_names: dict[str, str] = {}
    if routes_df is not None:
        route_short_names = (
            routes_df.set_index("route_id")["route_short_name"]
            .astype(str)
            .to_dict()
        )

    # Résoudre la station physique (parent_station) de chaque quai
    stops_df = resolve_physical_station(stops_df)

    trip_to_route = trips_df.set_index("trip_id")["route_id"].to_dict()
    stop_times_df = stop_times_df.copy()
    stop_times_df["route_id"] = stop_times_df["trip_id"].map(trip_to_route)

    unmapped = stop_times_df["route_id"].isna().sum()
    if unmapped:
        print(f"[GRAPH] [WARN] {unmapped} passages sans route_id (trips inconnus) - ignores")
    stop_times_df = stop_times_df.dropna(subset=["route_id"])

    stop_to_routes: dict[str, set] = defaultdict(set)
    for row in stop_times_df[["stop_id", "route_id"]].drop_duplicates().itertuples(index=False):
        stop_to_routes[str(row.stop_id)].add(str(row.route_id))

    total_nodes_expected = sum(len(r) for r in stop_to_routes.values())
    print(f"[GRAPH] {len(stop_to_routes)} stops -> {total_nodes_expected} noeuds attendus (stop x ligne)")

    graph = nx.DiGraph()

    # Nœuds
    build_nodes(graph, stops_df, stop_to_routes, route_short_names)
    _disambiguate_duplicate_station_names(graph)
    print(f"[GRAPH] {graph.number_of_nodes()} nœuds créés")

    # Arêtes de trajet
    build_line_edges(graph, stop_times_df, trips_df, route_short_names)
    print(f"[GRAPH] Arcs après lignes : {graph.number_of_edges()}")

    # Arêtes de correspondance
    transfers_df = graph_data.get("transfers")
    build_transfer_edges(graph, transfers_df, transfer_time)
    print(f"[GRAPH] Arcs totaux (travel + transfer) : {graph.number_of_edges()}")
    for u, v, data in list(graph.edges(data=True)):
        if data.get("edge_type") != "travel":
            continue

        station_u = graph.nodes[u].get("station_name")
        station_v = graph.nodes[v].get("station_name")

        if (
            (station_u == "Porte d'Auteuil" and station_v == "Michel-Ange - Molitor")
            or
            (station_u == "Michel-Ange - Molitor" and station_v == "Porte d'Auteuil")
        ):
            graph.remove_edge(u, v)
    print(f"[GRAPH] Arcs totaux (travel + transfer) : {graph.number_of_edges()}")

    # Stocker les noms de lignes au niveau du graphe (lecture rapide)
    graph.graph["route_names"] = route_short_names

    save_graph_to_cache(graph, gtfs_last_modified)
    return graph


def get_or_build_graph(
    gtfs_last_modified: str | None,
    load_gtfs_callback,
    transfer_time: int = DEFAULT_TRANSFER_TIME,
) -> nx.DiGraph:
    """
    Point d'entrée principal.

    1. Vérifie le cache pickle (HEAD request déjà fait → gtfs_last_modified connu).
    2. Si valide → retourne le graphe sans charger les CSV GTFS.
    3. Si absent/périmé → appelle load_gtfs_callback() puis reconstruit.
    """
    cached = load_graph_from_cache(gtfs_last_modified)
    if cached is not None:
        print("[GRAPH] Cache graphe valide — chargement du GTFS complet ignoré [OK]")
        return cached

    print("[GRAPH] Cache graphe absent/périmé — chargement des données GTFS nécessaire...")
    graph_data = load_gtfs_callback()
    if graph_data is None:
        raise RuntimeError("Impossible de charger les données GTFS pour reconstruire le graphe.")

    return build_networkx_graph(graph_data, gtfs_last_modified, transfer_time)


# ---------------------------------------------------------------------------
# Mise à jour des poids (temps réel)
# ---------------------------------------------------------------------------

def update_edge_weight(graph: nx.DiGraph, u: str, v: str, new_weight: int):
    """Met à jour le poids d'un arc orienté u→v (simulation temps réel)."""
    if graph.has_edge(u, v):
        graph[u][v]['weight'] = new_weight
    else:
        print(f"[RT] Arc inconnu : {u} -> {v}")


def reset_edge_weight(graph: nx.DiGraph, u: str, v: str):
    """Remet le poids d'un arc à sa valeur GTFS statique."""
    if graph.has_edge(u, v):
        graph[u][v]['weight'] = graph[u][v]['base_weight']


def reset_all_weights(graph: nx.DiGraph):
    """Remet tous les poids à leur valeur statique."""
    for u, v, data in graph.edges(data=True):
        data['weight'] = data['base_weight']


# ---------------------------------------------------------------------------
# Recherche d'itinéraire (autonome, sans GTFS)
# ---------------------------------------------------------------------------

def find_nodes_by_station_name(graph: nx.DiGraph, name: str) -> list[str]:
    """Tous les node_ids dont le nom de station correspond (insensible à la casse)."""
    name_lower = name.lower().strip()
    return [
        node_id
        for node_id, data in graph.nodes(data=True)
        if data["station_name"].lower() == name_lower
    ]


def shortest_path(
    graph: nx.DiGraph,
    source_id: str,
    target_id: str,
) -> tuple[int, list[str]]:
    """
    Dijkstra NetworkX sur DiGraph.
    source_id / target_id : node_ids "{stop_id}::{route_id}"
    Retourne (durée_secondes, chemin_node_ids).
    """
    path     = nx.shortest_path(graph, source=source_id, target=target_id, weight="weight")
    duration = nx.shortest_path_length(graph, source=source_id, target=target_id, weight="weight")
    return int(duration), path


def shortest_path_by_name(
    graph: nx.DiGraph,
    source_name: str,
    target_name: str,
) -> tuple[int, list[str]] | None:
    """
    Cherche le chemin optimal entre deux noms de station.
    Teste toutes les combinaisons de nœuds (une station peut être sur plusieurs lignes)
    et retourne le plus court.
    Utilise uniquement le graphe — aucune consultation des fichiers GTFS.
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


def _enumerate_path_candidates(
    graph: nx.DiGraph,
    source_nodes: list[str],
    target_nodes: list[str],
    max_options: int,
) -> list[tuple[int, list[str]]]:
    """Collecte les meilleurs chemins candidats en utilisant la méthode de pénalité (très rapide)."""
    if not source_nodes or not target_nodes:
        return []

    candidates = []
    seen = set()
    original_weights = {}

    for _ in range(max_options):
        best_path = None
        best_weight = float('inf')

        # Trouver le chemin le plus court actuel entre toutes les combinaisons de nœuds
        for s in source_nodes:
            for d in target_nodes:
                try:
                    path = nx.shortest_path(graph, source=s, target=d, weight="weight")
                    weight = nx.path_weight(graph, path, weight="weight")
                    if weight < best_weight:
                        best_weight = weight
                        best_path = path
                except nx.NetworkXNoPath:
                    continue

        if best_path is None:
            break

        # Convert path to physical signature (sequence of station name + line name) to filter out duplicate routes
        physical_signature = []
        for node in best_path:
            node_data = graph.nodes[node]
            physical_signature.append((node_data.get("station_name", ""), node_data.get("line_name", "")))
        sig_key = tuple(physical_signature)

        if sig_key not in seen:
            seen.add(sig_key)
            candidates.append((int(best_weight), best_path))

        if len(candidates) >= max_options:
            break

        # Pénaliser les arcs du chemin trouvé pour encourager d'autres alternatives.
        # Sur un DiGraph, l'arc u→v est distinct de v→u : on pénalise uniquement
        # l'arc dans le sens emprunté.
        for u, v in zip(best_path[:-1], best_path[1:]):
            edge_key = (u, v)
            if edge_key not in original_weights:
                original_weights[edge_key] = graph[u][v].get("weight", 1)
            # Ajoute une pénalité de 30 minutes (1800 secondes)
            graph[u][v]["weight"] = original_weights[edge_key] + 1800

    # Restaurer les poids d'origine
    for (u, v), original_weight in original_weights.items():
        if graph.has_edge(u, v):
            graph[u][v]["weight"] = original_weight

    candidates.sort(key=lambda item: item[0])
    return candidates[:max_options]


def shortest_path_options_by_name(
    graph: nx.DiGraph,
    source_name: str,
    target_name: str,
    max_options: int = 5,
) -> list[tuple[int, list[str]]]:
    """
    Retourne plusieurs itinéraires candidats entre deux stations.

    Chaque station peut correspondre à plusieurs nœuds (station × ligne).
    Cette fonction conserve les meilleurs chemins distincts pour laisser le choix à l'utilisateur.
    """
    src_nodes = find_nodes_by_station_name(graph, source_name)
    dst_nodes = find_nodes_by_station_name(graph, target_name)

    if not src_nodes or not dst_nodes:
        return []

    return _enumerate_path_candidates(graph, src_nodes, dst_nodes, max_options)


# ---------------------------------------------------------------------------
# Formatage et affichage d'itinéraire (autonome, sans GTFS)
# ---------------------------------------------------------------------------

def _find_terminus(graph: nx.DiGraph, last_node: str, prev_node: str, route_id: str) -> str | None:
    """
    Trouve le terminus réel d'une ligne en parcourant le graphe depuis
    `last_node` dans le sens `prev_node → last_node`, jusqu'à ce qu'il
    n'y ait plus de successeur sur la même ligne dans ce sens.

    Avec un DiGraph, graph.successors(current) ne retourne que les voisins
    en avant dans le sens de circulation — plus de risque de repartir en
    arrière comme avec un Graph non orienté.

    Fonctionne pour les lignes linéaires et les lignes à embranchement
    (7, 13, 3B, 7B) : on suit physiquement le chemin emprunté.

    Paramètres :
        last_node  : dernier nœud du segment sur cette ligne dans le path
        prev_node  : avant-dernier nœud du segment (exclure pour ne pas revenir)
        route_id   : identifiant GTFS de la ligne

    Retourne le `station_name` du terminus trouvé, ou None si introuvable.
    """
    current = last_node
    visited = {prev_node, last_node}

    for _ in range(200):   # borne de sécurité (ligne 14 : ~28 stations)
        next_node = None
        # successors() = uniquement les voisins dans le sens de l'arc → pas de retour arrière
        for neighbor in graph.successors(current):
            if neighbor in visited:
                continue
            edge = graph[current][neighbor]
            if edge.get("edge_type") != "travel":
                continue
            if graph.nodes[neighbor].get("route_id") != route_id:
                continue
            next_node = neighbor
            break

        if next_node is None:
            # Bout de ligne : current est le terminus
            return graph.nodes[current].get("station_name")

        visited.add(next_node)
        current = next_node

    # Sécurité : ne devrait pas arriver sur le réseau métro parisien
    return graph.nodes[current].get("station_name")


def format_path(graph: nx.DiGraph, path: list[str]) -> list[dict]:
    """
    Transforme une liste de node_ids en étapes lisibles.

    Chaque étape :
      {
        "station_name": str,
        "line_name":    str,
        "route_id":     str,
        "stop_id":      str,
        "node_id":      str,
        "lat":          float | None,
        "lon":          float | None,
        "edge_type":    "travel" | "transfer" | None,  # None pour le départ
        "weight":       int | None,
        "destination":  str | None,   # direction affichée (arêtes travel)
        "direction_id": int | None,
      }

    La destination est calculée en parcourant physiquement le graphe
    jusqu'au bout de la ligne dans le sens emprunté (_find_terminus),
    ce qui garantit le bon terminus même sur les lignes à embranchement
    (7, 13, 3B, 7B) où la valeur pré-stockée sur l'arête est ambiguë.
    """
    # Pré-calcul des terminus par segment de ligne :
    # on identifie d'abord les plages [début, fin] de chaque segment travel
    # sur la même ligne, pour savoir depuis quel nœud parcourir jusqu'au bout.
    # Un segment = suite consécutive de nœuds sur le même route_id reliés
    # par des arêtes travel.
    segment_terminus: dict[int, str | None] = {}   # index de début → terminus

    i = 0
    while i < len(path):
        node = path[i]
        route_id = graph.nodes[node].get("route_id")
        if i == 0:
            i += 1
            continue
        edge = graph[path[i - 1]][node]
        if edge.get("edge_type") != "travel":
            i += 1
            continue

        # Début d'un segment travel : trouver la fin
        seg_start = i - 1
        j = i
        while j < len(path) - 1:
            next_edge = graph[path[j]][path[j + 1]]
            if (next_edge.get("edge_type") != "travel" or
                    graph.nodes[path[j + 1]].get("route_id") != route_id):
                break
            j += 1
        seg_end = j   # dernier nœud du segment sur cette ligne

        # Trouver le terminus en continuant depuis seg_end dans le même sens
        terminus = _find_terminus(graph, path[seg_end], path[seg_end - 1], route_id)
        # Appliquer ce terminus à toutes les étapes du segment
        for k in range(seg_start + 1, seg_end + 1):
            segment_terminus[k] = terminus

        i = seg_end + 1

    steps = []
    for i, node_id in enumerate(path):
        data = graph.nodes[node_id]
        step: dict = {
            "station_name": data["station_name"],
            "line_name":    data["line_name"],
            "route_id":     data["route_id"],
            "stop_id":      data["stop_id"],
            "node_id":      node_id,
            "lat":          data.get("lat"),
            "lon":          data.get("lon"),
            "edge_type":    None,
            "weight":       None,
            "destination":  None,
            "direction_id": None,
            "wheelchair_boarding": data.get("wheelchair_boarding", 0),
        }
        if i > 0:
            edge = graph[path[i - 1]][node_id]
            step["edge_type"]   = edge.get("edge_type")
            step["weight"]      = edge.get("weight", 0)
            # DiGraph : l'arc path[i-1]→node_id porte directement le bon direction_id
            step["direction_id"] = edge.get("direction_id")
            # Destination calculée par _find_terminus (fiable)
            # ou None si arête non-travel (transfer)
            step["destination"] = segment_terminus.get(i)
        steps.append(step)
    return steps



def display_itinerary(graph: nx.DiGraph, path: list[str], duration: int):
    """
    Affiche un itinéraire complet à partir d'un chemin de node_ids.
    Utilise exclusivement les informations stockées dans le graphe.

    Exemple de sortie :
        Départ : Nation

        Ligne 1 direction La Défense
        → Reuilly-Diderot
        → Gare de Lyon
        → Châtelet

        Correspondance (+120 s)

        Ligne 11 direction Rosny Bois-Perrier
        → Hôtel de Ville
        → République

        Arrivée : République
        Durée totale : 11 min
    """
    steps = format_path(graph, path)

    if not steps:
        print("Itinéraire vide.")
        return

    print(f"\nDépart : {steps[0]['station_name']}\n")

    current_line   = None
    current_dest   = None

    for step in steps:
        etype = step["edge_type"]

        if etype == "transfer":
            # Séparateur de correspondance
            print(f"\nCorrespondance (+{step['weight']} s)\n")
            current_line = None  # Force le ré-affichage de la prochaine ligne
            continue

        # Changement de ligne (ou premier segment)
        if step["route_id"] != current_line or step["destination"] != current_dest:
            dest_str = step["destination"] or ""
            line_str = step["line_name"]
            if dest_str:
                print(f"Ligne {line_str} direction {dest_str}")
            else:
                print(f"Ligne {line_str}")
            current_line = step["route_id"]
            current_dest = step["destination"]

        # Première station : déjà affichée comme "Départ"
        if etype is None:
            continue

        print(f"-> {step['station_name']}")

    print(f"\nArrivée : {steps[-1]['station_name']}")
    print(f"Durée totale : {duration // 60} min {duration % 60} s")


# ---------------------------------------------------------------------------
# Utilitaires graphe (sans reconstruction topologique)
# ---------------------------------------------------------------------------

def get_route_short_name(graph: nx.DiGraph, route_id: str) -> str:
    """Raccourci pour lire le nom court d'une ligne depuis les métadonnées du graphe."""
    return graph.graph.get("route_names", {}).get(route_id, route_id)


def find_line_intersections(graph: nx.DiGraph) -> dict:
    """
    Retourne, pour chaque paire de lignes, la liste des stations physiques
    communes (correspondances possibles).

    Retourne : {(route_id_a, route_id_b): [nom_station, ...]}
    avec route_id_a < route_id_b (ordre alphabétique, pour éviter les doublons).
    """
    stations: dict[str, set[tuple[str, str]]] = defaultdict(set)
    for node_id, data in graph.nodes(data=True):
        stations[data["physical_station"]].add((data["route_id"], data["station_name"]))

    intersections: dict[tuple[str, str], list[str]] = defaultdict(list)
    for physical_station, route_name_pairs in stations.items():
        if len(route_name_pairs) < 2:
            continue
        routes = sorted(route_name_pairs)
        for i in range(len(routes)):
            for j in range(i + 1, len(routes)):
                route_a, name_a = routes[i]
                route_b, _ = routes[j]
                key = (route_a, route_b)
                intersections[key].append(name_a)

    return dict(intersections)

def find_nodes_by_station_name(graph: nx.DiGraph, name: str) -> list[str]:
    """Retourne tous les node_ids dont le nom de station correspond (insensible à la casse)."""
    name_lower = name.lower()
    return [
        node_id
        for node_id, data in graph.nodes(data=True)
        if data.get("station_name", "").lower() == name_lower
    ]


def find_nearest_station_nodes(
    lat: float,
    lon: float,
    graph: nx.DiGraph,
    n: int = 5,
    radius_km: float = 1.5,
) -> list[tuple[str, float]]:
    """
    Retourne les N node_ids les plus proches de (lat, lon),
    triés par distance haversine croissante.

    Utilisé par address_routing_service pour trouver les stations
    d'entrée/sortie candidates sans avoir à importer walking_service.

    :returns: liste de (node_id, distance_m)
    """
    import math

    def haversine(lat1, lon1, lat2, lon2):
        R = 6_371_000
        phi1, phi2 = math.radians(lat1), math.radians(lat2)
        dp = math.radians(lat2 - lat1)
        dl = math.radians(lon2 - lon1)
        a = math.sin(dp / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dl / 2) ** 2
        return R * 2 * math.asin(math.sqrt(a))

    radius_m = radius_km * 1000
    results: list[tuple[str, float]] = []

    for node_id, data in graph.nodes(data=True):
        node_lat = data.get("lat")
        node_lon = data.get("lon")
        if not node_lat or not node_lon:
            continue
        if abs(node_lat) < 0.001 and abs(node_lon) < 0.001:
            continue
        dist = haversine(lat, lon, node_lat, node_lon)
        if dist <= radius_m:
            results.append((node_id, dist))

    results.sort(key=lambda x: x[1])
    return results[:n]