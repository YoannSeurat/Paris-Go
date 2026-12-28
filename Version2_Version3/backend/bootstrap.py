import gc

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
    del gtfs_raw
    gc.collect()
    if graph_data is None:
        raise RuntimeError("Impossible de traiter les données GTFS")

    metro_graph = get_or_build_graph(
        gtfs_last_modified=gtfs_last_modified,
        load_gtfs_callback=lambda: graph_data,
    )
    gc.collect()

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
    print("  Ligne ", end="")
    for line in lines_sorted[:-1]:
        print(line, end=", ")
    print(lines_sorted[-1])


    return metro_graph, gtfs_last_modified, graph_data