"""
Tests unitaires et d'intégration pour le rafraîchissement automatique GTFS,
le stockage versionné de schedule.db et le basculement atomique sans interruption.
"""

from __future__ import annotations

import io
import json
import os
import pickle
import sqlite3
import sys
import tarfile
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

import pandas as pd

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

try:
    import networkx as nx
    HAS_NETWORKX = True
except ImportError:
    HAS_NETWORKX = False

try:
    from fastapi.testclient import TestClient
    HAS_FASTAPI = True
except ImportError:
    HAS_FASTAPI = False

import config
from dataset_manager import DatasetManager, DatasetSnapshot
from schedule_db import (
    build_disk_schedule_db,
    close_connections_for_path,
    query_segment_candidates,
    validate_schedule_db,
)


def _make_sample_graph(station_b_name: str = "Bastille", travel_weight: int = 120):
    graph = nx.DiGraph()
    graph.add_node(
        "stop_a::route_1",
        station_name="Châtelet",
        line_name="1",
        route_id="route_1",
        stop_id="stop_a",
        physical_station="PHYS_A",
        lat=48.858,
        lon=2.347,
    )
    graph.add_node(
        "stop_b::route_1",
        station_name=station_b_name,
        line_name="1",
        route_id="route_1",
        stop_id="stop_b",
        physical_station="PHYS_B",
        lat=48.853,
        lon=2.369,
    )
    graph.add_edge(
        "stop_a::route_1",
        "stop_b::route_1",
        weight=travel_weight,
        base_weight=travel_weight,
        edge_type="travel",
        route_id="route_1",
        line_name="1",
        destination=station_b_name,
        direction_id=0,
    )
    return graph


def _make_sample_tables(headsign: str = "Bastille", dep_time: str = "08:00:00", arr_time: str = "08:02:00") -> dict:
    return {
        "stops": pd.DataFrame(
            [
                {"stop_id": "stop_a", "stop_name": "Châtelet", "stop_lat": 48.858, "stop_lon": 2.347, "parent_station": "PHYS_A"},
                {"stop_id": "stop_b", "stop_name": headsign, "stop_lat": 48.853, "stop_lon": 2.369, "parent_station": "PHYS_B"},
            ]
        ),
        "routes": pd.DataFrame(
            [{"route_id": "route_1", "route_short_name": "1", "route_type": 1}]
        ),
        "trips": pd.DataFrame(
            [{"trip_id": "trip_1", "route_id": "route_1", "service_id": "svc_1", "direction_id": 0, "trip_headsign": headsign}]
        ),
        "stop_times": pd.DataFrame(
            [
                {"trip_id": "trip_1", "arrival_time": dep_time, "departure_time": dep_time, "stop_id": "stop_a", "stop_sequence": 0},
                {"trip_id": "trip_1", "arrival_time": arr_time, "departure_time": arr_time, "stop_id": "stop_b", "stop_sequence": 1},
            ]
        ),
        "calendar": pd.DataFrame(
            [
                {
                    "service_id": "svc_1",
                    "monday": 1,
                    "tuesday": 1,
                    "wednesday": 1,
                    "thursday": 1,
                    "friday": 1,
                    "saturday": 1,
                    "sunday": 1,
                    "start_date": 20250101,
                    "end_date": 20281231,
                }
            ]
        ),
        "calendar_dates": pd.DataFrame(columns=["service_id", "date", "exception_type"]),
    }


