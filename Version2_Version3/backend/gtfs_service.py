import io
import json
import os
import zipfile
from datetime import datetime, timedelta, timezone

import pandas as pd
import requests

from config import CACHE_FALLBACK_MESSAGE, CACHE_META_FILE, DATA_DIR, FILES_TO_LOAD, GTFS_URL, OPTIONAL_FILES_TO_LOAD


def ensure_cache_dir():
    os.makedirs(DATA_DIR, exist_ok=True)


def get_remote_last_modified() -> str | None:
    try:
        response = requests.head(GTFS_URL, timeout=10)
        response.raise_for_status()
        last_modified = response.headers.get("Last-Modified")
        if last_modified:
            print(f" Date distante du GTFS : {last_modified}")
        return last_modified
    except Exception as exc:
        print(f"  Impossible de vérifier la date distante : {exc}")
        return None


def load_cache_meta() -> dict:
    if os.path.exists(CACHE_META_FILE):
        try:
            with open(CACHE_META_FILE, "r", encoding="utf-8") as file_handle:
                return json.load(file_handle)
        except Exception as exc:
            print(f"  Impossible de lire le fichier meta : {exc}")
    return {}


def save_cache_meta(last_modified: str | None):
    meta = {
        "gtfs_last_modified": last_modified,
        "cache_timestamp": datetime.now(timezone.utc).isoformat(),
    }
    with open(CACHE_META_FILE, "w", encoding="utf-8") as file_handle:
        json.dump(meta, file_handle, indent=2)
    print(f" Métadonnées du cache sauvegardées dans {CACHE_META_FILE}")


def cache_is_valid(remote_last_modified: str | None) -> bool:
    for name in FILES_TO_LOAD:
        csv_path = os.path.join(DATA_DIR, name.replace(".txt", ".csv"))
        if not os.path.exists(csv_path):
            print(f" Fichier manquant dans le cache : {name}")
            return False

    if remote_last_modified is None:
        print("  Date distante indisponible — utilisation du cache existant.")
        return True

    meta = load_cache_meta()
    cached_last_modified = meta.get("gtfs_last_modified")

    if cached_last_modified and cached_last_modified == remote_last_modified:
        print(f" Cache GTFS à jour (Last-Modified : {cached_last_modified})")
        return True

    print(f" Cache GTFS périmé — ancienne date : {cached_last_modified or 'inconnue'}")
    return False


def load_from_cache() -> dict:
    print(" Chargement des données depuis le cache local...")
    dataframes = {}
    for file_name in FILES_TO_LOAD + OPTIONAL_FILES_TO_LOAD:
        csv_path = os.path.join(DATA_DIR, file_name.replace(".txt", ".csv"))
        if not os.path.exists(csv_path):
            continue
        df = pd.read_csv(csv_path, low_memory=False)
        key = file_name.replace(".txt", "")
        dataframes[key] = df
        print(f"    Chargé depuis cache : {file_name} ({len(df)} lignes)")
    return dataframes


def save_to_cache(dataframes: dict):
    print(" Sauvegarde des données dans le cache local...")
    for key, df in dataframes.items():
        csv_path = os.path.join(DATA_DIR, f"{key}.csv")
        df.to_csv(csv_path, index=False)
        print(f"    Sauvegardé : {key}.csv ({len(df)} lignes)")


def download_gtfs() -> dict | None:
    print(" Téléchargement du fichier GTFS statique (peut être lourd ~100Mo+)...")
    try:
        response = requests.get(GTFS_URL, timeout=120)
        response.raise_for_status()
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            print(" Extraction des fichiers...")
            dataframes = {}
            wanted_files = set(FILES_TO_LOAD + OPTIONAL_FILES_TO_LOAD)
            for file_name in archive.namelist():
                if any(file_name.endswith(file_suffix) for file_suffix in wanted_files):
                    df = pd.read_csv(archive.open(file_name), low_memory=False)
                    key = file_name.replace(".txt", "")
                    dataframes[key] = df
                    print(f"    Extrait : {file_name} ({len(df)} lignes)")
        return dataframes
    except Exception as exc:
        print(f" Erreur lors du téléchargement du GTFS : {exc}")
        return None


def fetch_static_gtfs() -> tuple[dict | None, str | None]:
    ensure_cache_dir()
    remote_last_modified = get_remote_last_modified()

    if cache_is_valid(remote_last_modified):
        return load_from_cache(), remote_last_modified

    dataframes = download_gtfs()
    if dataframes is None:
        meta = load_cache_meta()
        if meta:
            print(CACHE_FALLBACK_MESSAGE)
            return load_from_cache(), meta.get("gtfs_last_modified")
        return None, None

    save_to_cache(dataframes)
    save_cache_meta(remote_last_modified)

    return dataframes, remote_last_modified


def process_graph_data(gtfs_data: dict) -> dict | None:
    if not gtfs_data:
        return None

    stops = gtfs_data["stops"]
    routes = gtfs_data["routes"]
    stop_times = gtfs_data["stop_times"]
    trips = gtfs_data["trips"]
    calendar = gtfs_data.get("calendar")
    calendar_dates = gtfs_data.get("calendar_dates")

    metro_routes = routes[routes["route_type"] == 1]
    metro_route_ids = set(metro_routes["route_id"])
    print(f"{len(metro_routes)} lignes de métro identifiées.")

    metro_trips = trips[trips["route_id"].isin(metro_route_ids)]
    metro_trip_ids = set(metro_trips["trip_id"])

    metro_stop_times = stop_times[stop_times["trip_id"].isin(metro_trip_ids)].copy()
    metro_stop_ids = set(metro_stop_times["stop_id"])
    metro_stops = stops[stops["stop_id"].isin(metro_stop_ids)]

    print(f"  {len(metro_stop_times)} passages extraits | {len(metro_stops)} stations")

    return {
        "stops": metro_stops,
        "routes": metro_routes,
        "trips": metro_trips,
        "stop_times": metro_stop_times,
        "calendar": calendar,
        "calendar_dates": calendar_dates,
    }