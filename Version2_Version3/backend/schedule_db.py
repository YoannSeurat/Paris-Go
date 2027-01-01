"""
schedule_db.py — Index horaire GTFS stocké dans SQLite (faible empreinte RAM).

Remplace les énormes dictionnaires Python en mémoire (_segment_schedule_index,
_trip_stops_index) et permet de libérer les DataFrames pandas (stop_times, trips)
après le démarrage.

Supporte deux modes :
  - Disque (production) : data/schedule.db, réutilisé entre démarrages si
    gtfs_last_modified n'a pas changé.
  - Mémoire (:memory:, tests unitaires) : construit automatiquement quand
    graph_data contient des DataFrames synthétiques sans cache disque.
"""

from __future__ import annotations

import gc
import json
import os
import sqlite3
import threading
from datetime import datetime, timezone
from typing import Iterable

from config import DATA_DIR, SCHEDULE_DB, SCHEDULE_DB_META

_BUILD_LOCK = threading.Lock()
_CONN_LOCK = threading.Lock()
_THREAD_LOCAL = threading.local()
_CONNS_BY_PATH: dict[str, set[sqlite3.Connection]] = {}
_THREAD_CONN_MAPS: dict[int, dict[str, sqlite3.Connection]] = {}
_BATCH_SIZE = 50_000


def parse_gtfs_time_to_seconds(value: object) -> int | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text == "nan":
        return None
    parts = text.split(":")
    if len(parts) != 3:
        return None
    try:
        hours, minutes, seconds = int(parts[0]), int(parts[1]), int(parts[2])
    except ValueError:
        return None
    return hours * 3600 + minutes * 60 + seconds


def is_schedule_db_valid(
    gtfs_last_modified: str | None,
    db_path: str | None = None,
    meta_path: str | None = None,
) -> bool:
    target_db = db_path or SCHEDULE_DB
    target_meta = meta_path or (
        os.path.join(os.path.dirname(target_db), "schedule_db_meta.json")
        if db_path
        else SCHEDULE_DB_META
    )
    if not os.path.exists(target_db) or not os.path.exists(target_meta):
        return False
    try:
        with open(target_meta, "r", encoding="utf-8") as fh:
            meta = json.load(fh)
    except Exception:
        return False
    if gtfs_last_modified is None:
        return True
    return meta.get("gtfs_last_modified") == gtfs_last_modified


def _save_schedule_db_meta(
    gtfs_last_modified: str | None,
    meta_path: str | None = None,
) -> None:
    target_meta = meta_path or SCHEDULE_DB_META
    os.makedirs(os.path.dirname(target_meta) or DATA_DIR, exist_ok=True)
    meta = {
        "gtfs_last_modified": gtfs_last_modified,
        "built_at": datetime.now(timezone.utc).isoformat(),
    }
    tmp_meta = f"{target_meta}.tmp"
    with open(tmp_meta, "w", encoding="utf-8") as fh:
        json.dump(meta, fh, indent=2)
    os.replace(tmp_meta, target_meta)


def close_connections_for_path(db_path: str | None) -> int:
    """
    Ferme toutes les connexions SQLite en lecture ouvertes (tous threads confondus)
    pour un fichier schedule.db donné. À appeler uniquement une fois que plus aucune
    requête active ne référence cette version.
    """
    if not db_path:
        return 0

    with _CONN_LOCK:
        conns_to_close = list(_CONNS_BY_PATH.pop(db_path, set()))
        for thread_map in _THREAD_CONN_MAPS.values():
            removed = thread_map.pop(db_path, None)
            if removed is not None and removed not in conns_to_close:
                conns_to_close.append(removed)

    closed = 0
    for conn in conns_to_close:
        try:
            conn.close()
            closed += 1
        except Exception:
            pass
    return closed


def _close_thread_local_connection(db_path: str) -> None:
    close_connections_for_path(db_path)


