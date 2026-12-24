# Copyright (c) 2026 the OMERO.biomero contributors.
# Licensed under the GNU Affero General Public License v3.0 or later; see the
# LICENSE file in the repository root.
"""Analyze > Status: run list filters, run steps, statistics and jobs against a real SQLite store."""
import datetime
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

from biomero import WorkflowTracker
from biomero.eventsourcing import Task, WorkflowRun
from django.test import RequestFactory, SimpleTestCase
from sqlalchemy import create_engine

from omero_biomero import workflow_history as history

UTC = datetime.timezone.utc
PROJECTIONS = (history.WorkflowProgressView, history.TaskExecution, history.JobView, history.JobProgressView)


def unwrapped(view):
    while hasattr(view, "__wrapped__"):
        view = view.__wrapped__
    return view


def session(user=1, group=2, admin=False):
    conn = MagicMock()
    conn.getEventContext.return_value = SimpleNamespace(userId=user, groupId=group)
    conn.isAdmin.return_value = admin
    conn.getObjects.return_value = []
    conn.getQueryService.return_value.projection.return_value = []
    return conn


class ProjectionStoreCase(SimpleTestCase):
    """A SQLite database holding the projection tables the pages read."""

    def setUp(self):
        self.engine = create_engine("sqlite://")
        for projection in PROJECTIONS:
            projection.__table__.create(self.engine)
        self.tracker = MagicMock()
        self.tracker.factory.datastore.engine = self.engine
        patcher = patch.object(history, "history_tracker")
        patcher.start().return_value.__enter__.return_value = self.tracker
        self.addCleanup(patcher.stop)
        self.addCleanup(self.engine.dispose)

    def insert(self, projection, **values):
        with self.engine.begin() as db:
            db.execute(projection.__table__.insert().values(**values))

    def run_row(self, day, user=1, group=2, status="DONE", progress="100%", name="Slurm Workflow", main="segment", **extra):
        workflow_id = uuid4()
        self.insert(history.WorkflowProgressView, workflow_id=workflow_id, user=user, group=group, status=status,
                    progress=progress, name=name, main_task_name=main, task="segment",
                    start_time=datetime.datetime(2026, 12, day, 10, 0), **extra)
        return str(workflow_id)

    def call(self, view, params=None, conn=None, *args):
        response = unwrapped(view)(RequestFactory().get("/", params or {}), *args, conn=conn or session())
        return response.status_code, json.loads(response.content)


