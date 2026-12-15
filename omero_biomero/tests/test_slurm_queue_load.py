# Copyright (c) 2026 the OMERO.biomero contributors.
# Licensed under the GNU Affero General Public License v3.0 or later; see the
# LICENSE file in the repository root.
"""Tests for the Slurm queue load endpoint (GET api/analyzer/slurm/queue/)."""

import configparser
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from biomero import constants
from django.test import TestCase
from omero.rtypes import rint, rstring

from omero_biomero import analyzer_views as av

CPU_LOAD = {
    "partition": "normal", "available": True, "nodes_idle": 2,
    "nodes_total": 3, "cpus_idle": 14, "cpus_total": 24, "pending_jobs": 1,
}
GPU_LOAD = {
    "partition": "gpu", "available": True, "nodes_idle": 0,
    "nodes_total": 1, "cpus_idle": 4, "cpus_total": 8, "pending_jobs": 14,
}
QUEUE_LOAD_SCRIPT_ID = 7


def _view():
    fn = av.get_slurm_queue_load
    while hasattr(fn, "__wrapped__"):
        fn = fn.__wrapped__
    return fn


def _config(value):
    config = configparser.ConfigParser()
    if value is not None:
        config["UI"] = {"show_slurm_queue_load": value}
    return config


class _Script:
    def __init__(self, script_id, name):
        self.id = rint(script_id)
        self.name = name

    def getName(self):
        return rstring(self.name)


class _Process:
    """An OMERO script process that finishes after ``polls_until_done`` polls.

    ``poll()`` returns None while the script runs and its return code after,
    like omero.grid.ScriptProcess; more than ``poll_budget`` polls fail the
    test instead of hanging it.
    """

    def __init__(self, output, polls_until_done=1, poll_budget=20):
        self.output = output
        self.polls_left = polls_until_done
        self.poll_budget = poll_budget
        self.closed = False

    def poll(self):
        self.poll_budget -= 1
        if self.poll_budget < 0:
            raise AssertionError("polled past the call budget")
        if self.polls_left > 0:
            self.polls_left -= 1
            return None
        return rint(0)

    def getResults(self, wait_seconds):
        if self.output is None:
            return {}
        return {constants.queue_load.OUTPUT: rstring(self.output)}

    def close(self, detach):
        self.closed = True


