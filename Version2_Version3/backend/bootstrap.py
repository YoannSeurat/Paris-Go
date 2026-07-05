from gtfs_service import fetch_static_gtfs, process_graph_data
from graph_builder import get_or_build_graph


def build_metro_graph() -> tuple:
    """
    Construit le graphe métro et retourne :
      (metro_graph, gtfs_last_modified, graph_data)

    graph_data = {"stops", "routes", "trips", "stop_times"} pour routing temporel
    """
    gtfs_raw, gtfs_last_modified = fetch_static_gtfs()
    if gtfs_raw is None:
        raise RuntimeError("Impossible de charger les données GTFS")

    graph_data = process_graph_data(gtfs_raw)
    if graph_data is None:
        raise RuntimeError("Impossible de traiter les données GTFS")

    metro_graph = get_or_build_graph(
        gtfs_last_modified=gtfs_last_modified,
        load_gtfs_callback=lambda: graph_data,
    )

    import networkx as nx

    # 1. Nombre total de nœuds et arêtes
    print(f"\n[TRANSIT] {metro_graph.number_of_nodes()} nœuds | {metro_graph.number_of_edges()} arcs")
    print(f"[TRANSIT] Connecté : {nx.is_weakly_connected(metro_graph)}")

    # 2. Lignes présentes dans le graphe
    route_names = metro_graph.graph.get("route_names", {})
    lines_in_graph = set()
    for _, data in metro_graph.nodes(data=True):
        lines_in_graph.add(data.get("line_name", "?"))
    lines_sorted = sorted(lines_in_graph, key=lambda x: (len(x), x))
    print(f"\n[TRANSIT] {len(lines_in_graph)} lignes dans le graphe :")
    for line in lines_sorted:
        print(f"  Ligne {line}")

    # 3. Stations par ligne — voir si les RER ont leurs stations
    from collections import defaultdict
    stations_by_line = defaultdict(set)
    for _, data in metro_graph.nodes(data=True):
        stations_by_line[data.get("line_name", "?")].add(data.get("station_name", "?"))

    print(f"\n[TRANSIT] Stations par ligne :")
    for line in lines_sorted:
        stations = sorted(stations_by_line[line])
        print(f"  Ligne {line} ({len(stations)} stations) : {', '.join(stations[:5])}{'...' if len(stations) > 5 else ''}")

    # 4. Vérifier spécifiquement les RER
    for rer in ["A", "B", "C", "D", "E"]:
        count = len(stations_by_line.get(rer, set()))
        print(f"[TRANSIT] RER {rer} : {count} stations")
    return metro_graph, gtfs_last_modified, graph_data