class WorkflowListTests(ProjectionStoreCase):
    def test_callers_without_the_new_parameters_get_the_same_rows_as_before(self):
        mine = self.run_row(2)
        self.run_row(3, user=99)
        self.run_row(4, group=3)
        status, data = self.call(history.workflow_history_list)
        self.assertEqual(status, 200)
        self.assertEqual([run["workflow_id"] for run in data["runs"]], [mine])
        self.assertEqual((data["total"], data["has_more"], data["offset"]), (1, False, 0))

    def test_rows_carry_progress_task_user_and_group_names_with_the_stored_progress_text(self):
        for day, progress in ((2, "100%"), (3, "100")):
            self.run_row(day, progress=progress)
        conn = session()
        conn.getObjects.side_effect = lambda kind, ids: [MagicMock(
            getId=MagicMock(return_value=ids[0]), getFullName=MagicMock(return_value="Alice A"),
            getName=MagicMock(return_value="lab"))]
        _, data = self.call(history.workflow_history_list, conn=conn)
        self.assertEqual([run["progress"] for run in data["runs"]], ["100", "100%"])
        first = data["runs"][0]
        self.assertEqual((first["task"], first["user_name"], first["group_name"]), ("segment", "Alice A", "lab"))

    def test_names_fall_back_to_the_id_when_the_session_cannot_read_the_object(self):
        self.run_row(2)
        _, data = self.call(history.workflow_history_list)
        self.assertEqual((data["runs"][0]["user_name"], data["runs"][0]["group_name"]), ("1", "2"))

    def test_status_filter(self):
        running, done, failed, cancelled, cancelling = (
            self.run_row(2, status="RUNNING"), self.run_row(3, status="DONE"), self.run_row(4, status="FAILED"),
            self.run_row(5, status="CANCELLED"), self.run_row(6, status="CANCELLING"))
        ids = lambda status: [run["workflow_id"] for run in self.call(history.workflow_history_list, {"status": status})[1]["runs"]]
        self.assertEqual(ids("active"), [cancelling, running])
        self.assertEqual(ids("done"), [done])
        self.assertEqual(ids("failed"), [failed])
        self.assertEqual(ids("cancelled"), [cancelled])
        self.assertEqual(len(ids("all")), 5)
        self.assertEqual(self.call(history.workflow_history_list, {"status": "bogus"})[0], 400)

    def test_date_filter_reads_the_stored_utc_time_in_any_zone(self):
        early, late = self.run_row(2), self.run_row(3)
        # Both start at 10:00 UTC; 11:00+01:00 is the same instant as 10:00 UTC.
        window = {"date_from": "2026-12-03T11:00:00+01:00", "date_to": "2026-12-03T12:00:00+01:00"}
        self.assertEqual([r["workflow_id"] for r in self.call(history.workflow_history_list, window)[1]["runs"]], [late])
        exclude = {**window, "date_mode": "exclude"}
        self.assertEqual([r["workflow_id"] for r in self.call(history.workflow_history_list, exclude)[1]["runs"]], [early])

    def test_group_and_scope_rules(self):
        mine, other_group, bobs = self.run_row(2), self.run_row(3, group=3), self.run_row(4, user=99)
        ids = lambda params, **conn: {r["workflow_id"] for r in self.call(history.workflow_history_list, params, session(**conn))[1]["runs"]}
        self.assertEqual(ids({"group": "all"}), {mine, other_group})
        self.assertEqual(ids({"scope": "all", "group": "all"}, admin=True), {mine, other_group, bobs})
        self.assertEqual(ids({"scope": "all"}, admin=True), {mine, bobs})
        status, data = self.call(history.workflow_history_list, {"scope": "all"})
        self.assertEqual(status, 403)
        self.assertNotIn("runs", data)

    def test_administrator_filters_by_user_name(self):
        self.run_row(2)
        bobs = self.run_row(3, user=99)
        conn = session(admin=True)
        conn.getObject.return_value.getId.return_value = 99
        _, data = self.call(history.workflow_history_list, {"scope": "all", "user": "bob"}, conn)
        self.assertEqual([run["workflow_id"] for run in data["runs"]], [bobs])
        conn.getObject.assert_called_once_with("Experimenter", attributes={"omeName": "bob"})
        conn.getObject.return_value = None
        self.assertEqual(self.call(history.workflow_history_list, {"scope": "all", "user": "nobody"}, conn)[1]["total"], 0)

    def test_limit_pages_and_invalid_values_are_refused(self):
        for day in range(1, 6):
            self.run_row(day)
        _, data = self.call(history.workflow_history_list, {"limit": 2, "offset": 2})
        self.assertEqual((len(data["runs"]), data["has_more"], data["total"]), (2, True, 5))
        for params in ({"limit": 101}, {"limit": 0}, {"offset": 10001}, {"date_from": "2026-12-01T00:00:00Z"}):
            with self.subTest(params=params):
                self.assertEqual(self.call(history.workflow_history_list, params)[0], 400)


