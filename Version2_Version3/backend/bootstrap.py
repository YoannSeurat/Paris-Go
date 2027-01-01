from __future__ import annotations

from datetime import datetime, timezone
import gc
import hashlib
import json
import os
import pickle
import shutil
import tarfile
import tempfile
from urllib.parse import unquote, urlparse
import uuid

import networkx as nx
import pandas as pd
import requests

import config
from dataset_manager import DatasetSnapshot
from graph_builder import get_or_build_graph
from gtfs_service import (
    ensure_cache_dir,
    fetch_static_gtfs,
    get_remote_last_modified,
    process_graph_data,
)
from schedule_db import (
    build_disk_schedule_db,
    close_connections_for_path,
    load_all_service_ids,
    release_heavy_graph_data,
    validate_schedule_db,
)

_LIGHTWEIGHT_TABLES = ("routes", "stops", "calendar", "calendar_dates")
_REQUIRED_NODE_ATTRS = ("station_name", "stop_id", "route_id", "line_name")
_USER_AGENT = "Paris-Go-Backend"


def is_prebuilt_enabled(url: str | None = None) -> bool:
    target = config.PREBUILT_DATA_URL if url is None else url
    return target.strip().lower() not in ("", "0", "false", "none", "disabled")


def _safe_int(value: object) -> int | None:
    if value is None:
        return None
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def generate_version_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"v_{stamp}_{uuid.uuid4().hex[:8]}"


def _prebuilt_files_present_in(directory: str) -> bool:
    if not directory or not os.path.isdir(directory):
        return False
    return all(
        os.path.exists(os.path.join(directory, filename))
        for filename in config.PREBUILT_REQUIRED_FILES
    )


def _prebuilt_files_present() -> bool:
    active = _read_active_version_pointer()
    if active is not None:
        return True
    return _prebuilt_files_present_in(config.DATA_DIR)


def _read_json_file(path: str) -> dict | None:
    if not path or not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _write_json_atomic(path: str, payload: dict) -> None:
    os.makedirs(os.path.dirname(path) or config.DATA_DIR, exist_ok=True)
    tmp_path = f"{path}.{uuid.uuid4().hex[:8]}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2)
    os.replace(tmp_path, path)


def _read_bundle_meta(directory: str) -> dict | None:
    return _read_json_file(os.path.join(directory, config.BUNDLE_META_FILENAME))


def _write_bundle_meta(directory: str, meta: dict) -> None:
    _write_json_atomic(os.path.join(directory, config.BUNDLE_META_FILENAME), meta)


def _read_active_version_pointer() -> tuple[str, str, bool] | None:
    """
    Retourne (version_id, directory, cleanup_on_retire) pour la version active
    persistée sur disque, ou retombe sur les fichiers legacy dans DATA_DIR.
    """
    pointer = _read_json_file(config.ACTIVE_VERSION_FILE)
    if pointer:
        version = pointer.get("version")
        data_dir = pointer.get("data_dir")
        if version and data_dir and _prebuilt_files_present_in(data_dir):
            return str(version), str(data_dir), True

    if _prebuilt_files_present_in(config.DATA_DIR):
        return "legacy", config.DATA_DIR, False

    return None


def _write_active_version_pointer(version: str, data_dir: str) -> None:
    _write_json_atomic(
        config.ACTIVE_VERSION_FILE,
        {
            "version": version,
            "data_dir": os.path.abspath(data_dir),
            "updated_at": _utc_now_iso(),
        },
    )


