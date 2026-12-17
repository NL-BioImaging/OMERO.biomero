import os
import errno
import sys
import json
import tempfile
import uuid as _uuid
import types
import shutil
from typing import Any
from unittest.mock import MagicMock, patch
from django.test import TestCase, RequestFactory
from django.http import JsonResponse

_INGEST_LOG = []


def _ensure_stubs():
    if "omeroweb.webclient.decorators" not in sys.modules:
        sys.modules.setdefault("omeroweb", types.ModuleType("omeroweb"))
        sys.modules.setdefault(
            "omeroweb.webclient", types.ModuleType("omeroweb.webclient")
        )
        dec = types.ModuleType("omeroweb.webclient.decorators")

        def login_required(*a, **k):
            def wrap(fn):
                return fn

            return wrap

        def render_response(*a, **k):
            # In production this turns dict into template response; tests keep dict
            def wrap(fn):
                return fn

            return wrap

        dec.login_required = login_required  # type: ignore[attr-defined]
        dec.render_response = render_response  # type: ignore[attr-defined]
        sys.modules["omeroweb.webclient.decorators"] = dec

    if "biomero_importer.utils.ingest_tracker" not in sys.modules:
        pkg = types.ModuleType("biomero_importer")
        utils_pkg = types.ModuleType("biomero_importer.utils")
        ing = types.ModuleType("biomero_importer.utils.ingest_tracker")

        def initialize_ingest_tracker(cfg):
            return True

        def log_ingestion_step(order, stage):
            _INGEST_LOG.append((order, stage))

        ing.initialize_ingest_tracker = initialize_ingest_tracker  # type: ignore[attr-defined]
        ing.log_ingestion_step = log_ingestion_step  # type: ignore[attr-defined]
        ing.STAGE_NEW_ORDER = "NEW_ORDER"  # type: ignore[attr-defined]
        sys.modules["biomero_importer"] = pkg
        sys.modules["biomero_importer.utils"] = utils_pkg
        sys.modules["biomero_importer.utils.ingest_tracker"] = ing


def _import_module():
    import importlib

    name = "omero_biomero.importer_views"
    if name in sys.modules:
        return importlib.reload(sys.modules[name])
    return importlib.import_module(name)


def _raw(fn):
    return fn


class LeicaHelperTests(TestCase):
    def test_extract_nested_leica_items_flattens_image_nodes(self):
        from convertleica_file_browser import ci_leica_converters_helpers as helpers

        original = helpers.read_leica_file

        def stub_read_leica_file(file_path, include_xmlelement=False, image_uuid=None, folder_uuid=None):
            return json.dumps(
                {
                    "type": "Folder",
                    "children": [
                        {"type": "Image", "uuid": "img-1", "name": "Image 1"},
                        {
                            "type": "Folder",
                            "uuid": "folder-1",
                            "children": [
                                {"type": "Image", "uuid": "img-2", "name": "Image 2"}
                            ],
                        },
                    ],
                }
            )

        helpers.read_leica_file = stub_read_leica_file
        self.addCleanup(setattr, helpers, "read_leica_file", original)

        items = helpers.extract_nested_leica_items("nested.lif")

        self.assertCountEqual(
            items,
            [
                {"localPath": "nested.lif", "uuid": "img-1", "name": "Image 1"},
                {"localPath": "nested.lif", "uuid": "img-2", "name": "Image 2"},
            ],
        )

    def test_extract_nested_leica_items_loads_nested_lif_folders_by_uuid(self):
        from convertleica_file_browser import ci_leica_converters_helpers as helpers

        original = helpers.read_leica_file

        def stub_read_leica_file(file_path, include_xmlelement=False, image_uuid=None, folder_uuid=None):
            self.assertEqual(file_path, "nested.lif")
            self.assertIsNone(image_uuid)

            if folder_uuid == "folder-a":
                return json.dumps(
                    {
                        "type": "Folder",
                        "uuid": "folder-a",
                        "children": [
                            {"type": "Folder", "uuid": "folder-b", "name": "Folder B", "children": []},
                            {"type": "Image", "uuid": "img-1", "name": "Image 1", "children": []},
                        ],
                    }
                )

            if folder_uuid == "folder-b":
                return json.dumps(
                    {
                        "type": "Folder",
                        "uuid": "folder-b",
                        "children": [
                            {"type": "Image", "uuid": "img-2", "name": "Image 2", "children": []},
                        ],
                    }
                )

            return json.dumps(
                {
                    "type": "File",
                    "children": [
                        {"type": "Folder", "uuid": "folder-a", "name": "Folder A", "children": []},
                    ],
                }
            )

        helpers.read_leica_file = stub_read_leica_file
        self.addCleanup(setattr, helpers, "read_leica_file", original)

        items = helpers.extract_nested_leica_items("nested.lif")

        self.assertCountEqual(
            items,
            [
                {"localPath": "nested.lif", "uuid": "img-1", "name": "Image 1"},
                {"localPath": "nested.lif", "uuid": "img-2", "name": "Image 2"},
            ],
        )

    def test_extract_nested_leica_items_accepts_real_lif_image_shape(self):
        from convertleica_file_browser import ci_leica_converters_helpers as helpers

        original = helpers.read_leica_file

        def stub_read_leica_file(file_path, include_xmlelement=False, image_uuid=None, folder_uuid=None):
            self.assertEqual(file_path, "nested.lif")
            self.assertIsNone(image_uuid)
            self.assertIsNone(folder_uuid)
            return json.dumps(
                {
                    "type": "File",
                    "children": [
                        {"datatype": "Image", "uuid": "img-1", "name": "Image 1"},
                        {"datatype": "Image", "uuid": "img-2", "name": "Image 2"},
                    ],
                }
            )

        helpers.read_leica_file = stub_read_leica_file
        self.addCleanup(setattr, helpers, "read_leica_file", original)

        items = helpers.extract_nested_leica_items("nested.lif")

        self.assertCountEqual(
            items,
            [
                {"localPath": "nested.lif", "uuid": "img-1", "name": "Image 1"},
                {"localPath": "nested.lif", "uuid": "img-2", "name": "Image 2"},
            ],
        )


class ImporterViewsTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _ensure_stubs()

    def setUp(self):
        self.tmp = os.path.abspath(self._mk_tmp())
        _INGEST_LOG.clear()
        self.conn = self._fake_conn(["grp1", "grp2"], admin=True)
        self.factory = RequestFactory()
        self.mod = _import_module()
        # Patch constants dynamically
        setattr(self.mod, "BASE_DIR", self.tmp)  # type: ignore[attr-defined]
        setattr(self.mod, "FILE_OR_EXTENSION_PATTERNS_EXCLUSIVE", ["experiment.db", ".xlef"])  # type: ignore[attr-defined]
        setattr(self.mod, "PREPROCESSING_EXTENSION_MAP", {".lif": "leica_uuid", ".db": "screen_db"})  # type: ignore[attr-defined]
        setattr(self.mod, "UPLOADER_NESTED_FILE_EXTENSIONS", [".lif", ".xlef"])  # type: ignore[attr-defined]
        setattr(
            self.mod,
            "PREPROCESSING_CONFIG",
            {
                "leica_uuid": {
                    "container": "leica:latest",
                    "extra_params": {"image_uuid": "{UUID}"},
                },
                "screen_db": {
                    "container": "screen:latest",
                    "extra_params": {"saveoption": "single"},
                },
            },
        )  # type: ignore[attr-defined]

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # Helpers
    def _mk_tmp(self):
        return tempfile.mkdtemp(prefix="test_importer_")

    def _fake_conn(self, groups, admin=False, user_id=5, username="alice"):
        user = MagicMock()
        user.getName.return_value = username
        user.getId.return_value = user_id
        grp_objs = []
        for index, g in enumerate(groups, start=1):
            go = MagicMock()
            go.getName.return_value = g
            go.getId.return_value = index
            grp_objs.append(go)
        conn = MagicMock()
        conn.getUser.return_value = user
        conn.getGroupsMemberOf.return_value = grp_objs
        conn.isAdmin.return_value = admin
        # Import destinations live in the first group unless a test moves them.
        self._destination_group(conn, 1)
        return conn

    @staticmethod
    def _destination_group(conn, group_id):
        details = conn.getObject.return_value.getDetails.return_value
        details.getGroup.return_value.getId.return_value = group_id

    def _call_get_folder(self, params=None, expect_ok=True):
        req = self.factory.get("/importer/get_folder_contents", data=params or {})
        res = _raw(self.mod.get_folder_contents)(req, conn=self.conn)
        if isinstance(res, dict):
            return res
        # Some environments may still yield JsonResponse; decode if so
        if isinstance(res, JsonResponse):
            try:
                data = json.loads(res.content.decode("utf-8"))
                return data
            except Exception:
                pass
        if expect_ok:
            self.fail(
                f"Expected dict/JsonResponse with JSON, got {type(res)} -> {getattr(res, 'status_code', 'no-status')} "
            )
        return res

    # get_folder_contents tests
    def test_get_folder_contents_normal_listing(self):
        os.makedirs(os.path.join(self.tmp, "subdir"))
        for name in ["b.txt", "a.txt", "sample.zarr"]:
            open(os.path.join(self.tmp, name), "w").close()
        ctx = self._call_get_folder()
        names = [c["name"] for c in ctx["contents"]]
        self.assertEqual(names, ["sample.zarr", "subdir", "a.txt", "b.txt"])
        self.assertTrue(ctx["contents"][0]["is_folder"])
        self.assertTrue(ctx["contents"][1]["is_folder"])

    def test_get_folder_contents_special_exact(self):
        open(os.path.join(self.tmp, "experiment.db"), "w").close()
        open(os.path.join(self.tmp, "ignore.txt"), "w").close()
        ctx = self._call_get_folder()
        self.assertEqual([c["name"] for c in ctx["contents"]], ["experiment.db"])

    def test_get_folder_contents_duplicate_extension_error(self):
        open(os.path.join(self.tmp, "a.xlef"), "w").close()
        open(os.path.join(self.tmp, "b.xlef"), "w").close()
        resp: Any = self._call_get_folder(expect_ok=False)
        self.assertEqual(getattr(resp, "status_code", None), 400)

    def test_get_folder_contents_conflicting_patterns(self):
        open(os.path.join(self.tmp, "experiment.db"), "w").close()
        open(os.path.join(self.tmp, "c.xlef"), "w").close()
        resp: Any = self._call_get_folder(expect_ok=False)
        self.assertEqual(getattr(resp, "status_code", None), 400)

    def test_get_folder_contents_file_browser_extension(self):
        def stub_browser(
            path, folder_uuid=None, image_uuid=None
        ):  # pragma: no cover - simple stub
            return json.dumps(
                {
                    "children": [
                        {"name": "img1", "uuid": "u1", "type": "Image"},
                        {"name": "FolderA", "uuid": "f1", "type": "Folder"},
                    ]
                }
            )

        setattr(self.mod, "EXTENSION_TO_FILE_BROWSER", {".lif": stub_browser})  # type: ignore[attr-defined]
        open(os.path.join(self.tmp, "test.lif"), "w").close()
        ctx = self._call_get_folder({"item_id": "test.lif"})
        self.assertEqual({c["name"] for c in ctx["contents"]}, {"img1", "FolderA"})

    def test_get_folder_contents_file_browser_uuid_and_folder_flag(self):
        def stub_browser(path, folder_uuid=None, image_uuid=None):  # pragma: no cover
            uid = folder_uuid or image_uuid
            return json.dumps(
                {"children": [{"name": "Only", "uuid": uid or "x", "type": "Image"}]}
            )

        setattr(self.mod, "EXTENSION_TO_FILE_BROWSER", {".lif": stub_browser})  # type: ignore[attr-defined]
        open(os.path.join(self.tmp, "abc.lif"), "w").close()
        ctx = self._call_get_folder({"item_id": "abc.lif#ZZZ", "is_folder": 1})
        self.assertEqual(len(ctx["contents"]), 1)
        self.assertTrue(ctx["contents"][0]["id"].startswith("abc.lif#"))

    def test_get_folder_contents_supported_extension_path(self):
        open(os.path.join(self.tmp, "sample.tif"), "w").close()
        ctx = self._call_get_folder({"item_id": "sample.tif"})
        self.assertEqual(len(ctx["contents"]), 1)
        self.assertFalse(ctx["contents"][0]["is_folder"])

    def test_get_folder_contents_zarr_directory(self):
        os.makedirs(os.path.join(self.tmp, "thing.zarr"))
        ctx = self._call_get_folder({"item_id": "thing.zarr"})
        self.assertEqual(len(ctx["contents"]), 1)
        self.assertFalse(ctx["contents"][0]["is_folder"])

    def test_get_folder_contents_invalid_extension(self):
        open(os.path.join(self.tmp, "bad.ext"), "w").close()
        resp = self._call_get_folder({"item_id": "bad.ext"}, expect_ok=False)
        self.assertEqual(getattr(resp, "status_code", None), 400)

    def test_get_folder_contents_special_extension_only(self):
        def stub_browser(path, folder_uuid=None, image_uuid=None):  # pragma: no cover
            return json.dumps({"children": []})

        setattr(self.mod, "EXTENSION_TO_FILE_BROWSER", {".xlef": stub_browser})  # type: ignore[attr-defined]
        open(os.path.join(self.tmp, "one.xlef"), "w").close()
        open(os.path.join(self.tmp, "ignored.txt"), "w").close()
        ctx = self._call_get_folder()
        self.assertEqual([c["name"] for c in ctx["contents"]], ["one.xlef"])

    # import_selected tests
    def _post_import(self, payload, conn=None):
        req = self.factory.post(
            "/importer/import_selected",
            data=json.dumps(payload),
            content_type="application/json",
        )
        return _raw(self.mod.import_selected)(req, conn=conn or self.conn)

    def test_import_selected_missing_fields(self):
        self.assertEqual(self._post_import({"upload": {}}).status_code, 400)
        self.assertEqual(
            self._post_import({"upload": {"selectedLocal": ["a.txt"]}}).status_code, 400
        )
        self.assertEqual(
            self._post_import(
                {
                    "upload": {
                        "selectedLocal": ["a.txt"],
                        "selectedOmero": [("datasets", 5)],
                    }
                }
            ).status_code,
            400,
        )

    def test_import_selected_group_membership(self):
        payload = {
            "upload": {
                "selectedLocal": ["file1.txt"],
                "selectedOmero": [("datasets", 9)],
                "group": "grp1",
            }
        }
        self.assertEqual(self._post_import(payload).status_code, 200)
        payload["upload"]["group"] = "bad"
        self.assertEqual(self._post_import(payload).status_code, 403)

    def test_import_selected_creates_orders_no_preprocessing(self):
        setattr(self.mod, "PREPROCESSING_EXTENSION_MAP", {})  # type: ignore[attr-defined]
        created = []
        setattr(self.mod, "create_upload_order", lambda order: created.append(order))  # type: ignore[attr-defined]
        payload = {
            "upload": {
                "selectedLocal": ["alpha.txt", "beta.txt"],
                "selectedOmero": [("datasets", 2)],
                "group": "grp1",
            }
        }
        self.assertEqual(self._post_import(payload).status_code, 200)
        self.assertEqual(len(created), 1)
        self.assertEqual(len(created[0]["Files"]), 2)

    def test_import_selected_preprocessing_with_uuid_splitting(self):
        created = []
        setattr(self.mod, "create_upload_order", lambda order: created.append(order))  # type: ignore[attr-defined]
        items = [
            {"localPath": "f1.lif", "uuid": "u1"},
            {"localPath": "f2.lif", "uuid": None},
        ]
        for it in items:
            open(os.path.join(self.tmp, it["localPath"]), "w").close()
        payload = {
            "upload": {
                "selectedLocal": items,
                "selectedOmero": [("datasets", 5)],
                "group": "grp1",
            }
        }
        self.assertEqual(self._post_import(payload).status_code, 200)
        self.assertEqual(len(created), 2)
        uuid_orders = [o for o in created if any("f1.lif" in f for f in o["Files"])]
        self.assertEqual(len(uuid_orders), 1)
        self.assertIn("extra_params", uuid_orders[0])
        self.assertEqual(uuid_orders[0]["extra_params"]["image_uuid"], "u1")

    def test_import_selected_preprocessing_multiple_uuid_only(self):
        created = []
        setattr(self.mod, "create_upload_order", lambda order: created.append(order))  # type: ignore[attr-defined]
        items = [
            {"localPath": "a.lif", "uuid": "U1"},
            {"localPath": "b.lif", "uuid": "U2"},
        ]
        for it in items:
            open(os.path.join(self.tmp, it["localPath"]), "w").close()
        payload = {
            "upload": {
                "selectedLocal": items,
                "selectedOmero": [("datasets", 6)],
                "group": "grp1",
            }
        }
        self.assertEqual(self._post_import(payload).status_code, 200)
        self.assertEqual(len(created), 2)
        self.assertEqual(
            {o["extra_params"]["image_uuid"] for o in created}, {"U1", "U2"}
        )

    def test_import_selected_preprocessing_placeholder_no_uuid(self):
        created = []
        setattr(self.mod, "create_upload_order", lambda order: created.append(order))  # type: ignore[attr-defined]
        items = [
            {"localPath": "a.lif", "uuid": None},
            {"localPath": "b.lif", "uuid": None},
        ]
        for it in items:
            open(os.path.join(self.tmp, it["localPath"]), "w").close()
        payload = {
            "upload": {
                "selectedLocal": items,
                "selectedOmero": [("datasets", 7)],
                "group": "grp1",
            }
        }
        self.assertEqual(self._post_import(payload).status_code, 200)
        self.assertEqual(len(created), 1)
        self.assertNotIn("extra_params", created[0])

    def test_process_files_expands_single_nested_leica_container(self):
        created = []
        setattr(self.mod, "create_upload_order", lambda order: created.append(order))  # type: ignore[attr-defined]
        setattr(
            self.mod,
            "extract_nested_leica_items",
            lambda path: [
                {"localPath": path, "uuid": "nested-1"},
                {"localPath": path, "uuid": "nested-2"},
            ],
        )  # type: ignore[attr-defined]
        open(os.path.join(self.tmp, "nested.lif"), "w").close()

        self.mod.process_files(
            ["nested.lif"],
            [("datasets", 11)],
            "grp1",
            "alice",
        )

        self.assertEqual(len(created), 2)
        self.assertEqual(
            {order["extra_params"]["image_uuid"] for order in created},
            {"nested-1", "nested-2"},
        )

    def test_process_files_does_not_expand_selected_nested_subfile(self):
        created = []
        setattr(self.mod, "create_upload_order", lambda order: created.append(order))  # type: ignore[attr-defined]
        called = []
        setattr(
            self.mod,
            "extract_nested_leica_items",
            lambda path: called.append(path) or [{"localPath": path, "uuid": "unexpected"}],
        )  # type: ignore[attr-defined]
        open(os.path.join(self.tmp, "nested.lif"), "w").close()

        self.mod.process_files(
            [{"localPath": "nested.lif", "uuid": "already-selected"}],
            [("datasets", 12)],
            "grp1",
            "alice",
        )

        self.assertEqual(called, [])
        self.assertEqual(len(created), 1)
        self.assertEqual(created[0]["extra_params"]["image_uuid"], "already-selected")

    def test_import_selected_preprocessing_without_uuid_placeholder(self):
        self.mod.PREPROCESSING_CONFIG["screen_db"]["extra_params"] = {"saveoption": "single"}  # type: ignore[index]
        created = []
        setattr(self.mod, "create_upload_order", lambda order: created.append(order))  # type: ignore[attr-defined]
        open(os.path.join(self.tmp, "exp.db"), "w").close()
        self._destination_group(self.conn, 2)
        payload = {
            "upload": {
                "selectedLocal": [{"localPath": "exp.db", "uuid": "ignore"}],
                "selectedOmero": [("screens", 4)],
                "group": "grp2",
            }
        }
        self.assertEqual(self._post_import(payload).status_code, 200)
        self.assertEqual(len(created), 1)
        self.assertNotIn("image_uuid", json.dumps(created[0].get("extra_params", {})))

    def test_import_selected_unknown_destination_type(self):
        created = []
        setattr(self.mod, "create_upload_order", lambda order: created.append(order))  # type: ignore[attr-defined]
        payload = {
            "upload": {
                "selectedLocal": ["file.txt"],
                "selectedOmero": [("weird", 1)],
                "group": "grp1",
            }
        }
        self.assertEqual(self._post_import(payload).status_code, 400)
        self.assertEqual(created, [])

    def test_create_upload_order_and_initialize_biomero_importer(self):
        # Ensure logging ingestion step increments
        from omero_biomero import importer_views as iv

        # Replace log_ingestion_step used inside importer_views with capturing stub
        calls = []

        def capturing(order, stage):  # pragma: no cover simple
            calls.append((order, stage))

        # Monkeypatch the symbol imported into module namespace
        setattr(iv, "log_ingestion_step", capturing)
        iv.create_upload_order(
            {
                "UUID": "123",
                "Files": [],
                "Group": "g",
                "Username": "u",
                "DestinationID": 1,
                "DestinationType": "Dataset",
            }
        )
        self.assertEqual(len(calls), 1)
        # initialize_biomero_importer with env
        os.environ["INGEST_TRACKING_DB_URL"] = "sqlite:///file.db"
        iv.initialize_biomero_importer()
        # remove env and call again to hit early-return branch
        del os.environ["INGEST_TRACKING_DB_URL"]
        iv.initialize_biomero_importer()

    # group_mappings
    def _set_group_mapping_paths(self, config_path=None, mappings_path=None):
        config_path = config_path or os.path.join(self.tmp, "biomero-config.json")
        mappings_path = mappings_path or os.path.join(
            self.tmp, "group-mappings.json"
        )
        setattr(self.mod, "CONFIG_FILE_PATH", config_path)  # type: ignore[attr-defined]
        setattr(
            self.mod,
            "GROUP_MAPPINGS_FILE_PATH",
            mappings_path,
        )  # type: ignore[attr-defined]
        return config_path, mappings_path

    def _post_group_mappings(self, mappings, conn=None):
        request = self.factory.post(
            "/importer/group_mappings",
            data=json.dumps({"mappings": mappings}),
            content_type="application/json",
        )
        return _raw(self.mod.group_mappings)(request, conn=conn or self.conn)

    def _read_json(self, path):
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)

    def test_group_mappings_get_empty(self):
        config_path, mappings_path = self._set_group_mapping_paths()
        with patch(
            "omero_biomero.utils.CONFIG_FILE_PATH", config_path
        ), patch(
            "omero_biomero.utils.GROUP_MAPPINGS_FILE_PATH", mappings_path
        ):
            req = self.factory.get("/importer/group_mappings")
            resp = _raw(self.mod.group_mappings)(req, conn=self.conn)
            self.assertEqual(json.loads(resp.content)["mappings"], {})

    def test_group_mappings_post_writes_both_files_and_preserves_config(self):
        config_path, mappings_path = self._set_group_mapping_paths()
        existing_config = {
            "UPLOADER": {"enabled": True},
            "group_mappings": {"old": {"folder": "old-folder"}},
            "unrelated": ["keep", "me"],
        }
        with open(config_path, "w", encoding="utf-8") as fh:
            json.dump(existing_config, fh)

        mappings = {
            "g1": {"folder": "labA", "groupName": "Group A"},
            "g2": {"folder": "labB", "groupName": "Group B"},
        }
        response = self._post_group_mappings(mappings)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self._read_json(mappings_path), mappings)
        saved_config = self._read_json(config_path)
        self.assertEqual(saved_config["group_mappings"], mappings)
        self.assertEqual(saved_config["UPLOADER"], existing_config["UPLOADER"])
        self.assertEqual(saved_config["unrelated"], existing_config["unrelated"])

    def test_group_mappings_post_supports_busy_bind_mounted_files(self):
        config_path, mappings_path = self._set_group_mapping_paths()
        with open(config_path, "w", encoding="utf-8") as fh:
            json.dump({"keep": "value", "group_mappings": {}}, fh)
        with open(mappings_path, "w", encoding="utf-8") as fh:
            json.dump({}, fh)
        submitted = {"g1": {"folder": "labA"}}

        with patch(
            "omero_biomero.importer_views.os.replace",
            side_effect=OSError(errno.EBUSY, "Device or resource busy"),
        ):
            response = self._post_group_mappings(submitted)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self._read_json(mappings_path), submitted)
        self.assertEqual(
            self._read_json(config_path),
            {"keep": "value", "group_mappings": submitted},
        )
        self.assertEqual(
            [name for name in os.listdir(self.tmp) if name.endswith(".tmp")],
            [],
        )

    def test_group_mappings_post_removes_deleted_mapping_from_both_files(self):
        config_path, mappings_path = self._set_group_mapping_paths()
        old_mappings = {
            "g1": {"folder": "labA"},
            "g2": {"folder": "labB"},
        }
        with open(config_path, "w", encoding="utf-8") as fh:
            json.dump({"group_mappings": old_mappings, "keep": "value"}, fh)
        with open(mappings_path, "w", encoding="utf-8") as fh:
            json.dump(old_mappings, fh)

        submitted = {"g2": {"folder": "labB"}}
        response = self._post_group_mappings(submitted)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self._read_json(mappings_path), submitted)
        self.assertEqual(self._read_json(config_path)["group_mappings"], submitted)

    def test_group_mappings_get_merges_legacy_and_separate_with_override(self):
        config_path, mappings_path = self._set_group_mapping_paths()
        with open(config_path, "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "group_mappings": {
                        "legacy": {"folder": "legacy-only"},
                        "shared": {"folder": "legacy-value"},
                    }
                },
                fh,
            )
        with open(mappings_path, "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "shared": {"folder": "separate-value"},
                    "primary": {"folder": "separate-only"},
                },
                fh,
            )

        with patch(
            "omero_biomero.utils.CONFIG_FILE_PATH", config_path
        ), patch(
            "omero_biomero.utils.GROUP_MAPPINGS_FILE_PATH", mappings_path
        ):
            response = _raw(self.mod.group_mappings)(
                self.factory.get("/importer/group_mappings"), conn=self.conn
            )

        self.assertEqual(
            json.loads(response.content)["mappings"],
            {
                "legacy": {"folder": "legacy-only"},
                "shared": {"folder": "separate-value"},
                "primary": {"folder": "separate-only"},
            },
        )

    def _get_group_mappings_as(self, conn, mappings):
        config_path, mappings_path = self._set_group_mapping_paths()
        with open(mappings_path, "w", encoding="utf-8") as fh:
            json.dump(mappings, fh)
        with patch(
            "omero_biomero.utils.CONFIG_FILE_PATH", config_path
        ), patch(
            "omero_biomero.utils.GROUP_MAPPINGS_FILE_PATH", mappings_path
        ):
            response = _raw(self.mod.group_mappings)(
                self.factory.get("/importer/group_mappings"), conn=conn
            )
        return json.loads(response.content)["mappings"]

    def test_group_mappings_get_member_sees_only_own_group(self):
        conn = self._fake_conn(["grp1", "grp2"], admin=False)  # group ids 1, 2
        mappings = {"1": {"folder": "own"}, "3": {"folder": "other"}}
        self.assertEqual(
            self._get_group_mappings_as(conn, mappings), {"1": {"folder": "own"}}
        )

    def test_group_mappings_get_non_member_sees_nothing_of_that_group(self):
        conn = self._fake_conn(["grp1"], admin=False)  # group id 1
        mappings = {"3": {"folder": "other"}}
        self.assertEqual(self._get_group_mappings_as(conn, mappings), {})

    def test_group_mappings_get_admin_sees_all(self):
        conn = self._fake_conn(["grp1"], admin=True)
        mappings = {"1": {"folder": "own"}, "3": {"folder": "other"}}
        self.assertEqual(self._get_group_mappings_as(conn, mappings), mappings)

    def test_group_mappings_supports_legacy_only_and_creates_directories(self):
        config_path = os.path.join(self.tmp, "legacy", "biomero-config.json")
        mappings_path = os.path.join(self.tmp, "primary", "group-mappings.json")
        self._set_group_mapping_paths(config_path, mappings_path)
        os.makedirs(os.path.dirname(config_path))
        legacy_mappings = {"legacy": {"folder": "legacy-folder"}}
        with open(config_path, "w", encoding="utf-8") as fh:
            json.dump({"group_mappings": legacy_mappings}, fh)

        with patch(
            "omero_biomero.utils.CONFIG_FILE_PATH", config_path
        ), patch(
            "omero_biomero.utils.GROUP_MAPPINGS_FILE_PATH", mappings_path
        ):
            get_response = _raw(self.mod.group_mappings)(
                self.factory.get("/importer/group_mappings"), conn=self.conn
            )
        self.assertEqual(json.loads(get_response.content)["mappings"], legacy_mappings)

        submitted = {"new": {"folder": "new-folder"}}
        post_response = self._post_group_mappings(submitted)
        self.assertEqual(post_response.status_code, 200)
        self.assertEqual(self._read_json(mappings_path), submitted)
        self.assertEqual(self._read_json(config_path)["group_mappings"], submitted)

    def test_group_mappings_post_does_not_create_missing_legacy_config(self):
        config_path = os.path.join(self.tmp, "config", "biomero-config.json")
        mappings_path = os.path.join(self.tmp, "mappings", "group-mappings.json")
        self._set_group_mapping_paths(config_path, mappings_path)
        submitted = {"new": {"folder": "new-folder"}}

        response = self._post_group_mappings(submitted)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self._read_json(mappings_path), submitted)
        self.assertFalse(os.path.exists(config_path))

    def test_group_mappings_post_rejects_non_admin(self):
        self._set_group_mapping_paths()
        non_admin = self._fake_conn(["grp1"], admin=False)
        response = self._post_group_mappings({"g1": "labA"}, conn=non_admin)
        self.assertEqual(response.status_code, 403)

    def test_group_mappings_post_invalid_json(self):
        self._set_group_mapping_paths()
        bad = self.factory.generic(
            "POST",
            "/importer/group_mappings",
            data=b"{not json}",
            content_type="application/json",
        )
        resp = _raw(self.mod.group_mappings)(bad, conn=self.conn)
        self.assertEqual(resp.status_code, 400)

    def test_group_mappings_post_invalid_config_json_returns_error(self):
        config_path, mappings_path = self._set_group_mapping_paths()
        with open(config_path, "w", encoding="utf-8") as fh:
            fh.write("{invalid json")

        response = self._post_group_mappings({"g1": {"folder": "labA"}})

        self.assertEqual(response.status_code, 500)
        self.assertIn("error", json.loads(response.content))
        self.assertFalse(os.path.exists(mappings_path))
        with open(config_path, "r", encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "{invalid json")

    def test_group_mappings_post_write_failure_never_returns_success(self):
        self._set_group_mapping_paths()
        with patch(
            "omero_biomero.importer_views.os.replace",
            side_effect=OSError("disk full"),
        ):
            response = self._post_group_mappings({"g1": {"folder": "labA"}})

        self.assertEqual(response.status_code, 500)
        self.assertIn("error", json.loads(response.content))

    def test_group_mappings_post_config_write_failure_never_returns_success(self):
        config_path, mappings_path = self._set_group_mapping_paths()
        with open(config_path, "w", encoding="utf-8") as fh:
            json.dump({"group_mappings": {}}, fh)
        real_replace = os.replace

        def fail_config_replace(source, destination):
            if destination == config_path:
                raise OSError("config is read-only")
            return real_replace(source, destination)

        with patch(
            "omero_biomero.importer_views.os.replace",
            side_effect=fail_config_replace,
        ):
            response = self._post_group_mappings({"g1": {"folder": "labA"}})

        self.assertEqual(response.status_code, 500)
        self.assertIn("error", json.loads(response.content))
        self.assertTrue(os.path.exists(mappings_path))
        self.assertEqual(self._read_json(config_path), {"group_mappings": {}})

    def test_zarr_type_and_browsability_plate(self):
        # Create a mock Zarr plate directory
        plate_dir = os.path.join(self.tmp, "my_plate.zarr")
        os.makedirs(plate_dir)
        with open(os.path.join(plate_dir, ".zattrs"), "w", encoding="utf-8") as f:
            json.dump({"plate": {"name": "Test Plate", "wells": [{"path": "A/1"}]}}, f)

        # 1. Test get_zarr_type helper function
        self.assertEqual(self.mod.get_zarr_type(plate_dir), "plate")

        # 2. Test get_folder_contents for plate zarr
        # When querying the parent directory, it should list my_plate.zarr as a browseable folder
        ctx = self._call_get_folder()
        contents = {c["name"]: c for c in ctx["contents"]}
        self.assertIn("my_plate.zarr", contents)
        self.assertTrue(contents["my_plate.zarr"]["is_folder"])
        self.assertIsNone(contents["my_plate.zarr"]["metadata"])

    def test_zarr_type_and_browsability_image(self):
        # Create a mock Zarr image directory
        img_dir = os.path.join(self.tmp, "my_image.zarr")
        os.makedirs(img_dir)
        with open(os.path.join(img_dir, ".zattrs"), "w", encoding="utf-8") as f:
            json.dump({"multiscales": [{"version": "0.4"}]}, f)

        # 1. Test get_zarr_type helper
        self.assertEqual(self.mod.get_zarr_type(img_dir), "image")

        # 2. Test get_folder_contents for image zarr
        # When querying the parent directory, it should list my_image.zarr as a browseable folder too
        ctx = self._call_get_folder()
        contents = {c["name"]: c for c in ctx["contents"]}
        self.assertIn("my_image.zarr", contents)
        self.assertTrue(contents["my_image.zarr"]["is_folder"])
        self.assertIsNone(contents["my_image.zarr"]["metadata"])

    def test_zarr_subpath_process_files(self):
        created = []
        setattr(self.mod, "create_upload_order", lambda order: created.append(order))
        
        # Test that process_files resolves "plate" or "image" UUIDs to the root Zarr directory path,
        # but resolves a custom label UUID (e.g. labels/label1.zarr) to the subpath.
        self.mod.process_files(
            [
                {"localPath": "experiment.zarr", "uuid": "plate"},
                {"localPath": "experiment.zarr", "uuid": "image"},
                {"localPath": "experiment.zarr", "uuid": "labels/label1.zarr"},
            ],
            [("datasets", 123)],
            "grp1",
            "alice",
        )
        
        self.assertEqual(len(created), 1)
        expected_root_path = os.path.abspath(os.path.join(self.tmp, "experiment.zarr"))
        expected_label_path = os.path.abspath(os.path.join(self.tmp, "experiment.zarr", "labels/label1.zarr"))
        self.assertEqual(
            created[0]["Files"],
            [expected_root_path, expected_root_path, expected_label_path]
        )