class WorkflowStatsAndJobsTests(ProjectionStoreCase):
    def task_row(self, name, version, start, end=None, user=1, group=2):
        task_id = uuid4()
        self.insert(history.TaskExecution, task_id=task_id, task_name=name, task_version=version, user_id=user,
                    group_id=group, status="DONE", start_time=start, end_time=end)
        return task_id

    def job_row(self, slurm_job_id, task_id, state, progress="50%", user=1, group=2):
        self.insert(history.JobView, slurm_job_id=slurm_job_id, user=user, group=group, task_id=task_id)
        self.insert(history.JobProgressView, slurm_job_id=slurm_job_id, status=state, progress=progress)

    def test_statistics_group_by_workflow_version_day_and_job_state(self):
        day = lambda d, hour=10: datetime.datetime(2026, 12, d, hour)
        first = self.task_row("segment", "v1", day(2), day(2, 11))
        self.task_row("segment", "v1", day(3), day(3, 13))
        self.task_row("segment", "v2", day(3))
        self.task_row("_SLURM_Image_Transfer.py", "2.9", day(3), day(3, 11))
        self.task_row("segment", "v1", day(4), user=99)
        self.job_row(1, first, "COMPLETED")
        self.job_row(2, first, "FAILED")
        self.run_row(2)
        self.run_row(3)
        self.run_row(3)
        _, data = self.call(history.workflow_history_stats)
        by_workflow = {(row["name"], row["version"]): row for row in data["by_workflow"]}
        self.assertEqual(set(by_workflow), {("segment", "v1"), ("segment", "v2")})
        self.assertEqual(by_workflow[("segment", "v1")]["runs"], 2)
        self.assertEqual(by_workflow[("segment", "v1")]["average_seconds"], 7200)  # one hour and three hours
        self.assertIsNone(by_workflow[("segment", "v2")]["average_seconds"])
        self.assertEqual(data["per_day"], [{"day": "2026-12-02", "runs": 1}, {"day": "2026-12-03", "runs": 2}])
        self.assertEqual({row["state"]: row["jobs"] for row in data["jobs_by_state"]}, {"COMPLETED": 1, "FAILED": 1})

    def test_statistics_follow_the_date_filter_and_the_scope(self):
        self.task_row("segment", "v1", datetime.datetime(2026, 12, 2, 10))
        self.task_row("segment", "v1", datetime.datetime(2026, 12, 20, 10))
        self.task_row("segment", "v1", datetime.datetime(2026, 12, 2, 10), user=99)
        window = {"date_from": "2026-12-01T00:00:00Z", "date_to": "2026-12-10T00:00:00Z"}
        self.assertEqual(self.call(history.workflow_history_stats, window)[1]["by_workflow"][0]["runs"], 1)
        self.assertEqual(self.call(history.workflow_history_stats, {"scope": "all"}, session(admin=True))[1]["by_workflow"][0]["runs"], 3)
        self.assertEqual(self.call(history.workflow_history_stats, {"scope": "all"})[0], 403)

    def test_jobs_list_joins_progress_and_task_for_the_members_own_jobs(self):
        mine = self.task_row("segment", "v1", datetime.datetime(2026, 12, 2, 10), datetime.datetime(2026, 12, 2, 11))
        theirs = self.task_row("segment", "v1", datetime.datetime(2026, 12, 3, 10), user=99)
        self.job_row(10, mine, "COMPLETED", "100%")
        self.job_row(11, theirs, "RUNNING", user=99)
        status, data = self.call(history.workflow_jobs_list)
        self.assertEqual(status, 200)
        self.assertEqual(data["total"], 1)
        job = data["jobs"][0]
        self.assertEqual((job["slurm_job_id"], job["state"], job["progress"], job["task_name"], job["task_version"]),
                         (10, "COMPLETED", "100%", "segment", "v1"))
        self.assertTrue(job["started"].endswith("Z") or job["started"].endswith("+00:00"))
        _, everyone = self.call(history.workflow_jobs_list, {"scope": "all"}, session(admin=True))
        self.assertEqual([row["slurm_job_id"] for row in everyone["jobs"]], [11, 10])