def _create_prebuilt_tar_bytes(
    work_dir: str,
    station_b_name: str = "Bastille",
    gtfs_last_modified: str = "Sun, 01 Jan 2027 03:00:00 GMT",
    dep_time: str = "08:00:00",
    arr_time: str = "08:02:00",
    corrupt_schedule_db: bool = False,
    omit_file: str | None = None,
) -> bytes:
    src_dir = tempfile.mkdtemp(dir=work_dir, prefix="bundle_src_")
    graph = _make_sample_graph(station_b_name=station_b_name)
    tables = _make_sample_tables(headsign=station_b_name, dep_time=dep_time, arr_time=arr_time)

    db_path = os.path.join(src_dir, "schedule.db")
    if corrupt_schedule_db:
        with open(db_path, "wb") as fh:
            fh.write(b"NOT_A_VALID_SQLITE_DATABASE")
    else:
        build_disk_schedule_db(
            tables,
            gtfs_last_modified=gtfs_last_modified,
            db_path=db_path,
            meta_path=os.path.join(src_dir, "schedule_db_meta.json"),
        )
        close_connections_for_path(db_path)

    with open(os.path.join(src_dir, "transit_graph.pkl"), "wb") as fh:
        pickle.dump(graph, fh, protocol=pickle.HIGHEST_PROTOCOL)

    with open(os.path.join(src_dir, "transit_graph_meta.json"), "w", encoding="utf-8") as fh:
        json.dump({"gtfs_last_modified": gtfs_last_modified}, fh)

    with open(os.path.join(src_dir, "gtfs_meta.json"), "w", encoding="utf-8") as fh:
        json.dump({"gtfs_last_modified": gtfs_last_modified}, fh)

    for name in ("routes", "stops", "calendar", "calendar_dates"):
        tables[name].to_csv(os.path.join(src_dir, f"{name}.csv"), index=False)

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for fname in os.listdir(src_dir):
            if omit_file and fname == omit_file:
                continue
            tar.add(os.path.join(src_dir, fname), arcname=fname)

    return buf.getvalue()


def _mock_stream_response(payload: bytes, etag: str = '"etag-1"', last_modified: str = "Sun, 01 Jan 2027 03:00:00 GMT"):
    resp = MagicMock()
    resp.status_code = 200
    resp.url = "https://objects.githubusercontent.com/fake/paris-go-data.tar.gz"
    resp.headers = {
        "ETag": etag,
        "Last-Modified": last_modified,
        "Content-Length": str(len(payload)),
    }
    resp.raise_for_status.return_value = None
    resp.iter_content.return_value = [payload]
    resp.__enter__.return_value = resp
    resp.__exit__.return_value = False
    return resp