class ImportUploadedFileTests(TestCase):
    """Tests for import_uploaded_file endpoint."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _ensure_stubs()

    def setUp(self):
        self.tmp = os.path.abspath(self._mk_tmp())
        self.tus_dest = os.path.join(self.tmp, "tus_destination")
        self.config_path = os.path.join(self.tmp, "biomero-config.json")
        self.group_mappings_path = os.path.join(self.tmp, "group-mappings.json")
        os.makedirs(self.tus_dest, exist_ok=True)

        _INGEST_LOG.clear()
        self.factory = RequestFactory()
        self.mod = _import_module()

        # Patch TUS destination directory
        setattr(self.mod, "UPLOADER_DESTINATION_DIR", self.tus_dest)
        setattr(self.mod, "BASE_DIR", self.tmp)
        setattr(self.mod, "CONFIG_FILE_PATH", self.config_path)
        setattr(self.mod, "GROUP_MAPPINGS_FILE_PATH", self.group_mappings_path)

        # Mock process_files to avoid actual import
        self._original_process_files = getattr(self.mod, "process_files", None)
        self._process_files_calls = []

        def mock_process_files(items, destinations, group, username, base_dir=None, **kwargs):
            # Record the full path the order would get from base_dir + item.
            self._process_files_calls.append(
                {
                    "items": [os.path.join(base_dir, item) if base_dir else item for item in items],
                    "destinations": destinations,
                    "group": group,
                    "username": username,
                }
            )

        setattr(self.mod, "process_files", mock_process_files)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)
        if self._original_process_files:
            setattr(self.mod, "process_files", self._original_process_files)

    def _mk_tmp(self):
        return tempfile.mkdtemp(prefix="test_importer_upload_")

    def _fake_conn(self, groups, admin=False, user_id=5, username="alice"):
        user = MagicMock()
        user.getName.return_value = username
        user.getId.return_value = user_id
        grp_objs = []
        for g in groups:
            go = MagicMock()
            go.getName.return_value = g
            go.getId.return_value = hash(g) % 1000  # Simple ID generation
            grp_objs.append(go)
        conn = MagicMock()
        conn.getUser.return_value = user
        conn.getGroupsMemberOf.return_value = grp_objs
        conn.isAdmin.return_value = admin

        # Mock getGroupFromContext
        current_grp = MagicMock()
        current_grp.getName.return_value = groups[0] if groups else "default"
        current_grp.getId.return_value = hash(current_grp.getName.return_value) % 1000
        conn.getGroupFromContext.return_value = current_grp

        # Whatever object a test returns from getObject lives in the group the
        # view switched to (or the current group).
        def get_object(*args, **kwargs):
            target = conn.getObject.return_value
            if target is None:
                return None
            group_id = (
                conn.setGroupForSession.call_args.args[0]
                if conn.setGroupForSession.call_args
                else current_grp.getId.return_value
            )
            details = target.getDetails.return_value
            details.getGroup.return_value.getId.return_value = group_id
            return target

        conn.getObject.side_effect = get_object
        return conn

    def _create_test_file(self, filename, user_id=5, content=b"test content"):
        """Create a test file in user-specific TUS destination."""
        user_dir = os.path.join(self.tus_dest, f"user_{user_id}")
        os.makedirs(user_dir, exist_ok=True)
        file_path = os.path.join(user_dir, filename)
        with open(file_path, "wb") as f:
            f.write(content)
        return file_path

    def _create_legacy_file(self, filename, content=b"test content"):
        """Create a test file in legacy location (without user subdirectory)."""
        file_path = os.path.join(self.tus_dest, filename)
        with open(file_path, "wb") as f:
            f.write(content)
        return file_path

    def _create_group_folder_upload_file(
        self, filename, group_folder, username="alice", content=b"test content"
    ):
        uploads_dir = os.path.join(self.tmp, group_folder, "uploads", username)
        os.makedirs(uploads_dir, exist_ok=True)
        file_path = os.path.join(uploads_dir, filename)
        with open(file_path, "wb") as f:
            f.write(content)
        return file_path

    def _write_uploader_config(self, upload_to_group_folder=False):
        with open(self.config_path, "w", encoding="utf-8") as fh:
            json.dump(
                {"UPLOADER": {"upload_to_group_folder": upload_to_group_folder}},
                fh,
            )

    def _write_group_mappings(self, mappings):
        with open(self.group_mappings_path, "w", encoding="utf-8") as fh:
            json.dump(mappings, fh)

    def _call_import(self, data, conn):
        """Call import_uploaded_file with given data."""
        req = self.factory.post(
            "/api/importer/import_uploaded_file/",
            data=json.dumps(data),
            content_type="application/json",
        )
        return _raw(self.mod.import_uploaded_file)(req, conn=conn)

    # Basic validation tests
    def test_missing_filename(self):
        """Should reject request without filename."""
        conn = self._fake_conn(["grp1"])
        resp = self._call_import({"datasetId": 123}, conn)

        self.assertEqual(resp.status_code, 400)
        self.assertIn("No filename provided", resp.content.decode())

    def test_missing_dataset_id(self):
        """Should reject request without datasetId."""
        conn = self._fake_conn(["grp1"])
        resp = self._call_import({"filename": "test.tif"}, conn)

        self.assertEqual(resp.status_code, 400)
        self.assertIn("No dataset ID provided", resp.content.decode())

    def test_file_not_found(self):
        """Should return 404 if file doesn't exist."""
        conn = self._fake_conn(["grp1"])
        resp = self._call_import(
            {
                "filename": "nonexistent.tif",
                "datasetId": 123,
            },
            conn,
        )

        self.assertEqual(resp.status_code, 404)
        self.assertIn("File not found", resp.content.decode())

    def test_import_uploaded_file_finds_group_folder_upload(self):
        self._write_uploader_config(upload_to_group_folder=True)
        conn = self._fake_conn(["grp1"], user_id=5, username="alice")
        group_id = conn.getGroupsMemberOf.return_value[0].getId.return_value
        self._write_group_mappings(
            {str(group_id): {"folder": "grp1-folder", "groupName": "grp1"}}
        )
        self._create_group_folder_upload_file(
            "group-upload.tif", "grp1-folder", username="alice"
        )

        dataset = MagicMock()
        dataset.canLink.return_value = True
        conn.getObject.return_value = dataset

        resp = self._call_import(
            {
                "filename": "group-upload.tif",
                "datasetId": 123,
                "datasetType": "Dataset",
                "group": "grp1",
            },
            conn,
        )

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(self._process_files_calls), 1)
        self.assertEqual(
            self._process_files_calls[0]["items"],
            [
                os.path.join(
                    self.tmp,
                    "grp1-folder",
                    "uploads",
                    "alice",
                    "group-upload.tif",
                )
            ],
        )

    def test_import_uploaded_file_finds_group_folder_upload_by_group_id(self):
        self._write_uploader_config(upload_to_group_folder=True)
        conn = self._fake_conn(["grp1"], user_id=5, username="alice")
        group_id = conn.getGroupsMemberOf.return_value[0].getId.return_value
        self._write_group_mappings(
            {str(group_id): {"folder": "grp1-folder", "groupName": "grp1"}}
        )
        self._create_group_folder_upload_file(
            "group-upload-id.tif", "grp1-folder", username="alice"
        )

        dataset = MagicMock()
        dataset.canLink.return_value = True
        conn.getObject.return_value = dataset

        resp = self._call_import(
            {
                "filename": "group-upload-id.tif",
                "datasetId": 123,
                "datasetType": "Dataset",
                "groupId": group_id,
            },
            conn,
        )

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(self._process_files_calls), 1)
        self.assertEqual(
            self._process_files_calls[0]["items"],
            [
                os.path.join(
                    self.tmp,
                    "grp1-folder",
                    "uploads",
                    "alice",
                    "group-upload-id.tif",
                )
            ],
        )

    def test_invalid_json(self):
        """Should handle invalid JSON gracefully."""
        conn = self._fake_conn(["grp1"])
        req = self.factory.post(
            "/api/importer/import_uploaded_file/",
            data=b"{invalid json}",
            content_type="application/json",
        )
        resp = _raw(self.mod.import_uploaded_file)(req, conn=conn)

        self.assertEqual(resp.status_code, 400)

    # File location tests
    def test_import_from_user_directory(self):
        """Should find file in user-specific directory."""
        user_id = 42
        filename = "user_file.tif"
        self._create_test_file(filename, user_id=user_id)

        conn = self._fake_conn(["grp1"], user_id=user_id)

        # Mock dataset access
        dataset = MagicMock()
        dataset.canLink.return_value = True
        conn.getObject.return_value = dataset

        resp = self._call_import(
            {
                "filename": filename,
                "datasetId": 123,
                "datasetType": "Dataset",
            },
            conn,
        )

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(self._process_files_calls), 1)

    def test_import_from_legacy_directory(self):
        """Should find file in legacy directory for backwards compatibility."""
        user_id = 42
        filename = "legacy_file.tif"
        self._create_legacy_file(filename)

        conn = self._fake_conn(["grp1"], user_id=user_id)

        # Mock dataset access
        dataset = MagicMock()
        dataset.canLink.return_value = True
        conn.getObject.return_value = dataset

        resp = self._call_import(
            {
                "filename": filename,
                "datasetId": 123,
                "datasetType": "Dataset",
            },
            conn,
        )

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(self._process_files_calls), 1)

    def test_user_directory_takes_precedence(self):
        """User directory should be checked before legacy directory."""
        user_id = 42
        filename = "both_locations.tif"

        # Create file in both locations with different content
        self._create_test_file(filename, user_id=user_id, content=b"user content")
        self._create_legacy_file(filename, content=b"legacy content")

        conn = self._fake_conn(["grp1"], user_id=user_id)

        # Mock dataset access
        dataset = MagicMock()
        dataset.canLink.return_value = True
        conn.getObject.return_value = dataset

        resp = self._call_import(
            {
                "filename": filename,
                "datasetId": 123,
                "datasetType": "Dataset",
            },
            conn,
        )

        self.assertEqual(resp.status_code, 200)
        # Verify the user-specific path was used
        call = self._process_files_calls[0]
        self.assertIn(f"user_{user_id}", call["items"][0])

    # Authorization tests
    def test_group_not_member(self):
        """Should reject if user not member of requested group."""
        user_id = 42
        filename = "test.tif"
        self._create_test_file(filename, user_id=user_id)

        conn = self._fake_conn(["grp1", "grp2"], user_id=user_id)

        resp = self._call_import(
            {
                "filename": filename,
                "datasetId": 123,
                "group": "grp_not_member",
            },
            conn,
        )

        self.assertEqual(resp.status_code, 403)
        self.assertIn("not a member of group", resp.content.decode())

    def test_dataset_not_found(self):
        """Should return 404 if dataset doesn't exist."""
        user_id = 42
        filename = "test.tif"
        self._create_test_file(filename, user_id=user_id)

        conn = self._fake_conn(["grp1"], user_id=user_id)
        conn.getObject.return_value = None  # Dataset not found

        resp = self._call_import(
            {
                "filename": filename,
                "datasetId": 999,
                "datasetType": "Dataset",
            },
            conn,
        )

        self.assertEqual(resp.status_code, 404)
        self.assertIn("not found", resp.content.decode())

    def test_dataset_no_write_permission(self):
        """Should reject if user cannot link to dataset."""
        user_id = 42
        filename = "test.tif"
        self._create_test_file(filename, user_id=user_id)

        conn = self._fake_conn(["grp1"], user_id=user_id)

        # Mock dataset without link permission
        dataset = MagicMock()
        dataset.canLink.return_value = False
        conn.getObject.return_value = dataset

        resp = self._call_import(
            {
                "filename": filename,
                "datasetId": 123,
                "datasetType": "Dataset",
            },
            conn,
        )

        self.assertEqual(resp.status_code, 403)
        self.assertIn("permission", resp.content.decode())

    def test_project_destination_is_refused(self):
        """Orders cannot target a Project, so it is refused up front."""
        user_id = 42
        filename = "test.tif"
        self._create_test_file(filename, user_id=user_id)
        conn = self._fake_conn(["grp1"], user_id=user_id)

        resp = self._call_import(
            {"filename": filename, "datasetId": 123, "datasetType": "Project"},
            conn,
        )

        self.assertEqual(resp.status_code, 400)
        self.assertEqual(self._process_files_calls, [])

    # Success path tests
    def test_successful_import_to_dataset(self):
        """Should successfully queue file for import to dataset."""
        user_id = 42
        filename = "success.tif"
        self._create_test_file(filename, user_id=user_id)

        conn = self._fake_conn(["grp1"], user_id=user_id, username="testuser")

        # Mock dataset with write permission
        dataset = MagicMock()
        dataset.canLink.return_value = True
        conn.getObject.return_value = dataset

        resp = self._call_import(
            {
                "filename": filename,
                "datasetId": 123,
                "datasetType": "Dataset",
                "group": "grp1",
            },
            conn,
        )

        self.assertEqual(resp.status_code, 200)
        data = json.loads(resp.content)
        self.assertEqual(data["status"], "success")

        # Verify process_files was called correctly
        self.assertEqual(len(self._process_files_calls), 1)
        call = self._process_files_calls[0]
        self.assertEqual(call["destinations"], [["Dataset", 123]])
        self.assertEqual(call["group"], "grp1")
        self.assertEqual(call["username"], "testuser")

    def test_successful_import_default_group(self):
        """Should use current context group if not specified."""
        user_id = 42
        filename = "default_group.tif"
        self._create_test_file(filename, user_id=user_id)

        conn = self._fake_conn(["grp1", "grp2"], user_id=user_id)

        # Mock dataset with write permission
        dataset = MagicMock()
        dataset.canLink.return_value = True
        conn.getObject.return_value = dataset

        resp = self._call_import(
            {
                "filename": filename,
                "datasetId": 123,
                "datasetType": "Dataset",
                # No group specified
            },
            conn,
        )

        self.assertEqual(resp.status_code, 200)

        # Should use first group (from getGroupFromContext mock)
        call = self._process_files_calls[0]
        self.assertEqual(call["group"], "grp1")

    def test_different_users_same_filename(self):
        """Different users should have isolated file namespaces."""
        filename = "same_name.tif"

        # Create files for two different users
        self._create_test_file(filename, user_id=1, content=b"user1 content")
        self._create_test_file(filename, user_id=2, content=b"user2 content")

        # User 1 imports their file
        conn1 = self._fake_conn(["grp1"], user_id=1, username="user1")
        dataset1 = MagicMock()
        dataset1.canLink.return_value = True
        conn1.getObject.return_value = dataset1

        resp1 = self._call_import(
            {
                "filename": filename,
                "datasetId": 100,
                "datasetType": "Dataset",
            },
            conn1,
        )
        self.assertEqual(resp1.status_code, 200)

        # User 2 imports their file
        conn2 = self._fake_conn(["grp1"], user_id=2, username="user2")
        dataset2 = MagicMock()
        dataset2.canLink.return_value = True
        conn2.getObject.return_value = dataset2

        resp2 = self._call_import(
            {
                "filename": filename,
                "datasetId": 200,
                "datasetType": "Dataset",
            },
            conn2,
        )
        self.assertEqual(resp2.status_code, 200)

        # Verify both imports used different paths
        self.assertEqual(len(self._process_files_calls), 2)
        self.assertIn("user_1", self._process_files_calls[0]["items"][0])
        self.assertIn("user_2", self._process_files_calls[1]["items"][0])