def cleanup_orphaned_versions(active_data_dir: str | None) -> int:
    """
    Supprime les répertoires temporaires (.staging_*) et anciennes versions
    orphelines dans VERSIONS_DIR après un redémarrage ou un crash précédent.
    """
    if not os.path.isdir(config.VERSIONS_DIR):
        return 0

    abs_versions_root = os.path.abspath(config.VERSIONS_DIR)
    abs_active = os.path.abspath(active_data_dir) if active_data_dir else None
    removed = 0

    for entry in os.listdir(abs_versions_root):
        entry_path = os.path.join(abs_versions_root, entry)
        abs_entry = os.path.abspath(entry_path)
        if abs_active and abs_entry == abs_active:
            continue
        try:
            if os.path.isdir(abs_entry):
                shutil.rmtree(abs_entry)
                removed += 1
            elif os.path.isfile(abs_entry):
                os.unlink(abs_entry)
                removed += 1
        except Exception as exc:
            print(f"[REFRESH] Impossible de nettoyer l'entrée orpheline {abs_entry} : {exc}", flush=True)

    return removed


# ---------------------------------------------------------------------------
# Vérification distante (GitHub Releases API + fallback HTTP HEAD)
# ---------------------------------------------------------------------------

def _parse_github_release_url(url: str) -> dict | None:
    """
    Reconnaît les deux formats d'URL GitHub Releases :
      - https://github.com/{owner}/{repo}/releases/download/{tag}/{asset}
      - https://github.com/{owner}/{repo}/releases/latest/download/{asset}
    """
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https"):
        return None
    if parsed.netloc.lower() not in ("github.com", "www.github.com"):
        return None

    parts = [p for p in parsed.path.split("/") if p]
    if len(parts) == 6 and parts[2] == "releases" and parts[3] == "download":
        return {
            "owner": unquote(parts[0]),
            "repo": unquote(parts[1]),
            "tag": unquote(parts[4]),
            "asset_name": unquote(parts[5]),
            "is_latest": False,
        }
    if len(parts) == 6 and parts[2] == "releases" and parts[3] == "latest" and parts[4] == "download":
        return {
            "owner": unquote(parts[0]),
            "repo": unquote(parts[1]),
            "tag": None,
            "asset_name": unquote(parts[5]),
            "is_latest": True,
        }
    return None


def _check_github_release_api(gh_info: dict, url: str, timeout: int) -> dict | None:
    owner = gh_info["owner"]
    repo = gh_info["repo"]
    asset_name = gh_info["asset_name"]

    if gh_info["is_latest"]:
        api_url = f"https://api.github.com/repos/{owner}/{repo}/releases/latest"
    else:
        api_url = f"https://api.github.com/repos/{owner}/{repo}/releases/tags/{gh_info['tag']}"

    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": _USER_AGENT,
    }
    if config.GITHUB_TOKEN:
        headers["Authorization"] = f"Bearer {config.GITHUB_TOKEN}"

    response = requests.get(api_url, headers=headers, timeout=timeout)
    if response.status_code != 200:
        print(
            f"[PREBUILT] API GitHub Releases a répondu {response.status_code} ({api_url}) — repli HTTP HEAD.",
            flush=True,
        )
        return None

    payload = response.json()
    assets = payload.get("assets") or []
    matched_asset = next((a for a in assets if a.get("name") == asset_name), None)
    if matched_asset is None:
        print(
            f"[PREBUILT] Asset '{asset_name}' introuvable dans la release GitHub ({api_url}).",
            flush=True,
        )
        return None

    return {
        "check_method": "github_api",
        "url": url,
        "download_url": matched_asset.get("browser_download_url") or url,
        "tag_name": payload.get("tag_name"),
        "release_id": payload.get("id"),
        "asset_id": matched_asset.get("id"),
        "asset_name": matched_asset.get("name"),
        "asset_updated_at": matched_asset.get("updated_at"),
        "asset_digest": matched_asset.get("digest"),
        "content_length": _safe_int(matched_asset.get("size")),
    }