def validate_schedule_db(db_path: str) -> dict[str, int]:
    """
    Vérifie l'intégrité, le schéma et le contenu minimal d'un fichier schedule.db
    avant de l'activer. Ferme systématiquement la connexion temporaire utilisée.
    """
    if not db_path or not os.path.exists(db_path):
        raise ValueError(f"Base horaire SQLite introuvable : {db_path}")
    if os.path.getsize(db_path) <= 0:
        raise ValueError(f"Base horaire SQLite vide : {db_path}")

    conn = sqlite3.connect(db_path, check_same_thread=False)
    try:
        conn.execute("PRAGMA query_only = ON")
        quick_check = conn.execute("PRAGMA quick_check").fetchone()
        if not quick_check or str(quick_check[0]).lower() != "ok":
            raise ValueError(f"Échec PRAGMA quick_check sur {db_path} : {quick_check}")

        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        missing_tables = {"segments", "trip_stops"} - tables
        if missing_tables:
            raise ValueError(
                f"Tables SQLite manquantes dans {db_path} : {', '.join(sorted(missing_tables))}"
            )

        seg_row = conn.execute("SELECT COUNT(*) FROM segments").fetchone()
        segment_count = int(seg_row[0]) if seg_row else 0
        if segment_count <= 0:
            raise ValueError(f"Aucun passage horaire dans {db_path}")

        svc_row = conn.execute("SELECT COUNT(DISTINCT service_id) FROM segments").fetchone()
        service_count = int(svc_row[0]) if svc_row else 0
        if service_count <= 0:
            raise ValueError(f"Aucun service_id dans {db_path}")

        return {
            "segment_count": segment_count,
            "service_count": service_count,
        }
    finally:
        conn.close()


def _get_read_connection(graph_data: dict) -> tuple[sqlite3.Connection, threading.Lock | None]:
    mem_conn = graph_data.get("_schedule_db_conn")
    if mem_conn is not None:
        return mem_conn, graph_data.get("_schedule_db_lock")

    db_path = graph_data.get("_schedule_db_path")
    if not db_path:
        raise RuntimeError("Schedule DB non initialisée")

    conns: dict[str, sqlite3.Connection] | None = getattr(_THREAD_LOCAL, "conns", None)
    if conns is None:
        conns = {}
        _THREAD_LOCAL.conns = conns
        with _CONN_LOCK:
            _THREAD_CONN_MAPS[threading.get_ident()] = conns

    conn = conns.get(db_path)
    if conn is None:
        conn = sqlite3.connect(db_path, check_same_thread=False)
        conn.execute("PRAGMA query_only = ON")
        conn.execute("PRAGMA cache_size = -2000")  # ~2 MiB max par connexion
        conn.execute("PRAGMA temp_store = FILE")
        with _CONN_LOCK:
            conns[db_path] = conn
            _CONNS_BY_PATH.setdefault(db_path, set()).add(conn)

    return conn, None


def _iter_trips_rows(trips_df) -> Iterable[tuple[str, str, str, int, str]]:
    has_direction = "direction_id" in trips_df.columns
    has_headsign = "trip_headsign" in trips_df.columns
    cols = ["trip_id", "route_id", "service_id"]
    if has_direction:
        cols.append("direction_id")
    if has_headsign:
        cols.append("trip_headsign")

    for row in trips_df[cols].itertuples(index=False, name=None):
        trip_id = row[0]
        route_id = row[1]
        service_id = row[2]
        if trip_id is None or route_id is None or service_id is None:
            continue
        trip_s = str(trip_id)
        route_s = str(route_id)
        service_s = str(service_id)
        if trip_s == "nan" or route_s == "nan" or service_s == "nan":
            continue

        idx = 3
        direction_id = 0
        if has_direction:
            raw_dir = row[idx]
            idx += 1
            if raw_dir is not None and raw_dir == raw_dir:  # not NaN
                try:
                    direction_id = int(raw_dir)
                except (TypeError, ValueError):
                    direction_id = 0

        headsign = ""
        if has_headsign:
            raw_hs = row[idx]
            if raw_hs is not None and raw_hs == raw_hs:
                headsign = str(raw_hs)

        yield (trip_s, route_s, service_s, direction_id, headsign)


def _iter_stop_times_rows(stop_times_df) -> Iterable[tuple[str, str, int, int | None, int | None]]:
    for trip_id, stop_id, stop_seq, arr_t, dep_t in stop_times_df[
        ["trip_id", "stop_id", "stop_sequence", "arrival_time", "departure_time"]
    ].itertuples(index=False, name=None):
        if trip_id is None or stop_id is None or stop_seq is None:
            continue
        try:
            seq = int(stop_seq)
        except (TypeError, ValueError):
            continue
        arr_sec = parse_gtfs_time_to_seconds(arr_t)
        dep_sec = parse_gtfs_time_to_seconds(dep_t)
        yield (str(trip_id), str(stop_id), seq, arr_sec, dep_sec)


