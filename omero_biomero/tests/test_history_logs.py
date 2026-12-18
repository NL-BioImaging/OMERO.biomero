# Copyright (c) 2026 the OMERO.biomero contributors.
# Licensed under the GNU Affero General Public License v3.0 or later; see the
# LICENSE file in the repository root.
"""Administrator log excerpts for imports and workflow runs, against real files in a temporary folder."""
import datetime
import json
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch
from uuid import uuid4

from django.test import RequestFactory, SimpleTestCase
from eventsourcing.application import AggregateNotFoundError

from omero_biomero import import_history, utils, workflow_history

OTHER_ORDER = str(uuid4())


def unwrapped(view):
    while hasattr(view, "__wrapped__"):
        view = view.__wrapped__
    return view


def conn_for(admin):
    conn = MagicMock()
    conn.isAdmin.return_value = admin
    return conn


class LogFolderCase(SimpleTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)

    def write(self, name, text):
        (self.folder / name).write_text(text, encoding="utf-8")


class LogHelperTests(LogFolderCase):
    def test_unset_or_missing_folder_means_no_logs(self):
        self.assertIsNone(utils.log_folder(""))
        with self.assertLogs("omero_biomero.utils", "WARNING"):
            self.assertIsNone(utils.log_folder(str(self.folder / "missing")))

    def test_only_names_matching_the_pattern_are_listed_and_links_out_are_refused(self):
        import re
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        (Path(outside.name) / "secret").write_text("secret", encoding="utf-8")
        self.write("cli.a.logs", "kept")
        self.write("cli.b.logs", "other order")
        try:
            os.symlink(Path(outside.name) / "secret", self.folder / "cli.c.logs")
        except (OSError, NotImplementedError):
            self.skipTest("symbolic links are not available")
        with self.assertLogs("omero_biomero.utils", "WARNING"):
            found = utils.matching_log_files(utils.log_folder(str(self.folder)), re.compile(r"cli\.[ac]\.logs"))
        self.assertEqual([name for name, _ in found], ["cli.a.logs"])

    def test_at_most_twenty_files_are_listed(self):
        import re
        for number in range(30):
            self.write(f"cli.{number:02}.logs", "x")
        found = utils.matching_log_files(utils.log_folder(str(self.folder)), re.compile(r"cli\..*"))
        self.assertEqual(len(found), utils.LOG_MAX_FILES)

    def test_tail_is_bounded_and_marked_truncated(self):
        self.write("big.logs", "a" * 1000 + "END")
        text, truncated = utils.read_log_tail(self.folder / "big.logs", 100)
        self.assertEqual((len(text), truncated, text[-3:]), (100, True, "END"))
        self.assertFalse(utils.read_log_tail(self.folder / "big.logs", 5000)[1])

    def test_only_lines_with_the_uuid_are_returned_from_the_scanned_tail(self):
        self.write("app.logs", "old line wanted\n" + "x" * 500 + "\nnoise\nline wanted\n")
        paths = [self.folder / "app.logs"]
        self.assertEqual(utils.log_lines_containing(paths, "wanted"), ("old line wanted\nline wanted", False))
        with patch.object(utils, "LOG_SCAN_MAX_BYTES", 50):
            self.assertEqual(utils.log_lines_containing(paths, "wanted"), ("line wanted", True))

    def test_collected_lines_are_capped(self):
        self.write("app.logs", "wanted " + "y" * 100 + "\n")
        with patch.object(utils, "LOG_FILE_MAX_BYTES", 20):
            text, truncated = utils.log_lines_containing([self.folder / "app.logs"], "wanted")
        self.assertEqual((len(text), truncated), (20, True))


class ImportLogTests(LogFolderCase):
    def setUp(self):
        super().setUp()
        self.order = str(uuid4())
        self.write(f"cli.{self.order}.logs", "converted ok")
        self.write(f"cli.{self.order}_attempt2.errs", "boom")
        self.write(f"cli.{OTHER_ORDER}.logs", "not mine")
        self.write("app.logs", f"{self.order} started\nunrelated\n{self.order} failed\n{OTHER_ORDER} other\n")

    def call(self, admin=True, found=True, folder=None):
        visible = patch.object(import_history, "_visible_order", return_value=[{}] if found else None)
        path = patch.object(import_history, "IMPORTER_LOGS_PATH", str(self.folder) if folder is None else folder)
        with visible, path:
            response = unwrapped(import_history.import_history_log)(
                RequestFactory().get("/"), self.order, conn=conn_for(admin))
        return response.status_code, json.loads(response.content)

    def test_member_is_refused(self):
        self.assertEqual(self.call(admin=False)[0], 403)

    def test_unknown_order_is_not_found(self):
        self.assertEqual(self.call(found=False)[0], 404)

    def test_unset_folder_says_logs_are_unavailable(self):
        self.assertEqual(self.call(folder=""), (200, {"available": False, "files": []}))

    def test_returns_the_orders_files_and_only_its_app_log_lines(self):
        status, data = self.call()
        self.assertEqual(status, 200)
        texts = {entry["name"]: entry["text"] for entry in data["files"]}
        self.assertEqual(texts, {
            f"cli.{self.order}.logs": "converted ok", f"cli.{self.order}_attempt2.errs": "boom",
            "app.logs": f"{self.order} started\n{self.order} failed"})

    def test_failure_is_generic_and_hides_the_path(self):
        with patch.object(import_history, "_import_log_excerpt", side_effect=OSError(str(self.folder))):
            with self.assertLogs("omero_biomero.import_history", "ERROR"):
                status, data = self.call()
        self.assertEqual((status, data), (503, {"error": "Logs are unavailable."}))