def _check_http_head(url: str, timeout: int) -> dict | None:
    response = requests.head(
        url,
        timeout=timeout,
        allow_redirects=True,
        headers={"User-Agent": _USER_AGENT},
    )
    response.raise_for_status()
    return {
        "check_method": "http_head",
        "url": url,
        "download_url": url,
        "etag": response.headers.get("ETag"),
        "last_modified": response.headers.get("Last-Modified"),
        "content_length": _safe_int(response.headers.get("Content-Length")),
        "resolved_url": response.url,
    }


def check_remote_prebuilt_bundle(
    url: str | None = None,
    timeout: int | None = None,
) -> dict | None:
    """
    Interroge GitHub Releases (API releases/tags/<tag> ou releases/latest,
    puis repli HTTP HEAD) pour obtenir l'empreinte du bundle publié.
    Retourne None si le serveur distant est injoignable.
    """
    target_url = config.PREBUILT_DATA_URL if url is None else url
    req_timeout = config.GTFS_REFRESH_CHECK_TIMEOUT_SECONDS if timeout is None else timeout

    gh_info = _parse_github_release_url(target_url)
    if gh_info is not None:
        try:
            api_result = _check_github_release_api(gh_info, target_url, req_timeout)
            if api_result is not None:
                return api_result
        except Exception as exc:
            print(
                f"[PREBUILT] Vérification API GitHub échouée ({exc}) — repli HTTP HEAD.",
                flush=True,
            )

    try:
        return _check_http_head(target_url, req_timeout)
    except Exception as exc:
        print(f"[PREBUILT] Vérification distante impossible ({exc}).", flush=True)
        return None


def is_remote_bundle_newer(
    remote_info: dict | None,
    local_meta: dict | None,
) -> bool:
    """
    Détermine si le bundle distant décrit par `remote_info` diffère de celui
    enregistré dans `local_meta`.
    """
    if remote_info is None:
        return False
    if not local_meta:
        return True

    local_url = local_meta.get("url")
    remote_url = remote_info.get("url")
    if local_url and remote_url and local_url != remote_url:
        return True

    method = remote_info.get("check_method")
    if method == "github_api":
        remote_digest = remote_info.get("asset_digest")
        local_digest = local_meta.get("asset_digest")
        if remote_digest and local_digest:
            return remote_digest != local_digest

        if local_meta.get("asset_id") is not None and remote_info.get("asset_id") is not None:
            return (
                remote_info.get("tag_name") != local_meta.get("tag_name")
                or remote_info.get("asset_id") != local_meta.get("asset_id")
                or remote_info.get("asset_updated_at") != local_meta.get("asset_updated_at")
                or remote_info.get("content_length") != local_meta.get("content_length")
            )
        return True

    if method == "http_head":
        remote_etag = remote_info.get("etag")
        local_etag = local_meta.get("etag")
        if remote_etag and local_etag:
            return remote_etag != local_etag

        remote_lm = remote_info.get("last_modified")
        local_lm = local_meta.get("last_modified")
        if remote_lm and local_lm:
            return remote_lm != local_lm

        remote_len = remote_info.get("content_length")
        local_len = local_meta.get("content_length")
        if remote_len is not None and local_len is not None:
            return remote_len != local_len

        return not bool(local_meta.get("archive_sha256"))

    return True


# ---------------------------------------------------------------------------
# Téléchargement versionné, chargement et validation
# ---------------------------------------------------------------------------

