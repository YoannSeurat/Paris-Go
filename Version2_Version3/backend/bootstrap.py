from config import CACHE_FALLBACK_MESSAGE
from gtfs_service import (
    cache_is_valid,
    download_gtfs,
    ensure_cache_dir,
    get_remote_last_modified,
    load_cache_meta,
    load_from_cache,
    process_graph_data,
    save_cache_meta,
    save_to_cache,
)
from graph_builder import get_or_build_graph


def build_metro_graph():
    ensure_cache_dir()
    gtfs_last_modified = get_remote_last_modified()

    def _fallback_to_cache():
        meta = load_cache_meta()
        if meta:
            print(CACHE_FALLBACK_MESSAGE)
            return load_from_cache()
        return None

    def _load_gtfs_for_graph():
        gtfs_raw = load_from_cache() if cache_is_valid(gtfs_last_modified) else (download_gtfs() or _fallback_to_cache())
        if gtfs_raw is None:
            return None

        if not cache_is_valid(gtfs_last_modified):
            save_to_cache(gtfs_raw)
            if gtfs_last_modified:
                save_cache_meta(gtfs_last_modified)

        return process_graph_data(gtfs_raw)

    metro_graph = get_or_build_graph(gtfs_last_modified=gtfs_last_modified, load_gtfs_callback=_load_gtfs_for_graph)
    return metro_graph, gtfs_last_modified