class TestDatasetManagerAndVersionedSQLite(unittest.TestCase):
    def setUp(self):
        self.tmp_root = tempfile.mkdtemp(prefix="paris_go_dm_test_")
        self.versions_dir = os.path.join(self.tmp_root, "versions")
        os.makedirs(self.versions_dir, exist_ok=True)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp_root, ignore_errors=True)

    def _create_versioned_snapshot(self, version: str, headsign: str, dep_time: str, arr_time: str) -> DatasetSnapshot:
        vdir = os.path.join(self.versions_dir, version)
        os.makedirs(vdir, exist_ok=True)
        tables = _make_sample_tables(headsign=headsign, dep_time=dep_time, arr_time=arr_time)
        db_path = os.path.join(vdir, "schedule.db")
        build_disk_schedule_db(
            tables,
            gtfs_last_modified=f"lm-{version}",
            db_path=db_path,
            meta_path=os.path.join(vdir, "schedule_db_meta.json"),
        )
        close_connections_for_path(db_path)
        graph_data = {
            "_schedule_db_path": db_path,
            "routes": tables["routes"],
            "stops": tables["stops"],
            "calendar": tables["calendar"],
            "calendar_dates": tables["calendar_dates"],
        }
        return DatasetSnapshot(
            version=version,
            metro_graph={"version": version, "headsign": headsign},
            graph_data=graph_data,
            gtfs_last_modified=f"lm-{version}",
            data_dir=vdir,
            source="prebuilt",
            cleanup_on_retire=True,
        )

    def test_deferred_cleanup_preserves_old_sqlite_for_inflight_requests(self):
        manager = DatasetManager(versions_dir=self.versions_dir)
        snap_v1 = self._create_versioned_snapshot("v_1", "Bastille", "08:00:00", "08:02:00")
        snap_v2 = self._create_versioned_snapshot("v_2", "Nation", "09:00:00", "09:02:00")

        manager.activate(snap_v1)

        entered_v1 = threading.Event()
        allow_v1_finish = threading.Event()
        worker_results: dict = {}

        def inflight_request_v1():
            with manager.acquire() as ds:
                entered_v1.set()
                # Attendre que le swap vers v2 ait lieu pendant que la requête est active
                allow_v1_finish.wait(timeout=5)
                rows = query_segment_candidates(
                    ds.graph_data,
                    from_stop_id="stop_a",
                    to_stop_id="stop_b",
                    route_id="route_1",
                    min_departure_seconds=0,
                    limit=5,
                )
                worker_results["version"] = ds.version
                worker_results["headsign"] = rows[0]["trip_headsign"]
                worker_results["db_exists_during_request"] = os.path.exists(ds.schedule_db_path)

        t = threading.Thread(target=inflight_request_v1)
        t.start()
        self.assertTrue(entered_v1.wait(timeout=5))

        # Bascule atomique vers v2 pendant que la requête v1 est en cours
        manager.activate(snap_v2)

        # v1 doit encore exister sur disque tant que la requête v1 n'est pas terminée
        self.assertTrue(os.path.exists(snap_v1.data_dir))
        self.assertEqual(manager.get_status()["retired_versions_pending_cleanup"], 1)

        # Une nouvelle requête obtient immédiatement v2 et lit la base SQLite v2
        with manager.acquire() as ds_new:
            self.assertEqual(ds_new.version, "v_2")
            rows_v2 = query_segment_candidates(
                ds_new.graph_data,
                from_stop_id="stop_a",
                to_stop_id="stop_b",
                route_id="route_1",
                min_departure_seconds=0,
                limit=5,
            )
            self.assertEqual(rows_v2[0]["trip_headsign"], "Nation")

        # Laisser la requête v1 se terminer
        allow_v1_finish.set()
        t.join(timeout=5)
        self.assertFalse(t.is_alive())

        # La requête v1 a lu les données cohérentes de v1 sans erreur
        self.assertEqual(worker_results["version"], "v_1")
        self.assertEqual(worker_results["headsign"], "Bastille")
        self.assertTrue(worker_results["db_exists_during_request"])

        # Une fois la requête v1 terminée, le dossier v1 a été nettoyé automatiquement
        self.assertFalse(os.path.exists(snap_v1.data_dir))
        self.assertTrue(os.path.exists(snap_v2.data_dir))
        status = manager.get_status()
        self.assertEqual(status["retired_versions_pending_cleanup"], 0)
        self.assertNotIn("schedule_db_path", status)
        self.assertTrue(status["schedule_db_ready"])

        manager.close_all_connections()

    def test_validate_schedule_db_rejects_corrupt_and_empty_db(self):
        bad_path = os.path.join(self.tmp_root, "corrupt.db")
        with open(bad_path, "wb") as fh:
            fh.write(b"corrupt")
        with self.assertRaises((ValueError, sqlite3.DatabaseError)):
            validate_schedule_db(bad_path)

        empty_schema_path = os.path.join(self.tmp_root, "empty.db")
        conn = sqlite3.connect(empty_schema_path)
        conn.execute("CREATE TABLE other (id INTEGER)")
        conn.commit()
        conn.close()
        with self.assertRaises(ValueError):
            validate_schedule_db(empty_schema_path)


