"""The stored Slurm cluster check: status endpoint and the start gate.

Uses the real biomero cache functions on a throwaway SQLite database; the
OMERO script service is a stub that records ``runScript`` calls.
"""
import datetime
import json
import os
import tempfile
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from biomero.cluster_load import (
    ClusterSnapshot, FAILURE_AUTHENTICATION, FAILURE_OTHER,
    FAILURE_UNREACHABLE)
from biomero.database import (
    claim_cluster_snapshot_refresh, read_cluster_snapshot,
    store_cluster_snapshot)
from django.test import TestCase

from omero_biomero import cluster_status

CHECK = "SLURM_Cluster_Status.py"
SETTINGS = SimpleNamespace(timeout=10, interval=60)


def _raw(func_name):
    from omero_biomero import analyzer_views as av

    fn = getattr(av, func_name)
    while hasattr(fn, "__wrapped__"):
        fn = fn.__wrapped__
    return fn


def _snapshot(reachable=True, failure=None, versions=None):
    return ClusterSnapshot(
        reachable, failure,
        {"cellpose": ["v1.10.0", "v1.9.0"], "empty": []}
        if versions is None and reachable else (versions or {}),
        datetime.datetime.now(datetime.timezone.utc))


class _Script:
    def __init__(self, script_id, name):
        self.id, self.name = script_id, name

    def getName(self):
        return self.name


def _conn(scripts=("SLURM_Run_Workflow.py", CHECK), admin=False):
    svc = MagicMock()
    svc.getScripts.return_value = [
        _Script(40 + i, name) for i, name in enumerate(scripts)]
    conn = MagicMock()
    conn.getScriptService.return_value = svc
    conn.isAdmin.return_value = admin
    # A member of the group the session is in, which a run needs.
    conn.getEventContext.return_value = SimpleNamespace(groupId=3)
    conn.getGroupsMemberOf.return_value = [
        SimpleNamespace(getId=lambda: 3, getName=lambda: "lab")]
    return conn, svc


class ClusterStatusTestBase(TestCase):
    def setUp(self):
        handle, self.path = tempfile.mkstemp(suffix=".db")
        os.close(handle)
        env = patch.dict(os.environ, {
            "SQLALCHEMY_URL": f"sqlite:///{self.path}"})
        env.start()
        self.addCleanup(env.stop)
        settings = patch(
            "omero_biomero.cluster_status.SlurmClient"
            ".read_cluster_check_settings", return_value=SETTINGS)
        settings.start()
        self.addCleanup(settings.stop)

        def cleanup():
            for engine in cluster_status._engines.values():
                engine.dispose()
            cluster_status._engines.clear()
            os.unlink(self.path)
        self.addCleanup(cleanup)

    def store(self, snapshot, age=0):
        then = (datetime.datetime.now(datetime.timezone.utc)
                - datetime.timedelta(seconds=age))
        with cluster_status.snapshot_session() as session:
            store_cluster_snapshot(
                session, snapshot._replace(checked_at=then), now=then)

    def read(self, max_age=None):
        with cluster_status.snapshot_session() as session:
            return read_cluster_snapshot(session, max_age)


