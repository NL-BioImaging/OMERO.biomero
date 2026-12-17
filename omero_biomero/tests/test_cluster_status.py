# Copyright (c) 2026 the OMERO.biomero contributors.
# Licensed under the GNU Affero General Public License v3.0 or later; see the
# LICENSE file in the repository root.
"""Tests for the stored Slurm cluster status (traffic-jam indicator)."""

from datetime import datetime, timedelta, timezone
import json
import os
import shutil
import tempfile
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from biomero import constants
from biomero.database import (
    Base,
    ClusterStatus,
    read_cluster_status,
    store_cluster_status,
)
from biomero.slurm_client import ClusterStatusSettings
from django.test import TestCase
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from omero_biomero import analyzer_views as av
from omero_biomero import cluster_status

INTERVAL = 60
QUEUE_LOAD = {
    "cpu": {"partition": "normal", "available": True, "nodes_idle": 2,
            "nodes_total": 3, "cpus_idle": 14, "cpus_total": 24,
            "pending_jobs": 1},
    "gpu": None,
    "gres": [{"gres": "gpu:a100", "free": 3, "total": 8, "requested": True}],
}


def _raw(view):
    while hasattr(view, "__wrapped__"):
        view = view.__wrapped__
    return view


class _Script:
    def __init__(self, script_id, name):
        self.id = script_id
        self.name = name

    def getName(self):
        return self.name


