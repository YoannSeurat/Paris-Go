"""
dataset_manager.py — Gestion atomique et thread-safe des versions GTFS/graphe.

Garantit :
  - Chaque requête API acquiert une paire cohérente (metro_graph, graph_data)
    associée à sa propre base SQLite versionnée.
  - Le basculement vers une nouvelle version est atomique et n'interrompt
    jamais les requêtes en cours.
  - Les anciennes données (connexions SQLite + répertoire versionné sur disque)
    restent disponibles jusqu'à la fin de toutes les requêtes qui les utilisent,
    puis sont nettoyées automatiquement.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
import gc
import os
import shutil
import threading
from typing import Any, Iterator

from config import GTFS_REFRESH_ENABLED, GTFS_REFRESH_INTERVAL_SECONDS, VERSIONS_DIR
from schedule_db import close_connections_for_path


class DatasetNotReadyError(RuntimeError):
    """Levée lorsqu'aucun jeu de données actif n'est encore chargé."""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _is_safe_version_dir(path: str | None, versions_root: str) -> bool:
    """
    Vérifie qu'un chemin est bien un sous-répertoire strict de versions_root
    avant toute suppression récursive.
    """
    if not path or not versions_root:
        return False
    try:
        abs_root = os.path.abspath(versions_root)
        abs_path = os.path.abspath(path)
        if abs_path == abs_root:
            return False
        return os.path.commonpath([abs_root, abs_path]) == abs_root
    except ValueError:
        return False


@dataclass
class DatasetSnapshot:
    """Instantané immuable d'une version active du graphe et des données GTFS."""

    version: str
    metro_graph: Any
    graph_data: dict
    gtfs_last_modified: str | None = None
    bundle_meta: dict | None = None
    data_dir: str | None = None
    loaded_at: str = field(default_factory=_utc_now_iso)
    source: str = "prebuilt"
    cleanup_on_retire: bool = True

    _ref_count: int = field(default=0, init=False, repr=False)
    _retired: bool = field(default=False, init=False, repr=False)
    _cleaned_up: bool = field(default=False, init=False, repr=False)

    @property
    def schedule_db_path(self) -> str | None:
        return self.graph_data.get("_schedule_db_path")