def download_and_extract_prebuilt_version(
    url: str,
    remote_info: dict | None = None,
    active_sha256: str | None = None,
    timeout: int = 120,
) -> tuple[str | None, str | None, dict]:
    """
    Télécharge le bundle pré-construit dans un répertoire temporaire dédié,
    calcule son SHA-256, extrait les fichiers autorisés, puis déplace le dossier
    vers `VERSIONS_DIR/<version_id>`.

    Retourne :
      - `(None, None, merged_meta)` si le SHA-256 de l'archive téléchargée est
        identique à `active_sha256` (contenu inchangé malgré changement de méta).
      - `(version_id, version_dir, merged_meta)` sinon.
    """
    ensure_cache_dir()
    os.makedirs(config.VERSIONS_DIR, exist_ok=True)

    download_url = (remote_info or {}).get("download_url") or url
    print(f"[PREBUILT] Téléchargement du bundle pré-construit : {download_url}", flush=True)

    staging_dir = tempfile.mkdtemp(dir=config.VERSIONS_DIR, prefix=".staging_")
    archive_path = os.path.join(staging_dir, "bundle.tar.gz")
    allowed = set(config.PREBUILT_BUNDLE_FILES)
    version_dir: str | None = None

    try:
        sha256 = hashlib.sha256()
        response_meta: dict = {}
        with requests.get(
            download_url,
            stream=True,
            timeout=timeout,
            allow_redirects=True,
            headers={"User-Agent": _USER_AGENT},
        ) as response:
            response.raise_for_status()
            response_meta = {
                "etag": response.headers.get("ETag"),
                "last_modified": response.headers.get("Last-Modified"),
                "content_length": _safe_int(response.headers.get("Content-Length")),
                "resolved_url": response.url,
            }
            with open(archive_path, "wb") as tmp_file:
                for chunk in response.iter_content(chunk_size=1024 * 1024):
                    if chunk:
                        tmp_file.write(chunk)
                        sha256.update(chunk)

        archive_digest = sha256.hexdigest()
        merged_meta = dict(remote_info or {})
        merged_meta["url"] = url
        merged_meta["download_url"] = download_url
        for key, value in response_meta.items():
            if value is not None:
                merged_meta[key] = value
        merged_meta["archive_sha256"] = archive_digest
        merged_meta["downloaded_at"] = _utc_now_iso()

        if active_sha256 and archive_digest == active_sha256:
            print("[PREBUILT] Archive identique à la version active (SHA-256 inchangé).", flush=True)
            return None, None, merged_meta

        extracted = 0
        with tarfile.open(archive_path, "r:gz") as tar:
            for member in tar.getmembers():
                if not member.isfile():
                    continue
                name = os.path.basename(member.name)
                if name not in allowed:
                    continue
                src = tar.extractfile(member)
                if src is None:
                    continue
                dst_path = os.path.join(staging_dir, name)
                with src, open(dst_path, "wb") as out_fh:
                    shutil.copyfileobj(src, out_fh)
                extracted += 1

        if os.path.exists(archive_path):
            os.unlink(archive_path)

        if not _prebuilt_files_present_in(staging_dir):
            missing = [
                f for f in config.PREBUILT_REQUIRED_FILES
                if not os.path.exists(os.path.join(staging_dir, f))
            ]
            raise ValueError(f"Fichiers requis manquants dans le bundle : {', '.join(missing)}")

        version_id = generate_version_id()
        merged_meta["version"] = version_id
        _write_bundle_meta(staging_dir, merged_meta)

        version_dir = os.path.join(config.VERSIONS_DIR, version_id)
        os.replace(staging_dir, version_dir)
        staging_dir = ""  # déplacé avec succès

        print(f"[PREBUILT] {extracted} fichiers extraits dans {version_dir}", flush=True)
        return version_id, version_dir, merged_meta
    except Exception:
        if version_dir and os.path.exists(version_dir):
            shutil.rmtree(version_dir, ignore_errors=True)
        raise
    finally:
        if staging_dir and os.path.exists(staging_dir):
            shutil.rmtree(staging_dir, ignore_errors=True)