class StatusEndpointTests(ClusterStatusTestBase):
    def status(self, conn, refresh=False, expected=200):
        request = SimpleNamespace(
            method="GET", GET={"refresh": "1"} if refresh else {})
        response = _raw("get_slurm_status")(request, conn=conn)
        self.assertEqual(response.status_code, expected)
        return json.loads(response.content)

    def test_fresh_online_answers_from_the_row_without_a_check(self):
        self.store(_snapshot())
        conn, svc = _conn()
        data = self.status(conn)
        self.assertEqual(data["status"], "online")
        self.assertEqual(data["workflow_versions"], {"cellpose": {
            "available_versions": ["v1.10.0", "v1.9.0"],
            "latest_version": "v1.10.0"}})
        self.assertEqual(
            set(data), {"status", "message", "last_checked", "icon",
                        "intent", "workflow_versions", "capabilities"})
        self.assertEqual(data["last_checked"],
                         self.read().checked_at.isoformat())
        svc.runScript.assert_not_called()
        svc.getParams.assert_not_called()

    def test_fresh_offline_answers_at_once(self):
        self.store(_snapshot(False, FAILURE_UNREACHABLE))
        conn, svc = _conn()
        data = self.status(conn)
        self.assertEqual(data["status"], "offline")
        self.assertEqual(data["workflow_versions"], {})
        svc.runScript.assert_not_called()

    def test_failures_never_carry_raw_error_text(self):
        for failure, status in ((FAILURE_AUTHENTICATION, "offline"),
                                (FAILURE_OTHER, "unknown")):
            with self.subTest(failure=failure):
                self.store(_snapshot(False, failure))
                data = self.status(_conn()[0])
                self.assertEqual(data["status"], status)
                self.assertNotIn("Traceback", data["message"])

    def test_no_row_claims_starts_the_check_and_answers_checking(self):
        conn, svc = _conn()
        data = self.status(conn)
        self.assertEqual(data["status"], "checking")
        self.assertEqual(data["workflow_versions"], {})
        svc.runScript.assert_called_once_with(41, {}, None)
        svc.getParams.assert_not_called()

    def test_two_requests_start_one_check(self):
        conn, svc = _conn()
        self.assertEqual(self.status(conn)["status"], "checking")
        self.assertEqual(self.status(conn)["status"], "checking")
        self.assertEqual(svc.runScript.call_count, 1)

    def test_stale_online_row_is_served_and_refreshed_once(self):
        self.store(_snapshot(), age=120)
        conn, svc = _conn()
        self.assertEqual(self.status(conn)["status"], "online")
        self.assertEqual(self.status(conn)["status"], "online")
        self.assertEqual(svc.runScript.call_count, 1)

    def test_stale_offline_row_answers_checking_while_it_is_checked(self):
        self.store(_snapshot(False, FAILURE_UNREACHABLE), age=120)
        conn, svc = _conn()
        self.assertEqual(self.status(conn)["status"], "checking")
        self.assertEqual(svc.runScript.call_count, 1)

    def test_stored_result_ends_the_checking(self):
        conn, svc = _conn()
        self.assertEqual(self.status(conn)["status"], "checking")
        self.store(_snapshot())
        self.assertEqual(self.status(conn)["status"], "online")
        self.assertEqual(svc.runScript.call_count, 1)

    def test_an_unanswered_claim_is_taken_over_by_one_new_check(self):
        long_ago = (datetime.datetime.now(datetime.timezone.utc)
                    - datetime.timedelta(seconds=10 + cluster_status.START_MARGIN + 5))
        with cluster_status.snapshot_session() as session:
            claim_cluster_snapshot_refresh(session, 60, 40, now=long_ago)
        conn, svc = _conn()
        data = self.status(conn)
        self.assertEqual(data["status"], "checking")
        self.assertEqual(data["check_window"], 10 + cluster_status.START_MARGIN)
        self.assertEqual(svc.runScript.call_count, 1)
        self.assertEqual(self.status(conn)["status"], "checking")
        self.assertEqual(svc.runScript.call_count, 1)

    def test_a_young_claim_is_still_checking_and_starts_nothing(self):
        with cluster_status.snapshot_session() as session:
            claim_cluster_snapshot_refresh(session, 60, 40)
        conn, svc = _conn()
        self.assertEqual(self.status(conn)["status"], "checking")
        svc.runScript.assert_not_called()

    def test_refresh_starts_a_new_check_when_the_row_is_not_brand_new(self):
        self.store(_snapshot(), age=30)
        conn, svc = _conn()
        self.assertEqual(self.status(conn, refresh=True)["status"], "checking")
        self.assertEqual(svc.runScript.call_count, 1)
        # a second click while it runs starts nothing
        self.assertEqual(self.status(conn, refresh=True)["status"], "checking")
        self.assertEqual(svc.runScript.call_count, 1)

    def test_refresh_is_throttled_for_a_young_row(self):
        self.store(_snapshot(), age=1)
        conn, svc = _conn()
        self.assertEqual(self.status(conn, refresh=True)["status"], "online")
        svc.runScript.assert_not_called()

    def test_member_and_admin_get_the_same_answer(self):
        self.store(_snapshot())
        for admin in (False, True):
            with self.subTest(admin=admin):
                data = self.status(_conn(admin=admin)[0])
                self.assertEqual(data["status"], "online")

    def test_worker_without_the_check_script_gets_the_older_check(self):
        conn, svc = _conn(scripts=("SLURM_Run_Workflow.py",))
        svc.getParams.return_value = SimpleNamespace(inputs={})
        data = self.status(conn)
        self.assertEqual(data["status"], "online")
        svc.getParams.assert_called_once_with(40)
        svc.runScript.assert_not_called()

    def test_unreadable_tracking_database_falls_back(self):
        conn, svc = _conn()
        svc.getParams.return_value = SimpleNamespace(inputs={})
        with patch.dict(os.environ, {"SQLALCHEMY_URL":
                                     "sqlite:////nonexistent-dir/x/y.db"}):
            data = self.status(conn)
        self.assertEqual(data["status"], "online")
        svc.getParams.assert_called_once_with(40)

    def test_missing_tracking_configuration_falls_back(self):
        conn, svc = _conn()
        svc.getParams.return_value = SimpleNamespace(inputs={})
        with patch("omero_biomero.cluster_status.tracking_db_url",
                   return_value=None):
            data = self.status(conn)
        self.assertEqual(data["status"], "online")

    def test_failed_start_of_the_check_does_not_leak_the_error(self):
        conn, svc = _conn()
        svc.runScript.side_effect = RuntimeError("secret ice failure")
        svc.getParams.return_value = SimpleNamespace(inputs={})
        data = self.status(conn)
        self.assertNotIn("secret", json.dumps(data))

    def test_older_check_never_returns_raw_exception_text(self):
        conn, svc = _conn(scripts=("SLURM_Run_Workflow.py",))
        svc.getParams.side_effect = RuntimeError("password=hunter2 at /srv/x")
        data = self.status(conn)
        self.assertEqual(data["status"], "unknown")
        self.assertNotIn("hunter2", json.dumps(data))