class ClusterStatusTests(TestCase):
    def setUp(self):
        directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, directory, ignore_errors=True)
        self.url = "sqlite:///" + os.path.join(directory, "tracking.db")
        self.engine = create_engine(self.url)
        self.addCleanup(self.engine.dispose)
        patches = [
            patch.dict(os.environ, {"SQLALCHEMY_URL": self.url}),
            patch.object(cluster_status, "_engines", {}),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(self._dispose_view_engines)
        self.settings(INTERVAL)

    def _dispose_view_engines(self):
        for engine in cluster_status._engines.values():
            engine.dispose()

    def settings(self, interval):
        patcher = patch.object(
            cluster_status.SlurmClient, "read_cluster_status_settings",
            return_value=ClusterStatusSettings(interval, 30))
        patcher.start()
        self.addCleanup(patcher.stop)

    def store(self, age_seconds=5, reachable=True, versions=None,
              queue_load=QUEUE_LOAD):
        Base.metadata.create_all(self.engine)
        status = ClusterStatus(
            reachable=reachable,
            checked_at=datetime.now(timezone.utc)
            - timedelta(seconds=age_seconds),
            workflow_versions=(versions if versions is not None
                               else {"cellpose": ["v1.2", "v1.1"],
                                     "stardist": []}),
            queue_load=queue_load if reachable else None)
        with Session(self.engine) as session:
            store_cluster_status(session, status, retention_days=0)
        return status

    def conn(self, scripts=None):
        service = MagicMock()
        service.getScripts.return_value = scripts if scripts is not None else [
            _Script(42, constants.RUN_WF_SCRIPT)]
        service.getParams.return_value = SimpleNamespace(inputs={})
        conn = MagicMock()
        conn.getScriptService.return_value = service
        return conn, service

    def status(self, conn):
        response = _raw(av.get_slurm_status)(
            SimpleNamespace(method="GET"), conn=conn)
        self.assertEqual(response.status_code, 200)
        return json.loads(response.content)

    def refresh(self):
        response = _raw(av.request_slurm_status_refresh)(
            SimpleNamespace(method="POST"))
        self.assertEqual(response.status_code, 200)
        return json.loads(response.content)["requested"]

    # --- status ---
    def test_a_current_stored_status_answers_without_loading_the_script(self):
        stored = self.store()
        conn, service = self.conn()

        data = self.status(conn)

        service.getParams.assert_not_called()
        self.assertEqual(data["status"], "online")
        self.assertTrue(data["stored"])
        self.assertEqual(data["last_checked"], stored.checked_at.isoformat())
        self.assertEqual(data["workflow_versions"], {"cellpose": {
            "available_versions": ["v1.2", "v1.1"],
            "latest_version": "v1.2"}})
        self.assertEqual(data["message"],
                         "SLURM cluster is available. 1 workflows ready.")
        self.assertEqual(data["queue_load"], QUEUE_LOAD)
        self.assertIn("roi_postprocessing", data["capabilities"])

    def test_a_stored_offline_cluster_is_reported_offline(self):
        self.store(reachable=False)
        conn, service = self.conn()

        data = self.status(conn)

        service.getParams.assert_not_called()
        self.assertEqual(data["status"], "offline")
        self.assertEqual(data["intent"], "danger")
        self.assertEqual(data["workflow_versions"], {})
        self.assertIsNone(data["queue_load"])

    def test_unknown_queue_load_passes_through_as_null(self):
        self.store(queue_load=None)

        self.assertIsNone(self.status(self.conn()[0])["queue_load"])

    def assert_falls_back_to_the_script(self):
        conn, service = self.conn()
        data = self.status(conn)
        service.getParams.assert_called_once_with(42)
        self.assertEqual(data["status"], "online")
        self.assertNotIn("stored", data)
        self.assertNotIn("queue_load", data)

    def test_checks_off_fall_back_to_the_script(self):
        self.store()
        self.settings(None)
        self.assert_falls_back_to_the_script()

    def test_no_status_table_falls_back_to_the_script(self):
        # A worker whose BIOMERO has no cluster status yet.
        self.assert_falls_back_to_the_script()

    def test_nothing_stored_falls_back_to_the_script(self):
        Base.metadata.create_all(self.engine)
        self.assert_falls_back_to_the_script()

    def test_a_status_older_than_three_intervals_falls_back(self):
        self.store(age_seconds=3 * INTERVAL + 5)
        self.assert_falls_back_to_the_script()

    def test_the_fallback_reads_versions_from_the_script_parameters(self):
        def rlist(*values):
            return SimpleNamespace(_val=[SimpleNamespace(_val=value)
                                         for value in values])

        conn, service = self.conn()
        service.getParams.return_value = SimpleNamespace(inputs={
            "cellpose_Version": SimpleNamespace(values=rlist("v2", "v1")),
            "stardist_Version": SimpleNamespace(values=None),
            "cellpose": SimpleNamespace(values=None),
        })
        self.settings(None)

        data = self.status(conn)

        self.assertEqual(data["workflow_versions"], {"cellpose": {
            "available_versions": ["v2", "v1"], "latest_version": "v2"}})

    def test_unreadable_database_falls_back_with_a_warning(self):
        with patch.object(cluster_status, "tracking_database_url",
                          side_effect=RuntimeError("not configured")), \
                self.assertLogs(cluster_status.logger, "WARNING") as logs:
            self.assert_falls_back_to_the_script()
        self.assertIn("checking the run-workflow script instead",
                      logs.output[0])

    def test_unreadable_settings_fall_back_with_a_warning(self):
        with patch.object(
                cluster_status.SlurmClient, "read_cluster_status_settings",
                side_effect=OSError("config unreadable")), \
                self.assertLogs(cluster_status.logger, "WARNING"):
            self.assert_falls_back_to_the_script()

    def test_a_missing_run_workflow_script_is_still_reported(self):
        self.store()
        conn, service = self.conn(scripts=[])

        data = self.status(conn)

        self.assertEqual(data["status"], "offline")
        self.assertIn(constants.RUN_WF_SCRIPT, data["message"])

    # --- refresh request ---
    def test_refresh_is_stored_for_the_worker(self):
        self.store(age_seconds=30)

        self.assertTrue(self.refresh())

        with Session(self.engine) as session:
            self.assertIsNotNone(
                read_cluster_status(session).refresh_requested_at)

    def test_refresh_right_after_a_check_is_ignored(self):
        self.store(age_seconds=1)

        self.assertFalse(self.refresh())

    def test_refresh_without_a_stored_status_is_ignored(self):
        Base.metadata.create_all(self.engine)

        self.assertFalse(self.refresh())

    def test_refresh_while_checks_are_off_is_ignored(self):
        self.store(age_seconds=30)
        self.settings(None)

        self.assertFalse(self.refresh())

    def test_refresh_without_a_status_table_is_ignored(self):
        # A worker whose BIOMERO has no cluster status yet.
        self.assertFalse(self.refresh())

    def test_refresh_failure_is_reported_as_not_requested(self):
        with patch.object(cluster_status, "tracking_database_url",
                          side_effect=RuntimeError("not configured")), \
                self.assertLogs(cluster_status.logger, "WARNING"):
            self.assertFalse(self.refresh())

    def test_the_session_reuses_one_engine_per_database(self):
        with cluster_status.tracking_session():
            pass
        with cluster_status.tracking_session():
            pass

        self.assertEqual(list(cluster_status._engines), [self.url])
