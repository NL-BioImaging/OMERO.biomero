# Copyright (c) 2026 the OMERO.biomero contributors.
# Licensed under the GNU Affero General Public License v3.0 or later; see the
# LICENSE file in the repository root.
"""Administrator log excerpts for imports and workflow runs, against real files in a temporary folder."""
import datetime
import json
import os
import re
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
        self.assertIsNone(utils.log_folder("", "SETTING_A"))
        with self.assertLogs("omero_biomero.utils", "WARNING") as logged:
            self.assertIsNone(utils.log_folder(str(self.folder / "missing"), "BIOMERO_WORKER_LOGS_PATH"))
        self.assertIn("BIOMERO_WORKER_LOGS_PATH", logged.output[0])
        self.assertNotIn("missing", logged.output[0])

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
            found = utils.matching_log_files(utils.log_folder(str(self.folder), "X"), re.compile(r"cli\.[ac]\.logs"))
        self.assertEqual([name for name, _ in found], ["cli.a.logs"])

    def test_at_most_twenty_files_are_listed(self):
        import re
        for number in range(30):
            self.write(f"cli.{number:02}.logs", "x")
        found = utils.matching_log_files(utils.log_folder(str(self.folder), "X"), re.compile(r"cli\..*"))
        self.assertEqual(len(found), utils.LOG_MAX_FILES)

    def test_tail_is_bounded_and_marked_truncated(self):
        self.write("big.logs", "a" * 1000 + "END")
        text, truncated = utils.read_log_tail(self.folder / "big.logs", 100)
        self.assertEqual((len(text), truncated, text[-3:]), (100, True, "END"))
        self.assertFalse(utils.read_log_tail(self.folder / "big.logs", 5000)[1])


def stamp(moment, text):
    return f"{moment:%Y-%m-%d %H:%M:%S},123 DEBUG [x] {text}\n"


T0 = datetime.datetime(2026, 12, 18, 10, 0, 0)


def minutes(count):
    return T0 + datetime.timedelta(minutes=count)


class CountingFile:
    """Wraps a binary file and adds up the bytes handed out."""
    total = 0

    def __init__(self, handle):
        self.handle = handle

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.handle.close()

    def __getattr__(self, name):
        return getattr(self.handle, name)

    def read(self, *args):
        data = self.handle.read(*args)
        CountingFile.total += len(data)
        return data

    def readline(self, *args):
        data = self.handle.readline(*args)
        CountingFile.total += len(data)
        return data


