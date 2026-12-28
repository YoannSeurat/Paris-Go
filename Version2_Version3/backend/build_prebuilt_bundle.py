"""
build_prebuilt_bundle.py — Pré-construit hors ligne le bundle de données Paris'Go.

Télécharge le GTFS IDFM, filtre Métro + RER A-E, construit transit_graph.pkl
et schedule.db, puis empaquette uniquement les fichiers légers nécessaires
au runtime dans une archive .tar.gz prête à être téléchargée par Render.

Usage :
    python build_prebuilt_bundle.py --output paris-go-data.tar.gz
"""

from __future__ import annotations

import argparse
import os
import sqlite3
import tarfile

from config import DATA_DIR, PREBUILT_BUNDLE_FILES, SCHEDULE_DB
from gtfs_service import fetch_static_gtfs, process_graph_data
from graph_builder import get_or_build_graph
from schedule_db import build_disk_schedule_db


def build_bundle(output_path: str) -> None:
    print("[BUNDLE] 1/4 Téléchargement et filtrage du GTFS IDFM...")
    gtfs_raw, gtfs_last_modified = fetch_static_gtfs()
    if gtfs_raw is None:
        raise RuntimeError("Impossible de charger les données GTFS")

    graph_data = process_graph_data(gtfs_raw)
    del gtfs_raw
    if graph_data is None:
        raise RuntimeError("Impossible de traiter les données GTFS")

    print("[BUNDLE] 2/4 Construction du graphe NetworkX (transit_graph.pkl)...")
    metro_graph = get_or_build_graph(
        gtfs_last_modified=gtfs_last_modified,
        load_gtfs_callback=lambda: graph_data,
    )
    print(f"[BUNDLE] Graphe prêt : {metro_graph.number_of_nodes()} nœuds | {metro_graph.number_of_edges()} arcs")

    print("[BUNDLE] 3/4 Construction de l'index horaire SQLite (schedule.db)...")
    db_path = build_disk_schedule_db(graph_data, gtfs_last_modified=gtfs_last_modified)
    if not db_path or not os.path.exists(SCHEDULE_DB):
        raise RuntimeError("Impossible de construire schedule.db")

    # Compacter SQLite avant archivage pour réduire la taille du bundle
    conn = sqlite3.connect(SCHEDULE_DB)
    try:
        conn.execute("VACUUM")
    finally:
        conn.close()

    print(f"[BUNDLE] 4/4 Création de l'archive {output_path}...")
    required = {"transit_graph.pkl", "schedule.db", "routes.csv", "stops.csv"}
    included: list[str] = []

    with tarfile.open(output_path, "w:gz", compresslevel=6) as tar:
        for filename in PREBUILT_BUNDLE_FILES:
            full_path = os.path.join(DATA_DIR, filename)
            if not os.path.exists(full_path):
                if filename in required:
                    raise FileNotFoundError(f"Fichier requis manquant : {full_path}")
                continue
            tar.add(full_path, arcname=filename)
            size_mb = os.path.getsize(full_path) / (1024 * 1024)
            print(f"    + {filename} ({size_mb:.2f} MiB)")
            included.append(filename)

    bundle_mb = os.path.getsize(output_path) / (1024 * 1024)
    print(f"[BUNDLE] Archive prête ({len(included)} fichiers, {bundle_mb:.2f} MiB) -> {output_path}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Construit le bundle de données pré-calculées Paris'Go.")
    parser.add_argument(
        "--output",
        default="paris-go-data.tar.gz",
        help="Chemin de l'archive .tar.gz de sortie.",
    )
    args = parser.parse_args()
    build_bundle(os.path.abspath(args.output))


if __name__ == "__main__":
    main()
