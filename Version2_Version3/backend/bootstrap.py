import gc
import json
import os
import pickle
import shutil
import tarfile
import tempfile

import pandas as pd
import requests

from config import (
    CACHE_META_FILE,
    DATA_DIR,
    GRAPH_META,
    GRAPH_PICKLE,
    PREBUILT_BUNDLE_FILES,
    PREBUILT_DATA_URL,
    SCHEDULE_DB,
)
from gtfs_service import ensure_cache_dir, fetch_static_gtfs, process_graph_data
from graph_builder import get_or_build_graph
from schedule_db import load_all_service_ids

_LIGHTWEIGHT_TABLES = ("routes", "stops", "calendar", "calendar_dates")
_PREBUILT_REQUIRED = (GRAPH_PICKLE, SCHEDULE_DB, os.path.join(DATA_DIR, "routes.csv"), os.path.join(DATA_DIR, "stops.csv"))


def _prebuilt_files_present() -> bool:
    return all(os.path.exists(path) for path in _PREBUILT_REQUIRED)


def _download_and_extract_prebuilt_bundle(url: str) -> bool:
    ensure_cache_dir()
    print(f"[PREBUILT] Téléchargement du bundle pré-construit : {url}", flush=True)
    fd, tmp_archive = tempfile.mkstemp(dir=DATA_DIR, prefix="prebuilt_", suffix=".tar.gz")
    allowed = set(PREBUILT_BUNDLE_FILES)
    try:
        with os.fdopen(fd, "wb") as tmp_file:
            with requests.get(url, stream=True, timeout=120, allow_redirects=True) as response:
                response.raise_for_status()
                for chunk in response.iter_content(chunk_size=1024 * 1024):
                    if chunk:
                        tmp_file.write(chunk)

        extracted = 0
        with tarfile.open(tmp_archive, "r:gz") as tar:
            for member in tar.getmembers():
                if not member.isfile():
                    continue
                name = os.path.basename(member.name)
                if name not in allowed:
                    continue
                src = tar.extractfile(member)
                if src is None:
                    continue
                dst_tmp = os.path.join(DATA_DIR, f".{name}.tmp")
                dst_final = os.path.join(DATA_DIR, name)
                with src, open(dst_tmp, "wb") as out_fh:
                    shutil.copyfileobj(src, out_fh)
                os.replace(dst_tmp, dst_final)
                extracted += 1

        print(f"[PREBUILT] {extracted} fichiers extraits dans {DATA_DIR}", flush=True)
        return _prebuilt_files_present()
    except Exception as exc:
        print(f"[PREBUILT] Indisponible ({exc}) — repli sur le téléchargement GTFS complet.", flush=True)
        return False
    finally:
        if os.path.exists(tmp_archive):
            os.unlink(tmp_archive)


def _load_prebuilt_state() -> tuple | None:
    if not _prebuilt_files_present():
        return None

    try:
        with open(GRAPH_PICKLE, "rb") as fh:
            metro_graph = pickle.load(fh)

        gtfs_last_modified = None
        for meta_path in (GRAPH_META, CACHE_META_FILE):
            if os.path.exists(meta_path):
                with open(meta_path, "r", encoding="utf-8") as fh:
                    meta = json.load(fh)
                gtfs_last_modified = meta.get("gtfs_last_modified")
                if gtfs_last_modified:
                    break

        graph_data: dict = {"_schedule_db_path": SCHEDULE_DB}
        for table_name in _LIGHTWEIGHT_TABLES:
            csv_path = os.path.join(DATA_DIR, f"{table_name}.csv")
            if os.path.exists(csv_path):
                graph_data[table_name] = pd.read_csv(csv_path, low_memory=False)
            else:
                graph_data[table_name] = None

        graph_data["_all_service_ids"] = load_all_service_ids(graph_data)
        print("[PREBUILT] Graphe + SQLite chargés directement sans traiter stop_times.txt", flush=True)
        return metro_graph, gtfs_last_modified, graph_data
    except Exception as exc:
        print(f"[PREBUILT] Échec du chargement pré-construit ({exc}) — reconstruction complète.", flush=True)
        return None


def _log_graph_summary(metro_graph) -> None:
    import networkx as nx

    print(f"\n[TRANSIT] {metro_graph.number_of_nodes()} nœuds | {metro_graph.number_of_edges()} arcs")
    print(f"[TRANSIT] Connecté : {nx.is_weakly_connected(metro_graph)}")

    lines_in_graph = {data.get("line_name", "?") for _, data in metro_graph.nodes(data=True)}
    lines_sorted = sorted(lines_in_graph, key=lambda x: (len(x), x))
    if lines_sorted:
        print(f"\n[TRANSIT] {len(lines_sorted)} lignes dans le graphe :")
        print("  Ligne " + ", ".join(lines_sorted))


def build_metro_graph() -> tuple:
    """
    Construit (ou charge depuis le bundle pré-construit) le graphe métro et retourne :
      (metro_graph, gtfs_last_modified, graph_data)
    """
    prebuilt_enabled = PREBUILT_DATA_URL.lower() not in ("", "0", "false", "none", "disabled")
    if prebuilt_enabled:
        if not _prebuilt_files_present():
            _download_and_extract_prebuilt_bundle(PREBUILT_DATA_URL)
        prebuilt = _load_prebuilt_state()
        if prebuilt is not None:
            metro_graph, gtfs_last_modified, graph_data = prebuilt
            _log_graph_summary(metro_graph)
            return metro_graph, gtfs_last_modified, graph_data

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

    _log_graph_summary(metro_graph)
    return metro_graph, gtfs_last_modified, graph_data