class DatasetManager:
    """
    Gère l'instantané actif (DatasetSnapshot), le comptage de références des
    requêtes en cours, le basculement atomique et le nettoyage différé des
    versions retirées.
    """

    def __init__(
        self,
        refresh_interval_seconds: int = GTFS_REFRESH_INTERVAL_SECONDS,
        refresh_enabled: bool = GTFS_REFRESH_ENABLED,
        versions_dir: str = VERSIONS_DIR,
    ) -> None:
        self._lock = threading.Lock()
        self._refresh_lock = threading.Lock()
        self._versions_dir = versions_dir

        self._active: DatasetSnapshot | None = None
        self._retired_snapshots: list[DatasetSnapshot] = []

        self._refresh_enabled = refresh_enabled
        self._refresh_interval_seconds = refresh_interval_seconds
        self._refresh_in_progress = False
        self._last_check_at: str | None = None
        self._last_refresh_at: str | None = None
        self._last_refresh_status: str = "idle"
        self._last_refresh_error: str | None = None
        self._next_refresh_at: str | None = None

    @property
    def refresh_lock(self) -> threading.Lock:
        return self._refresh_lock

    def get_active_snapshot(self) -> DatasetSnapshot | None:
        with self._lock:
            return self._active

    @contextmanager
    def acquire(self) -> Iterator[DatasetSnapshot]:
        """
        Acquiert une référence sur la version active pour la durée d'une requête.
        Garantit que les ressources de cette version ne seront pas libérées
        avant la sortie du bloc `with`.
        """
        with self._lock:
            snapshot = self._active
            if snapshot is None:
                raise DatasetNotReadyError("Graphe métro non initialisé")
            snapshot._ref_count += 1

        try:
            yield snapshot
        finally:
            should_cleanup = False
            with self._lock:
                snapshot._ref_count = max(0, snapshot._ref_count - 1)
                if snapshot._retired and snapshot._ref_count == 0 and not snapshot._cleaned_up:
                    snapshot._cleaned_up = True
                    if snapshot in self._retired_snapshots:
                        self._retired_snapshots.remove(snapshot)
                    should_cleanup = True

            if should_cleanup:
                self._cleanup_snapshot(snapshot)

    def activate(self, snapshot: DatasetSnapshot) -> DatasetSnapshot | None:
        """
        Bascule atomiquement vers `snapshot` et marque la version précédente
        comme retirée. Si aucune requête n'utilise l'ancienne version, elle est
        nettoyée immédiatement ; sinon le nettoyage est différé à la fin de la
        dernière requête en cours.
        """
        cleanup_now: DatasetSnapshot | None = None
        with self._lock:
            previous = self._active
            self._active = snapshot
            if previous is not None and previous is not snapshot:
                previous._retired = True
                if previous._ref_count == 0 and not previous._cleaned_up:
                    previous._cleaned_up = True
                    cleanup_now = previous
                elif not previous._cleaned_up:
                    self._retired_snapshots.append(previous)

        if cleanup_now is not None:
            self._cleanup_snapshot(cleanup_now)

        return previous

    def update_active_bundle_meta(self, version: str, new_meta: dict) -> None:
        with self._lock:
            if self._active is not None and self._active.version == version:
                merged = dict(self._active.bundle_meta or {})
                merged.update(new_meta)
                self._active.bundle_meta = merged

    def mark_refresh_started(self) -> None:
        with self._lock:
            self._refresh_in_progress = True
            self._last_check_at = _utc_now_iso()

    def mark_refresh_finished(
        self,
        status: str,
        error: str | None = None,
        updated: bool = False,
    ) -> None:
        now = _utc_now_iso()
        with self._lock:
            self._refresh_in_progress = False
            self._last_check_at = now
            self._last_refresh_status = status
            self._last_refresh_error = error
            if updated:
                self._last_refresh_at = now

    def set_next_refresh_at(self, dt: datetime | None) -> None:
        with self._lock:
            self._next_refresh_at = dt.astimezone(timezone.utc).isoformat() if dt else None

    def cleanup_retired(self) -> int:
        """Nettoie toute version retirée dont le compteur de références est à zéro."""
        to_cleanup: list[DatasetSnapshot] = []
        with self._lock:
            still_active: list[DatasetSnapshot] = []
            for snap in self._retired_snapshots:
                if snap._ref_count == 0 and not snap._cleaned_up:
                    snap._cleaned_up = True
                    to_cleanup.append(snap)
                else:
                    still_active.append(snap)
            self._retired_snapshots = still_active

        for snap in to_cleanup:
            self._cleanup_snapshot(snap)
        return len(to_cleanup)

    def close_all_connections(self) -> None:
        """Ferme les connexions SQLite connues (utilisé au shutdown)."""
        paths: list[str] = []
        with self._lock:
            if self._active and self._active.schedule_db_path:
                paths.append(self._active.schedule_db_path)
            for snap in self._retired_snapshots:
                if snap.schedule_db_path:
                    paths.append(snap.schedule_db_path)
        for path in paths:
            close_connections_for_path(path)

    def _cleanup_snapshot(self, snapshot: DatasetSnapshot) -> None:
        db_path = snapshot.schedule_db_path
        closed = close_connections_for_path(db_path)

        removed_dir = False
        if (
            snapshot.cleanup_on_retire
            and snapshot.data_dir
            and _is_safe_version_dir(snapshot.data_dir, self._versions_dir)
            and os.path.exists(snapshot.data_dir)
        ):
            try:
                shutil.rmtree(snapshot.data_dir)
                removed_dir = True
            except Exception as exc:
                print(
                    f"[REFRESH] Impossible de supprimer l'ancienne version "
                    f"{snapshot.version} ({snapshot.data_dir}) : {exc}",
                    flush=True,
                )

        # Rompre les références sur les objets lourds pour libérer la RAM
        snapshot.metro_graph = None
        snapshot.graph_data = {}
        gc.collect()

        print(
            f"[REFRESH] Ancienne version nettoyée : {snapshot.version} "
            f"(connexions SQLite fermées : {closed}, répertoire supprimé : {removed_dir})",
            flush=True,
        )

    def get_status(self) -> dict:
        with self._lock:
            active = self._active
            retired_pending = len(self._retired_snapshots)
            return {
                "active_version": active.version if active else None,
                "source": active.source if active else None,
                "loaded_at": active.loaded_at if active else None,
                "gtfs_last_modified": active.gtfs_last_modified if active else None,
                "schedule_db_path": active.schedule_db_path if active else None,
                "active_requests": active._ref_count if active else 0,
                "retired_versions_pending_cleanup": retired_pending,
                "bundle_meta": dict(active.bundle_meta) if active and active.bundle_meta else None,
                "refresh_enabled": self._refresh_enabled,
                "refresh_interval_seconds": self._refresh_interval_seconds,
                "refresh_in_progress": self._refresh_in_progress,
                "last_check_at": self._last_check_at,
                "last_refresh_at": self._last_refresh_at,
                "last_refresh_status": self._last_refresh_status,
                "last_refresh_error": self._last_refresh_error,
                "next_refresh_at": self._next_refresh_at,
            }