def validate_dataset(metro_graph, graph_data: dict) -> dict[str, int]:
    """
    Valide un graphe et sa base SQLite associée avant activation.
    Lève ValueError en cas de donnée manquante ou corrompue.
    """
    if metro_graph is None or not isinstance(metro_graph, (nx.Graph, nx.DiGraph)):
        raise ValueError("Graphe de transport invalide (objet NetworkX attendu)")

    node_count = metro_graph.number_of_nodes()
    edge_count = metro_graph.number_of_edges()
    if node_count <= 0 or edge_count <= 0:
        raise ValueError(
            f"Graphe de transport vide ({node_count} nœuds, {edge_count} arcs)"
        )

    for node_id, data in metro_graph.nodes(data=True):
        missing_attrs = [attr for attr in _REQUIRED_NODE_ATTRS if not data.get(attr)]
        if missing_attrs:
            raise ValueError(
                f"Attributs manquants sur le nœud {node_id} : {', '.join(missing_attrs)}"
            )

    routes_df = graph_data.get("routes")
    if routes_df is None or routes_df.empty:
        raise ValueError("Table routes.csv absente ou vide")
    for col in ("route_id", "route_short_name"):
        if col not in routes_df.columns:
            raise ValueError(f"Colonne '{col}' absente de routes.csv")

    stops_df = graph_data.get("stops")
    if stops_df is None or stops_df.empty:
        raise ValueError("Table stops.csv absente ou vide")
    for col in ("stop_id", "stop_name"):
        if col not in stops_df.columns:
            raise ValueError(f"Colonne '{col}' absente de stops.csv")

    db_path = graph_data.get("_schedule_db_path")
    db_stats = validate_schedule_db(db_path)

    return {
        "node_count": node_count,
        "edge_count": edge_count,
        "segment_count": db_stats["segment_count"],
        "service_count": db_stats["service_count"],
    }


def _load_gtfs_last_modified(directory: str) -> str | None:
    for meta_name in ("transit_graph_meta.json", "gtfs_meta.json", "schedule_db_meta.json"):
        meta = _read_json_file(os.path.join(directory, meta_name))
        if meta and meta.get("gtfs_last_modified"):
            return str(meta["gtfs_last_modified"])
    return None


def load_and_validate_prebuilt_dir(
    directory: str,
    version: str,
    source: str = "prebuilt",
    cleanup_on_retire: bool = True,
) -> DatasetSnapshot:
    """
    Charge et valide un jeu de données complet depuis `directory` (graphe pickle,
    base SQLite versionnée, tables CSV légères) sans toucher à la version active.
    """
    if not _prebuilt_files_present_in(directory):
        raise FileNotFoundError(f"Fichiers pré-construits incomplets dans {directory}")

    graph_path = os.path.join(directory, "transit_graph.pkl")
    schedule_db_path = os.path.join(directory, "schedule.db")

    try:
        with open(graph_path, "rb") as fh:
            metro_graph = pickle.load(fh)

        gtfs_last_modified = _load_gtfs_last_modified(directory)
        bundle_meta = _read_bundle_meta(directory)

        graph_data: dict = {"_schedule_db_path": os.path.abspath(schedule_db_path)}
        for table_name in _LIGHTWEIGHT_TABLES:
            csv_path = os.path.join(directory, f"{table_name}.csv")
            if os.path.exists(csv_path):
                graph_data[table_name] = pd.read_csv(csv_path, low_memory=False)
            else:
                graph_data[table_name] = None

        stats = validate_dataset(metro_graph, graph_data)
        graph_data["_all_service_ids"] = load_all_service_ids(graph_data)
        # Fermer la connexion ouverte sur le thread de chargement avant activation
        close_connections_for_path(os.path.abspath(schedule_db_path))

        print(
            f"[PREBUILT] Version {version} chargée et validée : "
            f"{stats['node_count']} nœuds, {stats['edge_count']} arcs, "
            f"{stats['segment_count']} passages SQLite",
            flush=True,
        )
        return DatasetSnapshot(
            version=version,
            metro_graph=metro_graph,
            graph_data=graph_data,
            gtfs_last_modified=gtfs_last_modified,
            bundle_meta=bundle_meta,
            data_dir=os.path.abspath(directory),
            source=source,
            cleanup_on_retire=cleanup_on_retire,
        )
    except Exception:
        close_connections_for_path(os.path.abspath(schedule_db_path))
        raise


