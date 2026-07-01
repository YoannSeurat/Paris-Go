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
    return metro_graph, gtfs_last_modified, graph_data