def _populate_connection(conn: sqlite3.Connection, trips_df, stop_times_df) -> int:
    conn.execute("PRAGMA synchronous = OFF")
    conn.execute("PRAGMA journal_mode = OFF")
    conn.execute("PRAGMA temp_store = FILE")
    conn.execute("PRAGMA cache_size = -4000")  # ~4 MiB max pendant construction

    conn.executescript(
        """
        CREATE TABLE segments (
            from_stop_id TEXT NOT NULL,
            to_stop_id TEXT NOT NULL,
            route_id TEXT NOT NULL,
            direction_id INTEGER NOT NULL,
            service_id TEXT NOT NULL,
            trip_id TEXT NOT NULL,
            trip_headsign TEXT NOT NULL,
            departure_seconds INTEGER NOT NULL,
            arrival_seconds INTEGER NOT NULL
        );

        CREATE TABLE trip_stops (
            trip_id TEXT NOT NULL,
            stop_id TEXT NOT NULL,
            PRIMARY KEY (trip_id, stop_id)
        ) WITHOUT ROWID;

        CREATE TEMP TABLE trips_meta (
            trip_id TEXT PRIMARY KEY,
            route_id TEXT NOT NULL,
            service_id TEXT NOT NULL,
            direction_id INTEGER NOT NULL,
            trip_headsign TEXT NOT NULL
        );

        CREATE TEMP TABLE raw_stop_times (
            trip_id TEXT NOT NULL,
            stop_id TEXT NOT NULL,
            stop_sequence INTEGER NOT NULL,
            arr_sec INTEGER,
            dep_sec INTEGER
        );
        """
    )

    batch = []
    for item in _iter_trips_rows(trips_df):
        batch.append(item)
        if len(batch) >= _BATCH_SIZE:
            conn.executemany(
                "INSERT OR REPLACE INTO trips_meta VALUES (?, ?, ?, ?, ?)",
                batch,
            )
            batch.clear()
    if batch:
        conn.executemany(
            "INSERT OR REPLACE INTO trips_meta VALUES (?, ?, ?, ?, ?)",
            batch,
        )
        batch.clear()
    conn.commit()

    for item in _iter_stop_times_rows(stop_times_df):
        batch.append(item)
        if len(batch) >= _BATCH_SIZE:
            conn.executemany(
                "INSERT INTO raw_stop_times VALUES (?, ?, ?, ?, ?)",
                batch,
            )
            batch.clear()
    if batch:
        conn.executemany(
            "INSERT INTO raw_stop_times VALUES (?, ?, ?, ?, ?)",
            batch,
        )
        batch.clear()
    conn.commit()

    conn.execute(
        """
        INSERT OR IGNORE INTO trip_stops (trip_id, stop_id)
        SELECT DISTINCT trip_id, stop_id FROM raw_stop_times
        """
    )
    conn.commit()

    conn.execute(
        """
        INSERT INTO segments (
            from_stop_id,
            to_stop_id,
            route_id,
            direction_id,
            service_id,
            trip_id,
            trip_headsign,
            departure_seconds,
            arrival_seconds
        )
        SELECT
            stop_id,
            next_stop_id,
            route_id,
            direction_id,
            service_id,
            trip_id,
            trip_headsign,
            dep_sec,
            next_arr_sec
        FROM (
            SELECT
                r.trip_id,
                r.stop_id,
                LEAD(r.stop_id) OVER (PARTITION BY r.trip_id ORDER BY r.stop_sequence) AS next_stop_id,
                r.dep_sec,
                LEAD(r.arr_sec) OVER (PARTITION BY r.trip_id ORDER BY r.stop_sequence) AS next_arr_sec,
                t.route_id,
                t.service_id,
                t.direction_id,
                t.trip_headsign
            FROM raw_stop_times r
            JOIN trips_meta t ON t.trip_id = r.trip_id
        )
        WHERE next_stop_id IS NOT NULL
          AND dep_sec IS NOT NULL
          AND next_arr_sec IS NOT NULL
        """
    )
    conn.commit()

    conn.execute("DROP TABLE temp.raw_stop_times")
    conn.execute("DROP TABLE temp.trips_meta")

    conn.execute(
        "CREATE INDEX idx_segments_lookup ON segments (from_stop_id, to_stop_id, route_id, departure_seconds)"
    )
    conn.execute(
        "CREATE INDEX idx_segments_stop_route ON segments (from_stop_id, route_id, departure_seconds)"
    )
    conn.commit()

    row = conn.execute("SELECT COUNT(*) FROM segments").fetchone()
    return int(row[0]) if row else 0