def _log_graph_summary(metro_graph) -> None:
    print(f"\n[TRANSIT] {metro_graph.number_of_nodes()} nœuds | {metro_graph.number_of_edges()} arcs")
    print(f"[TRANSIT] Connecté : {nx.is_weakly_connected(metro_graph)}")

    lines_in_graph = {data.get("line_name", "?") for _, data in metro_graph.nodes(data=True)}
    lines_sorted = sorted(lines_in_graph, key=lambda x: (len(x), x))
    if lines_sorted:
        print(f"\n[TRANSIT] {len(lines_sorted)} lignes dans le graphe :")
        print("  Ligne " + ", ".join(lines_sorted))


def _build_from_gtfs_into_version() -> DatasetSnapshot:
    """
    Repli complet : télécharge le GTFS IDFM, reconstruit le graphe et l'index
    horaire SQLite dans un répertoire versionné dédié, puis valide le tout.
    """
    ensure_cache_dir()
    os.makedirs(config.VERSIONS_DIR, exist_ok=True)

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

    staging_dir = tempfile.mkdtemp(dir=config.VERSIONS_DIR, prefix=".staging_gtfs_")
    version_dir: str | None = None
    final_db_path: str | None = None

    try:
        staging_db = os.path.join(staging_dir, "schedule.db")
        staging_db_meta = os.path.join(staging_dir, "schedule_db_meta.json")
        built_db = build_disk_schedule_db(
            graph_data,
            gtfs_last_modified=gtfs_last_modified,
            db_path=staging_db,
            meta_path=staging_db_meta,
        )
        if not built_db or not os.path.exists(staging_db):
            raise RuntimeError("Impossible de construire l'index SQLite schedule.db")

        # Fermer les connexions ouvertes sur le fichier de staging avant renommage (Windows)
        close_connections_for_path(staging_db)

        with open(os.path.join(staging_dir, "transit_graph.pkl"), "wb") as fh:
            pickle.dump(metro_graph, fh, protocol=pickle.HIGHEST_PROTOCOL)

        _write_json_atomic(
            os.path.join(staging_dir, "transit_graph_meta.json"),
            {"gtfs_last_modified": gtfs_last_modified},
        )
        _write_json_atomic(
            os.path.join(staging_dir, "gtfs_meta.json"),
            {
                "gtfs_last_modified": gtfs_last_modified,
                "cache_timestamp": _utc_now_iso(),
            },
        )

        for table_name in _LIGHTWEIGHT_TABLES:
            df = graph_data.get(table_name)
            if df is not None:
                df.to_csv(os.path.join(staging_dir, f"{table_name}.csv"), index=False)

        version_id = generate_version_id()
        version_dir = os.path.join(config.VERSIONS_DIR, version_id)
        os.replace(staging_dir, version_dir)
        staging_dir = ""

        final_db_path = os.path.abspath(os.path.join(version_dir, "schedule.db"))
        graph_data["_schedule_db_path"] = final_db_path

        validate_dataset(metro_graph, graph_data)
        graph_data["_all_service_ids"] = load_all_service_ids(graph_data)
        release_heavy_graph_data(graph_data)

        _write_active_version_pointer(version_id, version_dir)
        _log_graph_summary(metro_graph)

        return DatasetSnapshot(
            version=version_id,
            metro_graph=metro_graph,
            graph_data=graph_data,
            gtfs_last_modified=gtfs_last_modified,
            bundle_meta=None,
            data_dir=os.path.abspath(version_dir),
            source="gtfs_rebuild",
            cleanup_on_retire=True,
        )
    except Exception:
        if final_db_path:
            close_connections_for_path(final_db_path)
        if version_dir and os.path.exists(version_dir):
            shutil.rmtree(version_dir, ignore_errors=True)
        raise
    finally:
        if staging_dir and os.path.exists(staging_dir):
            close_connections_for_path(os.path.join(staging_dir, "schedule.db"))
            shutil.rmtree(staging_dir, ignore_errors=True)