class TimeRangeLogTests(LogFolderCase):
    def write_minutes(self, name, first, last, wanted=(), filler="filler"):
        """One line per minute from first to last; the wanted minutes also carry the needle."""
        with open(self.folder / name, "w", encoding="utf-8") as log_file:
            for number in range(first, last):
                log_file.write(stamp(minutes(number), f"{filler} NEEDLE {number}" if number in wanted else filler))

    def search(self, names, start, end, needle="NEEDLE"):
        return utils.log_lines_for_run([self.folder / name for name in names], needle, minutes(start), minutes(end) if end is not None else None)

    def test_an_old_run_is_found_in_a_log_far_larger_than_the_scan_budget(self):
        self.write_minutes("biomero.log", 0, 4000, wanted={30, 31})
        with patch.object(utils, "LOG_SCAN_MAX_BYTES", 20_000), patch.object(utils, "LOG_PROBE_BYTES", 2_000):
            self.assertGreater((self.folder / "biomero.log").stat().st_size, 100_000)
            found = self.search(["biomero.log"], 30, 31)
        self.assertEqual([line.split()[-1] for line in found.text.splitlines()], ["30", "31"])
        self.assertFalse(found.limited)

    def test_the_files_are_chosen_by_the_time_they_cover_and_read_oldest_first(self):
        self.write_minutes("biomero.log.2", 0, 100, wanted={10})
        self.write_minutes("biomero.log.1", 100, 200, wanted={150, 199})
        self.write_minutes("biomero.log", 200, 300, wanted={250})
        found = self.search(["biomero.log", "biomero.log.1", "biomero.log.2"], 148, 199)
        self.assertEqual([line.split()[-1] for line in found.text.splitlines()], ["150", "199"])

    def test_a_run_spanning_two_files_gets_lines_from_both_in_time_order(self):
        self.write_minutes("biomero.log.1", 0, 100, wanted={98})
        self.write_minutes("biomero.log", 100, 200, wanted={101})
        found = self.search(["biomero.log", "biomero.log.1"], 97, 102)
        self.assertEqual([line.split()[-1] for line in found.text.splitlines()], ["98", "101"])

    def test_a_running_run_reads_to_the_end_of_the_log(self):
        self.write_minutes("biomero.log", 0, 100, wanted={5, 99})
        found = self.search(["biomero.log"], 4, None)
        self.assertEqual([line.split()[-1] for line in found.text.splitlines()], ["5", "99"])
        self.assertIn("now", found.searched)

    def test_lines_outside_the_runs_time_range_are_left_out(self):
        self.write_minutes("biomero.log", 0, 100, wanted={5, 50, 95})
        found = self.search(["biomero.log"], 40, 60)
        self.assertEqual([line.split()[-1] for line in found.text.splitlines()], ["50"])

    def test_continuation_lines_without_a_time_stay_with_their_entry(self):
        self.write("biomero.log", stamp(minutes(1), "before") + stamp(minutes(30), "start NEEDLE") +
                   "NEEDLE continued\nplain\n" + stamp(minutes(31), "next"))
        found = self.search(["biomero.log"], 30, 31)
        self.assertEqual(found.text.splitlines()[1:], ["NEEDLE continued"])

    def test_reads_stay_bounded_for_a_run_deep_in_a_large_file(self):
        self.write_minutes("biomero.log", 0, 20000, wanted={15000})
        size = (self.folder / "biomero.log").stat().st_size
        CountingFile.total = 0
        real_open = open
        with patch.object(utils, "open", lambda path, mode: CountingFile(real_open(path, mode)), create=True), \
                patch.object(utils, "LOG_PROBE_BYTES", 2_000):
            found = self.search(["biomero.log"], 15000, 15001)
        self.assertEqual(found.text.count("NEEDLE"), 1)
        self.assertLess(CountingFile.total, size // 20)

    def test_the_scan_budget_bounds_the_reading_and_says_the_search_was_limited(self):
        self.write_minutes("biomero.log", 0, 2000, wanted={1900})
        with patch.object(utils, "LOG_SCAN_MAX_BYTES", 5_000):
            found = self.search(["biomero.log"], 10, None)
        self.assertEqual((found.text, found.limited), ("", True))

    def test_a_run_older_than_the_oldest_kept_file_is_reported_as_limited(self):
        self.write_minutes("biomero.log", 100, 200, wanted={150})
        found = self.search(["biomero.log"], 10, 20)
        self.assertEqual((found.text, found.limited), ("", True))
        self.assertIn("2026-12-18", found.searched)

    def test_a_run_just_after_the_start_of_the_oldest_file_is_not_reported_as_limited(self):
        self.write_minutes("biomero.log", 0, 100, wanted={3})
        found = self.search(["biomero.log"], 2, 5)
        self.assertEqual((found.text.count("NEEDLE"), found.limited), (1, False))

    def test_a_very_long_line_is_not_returned_as_a_headless_fragment(self):
        self.write("biomero.log", stamp(minutes(1), "x" * 3000) + stamp(minutes(2), "NEEDLE short"))
        with patch.object(utils, "LOG_PROBE_BYTES", 1000):
            found = self.search(["biomero.log"], 1, 3)
        self.assertEqual(found.text.splitlines(), [stamp(minutes(2), "NEEDLE short").strip()])

    def write_with_untimed_stretch(self, stretch_bytes, wanted, head=200, tail=60):
        """Timestamped minutes, then a long stretch of lines with no timestamp, then timestamped minutes."""
        with open(self.folder / "app.logs", "w", encoding="utf-8") as log_file:
            for number in range(head):
                log_file.write(stamp(minutes(number), f"NEEDLE {number}" if number in wanted else "filler"))
            for _ in range(stretch_bytes // 100):
                log_file.write("    continuation of a long entry " + "c" * 70 + "\n")
            for number in range(head, head + tail):
                log_file.write(stamp(minutes(number), f"NEEDLE {number}" if number in wanted else "filler"))

    def test_recent_lines_are_found_after_a_long_stretch_without_timestamps(self):
        self.write_with_untimed_stretch(300_000, wanted={255, 256})
        size = (self.folder / "app.logs").stat().st_size
        with patch.object(utils, "LOG_SCAN_MAX_BYTES", 50_000), patch.object(utils, "LOG_PROBE_BYTES", 2_000), \
                patch.object(utils, "LOG_FORWARD_BYTES", 8_000):
            self.assertGreater(size, 6 * utils.LOG_SCAN_MAX_BYTES)
            found = self.search(["app.logs"], 254, 257)
        self.assertEqual([line.split()[-1] for line in found.text.splitlines()], ["255", "256"])
        self.assertFalse(found.limited)

    def test_a_short_stretch_without_timestamps_is_read_past_to_the_next_timestamp(self):
        self.write_with_untimed_stretch(6_000, wanted={30, 255}, head=200)
        with patch.object(utils, "LOG_PROBE_BYTES", 2_000), patch.object(utils, "LOG_FORWARD_BYTES", 8_000), \
                patch.object(utils, "LOG_SCAN_MAX_BYTES", 5_000):
            found = self.search(["app.logs"], 254, 257)
            with open(self.folder / "app.logs", "rb") as log_file:
                reliable = utils._seek_to_time(log_file, (self.folder / "app.logs").stat().st_size, minutes(249))[1]
        self.assertEqual([line.split()[-1] for line in found.text.splitlines()], ["255"])
        self.assertTrue(reliable)
        self.assertFalse(found.limited)

    def test_an_early_run_before_a_long_untimed_stretch_is_still_found(self):
        self.write_with_untimed_stretch(300_000, wanted={30, 255})
        with patch.object(utils, "LOG_SCAN_MAX_BYTES", 50_000), patch.object(utils, "LOG_PROBE_BYTES", 2_000), \
                patch.object(utils, "LOG_FORWARD_BYTES", 8_000):
            found = self.search(["app.logs"], 29, 31)
        self.assertEqual([line.split()[-1] for line in found.text.splitlines()], ["30"])

    def test_a_run_in_the_unread_middle_of_the_file_is_reported_as_limited(self):
        self.write_with_untimed_stretch(300_000, wanted={150, 255}, head=400, tail=60)
        with patch.object(utils, "LOG_SCAN_MAX_BYTES", 12_000), patch.object(utils, "LOG_PROBE_BYTES", 2_000), \
                patch.object(utils, "LOG_FORWARD_BYTES", 8_000):
            found = self.search(["app.logs"], 149, 151)
        self.assertTrue(found.limited)

    def test_the_tail_read_stops_at_the_end_of_the_runs_time_range(self):
        self.write_with_untimed_stretch(300_000, wanted={255, 290}, tail=100)
        with patch.object(utils, "LOG_SCAN_MAX_BYTES", 50_000), patch.object(utils, "LOG_PROBE_BYTES", 2_000), \
                patch.object(utils, "LOG_FORWARD_BYTES", 8_000):
            found = self.search(["app.logs"], 254, 256)
        self.assertEqual([line.split()[-1] for line in found.text.splitlines()], ["255"])

    def test_a_probe_in_an_untimed_stretch_reads_on_to_the_next_timestamp_within_the_bound(self):
        self.write_with_untimed_stretch(6_000, wanted=set())
        stretch_middle = 200 * len(stamp(minutes(0), "filler")) + 3_000
        with patch.object(utils, "LOG_PROBE_BYTES", 2_000), patch.object(utils, "LOG_FORWARD_BYTES", 8_000), \
                open(self.folder / "app.logs", "rb") as log_file:
            self.assertEqual(utils._first_time_from(log_file, stretch_middle), minutes(200).replace(microsecond=123000))
            with patch.object(utils, "LOG_FORWARD_BYTES", 2_500):
                self.assertIsNone(utils._first_time_from(log_file, stretch_middle))

    def test_a_file_without_any_timestamp_finds_nothing_and_is_reported_as_limited(self):
        self.write("app.logs", "".join(f"plain NEEDLE line {number}\n" for number in range(500)))
        with patch.object(utils, "LOG_PROBE_BYTES", 1_000), patch.object(utils, "LOG_FORWARD_BYTES", 4_000):
            found = self.search(["app.logs"], 0, 10)
        self.assertEqual((found.text, found.limited), ("", True))

    def test_collected_lines_are_capped_to_the_most_recent(self):
        self.write_minutes("biomero.log", 0, 50, wanted=set(range(50)), filler="y" * 100)
        with patch.object(utils, "LOG_FILE_MAX_BYTES", 300):
            found = self.search(["biomero.log"], 0, 50)
        self.assertEqual((len(found.text), found.truncated), (300, True))
        self.assertTrue(found.text.endswith("49"))


class ImportLogTests(LogFolderCase):
    def setUp(self):
        super().setUp()
        self.order = str(uuid4())
        self.write(f"cli.{self.order}.logs", "converted ok")
        self.write(f"cli.{self.order}_attempt2.errs", "boom")
        self.write(f"cli.{OTHER_ORDER}.logs", "not mine")
        self.write("app.logs", stamp(minutes(0), f"{self.order} started") + stamp(minutes(1), "unrelated") +
                   stamp(minutes(2), f"{self.order} failed") + stamp(minutes(2), f"{OTHER_ORDER} other"))

    def call(self, admin=True, found=True, folder=None):
        rows = [{"stage": "Import Started", "timestamp": minutes(0)}, {"stage": "Import Failed", "timestamp": minutes(2)}]
        visible = patch.object(import_history, "_visible_order", return_value=rows if found else None)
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
            "app.logs": stamp(minutes(0), f"{self.order} started").strip() + "\n" + stamp(minutes(2), f"{self.order} failed").strip()})

    def test_an_old_order_is_found_without_reading_the_tail(self):
        self.write("app.logs", stamp(minutes(0), f"{self.order} started") +
                   "".join(stamp(minutes(number), "noise " + "z" * 200) for number in range(1, 3000)))
        with patch.object(utils, "LOG_SCAN_MAX_BYTES", 50_000):
            _, data = self.call()
        app = [entry for entry in data["files"] if entry["name"] == "app.logs"][0]
        self.assertIn(f"{self.order} started", app["text"])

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
        self.write("biomero.log.10", stamp(minutes(1), f"{self.run_id} oldest"))
        self.write("biomero.log.2", stamp(minutes(2), f"{self.run_id} older"))
        self.write("biomero.log", stamp(minutes(3), f"{self.run_id} newest") + stamp(minutes(4), f"biomero.detached.{uuid4()} someone else"))

    def call(self, admin=True, folder=None, tracker_error=None, ended=True):
        tracker = Mock()
        tracker.repository.get.side_effect = tracker_error
        tracker.repository.get.return_value = SimpleNamespace(id=self.run_id, created_on=minutes(0).replace(tzinfo=datetime.timezone.utc))
        path = patch.object(workflow_history, "WORKER_LOGS_PATH", str(self.folder) if folder is None else folder)
        final = SimpleNamespace(timestamp=minutes(5).replace(tzinfo=datetime.timezone.utc)) if ended else None
        with patch.object(workflow_history, "history_tracker") as factory, path, \
                patch.object(workflow_history, "_final_event", return_value=final):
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
        self.assertEqual(data["files"][0]["text"], "\n".join(
            stamp(minutes(number), f"{self.run_id} {word}").strip() for number, word in ((1, "oldest"), (2, "older"), (3, "newest"))))

    def test_an_unfinished_run_is_searched_to_the_end_of_the_log(self):
        status, data = self.call(ended=False)
        self.assertEqual(status, 200)
        self.assertIn("newest", data["files"][0]["text"])
        self.assertIn("now", data["files"][0]["searched"])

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