def build_disk_schedule_db(
    graph_data: dict,
    gtfs_last_modified: str | None = None,
    db_path: str | None = None,
    meta_path: str | None = None,
) -> str:
    """
    Construit (ou réutilise) une base horaire SQLite sur disque et enregistre
    _schedule_db_path dans graph_data.

    Si db_path n'est pas fourni et que graph_data["_schedule_db_path"] pointe
    déjà vers un fichier existant (cas d'une version pré-construite versionnée),
    ce chemin versionné est conservé sans revenir au chemin fixe data/schedule.db.
    """
    with _BUILD_LOCK:
        existing_path = graph_data.get("_schedule_db_path")
        if db_path is None and existing_path and os.path.exists(existing_path):
            graph_data.setdefault("_all_service_ids", load_all_service_ids(graph_data))
            return existing_path

        target_db = db_path or SCHEDULE_DB
        target_meta = meta_path or (
            os.path.join(os.path.dirname(target_db), "schedule_db_meta.json")
            if db_path
            else SCHEDULE_DB_META
        )

        if is_schedule_db_valid(gtfs_last_modified, db_path=target_db, meta_path=target_meta):
            graph_data["_schedule_db_path"] = target_db
            graph_data.setdefault("_all_service_ids", load_all_service_ids(graph_data))
            return target_db

        trips_df = graph_data.get("trips")
        stop_times_df = graph_data.get("stop_times")
        if trips_df is None or stop_times_df is None or trips_df.empty or stop_times_df.empty:
            return ""

        target_dir = os.path.dirname(target_db) or DATA_DIR
        os.makedirs(target_dir, exist_ok=True)
        tmp_db = os.path.join(target_dir, f".{os.path.basename(target_db)}.tmp")
        if os.path.exists(tmp_db):
            os.unlink(tmp_db)

        conn = sqlite3.connect(tmp_db)
        try:
            count = _populate_connection(conn, trips_df, stop_times_df)
        except Exception:
            conn.close()
            if os.path.exists(tmp_db):
                os.unlink(tmp_db)
            raise
        conn.close()

        close_connections_for_path(target_db)
        os.replace(tmp_db, target_db)
        _save_schedule_db_meta(gtfs_last_modified, meta_path=target_meta)
        graph_data["_schedule_db_path"] = target_db
        graph_data["_all_service_ids"] = load_all_service_ids(graph_data)
        print(f"[SCHEDULE DB] Index SQLite écrit sur disque ({count} passages) -> {target_db}")
        gc.collect()
        return target_db


def ensure_schedule_db(graph_data: dict) -> bool:
    """
    Garantit qu'une base SQLite (disque ou :memory:) est prête pour graph_data.
    Retourne False si aucune donnée horaire n'est disponible.
    """
    if graph_data.get("_schedule_db_path") or graph_data.get("_schedule_db_conn") is not None:
        return True

    with _BUILD_LOCK:
        if graph_data.get("_schedule_db_path") or graph_data.get("_schedule_db_conn") is not None:
            return True

        trips_df = graph_data.get("trips")
        stop_times_df = graph_data.get("stop_times")
        if trips_df is None or stop_times_df is None or trips_df.empty or stop_times_df.empty:
            return False

        conn = sqlite3.connect(":memory:", check_same_thread=False)
        _populate_connection(conn, trips_df, stop_times_df)
        graph_data["_schedule_db_conn"] = conn
        graph_data["_schedule_db_lock"] = threading.Lock()
        graph_data.setdefault(
            "_all_service_ids",
            set(trips_df["service_id"].dropna().astype(str).unique())
            if "service_id" in trips_df.columns
            else set(),
        )
        return True


def load_all_service_ids(graph_data: dict) -> set[str]:
    if not ensure_schedule_db(graph_data):
        return set()
    conn, lock = _get_read_connection(graph_data)
    if lock is not None:
        with lock:
            rows = conn.execute("SELECT DISTINCT service_id FROM segments").fetchall()
    else:
        rows = conn.execute("SELECT DISTINCT service_id FROM segments").fetchall()
    return {r[0] for r in rows}


def count_segments(graph_data: dict) -> int:
    if not ensure_schedule_db(graph_data):
        return 0
    conn, lock = _get_read_connection(graph_data)
    if lock is not None:
        with lock:
            row = conn.execute("SELECT COUNT(*) FROM segments").fetchone()
    else:
        row = conn.execute("SELECT COUNT(*) FROM segments").fetchone()
    return int(row[0]) if row else 0