# ---------------------------------------------------------------------------
# Points d'entrée démarrage et rafraîchissement périodique
# ---------------------------------------------------------------------------

def load_initial_dataset() -> DatasetSnapshot:
    """
    Charge le jeu de données initial au démarrage :
      1. Si le bundle pré-construit est activé :
         - Vérifie GitHub Releases pour savoir si une version plus récente existe.
         - Réutilise la version locale si elle est déjà à jour (ou si GitHub
           est injoignable).
         - Télécharge dans un dossier versionné, valide et active si absente ou
           plus récente.
         - En cas d'échec du téléchargement/validation, retombe sur la version
           locale si disponible.
      2. Si le pré-construit est désactivé ou indisponible sans cache local,
         reconstruit depuis le GTFS IDFM dans un dossier versionné.
    """
    ensure_cache_dir()
    local_candidate = _read_active_version_pointer()

    if is_prebuilt_enabled():
        local_meta = _read_bundle_meta(local_candidate[1]) if local_candidate else None
        remote_info = check_remote_prebuilt_bundle(config.PREBUILT_DATA_URL)
        need_download = (local_candidate is None) or is_remote_bundle_newer(remote_info, local_meta)

        if not need_download and local_candidate is not None:
            local_version, local_dir, local_cleanup = local_candidate
            try:
                snapshot = load_and_validate_prebuilt_dir(
                    local_dir,
                    version=local_version,
                    source="local_cache",
                    cleanup_on_retire=local_cleanup,
                )
                cleanup_orphaned_versions(snapshot.data_dir)
                _log_graph_summary(snapshot.metro_graph)
                return snapshot
            except Exception as exc:
                print(
                    f"[PREBUILT] Cache local invalide ({exc}) — téléchargement d'un nouveau bundle.",
                    flush=True,
                )
                need_download = True

        if need_download:
            active_sha = local_meta.get("archive_sha256") if local_meta else None
            new_dir: str | None = None
            try:
                new_version, new_dir, merged_meta = download_and_extract_prebuilt_version(
                    config.PREBUILT_DATA_URL,
                    remote_info=remote_info,
                    active_sha256=active_sha,
                )
                if new_version is None and local_candidate is not None:
                    local_version, local_dir, local_cleanup = local_candidate
                    if local_cleanup:
                        _write_bundle_meta(local_dir, merged_meta)
                    snapshot = load_and_validate_prebuilt_dir(
                        local_dir,
                        version=local_version,
                        source="local_cache",
                        cleanup_on_retire=local_cleanup,
                    )
                    cleanup_orphaned_versions(snapshot.data_dir)
                    _log_graph_summary(snapshot.metro_graph)
                    return snapshot

                if new_version is not None and new_dir is not None:
                    snapshot = load_and_validate_prebuilt_dir(
                        new_dir,
                        version=new_version,
                        source="prebuilt",
                        cleanup_on_retire=True,
                    )
                    _write_active_version_pointer(snapshot.version, snapshot.data_dir)
                    cleanup_orphaned_versions(snapshot.data_dir)
                    _log_graph_summary(snapshot.metro_graph)
                    return snapshot
            except Exception as exc:
                print(f"[PREBUILT] Échec téléchargement/validation ({exc}).", flush=True)
                if new_dir and os.path.exists(new_dir):
                    close_connections_for_path(os.path.join(new_dir, "schedule.db"))
                    shutil.rmtree(new_dir, ignore_errors=True)

                if local_candidate is not None:
                    local_version, local_dir, local_cleanup = local_candidate
                    print("[PREBUILT] Repli sur la version locale existante.", flush=True)
                    try:
                        snapshot = load_and_validate_prebuilt_dir(
                            local_dir,
                            version=local_version,
                            source="local_cache",
                            cleanup_on_retire=local_cleanup,
                        )
                        cleanup_orphaned_versions(snapshot.data_dir)
                        _log_graph_summary(snapshot.metro_graph)
                        return snapshot
                    except Exception as local_exc:
                        print(f"[PREBUILT] Version locale inutilisable ({local_exc}).", flush=True)

    snapshot = _build_from_gtfs_into_version()
    cleanup_orphaned_versions(snapshot.data_dir)
    return snapshot