class WorkflowLogTests(LogFolderCase):
    def setUp(self):
        super().setUp()
        self.run_id = uuid4()
        for number in range(3, 23):
            self.write(f"biomero.log.{number}", "")
        self.write("biomero.log.10", f"{self.run_id} oldest\n")
        self.write("biomero.log.2", f"{self.run_id} older\n")
        self.write("biomero.log", f"{self.run_id} newest\nbiomero.detached.{uuid4()} someone else\n")

    def call(self, admin=True, folder=None, tracker_error=None):
        tracker = Mock()
        tracker.repository.get.side_effect = tracker_error
        path = patch.object(workflow_history, "WORKER_LOGS_PATH", str(self.folder) if folder is None else folder)
        with patch.object(workflow_history, "history_tracker") as factory, path:
            factory.return_value.__enter__.return_value = tracker
            response = unwrapped(workflow_history.workflow_history_log)(
                RequestFactory().get("/"), self.run_id, conn=conn_for(admin))
        return response.status_code, json.loads(response.content)

    def test_member_is_refused(self):
        self.assertEqual(self.call(admin=False)[0], 403)

    def test_unknown_run_is_not_found(self):
        self.assertEqual(self.call(tracker_error=AggregateNotFoundError())[0], 404)

    def test_unset_folder_says_logs_are_unavailable(self):
        self.assertEqual(self.call(folder=""), (200, {"available": False, "files": []}))

    def test_lines_of_the_run_come_in_time_order_across_rotated_files_by_number(self):
        status, data = self.call()
        self.assertEqual(status, 200)
        self.assertEqual(data["files"][0]["text"], f"{self.run_id} oldest\n{self.run_id} older\n{self.run_id} newest")

    def test_failure_is_generic_and_hides_the_path(self):
        with self.assertLogs("omero_biomero.workflow_history", "ERROR"):
            status, data = self.call(tracker_error=RuntimeError(str(self.folder)))
        self.assertEqual((status, data), (503, {"error": "Logs are unavailable."}))


class ScriptOutputTests(SimpleTestCase):
    """The launcher script's stdout and stderr, linked only when the run's ID is in the output."""

    def setUp(self):
        created_on = datetime.datetime(2026, 12, 18, 23, tzinfo=datetime.timezone.utc)
        self.run = SimpleNamespace(id=uuid4(), user=7, created_on=created_on)

    def conn(self, stdout_of_first_job, rows=None):
        """A session whose first job holds files 11 (stdout) and 12 (stderr); only file 11 has content."""
        def row(*values):
            return [SimpleNamespace(val=value) for value in values]
        contents = {11: stdout_of_first_job, 12: "", 21: "unrelated"}
        opened = {}
        conn = MagicMock()
        conn.getQueryService.return_value.projection.return_value = rows if rows is not None else [
            row(1, 11, "stdout"), row(1, 12, "stderr"), row(2, 21, "stdout")]
        store = conn.createRawFileStore.return_value
        store.setFileId.side_effect = lambda file_id, options: opened.update(current=file_id)
        store.size.side_effect = lambda: len(contents[opened["current"]])
        store.read.side_effect = lambda offset, size: contents[opened["current"]].encode()[offset:offset + size]
        return conn

    def test_job_with_the_runs_id_in_its_output_is_linked(self):
        files = workflow_history._script_output(self.conn(f"Queued detached workflow {self.run.id}"), self.run)
        self.assertEqual(files, [{"file_id": 11, "name": "stdout"}, {"file_id": 12, "name": "stderr"}])

    def test_the_run_id_is_looked_for_in_stdout_only(self):
        conn = self.conn("")
        conn.getQueryService.return_value.projection.return_value = [
            [SimpleNamespace(val=value) for value in (1, 12, "stderr")]]
        self.assertEqual(workflow_history._script_output(conn, self.run), [])

    def test_job_of_another_run_is_not_linked(self):
        self.assertEqual(workflow_history._script_output(self.conn("Queued detached workflow " + str(uuid4())), self.run), [])

    def test_query_is_scoped_to_the_owner_and_the_time_of_the_run(self):
        conn = self.conn("", rows=[])
        workflow_history._script_output(conn, self.run)
        query, params, _ = conn.getQueryService.return_value.projection.call_args.args
        self.assertIn("job.details.owner.id = :owner", query)
        self.assertEqual(params.map["owner"].val, 7)
        created_ms = int(self.run.created_on.timestamp() * 1000)
        slack = workflow_history.SCRIPT_JOB_SLACK_MS
        self.assertEqual((params.map["start"].val, params.map["end"].val), (created_ms - slack, created_ms + slack))
        self.assertEqual((params.map["stdout"].val, params.map["stderr"].val), ("stdout", "stderr"))

    def test_unreadable_output_gives_no_link(self):
        conn = self.conn("")
        conn.createRawFileStore.side_effect = RuntimeError("no access")
        with self.assertLogs("omero_biomero.workflow_history", "ERROR"):
            self.assertEqual(workflow_history._script_output(conn, self.run), [])