def query_segment_candidates(
    graph_data: dict,
    from_stop_id: str,
    to_stop_id: str,
    route_id: str,
    min_departure_seconds: int,
    direction_id: int | None = None,
    via_stop_id: str | None = None,
    active_service_ids: set[str] | None = None,
    limit: int = 1,
) -> list[dict]:
    """
    Retourne jusqu'à `limit` passages triés par (departure_seconds, arrival_seconds, trip_id)
    pour le segment (from_stop_id, to_stop_id, route_id) à partir de min_departure_seconds.
    """
    if not ensure_schedule_db(graph_data):
        return []

    sql = [
        "SELECT s.trip_id, s.service_id, s.direction_id, s.trip_headsign, "
        "s.departure_seconds, s.arrival_seconds "
        "FROM segments s "
        "WHERE s.from_stop_id = ? AND s.to_stop_id = ? AND s.route_id = ? "
        "AND s.departure_seconds >= ?"
    ]
    params: list = [str(from_stop_id), str(to_stop_id), str(route_id), int(min_departure_seconds)]

    if direction_id is not None:
        sql.append("AND s.direction_id = ?")
        params.append(int(direction_id))

    if via_stop_id is not None:
        sql.append(
            "AND EXISTS (SELECT 1 FROM trip_stops ts WHERE ts.trip_id = s.trip_id AND ts.stop_id = ?)"
        )
        params.append(str(via_stop_id))

    if active_service_ids:
        placeholders = ",".join("?" for _ in active_service_ids)
        sql.append(f"AND s.service_id IN ({placeholders})")
        params.extend(active_service_ids)

    sql.append("ORDER BY s.departure_seconds, s.arrival_seconds, s.trip_id")
    sql.append("LIMIT ?")
    params.append(int(limit))

    query = " ".join(sql)
    conn, lock = _get_read_connection(graph_data)
    if lock is not None:
        with lock:
            rows = conn.execute(query, params).fetchall()
    else:
        rows = conn.execute(query, params).fetchall()

    return [
        {
            "trip_id": r[0],
            "service_id": r[1],
            "direction_id": r[2],
            "trip_headsign": r[3],
            "departure_seconds": r[4],
            "arrival_seconds": r[5],
            "travel_seconds": r[5] - r[4],
        }
        for r in rows
    ]


def query_stop_departures(
    graph_data: dict,
    stop_id: str,
    route_id: str,
    min_departure_seconds: int,
    active_service_ids: set[str] | None = None,
    limit: int = 5,
) -> list[dict]:
    """
    Retourne les prochains départs d'une ligne à un arrêt donné (utilisé par gtfs_fallback).
    """
    if not ensure_schedule_db(graph_data):
        return []

    sql = [
        "SELECT trip_headsign, departure_seconds "
        "FROM segments "
        "WHERE from_stop_id = ? AND route_id = ? AND departure_seconds >= ?"
    ]
    params: list = [str(stop_id), str(route_id), int(min_departure_seconds)]

    if active_service_ids:
        placeholders = ",".join("?" for _ in active_service_ids)
        sql.append(f"AND service_id IN ({placeholders})")
        params.extend(active_service_ids)

    sql.append("ORDER BY departure_seconds LIMIT ?")
    params.append(int(limit))

    query = " ".join(sql)
    conn, lock = _get_read_connection(graph_data)
    if lock is not None:
        with lock:
            rows = conn.execute(query, params).fetchall()
    else:
        rows = conn.execute(query, params).fetchall()

    return [
        {"trip_headsign": r[0], "departure_seconds": r[1]}
        for r in rows
    ]


def release_heavy_graph_data(graph_data: dict) -> None:
    """
    Libère les DataFrames pandas volumineux (stop_times, trips, transfers)
    une fois le graphe et l'index SQLite construits.
    """
    if not graph_data:
        return

    if "_all_service_ids" not in graph_data:
        trips_df = graph_data.get("trips")
        if trips_df is not None and not trips_df.empty and "service_id" in trips_df.columns:
            graph_data["_all_service_ids"] = set(trips_df["service_id"].dropna().astype(str).unique())
        elif graph_data.get("_schedule_db_path"):
            graph_data["_all_service_ids"] = load_all_service_ids(graph_data)

    freed = []
    for key in ("stop_times", "trips", "transfers", "_segment_schedule_index", "_trip_stops_index"):
        if key in graph_data and graph_data[key] is not None:
            graph_data[key] = None
            freed.append(key)

    if freed:
        gc.collect()
        print(f"[MEMORY] DataFrames libérés de la RAM : {', '.join(freed)}")