class WorkflowDetailTests(SimpleTestCase):
    """A run read back from a real event store, with its tasks and Slurm jobs."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        url = "sqlite:///" + str(Path(folder.name) / "events.sqlite")
        self.writer = WorkflowTracker(env={"PERSISTENCE_MODULE": "eventsourcing_sqlalchemy", "SQLALCHEMY_URL": url})
        self.engine = self.writer.factory.datastore.engine
        for projection in PROJECTIONS:
            projection.__table__.create(self.engine)
        patcher = patch.object(history, "history_tracker")
        patcher.start().return_value.__enter__.return_value = self.writer
        self.addCleanup(patcher.stop)

        def close():
            self.writer.close()
            self.engine.dispose()
        self.addCleanup(close)

    def record_run(self, user=1, group=2, status="FAILED", failure="results import failed", launcher_done=True,
                   slurm_job=77):
        run = WorkflowRun("Slurm Workflow", "", user, group)
        launcher = Task(run.id, "SLURM_Run_Workflow.py", "2.9", [15], {
            "workflows": ["segment"], "segment_Version": "v1", "Data_Type": "Image", "IDs": [15]})
        analysis = Task(run.id, "segment", "v1", [15], {})
        results = Task(run.id, "SLURM_Get_Results.py", "2.9", [15], {})
        for task in (launcher, analysis, results):
            run.add_task(task.id)
        analysis.add_job_id(slurm_job)
        if launcher_done:
            launcher.complete_task("launched")
        analysis.complete_task("done")
        results.fail_task("Could not read the results folder")
        if failure:
            run.fail_workflow(failure)
        self.writer.save(run, launcher, analysis, results)
        self.insert(history.WorkflowProgressView, workflow_id=run.id, user=user, group=group, status=status,
                    name="Slurm Workflow", main_task_name="segment", start_time=datetime.datetime(2026, 12, 2, 10))
        self.insert(history.TaskExecution, task_id=analysis.id, task_name="segment", task_version="v1", user_id=user,
                    group_id=group, status="DONE", start_time=datetime.datetime(2026, 12, 2, 10, 5),
                    end_time=datetime.datetime(2026, 12, 2, 10, 45))
        self.insert(history.JobView, slurm_job_id=slurm_job, user=user, group=group, task_id=analysis.id)
        self.insert(history.JobProgressView, slurm_job_id=slurm_job, status="COMPLETED", progress="100%")
        return run

    def insert(self, projection, **values):
        with self.engine.begin() as db:
            db.execute(projection.__table__.insert().values(**values))

    def detail(self, run, conn):
        with patch.object(history, "_inputs", return_value=[]), patch.object(history, "_outputs", return_value=([], False)):
            response = unwrapped(history.workflow_history_detail)(RequestFactory().get("/"), run.id, conn=conn)
        return response.status_code, json.loads(response.content)

    def record_stopped_run(self, run_status, task_status, job_state):
        """A run whose analysis task was failed by the cancel, with the status it recorded."""
        run = WorkflowRun("Slurm Workflow", "", 1, 2)
        analysis = Task(run.id, "segment", "v1", [15], {})
        run.add_task(analysis.id)
        analysis.add_job_id(77)
        analysis.update_task_status(task_status)
        analysis.fail_task("Cancelled: asked")
        run.fail_workflow("Cancelled: asked")
        self.writer.save(run, analysis)
        self.insert(history.WorkflowProgressView, workflow_id=run.id, user=1, group=2, status=run_status,
                    name="Slurm Workflow", main_task_name="segment", start_time=datetime.datetime(2026, 12, 2, 10))
        self.insert(history.JobView, slurm_job_id=77, user=1, group=2, task_id=analysis.id)
        self.insert(history.JobProgressView, slurm_job_id=77, status=job_state, progress="40%")
        return run

    def stopped_step(self, run_status, task_status, job_state):
        _, data = self.detail(self.record_stopped_run(run_status, task_status, job_state), session())
        return data["steps"][0], data["failed_phase"]

    def test_outcome_notes_are_only_the_exact_sentences_each_once(self):
        ended = "Slurm job 4242 had already ended (COMPLETED); its results were not imported."
        other = "Slurm job 99 had already ended (FAILED); its results were not imported."
        stopped = ("The import of the results was stopped; results already imported or queued for import "
                   "stay in OMERO.")
        cases = [
            (f"Cancelled by Alice: wrong diameter. {ended}", [ended]),
            (f"Cancelled by Alice. {ended} Slurm jobs [77] could not be cancelled. Traceback (most recent call last): "
             f"File \"/opt/x.py\" {other}", [ended, other]),
            (f"Cancelled by Alice: {ended} {ended}", [ended]),
            (f"wrong diameter. {stopped} Traceback: boom", [stopped]),
            (f"{stopped} {stopped} The import of the results was stopped; see /home/user/x.log", [stopped]),
            ("Cancelled by Alice: wrong diameter. Traceback (most recent call last): boom", []),
            ("Slurm job abc had already ended (<b>x</b>); its results were not imported. See /home/user/slurm-4242.out", []),
            (None, []),
        ]
        for text, notes in cases:
            with self.subTest(text=text):
                self.assertEqual(history._outcome_notes(text), notes)

    def test_a_step_the_cancel_closed_shows_cancelled_with_its_cancelled_job(self):
        step, failed_phase = self.stopped_step("CANCELLED", "CANCELLED", "CANCELLED")
        self.assertEqual((step["status"], step["jobs"][0]["state"], failed_phase), ("CANCELLED", "CANCELLED", "RUNNING"))

    def test_a_step_that_never_recorded_the_cancel_still_shows_failed(self):
        step, _ = self.stopped_step("CANCELLED", "RUNNING", "PENDING")
        self.assertEqual(step["status"], "FAILED")

    def test_a_failed_run_does_not_show_a_slurm_cancelled_task_as_cancelled(self):
        step, failed_phase = self.stopped_step("FAILED", "CANCELLED by 1000", "CANCELLED")
        self.assertEqual((step["status"], failed_phase), ("FAILED", "RUNNING"))

    def test_a_failed_run_keeps_a_failed_task_failed_whatever_its_status(self):
        step, failed_phase = self.stopped_step("FAILED", "CANCELLED", "CANCELLED")
        self.assertEqual((step["status"], failed_phase), ("FAILED", "RUNNING"))

    def record_batched_parent(self, run_status, batch_status, user=1, group=2):
        """A batched parent whose batch task the script failed with the return code as its status."""
        parent = WorkflowRun("Slurm Workflow (Batched)", "", 1, 2)
        batch = Task(parent.id, "SLURM_Run_Workflow.py", "2.10", [15], {
            "child_workflow_id": str(uuid4()), "batch_index": 0})
        parent.add_task(batch.id)
        batch.update_task_status("None")
        batch.fail_task("Batch cancelled.")
        parent.fail_workflow("Cancelled: asked")
        self.writer.save(parent, batch)
        self.insert(history.WorkflowProgressView, workflow_id=parent.id, user=1, group=2, status=run_status,
                    name="Slurm Workflow (Batched)", main_task_name="batch", start_time=datetime.datetime(2026, 12, 2, 10))
        self.insert(history.WorkflowProgressView, workflow_id=UUID(batch.params["child_workflow_id"]), user=user,
                    group=group, status=batch_status, name="Slurm Workflow (Batched) (batch 1/1)",
                    main_task_name="segment", start_time=datetime.datetime(2026, 12, 2, 10))
        return parent

    def batch_step(self, run_status, batch_status, **visibility):
        _, data = self.detail(self.record_batched_parent(run_status, batch_status, **visibility), session())
        return data["steps"][0]["status"], data["failed_phase"]

    def record_failed_batches(self, *children, launchers=True, parent_error="Batch failed."):
        """A failed batched parent over batches given as (failing task name or None, batch status, error, group)."""
        parent = WorkflowRun("Slurm Workflow (Batched)", "", 1, 2)
        links = []
        for index, (failing, status, error, group) in enumerate(children):
            child = WorkflowRun(f"Slurm Workflow (Batched) (batch {index + 1}/{len(children)})", "", 1, group)
            saved = [child]
            for name in ("SLURM_Run_Workflow.py", "segment", "SLURM_Get_Results.py"):
                task = Task(child.id, name, "v1", [15], {})
                child.add_task(task.id)
                saved.append(task)
                if name == failing:
                    task.fail_task("Could not read the results folder")
                    break
                task.complete_task("ok")
            if failing:
                child.fail_workflow(error)
            self.writer.save(*saved)
            self.insert(history.WorkflowProgressView, workflow_id=child.id, user=1, group=group, status=status,
                        name=child.name, main_task_name="segment", start_time=datetime.datetime(2026, 12, 2, 10))
            links.append((child.id, index))
        tasks = []
        for child_id, index in links:
            task = Task(parent.id, "SLURM_Run_Workflow.py", "2.10", [15], {
                "child_workflow_id": str(child_id), "batch_index": index} if launchers else {})
            parent.add_task(task.id)
            task.fail_task("Batch failed.")
            tasks.append(task)
        parent.fail_workflow(parent_error)
        self.writer.save(parent, *tasks)
        self.insert(history.WorkflowProgressView, workflow_id=parent.id, user=1, group=2, status="FAILED",
                    name=parent.name, main_task_name="batch", start_time=datetime.datetime(2026, 12, 2, 10))
        return parent

    def failed_parent(self, *children, **kwargs):
        """(failed_phase, failure_reason, error) of the parent for a member and an administrator, light and full."""
        parent = self.record_failed_batches(*children, **kwargs)
        seen = {}
        for light in ("", "?light=1"):
            for admin in (False, True):
                with patch.object(history, "_inputs", return_value=[]), patch.object(
                        history, "_outputs", return_value=([], False)):
                    response = unwrapped(history.workflow_history_detail)(
                        RequestFactory().get("/" + light), parent.id, conn=session(admin=admin))
                data = json.loads(response.content)
                seen[(bool(light), admin)] = (data["failed_phase"], data["failure_reason"], data["error"])
        members = {value[:2] for key, value in seen.items() if not key[1]}
        everyone = {value[:2] for value in seen.values()}
        self.assertEqual(members, everyone)
        self.assertEqual(len(everyone), 1)
        self.assertIsNone(seen[(False, False)][2])
        return (*everyone.pop(), seen[(False, True)][2])

    def test_a_failed_parent_shows_the_phase_all_its_failed_batches_stopped_in(self):
        imp = ("SLURM_Get_Results.py", "FAILED", "import failed", 2)
        run = ("segment", "FAILED", "analysis failed", 2)
        self.assertEqual(self.failed_parent(imp, imp)[:2], ("RETRIEVING", None))
        self.assertEqual(self.failed_parent(run, run)[:2], ("RUNNING", None))

    def test_batches_that_are_not_failed_do_not_count(self):
        imp = ("SLURM_Get_Results.py", "FAILED", "import failed", 2)
        done = (None, "DONE", None, 2)
        self.assertEqual(self.failed_parent(done, imp)[:2], ("RETRIEVING", None))

    def test_a_failed_parent_with_mixed_batch_phases_gets_the_generic_hint(self):
        imp = ("SLURM_Get_Results.py", "FAILED", "import failed", 2)
        run = ("segment", "FAILED", "analysis failed", 2)
        self.assertEqual(self.failed_parent(imp, run)[:2], (None, None))

    def test_a_batch_in_another_group_is_not_read(self):
        imp = ("SLURM_Get_Results.py", "FAILED", "import failed", 3)
        self.assertEqual(self.failed_parent(imp)[:2], (None, None))

    def test_a_failed_parent_gets_the_reason_its_batches_share_without_their_text(self):
        refused = "The cluster refused the job. Ask your administrator to check the workflow's resource settings."
        batch = ("segment", "FAILED", refused, 2)
        phase, reason, error = self.failed_parent(batch, batch)
        self.assertEqual((phase, reason), ("RUNNING", "cluster_refused"))
        self.assertEqual(error, "Batch failed.")
        # The parent's own match wins over the reason its batches share.
        own = "No image results found to import and no other output was requested"
        self.assertEqual(self.failed_parent(batch, batch, parent_error=own)[1:], ("no_image_results", own))
        other = ("segment", "FAILED", "analysis failed", 2)
        self.assertEqual(self.failed_parent(batch, other)[:2], ("RUNNING", None))

    def test_a_failed_parent_without_batch_links_keeps_its_own_phase(self):
        imp = ("SLURM_Get_Results.py", "FAILED", "import failed", 2)
        self.assertEqual(self.failed_parent(imp, launchers=False)[:2], ("RUNNING", None))

    def test_a_batch_step_shows_cancelled_when_its_batch_workflow_is_cancelled(self):
        self.assertEqual(self.batch_step("CANCELLED", "CANCELLED"), ("CANCELLED", "RUNNING"))

    def test_each_batch_step_follows_its_own_batch_workflow(self):
        parent = WorkflowRun("Slurm Workflow (Batched)", "", 1, 2)
        tasks = []
        for index, status in enumerate(("CANCELLED", "FAILED")):
            child = uuid4()
            task = Task(parent.id, "SLURM_Run_Workflow.py", "2.10", [15], {
                "child_workflow_id": str(child), "batch_index": index})
            parent.add_task(task.id)
            task.fail_task("Batch cancelled.")
            tasks.append(task)
            self.insert(history.WorkflowProgressView, workflow_id=child, user=1, group=2, status=status,
                        name="batch", main_task_name="segment", start_time=datetime.datetime(2026, 12, 2, 10))
        parent.fail_workflow("Cancelled: asked")
        self.writer.save(parent, *tasks)
        self.insert(history.WorkflowProgressView, workflow_id=parent.id, user=1, group=2, status="CANCELLED",
                    name="Slurm Workflow (Batched)", main_task_name="batch", start_time=datetime.datetime(2026, 12, 2, 10))
        _, data = self.detail(parent, session())
        self.assertEqual([step["status"] for step in data["steps"]], ["CANCELLED", "FAILED"])

    def test_a_batch_step_stays_failed_when_its_batch_workflow_failed(self):
        self.assertEqual(self.batch_step("CANCELLED", "FAILED")[0], "FAILED")

    def test_a_batch_step_of_a_failed_parent_stays_failed(self):
        self.assertEqual(self.batch_step("FAILED", "CANCELLED")[0], "FAILED")

    def test_a_batch_step_stays_failed_when_its_batch_workflow_is_not_visible(self):
        self.assertEqual(self.batch_step("CANCELLED", "CANCELLED", group=3)[0], "FAILED")

    def test_failed_run_reports_steps_with_slurm_job_phase_and_error(self):
        run = self.record_run()
        status, data = self.detail(run, session())
        self.assertEqual(status, 200)
        self.assertEqual([step["name"] for step in data["steps"]],
                         ["SLURM_Run_Workflow.py", "segment", "SLURM_Get_Results.py"])
        analysis, results = data["steps"][1], data["steps"][2]
        self.assertEqual((analysis["status"], analysis["version"]), ("DONE", "v1"))
        self.assertEqual(analysis["jobs"], [{"slurm_job_id": 77, "state": "COMPLETED", "progress": "100%"}])
        self.assertTrue(analysis["started"].startswith("2026-12-02T10:05"))
        self.assertTrue(analysis["ended"].startswith("2026-12-02T10:45"))
        self.assertEqual(results["status"], "FAILED")
        self.assertEqual(data["phases"], ["INITIALIZING", "TRANSFERRING", "CONVERTING", "RUNNING",
                                          "RETRIEVING", "POSTPROCESSING", "DONE"])
        self.assertEqual((data["status"], data["failed_phase"], data["phase"]), ("FAILED", "RETRIEVING", None))
        # A member gets no recorded text; the administrator's view is tested below.
        self.assertEqual((results["error"], data["error"], data["failure_reason"], data["notes"]), (None, None, None, []))

    def test_recorded_text_is_for_administrators_and_every_viewer_gets_the_derived_code_and_notes(self):
        ended = "Slurm job 4242 had already ended (COMPLETED); its results were not imported."
        stopped = ("The import of the results was stopped; results already imported or queued for import "
                   "stay in OMERO.")
        marker = "/secret/cluster/path"
        cases = {
            "no images": ("RuntimeError('No image results found to import and no other output was requested')",
                          "no_image_results", []),
            # The sentence biomero-scripts records when the scheduler refuses the submission (biomero-scripts#188).
            "cluster refused": ("The cluster refused the job. Ask your administrator to check the workflow's "
                                "resource settings.", "cluster_refused", []),
            "cancelled": (f"Cancelled by alice: because {marker}. {ended} {stopped}", None, [ended, stopped]),
            "trace": (f"Traceback (most recent call last): File {marker}", None, []),
            "success sentence": ("No image results found; nothing was imported", None, []),
        }
        for number, (name, (failure, reason, notes)) in enumerate(cases.items()):
            run = self.record_run(failure=failure, slurm_job=100 + number)
            for light in ("", "?light=1"):
                for admin in (False, True):
                    with self.subTest(case=name, light=bool(light), admin=admin), patch.object(
                            history, "_inputs", return_value=[]), patch.object(history, "_outputs", return_value=([], False)):
                        response = unwrapped(history.workflow_history_detail)(
                            RequestFactory().get("/" + light), run.id, conn=session(admin=admin))
                        body = response.content.decode()
                        data = json.loads(body)
                        self.assertEqual((data["failure_reason"], data["notes"]), (reason, notes))
                        self.assertEqual(data["error"], failure if admin else None)
                        failed_step = next(step for step in data["steps"] if step["status"] == "FAILED")
                        self.assertEqual(failed_step["error"], "Could not read the results folder" if admin else None)
                        if not admin:
                            self.assertNotIn(marker, body)
                            self.assertNotIn("Traceback", body)
                            self.assertNotIn("Could not read the results folder", body)

    def test_running_run_reports_its_current_phase(self):
        run = self.record_run(status="JOB_RUNNING", failure=None)
        _, data = self.detail(run, session())
        self.assertEqual((data["phase"], data["failed_phase"], data["error"]), ("RUNNING", None, None))

    def test_importing_run_is_in_the_retrieving_phase(self):
        run = self.record_run(status="IMPORTING", failure=None)
        _, data = self.detail(run, session())
        self.assertEqual((data["phase"], data["failed_phase"]), ("RETRIEVING", None))
        self.assertEqual(len(data["phases"]), 7)

    def orchestrator_step(self, status):
        run = self.record_run(status=status, failure=None, launcher_done=False)
        _, data = self.detail(run, session())
        return data["steps"][0]

    def test_a_done_run_shows_no_step_as_still_running(self):
        step = self.orchestrator_step("DONE")
        self.assertEqual((step["name"], step["status"]), ("SLURM_Run_Workflow.py", "DONE"))

    def test_a_failed_run_shows_no_step_as_still_running(self):
        step = self.orchestrator_step("FAILED")
        self.assertEqual((step["name"], step["status"]), ("SLURM_Run_Workflow.py", "FAILED"))

    def test_a_running_run_keeps_its_orchestrator_step_running(self):
        run = self.record_run(status="JOB_RUNNING", failure=None, launcher_done=False)
        _, data = self.detail(run, session())
        self.assertNotIn(data["steps"][0]["status"], ("DONE", "FAILED"))

    def test_failed_phase_ignores_an_orchestrator_step_that_never_finished(self):
        run = self.record_run(status="FAILED", launcher_done=False)
        _, data = self.detail(run, session())
        self.assertEqual(data["failed_phase"], "RETRIEVING")

    def test_the_metadata_csv_is_not_listed_as_a_slurm_log(self):
        run = self.record_run()
        conn = session()
        conn.getQueryService.return_value.projection.return_value = [
            [SimpleNamespace(val=9), SimpleNamespace(val="slurm_77.log")],
            [SimpleNamespace(val=10), SimpleNamespace(val="metadata_77.csv")]]
        _, data = self.detail(run, conn)
        self.assertEqual([log["name"] for log in data["logs"]], ["slurm_77.log"])

    def test_a_member_cannot_open_another_users_run_but_an_administrator_can(self):
        run = self.record_run(user=99)
        self.assertEqual(self.detail(run, session())[0], 404)
        self.assertEqual(self.detail(run, session(admin=True))[0], 200)

    def test_own_run_in_another_group_opens_in_that_groups_context(self):
        run = self.record_run(group=3)
        conn = session(group=2)
        self.assertEqual(self.detail(run, conn)[0], 200)
        conn.SERVICE_OPTS.setOmeroGroup.assert_called_once_with(3)

    def test_light_detail_skips_every_omero_lookup(self):
        run = self.record_run(status="JOB_RUNNING", failure=None)
        conn = session()
        with patch.object(history, "_inputs") as inputs, patch.object(history, "_outputs") as outputs:
            response = unwrapped(history.workflow_history_detail)(RequestFactory().get("/", {"light": "1"}), run.id, conn=conn)
        data = json.loads(response.content)
        self.assertEqual((data["phase"], data["status"]), ("RUNNING", "JOB_RUNNING"))
        self.assertIn("steps", data)
        self.assertNotIn("logs", data)
        inputs.assert_not_called()
        outputs.assert_not_called()
        conn.getQueryService.assert_not_called()

    def test_run_still_opens_when_its_inputs_cannot_be_read_in_the_run_group(self):
        run = self.record_run(group=3)
        with patch("omero_biomero.workflow_history._inputs", side_effect=PermissionError("left the group")):
            status, data = self.detail(run, session(group=2))
        self.assertEqual(status, 200)
        self.assertEqual((data["inputs"], data["inputs_available"]), ([], False))
        self.assertTrue(data["steps"])

    def test_slurm_job_logs_are_looked_up_by_workflow_and_only_through_the_users_session(self):
        run = self.record_run()
        conn = session()
        conn.getQueryService.return_value.projection.return_value = [
            [SimpleNamespace(val=9), SimpleNamespace(val="slurm_77.log")]]
        _, data = self.detail(run, conn)
        self.assertEqual(data["logs"], [{"file_id": 9, "name": "slurm_77.log"}])
        query, params, _ = conn.getQueryService.return_value.projection.call_args_list[0].args
        self.assertIn("ann.description LIKE :description", query)
        self.assertEqual(params.map["description"].val, f"%(Workflow {run.id})")

    def test_detail_carries_the_script_output_links(self):
        run = self.record_run()
        output = [{"file_id": 4, "name": "stdout"}]
        with patch.object(history, "_script_output", return_value=output) as lookup:
            _, data = self.detail(run, session())
        self.assertEqual(data["script_output"], output)
        self.assertEqual(lookup.call_args.args[1].id, run.id)

    def test_a_failing_log_lookup_does_not_block_the_detail(self):
        run = self.record_run()
        conn = session()
        conn.getQueryService.return_value.projection.side_effect = RuntimeError("OMERO down")
        with self.assertLogs("omero_biomero.workflow_history", level="ERROR"):
            status, data = self.detail(run, conn)
        self.assertEqual((status, data["logs"]), (200, []))