class ContainmentFixture(TestCase):
    """Import mount with group folders, a member connection and request helpers."""

    GROUP_A = 1
    GROUP_ROOT = 2
    GROUP_UNMAPPED = 3

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _ensure_stubs()

    def setUp(self):
        self.base = os.path.realpath(tempfile.mkdtemp(prefix="test_contain_base_"))
        self.outside = os.path.realpath(tempfile.mkdtemp(prefix="test_contain_out_"))
        self.addCleanup(shutil.rmtree, self.base, True)
        self.addCleanup(shutil.rmtree, self.outside, True)
        os.makedirs(os.path.join(self.base, "grpA"))
        for path in (
            os.path.join(self.base, "grpA", "a.tif"),
            os.path.join(self.base, "secret.tif"),
            os.path.join(self.outside, "outside.tif"),
        ):
            open(path, "w").close()
        self.mappings_path = os.path.join(self.base, "group-mappings.json")
        with open(self.mappings_path, "w", encoding="utf-8") as fh:
            json.dump(
                {
                    str(self.GROUP_A): {"folder": "grpA", "groupName": "A"},
                    str(self.GROUP_ROOT): {"folder": "root", "groupName": "R"},
                },
                fh,
            )

        _INGEST_LOG.clear()
        self.factory = RequestFactory()
        self.mod = _import_module()
        self.mod.BASE_DIR = self.base
        self.mod.GROUP_MAPPINGS_FILE_PATH = self.mappings_path
        self.mod.CONFIG_FILE_PATH = os.path.join(self.base, "missing-config.json")
        self.mod.PREPROCESSING_EXTENSION_MAP = {}
        self.created = []
        self.mod.create_upload_order = self.created.append
        self.conn = self._fake_conn()

    def _fake_conn(self, current_group=GROUP_A):
        conn = MagicMock()
        conn.isAdmin.return_value = False
        conn.getUser.return_value.getName.return_value = "alice"
        groups = {}
        for group_id, name in (
            (self.GROUP_A, "A"),
            (self.GROUP_ROOT, "R"),
            (self.GROUP_UNMAPPED, "U"),
        ):
            group = MagicMock()
            group.getId.return_value = group_id
            group.getName.return_value = name
            groups[group_id] = group
        conn.getGroupsMemberOf.return_value = list(groups.values())
        conn.getGroupFromContext.return_value = groups[current_group]
        conn.getObject.return_value.canLink.return_value = True
        self._destination_group(conn, self.GROUP_A)
        return conn

    @staticmethod
    def _destination_group(conn, group_id):
        details = conn.getObject.return_value.getDetails.return_value
        details.getGroup.return_value.getId.return_value = group_id

    def _folder(self, item_id=None, group=GROUP_A):
        params = {"group": group}
        if item_id is not None:
            params["item_id"] = item_id
        request = self.factory.get("/importer/get_folder_contents", data=params)
        response = self.mod.get_folder_contents(request, conn=self.conn)
        # Depending on the decorator in use, listings arrive as dict or JSON.
        if isinstance(response, JsonResponse):
            return json.loads(response.content.decode("utf-8"))
        return response

    def _import(self, selected, group="A", destinations=(("datasets", 5),)):
        request = self.factory.post(
            "/importer/import_selected",
            data=json.dumps(
                {
                    "upload": {
                        "selectedLocal": selected,
                        "selectedOmero": [list(d) for d in destinations],
                        "group": group,
                    }
                }
            ),
            content_type="application/json",
        )
        return self.mod.import_selected(request, conn=self.conn)