def refresh_dataset(
    current_snapshot: DatasetSnapshot | None,
) -> tuple[str, DatasetSnapshot | None, dict | None]:
    """
    Exécute un cycle de rafraîchissement sans perturber le jeu de données actif :
      1. Vérifie si une nouvelle version distante est disponible.
      2. Télécharge / construit dans un répertoire temporaire versionné séparé.
      3. Charge et valide le graphe + la base SQLite versionnée.
      4. Retourne ("updated", new_snapshot, None) ou ("up_to_date", None, meta_update).

    Lève une exception en cas d'échec afin que l'appelant conserve l'ancien graphe.
    """
    if current_snapshot is None:
        snapshot = load_initial_dataset()
        return "updated", snapshot, None

    if is_prebuilt_enabled():
        remote_info = check_remote_prebuilt_bundle(config.PREBUILT_DATA_URL)
        if remote_info is None:
            raise RuntimeError("Impossible de vérifier la release GitHub distante")

        if not is_remote_bundle_newer(remote_info, current_snapshot.bundle_meta):
            print(
                f"[REFRESH] Bundle pré-construit déjà à jour (version {current_snapshot.version}).",
                flush=True,
            )
            return "up_to_date", None, None

        active_sha = (
            current_snapshot.bundle_meta.get("archive_sha256")
            if current_snapshot.bundle_meta
            else None
        )
        new_version: str | None = None
        new_dir: str | None = None
        try:
            new_version, new_dir, merged_meta = download_and_extract_prebuilt_version(
                config.PREBUILT_DATA_URL,
                remote_info=remote_info,
                active_sha256=active_sha,
            )
            if new_version is None or new_dir is None:
                if current_snapshot.cleanup_on_retire and current_snapshot.data_dir:
                    _write_bundle_meta(current_snapshot.data_dir, merged_meta)
                return "up_to_date", None, merged_meta

            new_snapshot = load_and_validate_prebuilt_dir(
                new_dir,
                version=new_version,
                source="prebuilt",
                cleanup_on_retire=True,
            )
            _write_active_version_pointer(new_snapshot.version, new_snapshot.data_dir)
            return "updated", new_snapshot, None
        except Exception:
            if new_dir and os.path.exists(new_dir):
                close_connections_for_path(os.path.join(new_dir, "schedule.db"))
                shutil.rmtree(new_dir, ignore_errors=True)
            raise

    # Mode sans bundle pré-construit : vérification du GTFS IDFM brut
    remote_last_modified = get_remote_last_modified()
    if remote_last_modified is None:
        raise RuntimeError("Impossible de vérifier la date Last-Modified du GTFS IDFM")

    if (
        current_snapshot.gtfs_last_modified
        and remote_last_modified == current_snapshot.gtfs_last_modified
    ):
        print(
            f"[REFRESH] Données GTFS IDFM déjà à jour ({remote_last_modified}).",
            flush=True,
        )
        return "up_to_date", None, None

    new_snapshot = _build_from_gtfs_into_version()
    return "updated", new_snapshot, None


def build_metro_graph() -> tuple:
    """
    Interface historique conservée pour compatibilité : retourne
    (metro_graph, gtfs_last_modified, graph_data).
    """
    snapshot = load_initial_dataset()
    return snapshot.metro_graph, snapshot.gtfs_last_modified, snapshot.graph_data