class _Clock:
    """Stands in for the time module: each sleep advances monotonic time."""

    def __init__(self):
        self.now = 0.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class SlurmQueueLoadTests(TestCase):
    def setUp(self):
        av._queue_load_cache.clear()
        self.addCleanup(av._queue_load_cache.clear)
        self.clock = _Clock()
        patcher = patch.object(av, "time", self.clock)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _conn(self, process=None, scripts=None):
        script_service = MagicMock()
        script_service.getScripts.return_value = scripts if scripts is not None else [
            _Script(1, constants.RUN_WF_SCRIPT),
            _Script(QUEUE_LOAD_SCRIPT_ID, constants.QUEUE_LOAD_SCRIPT),
        ]
        script_service.runScript.return_value = process
        conn = MagicMock()
        conn.getScriptService.return_value = script_service
        return conn, script_service

    def _get(self, conn, enabled="true"):
        with patch.object(av.SlurmClient, "load_config",
                          return_value=_config(enabled)):
            response = _view()(SimpleNamespace(method="GET"), conn=conn)
        self.assertEqual(response.status_code, 200)
        return json.loads(response.content)

    def test_policy_is_off_unless_explicitly_true(self):
        cases = [(None, False), ("", False), ("false", False),
                 ("invalid", False), ("true", True), ("yes", True)]
        for configured, expected in cases:
            with self.subTest(configured=configured), patch.object(
                    av.SlurmClient, "load_config",
                    return_value=_config(configured)):
                self.assertIs(av.slurm_queue_load_enabled(), expected)

    def test_missing_or_empty_policy_is_off_without_a_warning(self):
        for configured in (None, ""):
            with self.subTest(configured=configured), patch.object(
                    av.SlurmClient, "load_config",
                    return_value=_config(configured)), self.assertNoLogs(
                    av.logger, level="WARNING"):
                self.assertIs(av.slurm_queue_load_enabled(), False)

    def test_disabled_answers_without_running_the_script(self):
        for configured in (None, "", "false"):
            with self.subTest(configured=configured):
                conn, script_service = self._conn()

                self.assertEqual(self._get(conn, configured), {"enabled": False})
                script_service.getScripts.assert_not_called()

    def test_reports_cpu_and_gpu_load_from_the_script(self):
        process = _Process(json.dumps({"cpu": CPU_LOAD, "gpu": GPU_LOAD}),
                           polls_until_done=3)
        conn, script_service = self._conn(process)

        data = self._get(conn)

        self.assertEqual(data["cpu"], CPU_LOAD)
        self.assertEqual(data["gpu"], GPU_LOAD)
        self.assertTrue(data["enabled"])
        self.assertTrue(data["available"])
        self.assertIn("checked_at", data)
        script_service.runScript.assert_called_once_with(
            QUEUE_LOAD_SCRIPT_ID, {}, None)
        self.assertTrue(process.closed)

    def test_no_gpu_partition_passes_through_as_null(self):
        conn, _ = self._conn(_Process(json.dumps({"cpu": CPU_LOAD, "gpu": None})))

        data = self._get(conn)

        self.assertEqual(data["cpu"], CPU_LOAD)
        self.assertIsNone(data["gpu"])

    def test_later_requests_reuse_the_cached_load(self):
        conn, script_service = self._conn(
            _Process(json.dumps({"cpu": CPU_LOAD, "gpu": GPU_LOAD})))

        first = self._get(conn)
        second = self._get(conn)

        self.assertEqual(first, second)
        script_service.runScript.assert_called_once()

    def test_missing_script_is_reported_and_not_retried_on_every_request(self):
        conn, script_service = self._conn(
            scripts=[_Script(1, constants.RUN_WF_SCRIPT)])

        data = self._get(conn)
        self._get(conn)

        self.assertEqual(data, {
            "enabled": True, "available": False,
            "reason": "The Slurm queue load script is not installed."})
        script_service.getScripts.assert_called_once()
        script_service.runScript.assert_not_called()

    def test_slow_script_times_out_and_is_released(self):
        process = _Process("{}", polls_until_done=10_000, poll_budget=1_000)
        conn, _ = self._conn(process)

        data = self._get(conn)

        self.assertFalse(data["available"])
        self.assertEqual(data["reason"], "The Slurm queue did not answer in time.")
        self.assertGreaterEqual(self.clock.now, av.QUEUE_LOAD_SCRIPT_TIMEOUT_SECONDS)
        self.assertTrue(process.closed)

    def test_unreadable_output_is_reported_without_details(self):
        outputs = [None, "not json", "[]", json.dumps({"cpu": "busy"})]
        for output in outputs:
            with self.subTest(output=output):
                av._queue_load_cache.clear()
                conn, _ = self._conn(_Process(output))

                self.assertEqual(self._get(conn), {
                    "enabled": True, "available": False,
                    "reason": "The Slurm queue could not be read."})

    def test_script_failure_is_sanitized_and_releases_the_lock(self):
        conn, script_service = self._conn()
        script_service.runScript.side_effect = RuntimeError(
            "ssh://secret-host/private/path refused")

        data = self._get(conn)

        self.assertEqual(data["reason"], "The Slurm queue could not be read.")
        self.assertNotIn("secret-host", json.dumps(data))
        self.assertIsNone(av._queue_load_cache.get(av.QUEUE_LOAD_LOCK_KEY))

    def test_a_successful_read_becomes_the_last_known_load(self):
        conn, _ = self._conn(
            _Process(json.dumps({"cpu": CPU_LOAD, "gpu": GPU_LOAD})))

        data = self._get(conn)

        self.assertEqual(av._queue_load_cache.get(av.QUEUE_LOAD_STALE_KEY), data)

    def test_a_failed_read_keeps_the_last_known_load(self):
        last_known = {"enabled": True, "available": True, "cpu": CPU_LOAD,
                      "gpu": None, "checked_at": "earlier"}
        av._queue_load_cache.set(av.QUEUE_LOAD_STALE_KEY, last_known, None)
        conn, _ = self._conn(_Process("not json"))

        self.assertFalse(self._get(conn)["available"])
        self.assertEqual(
            av._queue_load_cache.get(av.QUEUE_LOAD_STALE_KEY), last_known)

    def test_concurrent_request_gets_last_known_load_while_another_reads(self):
        last_known = {"enabled": True, "available": True, "cpu": CPU_LOAD,
                      "gpu": None, "checked_at": "earlier"}
        av._queue_load_cache.set(av.QUEUE_LOAD_STALE_KEY, last_known, None)
        av._queue_load_cache.add(av.QUEUE_LOAD_LOCK_KEY, True, 60)
        conn, script_service = self._conn()

        self.assertEqual(self._get(conn), last_known)
        script_service.runScript.assert_not_called()

    def test_concurrent_first_request_says_it_is_checking(self):
        av._queue_load_cache.add(av.QUEUE_LOAD_LOCK_KEY, True, 60)
        conn, script_service = self._conn()

        data = self._get(conn)

        self.assertTrue(data["checking"])
        self.assertFalse(data["available"])
        script_service.runScript.assert_not_called()
