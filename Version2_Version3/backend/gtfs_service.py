import gc
import json
import os
import tempfile
import zipfile
from datetime import datetime, timezone

import pandas as pd
import requests

from config import CACHE_FALLBACK_MESSAGE, CACHE_META_FILE, DATA_DIR, FILES_TO_LOAD, GTFS_URL, OPTIONAL_FILES_TO_LOAD
from config import ACCEPTED_ROUTE_TYPES, RER_SHORT_NAMES

STOP_TIMES_COLUMNS = {"trip_id", "arrival_time", "departure_time", "stop_id", "stop_sequence"}
DOWNLOAD_CHUNK_BYTES = 1024 * 1024  # 1 MiB
CSV_CHUNK_ROWS = 100_000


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
        key = file_name.replace(".txt", "")
        read_kwargs = {"low_memory": False}
        if key == "stop_times":
            read_kwargs["usecols"] = lambda col: col in STOP_TIMES_COLUMNS
        df = pd.read_csv(csv_path, **read_kwargs)
        dataframes[key] = df
        print(f"    Chargé depuis cache : {file_name} ({len(df)} lignes)")
    return dataframes


def save_to_cache(dataframes: dict):
    print(" Sauvegarde des données dans le cache local...")
    for key, df in dataframes.items():
        csv_path = os.path.join(DATA_DIR, f"{key}.csv")
        df.to_csv(csv_path, index=False)
        print(f"    Sauvegardé : {key}.csv ({len(df)} lignes)")


def _find_zip_member(archive: zipfile.ZipFile, target_filename: str) -> str | None:
    for member_name in archive.namelist():
        if os.path.basename(member_name) == target_filename:
            return member_name
    return None


def _filter_routes_df(routes: pd.DataFrame) -> pd.DataFrame:
    transit_routes = routes[routes["route_type"].isin(ACCEPTED_ROUTE_TYPES)]
    is_train = transit_routes["route_type"].isin({2, 12})
    is_rer = transit_routes["route_short_name"].isin(RER_SHORT_NAMES)
    return transit_routes[~is_train | is_rer]


def _write_chunk_to_csv(df: pd.DataFrame, csv_path: str, wrote_header: bool) -> bool:
    mode = "a" if wrote_header else "w"
    df.to_csv(csv_path, index=False, mode=mode, header=not wrote_header)
    return True


def _stream_gtfs_zip_to_disk() -> str:
    ensure_cache_dir()
    fd, tmp_zip_path = tempfile.mkstemp(dir=DATA_DIR, prefix="gtfs_download_", suffix=".zip")
    try:
        with os.fdopen(fd, "wb") as tmp_file:
            with requests.get(GTFS_URL, stream=True, timeout=120) as response:
                response.raise_for_status()
                for chunk in response.iter_content(chunk_size=DOWNLOAD_CHUNK_BYTES):
                    if chunk:
                        tmp_file.write(chunk)
        return tmp_zip_path
    except Exception:
        if os.path.exists(tmp_zip_path):
            os.unlink(tmp_zip_path)
        raise