class ImportPathContainmentTests(ContainmentFixture):
    """Client-supplied paths stay inside the user's group folder."""

    # resolve_under
    def test_resolve_under_rejects_paths_leaving_root(self):
        from omero_biomero.utils import resolve_under

        self.assertEqual(
            resolve_under(self.base, "grpA/a.tif"),
            os.path.join(self.base, "grpA", "a.tif"),
        )
        for bad in ("../x", "grpA/../../x", self.outside, "/etc/passwd", "a\x00b", ""):
            with self.subTest(path=bad), self.assertRaises(ValueError):
                resolve_under(self.base, bad)
        with self.assertRaises(ValueError):
            resolve_under(self.base, "secret.tif", root=os.path.join(self.base, "grpA"))

    # get_folder_contents
    def test_folder_listing_inside_group_folder_works(self):
        result = self._folder("grpA")
        self.assertEqual([c["id"] for c in result["contents"]], [os.path.join("grpA", "a.tif")])

    def test_folder_listing_rejects_parent_segments_and_absolute_paths(self):
        relative_outside = os.path.relpath(self.outside, self.base)
        for item_id in (relative_outside, self.outside, "grpA/../" + relative_outside):
            with self.subTest(item_id=item_id):
                self.assertEqual(self._folder(item_id).status_code, 403)

    def test_folder_listing_rejects_sibling_of_group_folder(self):
        self.assertEqual(self._folder("secret.tif").status_code, 403)

    def test_folder_listing_rejects_group_without_mapping(self):
        self.assertEqual(self._folder("grpA", group=self.GROUP_UNMAPPED).status_code, 403)

    def test_folder_listing_rejects_group_user_is_not_member_of(self):
        self.assertEqual(self._folder("grpA", group=99).status_code, 403)

    def test_root_listing_only_for_root_mapped_group(self):
        self.assertEqual(self._folder(group=self.GROUP_A)["contents"], [])
        names = {c["name"] for c in self._folder(group=self.GROUP_ROOT)["contents"]}
        self.assertIn("secret.tif", names)

    def test_folder_listing_rejects_symlink_out_of_group_folder(self):
        link = os.path.join(self.base, "grpA", "link")
        try:
            os.symlink(self.outside, link, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("symbolic links unavailable")
        self.assertEqual(self._folder("grpA/link").status_code, 403)

    def test_admin_may_browse_whole_mount(self):
        self.conn.isAdmin.return_value = True
        names = {c["name"] for c in self._folder(group=self.GROUP_UNMAPPED)["contents"]}
        self.assertIn("grpA", names)

    # import_selected
    def test_import_inside_group_folder_creates_order(self):
        response = self._import(["grpA/a.tif"])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.created[0]["Files"], [os.path.join(self.base, "grpA", "a.tif")])
        self.conn.getObject.assert_called_with("Dataset", 5)

    def test_import_rejects_paths_outside_group_folder(self):
        relative_outside = os.path.join(os.path.relpath(self.outside, self.base), "outside.tif")
        for selected in (
            [relative_outside],
            [os.path.join(self.outside, "outside.tif")],
            ["secret.tif"],
            ["grpA/a.tif", "secret.tif"],
            [{"localPath": "grpA/x.zarr", "uuid": "../../secret.tif"}],
        ):
            with self.subTest(selected=selected):
                self.assertEqual(self._import(selected).status_code, 403)
        self.assertEqual(self.created, [])

    def test_import_rejects_group_without_mapping(self):
        self.assertEqual(self._import(["grpA/a.tif"], group="U").status_code, 403)
        self.assertEqual(self.created, [])

    def test_import_refuses_destination_in_another_group(self):
        # Web sessions query all groups, so the destination group is checked.
        self._destination_group(self.conn, self.GROUP_ROOT)
        self.assertEqual(self._import(["grpA/a.tif"]).status_code, 403)
        self.assertEqual(self.created, [])

    def test_root_mapped_group_imports_anywhere_in_mount(self):
        self._destination_group(self.conn, self.GROUP_ROOT)
        self.assertEqual(self._import(["secret.tif"], group="R").status_code, 200)
        self.assertEqual(self.created[0]["Files"], [os.path.join(self.base, "secret.tif")])

    def test_admin_imports_outside_any_group_folder(self):
        self.conn.isAdmin.return_value = True
        self._destination_group(self.conn, self.GROUP_UNMAPPED)
        self.assertEqual(self._import(["secret.tif"], group="U").status_code, 200)
        self.assertEqual(self.created[0]["Files"], [os.path.join(self.base, "secret.tif")])

    def test_upload_from_before_upgrade_is_imported_from_user_folder(self):
        # Uploads finished across the upgrade land in user_<id> (see the TUS
        # test); with group folders enabled they must still be found there.
        tus_dest = os.path.join(self.base, "tus")
        os.makedirs(os.path.join(tus_dest, "user_5"))
        open(os.path.join(tus_dest, "user_5", "old.tif"), "w").close()
        self.mod.UPLOADER_DESTINATION_DIR = tus_dest
        with open(self.mod.CONFIG_FILE_PATH, "w", encoding="utf-8") as fh:
            json.dump({"UPLOADER": {"upload_to_group_folder": True}}, fh)
        self.conn.getUser.return_value.getId.return_value = 5
        self.conn.getObject.return_value.canLink.return_value = True
        request = self.factory.post(
            "/api/importer/import_uploaded_file/",
            data=json.dumps({"filename": "old.tif", "datasetId": 1, "groupId": self.GROUP_A}),
            content_type="application/json",
        )
        response = self.mod.import_uploaded_file(request, conn=self.conn)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.created[0]["Files"], [os.path.join(tus_dest, "user_5", "old.tif")])

    def test_uploaded_file_destination_must_be_in_selected_group(self):
        tus_dest = os.path.join(self.base, "tus")
        os.makedirs(os.path.join(tus_dest, "user_5"))
        open(os.path.join(tus_dest, "user_5", "new.tif"), "w").close()
        self.mod.UPLOADER_DESTINATION_DIR = tus_dest
        self.conn.getUser.return_value.getId.return_value = 5
        self._destination_group(self.conn, self.GROUP_ROOT)
        request = self.factory.post(
            "/api/importer/import_uploaded_file/",
            data=json.dumps({"filename": "new.tif", "datasetId": 1, "groupId": self.GROUP_A}),
            content_type="application/json",
        )
        response = self.mod.import_uploaded_file(request, conn=self.conn)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.created, [])

    def _import_upload(self, payload):
        tus_dest = os.path.join(self.base, "tus")
        os.makedirs(os.path.join(tus_dest, "user_5"), exist_ok=True)
        open(os.path.join(tus_dest, "user_5", "new.tif"), "w").close()
        self.mod.UPLOADER_DESTINATION_DIR = tus_dest
        self.conn.getUser.return_value.getId.return_value = 5
        request = self.factory.post(
            "/api/importer/import_uploaded_file/",
            data=json.dumps({"filename": "new.tif", **payload}),
            content_type="application/json",
        )
        return self.mod.import_uploaded_file(request, conn=self.conn)

    def test_uploaded_file_to_screen_in_other_group_is_refused(self):
        self._destination_group(self.conn, self.GROUP_ROOT)
        response = self._import_upload(
            {"datasetId": 4, "datasetType": "Screen", "groupId": self.GROUP_A}
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.created, [])

    def test_uploaded_file_to_screen_without_link_permission_is_refused(self):
        self.conn.getObject.return_value.canLink.return_value = False
        response = self._import_upload(
            {"datasetId": 4, "datasetType": "screens", "groupId": self.GROUP_A}
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.created, [])

    def test_uploaded_file_to_screen_in_selected_group_is_queued(self):
        response = self._import_upload(
            {"datasetId": 4, "datasetType": "Screen", "groupId": self.GROUP_A}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.created[0]["DestinationType"], "Screen")
        self.conn.getObject.assert_called_with("Screen", 4)

    def test_uploaded_file_without_resolvable_group_is_refused(self):
        self.conn.getGroupFromContext.return_value = None
        response = self._import_upload({"datasetId": 1})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.created, [])

    def test_folder_errors_do_not_reveal_absolute_paths(self):
        for name in ("a.xlef", "b.xlef"):
            open(os.path.join(self.base, "grpA", name), "w").close()
        self.mod.FILE_OR_EXTENSION_PATTERNS_EXCLUSIVE = [".xlef"]
        response = self._folder("grpA")
        self.assertEqual(response.status_code, 400)
        self.assertNotIn(self.base, response.content.decode())

    def test_import_requires_link_permission_on_destination(self):
        self.conn.getObject.return_value.canLink.return_value = False
        self.assertEqual(self._import(["grpA/a.tif"]).status_code, 403)
        self.conn.getObject.return_value = None
        self.assertEqual(self._import(["grpA/a.tif"]).status_code, 404)
        self.assertEqual(self.created, [])

    def test_nested_container_expansion_is_contained(self):
        self.mod.UPLOADER_NESTED_FILE_EXTENSIONS = [".lif"]
        opened = []
        self.mod.extract_nested_leica_items = lambda path: opened.append(path) or []
        relative_outside = os.path.join(os.path.relpath(self.outside, self.base), "x.lif")
        with self.assertRaises(self.mod.PathNotAllowed):
            self.mod.process_files(
                [relative_outside], [("datasets", 1)], "A", "alice",
                allowed_root=os.path.join(self.base, "grpA"),
            )
        self.assertEqual(opened, [])

    # import_uploaded_file
    def test_uploaded_file_name_must_not_contain_a_path(self):
        tus_dest = os.path.join(self.base, "tus")
        os.makedirs(os.path.join(tus_dest, "user_5"))
        self.mod.UPLOADER_DESTINATION_DIR = tus_dest
        self.conn.getUser.return_value.getId.return_value = 5
        for filename in ("../../secret.tif", os.path.join(self.base, "secret.tif")):
            with self.subTest(filename=filename):
                request = self.factory.post(
                    "/api/importer/import_uploaded_file/",
                    data=json.dumps({"filename": filename, "datasetId": 1}),
                    content_type="application/json",
                )
                response = self.mod.import_uploaded_file(request, conn=self.conn)
                self.assertEqual(response.status_code, 400)
        self.assertEqual(self.created, [])