@unittest.skipUnless(HAS_NETWORKX, "networkx non installé dans cet environnement")
class TestBootstrapPrebuiltRefresh(unittest.TestCase):
    def setUp(self):
        import bootstrap

        self.bootstrap = bootstrap
        self.tmp_root = tempfile.mkdtemp(prefix="paris_go_boot_test_")
        self.data_dir = os.path.join(self.tmp_root, "data")
        self.versions_dir = os.path.join(self.data_dir, "versions")
        self.active_file = os.path.join(self.data_dir, "active_version.json")
        os.makedirs(self.data_dir, exist_ok=True)

        self.patchers = [
            patch.object(config, "DATA_DIR", self.data_dir),
            patch.object(config, "VERSIONS_DIR", self.versions_dir),
            patch.object(config, "ACTIVE_VERSION_FILE", self.active_file),
            patch.object(
                config,
                "PREBUILT_DATA_URL",
                "https://github.com/YoannSeurat/Paris-Go/releases/download/gtfs-data-latest/paris-go-data.tar.gz",
            ),
            patch("bootstrap.ensure_cache_dir", side_effect=lambda: os.makedirs(self.data_dir, exist_ok=True)),
        ]
        for p in self.patchers:
            p.start()

    def tearDown(self):
        for p in self.patchers:
            p.stop()
        import shutil
        shutil.rmtree(self.tmp_root, ignore_errors=True)

    def test_parse_github_release_urls(self):
        fixed = self.bootstrap._parse_github_release_url(
            "https://github.com/YoannSeurat/Paris-Go/releases/download/gtfs-data-latest/paris-go-data.tar.gz"
        )
        self.assertEqual(fixed["owner"], "YoannSeurat")
        self.assertEqual(fixed["repo"], "Paris-Go")
        self.assertEqual(fixed["tag"], "gtfs-data-latest")
        self.assertEqual(fixed["asset_name"], "paris-go-data.tar.gz")
        self.assertFalse(fixed["is_latest"])

        latest = self.bootstrap._parse_github_release_url(
            "https://github.com/YoannSeurat/Paris-Go/releases/latest/download/paris-go-data.tar.gz"
        )
        self.assertEqual(latest["owner"], "YoannSeurat")
        self.assertEqual(latest["repo"], "Paris-Go")
        self.assertIsNone(latest["tag"])
        self.assertEqual(latest["asset_name"], "paris-go-data.tar.gz")
        self.assertTrue(latest["is_latest"])

        custom = self.bootstrap._parse_github_release_url("https://cdn.example.com/paris-go-data.tar.gz")
        self.assertIsNone(custom)

    def test_check_remote_prebuilt_github_api_and_head_fallback(self):
        api_resp = MagicMock()
        api_resp.status_code = 200
        api_resp.json.return_value = {
            "id": 99,
            "tag_name": "gtfs-data-latest",
            "assets": [
                {
                    "id": 1001,
                    "name": "paris-go-data.tar.gz",
                    "updated_at": "2027-01-01T03:00:00Z",
                    "size": 12345,
                    "digest": "sha256:aaa",
                    "browser_download_url": "https://github.com/YoannSeurat/Paris-Go/releases/download/gtfs-data-latest/paris-go-data.tar.gz",
                }
            ],
        }
        with patch("bootstrap.requests.get", return_value=api_resp) as mock_get:
            info = self.bootstrap.check_remote_prebuilt_bundle(config.PREBUILT_DATA_URL)
            self.assertEqual(info["check_method"], "github_api")
            self.assertEqual(info["asset_id"], 1001)
            self.assertEqual(info["asset_digest"], "sha256:aaa")
            self.assertIn("/releases/tags/gtfs-data-latest", mock_get.call_args[0][0])

        # Fallback HTTP HEAD si API GitHub renvoie 403 (rate limit)
        api_403 = MagicMock(status_code=403)
        head_resp = MagicMock()
        head_resp.raise_for_status.return_value = None
        head_resp.url = "https://objects.githubusercontent.com/asset"
        head_resp.headers = {
            "ETag": '"etag-head"',
            "Last-Modified": "Sun, 01 Jan 2027 03:00:00 GMT",
            "Content-Length": "12345",
        }
        with patch("bootstrap.requests.get", return_value=api_403), \
             patch("bootstrap.requests.head", return_value=head_resp):
            info = self.bootstrap.check_remote_prebuilt_bundle(config.PREBUILT_DATA_URL)
            self.assertEqual(info["check_method"], "http_head")
            self.assertEqual(info["etag"], '"etag-head"')

    def test_startup_reuses_up_to_date_and_refresh_updates_on_new_release(self):
        tar_v1 = _create_prebuilt_tar_bytes(
            self.tmp_root,
            station_b_name="Bastille",
            gtfs_last_modified="Sun, 01 Jan 2027 03:00:00 GMT",
        )
        tar_v2 = _create_prebuilt_tar_bytes(
            self.tmp_root,
            station_b_name="Nation",
            gtfs_last_modified="Mon, 02 Jan 2027 03:00:00 GMT",
            dep_time="09:00:00",
            arr_time="09:02:00",
        )

        remote_v1 = {
            "check_method": "github_api",
            "url": config.PREBUILT_DATA_URL,
            "download_url": config.PREBUILT_DATA_URL,
            "tag_name": "gtfs-data-latest",
            "asset_id": 1001,
            "asset_updated_at": "2027-01-01T03:00:00Z",
            "content_length": len(tar_v1),
        }
        remote_v2 = {
            "check_method": "github_api",
            "url": config.PREBUILT_DATA_URL,
            "download_url": config.PREBUILT_DATA_URL,
            "tag_name": "gtfs-data-latest",
            "asset_id": 1002,
            "asset_updated_at": "2027-01-02T03:00:00Z",
            "content_length": len(tar_v2),
        }

        # 1. Premier démarrage -> télécharge v1
        with patch("bootstrap.check_remote_prebuilt_bundle", return_value=remote_v1), \
             patch("bootstrap.requests.get", return_value=_mock_stream_response(tar_v1, etag='"v1"')) as mock_dl:
            snap1 = self.bootstrap.load_initial_dataset()
            self.assertEqual(mock_dl.call_count, 1)
            self.assertEqual(snap1.metro_graph.nodes["stop_b::route_1"]["station_name"], "Bastille")
            self.assertTrue(snap1.schedule_db_path.startswith(os.path.abspath(self.versions_dir)))

        # 2. Second démarrage avec release inchangée -> aucun téléchargement
        with patch("bootstrap.check_remote_prebuilt_bundle", return_value=remote_v1), \
             patch("bootstrap.requests.get") as mock_dl:
            snap1_reused = self.bootstrap.load_initial_dataset()
            self.assertEqual(mock_dl.call_count, 0)
            self.assertEqual(snap1_reused.version, snap1.version)

        # 3. Cycle de rafraîchissement avec release inchangée -> up_to_date
        with patch("bootstrap.check_remote_prebuilt_bundle", return_value=remote_v1), \
             patch("bootstrap.requests.get") as mock_dl:
            status, new_snap, _ = self.bootstrap.refresh_dataset(snap1)
            self.assertEqual(status, "up_to_date")
            self.assertIsNone(new_snap)
            self.assertEqual(mock_dl.call_count, 0)

        # 4. Cycle de rafraîchissement avec nouvelle release v2 -> télécharge, valide et retourne v2
        with patch("bootstrap.check_remote_prebuilt_bundle", return_value=remote_v2), \
             patch("bootstrap.requests.get", return_value=_mock_stream_response(tar_v2, etag='"v2"')):
            status, snap2, _ = self.bootstrap.refresh_dataset(snap1)
            self.assertEqual(status, "updated")
            self.assertIsNotNone(snap2)
            self.assertNotEqual(snap2.version, snap1.version)
            self.assertNotEqual(snap2.schedule_db_path, snap1.schedule_db_path)
            self.assertEqual(snap2.metro_graph.nodes["stop_b::route_1"]["station_name"], "Nation")

            # L'activation sur DatasetManager bascule et nettoie v1
            dm = DatasetManager(versions_dir=self.versions_dir)
            dm.activate(snap1)
            dm.activate(snap2)
            self.assertFalse(os.path.exists(snap1.data_dir))
            self.assertTrue(os.path.exists(snap2.data_dir))
            dm.close_all_connections()

    def test_failed_validation_cleans_up_and_keeps_active_snapshot(self):
        tar_v1 = _create_prebuilt_tar_bytes(self.tmp_root, station_b_name="Bastille")
        tar_corrupt = _create_prebuilt_tar_bytes(self.tmp_root, corrupt_schedule_db=True)

        remote_v1 = {
            "check_method": "github_api",
            "url": config.PREBUILT_DATA_URL,
            "download_url": config.PREBUILT_DATA_URL,
            "tag_name": "gtfs-data-latest",
            "asset_id": 2001,
            "asset_updated_at": "2027-01-01T03:00:00Z",
            "content_length": len(tar_v1),
        }
        remote_bad = {
            "check_method": "github_api",
            "url": config.PREBUILT_DATA_URL,
            "download_url": config.PREBUILT_DATA_URL,
            "tag_name": "gtfs-data-latest",
            "asset_id": 2002,
            "asset_updated_at": "2027-01-02T03:00:00Z",
            "content_length": len(tar_corrupt),
        }

        with patch("bootstrap.check_remote_prebuilt_bundle", return_value=remote_v1), \
             patch("bootstrap.requests.get", return_value=_mock_stream_response(tar_v1, etag='"v1"')):
            snap1 = self.bootstrap.load_initial_dataset()

        with patch("bootstrap.check_remote_prebuilt_bundle", return_value=remote_bad), \
             patch("bootstrap.requests.get", return_value=_mock_stream_response(tar_corrupt, etag='"bad"')):
            with self.assertRaises((ValueError, sqlite3.DatabaseError)):
                self.bootstrap.refresh_dataset(snap1)

        # Seule la version valide v1 reste sur disque
        entries = os.listdir(self.versions_dir)
        self.assertEqual(entries, [snap1.version])
        close_connections_for_path(snap1.schedule_db_path)


