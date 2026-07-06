import io
import json
import os
import zipfile
from datetime import datetime, timedelta, timezone

import pandas as pd
import requests

from config import CACHE_FALLBACK_MESSAGE, CACHE_META_FILE, DATA_DIR, FILES_TO_LOAD, GTFS_URL, OPTIONAL_FILES_TO_LOAD
from config import ACCEPTED_ROUTE_TYPES, RER_SHORT_NAMES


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


def clean_gtfs_data(dataframes: dict) -> dict:
    print(" Nettoyage des données GTFS — métro + RER A-E uniquement (Transilien & TER exclus)...")
    cleaned = {}

    # 1. Routes : métro (type 1) + RER A–E uniquement (type 2/12 avec short_name dans RER_SHORT_NAMES)
    if "routes" in dataframes:
        routes = dataframes["routes"]
        transit_routes = routes[routes["route_type"].isin(ACCEPTED_ROUTE_TYPES)]
        # Parmi les trains (type 2/12), exclure Transilien et TER : garder seulement RER A–E
        is_train = transit_routes["route_type"].isin({2, 12})
        is_rer   = transit_routes["route_short_name"].isin(RER_SHORT_NAMES)
        transit_routes = transit_routes[~is_train | is_rer]
        cleaned["routes"] = transit_routes
        metro_route_ids = set(transit_routes["route_id"])
    else:
        metro_route_ids = set()
        
    # 2. Trips correspondants
    if "trips" in dataframes and metro_route_ids:
        trips = dataframes["trips"]
        metro_trips = trips[trips["route_id"].isin(metro_route_ids)]
        cleaned["trips"] = metro_trips
        metro_trip_ids = set(metro_trips["trip_id"])
        metro_service_ids = set(metro_trips["service_id"])
    else:
        metro_trip_ids = set()
        metro_service_ids = set()
        
    # 3. Stop times correspondants
    if "stop_times" in dataframes and metro_trip_ids:
        stop_times = dataframes["stop_times"]
        metro_stop_times = stop_times[stop_times["trip_id"].isin(metro_trip_ids)]
        cleaned["stop_times"] = metro_stop_times
        metro_stop_ids = set(metro_stop_times["stop_id"])
    else:
        metro_stop_ids = set()
        
    # 4. Stops correspondants (quais/plateformes + stations parentes physiques)
    if "stops" in dataframes:
        stops = dataframes["stops"]
        if metro_stop_ids:
            direct_stops = stops[stops["stop_id"].isin(metro_stop_ids)]
            parent_station_ids = set()
            if "parent_station" in direct_stops.columns:
                parent_station_ids = set(direct_stops["parent_station"].dropna().unique())
            metro_stops = stops[stops["stop_id"].isin(metro_stop_ids) | stops["stop_id"].isin(parent_station_ids)]
        else:
            metro_stops = stops
        cleaned["stops"] = metro_stops
        metro_stops_all_ids = set(metro_stops["stop_id"])
    else:
        metro_stops_all_ids = set()
        
    # 5. Transfers optionnels
    if "transfers" in dataframes and metro_stops_all_ids:
        transfers = dataframes["transfers"]
        cleaned["transfers"] = transfers[
            transfers["from_stop_id"].isin(metro_stops_all_ids) &
            transfers["to_stop_id"].isin(metro_stops_all_ids)
        ]
        
    # 6. Calendar & calendar_dates optionnels
    if "calendar" in dataframes and metro_service_ids:
        calendar = dataframes["calendar"]
        cleaned["calendar"] = calendar[calendar["service_id"].isin(metro_service_ids)]
        
    if "calendar_dates" in dataframes and metro_service_ids:
        calendar_dates = dataframes["calendar_dates"]
        cleaned["calendar_dates"] = calendar_dates[calendar_dates["service_id"].isin(metro_service_ids)]
        
    # Copier les autres dataframes non gérés sans modification
    for key, df in dataframes.items():
        if key not in cleaned:
            cleaned[key] = df
            
    # Affichage des statistiques de filtrage
    if "routes" in dataframes and "routes" in cleaned:
        print(f"    Routes : {len(dataframes['routes'])} -> {len(cleaned['routes'])}")
    if "trips" in dataframes and "trips" in cleaned:
        print(f"    Trips : {len(dataframes['trips'])} -> {len(cleaned['trips'])}")
    if "stop_times" in dataframes and "stop_times" in cleaned:
        print(f"    Passages : {len(dataframes['stop_times'])} -> {len(cleaned['stop_times'])}")
    if "stops" in dataframes and "stops" in cleaned:
        print(f"    Arrêts : {len(dataframes['stops'])} -> {len(cleaned['stops'])}")
        
    return cleaned


def _cache_needs_cleaning(dataframes: dict) -> bool:
    if "routes" not in dataframes:
        return False
    routes_df = dataframes["routes"]
    # Vérifie s'il y a des route_type en dehors de ACCEPTED_ROUTE_TYPES
    bad_types = ~routes_df["route_type"].isin(ACCEPTED_ROUTE_TYPES)
    # Ou s'il y a des trains (2, 12) qui ne sont pas des RER A-E
    is_train = routes_df["route_type"].isin({2, 12})
    bad_rer = is_train & ~routes_df["route_short_name"].isin(RER_SHORT_NAMES)
    return bool(bad_types.any() or bad_rer.any())


def fetch_static_gtfs() -> tuple[dict | None, str | None]:
    ensure_cache_dir()
    remote_last_modified = get_remote_last_modified()

    if cache_is_valid(remote_last_modified):
        dataframes = load_from_cache()
        # Si le cache contient d'autres modes de transport, on le nettoie et le sauvegarde
        if _cache_needs_cleaning(dataframes):
            print(" Cache détecté comme non filtré. Nettoyage initial du cache...")
            dataframes = clean_gtfs_data(dataframes)
            save_to_cache(dataframes)
        return dataframes, remote_last_modified

    dataframes = download_gtfs()
    if dataframes is None:
        meta = load_cache_meta()
        if meta:
            print(CACHE_FALLBACK_MESSAGE)
            dataframes = load_from_cache()
            if _cache_needs_cleaning(dataframes):
                print(" Cache détecté comme non filtré. Nettoyage initial du cache...")
                dataframes = clean_gtfs_data(dataframes)
                save_to_cache(dataframes)
            return dataframes, meta.get("gtfs_last_modified")
        return None, None

    # Nettoyage des données nouvellement téléchargées avant de les mettre en cache
    dataframes = clean_gtfs_data(dataframes)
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

    metro_routes = routes[routes["route_type"].isin(ACCEPTED_ROUTE_TYPES)]
    # Parmi les trains (type 2/12), garder uniquement les RER A–E
    is_train = metro_routes["route_type"].isin({2, 12})
    is_rer   = metro_routes["route_short_name"].isin(RER_SHORT_NAMES)
    metro_routes = metro_routes[~is_train | is_rer]
    metro_route_ids = set(metro_routes["route_id"])
    print(f"{len(metro_routes)} lignes identifiées (métro + RER A-E).")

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
        "transfers": gtfs_data.get("transfers"),
    }