class StartGateTests(ClusterStatusTestBase):
    def start(self, conn):
        params = {"IDs": [1], "Data_Type": "Image"}
        request = SimpleNamespace(method="POST", body=json.dumps(
            {"workflow_name": "wfA", "params": params}).encode(),
            session=type('S', (dict,), {'modified': False})())
        with patch("omero_biomero.analyzer_views.prepare_workflow_parameters",
                   lambda *a, **k: params):
            return _raw("run_workflow_script")(request, conn=conn)

    def test_start_is_refused_when_the_stored_check_says_unreachable(self):
        for failure in (FAILURE_UNREACHABLE, FAILURE_AUTHENTICATION):
            with self.subTest(failure=failure):
                self.store(_snapshot(False, failure))
                conn, svc = _conn(scripts=("SLURM_Run_Workflow.py", CHECK))
                response = self.start(conn)
                self.assertEqual(response.status_code, 503)
                self.assertIn("cannot be reached", json.loads(response.content)["error"])
                run_calls = [c for c in svc.runScript.call_args_list
                             if c.args[0] == 40]
                self.assertEqual(run_calls, [])

    def test_refusal_is_a_change_event_that_starts_one_new_check(self):
        self.store(_snapshot(False, FAILURE_UNREACHABLE))
        conn, svc = _conn()
        self.assertEqual(self.start(conn).status_code, 503)
        self.assertTrue(self.read(60).stale)
        self.assertEqual(svc.runScript.call_count, 1)
        self.assertEqual(svc.runScript.call_args.args[0], 41)
        # repeated attempts collapse into that check, and stay refused
        self.assertEqual(self.start(conn).status_code, 503)
        self.assertEqual(svc.runScript.call_count, 1)

    def test_online_missing_and_unreadable_checks_do_not_block(self):
        conn, svc = _conn()
        for prepare in ("online", "missing", "unreadable"):
            with self.subTest(prepare=prepare):
                if prepare == "online":
                    self.store(_snapshot())
                if prepare == "unreadable":
                    patcher = patch(
                        "omero_biomero.cluster_status.tracking_db_url",
                        return_value=None)
                    patcher.start()
                    self.addCleanup(patcher.stop)
                self.assertIsNone(cluster_status.refuse_start_message(svc))

    def test_gate_is_for_every_user_and_the_start_goes_through_when_online(self):
        self.store(_snapshot())
        conn, svc = _conn(admin=False)
        proc = MagicMock()
        svc.runScript.return_value = proc
        response = self.start(conn)
        self.assertEqual(response.status_code, 200)

    def test_other_failures_and_a_worker_without_the_script_do_not_block(self):
        self.store(_snapshot(False, FAILURE_OTHER))
        conn, svc = _conn()
        self.assertIsNone(cluster_status.refuse_start_message(svc))
        self.store(_snapshot(False, FAILURE_UNREACHABLE))
        conn, svc = _conn(scripts=("SLURM_Run_Workflow.py",))
        self.assertIsNone(cluster_status.refuse_start_message(svc))
        self.assertFalse(self.read(60).stale)

    def test_admin_is_refused_too(self):
        self.store(_snapshot(False, FAILURE_UNREACHABLE))
        self.assertEqual(self.start(_conn(admin=True)[0]).status_code, 503)


class MarkStaleTests(ClusterStatusTestBase):
    def test_mark_stale_keeps_the_last_answer_and_never_raises(self):
        self.store(_snapshot())
        cluster_status.mark_stale()
        snapshot = self.read(60)
        self.assertTrue(snapshot.stale)
        self.assertTrue(snapshot.reachable)
        with patch("omero_biomero.cluster_status.tracking_db_url",
                   return_value=None):
            cluster_status.mark_stale()