@unittest.skipUnless(HAS_FASTAPI and HAS_NETWORKX, "fastapi ou networkx non installé")
class TestFastAPILifespanRefresh(unittest.TestCase):
    def test_lifespan_periodic_refresh_and_failure_resilience(self):
        import main

        tmp_root = tempfile.mkdtemp(prefix="paris_go_api_test_")
        versions_dir = os.path.join(tmp_root, "versions")
        os.makedirs(versions_dir, exist_ok=True)

        def make_snap(version: str, station_b: str) -> DatasetSnapshot:
            vdir = os.path.join(versions_dir, version)
            os.makedirs(vdir, exist_ok=True)
            tables = _make_sample_tables(headsign=station_b)
            db_path = os.path.join(vdir, "schedule.db")
            build_disk_schedule_db(tables, gtfs_last_modified=version, db_path=db_path)
            close_connections_for_path(db_path)
            return DatasetSnapshot(
                version=version,
                metro_graph=_make_sample_graph(station_b_name=station_b),
                graph_data={
                    "_schedule_db_path": db_path,
                    "routes": tables["routes"],
                    "stops": tables["stops"],
                    "calendar": tables["calendar"],
                    "calendar_dates": tables["calendar_dates"],
                },
                gtfs_last_modified=version,
                data_dir=vdir,
                source="prebuilt",
                cleanup_on_retire=True,
            )

        snap1 = make_snap("v_initial", "Bastille")
        snap2 = make_snap("v_refreshed", "Nation")

        refresh_calls = {"count": 0}

        def fake_refresh(current):
            refresh_calls["count"] += 1
            if refresh_calls["count"] == 1:
                raise RuntimeError("Erreur réseau GitHub simulée")
            if refresh_calls["count"] == 2:
                return "updated", snap2, None
            return "up_to_date", None, None

        main.app.state.dataset_manager = DatasetManager(
            refresh_interval_seconds=1,
            refresh_enabled=True,
            versions_dir=versions_dir,
        )

        try:
            with patch.object(config, "GTFS_REFRESH_ENABLED", True), \
                 patch.object(config, "GTFS_REFRESH_INTERVAL_SECONDS", 1), \
                 patch("main.load_initial_dataset", return_value=snap1), \
                 patch("main.refresh_dataset", side_effect=fake_refresh):
                with TestClient(main.app) as client:
                    # Attendre initialisation
                    for _ in range(50):
                        if client.get("/health").json()["graph_ready"]:
                            break
                        time.sleep(0.05)

                    stations = client.get("/api/stations").json()
                    self.assertIn("Bastille", {s["station_name"] for s in stations})

                    # Cycle 1 : échec simulé -> ancienne version conservée
                    self.assertEqual(main.run_dataset_refresh(main.app), "failed")
                    status_after_fail = client.get("/api/data/status").json()
                    self.assertEqual(status_after_fail["active_version"], "v_initial")
                    self.assertEqual(status_after_fail["last_refresh_status"], "failed")
                    self.assertIn("Erreur réseau GitHub simulée", status_after_fail["last_refresh_error"])

                    # Cycle 2 : succès -> bascule atomique sans redémarrage
                    self.assertEqual(main.run_dataset_refresh(main.app), "updated")
                    stations_after = client.get("/api/stations").json()
                    self.assertIn("Nation", {s["station_name"] for s in stations_after})
                    self.assertNotIn("Bastille", {s["station_name"] for s in stations_after})

                    status_after_ok = client.get("/api/data/status").json()
                    self.assertEqual(status_after_ok["active_version"], "v_refreshed")
                    self.assertEqual(status_after_ok["last_refresh_status"], "updated")
                    self.assertIsNone(status_after_ok["last_refresh_error"])
                    self.assertNotIn("schedule_db_path", status_after_ok)
                    self.assertFalse(os.path.exists(snap1.data_dir))

                    if not config.ENABLE_API_DOCS:
                        self.assertEqual(client.get("/docs").status_code, 404)
                        self.assertEqual(client.get("/redoc").status_code, 404)
                        self.assertEqual(client.get("/openapi.json").status_code, 404)
        finally:
            import shutil
            shutil.rmtree(tmp_root, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
