# Copyright (c) 2026 the OMERO.biomero contributors.
# Licensed under the GNU Affero General Public License v3.0 or later; see the
# LICENSE file in the repository root.
"""Import > Monitor history against a real SQLite copy of the importer's tracking table."""
import datetime
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

from biomero_importer.utils.ingest_tracker import IngestionTracking, Preprocessing
from django.test import RequestFactory, SimpleTestCase
from sqlalchemy import create_engine

from omero_biomero import import_history

UTC = datetime.timezone.utc
ALICE_FILES = ["/data/group/alice/a1.tif", "/data/group/alice/a2.tif"]


def unwrapped(view):
    while hasattr(view, "__wrapped__"):
        view = view.__wrapped__
    return view


def session(user="alice", group="lab", admin=False):
    conn = MagicMock()
    conn.getEventContext.return_value = SimpleNamespace(userName=user, groupName=group, userId=1, groupId=2)
    conn.isAdmin.return_value = admin
    conn.getQueryService.return_value.projection.return_value = []
    return conn


class ImportHistoryTests(SimpleTestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        Preprocessing.__table__.create(self.engine)
        IngestionTracking.__table__.create(self.engine)
        patcher = patch.object(import_history, "_tracking_engine", return_value=self.engine)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.engine.dispose)

    def add(self, order, stage, when, user="alice", group="lab", files=None, names=None, description=None,
            destination=("Dataset", "7"), preprocessing_id=None):
        files = ALICE_FILES if files is None else files
        names = [path.rsplit("/", 1)[-1] for path in files] if names is None else names
        with self.engine.begin() as db:
            db.execute(IngestionTracking.__table__.insert().values(
                uuid=order, stage=stage, timestamp=when, user_name=user, group_name=group,
                destination_type=destination[0], destination_id=destination[1], files=json.dumps(files),
                file_names=json.dumps(names), description=description, preprocessing_id=preprocessing_id))

    def list(self, params=None, **session_args):
        response = unwrapped(import_history.import_history_list)(
            RequestFactory().get("/", params or {}), conn=session(**session_args))
        return response.status_code, json.loads(response.content)

    def detail(self, order, **session_args):
        response = unwrapped(import_history.import_history_detail)(
            RequestFactory().get("/"), order, conn=session(**session_args))
        return response.status_code, json.loads(response.content)

    def test_one_row_per_order_with_latest_stage_even_when_timestamps_are_equal(self):
        moment = datetime.datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
        pending, repeated = str(uuid4()), str(uuid4())
        self.add(pending, "Import Pending", moment)
        self.add(pending, "Import Started", moment + datetime.timedelta(minutes=1))
        self.add(pending, "Import Completed", moment + datetime.timedelta(minutes=3))
        # Two stages at the very same time: the one written last (higher id) wins.
        self.add(repeated, "Import Started", moment)
        self.add(repeated, "Import Failed", moment)
        status, data = self.list()
        self.assertEqual(status, 200)
        stages = {order["uuid"]: order["stage"] for order in data["imports"]}
        self.assertEqual(stages, {pending: "Import Completed", repeated: "Import Failed"})
        self.assertEqual(data["total"], 2)
        completed = next(order for order in data["imports"] if order["uuid"] == pending)
        self.assertTrue(completed["started"].startswith("2026-12-01T10:00:00"))
        self.assertTrue(completed["updated"].startswith("2026-12-01T10:03:00"))
        self.assertEqual((completed["first_file"], completed["file_count"]), ("a1.tif", 2))

    def test_paging_is_stable_with_equal_timestamps(self):
        moment = datetime.datetime(2026, 12, 1, tzinfo=UTC)
        orders = sorted(str(uuid4()) for _ in range(5))
        for order in orders:
            self.add(order, "Import Completed", moment)
        seen = []
        for offset in range(0, 5, 2):
            _, data = self.list({"limit": 2, "offset": offset})
            seen += [order["uuid"] for order in data["imports"]]
            self.assertEqual(data["has_more"], offset + 2 < 5)
        self.assertEqual(seen, sorted(orders, reverse=True))

    def test_search_matches_uuid_and_file_names_ignoring_case(self):
        moment = datetime.datetime(2026, 12, 1, tzinfo=UTC)
        first, second = str(uuid4()), str(uuid4())
        self.add(first, "Import Completed", moment, files=["/data/Plate_ABC.lif"])
        self.add(second, "Import Completed", moment, files=["/data/other.tif"])
        self.assertEqual([o["uuid"] for o in self.list({"q": "plate_abc"})[1]["imports"]], [first])
        self.assertEqual([o["uuid"] for o in self.list({"q": second[:8].upper()})[1]["imports"]], [second])
        self.assertEqual(self.list({"q": "%"})[1]["total"], 0)

    def test_date_filter_includes_or_excludes_the_range_and_honours_the_zone(self):
        before, within = str(uuid4()), str(uuid4())
        self.add(before, "Import Completed", datetime.datetime(2026, 12, 1, 22, 30, tzinfo=UTC))
        self.add(within, "Import Completed", datetime.datetime(2026, 12, 2, 12, 0, tzinfo=UTC))
        # 2 December in Amsterdam (+01:00) runs from 1 December 23:00 to 2 December 23:00 UTC,
        # so 22:30 UTC on 1 December is still 1 December there.
        window = {"date_from": "2026-12-02T00:00:00+01:00", "date_to": "2026-12-03T00:00:00+01:00"}
        self.assertEqual([o["uuid"] for o in self.list(window)[1]["imports"]], [within])
        self.assertEqual([o["uuid"] for o in self.list({**window, "date_mode": "exclude"})[1]["imports"]], [before])

    def test_member_sees_only_own_orders_in_the_selected_group_or_all_groups(self):
        moment = datetime.datetime(2026, 12, 1, tzinfo=UTC)
        mine, other_group, someone_else = str(uuid4()), str(uuid4()), str(uuid4())
        self.add(mine, "Import Completed", moment)
        self.add(other_group, "Import Completed", moment, group="other")
        self.add(someone_else, "Import Completed", moment, user="bob")
        self.assertEqual([o["uuid"] for o in self.list()[1]["imports"]], [mine])
        self.assertEqual({o["uuid"] for o in self.list({"group": "all"})[1]["imports"]}, {mine, other_group})

    def test_list_follows_the_group_picker_not_the_session_group(self):
        # The picker sets only the Django session; the OMERO session keeps group 2 ("lab").
        moment = datetime.datetime(2026, 12, 1, tzinfo=UTC)
        in_lab, in_other = str(uuid4()), str(uuid4())
        self.add(in_lab, "Import Completed", moment)
        self.add(in_other, "Import Completed", moment, group="other")
        conn = session()
        conn.getObject.return_value.getName.return_value = "other"
        request = RequestFactory().get("/")
        request.session = {"active_group": 3}
        response = unwrapped(import_history.import_history_list)(request, conn=conn)
        self.assertEqual([o["uuid"] for o in json.loads(response.content)["imports"]], [in_other])
        conn.getObject.assert_called_once_with("ExperimenterGroup", 3)

    def test_a_picked_group_that_cannot_be_resolved_lists_nothing(self):
        self.add(str(uuid4()), "Import Completed", datetime.datetime(2026, 12, 1, tzinfo=UTC))
        conn = session()
        conn.getObject.return_value = None
        request = RequestFactory().get("/")
        request.session = {"active_group": 99}
        response = unwrapped(import_history.import_history_list)(request, conn=conn)
        self.assertEqual(json.loads(response.content)["imports"], [])

    def test_all_users_scope_is_refused_for_members_and_open_to_administrators(self):
        moment = datetime.datetime(2026, 12, 1, tzinfo=UTC)
        mine, bobs = str(uuid4()), str(uuid4())
        self.add(mine, "Import Completed", moment)
        self.add(bobs, "Import Completed", moment, user="bob")
        status, data = self.list({"scope": "all"})
        self.assertEqual(status, 403)
        self.assertNotIn("imports", data)
        self.assertEqual(self.list({"user": "bob"})[0], 400)
        self.assertEqual({o["uuid"] for o in self.list({"scope": "all"}, admin=True)[1]["imports"]}, {mine, bobs})
        self.assertEqual([o["uuid"] for o in self.list({"scope": "all", "user": "bob"}, admin=True)[1]["imports"]], [bobs])

    def test_invalid_parameters_are_refused_before_the_database_is_read(self):
        with patch.object(import_history, "_tracking_engine", side_effect=AssertionError("database read")):
            for params in ({"offset": "-1"}, {"offset": "x"}, {"limit": "0"}, {"limit": "101"}, {"q": "x" * 129},
                           {"group": "mine"}, {"scope": "everyone"}, {"date_mode": "between"},
                           {"date_from": "2026-12-01T00:00:00+00:00"},
                           {"date_from": "2026-12-01", "date_to": "2026-12-02"},
                           {"date_from": "2026-12-02T00:00:00Z", "date_to": "2026-12-01T00:00:00Z"}):
                with self.subTest(params=params):
                    self.assertEqual(self.list(params)[0], 400)

    def test_origin_comes_from_the_recorded_files(self):
        upload_root = "/data/tus_destination"
        cases = [
            (["/data/group/alice/a.tif"], "import"),
            ([f"{upload_root}/alice/a.tif"], "upload"),
            (["/data/group/uploads/alice/a.tif"], "upload"),
            ([f"{upload_root}/alice/a.tif", "/data/group/alice/b.tif"], "import"),
            (["/data/group/.analyzed/9f1/20261201/result.tif"], "workflow"),
            (["C:\\data\\.analyzed\\9f1\\result.tif"], "workflow"),
            ([], "import"),
        ]
        for files, expected in cases:
            with self.subTest(files=files):
                self.assertEqual(import_history._origin(files, "alice", upload_root), expected)

    def test_detail_lists_every_file_with_links_and_the_failure_text_of_a_failed_order(self):
        order = str(uuid4())
        with self.engine.begin() as db:
            preprocessing_id = db.execute(Preprocessing.__table__.insert().values(
                container="converter:1", input_file="{Files}", output_folder="/data")).inserted_primary_key[0]
        files = [f"/data/group/alice/f{i}.tif" for i in range(30)]
        self.add(order, "Import Pending", datetime.datetime(2026, 12, 1, 9, 0, tzinfo=UTC), files=files,
                 destination=("Screen", "12"), preprocessing_id=preprocessing_id)
        self.add(order, "Import Failed", datetime.datetime(2026, 12, 1, 9, 5, tzinfo=UTC), files=files,
                 destination=("Screen", "12"), description="Preprocessing failed. See container logs for details.",
                 preprocessing_id=preprocessing_id)
        conn = session()
        conn.getQueryService.return_value.projection.side_effect = [
            [], [[SimpleNamespace(val=501), SimpleNamespace(val="f3.tif"), SimpleNamespace(val="/data/group/alice/f3.tif")]]]
        response = unwrapped(import_history.import_history_detail)(RequestFactory().get("/"), order, conn=conn)
        data = json.loads(response.content)
        self.assertEqual(response.status_code, 200)
        self.assertEqual([step["stage"] for step in data["stages"]], ["Import Pending", "Import Failed"])
        self.assertEqual(len(data["files"]), 30)
        self.assertEqual(data["files"][3], {"name": "f3.tif", "target": {"type": "image", "id": 501}})
        self.assertIsNone(data["files"][4]["target"])
        # The recorded text is for administrators; the member gets the reason code.
        self.assertIsNone(data["failure"])
        self.assertEqual(data["failure_reason"], "preprocessing_failed")
        self.assertEqual(data["preprocessing"], "converter:1")
        self.assertEqual(data["destination"], {"type": "screen", "id": 12})

    def test_detail_shows_no_failure_text_once_the_order_completed(self):
        order = str(uuid4())
        self.add(order, "Import Failed", datetime.datetime(2026, 12, 1, 9, 0, tzinfo=UTC), description="Import failed.")
        self.add(order, "Import Completed", datetime.datetime(2026, 12, 1, 9, 5, tzinfo=UTC))
        status, data = self.detail(order)
        self.assertEqual((status, data["failure"], data["failure_reason"]), (200, None, None))

    def test_failure_text_goes_to_administrators_only_and_every_viewer_gets_the_reason_code(self):
        order = str(uuid4())
        text = "Error during import: java.io.IOException: Permission denied: /data/lab/secret-path/a.tif"
        self.add(order, "Import Failed", datetime.datetime(2026, 12, 1, 9, 0, tzinfo=UTC), description=text)
        for admin in (False, True):
            with self.subTest(admin=admin):
                response = unwrapped(import_history.import_history_detail)(
                    RequestFactory().get("/"), order, conn=session(admin=admin))
                body = response.content.decode()
                data = json.loads(body)
                self.assertEqual(data["failure_reason"], "file_unreadable")
                self.assertEqual(data["failure"], text if admin else None)
                self.assertEqual("secret-path" in body, admin)

    def test_failure_reason_codes_follow_the_recorded_texts(self):
        cases = [
            ("Preprocessing failed. See container logs for details.", "preprocessing_failed"),
            ("Order refused: every file must be a local path inside the import folders (base_dir).", "folder_not_importable"),
            ("loci.formats.FormatException: Invalid TIFF file", "file_unreadable"),
            ("User 'alice' or group 'lab' not recognized. Contact admin.", "not_allowed"),
            ("Error: SecurityViolation: cannot link to Dataset 7", "not_allowed"),
            ("loci.formats.UnknownFormatException: Unknown file format", "unsupported_format"),
            ("Unrecognized format: .xyz", "unsupported_format"),
            ("OMERO connection problem. Retry later; if it repeats, contact admin.", "connection_problem"),
            ("Import interrupted after registration began. Reconcile existing objects; do not reimport.",
             "stopped_after_registration"),
            ("Failed to read /data/a.tif: Permission denied", "file_unreadable"),
            ("Something nobody has seen", None),
            (None, None),
            # File names and the failed file list never pick a reason.
            ("Import failed for data package 1234. Failed files: ['/data/lab/t128-connect.tif', '/data/lab/unreadable-timeout.tif']", None),
            ("Import failed for /data/x/permission denied corrupt.tif targeting Dataset 7", None),
        ]
        for text, code in cases:
            with self.subTest(text=text):
                self.assertEqual(import_history.failure_reason(text), code)

    def test_detail_of_an_unknown_or_foreign_order_is_not_found_but_an_administrator_may_open_it(self):
        bobs = str(uuid4())
        self.add(bobs, "Import Completed", datetime.datetime(2026, 12, 1, tzinfo=UTC), user="bob")
        self.assertEqual(self.detail(str(uuid4()))[0], 404)
        self.assertEqual(self.detail(bobs)[0], 404)
        self.assertEqual(self.detail(bobs, admin=True)[0], 200)

    def test_destination_links_only_for_known_types_and_numeric_ids(self):
        self.assertEqual(import_history._destination("Dataset", "7"), {"type": "dataset", "id": 7})
        self.assertEqual(import_history._destination("Project", 3), {"type": "project", "id": 3})
        for bad in (("Folder", "1"), ("Dataset", "7/../x"), ("Dataset", ""), ("javascript:", "1")):
            with self.subTest(bad=bad):
                self.assertIsNone(import_history._destination(*bad))

    def test_backend_failure_is_logged_and_does_not_leak_connection_details(self):
        with patch.object(import_history, "_tracking_engine", side_effect=RuntimeError("postgresql://user:secret@db")):
            with self.assertLogs("omero_biomero.import_history", level="ERROR"):
                status, data = self.list()
        self.assertEqual(status, 503)
        self.assertNotIn("secret", json.dumps(data))