def _extract_and_filter_gtfs_zip(zip_path: str) -> None:
    """
    Extrait et filtre les fichiers GTFS directement depuis le zip sur disque,
    fichier par fichier et par chunks, en écrivant les CSV filtrés sur disque
    pour éviter de charger stop_times.txt complet en RAM.
    """
    staged_files: dict[str, str] = {}
    try:
        def stage_path(key: str) -> str:
            path = os.path.join(DATA_DIR, f".{key}.csv.tmp")
            staged_files[key] = path
            return path

        with zipfile.ZipFile(zip_path, "r") as archive:
            print(" Extraction et filtrage en streaming (métro + RER A-E uniquement)...")

            # 1. Routes (petit fichier)
            metro_route_ids: set = set()
            routes_member = _find_zip_member(archive, "routes.txt")
            if routes_member:
                with archive.open(routes_member) as fh:
                    routes_df = pd.read_csv(fh, low_memory=False)
                total_routes = len(routes_df)
                routes_df = _filter_routes_df(routes_df)
                metro_route_ids = set(routes_df["route_id"])
                routes_df.to_csv(stage_path("routes"), index=False)
                print(f"    Routes : {total_routes} -> {len(routes_df)}")
                del routes_df
                gc.collect()

            # 2. Trips (filtré par chunks)
            metro_trip_ids: set = set()
            metro_service_ids: set = set()
            trips_member = _find_zip_member(archive, "trips.txt")
            if trips_member:
                trips_out = stage_path("trips")
                wrote_header = False
                total_trips = 0
                kept_trips = 0
                with archive.open(trips_member) as fh:
                    for chunk in pd.read_csv(fh, chunksize=CSV_CHUNK_ROWS, low_memory=False):
                        total_trips += len(chunk)
                        filtered = chunk[chunk["route_id"].isin(metro_route_ids)] if metro_route_ids else chunk.iloc[0:0]
                        if not filtered.empty or not wrote_header:
                            wrote_header = _write_chunk_to_csv(filtered, trips_out, wrote_header)
                        if not filtered.empty:
                            kept_trips += len(filtered)
                            metro_trip_ids.update(filtered["trip_id"].dropna().unique())
                            if "service_id" in filtered.columns:
                                metro_service_ids.update(filtered["service_id"].dropna().unique())
                        del chunk, filtered
                print(f"    Trips : {total_trips} -> {kept_trips}")
                gc.collect()

            # 3. Stop times (fichier massif — filtré par chunks + colonnes utiles uniquement)
            metro_stop_ids: set = set()
            stop_times_member = _find_zip_member(archive, "stop_times.txt")
            if stop_times_member:
                stop_times_out = stage_path("stop_times")
                wrote_header = False
                total_stop_times = 0
                kept_stop_times = 0
                with archive.open(stop_times_member) as fh:
                    reader = pd.read_csv(
                        fh,
                        chunksize=CSV_CHUNK_ROWS,
                        usecols=lambda col: col in STOP_TIMES_COLUMNS,
                        low_memory=False,
                    )
                    for chunk in reader:
                        total_stop_times += len(chunk)
                        filtered = chunk[chunk["trip_id"].isin(metro_trip_ids)] if metro_trip_ids else chunk.iloc[0:0]
                        if not filtered.empty or not wrote_header:
                            wrote_header = _write_chunk_to_csv(filtered, stop_times_out, wrote_header)
                        if not filtered.empty:
                            kept_stop_times += len(filtered)
                            metro_stop_ids.update(filtered["stop_id"].dropna().unique())
                        del chunk, filtered
                print(f"    Passages : {total_stop_times} -> {kept_stop_times}")
                gc.collect()

            # 4. Stops (quais + stations parentes physiques)
            metro_stops_all_ids: set = set()
            stops_member = _find_zip_member(archive, "stops.txt")
            if stops_member:
                with archive.open(stops_member) as fh:
                    stops_df = pd.read_csv(fh, low_memory=False)
                total_stops = len(stops_df)
                if metro_stop_ids:
                    direct_stops = stops_df[stops_df["stop_id"].isin(metro_stop_ids)]
                    parent_station_ids = set()
                    if "parent_station" in direct_stops.columns:
                        parent_station_ids = set(direct_stops["parent_station"].dropna().unique())
                    stops_df = stops_df[
                        stops_df["stop_id"].isin(metro_stop_ids)
                        | stops_df["stop_id"].isin(parent_station_ids)
                    ]
                    del direct_stops
                metro_stops_all_ids = set(stops_df["stop_id"])
                stops_df.to_csv(stage_path("stops"), index=False)
                print(f"    Arrêts : {total_stops} -> {len(stops_df)}")
                del stops_df
                gc.collect()

            # 5. Transfers (filtré par chunks)
            transfers_member = _find_zip_member(archive, "transfers.txt")
            if transfers_member:
                transfers_out = stage_path("transfers")
                wrote_header = False
                with archive.open(transfers_member) as fh:
                    for chunk in pd.read_csv(fh, chunksize=CSV_CHUNK_ROWS, low_memory=False):
                        if metro_stops_all_ids:
                            filtered = chunk[
                                chunk["from_stop_id"].isin(metro_stops_all_ids)
                                & chunk["to_stop_id"].isin(metro_stops_all_ids)
                            ]
                        else:
                            filtered = chunk
                        if not filtered.empty or not wrote_header:
                            wrote_header = _write_chunk_to_csv(filtered, transfers_out, wrote_header)
                        del chunk, filtered
                gc.collect()

            # 6. Calendar & calendar_dates (optionnels)
            for opt_file in OPTIONAL_FILES_TO_LOAD:
                opt_member = _find_zip_member(archive, opt_file)
                if not opt_member:
                    continue
                opt_key = opt_file.replace(".txt", "")
                opt_out = stage_path(opt_key)
                wrote_header = False
                with archive.open(opt_member) as fh:
                    for chunk in pd.read_csv(fh, chunksize=CSV_CHUNK_ROWS, low_memory=False):
                        if metro_service_ids and "service_id" in chunk.columns:
                            filtered = chunk[chunk["service_id"].isin(metro_service_ids)]
                        else:
                            filtered = chunk
                        if not filtered.empty or not wrote_header:
                            wrote_header = _write_chunk_to_csv(filtered, opt_out, wrote_header)
                        del chunk, filtered
                gc.collect()

        # Remplacement atomique des fichiers de cache une fois tout réussi
        for key, tmp_csv in staged_files.items():
            final_csv = os.path.join(DATA_DIR, f"{key}.csv")
            os.replace(tmp_csv, final_csv)
        staged_files.clear()
    finally:
        for tmp_csv in staged_files.values():
            if os.path.exists(tmp_csv):
                os.unlink(tmp_csv)


def download_gtfs() -> dict | None:
    print(" Téléchargement en streaming du fichier GTFS statique (~100Mo+)...")
    tmp_zip_path = None
    try:
        tmp_zip_path = _stream_gtfs_zip_to_disk()
        _extract_and_filter_gtfs_zip(tmp_zip_path)
    except Exception as exc:
        print(f" Erreur lors du téléchargement du GTFS : {exc}")
        return None
    finally:
        if tmp_zip_path and os.path.exists(tmp_zip_path):
            os.unlink(tmp_zip_path)

    return load_from_cache()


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

    # Les données téléchargées sont déjà filtrées et écrites dans le cache sur disque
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

    metro_routes = _filter_routes_df(routes)
    metro_route_ids = set(metro_routes["route_id"])
    print(f"{len(metro_routes)} lignes identifiées (métro + RER A-E).")

    trip_mask = trips["route_id"].isin(metro_route_ids)
    metro_trips = trips if trip_mask.all() else trips[trip_mask]
    metro_trip_ids = set(metro_trips["trip_id"])

    st_mask = stop_times["trip_id"].isin(metro_trip_ids)
    metro_stop_times = stop_times if st_mask.all() else stop_times[st_mask].copy()
    metro_stop_ids = set(metro_stop_times["stop_id"])
    stop_mask = stops["stop_id"].isin(metro_stop_ids)
    metro_stops = stops if stop_mask.all() else stops[stop_mask]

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