def _link_folder(target, link, test):
    """Link ``link`` to the folder ``target``, or skip when links are unavailable.

    Windows without the symlink privilege falls back to a directory junction,
    which path resolution follows in the same way.
    """
    try:
        os.symlink(target, link, target_is_directory=True)
        return
    except (OSError, NotImplementedError):
        pass
    if os.name == "nt":
        try:
            import _winapi

            _winapi.CreateJunction(target, link)
            return
        except (ImportError, OSError):
            pass
    test.skipTest("symbolic links unavailable")


class LinkedStorageTests(ContainmentFixture):
    """Storage joined into the import mount with links (ALLOWED_IMPORT_ROOTS).

    Setup (a): a group folder that is itself a link to other storage.
    Setup (b): a link inside a group folder that points at other storage.
    """

    def setUp(self):
        super().setUp()
        from omero_biomero import utils

        self.utils = utils
        self.storage = os.path.realpath(tempfile.mkdtemp(prefix="test_contain_nfs_"))
        self.addCleanup(shutil.rmtree, self.storage, True)
        os.makedirs(os.path.join(self.storage, "grpL"))
        os.makedirs(os.path.join(self.storage, "proj"))
        open(os.path.join(self.storage, "grpL", "l.tif"), "w").close()
        open(os.path.join(self.storage, "proj", "p.tif"), "w").close()
        # (a) group folder "grpL" is a link to other storage.
        _link_folder(
            os.path.join(self.storage, "grpL"), os.path.join(self.base, "grpL"), self
        )
        # (b) a link inside group folder "grpA" points at other storage.
        _link_folder(
            os.path.join(self.storage, "proj"),
            os.path.join(self.base, "grpA", "proj"),
            self,
        )
        with open(self.mappings_path, "r", encoding="utf-8") as fh:
            mappings = json.load(fh)
        mappings[str(self.GROUP_UNMAPPED)] = {"folder": "grpL", "groupName": "U"}
        with open(self.mappings_path, "w", encoding="utf-8") as fh:
            json.dump(mappings, fh)
        self.allow_storage(False)

    def allow_storage(self, enabled):
        patcher = patch.object(
            self.utils, "ALLOWED_LINK_TARGETS", [self.storage] if enabled else []
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def as_admin(self):
        self.conn.isAdmin.return_value = True

    def listed(self, item_id, group):
        result = self._folder(item_id, group=group)
        if not isinstance(result, dict):
            return result.status_code
        return sorted(c["name"] for c in result["contents"])

    def imported(self, path, group):
        self._destination_group(self.conn, {"A": self.GROUP_A, "U": self.GROUP_UNMAPPED}[group])
        self.created.clear()
        return self._import([path], group=group).status_code

    # Setup (a): the group folder itself is a link.
    def test_a_member_is_refused_linked_group_folder_without_setting(self):
        # The importer would refuse a target outside its folders, so the web
        # refuses it as well, for members as for admins.
        self.assertEqual(self.listed("grpL", self.GROUP_UNMAPPED), 403)
        self.assertEqual(self.imported("grpL/l.tif", "U"), 403)
        self.assertEqual(self.created, [])

    def test_a_member_imports_from_linked_group_folder_with_setting(self):
        self.allow_storage(True)
        self.assertEqual(self.listed("grpL", self.GROUP_UNMAPPED), ["l.tif"])
        self.assertEqual(self.imported("grpL/l.tif", "U"), 200)

    def test_a_admin_is_refused_linked_group_folder_without_setting(self):
        self.as_admin()
        self.assertNotIn("grpL", self.listed(None, self.GROUP_A))
        self.assertEqual(self.listed("grpL", self.GROUP_A), 403)
        self.assertEqual(self.imported("grpL/l.tif", "U"), 403)
        self.assertEqual(self.created, [])

    def test_a_admin_imports_from_linked_group_folder_with_setting(self):
        self.allow_storage(True)
        self.as_admin()
        self.assertIn("grpL", self.listed(None, self.GROUP_A))
        self.assertEqual(self.listed("grpL", self.GROUP_A), ["l.tif"])
        self.assertEqual(self.imported("grpL/l.tif", "U"), 200)
        self.assertEqual(
            self.created[0]["Files"], [os.path.join(self.base, "grpL", "l.tif")]
        )

    # Setup (b): a link inside a group folder points at other storage.
    def test_b_member_is_refused_link_out_of_group_folder_without_setting(self):
        self.assertEqual(self.listed("grpA", self.GROUP_A), ["a.tif"])
        self.assertEqual(self.listed("grpA/proj", self.GROUP_A), 403)
        self.assertEqual(self.imported("grpA/proj/p.tif", "A"), 403)
        self.assertEqual(self.created, [])

    def test_b_member_imports_through_link_with_setting(self):
        self.allow_storage(True)
        self.assertEqual(self.listed("grpA", self.GROUP_A), ["a.tif", "proj"])
        self.assertEqual(self.listed("grpA/proj", self.GROUP_A), ["p.tif"])
        self.assertEqual(self.imported("grpA/proj/p.tif", "A"), 200)
        self.assertEqual(
            self.created[0]["Files"],
            [os.path.join(self.base, "grpA", "proj", "p.tif")],
        )

    def test_b_admin_is_refused_link_out_of_mount_without_setting(self):
        self.as_admin()
        self.assertEqual(self.listed("grpA", self.GROUP_A), ["a.tif"])
        self.assertEqual(self.imported("grpA/proj/p.tif", "A"), 403)

    def test_b_admin_imports_through_link_with_setting(self):
        self.allow_storage(True)
        self.as_admin()
        self.assertEqual(self.listed("grpA", self.GROUP_A), ["a.tif", "proj"])
        self.assertEqual(self.imported("grpA/proj/p.tif", "A"), 200)

    # The setting never makes a listed folder reachable by naming it.
    def test_listed_folder_cannot_be_named_directly(self):
        self.allow_storage(True)
        relative = os.path.join(os.path.relpath(self.storage, self.base), "proj", "p.tif")
        absolute = os.path.join(self.storage, "proj", "p.tif")
        for admin in (False, True):
            self.conn.isAdmin.return_value = admin
            for path in (relative, absolute, "grpA/../" + relative):
                with self.subTest(admin=admin, path=path):
                    self.assertEqual(self.imported(path, "A"), 403)
                    self.assertEqual(self.listed(os.path.dirname(path), self.GROUP_A), 403)
        self.assertEqual(self.created, [])

    def test_link_to_folder_that_is_not_listed_is_refused(self):
        other = os.path.realpath(tempfile.mkdtemp(prefix="test_contain_other_"))
        self.addCleanup(shutil.rmtree, other, True)
        patcher = patch.object(self.utils, "ALLOWED_LINK_TARGETS", [other])
        patcher.start()
        self.addCleanup(patcher.stop)
        for admin in (False, True):
            self.conn.isAdmin.return_value = admin
            with self.subTest(admin=admin):
                self.assertEqual(self.listed("grpA", self.GROUP_A), ["a.tif"])
                self.assertEqual(self.listed("grpA/proj", self.GROUP_A), 403)
                self.assertEqual(self.imported("grpA/proj/p.tif", "A"), 403)
        self.assertEqual(self.created, [])

    def test_uploaded_file_candidates_skip_links_to_listed_folders(self):
        self.allow_storage(True)
        tus_dest = os.path.join(self.base, "tus")
        os.makedirs(os.path.join(tus_dest, "user_5"))
        _link_folder(
            os.path.join(self.storage, "proj"),
            os.path.join(tus_dest, "user_5", "linked_in.tif"),
            self,
        )
        candidates = self.utils.get_uploaded_file_candidates(
            "linked_in.tif", 5, base_dir=self.base,
            config_file_path=os.path.join(self.base, "missing-config.json"),
            group_mappings_file_path=self.mappings_path,
            uploader_destination_dir=tus_dest,
        )
        self.assertEqual(candidates, [os.path.join(tus_dest, "linked_in.tif")])

    def test_upload_into_linked_group_folder_falls_back_and_imports(self):
        # Setup (a): uploads are never written into the link target; they go
        # to the default upload folder, from which the member can import.
        config = self.mod.CONFIG_FILE_PATH
        with open(config, "w", encoding="utf-8") as fh:
            json.dump({"UPLOADER": {"upload_to_group_folder": True}}, fh)
        tus_dest = os.path.join(self.base, "tus")
        self.mod.UPLOADER_DESTINATION_DIR = tus_dest
        for enabled in (False, True):
            self.allow_storage(enabled)
            with self.subTest(enabled=enabled):
                self.assertEqual(
                    self.utils.get_upload_storage_dir(
                        5, username="alice", group_id=self.GROUP_UNMAPPED,
                        base_dir=self.base, config_file_path=config,
                        group_mappings_file_path=self.mappings_path,
                        uploader_destination_dir=tus_dest,
                    ),
                    os.path.join(tus_dest, "user_5"),
                )
                self.created.clear()
                self._destination_group(self.conn, self.GROUP_UNMAPPED)
                os.makedirs(os.path.join(tus_dest, "user_5"), exist_ok=True)
                open(os.path.join(tus_dest, "user_5", "new.tif"), "w").close()
                self.conn.getUser.return_value.getId.return_value = 5
                request = self.factory.post(
                    "/api/importer/import_uploaded_file/",
                    data=json.dumps(
                        {"filename": "new.tif", "datasetId": 1,
                         "groupId": self.GROUP_UNMAPPED}
                    ),
                    content_type="application/json",
                )
                response = self.mod.import_uploaded_file(request, conn=self.conn)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(
                    self.created[0]["Files"],
                    [os.path.join(tus_dest, "user_5", "new.tif")],
                )

    def test_upload_permission_boundary_never_follows_links(self):
        from omero_biomero import tus_views

        self.allow_storage(True)
        group_folder = os.path.join(self.base, "grpA")
        with self.assertRaises(ValueError):
            tus_views._mkdir_traversable(
                os.path.join(group_folder, "proj", "uploads", "alice"),
                boundary=group_folder,
            )
        self.assertFalse(os.path.exists(os.path.join(self.storage, "proj", "uploads")))
        self.assertFalse(
            self.utils.is_within(
                os.path.join(group_folder, "proj", "uploads"),
                group_folder,
                link_targets=(),
                import_roots=(self.base,),
            )
        )

    def test_listing_checks_only_links(self):
        # Plain entries are inside the listed folder already; only links can
        # lead elsewhere, so a large folder costs one check per link.
        for index in range(300):
            open(os.path.join(self.base, "grpA", f"img{index:03d}.tif"), "w").close()
        calls = []
        real_is_within = self.mod.is_within
        self.mod.is_within = lambda *a, **k: calls.append(a) or real_is_within(*a, **k)
        self.addCleanup(setattr, self.mod, "is_within", real_is_within)
        names = self.listed("grpA", self.GROUP_A)
        self.assertEqual(len(names), 301)
        self.assertNotIn("proj", names)
        self.assertEqual([os.path.basename(a[0]) for a in calls], ["proj"])

    def test_container_items_outside_allowed_folders_are_hidden(self):
        open(os.path.join(self.base, "grpA", "p.xlef"), "w").close()
        children = [
            {"name": "inside", "type": "Image", "uuid": "1",
             "file_path": os.path.join(self.base, "grpA", "i.xlif")},
            {"name": "via-link", "type": "Image", "uuid": "2",
             "file_path": os.path.join(self.base, "grpA", "proj", "v.xlif")},
            {"name": "named", "type": "Image", "uuid": "3",
             "file_path": os.path.join(self.storage, "proj", "n.xlif")},
            {"name": "lof-out", "type": "Image", "uuid": "4",
             "file_path": os.path.join(self.base, "grpA", "o.xlif"),
             "lof_file_path": os.path.join(self.base, "secret.lof")},
            {"name": "no-path", "type": "Image", "uuid": "5"},
        ]
        self.mod.EXTENSION_TO_FILE_BROWSER = {
            ".xlef": lambda *a, **k: json.dumps({"children": list(children)})
        }
        self.assertEqual(
            self.listed("grpA/p.xlef", self.GROUP_A), ["inside", "no-path"]
        )
        self.allow_storage(True)
        self.assertEqual(
            self.listed("grpA/p.xlef", self.GROUP_A), ["inside", "no-path", "via-link"]
        )

    def test_upload_folder_never_widens_to_listed_folders(self):
        # A linked uploads folder falls back to the default upload folder,
        # with or without the setting: uploads are never written through it.
        _link_folder(
            os.path.join(self.storage, "proj"),
            os.path.join(self.base, "grpA", "uploads"),
            self,
        )
        config = os.path.join(self.base, "upload-config.json")
        with open(config, "w", encoding="utf-8") as fh:
            json.dump({"UPLOADER": {"upload_to_group_folder": True}}, fh)
        tus_dest = os.path.join(self.base, "tus")
        for enabled in (False, True):
            self.allow_storage(enabled)
            with self.subTest(enabled=enabled):
                self.assertEqual(
                    self.utils.get_upload_storage_dir(
                        5, username="alice", group_id=self.GROUP_A,
                        base_dir=self.base, config_file_path=config,
                        group_mappings_file_path=self.mappings_path,
                        uploader_destination_dir=tus_dest,
                    ),
                    os.path.join(tus_dest, "user_5"),
                )

    def test_member_cannot_reach_other_group_through_listed_folder(self):
        # grpL's storage is listed, but a member of A only sees it through
        # links inside grpA, not through grpL.
        self.allow_storage(True)
        self.assertEqual(self.listed("grpL", self.GROUP_A), 403)
        self.assertEqual(self.imported("grpL/l.tif", "A"), 403)


class AllowedImportRootsParsingTests(TestCase):
    def test_entries_are_split_on_path_separator(self):
        from omero_biomero.utils import parse_allowed_import_roots

        first = os.path.abspath(os.path.join(os.sep, "mnt", "nfs1"))
        second = os.path.abspath(os.path.join(os.sep, "mnt", "nfs2"))
        self.assertEqual(
            parse_allowed_import_roots(f" {first} {os.pathsep}{second}{os.pathsep}"),
            [first, second],
        )

    def test_unset_or_empty_gives_no_entries_without_warnings(self):
        from omero_biomero.utils import parse_allowed_import_roots

        for value in (None, "", "   "):
            with self.subTest(value=value), self.assertNoLogs(
                "omero_biomero.utils", level="WARNING"
            ):
                self.assertEqual(parse_allowed_import_roots(value), [])

    def test_relative_entries_are_ignored_with_a_warning(self):
        from omero_biomero.utils import parse_allowed_import_roots

        good = os.path.abspath(os.path.join(os.sep, "mnt", "nfs1"))
        with self.assertLogs("omero_biomero.utils", level="WARNING") as logs:
            result = parse_allowed_import_roots(
                os.pathsep.join(["relative/dir", "", good, "."])
            )
        self.assertEqual(result, [os.path.realpath(good)])
        self.assertEqual(len(logs.records), 2)

    def test_containment_across_drives_is_false(self):
        # commonpath raises ValueError for paths on different Windows drives.
        from omero_biomero.utils import _contains

        self.assertFalse(_contains(os.path.abspath(os.sep), "relative"))

    def test_filesystem_root_is_ignored_with_a_warning(self):
        from omero_biomero.utils import parse_allowed_import_roots

        with self.assertLogs("omero_biomero.utils", level="WARNING") as logs:
            result = parse_allowed_import_roots(os.path.abspath(os.sep))
        self.assertEqual(result, [])
        self.assertEqual(len(logs.records), 1)

    def test_entry_inside_the_mount_is_accepted_with_a_warning(self):
        from omero_biomero.utils import parse_allowed_import_roots

        mount = os.path.realpath(tempfile.mkdtemp(prefix="test_contain_mnt_"))
        self.addCleanup(shutil.rmtree, mount, True)
        inside = os.path.join(mount, "shared")
        with self.assertLogs("omero_biomero.utils", level="WARNING") as logs:
            result = parse_allowed_import_roots(inside, mount_paths=(mount,))
        self.assertEqual(result, [inside])
        self.assertEqual(len(logs.records), 1)

    def test_mount_root_and_folders_containing_it_are_ignored(self):
        from omero_biomero.utils import parse_allowed_import_roots

        mount = os.path.realpath(tempfile.mkdtemp(prefix="test_contain_mnt_"))
        self.addCleanup(shutil.rmtree, mount, True)
        inside_mount = os.path.join(mount, "grpA")
        storage = os.path.realpath(tempfile.mkdtemp(prefix="test_contain_sto_"))
        self.addCleanup(shutil.rmtree, storage, True)
        value = os.pathsep.join(
            [os.path.abspath(os.sep), mount, os.path.dirname(mount), storage]
        )
        with self.assertLogs("omero_biomero.utils", level="WARNING") as logs:
            result = parse_allowed_import_roots(value, mount_paths=(inside_mount,))
        self.assertEqual(result, [storage])
        self.assertEqual(len(logs.records), 3)

    def test_relative_entry_does_not_allow_a_link(self):
        from omero_biomero.utils import is_within, parse_allowed_import_roots

        base = os.path.realpath(tempfile.mkdtemp(prefix="test_contain_rel_"))
        self.addCleanup(shutil.rmtree, base, True)
        os.makedirs(os.path.join(base, "root"))
        os.makedirs(os.path.join(base, "storage"))
        _link_folder(
            os.path.join(base, "storage"), os.path.join(base, "root", "link"), self
        )
        cwd = os.getcwd()
        os.chdir(base)
        self.addCleanup(os.chdir, cwd)
        with self.assertLogs("omero_biomero.utils", level="WARNING"):
            targets = parse_allowed_import_roots("storage")
        self.assertFalse(
            is_within(os.path.join(base, "root", "link"), os.path.join(base, "root"),
                      link_targets=targets)
        )
